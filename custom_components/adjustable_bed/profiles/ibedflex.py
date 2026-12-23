"""iBedFLEX 3.2.2, BlueTec 3.2.6, Rezet 1.0.0 and NGmatt 1.2.1: types, arrangements, firmness.

The apps share one code base. BlueTec knows the most Bluetooth names. Rezet has its own
tubes and levels for two of them.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Final

from ..codec import aireloom_adapt as wire
from ..codec.auto_pilot_2 import legacy_progress
from ..codec.auto_pilot_2 import status as sensor_status
from ..execution import ExecutionCapabilities

# Settings outside the shared keys.
CONF_LAYOUT: Final = "ibedflex_layout"
CONF_USER_CODE: Final = "ibedflex_user_code"

LEVELS: Final = ("supersoft", "very_soft", "soft", "medium", "firm", "extra_firm")
ZONES: Final = 6
# The first two tubes of a side run longer than the rest. A negative value is seconds.
_DEFLATE: Final = ((-10, -6), (-6, -3))

# Seconds.
BEFORE_FIRMNESS: Final = 1.5
FIRST_REPLY: Final = 15
WORKING: Final = 750
WORKING_SHORT: Final = 15
# Reports that the mattress accepted a firmness frame or is still working on it.
_ACCEPTED, _PART_ONE, _ZONE_PROGRESS, _PART_TWO, _ACK = 0x00, 0xE4, 0xE5, 0xE6, 0xF0
PROGRESS_REPORTS: Final = frozenset({_PART_ONE, _ZONE_PROGRESS, _PART_TWO})
WORKING_REPORTS: Final = PROGRESS_REPORTS | {_ACCEPTED, _ACK}
FAILED: Final = 0xE3
# The third session state of the tube status.
STATES_RECORDING: Final = 2

TEST_STARTED, TEST_PROGRESS, TEST_ZONES, TEST_ENDED, TEST_FAILED = 0xA0, 0xA2, 0xC0, 0xC2, 0xFF


@dataclass(frozen=True, slots=True)
class Model:
    title: str
    # Exact Bluetooth names of this type. Any other name is the first type.
    names: tuple[str, ...]
    # The four pressures in millibar, after the two timed levels.
    pressures: tuple[int, int, int, int]
    # Lowest measured pressure per target before the app refills a zone, then its default.
    refill: tuple[int, int, int, int, int]
    # Zones of one side the app writes and shows, counted from the head.
    zones: int = ZONES
    live_zones: int = ZONES
    refills: bool = True
    # The app copies one side to the other on its default type only.
    copies: bool = False
    # Twelve tubes in the status frame, or two motion sensors.
    tube_status: bool = True
    # False where the frame is cut to its first four bytes, which hold no firmness.
    firmness: bool = True

    def frame_values(self, levels: tuple[int, ...]) -> tuple[int, ...]:
        """One side's six tube values. Tubes this type lacks stay 0."""
        return tuple(
            0
            if zone >= self.zones
            else (*(row[int(zone > 1)] for row in _DEFLATE), *self.pressures)[level]
            for zone, level in enumerate(levels)
        )


MODELS: Final = {
    "NGmatt": Model(
        "12 tubes, such as Smart Pro (Bluetooth name NGmatt or any other)",
        ("NGmatt", "RZT-4V", "RZT-6V", "RZT-12", "ERA-TP", "WTC-00", "WTC-04", "BCG"),
        (10, 30, 70, 127),
        (6, 22, 40, 80, 2),
        copies=True,
    ),
    "NGM-LC": Model(
        "4 tubes, such as Smart (Bluetooth name NGM-LC)",
        ("NGM-LC",),
        (15, 30, 70, 126),
        (10, 25, 40, 80, 7),
        zones=2,
        live_zones=2,
    ),
    # The app draws no tubes for this type, but writes all of them.
    "NGM-WF": Model(
        "Bluetooth name NGM-WF, RZT-TP, WTC-01, WTC-02 or WTC-03",
        ("NGM-WF", "RZT-TP", "WTC-01", "WTC-02", "WTC-03"),
        (15, 30, 70, 126),
        (0, 0, 0, 0, 0),
        live_zones=0,
        refills=False,
    ),
    "wtc_x": Model(
        "Bluetooth name WTC-X1, X2, X2V, X5, X6A, X6B, X61B or X6BT",
        ("WTC-X1", "WTC-X2", "WTC-X2V", "WTC-X5", "WTC-X6A", "WTC-X6B", "WTC-X61B", "WTC-X6BT"),
        (10, 30, 70, 127),
        (0, 0, 0, 0, 0),
        live_zones=0,
        refills=False,
        copies=True,
        tube_status=False,
    ),
    # Their motion sensor board takes the sleeping arrangement, but no firmness.
    "wtc_x_readings": Model(
        "Bluetooth name WTC-X0A, X3, X3V, X3H, X4A or X4B (readings only, no firmness)",
        ("WTC-X0A", "WTC-X3", "WTC-X3V", "WTC-X3H", "WTC-X4A", "WTC-X4B"),
        (0, 0, 0, 0),
        (0, 0, 0, 0, 0),
        live_zones=0,
        refills=False,
        tube_status=False,
        firmness=False,
    ),
}


