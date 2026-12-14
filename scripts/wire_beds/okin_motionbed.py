"""OKIN Motion Bed 1.0 (2), accepted report com.okin.motionbed-1.0-2026-11-12-queue001.

Frames, checksum and roles come from the report's command table (E03-E05),
GATT table (E07-E08), manual refresh and release STOP (E09) and preset
toggle (E10, audit001 repair). The header-only E2FE16 notification is an
opaque report fixture (E11, E21). Its delivery at subscription and the link
fault are synthetic. Motion and preset bookkeeping tracks requests without
assuming travel, timeout, light polarity or acknowledgement.
"""

from __future__ import annotations

from . import Notify, Recipe, Route

_SIG = "-0000-1000-8000-00805f9b34fb"
WRITE = "0000ffe9" + _SIG
NOTIFY = "0000ffe4" + _SIG
_OPAQUE_NOTIFICATION = bytes.fromhex("e2fe16")

# Parameter at offset 6 by group byte at offset 3, from the exhaustive command table.
MANUAL = {
    0x01: "back_up",
    0x02: "back_down",
    0x05: "middle_up",
    0x0A: "middle_down",
    0x04: "legs_up",
    0x08: "legs_down",
}
PRESET = {0x02: "flat", 0x01: "zero_g", 0x04: "memory_1", 0x06: "memory_2"}
SAVE = {0x14: 1, 0x16: 2}


class OkinMotionBed:
    loss_deadline_ms = 7

    def __init__(self) -> None:
        self.subscribed = False
        self.motion: str | None = None
        self.preset: str | None = None
        self.light: int | None = None
        self.saved: set[int] = set()
        self.log: list[tuple[int, str]] = []

    def respond(
        self,
        action: str,
        uuid: str,
        data: bytes,
        now_ms: int,
        notify: Notify,
    ) -> bytes:
        if action == "subscribe":
            if uuid != NOTIFY:
                raise ValueError("OKIN Motion Bed subscribes on FFE4 only")
            self.subscribed = True
            notify(NOTIFY, _OPAQUE_NOTIFICATION)
            return b""
        if action in {"before", "disconnect"}:
            if action == "disconnect":
                self.subscribed = False
                self.motion = self.preset = None
            return b""
        if action != "write":
            raise ValueError(f"unexpected OKIN Motion Bed GATT operation: {action}")
        # The app writes once the characteristics are assigned; no subscription barrier.
        if uuid != WRITE:
            raise ValueError("OKIN Motion Bed commands go to FFE9")
        if len(data) != 8 or data[:3] != b"\xe5\xfe\x16" or data[4:6] != b"\0\0":
            raise ValueError(f"not an OKIN Motion Bed frame: {data.hex()}")
        if sum(data) & 0xFF != 0xFF:
            raise ValueError(f"bad complement checksum: {data.hex()}")
        self.log.append((now_ms, self._apply(data[3], data[6])))
        return b""

    def _apply(self, group: int, value: int) -> str:
        if group == 0x00 and value == 0x00:
            self.motion = None
            return "release"
        if group == 0x00 and value in MANUAL:
            # A new direction replaces the previous one without a STOP (E09).
            self.motion = MANUAL[value]
            return self.motion
        if group == 0x21 and value == 0x00:
            self.preset = None
            return "preset_stop"
        if group == 0x21 and value in PRESET:
            self.preset = PRESET[value]
            return self.preset
        if group == 0x20 and value in SAVE:
            self.saved.add(SAVE[value])
            return f"save_{SAVE[value]}"
        if group == 0x31 and value in {0, 1}:
            self.light = value
            return f"light_{value}"
        raise ValueError(f"unknown OKIN Motion Bed command {group:02x}/{value:02x}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            name == "fault:link_loss"
            and error == "ConnectionError"
            and detail == "GATT link lost during write"
        ):
            return "The injected disconnect interrupted the initial hold write before delivery."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "okin_motionbed" or route.variant is not None:
        return None
    return Recipe(
        OkinMotionBed(),
        renew=(1200, 800),
        loss_after_ms=3,
        extra={
            "fault:link_loss": {"method": "hold_control", "args": ["back_up", 1000], "kwargs": {}},
            "after_reconnect:hold": {
                "method": "hold_control",
                "args": ["back_up", 500],
                "kwargs": {},
            },
        },
    )
