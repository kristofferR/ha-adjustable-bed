"""Decoded ZXA feedback. Every field belongs to one subscription."""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass, field
from typing import Final

from ...controller_state import StateKey, StateUpdate
from ...profiles.cnzxa import SCENES
from ..entity_specs import SleepSide

STATUS: Final = StateKey[str]("cnzxa_status")
PRESSURE: Final = StateKey[dict[str, object]]("cnzxa_sleep_data_pressure")
SETTINGS: Final = StateKey[dict[str, object]]("cnzxa_sleep_data_settings")
WAKE: Final = StateKey[str]("cnzxa_wake")
WAKE_DAYS: Final = StateKey[tuple[str, ...]]("cnzxa_wake_days")
WAKE_KIND: Final = StateKey[str | None]("cnzxa_wake_type")
REPORT: Final = StateKey[str]("cnzxa_sleep_report")
SCORE: Final = StateKey[int | None]("cnzxa_sleep_score")
SIDES: Final[tuple[SleepSide, ...]] = (None, "left", "right")
PRESENCE: Final = {s: StateKey[bool | None](f"cnzxa_{s or 'bed'}_presence") for s in SIDES}
HEART: Final = {s: StateKey[int | None](f"cnzxa_{s or 'bed'}_heart_rate") for s in SIDES}
BREATH: Final = {s: StateKey[int | None](f"cnzxa_{s or 'bed'}_breathing_rate") for s in SIDES}
VITALS: Final = {s: StateKey[dict[str, int]](f"cnzxa_{s or 'bed'}_sleep_data") for s in SIDES}
SELECT: Final = {
    s: StateKey[str | None](f"cnzxa_{s}")
    for s in (
        "zone",
        "partition",
        "heat",
        "frequency",
        "area",
        "timer",
        "activity",
        "sore_interval",
        "waist",
        "automatic",
        "left_timer",
        "right_timer",
    )
}
NUMBER: Final = {s: StateKey[int | None](f"cnzxa_{s}") for s in ("strength", "cycles", "intensity")}
SWITCH: Final = {
    s: StateKey[bool | None](f"cnzxa_{s}") for s in ("snore", "get_up", "automatic_air", "realtime")
}


def word(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset : offset + 2], "little")


def surface(data: bytes, offset: int, waist: int) -> list[float]:
    a, b, c, d, e = struct.unpack_from(">5H", data, offset)
    if waist not in (1, 2, 3):
        return [a, b, c, d, e]
    peak = max((c, d, e)[waist - 1 :])
    return [a, (b, c, d)[waist - 1], peak, peak / 2]


def history(data: bytes, waist: int) -> dict[str, object]:
    result: dict[str, object] = {}
    for offset, key in ((10, "before"), (28, "after")):
        result[key] = {
            "surface": surface(data, offset, waist),
            "air": [v / 1000 for v in struct.unpack_from(">4h", data, offset + 10)],
        }
    return result


def decimal(value: int) -> int | None:
    text = f"{value:02x}"
    return int(text) if text.isdecimal() else None


