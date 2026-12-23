"""ZLEEP AI 1.4.0: one motor bed, three air mattresses and two pillows."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final, Literal

from ..codec.zleep import Advertised, Property, Value, advertised
from ..execution import LATCHED_HOLD_CEILING_MS, ExecutionCapabilities

type Side = Literal["left", "right"]


class Family(StrEnum):
    BED = "bed"
    MATTRESS = "mattress"
    PILLOW = "pillow"


class Feature(StrEnum):
    """What a device must report before the app offers it."""

    LUMBAR = "lumbar"
    MASSAGE = "massage"
    LEFT_HEAT = "left_heat"
    RIGHT_HEAT = "right_heat"
    LED = "led"
    LARGE_ADJUSTMENTS = "large_adjustments"


@dataclass(frozen=True, slots=True)
class Field:
    """A property with the type and range the app gives a reported value."""

    target: Property
    kind: type[Value] = int
    low: int | None = None
    high: int | None = None
    # What the app takes an empty value for, where it does.
    empty: Value | None = None


def _field(
    siid: int, piid: int, kind: type[Value] = int, low: int | None = None, high: int | None = None
) -> Field:
    return Field(Property(siid, piid), kind, low, high)


# Timing.
NOTIFY_SETTLE_S: Final = 0.5
WRITE_GAP_S: Final = 0.5
CLOCK_GAP_S: Final = 0.2
REPLY_TIMEOUT_S: Final = 5.0
WRITE_TIMEOUT_S: Final = 15.0
REFRESH_S: Final = 15.0
CLOCK_ATTEMPTS: Final = 3
# How many properties one read message names on a main module.
READ_SIZE: Final = 4

# One start message, then the stop message on release, without a refresh.
EXECUTION: Final = ExecutionCapabilities(hold="latched", max_hold_ms=LATCHED_HOLD_CEILING_MS)

ALARM_SLOTS: Final = 5
INFO: Final = {
    "reported_model": Property(1, 2),
    "firmware": Property(1, 4),
}
FAULT: Final = _field(2, 1)

# --- SMART BED -------------------------------------------------------------
AXES: Final = {"back": 1, "legs": 3, "lumbar": 2}
MOVE: Final = {axis: Property(11, piid) for axis, piid in AXES.items()}
STOP, UP, DOWN = 0, 1, 2
# Writing a position moves the axis there. The app writes back, legs, lumbar.
POSITION: Final = {
    "back": _field(10, 1, high=100),
    "legs": _field(10, 2, high=100),
    "lumbar": _field(10, 3, high=100),
}
PRESET: Final = _field(2, 2)
PRESETS: Final = {
    "zero_g": 1, "reading": 2, "tv": 3, "flat": 4, "anti_snore": 7,
    "memory_1": 14, "memory_2": 15, "sleep": 17, "leisure": 18,
}
MEMORY_SAVE: Final = (Property(8, 1), Property(8, 2))
LUMBAR_FITTED: Final = _field(8, 5, bool)
MASSAGE_FITTED: Final = _field(8, 6, bool)
LIGHT_ON: Final = _field(3, 1, bool)
LIGHT_MINUTES: Final = _field(3, 2, high=480)


@dataclass(frozen=True, slots=True)
class Massage:
    on: Field
    minutes: Field
    frequency: Field
    intensity: Field


MASSAGE: Final = {
    zone: Massage(
        _field(siid, 1, bool), _field(siid, 3, low=1, high=30),
        _field(siid, 4, high=3), _field(siid, 5, low=30, high=85),
    )
    for zone, siid in (("back", 4), ("legs", 5))
}
BED_RATES: Final[dict[Side, tuple[Field, Field]]] = {
    "left": (_field(6, 1), _field(6, 2)), "right": (_field(7, 1), _field(7, 2)),
}

# --- AI MATTRESS -----------------------------------------------------------
ZONES: Final = ("shoulder", "back", "waist", "hip", "legs", "feet")
FIRMNESS: Final = (10, 50)
MANUAL, AI, YOGA, TRACTION = range(4)
YOGA_MODES: Final = ("wave", "breath", "undulation")


@dataclass(frozen=True, slots=True)
class MattressSide:
    """One side's properties; ``firmness`` and ``target`` follow ``ZONES``."""

    sleep: int
    firmness: tuple[Field, ...]
    target: tuple[Field, ...]
    mode: Field
    yoga: Field
    traction: Field
    snore: Field
    temperature: Field
    heat: Field
    save_action: int
    first_alarm: int


