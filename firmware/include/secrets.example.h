// Copy to secrets.h (git-ignored) and fill in your network. These placeholders only let CI build the firmware.
#pragma once
#define WIFI_SSID      "your-wifi"
#define WIFI_PASSWORD  "your-password"
#define MQTT_HOST      "192.168.1.10"   // PC running Mosquitto / docker compose
#define MQTT_PORT      1883
#define MQTT_USER      nullptr
#define MQTT_PASSWORD  nullptr
#define TOPIC_ROOT     "iot"
#define SITE_ID        "home"
#define NODE_ID        "node-1"
