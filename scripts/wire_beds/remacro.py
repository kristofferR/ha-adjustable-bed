"""Remacro SynData, models 50 and 52 from the three row 050 reports.

com.cheers.slumber v1.0 (001), com.cheers.brick v1.0 (repaired 002) and
com.cheers.jewmes v1.202112141512 (repaired 002). FourActivity and
NineActivity define the keys, RGB2 the white level, and the two builders
use different counter rules. Sequence and release checks model the app's
ordered submissions, not a proven hardware rejection policy.

GATT properties, the empty left/right samples at subscription and a dropped
link are synthetic. There is no movement feedback, light readback or ACK.
The sleep-module notifications are diagnostic only in Home Assistant.
"""

from __future__ import annotations

from struct import unpack

from scripts.wire_calls import cover, method, press, set_value

from . import Notify, Recipe, Route

_SERVICE = "6e403587-b5a3-f393-e0a9-e50e24dcca9e"
_WRITE = "6e403588-b5a3-f393-e0a9-e50e24dcca9e"
_NOTIFY = "6e403589-b5a3-f393-e0a9-e50e24dcca9e"

# (up, down, release). The split foot motor has only one set of codes.
_FOUR = (
    (0x0101, 0x0102, 0x0100),
    (0x0105, 0x0106, 0x0104),
    (0x0109, 0x010A, 0x0108),
    (0x0110, 0x0111, 0x0001),
)
_NINE = (
    (0x6401, 0x6402, 0x6400),
    (0x6404, 0x6405, 0x6403),
    (0x6407, 0x6408, 0x6406),
    (0x640A, 0x640B, 0x6409),
    (0x640D, 0x640E, 0x640C),
    (0x6444, 0x6445, 0x6443),
    (0x6456, 0x6457, 0x6455),
)
_MASSAGE = {
    0x0123,
    0x0124,
    *range(0x0201, 0x0207),
    *range(0x0220, 0x0223),
    *range(0x0228, 0x022B),
    0x0230,
    0x0231,
}
_RIGHT = {
    0x0133,
    0x0134,
    *range(0x0207, 0x020D),
    0x0240,
    0x2401,  # Jerome's T057, right head wave level 2.
    0x0242,
    *range(0x0248, 0x024B),
    0x0250,
    0x0251,
    0x0253,
}


class Remacro:
    loss_deadline_ms = 1127  # 7 ms press, 1 s hold, 120 ms before the lost release.

    def __init__(self, *, jeromes: bool, split: bool) -> None:
        self.jeromes = jeromes
        self.split = split
        axes = _NINE if split else _FOUR
        self._release = {key: stop for up, down, stop in axes for key in (up, down)}
        self._buttons = _MASSAGE | {0x0111, 0x0500, 0x0501}
        if split:
            self._buttons.update(
                _RIGHT, {0x0233, 0x6530, 0x6531, 0x6538, 0x6539, 0x6540, 0x6541, 0x6548, 0x6549}
            )
        else:
            self._buttons.update({0x0200, 0x0310, 0x0311, 0x0312, 0x0313})
        self._subscribed = False
        self._serial: int | None = 1
        self._cached = 0
        self._pending: int | None = None
        self._lost_right_head = False
        self._brightness = 255

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self._lost_right_head = self._pending == 0x6403
            self._pending = None
            self._subscribed = False
            # A frame constructed during link loss can consume an unseen serial.
            self._serial = None
        elif action == "subscribe" and uuid == _NOTIFY and not self._subscribed:
            self._subscribed = True
            notify(_NOTIFY, b"\x01\x87" + bytes(7))
            notify(_NOTIFY, b"\x02\x88" + bytes(7))
        elif action == "before":
            if self._pending is not None:
                raise ValueError("missing Remacro motor release")
        elif action == "write" and uuid == _WRITE and self._subscribed:
            self._write(data)
        else:
            raise ValueError("expected Remacro subscription on 3589 and writes on 3588")
        return b""

    def _write(self, data: bytes) -> None:
        if len(data) != 8 or data[1] != 1:
            raise ValueError("expected an eight-byte SynData control")
        serial, _, key, parameter = unpack("<BBHI", data)
        if self._pending is not None and key != self._pending:
            raise ValueError("wrong Remacro motor release")
        motion = key in self._release or key in self._release.values()
        if parameter:
            if self.jeromes or key not in (0x0501, 0x050F) or parameter >> 8 != 0xFFFFFF:
                raise ValueError("invalid Remacro white level")
            if key == 0x050F and parameter & 255 != self._brightness:
                raise ValueError("saving a stale Remacro white level")
        elif not motion and key not in self._buttons:
            raise ValueError(f"unknown Remacro screen key {key:04x}")

        # Flat and all-down share 0111. Only Jerome's tap uses the old serial.
        flat = key == 0x0111 and (not self.jeromes or self.split or serial == self._serial)
        tap = bool(parameter) or (self.jeromes and (not motion or flat))
        increment = not tap and (not self.jeromes or self._cached != key)
        if self._serial is not None and serial != (self._serial + increment) & 255:
            raise ValueError("wrong Remacro serial")
        self._serial = (serial + tap) & 255
        if not tap:
            self._cached = key
        if parameter:
            self._brightness = parameter & 255
        # Slumberland and The Brick's single flat tap is identical to all-down.
        # Check its optional release in the per-command tests.
        self._pending = None if flat else self._release.get(key)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "fault:link_loss"
            and self.split
            and self._lost_right_head
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The injected disconnect leaves no link for the right head release."
        if (
            declared
            and name == "memory:recall_3"
            and error == "ValueError"
            and detail == ("CS-B500YM" if self.split else "CS-B300M") + " has memory slots 1-2"
        ):
            return "Both screens provide only memory 1 and 2."
        return None


def build(route: Route) -> Recipe | None:
    model = route.entry_data.get("remacro_model", 50)
    jeromes = route.variant == "jeromes"
    split = model == 52
    if (
        route.bed_type != "remacro"
        or route.variant not in (None, "auto", "the_brick", "jeromes")
        or not (model == 50 or (split and jeromes))
        or not {_WRITE, _NOTIFY}.issubset(route.layout.get("services", {}).get(_SERVICE, ()))
    ):
        return None
    extra = {
        "memory:recall_3": method("preset_memory", 3),
        "wave:head_2": method("massage_head_toggle"),
        "wave:head_3": method("massage_head_toggle"),
        "wave:head_wrap": method("massage_head_toggle"),
    }
    if not jeromes:
        extra["level:preview"] = set_value("number", "remacro_led_brightness", 128)
        extra["level:save"] = press("remacro_led_brightness_save")
    if split:
        # The select plan ends on the right. Keep that side across a new link.
        extra["right:memory_2"] = method("program_memory", 2)
        extra["right:all"] = cover("all_motors", "open")
        extra["right:lumbar"] = cover("lumbar", "open")
        extra["right:feet"] = cover("legs", "open")
        extra["fault:link_loss"] = cover("back", "open")
        extra["after_reconnect:head"] = cover("back", "close")
        extra["after_reconnect:memory_2"] = method("preset_memory", 2)
    return Recipe(
        Remacro(jeromes=jeromes, split=split),
        renew=(1200, 800),
        loss_after_ms=300 if split else None,
        extra=extra,
    )