@dataclass(frozen=True, slots=True)
class App:
    """What one app offers. The protocol variant chooses it."""

    label: str
    models: Mapping[str, Model]
    # NGmatt has the air leak test in its code, but no way to start it.
    leak_test: bool = True


# Outside the first two types, Rezet and NGmatt show status and sleep on web pages, and so
# never offer a refill. They still read the pressures over Bluetooth to calibrate a sleeper,
# except on Rezet's RZT-TP.
APPS: Final = {
    "auto": App("iBedFLEX and BlueTec", MODELS),
    "rezet": App(
        "Rezet app (tube mattress)",
        {
            "NGmatt": MODELS["NGmatt"],
            "NGM-LC": MODELS["NGM-LC"],
            "NGM-WF": Model(
                "12 tubes with Wi-Fi (Bluetooth name NGM-WF)",
                ("NGM-WF",),
                (10, 30, 70, 127),
                (0, 0, 0, 0, 0),
                refills=False,
                copies=True,
            ),
            "RZT-TP": Model(
                "4 tubes with Wi-Fi (Bluetooth name RZT-TP)",
                ("RZT-TP",),
                (15, 30, 70, 126),
                (0, 0, 0, 0, 0),
                zones=2,
                live_zones=0,
                refills=False,
            ),
        },
    ),
    "ngmatt": App(
        "NGmatt / Affinity app (tube mattress)",
        {
            "NGmatt": MODELS["NGmatt"],
            "NGM-LC": MODELS["NGM-LC"],
            "NGM-WF": replace(MODELS["NGM-WF"], live_zones=ZONES),
        },
        leak_test=False,
    ),
}


def app_for(variant: object) -> App:
    return APPS.get(str(variant), APPS["auto"])


# BlueTec finds these by name alone, in any case. The rest need the mattress service.
FOUND_BY_NAME: Final = frozenset(
    {"WTC-04", "BCG", *MODELS["wtc_x"].names, *MODELS["wtc_x_readings"].names}
)


@dataclass(frozen=True, slots=True)
class Layout:
    title: str
    # Sides a firmness frame can address, and the sides this mattress reports.
    sides: tuple[str, ...]
    reports: tuple[str, ...]
    # Ends a sleep session, by side. A single bed ends both.
    sessions: tuple[str, ...]
    mode: int = 0xAF

    @property
    def two_sided_test(self) -> bool:
        return self is not LAYOUTS["single"]


# The app's six modes. Its two "both sides" modes differ only in the side it preselects.
LAYOUTS: Final = {
    "one_sleeper": Layout(
        "One sleeper across both sides (140 cm or wider)",
        ("both",),
        ("left", "right"),
        ("both",),
        mode=0xBF,
    ),
    "left": Layout("Two sleepers: control the left side only", ("left",), ("left",), ("left",)),
    "right": Layout("Two sleepers: control the right side only", ("right",), ("right",), ("right",)),
    "two_sleepers": Layout(
        "Two sleepers: control both sides",
        ("both", "left", "right"),
        ("left", "right"),
        ("both", "left", "right"),
    ),
    "single": Layout("Single mattress (120 cm or narrower)", ("left",), ("left",), ("both",)),
}
REFILL_MODE: Final = 0x0F


def _half(side: str) -> range:
    return range(ZONES) if side == "left" else range(ZONES, 2 * ZONES)


