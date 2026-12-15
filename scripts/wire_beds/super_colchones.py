"""Super Colchones 1.0.2 (com.richmat.supercolchones), AFEG302 and AFEG350.

The F1-corrected report's GATT catalog, 29 P1/P2 action pairs and common
and extension decoders supply the wire formats. The two raw 01 queries are
distinguished only by startup order. Report availability, trigger timing,
motor numbers, directions, travel, initial angles, light state, mixed GATT
layout and link loss are synthetic. The clock query reports
capability only. The app exposes no clock setter, alarm or side selector.
"""

from __future__ import annotations

from scripts.wire_calls import cover, method

from . import Notify, Recipe, Route

_NORDIC = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_WRITERS = {
    _NORDIC: "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
    "0000fee9-0000-1000-8000-00805f9b34fb": "d44bc439-abfd-45a2-b575-925416129600",
    "0000fee9-0000-1000-8000-00805f9b34bb": "d44bc439-abfd-45a2-b575-925416129622",
    "0000ffe0-0000-1000-8000-00805f9b34fb": "0000ffe2-0000-1000-8000-00805f9b34fb",
    "0000fff0-0000-1000-8000-00805f9b34fb": "0000fff2-0000-1000-8000-00805f9b34fb",
    "0000e0ff-3c17-d293-8e48-14fe2e4da212": "00000002-3c17-d293-8e48-14fe2e4da212",
}
_START = (bytes.fromhex("6e02010071"), bytes.fromhex("6e08010178"), bytes.fromhex("6e0a000179"))
_COMMON = frozenset(bytes.fromhex("24 25 26 27 2b 2e 31 45 46 4c 66 69 6e"))
_EXTRA_350 = frozenset(bytes.fromhex("2c 2f 3c 3f 40 48 4e 5e 5f 61 63 86 89"))
_MOTORS = {0x24: 1, 0x25: -1, 0x26: 2, 0x27: -2, 0x3F: 3, 0x40: -3}
_STOP = 0x6E


class SuperColchones:
    loss_deadline_ms = 200  # The next tick checks ownership before writing.

    def __init__(self, tx: str, rx: str, *, framed: bool, afeg350: bool, drop: bool) -> None:
        self.tx = tx
        self.rx = rx
        self.framed = framed
        self.afeg350 = afeg350
        self.drop = drop
        self._lost_head = False
        self._startup = _START if framed else (b"\x00", b"\x01", b"\x01")
        self._stage = -1
        self._held: tuple[int, int] | None = None
        self._sample_ms = 0
        self._angles = {1: 35, 2: 20, 3: 15}
        self._light = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self._stage != len(self._startup):
                raise ValueError("incomplete Super Colchones startup")
            if self._held is not None:
                raise ValueError("missing Super Colchones STOP")
        elif action == "disconnect":
            self._lost_head = self._held is not None and self._held[0] == 0x24
            self._stage = -1
            self._held = None
        elif action == "subscribe" and uuid == self.rx and self._stage == -1:
            self._stage = 0
        elif action == "write" and uuid == self.tx and self._stage >= 0:
            if self._stage < len(self._startup):
                if data != self._startup[self._stage]:
                    raise ValueError("expected exit limit, clock and light in order")
                self._stage += 1
                if self._stage == 2:
                    notify(self.rx, bytes.fromhex("6e09010078"))
                elif self._stage == 3 and self.afeg350:
                    notify(self.rx, bytes.fromhex("6e0e00037f"))
            else:
                self._control(data, now_ms, notify)
        else:
            raise ValueError("unexpected Super Colchones GATT operation")
        return b""

    def _control(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if self.framed:
            if len(data) != 5 or data[:3] != b"\x6e\x01\x00" or sum(data[:-1]) & 255 != data[-1]:
                raise ValueError("invalid Super Colchones P1 frame")
            code = data[3]
        elif len(data) == 1:
            code = data[0]
        else:
            raise ValueError("expected a single Super Colchones P2 byte")
        if code not in _COMMON and not (self.afeg350 and code in _EXTRA_350):
            raise ValueError("control unavailable on this Super Colchones product")

        if code == _STOP:
            if self._held is not None:
                self._report(_MOTORS[self._held[0]], moving=False, notify=notify)
                self._held = None
        elif code in _MOTORS:
            motor = _MOTORS[code]
            if self._held is None:
                self._sample_ms = now_ms + 300
            elif self._held != (code, now_ms - 100):
                raise ValueError("expected 100 ms refresh of the same Super Colchones motor")
            if self._held is None or now_ms == self._sample_ms:
                self._report(motor, moving=True, notify=notify)
            # One synthetic degree per delivered tick, retained across subscriptions.
            angle = self._angles[abs(motor)] + (1 if motor > 0 else -1)
            self._angles[abs(motor)] = min(90, max(0, angle))
            self._held = code, now_ms
        elif self._held is not None:
            raise ValueError("expected Super Colchones STOP before another control")
        elif code == 0x3C:
            self._light = not self._light
            notify(
                self.rx,
                bytes.fromhex("6e200903010200019e" if self._light else "6e200903010300009e"),
            )

    def _report(self, motor: int, *, moving: bool, notify: Notify) -> None:
        status = (1 if motor > 0 else 2) if moving else 0
        body = bytes([0x6E, 0x90, 0x30 | abs(motor) << 2 | status, self._angles[abs(motor)]])
        notify(self.rx, body + bytes([sum(body) & 255]))

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not self.afeg350
            and not declared
            and name in {"lumbar_up", "lumbar_down", "lights_toggle", "massage_off"}
            and error == "ServiceValidationError"
            and detail == "Choose a control supported by the selected Super Colchones product."
        ):
            return "Only AFEG350 offers lumbar, light and all-massage-off controls."
        if (
            self.drop
            and self._lost_head
            and declared
            and name == "fault:link_loss"
            and error == "HomeAssistantError"
            and detail
            == "The Super Colchones connection or product changed. Reconnect and try again."
        ):
            return "The head hold lost its owning connection between the first two ticks."
        return None


def build(route: Route) -> Recipe | None:
    product = route.variant or route.entry_data.get("protocol_variant")
    if route.bed_type != "super_colchones" or product not in ("afeg302", "afeg350"):
        return None
    if route.entry_data.get("protocol_variant", product) != product:
        return None
    tx = rx = None
    framed = False
    props = route.layout.get("properties", {})
    for service, chars in route.layout.get("services", {}).items():
        if service not in _WRITERS:
            continue
        # The first two roles survive later services. Only framing changes.
        framed = service == _NORDIC
        for char in chars:
            if tx is None and char == _WRITERS[service] and "write" in props.get(char, ()):
                tx = char
            if rx is None and "notify" in props.get(char, ()):
                rx = char
    if tx is None or rx is None:
        return None
    afeg350 = product == "afeg350"
    drop = route.receiver_options.get("drop_during_head", False)
    extra = {"release:early": method("hold_control", "head_up", 80)}
    if drop:
        extra["fault:link_loss"] = cover("back", "open")
        extra["after_reconnect:head"] = cover("back", "close")
        if afeg350:
            extra["after_reconnect:light"] = method("lights_toggle")
    return Recipe(
        SuperColchones(tx, rx, framed=framed, afeg350=afeg350, drop=drop),
        lease_control="head_up",
        renew=(1200, 800),
        loss_after_ms=150 if drop else None,
        extra=extra,
    )
