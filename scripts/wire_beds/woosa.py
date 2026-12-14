"""Woosa Sleep 1.1.9 P1 receiver, from frozen com.sn.woosa report C01–C61/N01–N07.

The service, properties, response timing, link loss and persistence are synthetic.
The app targets FFE1 without a service predicate and has no position reports.
Brightness starts at V-LIGHT-10. Timed ON synthetically resumes the last
nonzero level. A saved preset only becomes visible when queried. A01 and
A02 share one leg-down/Flat literal.
"""

from __future__ import annotations

from itertools import batched

from scripts.wire_calls import Description, method, press, steps

from . import Notify, Recipe, Route

BED_TYPES = ("solace",)
CHARACTERISTIC = "0000ffe1-0000-1000-8000-00805f9b34fb"

_CLOCK = bytes.fromhex("ffffffff01000111")
_ALARM = bytes.fromhex("ffffffff01000213")
_ALARM_QUERY = bytes.fromhex("ffffffff01000a0b0f2104")
_LIGHT_QUERY = bytes.fromhex("ffffffff050005ff23c728")
_STOP = bytes.fromhex("ffffffff0500000000d700")
_MOTION = {0x03, 0x04, 0x06, 0x08}  # 08 is shared by leg-down and Flat.

# C03–C06 map query frames to N04 preset presence selectors.
_PRESET_QUERY = {
    bytes.fromhex(frame): slot
    for frame, slot in zip(
        (
            "ffffffff03002800039f09",
            "ffffffff03001800039f06",
            "ffffffff03002000031ecb",
            "ffffffff03003800039ecc",
        ),
        (0x0A, 0x0F, 0x05, 0x09),
        strict=True,
    )
}
_SAVE = {0xA0: 0x0A, 0xF0: 0x0F, 0x50: 0x05, 0x90: 0x09}

# Exact C07–C59 literals. The fixed trailers are opaque.
_CONTROL_BYTES = bytes.fromhex("""
    ffffffff0500000000d700 ffffffff05000000039701 ffffffff0500000004d6c3
    ffffffff05000000051703 ffffffff05000000065702 ffffffff0500000008d6c6
    ffffffff05000000091706 ffffffff050000000f9704 ffffffff0500000010d6cc
    ffffffff0500000011170c ffffffff0500000012570d ffffffff050000001396cd
    ffffffff050000001656ce ffffffff0500000017970e ffffffff0500000018d70a
    ffffffff050000001916ca ffffffff050000001a56cb ffffffff050000001b970b
    ffffffff050000001cd6c9 ffffffff050000002396d9 ffffffff050000004b9737
    ffffffff050000004f96f4 ffffffff0500000050d73c ffffffff050000005116fc
    ffffffff050000005256fd ffffffff0500000053973d ffffffff0500000054d6ff
    ffffffff0500000055173f ffffffff0500000056573e ffffffff050000005796fe
    ffffffff0500000058d6fa ffffffff0500000059173a ffffffff050000005a573b
    ffffffff05000001239749 ffffffff050000022397b9 ffffffff05000003239629
    ffffffff05000004239419 ffffffff05000005239589 ffffffff05000006239579
    ffffffff050000072394e9 ffffffff05000008239119 ffffffff05000009239089
    ffffffff0500000a239079 ffffffff05000050052b03 ffffffff05000051052a93
    ffffffff05000090097b06 ffffffff05000091097a96 ffffffff050000a00a2f07
    ffffffff050000a10a2e97 ffffffff050000f00fd304 ffffffff050000f10fd294
    ffffffff0500050014c70e ffffffff050005ff23c728
""")
_CONTROL = tuple(bytes(frame) for frame in batched(_CONTROL_BYTES, 11, strict=True))
_FIXED = {
    frame[:9]: frame
    for frame in (*_CONTROL, *_PRESET_QUERY, _ALARM_QUERY, bytes.fromhex("ffffffff02000e0b001704"))
}
# Quarantine the exact undeclared probes inherited from the Solace plan.
# These historical bytes have no Woosa evidence and cause no state change.
_UNDECLARED = frozenset(
    bytes.fromhex("ffffffff" + tail)
    for tail in (
        "050000000116c0",
        "050000000256c1",
        "050000000d16c5",
        "050000000e56c4",
        "0500000028d71e",
        "050000002916de",
        "05000500e4c74a",
        "05000500e38688",
        "05000500e6468b",
        "05000500e5068a",
        "050000001516cf",
        "0500000014d70f",
        "050000006a572f",
        "0100130b001b04",
        "0100130bff1a05",
        "0100130b011c04",
        "0100140b052104",
        "0100150b001d04",
    )
)
_BRIGHTNESS = {frame[7]: frame for frame in _CONTROL if frame[8] == 0x23 and frame[6] == 0}
_BACK_LEVEL, _LEG_LEVEL, _MODE = (
    tuple(map(bytes.fromhex, frames.split()))
    for frames in (
        "ffffffff0500000100d690 ffffffff050000011e5698 ffffffff050000011f9758 ffffffff0500000120d748",
        "ffffffff0500000200d660 ffffffff05000002211678 ffffffff05000002225679 ffffffff050000022397b9",
        "ffffffff0500000324d7eb ffffffff0500000325162b ffffffff0500000326562a ffffffff050000032797ea",
    )
)