@dataclass(slots=True)
class Air:
    occupied: bool
    status: int
    mode: int
    waist: int
    strength: int
    auto: bool
    flat: bool
    keep: bool
    activity: bool
    interval: int | None
    before: int
    cycles: int
    firmware: int
    progress: int
    flat_time: int
    pressure: dict[str, object]
    settings: dict[str, object]

    @classmethod
    def parse(cls, data: bytes, prior: int = 0) -> Air:
        flags = int.from_bytes(data[36:38])
        waist = data[53].bit_length() or prior
        gas = [
            max(0, v if v <= 32767 else v - 65535) / 1000
            for v in struct.unpack_from("<4H", data, 20)
        ]
        return cls(
            bool(data[33] & 1),
            data[52],
            data[34],
            waist,
            data[54],
            bool(data[33] & 4),
            bool(data[33] & 8),
            bool(flags & 4),
            len(data) > 63 and data[63] == 1,
            decimal(data[65]) if len(data) > 65 else None,
            data[66] if len(data) > 66 else 0,
            data[67] if len(data) > 67 else 0,
            data[10] * 1000 + data[11],
            data[60],
            int.from_bytes(data[55:57]),
            {
                "air": gas,
                "surface": surface(data, 42, waist),
                "waist": waist or None,
                "pose": data[59],
            },
            {
                "remember": bool(flags & 2),
                "waist_enabled": data[61] == 1 if len(data) > 61 else None,
                "get_up": decimal(data[64]) if len(data) > 64 else None,
                "sore_remaining": int.from_bytes(data[86:88]) if len(data) >= 88 else None,
            },
        )

    @property
    def label(self) -> str:
        if self.status == 2 and self.mode in (4, 5):
            return "Fine adjustment"
        return {
            1: "Flat",
            2: "Adjusting",
            3: "Adjusted",
            5: "Flattening",
            6: "Flat",
            7: "Fine adjustment",
        }.get(self.status, "Unknown")


@dataclass(slots=True)
class Dual:
    occupied: bool
    status: int
    mode: int
    waist: int
    strength: int
    auto: bool
    flat: bool
    keep: bool
    activity: bool
    interval: int | None
    progress: int
    flat_time: int
    pressure: dict[str, object]
    selected: int
    queued: str | None = None

    @classmethod
    def parse(cls, data: bytes) -> Dual:
        flags = word(data, 28)
        pressure: dict[str, object] = {"resistance": 1000 - 1000 * math.sqrt(word(data, 11) / 4000)}
        pressure["air"] = [
            min(1000, (v - 65535 if v > 32767 else v) / 21)
            for v in struct.unpack_from("<HH", data, 13)
        ]
        if len(data) >= 46:
            pressure["before_after"] = [
                min(1000, v / 21) if v <= 32767 else 0 for v in struct.unpack_from("<4H", data, 38)
            ]
        pressure["action"] = {0: "idle", 1: "inflating", 2: "suction", 3: "venting"}.get(data[21])
        return cls(
            data[22] == 1,
            data[23],
            data[24],
            data[27],
            data[30] & 15,
            bool(flags & 4),
            bool(flags & 2),
            data[30] >> 4 == 1,
            bool(flags & 32),
            word(data, 33) if len(data) >= 35 else None,
            data[25],
            word(data, 31),
            pressure,
            data[26],
        )

    @property
    def label(self) -> str:
        return {
            1: "Unadjusted",
            2: "Adjusting",
            3: "Adjusted",
            4: "Raised",
            5: "Flattening",
            6: "Flat",
            7: "Fine adjustment",
        }.get(self.status, "Unknown")

    def decision(self, action: str) -> str:
        active = (
            self.status == 5 if action == "flat" else self.mode == {"fit": 2, "traction": 3}[action]
        )
        return "stop" if active else "cancel" if self.queued == action else "start"


def queue(data: bytes) -> tuple[int, str | None]:
    mask = (data[35] & 3 if data[36] in (1, 2) else 0) or data[45]
    return mask, {1: "flat", 2: "fit", 3: "traction"}.get(
        data[44], {1: "inflate", 2: "suction"}.get(data[42])
    )


def heat(data: bytes, monitor: bool) -> tuple[int, int, dict[str, object]]:
    special = 5 if monitor else 4
    raw = data[35]
    level = special if data[43] == 1 else raw if raw in (1, 2, 3) else 0
    return (
        level,
        -1 if raw in (0, special) else word(data, 41),
        {
            "pressure": list(struct.unpack_from("<12H", data, 10)),
            "temperature": data[34],
            "target": data[36],
            "waist_percent": data[37],
            "leg_percent": data[38],
            "threshold": data[44],
            "connected": data[45] == 1,
            "board": list(data[46:48]),
            "fault": {0: "none", 1: "detached", 2: "overheat", 3: "overcurrent"}.get(data[61])
            if not monitor
            else None,
        },
    )


