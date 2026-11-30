#include "telemetry.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

namespace node {

bool make_topic(char *out, size_t cap, const char *root, const char *site, const char *node_id, const char *leaf) {
    int n = snprintf(out, cap, "%s/%s/%s/%s", root, site, node_id, leaf);
    return n > 0 && (size_t)n < cap;
}

size_t telemetry_json(char *out, size_t cap, const Reading &r) {
    int n = snprintf(out, cap, "{\"seq\":%lu,\"temp_c\":%.2f,\"rh_pct\":%.1f,\"rssi\":%d,\"uptime_s\":%lu,\"fw\":\"%s\"}",
                     (unsigned long)r.seq, (double)r.temp_c, (double)r.rh_pct, r.rssi, (unsigned long)r.uptime_s,
                     r.fw ? r.fw : "");
    return (n > 0 && (size_t)n < cap) ? (size_t)n : 0;
}

// find "key": and parse the number after it
static bool number_field(const char *json, const char *key, double *out) {
    char pattern[32];
    snprintf(pattern, sizeof pattern, "\"%s\"", key);
    const char *p = strstr(json, pattern);
    if (!p) return false;
    p += strlen(pattern);
    while (*p == ' ' || *p == '\t') p++;
    if (*p != ':') return false;
    p++;
    char *end;
    double v = strtod(p, &end);
    if (end == p || !isfinite(v)) return false;
    *out = v;
    return true;
}

int apply_command(const char *json, Config &cfg) {
    int applied = 0;
    double v;
    Config next = cfg;
    if (number_field(json, "period_s", &v) && v >= 2 && v <= 3600 && v == floor(v)) { next.period_s = (uint32_t)v; applied++; }
    if (number_field(json, "temp_high", &v) && v >= -40 && v <= 125) { next.temp_high = (float)v; applied++; }
    if (number_field(json, "temp_low", &v) && v >= -40 && v <= 125) { next.temp_low = (float)v; applied++; }
    if (next.temp_low >= next.temp_high) return 0;   // reject inconsistent limits entirely
    cfg = next;
    return applied;
}

uint32_t backoff_ms(uint32_t attempt, uint32_t jitter_ms) {
    uint32_t base = attempt >= 6 ? 60000u : (1000u << attempt);
    if (base > 60000u) base = 60000u;
    return base + (jitter_ms ? (uint32_t)(rand() % (jitter_ms + 1)) : 0u);
}

uint8_t crc8_si70xx(const uint8_t *data, size_t len) {
    uint8_t crc = 0;
    for (size_t i = 0; i < len; i++) {
        crc ^= data[i];
        for (int b = 0; b < 8; b++) crc = (crc & 0x80) ? (uint8_t)((crc << 1) ^ 0x31) : (uint8_t)(crc << 1);
    }
    return crc;
}

float si7021_temp_c(uint16_t code) { return 175.72f * code / 65536.0f - 46.85f; }

float si7021_rh_pct(uint16_t code) {
    float rh = 125.0f * code / 65536.0f - 6.0f;
    return rh < 0 ? 0 : (rh > 100 ? 100 : rh);
}

bool local_alarm(bool on, float t, const Config &cfg, float hyst) {
    if (!on) return t >= cfg.temp_high || t <= cfg.temp_low;
    return !(t < cfg.temp_high - hyst && t > cfg.temp_low + hyst);
}

}  // namespace node
