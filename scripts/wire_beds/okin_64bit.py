"""Legacy OKIN 64-bit receiver, Nordic UART and Custom OKIN.

Adjustable bed (com.okin.bedding.adjustbed 1.2.1, corrected P1/P3) supplies
the common key bytes and endpoints. The legacy profile in docs/beds/okin-nframe.md
and tests/okin_nframe_vectors.py adds numbered recall, discrete lights and wave
step. It uses finite taps, independent of the Android app's gesture schedule.

Custom startup comes from the Resident Adjustable Base iPhone capture on Nectar
Premier in that guide and tests/test_okin_64bit.py. Assume a bonded, encrypted
link. The session gate, held key and loss timing are synthetic. Neither route
decodes positions or clock replies, so the receiver sends no invented status.
"""

from __future__ import annotations

from datetime import datetime

from scripts.wire_calls import cover

from . import FiniteProbe, Notify, Recipe, Route

_NORDIC = (
    "6e400001-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400003-b5a3-f393-e0a9-e50e24dcca9e",
)
_CUSTOM = (
    "62741523-52f9-8864-b1ab-3b3a8d65950b",
    "62741525-52f9-8864-b1ab-3b3a8d65950b",
    "62741625-52f9-8864-b1ab-3b3a8d65950b",
)
_QUERY = bytes.fromhex("0802e18001")
_STOP = bytes.fromhex("08020000000000000000")
_MOTORS = {bytes.fromhex("0802000000") + bytes([key]) + bytes(4) for key in (1, 2, 4, 8, 16, 32)}
_PRESSES = {
    "08020800000000000000",  # Flat
    "08020000100000000000",
    "08020000200000000000",
    "08020000400000000000",
    "08020000800000000000",
    "08020002000000000000",  # Light toggle
    "08020000010000000000",  # Massage
    "080200000c0000000000",
    "08020180000000000000",
    # Legacy-only actions outside the Android app's reachable controls.
    "08020001000000000000",
    "08020004000000000000",
    "08020000000000000040",
    "08020000000000000080",
    "08021000000000000000",
}


class Okin64Bit:
    loss_deadline_ms = 214  # The third pulse finds the link gone.

    def __init__(self, *, custom: bool) -> None:
        self.custom = custom
        self.writer = (_CUSTOM if custom else _NORDIC)[1]
        self.subscribed = False
        self.pending: tuple[bytes, ...] | None = None if custom else ()
        self.motor: bytes | None = None
        self.lost_motor: bytes | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_motor = self.motor
            self.motor = None
            self.pending = None if self.custom else ()
            self.subscribed = False
        elif action == "subscribe" and self.custom and uuid == _CUSTOM[2] and not self.subscribed:
            self.subscribed = True
        elif action == "before":
            if self.motor:
                raise ValueError("OKIN motor command ended without STOP")
            if self.pending != ():
                raise ValueError("Incomplete Resident startup")
        elif action == "write" and uuid == self.writer:
            if self.pending != ():
                self._startup(data)
            elif data == _STOP:
                self.motor = None
            elif self.motor and self.motor != data:
                raise ValueError("OKIN key changed before STOP")
            elif data in _MOTORS:
                self.motor = data
            elif data.hex() not in _PRESSES:
                raise ValueError("Unknown OKIN 64-bit key")
        else:
            raise ValueError(f"Unexpected OKIN {action} on {uuid}")
        return b""

    def _startup(self, data: bytes) -> None:
        if not self.subscribed:
            raise ValueError("Resident startup requires subscription")
        if self.pending is None:
            if len(data) != 9 or data[:3] != b"\xe7\x80\x01":
                raise ValueError("Expected Resident UTC clock")
            year, month, day, hour, minute, second = data[3:]
            datetime(1900 + year, 1 + month, day, hour, minute, second)
            self.pending = (data, _QUERY, _QUERY)
        elif data != self.pending[0]:
            raise ValueError("Resident startup writes out of order")
        else:
            self.pending = self.pending[1:]

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.custom
            and name == "fault:link_loss"
            and self.lost_motor == bytes.fromhex("08020000000100000000")
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The synthetic link loss interrupts the head-up stream before its third pulse."
        if (
            not declared
            and name in {"memory_program_1", "memory_program_2"}
            and error == "ServiceValidationError"
            and detail == "Contract Test Bed does not support saving memory presets."
        ):
            return "Legacy numbered slots support recall only. Android programs named presets."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "okin_64bit" or route.variant not in (None, "auto", "nordic", "custom"):
        return None
    custom = route.variant == "custom"
    service, tx, rx = _CUSTOM if custom else _NORDIC
    props = route.layout.get("properties", {})
    mode = "write" if custom else "write-without-response"
    if (
        not {tx, rx} <= set(route.layout.get("services", {}).get(service, ()))
        or mode not in props.get(tx, props.get("*", (mode,)))
        or "notify" not in props.get(rx, props.get("*", ("notify",)))
    ):
        return None
    return Recipe(
        Okin64Bit(custom=custom),
        finite=FiniteProbe(cover("back", "open"), 450, 250),
        extra={
            "fault:link_loss": cover("back", "open"),
            "after_reconnect:back_down": cover("back", "close"),
        }
        if custom
        else {},
        loss_after_ms=165 if custom else None,
    )
