"""Smartlife live values. Keep private records out of Home Assistant state."""

from __future__ import annotations

from datetime import time
from typing import Final

from ...codec import smartlife as wire
from ...controller_state import StateKey, StateUpdate
from ...profiles import smartlife as app
from ..entity_specs import (
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    SleepShare,
    SleepSide,
    sleep_share_sensor_spec,
)

MODE: Final = StateKey[bool | None]("smartlife_combined")
SPEED: Final = StateKey[bool | None]("smartlife_fast")
CALIBRATION: Final = StateKey[bool | None]("smartlife_calibrating")
VERSION: Final = StateKey[str | None]("smartlife_firmware")
ALARMS: Final = StateKey[int | None]("smartlife_alarm_count")
WORKING: Final = {
    s: StateKey[bool | None](f"smartlife_{name}_adjusting") for s, name in app.SIDES.items()
}
RELAX: Final = {
    s: StateKey[str | None](f"smartlife_{name}_relaxation") for s, name in app.SIDES.items()
}
DURATION: Final = {
    s: StateKey[str | None](f"smartlife_{name}_minutes") for s, name in app.SIDES.items()
}
RELIEF: Final = {
    s: StateKey[str | None](f"smartlife_{name}_relief") for s, name in app.SIDES.items()
}
CHECK: Final = {s: StateKey[bool | None](f"smartlife_{app.SIDES[s]}_check") for s in "LR"}
CHECK_TIME: Final = {s: StateKey[str | None](f"smartlife_{app.SIDES[s]}_check_time") for s in "LR"}
FIRMNESS: Final = {
    (s, z): StateKey[int | None](f"smartlife_{name}_{zone}firmness")
    for s, name in app.SIDES.items()
    for z, zone in (("", ""), *((z, name + "_") for z, name in app.ZONES.items()))
}
SAVED: Final = {key: StateKey[int | None](f"{value}_memory") for key, value in FIRMNESS.items()}
# The order the parser reports today's figures in.
SLEEP_SHARES: Final[tuple[SleepShare, ...]] = (
    "sleep_score",
    "deep_sleep",
    "light_sleep",
    "tossing",
)
SLEEP: Final = {
    (s, share): StateKey[int | None](f"smartlife_{app.SIDES[s]}_{share}")
    for s in "LR"
    for share in SLEEP_SHARES
}
SLEEP_RATING: Final = {
    s: StateKey[str | None](f"smartlife_{app.SIDES[s]}_sleep_rating") for s in "LR"
}
PRESSURE: Final = {
    (s, z): StateKey[float | None](f"smartlife_{app.SIDES[s]}_{zone}_pressure")
    for s in "LR"
    for z, zone in app.ZONES.items()
}


def updates(
    op: str, side: str, value: wire.Reading, active: str, matched: bool
) -> list[StateUpdate]:
    if op == "FV" and isinstance(value, str):
        return [VERSION(value)]
    if op == "IN" and isinstance(value, bool):
        return [CALIBRATION(value)]
    if op == "RX" and isinstance(value, bool):
        return [SPEED(value)]
    if op == "OS" and isinstance(value, bool):
        return [MODE(value)]
    if op == "LT":
        if isinstance(value, time):
            return [CHECK_TIME[side](value.strftime("%H:%M"))]
        if isinstance(value, bool):
            return [CHECK[side](value)]
    if isinstance(value, tuple) and not isinstance(value[0], int):
        return []
    if isinstance(value, tuple):
        digits = [d for d in value if isinstance(d, int)]
        if op == "PR":
            return [PRESSURE[side, z](d / 100) for z, d in zip(app.ZONES, digits, strict=True)]
        if op in ("UZ", "CZ"):
            result: list[StateUpdate] = []
            for i, s in enumerate(app.SIDES):
                if s not in active and not matched:
                    continue
                if op == "UZ":
                    result.append(SAVED[s, ""](digits[i] or None))
                    levels, keys = digits[3:], SAVED
                else:
                    result.append(WORKING[s](bool(digits[12 + i])))
                    levels, keys = digits, FIRMNESS
                result.extend(
                    keys[s, z](levels[i * 4 + j] or None) for j, z in enumerate(app.ZONES)
                )
            return result
        if side in active:
            zone = "" if op == "CP" else op[1]
            return [FIRMNESS[side, zone](digits[0] or None), WORKING[side](bool(digits[1]))]
    if side in active:
        if op == "RR" and isinstance(value, str):
            return [RELAX[side](value)]
        if op == "RS" and isinstance(value, int):
            return [DURATION[side](str(value))]
        if op == "BS" and isinstance(value, int):
            return [RELIEF[side](app.RELIEF[value])]
    return []


def sleep(side: str, *values: int) -> list[StateUpdate]:
    """Rate a night as the iOBED app does. It shows no data as zeros or below."""
    good = values[0] >= 60
    known = good or (values[0] >= 0 and any(v > 0 for v in values[1:]))
    return [
        SLEEP_RATING[side](("good" if good else "poor") if known else None),
        *(
            SLEEP[side, share](value if known else None)
            for share, value in zip(SLEEP_SHARES, values, strict=True)
        ),
    ]


def sleep_sensors(profile: app.Profile) -> tuple[ControllerStateSensorSpec, ...]:
    names: dict[str, SleepSide] = {"L": "left", "R": "right"}
    return tuple(
        sleep_share_sensor_spec(
            share,
            SLEEP[side, share],
            SLEEP[side, share],
            names[side],
            attribute_keys=(SLEEP_RATING[side],) if share == "sleep_score" else (),
        )
        for side in profile.sides
        for share in SLEEP_SHARES
    )


def sensors(profile: app.Profile) -> tuple[ControllerStateSensorSpec, ...]:
    specs = [
        ControllerStateSensorSpec(key, key, key, icon)
        for key, icon in ((VERSION, "mdi:chip"), (ALARMS, "mdi:alarm"))
    ]
    specs.extend(
        ControllerStateSensorSpec(
            key,
            key,
            key,
            "mdi:gauge",
            native_unit_of_measurement="psi",
            suggested_display_precision=1,
        )
        for key in PRESSURE.values()
        if not profile.mobile
    )
    for side in profile.sides:
        relax = RELAX[side]
        specs.append(
            ControllerStateSensorSpec(
                relax,
                relax,
                relax,
                "mdi:spa",
                entity_registry_enabled_default=True,
                entity_category=None,
            )
        )
        for zone in () if profile.mobile else "SWHC" if not profile.cow else ("", *app.ZONES):
            key = SAVED[side, zone]
            specs.append(ControllerStateSensorSpec(key, key, key, "mdi:bookmark"))
        if not profile.cow:
            check = CHECK_TIME[side]
            specs.append(ControllerStateSensorSpec(check, check, check, "mdi:clock-outline"))
    return tuple(specs)


def flags(profile: app.Profile) -> tuple[ControllerStateBinarySensorSpec, ...]:
    activity = tuple(
        ControllerStateBinarySensorSpec(
            key, key, key, "mdi:bed", entity_registry_enabled_default=True, entity_category=None
        )
        for key in (CALIBRATION, *(WORKING[s] for s in profile.sides))
    )
    if profile.cow:
        return (*activity, ControllerStateBinarySensorSpec(MODE, MODE, MODE, "mdi:bed"))
    return activity
