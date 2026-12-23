"""King Care live values. Alarm times and sleep records never become state."""

from __future__ import annotations

from dataclasses import replace
from typing import Final

from homeassistant.components.sensor import SensorDeviceClass

from ...codec import king_care as wire
from ...controller_state import StateKey, StateUpdate
from ...profiles import king_care as app
from ..entity_specs import ControllerStateBinarySensorSpec, ControllerStateSensorSpec


def _zone(zone: str) -> str:
    return f"{app.ZONES[zone]}_" if zone else ""


ZONES: Final = ("", *app.ZONES)
SLEEPERS: Final = "LR"

COMBINED: Final = StateKey[bool | None]("king_care_combined")
FIRMNESS: Final = {
    (s, z): StateKey[int | None](f"king_care_{name}_{_zone(z)}firmness")
    for s, name in app.SIDES.items()
    for z in ZONES
}
SAVED: Final = {key: StateKey[int | None](f"{name}_saved") for key, name in FIRMNESS.items()}
ADJUSTING: Final = {
    s: StateKey[bool | None](f"king_care_{name}_adjusting") for s, name in app.SIDES.items()
}
ADJUST_STEP: Final = {
    s: StateKey[int | None](f"king_care_{name}_adjusting_progress")
    for s, name in app.SIDES.items()
}
RELAX: Final = {s: StateKey[str | None](f"king_care_{n}_relax") for s, n in app.SIDES.items()}
MINUTES: Final = {
    s: StateKey[str | None](f"king_care_{n}_relax_time") for s, n in app.SIDES.items()
}
RELIEF: Final = {s: StateKey[str | None](f"king_care_{n}_relief") for s, n in app.SIDES.items()}
FAST: Final = {s: StateKey[bool | None](f"king_care_{app.SIDES[s]}_relax_fast") for s in SLEEPERS}
CHECK: Final = {s: StateKey[bool | None](f"king_care_{app.SIDES[s]}_check") for s in SLEEPERS}
CARE: Final = {
    (s, p): StateKey[str | None](f"king_care_{app.SIDES[s]}_{p}_care")
    for s in SLEEPERS
    for p in app.PARTS
}
CARE_DONE: Final = {key: StateKey[int | None](f"{name}_round") for key, name in CARE.items()}
CARE_TOTAL: Final = {key: StateKey[int | None](f"{name}_rounds") for key, name in CARE.items()}
# The rounds a new care program gets. Choosing them sends nothing.
ROUNDS: Final = {
    s: StateKey[str | None](f"king_care_{app.SIDES[s]}_care_rounds") for s in SLEEPERS
}
MOTION: Final = {
    (s, p): StateKey[str | None](f"king_care_{app.SIDES[s]}_{p}_motion")
    for s in SLEEPERS
    for p in app.PARTS
}
LEVEL: Final = {
    (s, p): StateKey[int | None](f"king_care_{app.SIDES[s]}_{p}_level")
    for s in SLEEPERS
    for p in app.PARTS
}
FLAT: Final = {s: StateKey[bool | None](f"king_care_{app.SIDES[s]}_flat") for s in SLEEPERS}
FLAT_STEP: Final = {
    s: StateKey[int | None](f"king_care_{app.SIDES[s]}_flat_progress") for s in SLEEPERS
}
FLAT_LEFT: Final = {
    s: StateKey[int | None](f"king_care_{app.SIDES[s]}_flat_remaining") for s in SLEEPERS
}
PRESSURE: Final = {
    (s, z): StateKey[float | None](f"king_care_{app.SIDES[s]}_{name}_pressure")
    for s in SLEEPERS
    for z, name in app.ZONES.items()
}
RESETTING: Final = StateKey[bool | None]("king_care_resetting")
RESET_STEP: Final = StateKey[int | None]("king_care_reset_progress")
VERSION: Final = StateKey[str | None]("king_care_version")
ALARMS: Final = StateKey[int | None]("king_care_alarm_count")
WAKING: Final = {s: StateKey[bool | None](f"king_care_{app.SIDES[s]}_waking") for s in SLEEPERS}
WAKING_STEP: Final = {
    s: StateKey[int | None](f"king_care_{app.SIDES[s]}_waking_progress") for s in SLEEPERS
}

_CARE_PARTS: Final = {letters: part for part, letters in wire.CARE.items()}
_POSTURE_PARTS: Final = {letters: part for part, letters in wire.POSTURE.items()}


def name(key: str, model: app.Model) -> str:
    """A mattress for one sleeper has no side in its entity names."""
    return key.replace("king_care_left_", "king_care_") if model.single else key


def _int(value: object) -> int | None:
    return value if type(value) is int else None