def _mattress_side(index: int) -> MattressSide:
    return MattressSide(
        sleep=3 + index,
        firmness=tuple(_field(5, 1 + 6 * index + i, low=10, high=100) for i in range(6)),
        target=tuple(_field(5, 13 + 6 * index + i, low=10, high=50) for i in range(6)),
        mode=_field(6, 1 + 3 * index, high=3),
        yoga=_field(6, 2 + 3 * index, low=-1, high=2),
        traction=_field(6, 3 + 3 * index, low=-1, high=5),
        snore=_field(6, 7 + index, bool),
        temperature=_field(7, 1 + index, low=-50, high=100),
        heat=_field(7, 3 + index, high=50),
        save_action=1 + index,
        first_alarm=1 + ALARM_SLOTS * index,
    )


MATTRESS: Final[dict[Side, MattressSide]] = {
    "left": _mattress_side(0), "right": _mattress_side(1),
}
# Celsius. Zero switches heating off, and switching it on asks for one degree.
HEAT_RANGE: Final = (1, 50)

# --- AI PILLOW -------------------------------------------------------------
BAGS: Final = ("left", "neck", "right")
BAG_LEVEL: Final = {bag: _field(4, 1 + i, low=10, high=100) for i, bag in enumerate(BAGS)}
BAG_TARGET: Final = {bag: _field(4, 4 + i, low=10, high=60) for i, bag in enumerate(BAGS)}
BAG_RANGE: Final = (10, 60)
HEIGHTS: Final = {"low": 20, "medium": 35, "high": 50}
PILLOW_SAVE_SERVICE: Final = 4
PILLOW_MODE: Final = _field(5, 1, high=4)
PILLOW_MODES: Final = ("manual", "ai", "relaxation", "traction", "breath")
PILLOW_SNORE: Final = _field(5, 2, bool)
LED: Final = _field(7, 9, high=100)
MATTRESS_SAVE_SERVICE: Final = 5


@dataclass(frozen=True, slots=True)
class Sleep:
    """One sleeper's live readings, all in one service."""

    present: Field
    # Seconds, which the app shows as hours and minutes.
    in_bed: Field
    heart: Field
    movements: Field
    snores: Field
    breath: Field
    # The other readings count only while the monitor reports 1.
    monitor: Field

    @property
    def refreshed(self) -> tuple[Property, ...]:
        """The app's refresh order."""
        return tuple(
            item.target
            for item in (
                self.monitor, self.present, self.heart, self.breath,
                self.in_bed, self.movements, self.snores,
            )
        )


def _sleep(siid: int, heart_limit: int) -> Sleep:
    return Sleep(
        present=_field(siid, 1, bool), in_bed=_field(siid, 2, high=65535),
        heart=_field(siid, 4, high=heart_limit), movements=_field(siid, 5, high=65535),
        snores=_field(siid, 6, high=65535), breath=_field(siid, 7, high=40),
        monitor=Field(Property(siid, 8), empty=1),
    )


@dataclass(frozen=True, slots=True)
class Clock:
    offset: Property
    time: Property


