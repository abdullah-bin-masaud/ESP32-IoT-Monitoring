"""Settings from environment variables."""
import os
from dataclasses import dataclass, field


def _env(name: str, default: str) -> str:
    return os.getenv(name, default)


@dataclass
class Settings:
    mqtt_host: str = field(default_factory=lambda: _env("MQTT_HOST", "localhost"))
    mqtt_port: int = field(default_factory=lambda: int(_env("MQTT_PORT", "1883")))
    mqtt_enabled: bool = field(default_factory=lambda: _env("MQTT_ENABLED", "1") == "1")
    topic_root: str = field(default_factory=lambda: _env("TOPIC_ROOT", "iot"))
    database_url: str = field(default_factory=lambda: _env("DATABASE_URL", "sqlite:///iot.db"))
    offline_after_s: int = field(default_factory=lambda: int(_env("OFFLINE_AFTER_S", "30")))
    # optional phone push notifications through https://ntfy.sh (free, no account)
    ntfy_topic: str = field(default_factory=lambda: _env("NTFY_TOPIC", ""))


settings = Settings()
