"""Simulate ESP32 nodes: same topics, JSON and Last Will as the real firmware. Useful for demos and load tests.

    python simulator/device_sim.py --broker localhost --period 2
Scenario (per node):
  lab/bench       normal room, slow drift
  lab/greenhouse  warms up steadily -> TEMP_HIGH alert after ~30 s, humidity rises -> RH_HIGH
  lab/coldroom    cold storage around 6 C -> TEMP_LOW alert
  lab/garage      stops publishing after --silent-after seconds (power loss: no Last Will) -> OFFLINE alert
"""
import argparse
import json
import math
import random
import time

import paho.mqtt.client as mqtt

NODES = {
    "bench":      lambda t: (23.0 + 0.8 * math.sin(t / 60), 45 + 3 * math.sin(t / 90)),
    "greenhouse": lambda t: (26.0 + min(t, 120) * 0.12, 60 + min(t, 120) * 0.3),
    "coldroom":   lambda t: (6.0 + 0.6 * math.sin(t / 20), 70 + 2 * math.sin(t / 30)),
    "garage":     lambda t: (18.0 + 0.5 * math.sin(t / 40), 55.0),
}


def make_client(broker: str, port: int, root: str, site: str, name: str) -> mqtt.Client:
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"sim-{site}-{name}")
    c.will_set(f"{root}/{site}/{name}/status", "offline", qos=1, retain=True)   # broker publishes this if we vanish
    c.connect(broker, port, keepalive=15)
    c.loop_start()
    c.publish(f"{root}/{site}/{name}/status", "online", qos=1, retain=True)
    return c


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--broker", default="localhost")
    ap.add_argument("--port", type=int, default=1883)
    ap.add_argument("--root", default="iot")
    ap.add_argument("--site", default="lab")
    ap.add_argument("--period", type=float, default=2.0)
    ap.add_argument("--duration", type=float, default=0, help="seconds, 0 = forever")
    ap.add_argument("--silent-after", type=float, default=40, help="garage stops publishing after this many seconds")
    a = ap.parse_args()
    rng = random.Random(1)
    clients = {n: make_client(a.broker, a.port, a.root, a.site, n) for n in NODES}
    seq = {n: 0 for n in NODES}
    t0 = time.time()
    print(f"simulating {len(NODES)} nodes on {a.broker}:{a.port} every {a.period}s")
    try:
        while not a.duration or time.time() - t0 < a.duration:
            t = time.time() - t0
            for name, model in NODES.items():
                if name == "garage" and t > a.silent_after:
                    continue
                temp, rh = model(t)
                msg = {"seq": seq[name], "temp_c": round(temp + rng.gauss(0, 0.05), 2),
                       "rh_pct": round(max(0, min(100, rh + rng.gauss(0, 0.3))), 1),
                       "rssi": rng.randint(-72, -48), "fw": "1.0.0", "uptime_s": int(t)}
                clients[name].publish(f"{a.root}/{a.site}/{name}/telemetry", json.dumps(msg), qos=1)
                seq[name] += 1
            time.sleep(a.period)
    except KeyboardInterrupt:
        pass
    for c in clients.values():
        c.loop_stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
