"""State the ZLEEP AI controllers publish."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final, Literal

from ...controller_state import StateKey
from ...profiles import zleep as app
from ..entity_specs import SleepNight

# Motor bed.
PRESET: Final = StateKey[str | None]("zleep_preset")
LIGHT_ON: Final = StateKey[bool | None]("zleep_night_light")
LIGHT_MINUTES: Final = StateKey[int | None]("zleep_night_light_minutes")
MASSAGE_ON: Final = {zone: StateKey[bool | None](f"zleep_{zone}_massage") for zone in app.MASSAGE}
MASSAGE_TIMER: Final = {
    zone: StateKey[str | None](f"zleep_{zone}_massage_timer") for zone in app.MASSAGE
}
MASSAGE_LEVEL: Final = {
    (zone, name): StateKey[int | None](f"zleep_{zone}_massage_{name}")
    for zone in app.MASSAGE
    for name in ("frequency", "intensity")
}

# Mattress, by side.
TARGET: Final = {
    (side, zone): StateKey[int | None](f"zleep_{side}_{zone}_firmness")
    for side in app.MATTRESS
    for zone in app.ZONES
}
FIRMNESS: Final = {
    (side, zone): StateKey[int | None](f"zleep_{side}_{zone}_current_firmness")
    for side in app.MATTRESS
    for zone in app.ZONES
}
MODE: Final = {side: StateKey[str | None](f"zleep_{side}_mode") for side in app.MATTRESS}
SNORE: Final = {
    side: StateKey[bool | None](f"zleep_{side}_snore_intervention") for side in app.MATTRESS
}
HEAT_ON: Final = {side: StateKey[bool | None](f"zleep_{side}_leg_heat") for side in app.MATTRESS}
HEAT_NOW: Final = {
    side: StateKey[float | None](f"zleep_{side}_leg_temperature") for side in app.MATTRESS
}
HEAT_TARGET: Final = {
    side: StateKey[float | None](f"zleep_{side}_leg_heat_target") for side in app.MATTRESS
}

# Pillow.
BAG_TARGET: Final = {bag: StateKey[int | None](f"zleep_pillow_{bag}_height") for bag in app.BAGS}
BAG_LEVEL: Final = {
    bag: StateKey[int | None](f"zleep_pillow_{bag}_current_height") for bag in app.BAGS
}
PILLOW_MODE: Final = StateKey[str | None]("zleep_pillow_mode")
PILLOW_SNORE: Final = StateKey[bool | None]("zleep_snore_intervention")
LED: Final = StateKey[int | None]("zleep_led_brightness")

LARGE_ADJUSTMENTS: Final = StateKey[bool | None]("zleep_large_adjustments")
TUNING: Final = {
    name: StateKey[int | None](f"zleep_adjustment_{name}")
    for name in ("delay", "threshold", "second_threshold")
}

# Sleep readings, by side; a pillow has one sleeper and no side.
type Sleeper = app.Side | None
SLEEPERS: Final[tuple[Sleeper, ...]] = (None, "left", "right")


def _by_sleeper[T](name: str) -> dict[Sleeper, StateKey[T]]:
    return {
        side: StateKey[T](f"zleep_{name}" if side is None else f"zleep_{side}_{name}")
        for side in SLEEPERS
    }


PRESENT: Final[dict[Sleeper, StateKey[bool | None]]] = _by_sleeper("bed_presence")
HEART: Final[dict[Sleeper, StateKey[int | None]]] = _by_sleeper("heart_rate")
BREATH: Final[dict[Sleeper, StateKey[int | None]]] = _by_sleeper("breathing_rate")
IN_BED: Final[dict[Sleeper, StateKey[int | None]]] = _by_sleeper("time_in_bed")
MOVEMENTS: Final[dict[Sleeper, StateKey[int | None]]] = _by_sleeper("body_movements")
SNORES: Final[dict[Sleeper, StateKey[int | None]]] = _by_sleeper("snore_count")



@dataclass(frozen=True, slots=True)
class Figure:
    """One sensor of a night: its report key, and what the app shows beside it."""

    kind: SleepNight | Literal["score"]
    source: str
    beside: Mapping[str, str] = field(default_factory=dict)
    enabled: bool = True


NIGHT: Final = (
    Figure("score", "sleepQualityScore", {"level": "sleepLevel"}),
    Figure("bedtime", "inbedTime", enabled=False),
    Figure("sleep_start", "asleepTime"),
    Figure("sleep_end", "awakeTime"),
    Figure("getting_up_time", "outbedTime", enabled=False),
    Figure("sleep_duration", "sleepDuration"),
    Figure("total_time_in_bed", "inbedDuration", enabled=False),
    Figure("time_to_fall_asleep", "sleepOnsetLatency", enabled=False),
    Figure("time_to_rem_sleep", "dreamLatency", enabled=False),
    Figure("deep_sleep_time", "deepSleepDuration", {"percent": "deepSleepPercent"}),
    Figure("moderate_sleep_time", "moderateSleepDuration", {"percent": "moderateSleepPercent"}),
    Figure("light_sleep_time", "lightSleepDuration", {"percent": "lightSleepPercent"}),
    Figure("rem_sleep_time", "dreamDuration", {"percent": "dreamPercent"}),
    Figure("awake_time", "soberDuration", {"percent": "soberPercent"}),
    Figure("sleep_efficiency", "sleepEfficiency"),
    Figure("times_awake", "awake_in_sleep_number", enabled=False),
    Figure("times_out_of_bed", "outbedCounts", {"percent": "outbedPercent"}, enabled=False),
    Figure(
        "average_heart_rate", "avgHR",
        {"minimum": "minHR", "maximum": "maxHR", "baseline": "standardHR"},
    ),
    Figure("heart_rate_variability", "SDNN", {"pnn50": "PNN50"}, enabled=False),
    Figure(
        "average_breathing_rate", "avgBR",
        {"minimum": "minBR", "maximum": "maxBR", "baseline": "standardBR"},
    ),
    Figure("night_body_movements", "movCounts", {"per_hour": "movFrequency"}, enabled=False),
    # The app shows a number without a scale.
    Figure("fatigue", "fatigue", enabled=False),
)


def night_key(side: Sleeper, figure: Figure, beside: str = "") -> StateKey[Any]:
    """The key of a figure or its attribute.

    "sleep_report" in it keeps the value out of diagnostics.
    """
    parts = ("zleep", side, "sleep_report", figure.kind, beside)
    return StateKey("_".join(part for part in parts if part))


# Stored alarms: the time, and what else the alarm holds as attributes.
ALARM: Final[dict[tuple[Sleeper, int], StateKey[str | None]]] = {
    (side, slot): StateKey[str | None](
        f"zleep_alarm_{slot}" if side is None else f"zleep_{side}_alarm_{slot}"
    )
    for side in SLEEPERS
    for slot in range(1, app.ALARM_SLOTS + 1)
}
ALARM_ENABLED: Final = {
    key: StateKey[bool | None](f"{name}_enabled") for key, name in ALARM.items()
}
ALARM_DAYS: Final = {
    key: StateKey[tuple[str, ...] | None](f"{name}_weekdays") for key, name in ALARM.items()
}
ALARM_ACTION: Final = {
    key: StateKey[str | None](f"{name}_wake_action") for key, name in ALARM.items()
}
