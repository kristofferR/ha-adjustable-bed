"""MLILY 1.0.3 ordinary P1/P2 receiver, from the frozen Dec 1 report and Dec 5 addendum.

The faceplate selects commands in the phone. Only the connection selects the
wire format. Simulate installed settings accessories and immediate replies.
Neither transport in this app reports motor positions or the saved alarm time.
"""

from __future__ import annotations

from . import FiniteProbe, Notify, Recipe, Route

_P1 = "d44bc439-abfd-45a2-b575-92541612960"
_P2 = "6e40000{}-b5a3-f393-e0a9-e50e24dcca9e"
_CHANNELS = {_P1 + "1": _P1 + "0", _P2.format(3): _P2.format(2)}
_P2_ONLY = {
    "preset_flat", "preset_zero_g", "preset_tv", "preset_lounge",
    "hold_flat", "hold_zero_g", "hold_tv", "hold_lounge", "lights_toggle", "massage_off",
}
_OPTIONAL = {
    "massage_off", "massage_toggle", "massage_mode_step", "massage_foot_toggle",
    "massage_head_toggle", "massage_intensity_up", "massage_intensity_down",
    "massage_foot_up", "massage_foot_down", "massage_head_up", "massage_head_down",
    "lights_toggle", "child_lock_toggle", "set_synchro_on", "set_synchro_off",
    "head_up", "head_down", "back_up", "back_down", "legs_up", "legs_down",
    "feet_up", "feet_down",
}


def _unpack(packet: bytes) -> tuple[int, int, int]:
    if len(packet) != 5 or packet[0] != 0x6E or sum(packet[:4]) & 255 != packet[4]:
        raise ValueError("invalid MLILY settings or P1 frame")
    return packet[1], packet[2], packet[3]


class MlilyClassic:
    def __init__(self, faceplate: str) -> None:
        self.faceplate = faceplate
        self.rx = ""
        self.ready = False
        self.active: tuple[int, int] | None = None
        self.alarm_low: int | None = None
        self.alarm: tuple[int, int] | None = None
        self.rgb: tuple[int, int, int] | None = None
        self.led_seconds = 0
        self.aroma: dict[int, int] = {}

    @property
    def framed(self) -> bool:
        return self.rx == _P1 + "1"

    def respond(
        self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify,
    ) -> bytes:
        if action == "subscribe":
            self.rx = uuid
            self.ready = not self.framed
        if action == "disconnect":
            self.rx = ""
            self.ready = False
            self.active = self.alarm_low = None
        if action != "write":
            return b""
        if _CHANNELS.get(self.rx) != uuid:
            raise ValueError("MLILY write on the wrong current link")
        if not self.ready:
            if data != bytes.fromhex("6e02010071"):
                raise ValueError("P1 initialization required")
            self.ready = True
        elif len(data) == 1 and not self.framed:
            self.active = None if data[0] == 0x6E else (0, data[0])
        else:
            self._frame(data, notify)
        return b""

    def _frame(self, data: bytes, notify: Notify) -> None:
        kind, a, b = _unpack(data[:5])
        if kind != 0x0C and len(data) != 5:
            raise ValueError("unexpected compound MLILY write")
        if kind == 1:
            if not self.framed and (a or b not in {0x5E, 0x5F, 0x63, 0x61, 0x8B}):
                raise ValueError("P2 uses a bare control byte outside the timer helper")
            if a > 2 or (b == 0x6E and self.active and a != self.active[0]):
                raise ValueError("unexpected MLILY mode or release")
            self.active = None if b == 0x6E else (a, b)
        elif (kind, a, b) == (8, 1, 1):
            notify(self.rx, bytes.fromhex("6e09010078"))
        elif (kind, a, b) == (10, 0, 1):
            notify(self.rx, bytes.fromhex("6e0e00037f"))
        elif (kind, a, b) == (26, 0, 0):
            notify(self.rx, bytes.fromhex("6e1a000189"))
        elif kind == 5 and b == 0:
            self.alarm_low = a
        elif kind == 6 and self.alarm_low is not None:
            minutes = a * 256 + self.alarm_low
            self.alarm_low = None
            if minutes > 1440 or bool(minutes) != bool(b):
                raise ValueError("invalid alarm countdown or action")
            self.alarm = (minutes, b) if minutes else None
            notify(self.rx, bytes.fromhex("6e07010177" if minutes else "6e07010278"))
        elif kind == 0x0B and a * 256 + b <= 300:
            self.led_seconds = a * 256 + b
        elif kind == 0x0C and a == 255:
            other, green, blue = _unpack(data[5:])
            if other != 0x0D:
                raise ValueError("incomplete RGB setting")
            self.rgb = b, green, blue
        elif kind in (0x1B, 0x1C, 0x1D):
            self.aroma[kind] = a * 256 + b
        else:
            raise ValueError("unknown or out-of-order MLILY setting")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared and name in {"memory_program_1", "memory_program_2"}:
            if error == "ValueError" and detail == "This memory slot is unavailable":
                return "No save key for this memory on the selected remote"
        if error != "ServiceValidationError":
            return None
        if self.faceplate == "GVRM" and self.framed and name in _P2_ONLY:
            if detail.endswith("does not support this remote control on a P1 receiver."):
                return "GVRM supplies this key only on P2"
        if not self.framed and detail.startswith("The bed no longer offers this option."):
            if (self.faceplate == "FNRM" and name.startswith("select:mlily_classic_side=")
                    or self.faceplate == "BTRM" and name.startswith("select:mlily_classic_mode=")):
                return "P2 has no mode or side byte"
        if declared:
            return None
        if name in _OPTIONAL and detail.endswith("does not support this remote control."):
            return "No matching key on the selected remote"
        if name in {"preset_tv", "preset_flat", "preset_lounge", "preset_zero_g",
                    "preset_anti_snore", "memory_recall_1", "memory_recall_2"}:
            key = name.removeprefix("preset_").replace("memory_recall_", "memory_")
            if detail.endswith(f"does not support {key}."):
                return "No recall key for this preset on the selected remote"
        return None


def build(route: Route) -> Recipe | None:
    if not route.variant:
        return None
    finite = None
    if route.variant == "DYRM":
        # This faceplate has only two one-shot opposed arrows.
        move = {"entity": "button", "key": "mlily_classic_head_up_legs_down", "action": "press"}
        finite = FiniteProbe(move, 90, 40)
    return Recipe(MlilyClassic(route.variant), finite=finite)
