"""SleepyQ's published values. Rates and pressures are live readings, never logged."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Final

from ...alarm import WEEKDAYS
from ...controller_state import StateKey, StateUpdate
from ...profiles import sleepyq as app
from ..entity_specs import (
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    sleep_rate_sensor_spec,
)

CHILD: Final = StateKey[bool | None]("sleepyq_child_mode")
PRIVACY: Final = StateKey[bool | None]("sleepyq_privacy")
SNORING: Final = StateKey[bool | None]("sleepyq_anti_snore_active")
EXPERIENCE: Final = StateKey[bool | None]("sleepyq_extra_pressure")
FIRMNESS: Final = {
    (s, z): StateKey[int | None](f"sleepyq_{s}_{z}_firmness") for s in app.SIDES for z in app.ZONES
}
PRESSURE: Final = {
    (s, z): StateKey[int | None](f"sleepyq_{s}_{z}_pressure") for s in app.SIDES for z in app.ZONES
}
AUTOMATIC: Final = {s: StateKey[str | None](f"sleepyq_{s}_automatic") for s in app.SIDES}
ADJUSTING: Final = {s: StateKey[bool | None](f"sleepyq_{s}_adjusting") for s in app.SIDES}
STRENGTH: Final = {s: StateKey[str | None](f"sleepyq_{s}_snore_strength") for s in app.SIDES}
SENSITIVITY: Final = {
    s: StateKey[int | None](f"sleepyq_{s}_snore_sensitivity") for s in app.SIDES
}
DURATION: Final = {s: StateKey[str | None](f"sleepyq_{s}_snore_duration") for s in app.SIDES}
ALARMS: Final = {s: StateKey[int | None](f"sleepyq_{s}_alarms") for s in app.SIDES}
WAKE_STRENGTH: Final = StateKey[str | None]("sleepyq_wake_strength")
TOP_UP: Final = StateKey[str | None]("sleepyq_top_up")
TOP_UP_DAYS: Final = StateKey[list[str] | None]("sleepyq_top_up_days")
HEART: Final = {s: StateKey[int | None](f"sleepyq_{s}_heart_rate") for s in app.SIDES}
BREATH: Final = {s: StateKey[int | None](f"sleepyq_{s}_breathing_rate") for s in app.SIDES}
MAINBOARD: Final = StateKey[str | None]("sleepyq_mainboard_version")
BLUETOOTH: Final = StateKey[str | None]("sleepyq_bluetooth_version")

# Readings that mean nothing once the link that reported them is gone.
LIVE: Final = (*PRESSURE.values(), *ADJUSTING.values(), *HEART.values(), *BREATH.values())


def unsided(key: str, split: bool) -> str:
    """A bed whose two sides share one setting shows it without a side."""
    return key if split else key.replace("sleepyq_left_", "sleepyq_")


def rates(left: tuple[int, int] | None, right: tuple[int, int] | None) -> Iterator[StateUpdate]:
    """Heart and breathing rate a side. Zero means nobody to measure."""
    for side, values in zip(app.SIDES, (left, right), strict=True):
        if values is not None:
            yield HEART[side](values[0] or None)
            yield BREATH[side](values[1] or None)


def modes(value: int) -> tuple[StateUpdate, ...]:
    known = value in range(5)
    return (
        CHILD(value == app.Mode.CHILD if known else None),
        PRIVACY(value in (app.Mode.PRIVACY, app.Mode.ANTI_SNORE_PRIVACY) if known else None),
        SNORING(value in (app.Mode.ANTI_SNORE, app.Mode.ANTI_SNORE_PRIVACY) if known else None),
    )


def top_up(hour: int, minute: int, days: int) -> tuple[StateUpdate, ...]:
    if hour > 23 or minute > 59:
        return TOP_UP(None), TOP_UP_DAYS(None)
    return (
        TOP_UP(f"{hour:02}:{minute:02}" if days else "off"),
        TOP_UP_DAYS([day for bit, day in enumerate(WEEKDAYS) if days >> bit & 1]),
    )


def snore(side: str, value: app.codec.Snore, name: str | None) -> tuple[StateUpdate, ...]:
    """Zero strength shows as Low and zero time as 5 minutes, and both are sent so."""
    strength, sensitivity, seconds = value
    levels = app.snore_strengths(name)
    return (
        STRENGTH[side](
            next((label for label, sent in levels.items() if sent == (strength or app.DEFAULT_SNORE[0])), None)
        ),
        SENSITIVITY[side](sensitivity),
        DURATION[side](
            next((label for label, sent in app.DURATIONS.items() if sent == (seconds or app.DEFAULT_SNORE[2])), None)
        ),
    )


def sensors(
    *, plain: bool, split: bool, lift: bool, zones: tuple[str, ...]
) -> Iterator[ControllerStateSensorSpec]:
    yield ControllerStateSensorSpec(
        TOP_UP, TOP_UP, TOP_UP, "mdi:air-filter", attribute_keys=(TOP_UP_DAYS,)
    )
    for side in app.SIDES:
        sided = "left" if side == "left" else "right"
        yield sleep_rate_sensor_spec("heart_rate", HEART[side], HEART[side], sided)
        yield sleep_rate_sensor_spec("breathing_rate", BREATH[side], BREATH[side], sided)
    if plain:
        if lift:
            key = STRENGTH["left"]
            name = unsided(key, False)
            yield ControllerStateSensorSpec(key, name, key, "mdi:account-voice")
        return
    for side in app.SIDES:
        yield ControllerStateSensorSpec(
            AUTOMATIC[side],
            AUTOMATIC[side],
            AUTOMATIC[side],
            "mdi:auto-fix",
            entity_registry_enabled_default=True,
            entity_category=None,
        )
        for zone in zones:
            key = PRESSURE[side, zone]
            yield ControllerStateSensorSpec(key, key, key, "mdi:gauge")
    if lift:
        for side in app.SIDES if split else app.SIDES[:1]:
            key = ALARMS[side]
            yield ControllerStateSensorSpec(key, unsided(key, split), key, "mdi:alarm")
    for key in (MAINBOARD, BLUETOOTH):
        yield ControllerStateSensorSpec(key, key, key, "mdi:chip")


def flags(*, plain: bool, lift: bool) -> Iterator[ControllerStateBinarySensorSpec]:
    if lift:
        yield ControllerStateBinarySensorSpec(SNORING, SNORING, SNORING, "mdi:account-voice")
    if not plain:
        for key in ADJUSTING.values():
            yield ControllerStateBinarySensorSpec(
                key,
                key,
                key,
                "mdi:bed",
                entity_registry_enabled_default=True,
                entity_category=None,
            )
