"""Tiny local MQTT broker for demos without Docker/Mosquitto (pure Python, amqtt).

    pip install amqtt
    python simulator/broker.py            # listens on 0.0.0.0:1883
For production use Mosquitto (see docker-compose.yml).
"""
import asyncio

from amqtt.broker import Broker

CONFIG = {
    "listeners": {"default": {"type": "tcp", "bind": "0.0.0.0:1883"}},
    "sys_interval": 0,
    "auth": {"allow-anonymous": True, "plugins": ["auth_anonymous"]},
    "topic-check": {"enabled": False},
}


async def main():
    broker = Broker(CONFIG)
    await broker.start()
    print("MQTT broker listening on :1883")
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
