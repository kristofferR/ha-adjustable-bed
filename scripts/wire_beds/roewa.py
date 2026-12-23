"""RÖWA Fernbedienung 1.1.0, de.dewertokin.roewaremote, full-contract report.

HA combines the identity reads and activation on each link. Identity, initial
light, the timing and effects of indicator reports and link loss are synthetic.
The store indicator clears on the first slot press here. It proves no save.
Release ends the refresh. There is no STOP frame or position report.
"""

from __future__ import annotations

from dataclasses import dataclass

from scripts.wire_beds import Notify, Recipe, Route
from scripts.wire_calls import method

TX = "62741525-52f9-8864-b1ab-3b3a8d65950b"
RX = "62741625-52f9-8864-b1ab-3b3a8d65950b"
NAME = "90311625-25fa-3346-12ef-3cfb7a2556ac"
FIRMWARE = "00002a26-0000-1000-8000-00805f9b34fb"
MODEL = "00002a24-0000-1000-8000-00805f9b34fb"

_START = (
    ("read", FIRMWARE, b"", b"1.0"),
    ("read", MODEL, b"", b"Roewa"),
    ("subscribe", RX, b"", b""),
    ("write", TX, b"\x01\x04", b""),
)
_AXES = {
    "remote2Drive": ("back", "legs"),
    "remote3Drive": ("back", "legs", "feet"),
    "remote4Drive": ("head", "back", "legs", "feet"),
}
_DIRECTIONS = {"head": (1, 2), "back": (4, 8), "legs": (16, 32), "feet": (64, 128)}
_SLOTS = (0x1000, 0x2000, 0x4000, 0x8000)
_STORE, _LIGHT = 0x10000, 0x20000


@dataclass
class Roewa:
    # A drop between the second and third writes is noticed on the next refresh.
    loss_write_count = 2
    loss_deadline_ms = 174

    axes: tuple[str, ...]
    rename: bool
    indicators: int
    stage: int = 0
    latch_until: int = 0
    held: int | None = None
    lost_held: bool = False

    def _report(self, notify: Notify) -> None:
        notify(RX, b"\x00\x0b" + self.indicators.to_bytes(4, "big") + b"\x00\x03\x00\x00")

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_held = self.held == 8
            self.held = None
            self.stage = self.latch_until = 0
            return b""
        if self.stage < len(_START):
            expected, target, request, reply = _START[self.stage]
            if (action, uuid, data) != (expected, target, request):
                raise ValueError("RÖWA setup out of order")
            self.stage += 1
            if self.stage == len(_START):
                self._report(notify)
            return reply
        if action == "before":
            self.held = None
            return b""
        if action != "write":
            raise ValueError("unexpected RÖWA operation")
        if uuid == NAME and self.rename:
            name = data[2:].decode("utf-8")
            units = len(name.encode("utf-16-le")) // 2
            if not name or data[:2] != bytes((units & 255, 4)):
                raise ValueError("invalid RÖWA name record")
            return b""
        if uuid != TX or len(data) != 6 or data[:2] != b"\x04\x02":
            raise ValueError("invalid RÖWA action")
        word = int.from_bytes(data[2:], "big")
        if now_ms < self.latch_until or self.held not in (None, word):
            raise ValueError("overlapping RÖWA actions")
        if word in (_STORE, _LIGHT):
            self.latch_until = now_ms + 250
            if word == _STORE:
                self.indicators |= _STORE
            else:
                self.indicators ^= _LIGHT
            self._report(notify)
        elif word in _SLOTS or word == 0xAA or any(word in _DIRECTIONS[a] for a in self.axes):
            self.held = word
            if word in _SLOTS and self.indicators & _STORE:
                self.indicators &= ~_STORE
                self._report(notify)
        else:
            raise ValueError("unknown RÖWA key for this layout")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "fault:link_loss"
            and self.lost_held
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The link dropped while the back-down refresh was active."
        if not declared and error == "ServiceValidationError":
            for axis in ("head", "feet"):
                if (
                    axis not in self.axes
                    and name in (f"{axis}_up", f"{axis}_down")
                    and detail == f"Contract Test Bed does not support {axis}."
                ):
                    return f"The selected remote has no {axis} controls."
        return None


def build(route: Route) -> Recipe | None:
    layout = route.variant or route.entry_data.get("protocol_variant", "remote2Drive")
    if route.bed_type != "roewa" or layout not in _AXES:
        return None
    # The app searches all discovered services by characteristic and property.
    chars = {uuid for service in route.layout.get("services", {}).values() for uuid in service}
    props = route.layout.get("properties", {})

    def offers(uuid: str, *roles: str) -> bool:
        return uuid in chars and not set(roles).isdisjoint(props.get(uuid, props.get("*", roles)))

    if not (
        offers(TX, "write")
        and offers(RX, "read")
        and offers(RX, "notify", "indicate")
        and offers(FIRMWARE, "read")
        and offers(MODEL, "read")
    ):
        return None
    indicators = _LIGHT if route.receiver_options.get("light_on") else 0
    bed = Roewa(_AXES[layout], offers(NAME, "write"), indicators)
    extra = {"probe:lights_off_again": method("lights_off")}
    if bed.rename:
        extra["probe:rename_ab"] = method("rename_device", "AB")
    extra["fault:link_loss"] = method("hold_control", "back_down", 1000)
    extra["probe:reconnected"] = method("move_legs_up")
    return Recipe(bed, renew=(1200, 800), extra=extra, loss_after_ms=135)
