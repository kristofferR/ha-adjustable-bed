"""Smart Bed 1.3.1, MLS Sleep 1.2.2 and 瑞梦思Sleep 1.3.4, from their frozen reports.

Findings, speeds and firmware are synthetic. Frames, replies and pushes follow the apps.
"""

from __future__ import annotations

from datetime import date

from scripts.wire_beds import FiniteProbe, Notify, Recipe, Route
from scripts.wire_calls import Description, method

BED_TYPES = ("glamour_smart_bed", "mls_sleep", "ruimengsi_sleep")
_SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
_IO = "0000ffe1-0000-1000-8000-00805f9b34fb"
_ACKS = {bytes.fromhex(f"8e5a{op}01000000") for op in ("38", "39", "3a", "3d", "65", "67", "69")}
_NO_CONTROLS = {
    f"{axis}_{op}" for axis in ("back", "legs", "head", "feet") for op in ("up", "down", "stop")
}


class Mattress:
    def __init__(self, bed_type: str, *, second: bool) -> None:
        self.second = second
        self.smart_bed = bed_type == "glamour_smart_bed"
        self.modes = [0, 1]
        self.level = 2
        self.speed = 3
        self.active = 0
        # Even firmware is soft.
        self.firmware = [1, 3, 2] if self.smart_bed else [3, 5, 4]
        self.ready = self.pushed = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.ready = False
        elif action == "subscribe" and uuid == _IO and not self.ready:
            self.ready = True
        elif action == "write" and uuid == _IO and self.ready:
            self.write(data, notify)
        elif action != "before":
            raise ValueError("unexpected mattress GATT operation")
        return b""

    def _checked(self, data: bytes) -> None:
        lost = 0
        if data[:3] in (b"\x8e\x5a\x35", b"\x8e\x5a\x36"):
            size = 11
            lost = date(2000 + data[3], data[4], data[5]).weekday()
        elif data[:3] in (b"\xa5\xa5\x0d", b"\x8e\x5a\x32", b"\x0e\x20\x01"):
            size = 7
        else:
            size = 9
        if len(data) != size or sum(data[:-2]) + lost != int.from_bytes(data[-2:], "big"):
            raise ValueError("invalid mattress frame")

    def write(self, data: bytes, notify: Notify) -> None:
        self._checked(data)
        head, op, value = data[:3], data[:3].hex(), data[3]
        if data[:7] in _ACKS or op in ("8e5a35", "8e5a36"):
            return

        def reply(*payload: int) -> None:
            notify(_IO, head + bytes(payload))

        def push(code: int, *payload: int) -> None:
            notify(_IO, bytes((0x8E, 0x5A, code, *payload)))

        zones = [*range(1, 7)]
        if op == ("8e5a32" if self.smart_bed else "a5a50d"):
            reply(*self.firmware)
        elif op == "8e5a30":
            reply(self.modes[value], 2, 0xD0, 0, 0, 0)
        elif op == "8e5a31":
            self.modes[value] = data[4]
            reply(data[4], *bytes(8))
            push(0x3D, *self.modes)
            if not self.pushed:
                self.pushed = True
                push(0x35, 0)
                push(0x38, 2, 0, 1, 3, 4, 5, 0, 0, 0, 9, 8, 7, 6, 5, 4)
                push(0x3A, 0, *(v for i in zones for v in (i * 10, i * 10 + 1)))
                push(0x39, 0, 12, 7)
        elif op == "8e5a42":
            reply(0x20 | self.level)
        elif op == "8e5a44":
            reply(self.speed)
        elif op == "0e2001":
            reply(1)
        elif self.smart_bed and op == "8e5a41":
            self.level = value & 15
            reply(1)
        elif self.smart_bed and op == "8e5a43":
            self.speed = value
            reply(1)
        elif not self.smart_bed and op == "8e5a45":
            self.active = {0: self.active, 1: 1, 2: 0}[value]
            reply(self.active)
        elif not self.smart_bed and op == "8e5a48":
            self.firmware[2] = 4 + value
            reply(value)
        elif op == "8e5a60":
            reply(value)
        elif op == "8e5a61":
            reply(0)
        elif op == "8e5a62":
            reply(0, 1, 10, 1)
        elif op == "8e5a63":
            reply(1)
        elif not self.smart_bed and op in ("8e5a6a", "8e5a6b"):
            reply(0, 4, *bytes(6), *zones)
        elif not self.smart_bed and op == "8e5a6c":
            reply(*zones, *zones)
        elif op == "8e5a64":
            reply(1)
            push(0x65, 0, 0, *zones, *zones)
        elif op == "8e5a66":
            reply(1)
            push(0x67, 0, 0, *zones)
        elif op == "8e5a68":
            reply(1)
            push(0x69, 0x3F, *zones, 7, 8)
        else:
            raise ValueError("unexpected mattress command")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if name == "sync_clock" and self.second and error == "ServiceValidationError":
            return "The apps never set the clock on the second link of a pair."
        return absent_controls(name, error, declared=declared)


def absent_controls(name: str, error: str, *, declared: bool) -> str | None:
    if declared or error != "ServiceValidationError":
        return None
    if name in _NO_CONTROLS | {"stop_all", "preset_flat"} or name.startswith("memory_"):
        return "The mattress has no motors, base positions or STOP."
    return None


def build(route: Route) -> Recipe | None:
    if route.layout.get("services", {}).get(_SERVICE) != [_IO]:
        return None
    first = route.variant != "right" or route.bed_type != "mls_sleep"
    first = first and route.variant != "right_pair"
    extra: dict[str, Description] = {
        "check:self": method("self_check", load=False, proceed=True),
    }
    if route.bed_type != "glamour_smart_bed":
        extra["feel:soft"] = method("set_feel", "soft")
    # Receivers without a clock interrupt the three-step feel change.
    finite = (
        FiniteProbe(method("sync_clock"), 12, 3, cancel_only=True)
        if first
        else FiniteProbe(method("set_feel", "soft"), 5, 3, cancel_only=True)
    )
    return Recipe(
        Mattress(route.bed_type, second=not first),
        finite=finite,
        extra=extra,
        first_command=None if route.bed_type == "glamour_smart_bed" else "button:mattress_activate",
    )
