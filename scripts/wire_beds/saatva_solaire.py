"""Solaire 2.0.0 TX01–18, RX01/06 and Digital Sleep 2.0.0 V01–18, R1/R4/R5.

Synthetic pressure steps and memory effects.
"""

import re

from scripts.wire_calls import method, press, set_value, steps

from . import FiniteProbe, Notify, Recipe, Route

_SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
_IO = "0000ffe1-0000-1000-8000-00805f9b34fb"


class Solaire:
    def __init__(self, dual: bool, four_channels: bool) -> None:
        self.dual = dual
        self.four_channels = four_channels  # Pump 2618BD answers with RBD.
        self.subscribed = False
        self.auto_fill = False
        self.pressure = [33, 16]
        self.memory = [[16, 17], [48, 64]]

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if service != _SERVICE:
            raise ValueError("Unexpected Solaire service")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            return b""
        if action == "disconnect":
            self.subscribed = False
        elif action == "subscribe" and uuid == _IO and not self.subscribed:
            self.subscribed = True
        elif action == "write" and uuid == _IO and self.subscribed:
            self._write(data, notify)
        else:
            raise ValueError("Unexpected Solaire operation")
        return b""

    def _write(self, data: bytes, notify: Notify) -> None:
        if data in (b"R>SP2\n", b"R>SP\n"):
            flags = 128 if self.auto_fill else 0
            common = bytes([66, *self.pressure, *self.memory[0]])
            if self.four_channels:
                # The app reads no field from the extended reply.
                body = b"RBD>SP2>" + b"00" * 27 if data == b"R>SP2\n" else b"RBD>SP>" + bytes(
                    [0, flags, 66, *self.pressure, 0, 0, *self.memory[0], 0, 0]
                ).hex().upper().encode()
                for offset in range(0, len(body) + 1, 20):
                    notify(_IO, (body + b"\n")[offset:offset + 20])
            elif data == b"R>SP\n":
                body = bytes([0, flags]) + common
                notify(_IO, b"RET>SP>" + body.hex().upper().encode() + b"\n")
            else:
                body = bytes([0, flags, 0]) + common + bytes.fromhex("0A0B1234ABCD") + bytes(self.memory[1])
                frame = b"RET>SP2>" + body.hex().upper().encode() + b"\n"
                for offset in range(0, len(frame), 20):
                    notify(_IO, frame[offset:offset + 20])
            return
        if data in (b"SET>AFILL>ON\n", b"SET>AFILL>OFF\n"):
            self.auto_fill = data == b"SET>AFILL>ON\n"
            return
        match = re.fullmatch(rb"C>(TPCH|FILL|EXCAPE|MEMORY|MEM_S)(_X2)?>([01])\n", data)
        if not match:
            raise ValueError("Unexpected Solaire command")
        verb, suffix, digit = match.groups()
        ch = int(digit)
        if not self.dual and (ch or verb == b"TPCH"):
            raise ValueError("Unexpected single mattress selector")
        if verb in (b"MEMORY", b"MEM_S"):
            memory = self.memory[int(bool(suffix))]
            if verb == b"MEMORY":
                self.pressure[ch] = memory[ch]
            else:
                memory[ch] = self.pressure[ch]
        elif suffix:
            raise ValueError("Only memory commands have a second slot")
        elif verb != b"TPCH":
            self.pressure[ch] += 3 if verb == b"FILL" else -3

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not declared and error == "ServiceValidationError"
            and detail == "Contract Test Bed does not support adjustable base motors or position presets."
            and (name in {"preset_flat", "memory_recall_1", "memory_program_1"}
                 or re.fullmatch(r"(head|back|legs|feet)_(up|down|stop)", name))
        ):
            return "Solaire controls mattress pressure and pressure memories only."
        return None


def build(route: Route) -> Recipe | None:
    size = route.entry_data.get("product_type")
    if size not in ("single_queen", "dual_queen", "dual_king") or route.variant not in (None, "auto"):
        return None
    dual = size != "single_queen"
    side = "side_1" if dual else "single"
    increase = press(f"solaire_increase_{side}")
    recall = press(f"solaire_recall_2_{side}")
    poll = method("async_refresh_diagnostics")
    return Recipe(
        Solaire(dual, bool(route.receiver_options.get("four_channels"))),
        finite=FiniteProbe(increase, 5, 3, cancel_only=True),
        extra={
            "auto_fill:readback": steps(set_value("switch", "solaire_auto_fill", True), recall, poll, poll),
            "pressure:readback": steps(increase, poll),
            "memory:readback": steps(recall, poll),
        },
    )