@dataclass(frozen=True, slots=True, kw_only=True)
class Profile:
    """One product of the app."""

    key: str
    label: str
    programs: tuple[str, ...]
    family: Family
    clock: Clock
    alarm_service: int
    sides: tuple[Side, ...] = ()
    zones: tuple[str, ...] = ()
    sleep: Mapping[Side | None, Sleep] = field(default_factory=dict)
    large_adjustments: Field | None = None

    @property
    def alarms(self) -> dict[tuple[Side | None, int], Property]:
        """The property of every alarm, by side and one-based number."""
        sides: tuple[Side | None, ...] = self.sides or (None,)
        return {
            (side, slot): Property(self.alarm_service, slot + ALARM_SLOTS * index)
            for index, side in enumerate(sides)
            for slot in range(1, ALARM_SLOTS + 1)
        }

    @property
    def gates(self) -> tuple[Property, ...]:
        """What decides which controls the app offers."""
        if self.family is Family.BED:
            return (LUMBAR_FITTED.target, MASSAGE_FITTED.target)
        if self.family is Family.PILLOW:
            gates = [LED.target, self.sleep[None].monitor.target]
        else:
            gates = [MATTRESS[side].temperature.target for side in self.sides]
        if self.large_adjustments is not None:
            gates.append(self.large_adjustments.target)
        return tuple(gates)

    @property
    def startup(self) -> tuple[Property, ...]:
        """What one connection reads once, live values before stored settings."""
        first: list[Property] = []
        settings: list[Property] = [FAULT.target]
        if self.family is Family.BED:
            settings += [PRESET.target, LIGHT_ON.target, LIGHT_MINUTES.target]
            for massage in MASSAGE.values():
                settings += [
                    massage.on.target, massage.minutes.target,
                    massage.frequency.target, massage.intensity.target,
                ]
            settings += [item.target for item in (LUMBAR_FITTED, MASSAGE_FITTED)]
            settings += [item.target for item in POSITION.values()]
            settings += [item.target for rates in BED_RATES.values() for item in rates]
        elif self.family is Family.PILLOW:
            first += [item.target for item in (*BAG_LEVEL.values(), *BAG_TARGET.values())]
            settings += [PILLOW_MODE.target, PILLOW_SNORE.target, LED.target]
        else:
            count = len(self.zones)
            for side in self.sides:
                parts = MATTRESS[side]
                first.append(parts.mode.target)
                first += [item.target for item in parts.firmness[:count]]
                settings += [item.target for item in parts.target[:count]]
                settings += [
                    item.target
                    for item in (parts.yoga, parts.traction, parts.snore, parts.temperature, parts.heat)
                ]
        if self.large_adjustments is not None:
            settings.append(self.large_adjustments.target)
        return (*first, *settings, *self.alarms.values(), *INFO.values())

    @property
    def refresh(self) -> tuple[Property, ...]:
        """What the app reads again every 15 seconds while its live page is open."""
        if self.family is Family.PILLOW:
            sleep = self.sleep[None].refreshed
            levels = [item.target for item in BAG_LEVEL.values()]
            return (PILLOW_MODE.target, *sleep[:4], *levels, *sleep[4:])
        targets: list[Property] = []
        for side in self.sides:
            targets += self.sleep[side].refreshed
            # The A8 is read for all six zones, although it has four.
            targets += [item.target for item in MATTRESS[side].firmness]
        return (*targets, *(MATTRESS[side].mode.target for side in self.sides))


def _mattress(
    key: str, label: str, programs: tuple[str, ...], sides: tuple[Side, ...], zones: int
) -> Profile:
    return Profile(
        key=key, label=label, programs=programs, family=Family.MATTRESS,
        clock=Clock(Property(9, 4), Property(9, 2)), alarm_service=8, sides=sides,
        zones=ZONES[:zones], sleep={side: _sleep(MATTRESS[side].sleep, 100) for side in sides},
        large_adjustments=_field(9, 8, bool),
    )


def _pillow(key: str, label: str, program: str) -> Profile:
    return Profile(
        key=key, label=label, programs=(program,), family=Family.PILLOW,
        clock=Clock(Property(7, 4), Property(7, 2)), alarm_service=6,
        sleep={None: _sleep(3, 200)}, large_adjustments=_field(7, 8, bool),
    )


PROFILES: Final = {
    profile.key: profile
    for profile in (
        Profile(
            key="k1", label="SMART BED", programs=("10220005",), family=Family.BED,
            clock=Clock(Property(8, 4), Property(8, 3)), alarm_service=12,
        ),
        _mattress("a12", "AI MATTRESS-A12", ("10220001", "10230001"), ("left", "right"), 6),
        _mattress("a8", "AI MATTRESS-A8", ("10220003",), ("left", "right"), 4),
        _mattress("a6", "AI MATTRESS-A6", ("10220004",), ("left",), 6),
        _pillow("p1", "AI PILLOW", "10220002"),
        _pillow("p2", "AI PILLOW 2", "10220006"),
    )
}
CHOICES: Final = {key: profile.label for key, profile in PROFILES.items()}
MATTRESS_KEYS: Final = tuple(k for k, p in PROFILES.items() if p.family is Family.MATTRESS)
PILLOW_KEYS: Final = tuple(k for k, p in PROFILES.items() if p.family is Family.PILLOW)


def is_private(target: Property, family: Family) -> bool:
    """Whether a property carries health data, a sleep report or a device identity."""
    sleep = {Family.BED: (6, 7), Family.MATTRESS: (3, 4), Family.PILLOW: (3,)}[family]
    report = {Family.BED: 0, Family.MATTRESS: 9, Family.PILLOW: 7}[family]
    return target.siid in (1, *sleep) or target in (Property(report, 1), Property(report, 3))


def identify(
    service_data: Mapping[str, bytes] | None, manufacturer_data: Mapping[int, bytes] | None = None
) -> tuple[Profile, Advertised] | None:
    """The product a device advertises, by its program number."""
    if (record := advertised(service_data, manufacturer_data)) is None:
        return None
    profile = next((p for p in PROFILES.values() if record.program in p.programs), None)
    return None if profile is None else (profile, record)
