"""Clarity, Jerome's and Remedy 1.0.1, August 2026 reports.

The com.okin.bedding package suffixes are customaticclarity,
customaticjeromes and customaticremedy.

Each app's motor page ORs direction bits, then writes zero on release. The
independent memory page ends by dropping its refresh. There is no command
notification parser. DIS values, read denial, ATT properties and loss are
synthetic. The same identity deliberately appears on all three app routes.
"""

from __future__ import annotations

from scripts.wire_calls import cover, method, steps

from . import Notify, ReadDenied, Recipe, Route

BED_TYPES = ("customatic_clarity", "customatic_jeromes", "customatic_remedy")
_SERVICE = "62741523-52f9-8864-b1ab-3b3a8d65950b"
_WRITE = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_DIS = "0000180a-0000-1000-8000-00805f9b34fb"
_FIRMWARE = "00002a26-0000-1000-8000-00805f9b34fb"
_INFO = {
    "00002a29-0000-1000-8000-00805f9b34fb": b"Test Bedding",
    "00002a27-0000-1000-8000-00805f9b34fb": b"HW-1",
    "00002a28-0000-1000-8000-00805f9b34fb": b"SW-2",
    _FIRMWARE: b"FW-3",
    "00002a24-0000-1000-8000-00805f9b34fb": b"Demo Base",
}
_MEMORY = 0x08000000 | 0x1000 | 0x8000 | 0x80000000 | 0x4000  # Flat, ZG, Anti, Program, Incline


class Customatic:
    loss_deadline_ms = 220

    def __init__(self, app: str, *, deny_firmware_once: bool = False) -> None:
        self.app = app
        self.deny_firmware_once = deny_firmware_once
        self.motion = 0
        self.pulses = 0
        self.lost_back_up = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_back_up = self.motion == 1 and self.pulses == 1
            self.motion = self.pulses = 0
        elif action == "write" and uuid == _WRITE:
            if len(data) != 6 or data[:2] != b"\x04\x02":
                raise ValueError("Expected a six-byte Customatic command")
            self._write(int.from_bytes(data[2:]))
        elif self.motion:
            raise ValueError("Customatic motor stream ended without zero")
        elif action == "read" and uuid in _INFO:
            if uuid == _FIRMWARE and self.deny_firmware_once:
                self.deny_firmware_once = False
                raise ReadDenied("Firmware revision temporarily unavailable")
            return _INFO[uuid]
        elif action != "before":
            raise ValueError(f"Unexpected Customatic {action} on {uuid}")
        return b""

    def _write(self, mask: int) -> None:
        if not mask:
            self.motion = self.pulses = 0
            return
        # During overlap, a partial release leaves the remaining axes running.
        motors = 0x3F if self.app == "customatic_remedy" else 0x0F
        if not mask & ~motors and not any(mask & pair == pair for pair in (3, 12, 48)):
            self.motion = mask
            self.pulses += 1
            return
        if self.motion:
            raise ValueError("Customatic motor release missing before another key")
        if self.app == "customatic_jeromes":
            if mask in (0x10000000, 0x08000000):  # Fresh and restored Flat
                return
        elif mask == 0x20000 or not mask & ~_MEMORY:
            return
        raise ValueError(f"Invalid {self.app} control mask {mask:08x}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.app == "customatic_remedy"
            and self.lost_back_up
            and name == "fault:link_loss"
            and error == "ConnectionError"
            and detail == "Customatic requires discovered GATT services"
        ):
            return "The link dropped after the first back-up pulse."
        if declared or error != "ValueError":
            return None
        if self.app != "customatic_remedy" and (
            (
                name in {"lumbar_up", "lumbar_down"}
                and detail == "Unsupported axis or opposing directions on the same motor"
            )
            or (name == "lumbar_stop" and detail == "This bed has no lumbar control")
        ):
            return "Only Remedy has a lumbar motor."
        if (
            self.app == "customatic_jeromes"
            and name == "lights_toggle"
            and detail == "Jerome's profile has no light control"
        ):
            return "Jerome's has no light key."
        if (
            name == "memory_recall_1"
            and detail
            == "This bed has no numbered memory positions. Use its preset buttons instead"
        ) or (
            name == "memory_program_1" and detail == "Use the bed's save buttons to save a position"
        ):
            return "None of these three apps has numbered memory slots."
        return None


def build(route: Route) -> Recipe | None:
    """Only the selected app determines the available keys."""
    props = route.layout.get("properties", {})
    if (
        route.bed_type not in BED_TYPES
        or route.variant not in (None, "auto")
        or route.layout.get("services") != {_SERVICE: [_WRITE], _DIS: list(_INFO)}
        or props.get(_WRITE)
        not in (["write"], ["write-without-response"], ["write", "write-without-response"])
        or any(props.get(uuid) != ["read"] for uuid in _INFO)
    ):
        return None
    extra = {
        "device_info:cached": method("refresh_device_info", only_if_missing=True),
        "stop:running_flat": steps(method("preset_flat"), method("stop_all")),
        "overlap:back_and_legs": {
            "overlap": [
                {"motor": "back", "action": "up", "at_ms": 0, "duration_ms": 300},
                {"motor": "legs", "action": "up", "at_ms": 80, "duration_ms": 400},
            ]
        },
    }
    remedy = route.bed_type == "customatic_remedy"
    if remedy:
        extra["fault:link_loss"] = cover("back", "open")
        extra["after_reconnect:lumbar"] = cover("lumbar", "open")
    return Recipe(
        bed=Customatic(route.bed_type, **route.receiver_options),
        extra=extra,
        lease_control="back_up",
        renew=(1200, 800),
        loss_after_ms=50 if remedy else None,
    )
