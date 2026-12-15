"""Sealy Posturematic, com.okin.sealy 1.1.3, A36 E-CMD, E-CLOCK and G1.

Element, Ascent and Apex use the same wire format but different reset chords.
The query replies use the A5 0B and A5 0E parser layouts. The initial status,
wave transitions, strength changes, retention and loss timing are synthetic.
Anti-pinch reports use the P-antipinch samples in synthetic order. The first
read returns the seed, the next reports 0x15 and a new link starts at zero.
There is no position parser or alarm service. The app's anti-pinch dialog and
success timers do not establish any physical result of a chord.
"""

from datetime import datetime

from scripts import wire_calls

from . import Notify, Recipe, Route

BED_TYPES = ("sealy_posturematic",)
_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_HOLD = bytes.fromhex("00 01 02 03 0c 0d 10 11 13 16 1a 1b 7e 90 92 94 95 96")
_ONCE = bytes.fromhex("0d 10 11 13 16 1a 1b")
_INIT = bytes.fromhex("5a0b00a5")
_MASSAGE = bytes.fromhex("5ab000a5")
_PINCH = bytes.fromhex("5ae000a5")


class Sealy:
    loss_deadline_ms = 650

    def __init__(self, element: bool, anti_pinch: int) -> None:
        self.anti_pinch = anti_pinch
        self.element = element
        self.initialized = self.subscribed = self.interrupted = False
        self.held: tuple[int, int] | None = None
        self.repeated = False
        self.wave, self.head, self.foot = 3, 2, 7

    def _control(self, data: bytes, now: int) -> None:
        if len(data) != 7 or data[:4] != b"\x5a\x01\x03\x10" or data[-1] != 0xA5:
            raise ValueError("Malformed Sealy control")
        group, key = data[4:6]
        if group == 0x40 and key in range(4):
            return
        if group != 0x30 or key == (0x96 if self.element else 0x37):
            raise ValueError("Unexpected Sealy command group or reset chord")
        if key == 0x0F:
            self.held = None
            self.repeated = False
        elif key in _HOLD:
            if self.held is not None:
                if self.held != (key, now - 300):
                    raise ValueError("Sealy hold changed before release")
                self.repeated = True
            self.held = (key, now)
        elif key in (0x52, 0x53, 0x54):
            self.wave = key - 0x51
        elif key == 0x6F:
            self.wave = 0
        elif key == 0x58:
            self.wave = (self.wave + 1) % 4
        elif key in (0x60, 0x61):
            self.head = min(15, max(0, self.head + (1 if key == 0x60 else -1)))
        elif key in (0x62, 0x63):
            self.foot = min(15, max(0, self.foot + (1 if key == 0x62 else -1)))
        elif key not in (0x1F, 0x37, 0x5A, 0x6D, 0x71, 0x73, 0x74):
            raise ValueError("Unknown Sealy control")

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.interrupted = self.held is not None and self.held[0] == 0
            self.held = None
            self.anti_pinch = 0
            self.initialized = self.subscribed = self.repeated = False
        elif action == "before":
            # Presets and both-down also have a one-touch voice path.
            if self.held and (self.repeated or self.held[0] not in _ONCE):
                raise ValueError("Missing Sealy STOP")
            self.held = None
        elif action == "subscribe" and uuid == _RX and self.initialized:
            self.subscribed = True
        elif action != "write" or uuid != _TX:
            raise ValueError("Unexpected Sealy GATT operation")
        elif data == _INIT and not self.initialized:
            self.initialized = True
        elif not self.subscribed:
            raise ValueError("Sealy control before subscription")
        elif data == _PINCH:
            notify(_RX, bytes.fromhex("a50e0000000000000000") + bytes((self.anti_pinch,)))
            self.anti_pinch = 0x15
        elif data == _MASSAGE:
            # P-time-601 exercises upward rounding and the ignored high wave nibble.
            status = bytes.fromhex("a50b00000259") + bytes(
                (0xF0 | self.wave, self.foot << 4 | self.head)
            )
            notify(_RX, status)
        elif data.startswith(b"\x07\x04") and len(data) == 9:
            year, month, day, weekday, hour, minute, second = data[2:]
            if datetime(2000 + year, month, day, hour, minute, second).isoweekday() != weekday:
                raise ValueError("Incorrect Sealy local weekday")
        else:
            self._control(data, now_ms)
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.interrupted
            and declared
            and name == "fault:link_loss"
            and error == "HomeAssistantError"
            and detail == "The Sealy connection or selected product changed. Try the action again."
        ):
            return "Lost the selected link between the first head press and its refresh."
        return None


def build(route: Route) -> Recipe | None:
    product = route.entry_data.get("product_type")
    if (
        route.bed_type not in BED_TYPES
        or route.variant is not None
        or product not in ("0", "1", "2")
    ):
        return None
    if not {_TX, _RX}.issubset(route.layout.get("services", {}).get(_SERVICE, ())):
        return None
    extra = {}
    for step in range(4):
        extra[f"status:{step}"] = wire_calls.press("sealy_query_massage")
        extra[f"mode:{step}"] = wire_calls.method("massage_mode_step")
    extra["strength:head"] = wire_calls.method("massage_head_up")
    extra["strength:foot"] = wire_calls.method("massage_foot_down")
    extra["status:adjusted"] = wire_calls.press("sealy_query_massage")
    extra["fault:link_loss"] = wire_calls.method("hold_control", "head_up", 1000)
    extra["after_reconnect:lower"] = wire_calls.method("hold_control", "head_down", 600)
    return Recipe(
        Sealy(product == "0", route.receiver_options.get("anti_pinch", 0x10)),
        observe_after_notify=("anti_pinch_status",),
        renew=(1200, 800),
        loss_after_ms=175,
        extra=extra,
    )
