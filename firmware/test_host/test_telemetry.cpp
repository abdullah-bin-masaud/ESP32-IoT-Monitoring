// Host unit tests for firmware/lib/telemetry (g++ on the PC, no ESP32 needed).
#include <stdio.h>
#include <string.h>

#include "telemetry.h"

using namespace node;
static int fails = 0, checks = 0;
#define CHECK(c) do { checks++; if (!(c)) { fails++; printf("FAIL line %d: %s\n", __LINE__, #c); } } while (0)

int main() {
    char buf[200];
    CHECK(make_topic(buf, sizeof buf, "iot", "lab", "node-1", "telemetry"));
    CHECK(strcmp(buf, "iot/lab/node-1/telemetry") == 0);
    CHECK(!make_topic(buf, 10, "iot", "lab", "node-1", "telemetry"));

    Reading r{42, 23.456f, 45.06f, -61, 3600, "1.0.0"};
    size_t n = telemetry_json(buf, sizeof buf, r);
    CHECK(n > 0);
    CHECK(strcmp(buf, "{\"seq\":42,\"temp_c\":23.46,\"rh_pct\":45.1,\"rssi\":-61,\"uptime_s\":3600,\"fw\":\"1.0.0\"}") == 0);
    CHECK(telemetry_json(buf, 20, r) == 0);

    Config c;
    CHECK(apply_command("{\"period_s\":30,\"temp_high\":28.5}", c) == 2);
    CHECK(c.period_s == 30 && c.temp_high == 28.5f);
    CHECK(apply_command("{\"period_s\":1}", c) == 0 && c.period_s == 30);         // below 2 s: rejected
    CHECK(apply_command("{\"period_s\":2.5}", c) == 0);                             // not an integer
    CHECK(apply_command("{\"temp_low\":40}", c) == 0 && c.temp_low == 10.0f);       // low above high: rejected
    CHECK(apply_command("{\"temp_high\": 35, \"temp_low\": 5, \"x\": 1}", c) == 2);
    CHECK(apply_command("garbage", c) == 0);

    CHECK(backoff_ms(0, 0) == 1000 && backoff_ms(3, 0) == 8000 && backoff_ms(20, 0) == 60000);
    for (int i = 0; i < 50; i++) { uint32_t b = backoff_ms(2, 500); CHECK(b >= 4000 && b <= 4500); }

    const uint8_t beef[] = {0xBE, 0xEF};
    CHECK(crc8_si70xx(beef, 2) == 0x13);                                            // same vector as the STM32 project
    CHECK(si7021_temp_c(0x6650) > 23.37f && si7021_temp_c(0x6650) < 23.39f);
    CHECK(si7021_rh_pct(0x0000) == 0.0f && si7021_rh_pct(0xFFFF) == 100.0f);

    Config lim;   // 10..30 C
    CHECK(!local_alarm(false, 25, lim));
    CHECK(local_alarm(false, 30, lim));
    CHECK(local_alarm(true, 29.7f, lim));        // inside the hysteresis band: stays on
    CHECK(!local_alarm(true, 29.4f, lim));
    CHECK(local_alarm(false, 9, lim));

    printf("%d checks, %d failures\n", checks, fails);
    return fails ? 1 : 0;
}