def updates(reply: wire.Reply, model: app.Model) -> list[StateUpdate]:
    """The values one reply changes, for the sides this mattress has."""
    op, side, value = reply
    if side and side not in model.sides:
        return []
    match op, value:
        case "CP", (level, bool() as adjusting, step):
            return [
                FIRMNESS[side, ""](_int(level)),
                ADJUSTING[side](adjusting),
                ADJUST_STEP[side](_int(step)),
            ]
        case "CS" | "CW" | "CH" | "CC", (level, adjusting):
            found: list[StateUpdate] = []
            if level is not None:
                found.append(FIRMNESS[side, op[1]](_int(level)))
            if isinstance(adjusting, bool):
                found.append(ADJUSTING[side](adjusting))
            return found
        case "CZ", tuple() as digits:
            found = []
            for i, s in enumerate(wire.SIDES):
                if s not in model.sides:
                    continue
                found.extend(
                    FIRMNESS[s, zone](_int(digits[i * 4 + j]) or None)
                    for j, zone in enumerate(wire.ZONE_LETTERS)
                )
                found.append(ADJUSTING[s](digits[12 + i] == 1))
            return found
        case "UM" | "US" | "UW" | "UH" | "UC", int() as level:
            return [SAVED[side, "" if op == "UM" else op[1]](level)]
        case "RR", (str() as status, _raw):
            return [RELAX[side](status)]
        case "RS", int() as minutes:
            return [MINUTES[side](str(minutes))]
        case "RX", (bool() as left, bool() as right):
            return [] if model.single else [FAST["L"](left), FAST["R"](right)]
        case "BS", str() as relief:
            return [RELIEF[side](relief)]
        case "LT", bool() as on:
            return [CHECK[side](on)]
        case "IN", (step, resetting):
            found = [RESET_STEP(_int(step))]
            if isinstance(resetting, bool):
                found.append(RESETTING(resetting))
            return found
        case "OS", bool() as combined:
            return [] if model.single else [COMBINED(combined)]
        case "PR", tuple() as columns:
            return [
                PRESSURE[side, zone]((_int(column) or 0) / 100)
                for zone, column in zip(app.ZONES, columns, strict=True)
            ]
        case "VER", str() as version:
            return [VERSION(version)]
        case "AM", (bool() as waking, percent):
            return [WAKING[side](waking), WAKING_STEP[side](_int(percent))]
    if not model.posture:
        return []
    match op, value:
        case "WC" | "WA" | "WB", (str() as status, done, total):
            part = side, _CARE_PARTS[op]
            return [
                CARE[part](status),
                CARE_DONE[part](_int(done)),
                CARE_TOTAL[part](_int(total)),
            ]
        case "SH" | "SW" | "SL", (motion, level):
            part = side, _POSTURE_PARTS[op]
            # BEREX leaves the level out while the part moves.
            found = [] if level is None else [LEVEL[part](_int(level))]
            if isinstance(motion, str):
                found.append(MOTION[part](motion))
            return found
        case "SF", (bool() as running, percent):
            return [FLAT[side](running), FLAT_STEP[side](_int(percent))]
        case "PTR", int() as seconds if side:
            return [FLAT_LEFT[side](seconds)]
    return []


def sensors(model: app.Model) -> tuple[ControllerStateSensorSpec, ...]:
    specs = [ControllerStateSensorSpec(VERSION, VERSION, VERSION, "mdi:chip")]
    if model.comfort:
        specs.append(ControllerStateSensorSpec(ALARMS, ALARMS, ALARMS, "mdi:alarm"))
    for side in model.sleepers if model.comfort else "":
        # The app shows these columns without a unit.
        specs.extend(
            ControllerStateSensorSpec(
                PRESSURE[side, zone],
                PRESSURE[side, zone],
                PRESSURE[side, zone],
                "mdi:gauge",
                suggested_display_precision=1,
            )
            for zone in app.ZONES
        )
    for side in model.sides:
        relax = RELAX[side]
        if model.comfort:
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
        specs.extend(
            ControllerStateSensorSpec(
                SAVED[side, zone], SAVED[side, zone], SAVED[side, zone], "mdi:bookmark"
            )
            for zone in model.zones
        )
    if model.posture:
        for side in model.sleepers:
            for part in app.PARTS:
                care, level = CARE[side, part], LEVEL[side, part]
                specs.append(
                    ControllerStateSensorSpec(
                        care,
                        care,
                        care,
                        "mdi:human-handsdown",
                        attribute_keys=(CARE_DONE[side, part], CARE_TOTAL[side, part]),
                        entity_registry_enabled_default=True,
                        entity_category=None,
                    )
                )
                specs.append(
                    ControllerStateSensorSpec(
                        level,
                        level,
                        level,
                        "mdi:human-handsup",
                        entity_registry_enabled_default=True,
                        entity_category=None,
                    )
                )
            step, left = FLAT_STEP[side], FLAT_LEFT[side]
            specs.append(ControllerStateSensorSpec(step, step, step, "mdi:progress-clock"))
            specs.append(
                ControllerStateSensorSpec(
                    left,
                    left,
                    left,
                    "mdi:timer-outline",
                    native_unit_of_measurement="s",
                    device_class=SensorDeviceClass.DURATION,
                )
            )
    return tuple(replace(spec, translation_key=name(spec.key, model)) for spec in specs)


def flags(model: app.Model) -> tuple[ControllerStateBinarySensorSpec, ...]:
    return tuple(
        ControllerStateBinarySensorSpec(
            key,
            name(key, model),
            key,
            icon,
            attribute_keys=(step,),
            entity_registry_enabled_default=True,
            entity_category=None,
        )
        for key, step, icon in (
            (RESETTING, RESET_STEP, "mdi:bed"),
            *((ADJUSTING[side], ADJUST_STEP[side], "mdi:bed") for side in model.sides),
            *((WAKING[side], WAKING_STEP[side], "mdi:alarm") for side in model.sleepers),
        )
    )
