"""Smart Zone Bed 1.0.3 (my.smart_bed), PV20, E05–E11 and RX-RET/RBD-SP.

The app selects a product, writes on FFE1 and tries both notification roles.
Its ordinary SP examples seed the pressures, flags, memory and chunk boundaries.
The emitting role, pairing of layout to product, pump rate, auto-fill target,
memory effects, poll response timing and loss during a press are synthetic.
These are pressure readings, with no motor position or command acknowledgement.
"""

from __future__ import annotations

import re

from scripts.wire_calls import method, press, steps

from . import Notify, Recipe, Route

_SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
_FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
_FFE2 = "0000ffe2-0000-1000-8000-00805f9b34fb"
_BASE_PROBES = {
    f"{axis}_{direction}"
    for axis in ("head", "back", "legs", "feet")
    for direction in ("up", "down", "stop")
} | {"preset_flat", "memory_recall_1", "memory_program_1"}


class SmartZoneBed:
    loss_deadline_ms = 400  # The poll at the next tick notices the lost link.

    def __init__(self, model: str, notifiers: tuple[str, ...], source: str) -> None:
        self.notifiers = notifiers
        self.source = source
        self.subscribed = 0
        self.six = model == "6ZONE"
        self.pressure = [30, 32, 33, 34] if self.six else [30, 32]
        self.memory = [35, 36, 37, 38] if self.six else [34, 35]
        self.selected = 2 if self.six else 0
        self.activity = 0
        self.started = 0
        self.initial = 0
        self.lost_held = False

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if service != _SERVICE:
            raise ValueError("PV20 requires FFE0")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_held = self.six and self.activity == 2 and self.selected == 3
            self._advance(now_ms)
            self.subscribed = self.activity = 0
        elif action == "before":
            if self.activity in (1, 2):
                # A single numeric FILL that returned immediately is also the
                # two-chamber auto-fill click. A held adjustment needs STOPN.
                if self.six or self.activity != 1 or now_ms != self.started:
                    raise ValueError("PV20 adjustment ended without STOPN")
                self.pressure[self.selected] = 45
                self.activity = 0
        elif action == "subscribe":
            if self.subscribed >= len(self.notifiers) or self.notifiers[self.subscribed] != uuid:
                raise ValueError("unexpected PV20 subscription order")
            self.subscribed += 1
        elif action == "write" and uuid == _FFE1 and self.subscribed == len(self.notifiers):
            self._write(data, now_ms, notify)
        else:
            raise ValueError("unexpected PV20 GATT operation")
        return b""

    def _advance(self, now_ms: int) -> None:
        if self.activity in (1, 2):
            travel = (now_ms - self.started) // 200
            value = self.initial + (travel if self.activity == 1 else -travel)
            self.pressure[self.selected] = max(0, min(60, value))

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if data == b"R>SP\n":
            self._advance(now_ms)
            flags = self.activity | (0x80 if self.six else 0)
            body = bytes((1 << self.selected, flags, 60, *self.pressure, *self.memory))
            line = (b"RBD>SP>" if self.six else b"RET>SP>") + body.hex().upper().encode() + b"\n"
            if self.six:
                notify(self.source, line)
            else:
                notify(self.source, line[:12])
                notify(self.source, line[12:])
            if self.activity == 0x0C:
                self.activity = 0
            return
        if self.activity in (1, 2):
            if data != b"C>STOPN\n":
                raise ValueError("PV20 command before STOPN")
            self._advance(now_ms)
            self.activity = 0
            return
        match = re.fullmatch(rb"C>(FILL|EXCAPE|TPCH|MEMORY|MEM_S)>(C?)([0-3])\n", data)
        if not match:
            raise ValueError("invalid PV20 frame")
        verb, whole, digit = match.groups()
        index = int(digit)
        if verb in (b"MEMORY", b"MEM_S") or whole:
            if bool(whole) != self.six or index > 1 or verb not in (b"FILL", b"MEMORY", b"MEM_S"):
                raise ValueError("invalid PV20 side selector")
            width = 2 if self.six else 1
            self.selected = index * width
            side = slice(self.selected, self.selected + width)
            self.activity = 0
            if verb == b"MEM_S":
                self.memory[side] = self.pressure[side]
            elif verb == b"MEMORY":
                self.pressure[side] = self.memory[side]
                self.activity = 0x0C  # Both memory-target display flags on the next sample.
            else:
                self.pressure[side] = [45] * width
            return
        if index >= len(self.pressure):
            raise ValueError("invalid PV20 chamber")
        self.selected = index
        self.activity = {b"TPCH": 0, b"FILL": 1, b"EXCAPE": 2}[verb]
        self.started, self.initial = now_ms, self.pressure[index]

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not declared
            and name in _BASE_PROBES
            and error == "ServiceValidationError"
            and detail
            == "Contract Test Bed does not support adjustable base motors or position presets."
        ):
            return "PV20 adjusts air pressure and stores one pressure memory per side."
        if (
            declared
            and name == "fault:link_loss"
            and self.lost_held
            and error == "BedNotConnectedError"
            and detail
            == "The receiver did not provide the write and notification characteristics used by Smart Zone Bed."
        ):
            return "The link dropped during right lumbar deflation, before release on that link."
        return None


def build(route: Route) -> Recipe | None:
    model = route.entry_data.get("product_type")
    if (
        route.bed_type != "smart_zone_bed"
        or route.variant not in (None, "auto")
        or model not in ("2ZONE", "iZONE", "6ZONE")
    ):
        return None
    chars = route.layout.get("services", {}).get(_SERVICE, [])
    properties = route.layout.get("properties", {})
    default = properties.get("*", ("write", "write-without-response", "notify"))
    notifiers = tuple(
        uuid
        for uuid in (_FFE2, _FFE1)
        if uuid in chars and "notify" in properties.get(uuid, default)
    )
    if (
        chars.count(_FFE1) != 1
        or chars.count(_FFE2) > 1
        or not {"write", "write-without-response"}.intersection(properties.get(_FFE1, default))
        or not notifiers
    ):
        return None
    source = route.receiver_options.get("report_on", notifiers[0])
    if source not in notifiers:
        raise ValueError("PV20 status source is not a notifier")
    control = "decrease_right_pressure" if model == "2ZONE" else "decrease_right_lumbar_pressure"
    poll = method("async_refresh_diagnostics")
    extra = {
        "pressure:released": poll,
        "memory:readback": steps(press("smart_zone_bed_recall_right"), poll),
    }
    loss = route.receiver_options.get("drop_while_held", False)
    if loss:
        extra["fault:link_loss"] = method("hold_control", control, 1000)
        extra["after_reconnect:pressure"] = method("hold_control", control, 1000)
        extra["after_reconnect:released"] = poll
    return Recipe(
        SmartZoneBed(model, notifiers, source),
        lease_control=control,
        renew=(1200, 800),
        loss_after_ms=250 if loss else None,
        extra=extra,
    )
