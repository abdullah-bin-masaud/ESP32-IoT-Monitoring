// ESP32 sensor node: Si7021 (I2C) -> JSON over MQTT, Last Will "offline", remote config, local alarm LED.
// Never blocks: WiFi and MQTT reconnect with exponential back-off while the sensor keeps being read and the
// local alarm LED keeps working without a network. A task watchdog resets the board if the loop ever hangs.
#include <Arduino.h>
#include <PubSubClient.h>
#include <WiFi.h>
#include <Wire.h>
#include <esp_task_wdt.h>

#include "telemetry.h"

#if __has_include("secrets.h")
#include "secrets.h"            // your WiFi / broker settings (git-ignored)
#else
#include "secrets.example.h"    // placeholders so CI can build
#endif

#define FW_VERSION "1.0.0"
#define LED_PIN 2               // on-board LED of most ESP32 DevKit boards
#define SI7021_ADDR 0x40
#define WDT_TIMEOUT_S 30

static WiFiClient net;
static PubSubClient mqtt(net);
static node::Config cfg;
static char t_telemetry[96], t_status[96], t_cmd[96];
static uint32_t seq = 0, last_sample_ms = 0, next_wifi_try = 0, next_mqtt_try = 0, wifi_attempt = 0, mqtt_attempt = 0;
static bool alarm_on = false;

// ---------------------------------------------------------------- sensor
static bool si7021_read(uint8_t cmd, uint16_t *code) {
    Wire.beginTransmission(SI7021_ADDR);
    Wire.write(cmd);
    if (Wire.endTransmission(false) != 0) return false;           // repeated START
    if (Wire.requestFrom(SI7021_ADDR, 3) != 3) return false;      // hold-master: SCL stretched until ready
    uint8_t b[3] = {(uint8_t)Wire.read(), (uint8_t)Wire.read(), (uint8_t)Wire.read()};
    if (node::crc8_si70xx(b, 2) != b[2]) return false;            // reject corrupted reads
    *code = (uint16_t)((b[0] << 8) | b[1]);
    return true;
}

static bool read_sensor(float *t, float *rh) {
    uint16_t rh_code, t_code;
    if (!si7021_read(0xE5, &rh_code) || !si7021_read(0xE3, &t_code)) return false;
    *rh = node::si7021_rh_pct(rh_code);
    *t = node::si7021_temp_c(t_code);
    return true;
}

// ---------------------------------------------------------------- network
static void on_message(char *topic, byte *payload, unsigned int len) {
    char buf[256];
    len = len < sizeof buf - 1 ? len : sizeof buf - 1;
    memcpy(buf, payload, len);
    buf[len] = '\0';
    if (strcmp(topic, t_cmd) == 0) {
        int n = node::apply_command(buf, cfg);
        Serial.printf("[cmd] %s -> %d field(s) applied, period=%lus high=%.1f low=%.1f\n", buf, n,
                      (unsigned long)cfg.period_s, cfg.temp_high, cfg.temp_low);
    }
}

static void keep_wifi() {
    if (WiFi.status() == WL_CONNECTED) { wifi_attempt = 0; return; }
    if (millis() < next_wifi_try) return;
    Serial.printf("[wifi] connecting to %s (attempt %lu)\n", WIFI_SSID, (unsigned long)wifi_attempt + 1);
    WiFi.disconnect();
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    next_wifi_try = millis() + node::backoff_ms(wifi_attempt++, 500);
}

static void keep_mqtt() {
    if (WiFi.status() != WL_CONNECTED || mqtt.connected() || millis() < next_mqtt_try) return;
    String client_id = String("esp32-") + NODE_ID;
    // Last Will: if the node disappears (power loss, crash), the broker publishes "offline" for it.
    if (mqtt.connect(client_id.c_str(), MQTT_USER, MQTT_PASSWORD, t_status, 1, true, "offline")) {
        mqtt.publish(t_status, "online", true);
        mqtt.subscribe(t_cmd, 1);
        mqtt_attempt = 0;
        Serial.printf("[mqtt] connected to %s:%d\n", MQTT_HOST, MQTT_PORT);
    } else {
        next_mqtt_try = millis() + node::backoff_ms(mqtt_attempt++, 500);
        Serial.printf("[mqtt] connect failed (state %d), retry in %lu ms\n", mqtt.state(),
                      (unsigned long)(next_mqtt_try - millis()));
    }
}

// ---------------------------------------------------------------- Arduino
void setup() {
    Serial.begin(115200);
    pinMode(LED_PIN, OUTPUT);
    Wire.begin();                       // SDA 21, SCL 22 on the ESP32 DevKit
    Wire.setClock(100000);
    node::make_topic(t_telemetry, sizeof t_telemetry, TOPIC_ROOT, SITE_ID, NODE_ID, "telemetry");
    node::make_topic(t_status, sizeof t_status, TOPIC_ROOT, SITE_ID, NODE_ID, "status");
    node::make_topic(t_cmd, sizeof t_cmd, TOPIC_ROOT, SITE_ID, NODE_ID, "cmd");
    WiFi.mode(WIFI_STA);
    mqtt.setServer(MQTT_HOST, MQTT_PORT);
    mqtt.setCallback(on_message);
    mqtt.setBufferSize(512);
    esp_task_wdt_init(WDT_TIMEOUT_S, true);
    esp_task_wdt_add(NULL);
    Serial.printf("\nESP32 node %s/%s fw %s\n", SITE_ID, NODE_ID, FW_VERSION);
}

void loop() {
    esp_task_wdt_reset();
    keep_wifi();
    keep_mqtt();
    mqtt.loop();

    if (millis() - last_sample_ms >= cfg.period_s * 1000u) {
        last_sample_ms = millis();
        float t, rh;
        if (!read_sensor(&t, &rh)) {
            Serial.println("[sensor] read failed (no ACK or CRC mismatch)");
            return;
        }
        alarm_on = node::local_alarm(alarm_on, t, cfg);
        digitalWrite(LED_PIN, alarm_on ? HIGH : LOW);
        node::Reading r{seq++, t, rh, WiFi.RSSI(), (uint32_t)(millis() / 1000), FW_VERSION};
        char json[200];
        if (node::telemetry_json(json, sizeof json, r) && mqtt.connected()) mqtt.publish(t_telemetry, json);
        Serial.printf("[data] %s%s\n", json, mqtt.connected() ? "" : " (not sent: offline)");
    }
}
