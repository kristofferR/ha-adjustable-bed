"""Smart Air Bed 1.0.4 P2 example receivers, one per mattress layout.

The services and handles are synthetic instances of the app's ordered GATT
roles. Pressure travel, memory effects and notification timing are simulated.
"""

from __future__ import annotations

import re

from scripts.wire_calls import method, press, set_value, steps

from . import Notify, Recipe, Route

_SPLIT = "0000ffe0-0000-1000-8000-00805f9b34fb"
_SHARED = "49535343-0000-1234-abcd-123456789abc"
_CHANNELS = {
    "2312": ((0,),),
    "2608BS": ((0, 1),),
    "2808": ((0, 1, 2),),
    "2602": ((0,), (1,)),
    "2816B": ((0, 1), (2, 3)),
    "2816": ((0, 1, 0), (2, 3, 2)),
}
_BASE = {
    f"{axis}_{motion}"
    for axis in ("head", "back", "legs", "feet")
    for motion in ("up", "down", "stop")
} | {"preset_flat", "memory_recall_1", "memory_program_1"}


class Pump:
    def __init__(self, model: str, service: str) -> None:
        self.service = service
        self.writer, self.reader = (
            ("0000ffe1-0000-1000-8000-00805f9b34fb", "0000ffe2-0000-1000-8000-00805f9b34fb")
            if service == _SPLIT
            else ("49535343-0001-1234-abcd-123456789abc",) * 2
        )
        self.sides = _CHANNELS[model]
        self.channels = {ch for side in self.sides for ch in side}
        self.pressures = [20, 40, 30, 50][: 2 if len(self.channels) <= 2 else 4]
        self.memory = [30, 50, 40, 20][: len(self.pressures)]
        self.active = self.channel = self.start = self.initial = 0
        self.subscribed = False
        self.retry = model == "2608BS"

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if service != self.service:
            raise ValueError("Wrong pump service")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.subscribed = False
        elif action == "before":
            pass
        elif action == "subscribe" and uuid == self.reader:
            self.subscribed = True
        elif action == "write" and uuid == self.writer and self.subscribed:
            self.write(data, now_ms, notify)
        else:
            raise ValueError("Wrong endpoint or missing subscription")
        return b""

    def report(self, notify: Notify) -> None:
        prefix = b"RET>SP>" if len(self.pressures) == 2 else b"RBD>SP>"
        body = bytes(
            (1 << self.channel if self.active else 0, self.active, 0, *self.pressures, *self.memory)
        )
        line = prefix + body.hex().upper().encode() + b"\r\n"
        notify(self.reader, line[:13])
        notify(self.reader, line[13:])

    def write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if self.active:
            change = (now_ms - self.start) // 200
            value = self.initial + (change if self.active == 1 else -change)
            self.pressures[self.channel] = min(60, max(value, 0))
        if data == b"R>DPRC\n":
            notify(self.reader, b"RET>DPRC>bad\n" if self.retry else b"RET>DPRC>3C00640001FF\n")
            self.retry = False
        elif data == b"R>SP\n":
            self.report(notify)
        elif data == b"C>STOPN\n":
            self.active = 0
            self.report(notify)
        elif match := re.fullmatch(rb"C>MEMORY>(C?)([01])\n", data):
            side = int(match[2])
            if side >= len(self.sides) or bool(match[1]) != (len(self.sides[side]) > 1):
                raise ValueError("Wrong memory scope")
            self.active = 0
            for ch in self.sides[side]:
                self.pressures[ch] = self.memory[ch]
            self.report(notify)
        elif match := re.fullmatch(
            rb"C>(FILL|FASTFILL|EXCAPE|MEM_S|SETP)>([0-3])(?:>(0|[1-9][0-9]?))?\n", data
        ):
            verb, index, raw = match.groups()
            ch = int(index)
            if ch not in self.channels or (raw is not None) != (verb == b"SETP"):
                raise ValueError("Invalid channel or target")
            if verb == b"MEM_S":
                self.memory[ch] = self.pressures[ch]
                return
            self.channel = ch
            if verb in (b"FILL", b"EXCAPE"):
                self.active = 1 if verb == b"FILL" else 2
                self.start, self.initial = now_ms, self.pressures[ch]
            else:
                self.active = 0
                self.pressures[ch] = 45 if raw is None else int(raw)
                if self.pressures[ch] > 60:
                    raise ValueError("Pressure exceeds the reported scale")
                self.report(notify)
        else:
            raise ValueError("Unrecognized Smart Air Bed command")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not declared
            and name in _BASE
            and error == "ServiceValidationError"
            and detail
            == "Contract Test Bed does not support adjustable base motors or position presets."
        ):
            return "The pump has pressure memory but no articulated base."
        return None


def build(route: Route) -> Recipe | None:
    model = route.entry_data.get("product_type")
    service = next(iter(route.layout["services"]))
    if (
        route.bed_type != "smart_air_bed"
        or model not in _CHANNELS
        or service not in (_SPLIT, _SHARED)
    ):
        return None
    extra = {}
    for side, channels in enumerate(_CHANNELS[model]):
        select = (
            [set_value("select", "smart_air_side", ("left", "right")[side])]
            if len(_CHANNELS[model]) > 1
            else []
        )
        for index in range(len(channels)):
            zone = (
                [set_value("select", "smart_air_zone", f"zone_{index + 1}")]
                if len(channels) > 1
                else []
            )
            extra[f"pressure:{side}:{index}"] = steps(
                *select,
                *zone,
                press("smart_air_auto"),
                set_value("number", "smart_air_level", 0 if channels[index] == 0 else 50),
                press("smart_air_firm"),
                method("stop_all"),
                press("smart_air_deflate"),
                method("stop_all"),
            )
        extra[f"memory:{side}"] = steps(*select, press("smart_air_save"), press("smart_air_recall"))
    return Recipe(
        Pump(model, service),
        connect=("async_on_connect",),
        lease_control="deflate",
        renew=(1200, 800),
        extra=extra,
    )
