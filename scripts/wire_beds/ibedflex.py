"""iBedFLEX 3.2.2, BlueTec 3.2.6, Rezet 1.0.0 and NGmatt 1.2.1 mattresses, from their reports.

Readings are synthetic.
"""

from __future__ import annotations

from scripts.wire_calls import method

from . import FiniteProbe, Notify, Recipe, Route
from .glamour import absent_controls

_SERIAL = "aa40ed00-65c2-11e4-9de0-0002a5d5c51b"
_CLOCK = "0ccd9540-86c0-11e4-9f08-0002a5d5c51b"
_PROFILE = "96dcd8c0-5a8a-11e4-b07a-0002a5d5c51b"
_STATUS = "83e26b60-5a8d-11e4-8a2e-0002a5d5c51b"
_SOFTWARE = "00002a28-0000-1000-8000-00805f9b34fb"
_READINGS = {
    "00002a00-0000-1000-8000-00805f9b34fb": b"NGmatt",
    "00002a27-0000-1000-8000-00805f9b34fb": b"Example",
    "00002a26-0000-1000-8000-00805f9b34fb": bytes([1, 0, 3]),
    _SOFTWARE: bytes.fromhex("200a05"),
    "def0d9a0-90ee-11e4-8e4a-0002a5d5c51b": bytes(4),
    "b6bab720-5f80-11e4-94d6-0002a5d5c51b": b"",
}
# Pressures of the two timed levels are not stated; -10 s and -6 s stand in as 0.
_SMART_PRO = {-10, -6, -3, 0, 10, 30, 70, 127}
_SMART = {-10, -6, -3, 0, 15, 30, 70, 126}
_SOFT_10 = ("NGmatt", "wtc_x")
# Rezet gives these the tubes and levels of another type.
_REZET = {"NGM-WF": "NGmatt", "RZT-TP": "NGM-LC"}