@dataclass(frozen=True, slots=True)
class Mattress:
    model: Model
    layout: Layout
    leak_test: bool = True
    execution: ExecutionCapabilities = field(default_factory=ExecutionCapabilities)

    @property
    def zones(self) -> range:
        """The span of tubes that belongs to this mattress's sides."""
        halves = [_half(side) for side in self.layout.reports]
        return range(halves[0].start, halves[-1].stop)

    @property
    def live(self) -> tuple[int, ...]:
        """Tubes whose pressure the app shows."""
        return tuple(i for i in self.zones if i % ZONES < self.model.live_zones)

    def firmness(self, side: str, levels: tuple[int, ...]) -> bytes:
        """Set one side or both. The side left alone is sent as zeros."""
        half = self.model.frame_values(levels)
        return self.frame(
            tuple(
                value
                for name in ("left", "right")
                for value in (half if side in (name, "both") else (0,) * ZONES)
            )
        )

    def frame(self, values: tuple[int, ...]) -> bytes:
        return wire.profile(self.layout.mode, values)

    @property
    def arrangement(self) -> bytes:
        """The sleeping arrangement alone, with no firmness for any tube."""
        frame = self.frame((0,) * 2 * ZONES)
        return frame if self.model.firmness else frame[:4]

    def level(self, side: str, targets: tuple[wire.Value, ...]) -> str | None:
        """The one level every zone of ``side`` is set to, or None."""
        if len(targets) != 2 * ZONES:
            return None
        halves = {
            tuple(
                targets[i].value if i % ZONES < self.model.zones else 0
                for i in _half(name)
            )
            for name in (("left", "right") if side == "both" else (side,))
        }
        for number, name in enumerate(LEVELS):
            if halves == {self.model.frame_values((number,) * ZONES)}:
                return name
        return None

    def refill(self, targets: tuple[wire.Value, ...], pressures: tuple[int, ...]) -> bytes | None:
        """Refill the zones that lost air, or None when none did."""
        values = [0] * (2 * ZONES)
        if not self.model.refills or len(targets) != len(values):
            return None
        limits = dict(zip(self.model.pressures, self.model.refill, strict=False))
        for i in self.live:
            target = targets[i]
            if (
                target.unit == "mb"
                and target.value > 0
                and pressures[i] < limits.get(target.value, self.model.refill[-1])
            ):
                values[i] = target.value
        return wire.profile(REFILL_MODE, tuple(values)) if any(values) else None

    def copied(self, side: str, targets: tuple[wire.Value, ...]) -> bytes | None:
        """Give the other half the firmness of ``side``, which is left as it is."""
        if len(targets) != 2 * ZONES:
            return None
        half = tuple(targets[i].value for i in _half(side))
        if not any(half):
            return None
        empty = (0,) * ZONES
        return self.frame(empty + half if side == "left" else half + empty)


def model_for(name: str | None, models: Mapping[str, Model] = MODELS) -> str:
    """The app's type for a Bluetooth name. BlueTec decides where only it knows the name."""
    return next((key for key, model in models.items() if name in model.names), "NGmatt")


def motion_status(data: bytes) -> wire.Status | None:
    """The status of a mattress with two motion sensors, in the shape of the tube one."""
    if (sample := sensor_status(data, angles=True)) is None:
        return None
    left, right = sample.presence
    return wire.Status(
        pressures=(0,) * 2 * ZONES,
        presence=(right, left),
        states=(
            STATES_RECORDING * sample.sessions[0],
            STATES_RECORDING * sample.sessions[1],
        ),
        occupied=0,
        movement=0b1111 * sample.moving[0] | (0b1111 << ZONES) * sample.moving[1],
        since_movement=sample.last_movement,
    )


def firmware(data: bytes) -> tuple[str, str]:
    """Main and valve board versions, from either form of the version bytes."""
    if (data[0] <= 1 or data[0] >= 63) and not 49 <= data[1] < 128:
        return wire.dotted(data), "-"
    main = f"{data[0] >> 4}.{data[0] & 15}.{data[1]}"
    if len(data) < 3:
        return main, "-"
    valve = data[2]
    return main, f"{valve & 63}.{valve >> 6}" if valve >> 6 else str(valve)


def default_code(address: str) -> str:
    """The code the app tries when none is saved, from the mattress address."""
    n = [int(digit, 16) for digit in address if digit in "0123456789abcdefABCDEF"]
    if len(n) != 12:
        raise ValueError
    digits = ((n[i] + n[i + 4] + n[11 - i]) & 15 for i in range(4))
    return "".join(str(digit - 10 if digit >= 10 else digit) for digit in digits)


def valid_code(code: object) -> bool:
    return isinstance(code, str) and len(code) == 4 and code.isascii() and code.isdecimal()


def progress(data: bytes, previous: int) -> int:
    """The app's progress bar after one report."""
    match data[1]:
        case tag if tag == _ACK:
            return previous or 5
        case tag if tag == _ZONE_PROGRESS:
            return legacy_progress(data, previous) or previous
        case tag if tag == _PART_TWO:
            return previous + 5 if previous < 95 else previous
    return previous


def leak_result(zones: bytes) -> str:
    """The app's verdict, in which a later zone replaces an earlier one's."""
    result = "passed"
    for status in zones:
        if status & 1 or status == 2:
            result = "fault"
        elif status == 4:
            result = "leak"
        elif status == 8:
            result = "sensor_fault"
        elif status:
            result = "fault"
    return result