def _decimal(value: int, limit: int) -> int:
    result = (value >> 4) * 10 + (value & 0x0F)
    if (value & 0x0F) > 9 or result > limit:
        raise ValueError(f"invalid Woosa decimal byte {value:02x}")
    return result


def _summed_body(frame: bytes, size: int) -> bytes:
    body = frame[:-2]
    if len(body) != size or int.from_bytes(frame[-2:], "little") != sum(body):
        raise ValueError("invalid Woosa length or additive checksum")
    return body[8:]


class Woosa:
    loss_deadline_ms = 5007  # Latched press completes in 7 ms, then the 5 s cap expires.

    def __init__(self) -> None:
        self.alarm: bytes | None = None
        self.saved: set[int] = set()
        self.motion: int | None = None
        self.lost_moving = False
        self.levels = [0, 0]
        self.mode = 1
        # V-LIGHT-10 supplies an unambiguous initial brightness report.
        self.brightness = 10
        self.light_on = True

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_moving = self.motion == 0x03
            self.motion = None
            return b""
        if action == "before":
            if self.motion is not None:
                raise ValueError("missing Woosa release")
            return b""
        if uuid != CHARACTERISTIC or action not in {"write", "subscribe"}:
            raise ValueError(f"unexpected Woosa GATT operation: {action} {uuid}")
        if action == "write":
            if reply := self._write(data):
                notify(uuid, reply)
        return b""

    def _write(self, frame: bytes) -> bytes | None:
        if frame[:8] == _CLOCK:
            fields = _summed_body(frame, 15)
            values = tuple(
                _decimal(value, limit)
                for value, limit in zip(fields, (23, 59, 59, 7, 99, 12, 31), strict=True)
            )
            if not (values[3] and values[5] and values[6]):
                raise ValueError("invalid Woosa clock calendar fields")
            return None
        if frame[:8] == _ALARM:
            alarm = _summed_body(frame, 17)
            enable, hour, minute, reserved, weekdays, repeat, _, massage, sound = alarm
            _decimal(hour, 23)
            _decimal(minute, 59)
            if (
                enable not in (0x01, 0xA1)
                or reserved
                or weekdays & 1
                or (
                    any(flag not in (0, 1) for flag in (repeat, massage, sound))
                    or (weekdays and not repeat)
                )
            ):
                raise ValueError("invalid Woosa alarm flags")
            self.alarm = alarm
            return None
        if (literal := _FIXED.get(frame[:9])) is None:
            if frame not in _UNDECLARED:
                raise ValueError("unknown Woosa frame")
            return None
        if literal != frame:
            raise ValueError("invalid Woosa fixed trailer or length")
        if frame == _ALARM_QUERY:
            if self.alarm is None:
                return bytes.fromhex("ffffffff0100030b00")
            enabled = 0x0F if self.alarm[0] == 0x01 else 0x01
            return bytes.fromhex("ffffffff01000413") + bytes([enabled]) + self.alarm[1:]
        if (slot := _PRESET_QUERY.get(frame)) is not None:
            return bytes.fromhex("ffffffff030600") + bytes([slot]) if slot in self.saved else None
        if frame[4] != 0x05:
            return None  # C02 init has no established reply.

        selector, code = frame[7:9]
        if frame == _STOP:
            self.motion = None
        elif selector == 0 and code in _MOTION:
            # 08 alone can be Flat. Check leg-down cleanup in the named trace.
            if self.motion is not None:
                raise ValueError("repeated Woosa latched motion")
            if code != 0x08:
                self.motion = code
        elif selector in _SAVE:
            self.saved.add(_SAVE[selector])
        elif (selector - 1) in _SAVE:
            if _SAVE[selector - 1] not in self.saved:
                raise ValueError("unsaved Woosa preset recalled")
        elif frame == _LIGHT_QUERY:
            return _BRIGHTNESS[self.brightness if self.light_on else 0]
        elif code == 0x23:
            self.light_on = bool(selector)
            if selector:
                self.brightness = selector
        elif code == 0x4B:
            self.light_on = False
        elif code in (0x19, 0x1A, 0x1B):
            self.light_on = True
        elif code == 0x1C:
            self.levels[:] = (0, 0)
        elif 0x10 <= code <= 0x13 and frame[6] == 0:
            zone, down = divmod(code - 0x10, 2)
            self.levels[zone] = max(0, min(3, self.levels[zone] + (-1 if down else 1)))
            return (_BACK_LEVEL, _LEG_LEVEL)[zone][self.levels[zone]]
        elif 0x4F <= code <= 0x56:
            zone, level = divmod(code - 0x4F, 4)
            self.levels[zone] = level
            return (_BACK_LEVEL, _LEG_LEVEL)[zone][level]
        elif 0x57 <= code <= 0x5A or frame[6:9] == bytes.fromhex("050014"):
            self.mode = code - 0x56 if frame[6] == 0 else self.mode % 4 + 1
            return _MODE[self.mode - 1]
        return None

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "memory_recall_1"
            and error == "ValueError"
            and detail == "The bed has no saved Favourite position yet. Save one first"
        ):
            return "Woosa Dashboard A03 omits Favourite activation until a presence reply."
        if (
            self.lost_moving
            and declared
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The back-up press latched before the synthetic loss. Its release has no link."
        return None


def _alarm(enabled: bool) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "reference_time": "local_start",
                "record_identity": None,
                "enabled": enabled,
                "hour": 7 if enabled else 0,
                "minute": 30 if enabled else 0,
                "weekdays": [0, 2] if enabled else [],
                "wake_action": "zero_g" if enabled else "none",
                "massage": enabled,
                "sound": "alarm" if enabled else "none",
            }
        },
    )


def build(route: Route) -> Recipe | None:
    if route.bed_type != "solace" or route.variant != "woosa":
        return None
    return Recipe(
        Woosa(),
        renew=(1200, 800),
        loss_after_ms=300,
        extra={
            "memory_recall_after_save": method("preset_memory", 1),
            "saved:love": press("woosa_love"),
            "saved:tv": method("preset_tv"),
            "saved:zero_g": method("preset_zero_g"),
            "massage:decrement_active_zones": steps(
                method("set_massage_intensity", "head", 2),
                method("set_massage_intensity", "foot", 2),
                method("massage_head_down"),
                method("massage_foot_down"),
            ),
            "alarm:enabled_0730": _alarm(True),
            "fault:link_loss": method("move_back_up"),
            "after_reconnect:back_up": method("move_back_up"),
            "after_reconnect:favourite": method("preset_memory", 1),
            "alarm:disable": _alarm(False),
        },
    )