class Mattress:
    def __init__(self, model: str, layout: str, code: str, app: str | None = None) -> None:
        if app == "rezet":
            model = _REZET.get(model, model)
        self.app = app
        self.values = _SMART_PRO if model in _SOFT_10 else _SMART
        # The WTC-X names report two motion sensors, and some take only the short frame.
        self.sensors = model.startswith("wtc_x")
        self.short = model == "wtc_x_readings"
        self.four_tubes = model == "NGM-LC"
        self.layout = layout
        self.code = bytes(int(digit) for digit in code)
        self.subscribed: set[str] = set()
        soft = 10 if model in _SOFT_10 else 15
        self.targets = [soft] * 12
        # Zone 1 of each side lost its air.
        self.pressures = [3, *([soft] * 5)] * 2
        self.clock = bytes(7)
        self.recording = [2, 2]

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.subscribed.clear()
        elif action == "subscribe":
            self.subscribed.add(uuid)
            if uuid == _STATUS:
                notify(uuid, self.status())
        elif action == "read":
            if uuid == _STATUS:
                return self.status()
            if uuid == _PROFILE:
                return self.stored()
            return {_SERIAL: b"\0", _CLOCK: self.clock}.get(uuid) or _READINGS[uuid]
        elif action == "write":
            if uuid not in self.subscribed:
                raise ValueError("write before subscription")
            {_SERIAL: self.serial, _CLOCK: self.set_clock, _PROFILE: self.firmness}[uuid](
                data, lambda reply: notify(uuid, reply), notify
            )
        elif action != "before":
            raise ValueError("unexpected iBedFLEX GATT operation")
        return b""

    def status(self) -> bytes:
        """Empty, with both sides recording until a session is ended."""
        if self.sensors:
            sessions = (self.recording[0] and 4) | (self.recording[1] and 8)
            return bytes(12) + bytes.fromhex("0000803f") + bytes([5, 5, sessions, 0])
        flags = self.recording[0] | self.recording[1] << 2
        return bytes([*self.pressures, 0, flags]) + bytes(6)

    def stored(self) -> bytes:
        body = b"".join(
            value.to_bytes(2, "little") if value >= 0 else bytes([value & 255, 0xFF])
            for value in self.targets
        )
        return b"\xff\0\0\0" + body

    def set_clock(self, data: bytes, reply, _notify: Notify) -> None:
        if len(data) != 7 or data[:2] != b"\x0f\x0f" or data[2] != sum(data[3:]) & 255:
            raise ValueError("invalid clock")
        self.clock = data
        reply(data)

    def serial(self, data: bytes, reply, notify: Notify) -> None:
        body = data[4:]
        if data[0] != 0xFF or data[1] != len(body) or int.from_bytes(data[2:4], "little") != sum(body):
            raise ValueError("invalid serial frame")
        op, payload = body[0], body[1:]

        def answer(*values: int) -> None:
            content = bytes([op, *values])
            reply(bytes([0xFF, len(content)]) + sum(content).to_bytes(2, "little") + content)

        if op == 0x10 and len(payload) == 4:
            answer(int(payload == self.code))
        elif op == 0x0E and len(payload) == 4 and max(payload) < 10:
            self.code = payload
            answer(1)
        elif op == 0x11 and not payload or op == 0x04 and len(payload) == 3 and payload[0] in (1, 2):
            answer(1)
        elif op == 0x01 and payload in (b"", b"\0", b"\1"):
            ended = {b"": (0, 1), b"\0": (0,), b"\1": (1,)}[payload]
            for half in ended:
                self.recording[half] = 0
            answer({b"": 3, b"\0": 1, b"\1": 2}[payload])
            notify(_STATUS, self.status())
        elif op == 0x15 and self.app != "ngmatt" and payload == bytes([self.layout != "single"]):
            answer(0xA0, 0, 0x53, 0x65, 0x65)
            answer(0xA2, 50)
            answer(0xC0, 0x2C, 1, 0, 0, 0, 4, *bytes(8))
            answer(0xC2)
        else:
            raise ValueError("unexpected serial operation")

    def firmness(self, data: bytes, reply, notify: Notify) -> None:
        if self.short:
            if data != bytes([0x0F, 0xBF if self.layout == "one_sleeper" else 0xAF, 0, 0]):
                raise ValueError("this mattress takes only its sleeping arrangement")
            reply(bytes.fromhex("ff010000"))
            return
        if len(data) != 28 or data[0] != 0x0F or int.from_bytes(data[2:4], "little") != sum(data[4:]):
            raise ValueError("invalid firmness frame")
        if data[1] not in (0x0F, 0xBF if self.layout == "one_sleeper" else 0xAF):
            raise ValueError("wrong sleeping mode")
        values = [int.from_bytes(data[i : i + 2], "big", signed=True) for i in range(4, 28, 2)]
        if set(values) - self.values:
            raise ValueError("unknown firmness")
        if self.four_tubes and any(value for i, value in enumerate(values) if i % 6 > 1):
            raise ValueError("a tube this mattress lacks")
        active = [i for i, value in enumerate(values) if value]

        def report(tag: int, body: list[int]) -> None:
            reply(bytes([0xFF, tag, 0, 0]) + bytes(value & 255 for value in body))

        report(0xF0, values)
        for phase, share in ((1, 0.0), (2, 0.5), (3, 1.0)) if active else ():
            for i in active:
                self.pressures[i] += round((max(0, values[i]) - self.pressures[i]) * share)
            notify(_STATUS, self.status())
            report(0xE5, [phase << 4 if i in active else 0 for i in range(12)])
        for i in active:
            self.targets[i] = values[i]
        report(0x01, self.targets)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return absent_controls(name, error, declared=declared)


def build(route: Route) -> Recipe | None:
    model = str(route.entry_data.get("product_type"))
    layout = str(route.entry_data.get("ibedflex_layout"))
    if _PROFILE not in route.layout["services"].get("f2348740-5a80-11e4-86f7-0002a5d5c51b", ()):
        return None
    code = str(route.entry_data.get("ibedflex_user_code") or "5566")
    levels = (0, 1, 2, 3, 4, 5)
    sides = {
        "one_sleeper": ("both",),
        "two_sleepers": ("both", "left", "right"),
        "right": ("right",),
    }.get(layout, ("left",))
    extra = {
        f"zones:{side}": method("set_firmness", side, levels, (75, 180)) for side in sides
    }
    if model == "wtc_x_readings":
        extra = {}
    elif layout == "one_sleeper" and (
        model in _SOFT_10 or (route.variant, model) == ("rezet", "NGM-WF")
    ):
        extra |= {f"copy:{side}": method("copy_side", side) for side in ("left", "right")}
    extra["code:set"] = method("set_code", "1234")
    extra["code:reset"] = method("reset_code")
    if model == "wtc_x_readings":
        return Recipe(
            Mattress(model, layout, code, route.variant),
            finite=FiniteProbe(method("send_layout"), 5, 3, cancel_only=True),
            extra=extra,
        )
    return Recipe(
        Mattress(model, layout, code, route.variant),
        # A STOP before the firmness frame cancels the change. Nothing stops it later.
        finite=FiniteProbe(
            method("set_firmness", sides[0], (2,) * 6, (75, 180)), 1000, 500, cancel_only=True
        ),
        extra=extra,
        first_command="button:ibedflex_refill" if model in ("NGmatt", "NGM-LC") else None,
    )
