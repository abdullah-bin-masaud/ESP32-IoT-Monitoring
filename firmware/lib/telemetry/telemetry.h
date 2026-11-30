// Hardware-independent logic of the ESP32 node (unit-tested on the PC in firmware/test_host/).
#pragma once
#include <stddef.h>
#include <stdint.h>

namespace node {

struct Reading {
    uint32_t seq;
    float temp_c;
    float rh_pct;
    int rssi;
    uint32_t uptime_s;
    const char *fw;
};

struct Config {
    uint32_t period_s = 10;
    float temp_high = 30.0f;
    float temp_low = 10.0f;
};

// "iot/<site>/<node>/<leaf>" -> returns false if it does not fit
bool make_topic(char *out, size_t cap, const char *root, const char *site, const char *node_id, const char *leaf);

// JSON payload expected by the server: {"seq":..,"temp_c":..,"rh_pct":..,"rssi":..,"uptime_s":..,"fw":".."}
// Returns the length written, or 0 if the buffer is too small.
size_t telemetry_json(char *out, size_t cap, const Reading &r);

// Apply a command message {"period_s":30,"temp_high":28.5,...}. Unknown keys are ignored; out-of-range values
// are rejected. Returns the number of fields applied.
int apply_command(const char *json, Config &cfg);

// Exponential back-off for WiFi/MQTT reconnects: 1 s, 2 s, 4 s ... capped at 60 s, plus 0..jitter_ms.
uint32_t backoff_ms(uint32_t attempt, uint32_t jitter_ms);

// Si7021 helpers (same maths as the STM32 project)
uint8_t crc8_si70xx(const uint8_t *data, size_t len);
float si7021_temp_c(uint16_t code);
float si7021_rh_pct(uint16_t code);

// local alarm with hysteresis, drives the on-board LED even when the network is down
bool local_alarm(bool currently_on, float temp_c, const Config &cfg, float hyst = 0.5f);

}  // namespace node
