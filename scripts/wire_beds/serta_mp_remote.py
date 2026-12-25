"""Serta MP Remote 1.1 (com.ore.serta330), final repair 007, BLE P1 only.

E-gatt and E-state-handles select the last FFE9 and FFE4 independently.
E-build, E-angle, E-timing, E-notification and E-state-memory supply the
keys, pulse tables and 16-byte observer. Services, properties, starting
posture, travel, timing of status samples, timer change and link loss are
synthetic. The app leaves the platform write mode unchanged. No preset
angles, motor feedback for tilt/lumbar or rename acknowledgement are assumed.
"""

from __future__ import annotations

import asyncio
import struct

from scripts.wire_calls import method, steps

from . import Notify, Recipe, Route

_WRITE = "0000ffe9-0000-1000-8000-00805f9b34fb"
_STATUS = "0000ffe4-0000-1000-8000-00805f9b34fb"
_HELD = {1, 2, 4, 8, 0x10, 0x20, 0x40, 0x80, 0x2000, 0x4000, 0x08001000}
_SINGLE = {0x100, 0x400, 0x800, 0x1000, 0x8000, 0x800000, 0x1000000, 0x8000000}
# fmt: off
_HEAD = (
    0, 336, 532, 714, 918, 1108, 1309, 1508, 1712, 1915, 2132, 2324, 2537, 2748, 2981,
    3197, 3435, 3663, 3913, 4151, 4386, 4649, 4884, 5158, 5393, 5669, 5917, 6192, 6461, 6748,
    7023, 7296, 7575, 7851, 8146, 8409, 8708, 9018, 9295, 9591, 9889, 10173, 10475, 10772,
    11075, 11357, 11655, 11940, 12241, 12520, 12760, 13116, 13413, 13701, 14015, 14286,
    14581, 14859, 15147, 15430, 15500,
)
_FOOT = (
    0, 663, 935, 1206, 1471, 1730, 1987, 2260, 2517, 2767, 3051, 3329, 3583, 3843, 4097,
    4365, 4623, 4895, 5145, 5425, 5668, 5938, 6185, 6455, 6689, 6951, 7199, 7443, 7703,
    7943, 8193, 8435, 8674, 8918, 9146, 9379, 9625, 9859, 10089, 10304, 10551, 10774,
    11004, 11211, 11453, 11667,
)
# fmt: on


