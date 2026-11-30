import json
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ["MQTT_ENABLED"] = "0"
os.environ["DATABASE_URL"] = f"sqlite:///{Path(tempfile.mkdtemp(), 't.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app import rules  # noqa: E402
from app.ingest import Ingestor  # noqa: E402
from app.main import app, ingestor  # noqa: E402
from app.models import make_session_factory  # noqa: E402


def tel(seq, t, rh=45.0, **kw):
    return json.dumps({"seq": seq, "temp_c": t, "rh_pct": rh, **kw}).encode()


def fresh():
    return Ingestor(make_session_factory(f"sqlite:///{Path(tempfile.mkdtemp(), 'x.db').as_posix()}"))


# ---------------------------------------------------------------- rules
def test_threshold_hysteresis():
    lim = rules.Limits(30, 10, 80)
    assert rules.evaluate(25, 50, lim, set()).open == ()
    assert rules.evaluate(30, 50, lim, set()).open == ("TEMP_HIGH",)
    assert rules.evaluate(29.7, 50, lim, {"TEMP_HIGH"}).close == ()            # inside 0.5 C band
    assert rules.evaluate(29.4, 50, lim, {"TEMP_HIGH"}).close == ("TEMP_HIGH",)
    assert rules.evaluate(9.0, 85, lim, set()).open == ("TEMP_LOW", "RH_HIGH")


def test_sensor_fault_and_offline():
    assert rules.sensor_fault(200, 50) and rules.sensor_fault(20, 130) and rules.sensor_fault(20, 50) is None
    assert rules.is_offline(None, 30) and rules.is_offline(31, 30) and not rules.is_offline(5, 30)


# ---------------------------------------------------------------- ingest
def test_telemetry_stored_and_alert_lifecycle():
    ing = fresh()
    ev = ing.handle("iot/lab/node-1/telemetry", tel(1, 24.0, rssi=-60, fw="1.0.0"))
    assert [e["type"] for e in ev] == ["node", "reading"]
    assert ev[0]["node"]["online"] and ev[0]["node"]["firmware"] == "1.0.0" and ev[0]["node"]["rssi"] == -60
    ev = ing.handle("iot/lab/node-1/telemetry", tel(2, 31.0))
    alerts = [e["alert"] for e in ev if e["type"] == "alert"]
    assert alerts and alerts[0]["kind"] == "TEMP_HIGH" and alerts[0]["active"]
    ev = ing.handle("iot/lab/node-1/telemetry", tel(3, 31.5))              # still high: no duplicate alert
    assert not [e for e in ev if e["type"] == "alert"]
    ev = ing.handle("iot/lab/node-1/telemetry", tel(4, 28.0))
    closed = [e["alert"] for e in ev if e["type"] == "alert"]
    assert closed and closed[0]["kind"] == "TEMP_HIGH" and not closed[0]["active"] and closed[0]["cleared_at"]


def test_invalid_messages_rejected():
    ing = fresh()
    assert ing.handle("iot/lab/n/telemetry", b"not json") == []
    assert ing.handle("iot/lab/n/telemetry", b'{"seq": -1, "temp_c": 1, "rh_pct": 1}') == []
    assert ing.handle("iot/lab/n/telemetry", b'{"temp_c": 1}') == []
    assert ing.handle("other/lab/n/telemetry", tel(1, 20)) == []           # wrong root: ignored, not counted
    assert ing.rejected == 3


def test_sensor_fault_not_stored():
    ing = fresh()
    ev = ing.handle("iot/lab/n/telemetry", tel(1, 999.0))
    assert [e["alert"]["kind"] for e in ev if e["type"] == "alert"] == ["SENSOR_FAULT"]
    assert not [e for e in ev if e["type"] == "reading"]
    ev = ing.handle("iot/lab/n/telemetry", tel(2, 21.0))                   # good reading clears the fault
    assert [e["alert"]["active"] for e in ev if e["type"] == "alert"] == [False]


def test_last_will_and_timeout_offline():
    ing = fresh()
    ing.handle("iot/lab/a/status", b"online")
    ev = ing.handle("iot/lab/a/status", b"offline")                          # Last Will from the broker
    assert [e["alert"]["kind"] for e in ev if e["type"] == "alert"] == ["OFFLINE"]
    ev = ing.handle("iot/lab/a/telemetry", tel(1, 22))                       # back: OFFLINE cleared
    assert [e["alert"]["active"] for e in ev if e["type"] == "alert"] == [False]
    ing.handle("iot/lab/b/telemetry", tel(1, 22))
    time.sleep(1.1)
    ev = ing.check_offline(offline_after_s=1)                                # silent node (power loss)
    kinds = [e["alert"]["kind"] for e in ev if e["type"] == "alert"]
    assert kinds.count("OFFLINE") == 2                                       # a and b both silent now
    assert ing.check_offline(offline_after_s=1) == []                         # reported once


# ---------------------------------------------------------------- API
def test_api_end_to_end():
    with TestClient(app) as c:
        ingestor.handle("iot/home/kitchen/telemetry", tel(1, 22.5, 40))
        ingestor.handle("iot/home/kitchen/telemetry", tel(2, 33.0, 41))
        nodes = c.get("/api/nodes").json()
        assert any(n["id"] == "home/kitchen" and n["online"] for n in nodes)
        r = c.get("/api/nodes/home/kitchen/readings?minutes=5").json()
        assert [x["temp_c"] for x in r][-2:] == [22.5, 33.0]
        assert all(x["ts"].endswith("+00:00") for x in r)   # timezone-aware: browsers must not guess
        act = c.get("/api/alerts?active=true").json()
        assert any(a["kind"] == "TEMP_HIGH" and a["node_id"] == "home/kitchen" for a in act)
        assert c.put("/api/nodes/home/kitchen/limits", json={"temp_high": 35, "temp_low": 5, "rh_high": 90}).status_code == 200
        assert c.put("/api/nodes/home/kitchen/limits", json={"temp_high": 5, "temp_low": 35, "rh_high": 90}).status_code == 422
        assert c.put("/api/nodes/home/nope/limits", json={"temp_high": 35, "temp_low": 5, "rh_high": 90}).status_code == 404
        assert c.get("/").status_code == 200
        with c.websocket_connect("/ws") as ws:
            ws.send_text("ping")


def test_online_status_alone_is_not_offline():
    ing = fresh()
    ing.handle("iot/lab/new/status", b"online")          # connected, no telemetry yet
    assert ing.check_offline(offline_after_s=5) == []     # must not be flagged immediately
