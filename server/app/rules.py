"""Alert rules. Pure functions over plain values so they are easy to unit-test.

* Threshold alerts open when a value crosses its limit and clear only after it returns past the limit by a
  hysteresis margin, so a value hovering at the limit does not spam open/close events.
* A reading outside the sensor's physical range is a SENSOR_FAULT (not stored as data).
* A node that has not published for `offline_after_s` seconds is OFFLINE.
"""
from dataclasses import dataclass

TEMP_HYST = 0.5     # degC
RH_HYST = 2.0       # %RH
SENSOR_TEMP_RANGE = (-40.0, 125.0)   # Si7021 / SHT3x operating range
SENSOR_RH_RANGE = (0.0, 100.0)


@dataclass(frozen=True)
class Limits:
    temp_high: float
    temp_low: float
    rh_high: float


@dataclass(frozen=True)
class Decision:
    open: tuple[str, ...]    # alert kinds to open (if not already active)
    close: tuple[str, ...]   # alert kinds to clear (if active)


def sensor_fault(temp_c: float, rh_pct: float) -> str | None:
    if not SENSOR_TEMP_RANGE[0] <= temp_c <= SENSOR_TEMP_RANGE[1]:
        return f"temperature {temp_c} C outside sensor range"
    if not SENSOR_RH_RANGE[0] <= rh_pct <= SENSOR_RH_RANGE[1]:
        return f"humidity {rh_pct} % outside sensor range"
    return None


def evaluate(temp_c: float, rh_pct: float, limits: Limits, active: set[str]) -> Decision:
    opened, closed = [], []

    def rule(kind: str, is_bad: bool, is_clear: bool):
        if kind not in active and is_bad:
            opened.append(kind)
        elif kind in active and is_clear:
            closed.append(kind)

    rule("TEMP_HIGH", temp_c >= limits.temp_high, temp_c < limits.temp_high - TEMP_HYST)
    rule("TEMP_LOW", temp_c <= limits.temp_low, temp_c > limits.temp_low + TEMP_HYST)
    rule("RH_HIGH", rh_pct >= limits.rh_high, rh_pct < limits.rh_high - RH_HYST)
    return Decision(tuple(opened), tuple(closed))


def is_offline(seconds_since_seen: float | None, offline_after_s: float) -> bool:
    return seconds_since_seen is None or seconds_since_seen > offline_after_s