class SertaMP:
    def __init__(self, write_service: str) -> None:
        self.write_service = write_service
        self.subscribed = False
        self.held = 0
        self._moved_at = 0
        self._angles = [0, 0]
        self._timer = 0xFF
        self._samples: list[asyncio.TimerHandle] = []

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if uuid == _WRITE and service != self.write_service:
            raise ValueError("MP Remote did not use the last FFE9 handle")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self._cancel_target()
            self.held = 0
            self.subscribed = False
        elif action == "subscribe" and uuid == _STATUS and not self.subscribed:
            self.subscribed = True
            # Parser vectors: bit 5 rejects the high-angle sample even at startup.
            notify(_STATUS, bytes.fromhex("0000008c3c932d000000000000200100"))
            self._report(notify, 0)
        elif action == "before":
            if self.held:
                raise ValueError("MP Remote hold crossed a command boundary without release")
        elif action == "write" and uuid == _WRITE and self.subscribed:
            self._write(data, now_ms, notify)
        else:
            raise ValueError("MP Remote requires the FFE4 subscription and FFE9 writer")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if sum(data) & 255 != 255:
            raise ValueError("invalid MP Remote checksum")
        if len(data) == 8 and data[:3] == b"\xe5\xfe\x16":
            key = int.from_bytes(data[3:7], "little")
            if self.held and key not in (0, self.held):
                raise ValueError("MP Remote changed keys before release")
            if key in _HELD or key == 0:
                self._cancel_target()
                self._move(key, now_ms, notify)
            elif key == 0x200:
                self._timer = 2
                self._report(notify, 0)
            elif key not in _SINGLE:
                raise ValueError("unknown MP Remote key")
        elif self.held:
            raise ValueError("MP Remote command before release")
        elif len(data) == 8 and data[:3] == b"\xe5\xfe\x17":
            self._pulse(*struct.unpack_from("<HH", data, 3), notify)
        elif not (len(data) == 18 and data[:2] == b"\xef\x02" and data[2] and not data[16]):
            raise ValueError("unknown MP Remote frame")

    def _move(self, key: int, now_ms: int, notify: Notify) -> None:
        # Synthetic travel is one degree per 200 ms across successive refreshes.
        moving = self.held or key
        if moving in (1, 2, 4, 8):
            axis = int(moving in (4, 8))
            if not self.held:
                self._moved_at = now_ms
            steps = (now_ms - self._moved_at) // 200
            self._moved_at += 200 * steps
            delta = steps if moving in (1, 4) else -steps
            self._angles[axis] = min((60, 45)[axis], max(0, self._angles[axis] + delta))
            if steps or key != self.held:
                self._report(notify, (1 << axis) if key else 0)
        self.held = key

    def _cancel_target(self) -> None:
        for sample in self._samples:
            sample.cancel()
        self._samples.clear()

    def _pulse(self, head: int, foot: int, notify: Notify) -> None:
        if head == foot == 0x8000:
            raise ValueError("missing MP Remote pulse target")
        target = [
            old if pulse == 0x8000 else table.index(pulse)
            for old, pulse, table in zip(self._angles, (head, foot), (_HEAD, _FOOT), strict=True)
        ]
        self._cancel_target()
        if 0x8000 in (head, foot):
            self._angles = target
            self._report(notify, 0)
            return

        # Recall progress is enabled locally after 1500 ms. Exercise equality
        # while the moving bits are still set, followed by a stationary sample.
        flags = sum(1 << i for i in range(2) if self._angles[i] != target[i])
        loop = asyncio.get_running_loop()

        def reached() -> None:
            self._angles = target
            self._report(notify, flags)

        self._samples = [
            loop.call_later(1.6, self._report, notify, flags),
            loop.call_later(1.8, reached),
            loop.call_later(1.9, self._report, notify, 0),
        ]

    def _report(self, notify: Notify, flags: int) -> None:
        head, foot = self._angles
        # The parser complements high-bit words. Use the report's inverted zero.
        pulses = struct.pack("<HH", _HEAD[head] or 0xFFFF, _FOOT[foot] or 0xFFFF)
        notify(_STATUS, bytes(3) + pulses + bytes(6) + bytes((flags, self._timer, 0)))

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared and error == "ValueError":
            if name == "sync_clock" and detail == "This bed has no clock":
                return "MP Remote P1 has no clock command."
            if (
                name == "stop_wake_routine"
                and detail == "This bed's alarm cannot be dismissed from Home Assistant"
            ):
                return "MP Remote P1 has no alarm or dismissal command."
        return None


def build(route: Route) -> Recipe | None:
    roles = {
        uuid: service
        for service, chars in route.layout.get("services", {}).items()
        for uuid in chars
    }
    if (
        route.bed_type != "serta_mp_remote"
        or route.variant not in (None, "auto")
        or route.entry_data.get("product_type", "standard") != "standard"
        or not {_WRITE, _STATUS} <= roles.keys()
    ):
        return None
    return Recipe(
        SertaMP(roles[_WRITE]),
        lease_control="head_up",
        renew=(1200, 800),
        loss_after_ms=155,
        extra={
            "stop:after_recall": steps(method("preset_flat"), method("stop_all")),
            "memory:observe": method("preset_memory", 1),
            "target:head": {
                **method("set_motor_position", "back", 15),
                "before": {"wait_ms": 2000},
            },
            "target:foot": method("set_motor_position", "legs", 35),
            # An angle edit holds locally. Its release is a target, not a zero key.
            **{
                f"edit:{end}": {
                    "move": method("hold_control", f"head_target_{direction}", 30000),
                    "mode": "stream",
                    "resource": "motion",
                    "action": direction,
                    "lease": end,
                    "duration_ms": duration,
                    "ceiling_ms": 30000,
                    "end_after_ms": 350,
                }
                for end, direction, duration in (("expire", "up", 350), ("stop", "down", 1000))
            },
            "after_edit:stop": method("stop_all"),
            "rename:limit": method("rename_device", "ABCDEFGHIJKLMN"),
            "rename:accent": method("rename_device", "é"),
            "rename:surrogate": method("rename_device", "😀"),
            "fault:link_loss": method("hold_control", "head_down", 1000),
            "after_reconnect:foot": method("hold_control", "foot_down", 300),
        },
    )
