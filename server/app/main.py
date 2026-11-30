"""IoT monitoring server: MQTT -> database -> alert rules -> REST API + live WebSocket dashboard."""
import asyncio
import json
import logging
import threading
import urllib.request
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import select

from .config import settings
from .ingest import Ingestor, _iso, alert_dict, node_dict
from .models import Alert, Node, Reading, make_session_factory, utcnow

log = logging.getLogger("server")
STATIC = Path(__file__).resolve().parents[1] / "static"


class Hub:
    """Fan-out of live events to all connected dashboards. MQTT callbacks run in paho's thread, so events
    are handed to the asyncio loop with call_soon_threadsafe."""

    def __init__(self):
        self.clients: set[WebSocket] = set()
        self.loop: asyncio.AbstractEventLoop | None = None

    async def _send_all(self, event: dict) -> None:
        dead = []
        for ws in list(self.clients):
            try:
                await ws.send_json(event)
            except Exception:  # client went away mid-send
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)

    def publish(self, events: list[dict]) -> None:
        if not self.loop:
            return
        for e in events:
            self.loop.call_soon_threadsafe(lambda e=e: asyncio.ensure_future(self._send_all(e)))


def ntfy(alert: dict) -> None:
    """Push an alert to phones via ntfy.sh (optional, set NTFY_TOPIC). Runs in a thread: never blocks ingest."""
    if not settings.ntfy_topic or not alert.get("active"):
        return

    def send():
        try:
            req = urllib.request.Request(f"https://ntfy.sh/{settings.ntfy_topic}", data=alert["message"].encode(),
                                         headers={"Title": f"IoT alert: {alert['kind']}", "Priority": "high"})
            urllib.request.urlopen(req, timeout=10).close()
        except OSError as e:
            log.warning("ntfy failed: %s", e)
    threading.Thread(target=send, daemon=True).start()


Session = make_session_factory()
hub = Hub()
ingestor = Ingestor(Session, settings.topic_root, notify=ntfy)
mqtt_client = None


def start_mqtt():
    import paho.mqtt.client as mqtt

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="iot-server", clean_session=True)

    def on_connect(c, userdata, flags, reason, props):
        log.info("MQTT connected: %s", reason)
        c.subscribe(f"{settings.topic_root}/+/+/telemetry", qos=1)
        c.subscribe(f"{settings.topic_root}/+/+/status", qos=1)

    def on_message(c, userdata, msg):
        hub.publish(ingestor.handle(msg.topic, msg.payload))

    client.on_connect = on_connect
    client.on_message = on_message
    client.reconnect_delay_set(1, 30)
    client.connect_async(settings.mqtt_host, settings.mqtt_port, keepalive=30)
    client.loop_start()
    return client


async def offline_watchdog():
    while True:
        await asyncio.sleep(5)
        hub.publish(await asyncio.to_thread(ingestor.check_offline, settings.offline_after_s))


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global mqtt_client
    hub.loop = asyncio.get_running_loop()
    if settings.mqtt_enabled:
        mqtt_client = start_mqtt()
    task = asyncio.create_task(offline_watchdog())
    yield
    task.cancel()
    if mqtt_client:
        mqtt_client.loop_stop()
        mqtt_client.disconnect()


app = FastAPI(title="ESP32 IoT Monitoring", version="1.0.0", lifespan=lifespan)


class LimitsIn(BaseModel):
    temp_high: float = Field(ge=-40, le=125)
    temp_low: float = Field(ge=-40, le=125)
    rh_high: float = Field(ge=0, le=100)
    period_s: int | None = Field(default=None, ge=2, le=3600)


@app.get("/api/health")
def health():
    return {"status": "ok", "mqtt": bool(mqtt_client and mqtt_client.is_connected()), "rejected": ingestor.rejected}


@app.get("/api/nodes")
def nodes():
    with Session() as db:
        return [node_dict(n) for n in db.scalars(select(Node).order_by(Node.id)).all()]


@app.get("/api/nodes/{site}/{name}/readings")
def readings(site: str, name: str, minutes: int = 60, limit: int = 2000):
    since = utcnow() - timedelta(minutes=max(1, min(minutes, 7 * 24 * 60)))
    with Session() as db:
        rows = db.scalars(select(Reading).where(Reading.node_id == f"{site}/{name}", Reading.ts >= since)
                          .order_by(Reading.ts.desc()).limit(min(limit, 10000))).all()
        return [{"ts": _iso(r.ts), "temp_c": r.temp_c, "rh_pct": r.rh_pct, "seq": r.seq} for r in reversed(rows)]


@app.get("/api/alerts")
def alerts(active: bool | None = None, limit: int = 100):
    with Session() as db:
        q = select(Alert).order_by(Alert.started_at.desc()).limit(min(limit, 1000))
        if active is not None:
            q = q.where(Alert.active.is_(active))
        return [alert_dict(a) for a in db.scalars(q).all()]


@app.put("/api/nodes/{site}/{name}/limits")
def set_limits(site: str, name: str, body: LimitsIn):
    if body.temp_low >= body.temp_high:
        raise HTTPException(422, "temp_low must be below temp_high")
    with Session.begin() as db:
        node = db.get(Node, f"{site}/{name}")
        if not node:
            raise HTTPException(404, "unknown node")
        node.temp_high, node.temp_low, node.rh_high = body.temp_high, body.temp_low, body.rh_high
        result = node_dict(node)
    if mqtt_client:  # also push the config to the device (it uses it for its local alarm LED / sample period)
        mqtt_client.publish(f"{settings.topic_root}/{site}/{name}/cmd", json.dumps(body.model_dump(exclude_none=True)),
                            qos=1)
    return result


@app.websocket("/ws")
async def ws(websocket: WebSocket):
    await websocket.accept()
    hub.clients.add(websocket)
    try:
        while True:
            await websocket.receive_text()   # keep-alive; the dashboard does not send commands here
    except WebSocketDisconnect:
        hub.clients.discard(websocket)


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html")
