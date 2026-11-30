# ESP32 IoT Monitoring: sensors -> MQTT -> alerts -> live dashboard

[![ci](https://github.com/abdullah-bin-masaud/ESP32-IoT-Monitoring/actions/workflows/ci.yml/badge.svg)](https://github.com/abdullah-bin-masaud/ESP32-IoT-Monitoring/actions/workflows/ci.yml)
![ESP32](https://img.shields.io/badge/ESP32-Arduino%20%2B%20PlatformIO-E7352C) ![MQTT](https://img.shields.io/badge/MQTT-Mosquitto-660066)
![FastAPI](https://img.shields.io/badge/FastAPI-WebSocket-009688) ![License](https://img.shields.io/badge/license-MIT-green)

An end-to-end IoT system for monitoring temperature and humidity in rooms, cold storage or greenhouses:
**ESP32 nodes** read a Si7021 sensor and publish over **MQTT**; a **FastAPI** server stores the data, runs
**alert rules** (thresholds with hysteresis, sensor faults, nodes that go offline) and pushes everything live
to a **web dashboard** over WebSockets, with optional phone notifications through ntfy.sh.

![Live dashboard with 4 nodes, alerts and charts](docs/dashboard.png)
*Real run with the simulator: the greenhouse heats up (TEMP_HIGH, then RH_HIGH), the cold room is below its
limit (TEMP_LOW) and the garage node stopped sending (OFFLINE after 15 s). Dashed lines are the alert limits.*

## Architecture
```mermaid
flowchart LR
    subgraph Nodes
      E1[ESP32 + Si7021] --- E2[ESP32 + Si7021] --- SIM[simulator<br/>device_sim.py]
    end
    Nodes -- "iot/site/node/telemetry (JSON)<br/>status: online / LWT offline" --> B[(MQTT broker<br/>Mosquitto)]
    B --> S[FastAPI server<br/>ingest + validation]
    S --> DB[(SQLite / PostgreSQL)]
    S --> R{alert rules}
    R --> N[ntfy.sh push]
    S -- WebSocket --> D[dashboard]
    D -- "PUT limits" --> S -- "iot/site/node/cmd" --> B
```

| Part | Highlights |
|---|---|
| **ESP32 firmware** (`firmware/`) | Si7021 over I2C with CRC check, MQTT **Last Will** (`offline`) + retained `online`, remote config over `cmd` topic, non-blocking WiFi/MQTT reconnect with exponential back-off, **task watchdog**, local alarm LED that works without network |
| **Server** (`server/app/`) | paho-mqtt ingest with pydantic validation (bad messages counted, never stored), SQLAlchemy models, alert lifecycle (open once, clear with hysteresis), offline watchdog for nodes that vanish without a Last Will, REST API + WebSocket fan-out |
| **Dashboard** (`server/static/`) | dependency-free HTML/JS: node cards with live values, RSSI and freshness; SVG charts with limit lines; alert table; edit limits (also pushed to the device) |
| **Simulator** (`simulator/`) | 4 virtual nodes with scripted scenarios, same topics and JSON as the firmware; plus a pure-Python broker for demos without Docker |

### Alert rules
| Alert | Opens when | Clears when |
|---|---|---|
| `TEMP_HIGH` / `TEMP_LOW` | value crosses the node's limit | value is back inside by 0.5 °C (hysteresis: no flapping) |
| `RH_HIGH` | humidity >= limit | humidity < limit - 2 % |
| `SENSOR_FAULT` | value outside the sensor's physical range (bad wiring, failing sensor); the value is **not** stored | next valid reading |
| `OFFLINE` | broker delivers the node's Last Will, **or** no data for `OFFLINE_AFTER_S` (power loss) | node publishes again |

## Results
| Check | Result |
|---|---|
| Server tests | **8 pass**: rules, hysteresis, validation, sensor faults, Last Will + timeout offline, REST + WebSocket |
| Firmware logic tests (g++, ASan/UBSan) | **72 checks pass**: JSON, command parsing and validation, back-off, CRC, conversions, local alarm |
| ESP32 build (PlatformIO, espressif32 6.9) | builds: 45.5 KB RAM (13.9 %), 776 KB flash (59.2 %) |
| Live run (screenshot above) | all 4 alert types raised by the scenario, charts and dashboard updating live |

Two bugs found by running it end to end and now covered by tests: a node that had only said `online` was
flagged offline immediately, and time-series timestamps were returned without a time zone (the browser
shifted them by +5 h and hid them).

## Run it

**Everything with Docker**
```bash
docker compose --profile demo up --build      # broker + server + 4 simulated nodes -> http://localhost:8000
```

**Without Docker (Python only)**
```bash
pip install -r server/requirements.txt amqtt
python simulator/broker.py                    # terminal 1: MQTT broker on :1883
cd server && uvicorn app.main:app --port 8000 # terminal 2: server + dashboard
python simulator/device_sim.py                # terminal 3: virtual nodes
```

**Real ESP32**
1. Wire the Si7021: VIN 3.3 V, GND, SDA -> GPIO21, SCL -> GPIO22.
2. `cp firmware/include/secrets.example.h firmware/include/secrets.h` and set WiFi + the broker's IP.
3. `cd firmware && pio run -t upload && pio device monitor`.

**Phone alerts**: set `NTFY_TOPIC=<a-private-topic-name>` and install the ntfy app.

**Tests**
```bash
cd server && pytest -q
cd firmware && g++ -std=c++17 -Ilib/telemetry test_host/test_telemetry.cpp lib/telemetry/telemetry.cpp -o tt && ./tt
```

## API
| Method | Path | |
|---|---|---|
| GET | `/api/nodes` | nodes with online state, RSSI, firmware, limits |
| GET | `/api/nodes/{site}/{node}/readings?minutes=60` | time series |
| GET | `/api/alerts?active=true` | alerts |
| PUT | `/api/nodes/{site}/{node}/limits` | change limits; also sent to the device on `.../cmd` |
| WS | `/ws` | live events: `node`, `reading`, `alert` |

## Next steps
- TLS + per-device credentials on the broker (Mosquitto `password_file`, port 8883)
- OTA firmware updates from the dashboard
- Retention policy / downsampling (or TimescaleDB) for long-term data

## License
MIT