@dataclass(slots=True)
class Sleeper:
    occupied: bool | None = None
    empty_since: float | None = None

    def read(
        self, data: bytes, side: SleepSide, now: float, *, debounce: bool = False, big: bool = False
    ) -> list[StateUpdate]:
        if not data or (debounce and len(data) < 4):
            return []
        if data[0] == 0 and self.occupied and debounce:
            if self.empty_since is None:
                self.empty_since = now
            if now - self.empty_since >= 10:
                self.occupied = False
        elif data[0] in (0, 1):
            self.occupied = bool(data[0])
            self.empty_since = None
        else:
            self.empty_since = None
            return [HEART[side](None), BREATH[side](None)]
        fields = {
            "stability": (1, 1),
            "power": (4, 2),
            "movement": (6, 1),
            "sound": (7, 2),
            "snore": (9, 1),
            "pressure": (10, 1 if big else 2),
        }
        extra = {
            key: int.from_bytes(data[i : i + n], "big" if big else "little")
            for key, (i, n) in fields.items()
            if i < len(data) and (not debounce or i + n <= len(data))
        }
        return [
            PRESENCE[side](self.occupied),
            HEART[side](data[2] if self.occupied and len(data) > 2 else None),
            BREATH[side](data[3] if self.occupied and len(data) > 3 else None),
            VITALS[side](extra),
        ]


@dataclass(slots=True)
class Frame:
    scene: int | None = None
    saved: str = "sleep"
    massage: bool | None = None
    angles: dict[str, int] = field(default_factory=dict)
    pending: dict[str, int] = field(default_factory=dict)
    last_angles: float = float("-inf")
    pressed: float = float("-inf")
    waking: bool = False
    mattress: dict[str, tuple[int, int]] = field(default_factory=dict)

    def invalidate_positions(self) -> None:
        self.angles.clear()
        self.pending.clear()
        self.last_angles = float("-inf")

    @property
    def selection(self) -> str | None:
        if self.scene in (0x13, 0x14):
            return None
        return next(
            (k for k, (_, a, b, c) in SCENES.items() if self.scene in (a, b, c)), self.saved
        )

    @property
    def running(self) -> bool:
        return self.scene == 0x13 or any(self.scene == v[1] for v in SCENES.values())

    def massage_active(self, p2: bool) -> bool | None:
        return False if p2 and self.scene == 0x11 else self.massage

    def read(self, data: bytes, now: float) -> dict[str, object]:
        self.scene = data[68]
        self.waking = data[75] > 0
        if data[69]:
            self.invalidate_positions()
        elif now - self.pressed >= 3:
            self.pending.clear()
            self.last_angles = now
            self.angles = dict(
                zip(("back", "legs", "lumbar"), struct.unpack_from("<3H", data, 62), strict=True)
            )
        values: dict[str, object] = {
            "remaining": word(data, 70),
            "temperature_remaining": list(data[72:74]),
            "waking": self.waking,
            "motor_running": bool(data[69]),
        }
        for index, (side, offset) in enumerate((("left", 10), ("right", 36)), 76):
            mode = data[index] if len(data) > index else 0
            self.mattress[side] = (data[offset], mode)
            pressures = []
            for start in range(offset + 2, offset + 26, 8):
                a, b, c, d = struct.unpack_from("<4H", data, start)
                pressures.extend(min(n, 1000) / 10 if n >= 50 else 0 for n in (b, a, c, d))
            values[side] = {
                "status": {
                    1: "Flattening",
                    2: "Flat",
                    3: "Adjusting",
                    4: "Adjusted",
                    5: "Fine adjustment",
                }.get(data[offset]),
                "progress": data[offset + 1],
                "pressure": pressures,
                "mode": mode,
            }
        return values
