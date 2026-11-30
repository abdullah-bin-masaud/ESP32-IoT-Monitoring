"""MQTT message handling: validate, store, evaluate alert rules, and return live events for the dashboard.

Topics (site and node are free-form ids):
    <root>/<site>/<node>/telemetry   JSON {"seq", "temp_c", "rh_pct", "rssi"?, "fw"?, "uptime_s"?}
    <root>/<site>/<node>/status      "online" | "offline"  (retained; "offline" is the device's MQTT Last Will)
    <root>/<site>/<node>/cmd         published BY the server: {"period_s": .., "temp_high": .., ...}
"""
import json
import logging
from datetime import datetime, timezone
from typing import Callable

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select

from . import rules
from .models import Alert, Node, Reading, utcnow

log = logging.getLogger("ingest")


class Telemetry(BaseModel):
    seq: int = Field(ge=0)
    temp_c: float
    rh_pct: float
    rssi: int | None = None
    fw: str | None = Field(default=None, max_length=32)
    uptime_s: int | None = None


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:   # SQLite returns naive datetimes; they are stored as UTC
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def node_dict(n: Node) -> dict:
    return {"id": n.id, "site": n.site, "name": n.name, "online": n.online, "last_seen": _iso(n.last_seen),
            "firmware": n.firmware, "rssi": n.rssi,
            "limits": {"temp_high": n.temp_high, "temp_low": n.temp_low, "rh_high": n.rh_high}}


def alert_dict(a: Alert) -> dict:
    return {"id": a.id, "node_id": a.node_id, "kind": a.kind, "message": a.message, "value": a.value,
            "started_at": _iso(a.started_at), "cleared_at": _iso(a.cleared_at), "active": a.active}


class Ingestor:
    def __init__(self, session_factory, topic_root: str = "iot", notify: Callable[[dict], None] | None = None):
        self.Session = session_factory
        self.root = topic_root
        self.notify = notify or (lambda alert: None)
        self.rejected = 0

    # ------------------------------------------------------------- helpers
    def _node(self, db, site: str, name: str) -> Node:
        node = db.get(Node, f"{site}/{name}")
        if node is None:
            node = Node(id=f"{site}/{name}", site=site, name=name)
            db.add(node)
        return node

    def _active(self, db, node_id: str) -> dict[str, Alert]:
        rows = db.scalars(select(Alert).where(Alert.node_id == node_id, Alert.active.is_(True))).all()
        return {a.kind: a for a in rows}

    def _open(self, db, node: Node, kind: str, message: str, value: float | None, events: list) -> None:
        a = Alert(node_id=node.id, kind=kind, message=message, value=value)
        db.add(a)
        db.flush()
        events.append({"type": "alert", "alert": alert_dict(a)})
        self.notify(alert_dict(a))

    def _close(self, alert: Alert, events: list) -> None:
        alert.active = False
        alert.cleared_at = utcnow()
        events.append({"type": "alert", "alert": alert_dict(alert)})

    # ------------------------------------------------------------- entry points
    def handle(self, topic: str, payload: bytes) -> list[dict]:
        parts = topic.split("/")
        if len(parts) != 4 or parts[0] != self.root or parts[3] not in ("telemetry", "status"):
            return []
        _, site, name, kind = parts
        try:
            if kind == "status":
                return self._status(site, name, payload.decode("utf-8", "replace").strip().lower())
            return self._telemetry(site, name, Telemetry.model_validate(json.loads(payload)))
        except (ValueError, ValidationError) as e:
            self.rejected += 1
            log.warning("rejected message on %s: %s", topic, str(e)[:200])
            return []

    def _status(self, site: str, name: str, state: str) -> list[dict]:
        if state not in ("online", "offline"):
            raise ValueError(f"unknown status {state!r}")
        events: list[dict] = []
        with self.Session.begin() as db:
            node = self._node(db, site, name)
            node.online = state == "online"
            if node.online:
                node.last_seen = utcnow()   # "online" is a sign of life: the offline watchdog starts counting now
            db.flush()
            active = self._active(db, node.id)
            if state == "offline" and "OFFLINE" not in active:
                self._open(db, node, "OFFLINE", f"{node.id} disconnected (last will)", None, events)
            elif state == "online" and "OFFLINE" in active:
                self._close(active["OFFLINE"], events)
            events.insert(0, {"type": "node", "node": node_dict(node)})
        return events

    def _telemetry(self, site: str, name: str, t: Telemetry) -> list[dict]:
        events: list[dict] = []
        with self.Session.begin() as db:
            node = self._node(db, site, name)
            node.last_seen = utcnow()
            node.online = True
            if t.rssi is not None:
                node.rssi = t.rssi
            if t.fw:
                node.firmware = t.fw
            db.flush()
            active = self._active(db, node.id)
            if "OFFLINE" in active:
                self._close(active.pop("OFFLINE"), events)
            fault = rules.sensor_fault(t.temp_c, t.rh_pct)
            if fault:
                if "SENSOR_FAULT" not in active:
                    self._open(db, node, "SENSOR_FAULT", f"{node.id}: {fault}", t.temp_c, events)
                return [{"type": "node", "node": node_dict(node)}] + events
            if "SENSOR_FAULT" in active:
                self._close(active.pop("SENSOR_FAULT"), events)
            r = Reading(node_id=node.id, seq=t.seq, temp_c=t.temp_c, rh_pct=t.rh_pct)
            db.add(r)
            limits = rules.Limits(node.temp_high, node.temp_low, node.rh_high)
            d = rules.evaluate(t.temp_c, t.rh_pct, limits, set(active))
            texts = {"TEMP_HIGH": f"{node.id}: temperature {t.temp_c:.1f} C >= {node.temp_high:.1f} C",
                     "TEMP_LOW": f"{node.id}: temperature {t.temp_c:.1f} C <= {node.temp_low:.1f} C",
                     "RH_HIGH": f"{node.id}: humidity {t.rh_pct:.1f} % >= {node.rh_high:.1f} %"}
            for kind in d.open:
                self._open(db, node, kind, texts[kind], t.rh_pct if kind == "RH_HIGH" else t.temp_c, events)
            for kind in d.close:
                self._close(active[kind], events)
            db.flush()
            reading = {"node_id": node.id, "ts": _iso(r.ts), "seq": t.seq, "temp_c": t.temp_c, "rh_pct": t.rh_pct}
            return [{"type": "node", "node": node_dict(node)}, {"type": "reading", "reading": reading}] + events

    def check_offline(self, offline_after_s: float) -> list[dict]:
        """Mark nodes that stopped publishing (no Last Will received, e.g. power loss) as offline."""
        events: list[dict] = []
        now = utcnow()
        with self.Session.begin() as db:
            for node in db.scalars(select(Node).where(Node.online.is_(True))).all():
                seen = node.last_seen.replace(tzinfo=timezone.utc) if node.last_seen and node.last_seen.tzinfo is None \
                    else node.last_seen
                age = (now - seen).total_seconds() if seen else None
                if rules.is_offline(age, offline_after_s):
                    node.online = False
                    events.append({"type": "node", "node": node_dict(node)})
                    if "OFFLINE" not in self._active(db, node.id):
                        self._open(db, node, "OFFLINE", f"{node.id}: no data for {int(age or 0)} s", None, events)
        return events
