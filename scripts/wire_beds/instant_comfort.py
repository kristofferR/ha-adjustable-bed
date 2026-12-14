"""Instant Comfort 2.6.1 (com.americannationalmfg.instantcomfort2), A59 P2 and P4.

P4 follows the IA-001 correction. The PF4 base has no lumbar forwarding,
release packet or telemetry. The two decrement keys can reach a Malouf
receiver through a mixed pair. Only the individual receiver is modeled here.
IA-002 concerns P1, outside these two layouts.

GATT properties, initial pressures, reply envelopes, travel duration, link
loss and one mismatched channel report on reconnect are synthetic. No app
alarm or hardware pressure memory is inferred from phone settings.
"""

from __future__ import annotations

import re

from scripts.wire_calls import method

from . import FiniteProbe, Notify, Recipe, Route

_SIG = "-0000-1000-8000-00805f9b34fb"
_BASE_WRITE = "d44bc439-abfd-45a2-b575-925416129600"
_AIR_WRITE = "0000ffe1" + _SIG
_AIR_STATUS = "0000ffe2" + _SIG
_HELD = bytes.fromhex("24 25 26 27 3f 40")
_TAPS = bytes.fromhex("2b 2c 2e 2f 31 3c 45 46 47 48 4c 4d 4e 4f")
_TARGETS = frozenset(n * 66 // 45 for n in range(46))


class Malouf:
    """P4. Release ends the active timer, without sending the dormant global key."""

    loss_deadline_ms = 200

    def __init__(self) -> None:
        self.held: int | None = None
        self.last_ms = 0
        self.interrupted: int | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.interrupted = self.held
            self.held = None
        elif action == "before":
            self.held = None
        elif action == "write" and uuid == _BASE_WRITE:
            if len(data) != 5 or data[:3] != b"\x6e\x01\0" or data[4] != (111 + data[3]) % 256:
                raise ValueError("Invalid Instant Comfort PF4 frame, side or checksum")
            key = data[3]
            if self.held is not None and (key != self.held or now_ms - self.last_ms != 200):
                raise ValueError("Expected the same PF4 key every 200 ms")
            if key in _HELD:
                self.held, self.last_ms = key, now_ms
            elif key not in _TAPS:
                raise ValueError("Unreachable PF4 key")
        else:
            raise ValueError("Expected a write on the PF4 base characteristic")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared:
            if self.interrupted == 0x24 and (name, error, detail) == (
                "fault:link_loss",
                "BedNotConnectedError",
                "The bed is not connected. Check that it is powered on and in range, then try again.",
            ):
                return "The PF4 link dropped before the next head-up refresh"
            return None
        if name in {"lumbar_up", "lumbar_down"} and (error, detail) == (
            "ValueError",
            "Choose an available motor and a hold up to 60 seconds",
        ):
            return "The app wrapper has no base lumbar operation"
        if name in {"lights_on", "lights_off"} and (error, detail) == (
            "ServiceValidationError",
            "The selected bed does not support discrete light control.",
        ):
            return "The PF4 light has only a toggle key"
        if (name, error, detail) == ("massage_toggle", "ValueError", "Unsupported base action"):
            return "PF4 offers separate massage zones, wave and off without a global toggle"
        return None


class FourChannelAir:
    """P2. Track one adjustment at a time, including across a lost connection."""

    loss_deadline_ms = 507

    def __init__(self, *, two_channel_on_reconnect: bool = False) -> None:
        self.pressures = [12, 23, 33, 44]  # Left main/lumbar, right main/lumbar in mbar.
        self.pending: tuple[int, int, int] | None = None
        self.subscribed = self.initialized = False
        self.selects = 0
        self.two_channel_on_reconnect = two_channel_on_reconnect
        self.interrupted: tuple[int, int] | None = None
        self.mismatch_reported = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.subscribed = self.initialized = False
            self.selects = 0
            if self.pending:
                self.interrupted = self.pending[:2]
        elif action == "before":
            if self.selects:
                raise ValueError("Incomplete Instant Comfort pressure query")
        elif action == "subscribe" and uuid == _AIR_STATUS and not self.subscribed:
            self.subscribed = True
        elif action == "write" and uuid == _AIR_WRITE and self.subscribed:
            self._write(data, now_ms, notify)
        else:
            raise ValueError("Expected the Instant Comfort air subscription and writer")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        # The next channel waits for an idle poll, even if travel has already ended.
        if self.pending and now_ms >= self.pending[2] and data in (b"R>SP\n", b"C>STOPN\n"):
            channel, pressure, _ = self.pending
            self.pressures[channel] = pressure
            self.pending = None
        if data == b"C>TPCH>0\n" and self.selects < 2:
            self.selects += 1
        elif data == b"R>SP\n" and (self.selects == 2 or (self.initialized and not self.selects)):
            self.selects = 0
            self.initialized = True
            status = int(self.pending is not None)
            if self.interrupted and self.two_channel_on_reconnect and not self.mismatch_reported:
                # A short RET has only two channels. It cannot authorize a four-channel target.
                self.mismatch_reported = True
                self.initialized = False
                report = b"RET>SP>0000000042"
            else:
                report = b"RBD>SP>" + bytes((0, status, 0, *self.pressures)).hex().upper().encode()
            notify(_AIR_STATUS, report)
        elif data == b"C>STOPN\n" and self.selects == 0:
            self.pending = None
        elif self.selects or not self.initialized:
            raise ValueError("Expected a matching pressure report after two channel selects")
        elif match := re.fullmatch(rb"C>SETP>([0-3])>(0|[1-9][0-9]?)\n", data):
            channel, pressure = map(int, match.groups())
            if pressure not in _TARGETS or self.pending:
                raise ValueError("Invalid pressure or concurrent channel adjustment")
            self.pending = channel, pressure, now_ms + 750
        else:
            raise ValueError("Unknown Instant Comfort pressure command")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared or self.interrupted != (2, 0):
            return None
        if (name, error, detail) == (
            "fault:link_loss",
            "ConnectionError",
            "Personal Comfort operation lost its physical session",
        ):
            return "The link dropped during right main adjustment, before the first status poll"
        # Classification runs after the later successful four-channel refresh.
        if self.mismatch_reported and (name, error, detail) == (
            "probe:wrong_layout",
            "ServiceValidationError",
            "The received pressure channels do not match the selected layout",
        ):
            return "Four channels were selected but the first report after reconnect has two"
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "instant_comfort":
        return None
    services = route.layout.get("services", {})
    properties = route.layout.get("properties", {})
    product = route.entry_data.get("product_type")
    if (
        route.variant == "malouf"
        and product == "pf4"
        and _BASE_WRITE in services.get("0000fee9" + _SIG, ())
        and "write" in properties.get(_BASE_WRITE, properties.get("*", ()))
    ):
        return Recipe(
            Malouf(),
            lease_control="head_up",
            renew=(1200, 800),
            extra={
                "fault:link_loss": method("move_head_up"),
                "after_reconnect:feet_down": method("move_feet_down"),
            },
            loss_after_ms=60,
        )
    if (
        route.variant == "anm5"
        and product == "four"
        and {_AIR_WRITE, _AIR_STATUS}.issubset(services.get("0000ffe0" + _SIG, ()))
        and "write" in properties.get(_AIR_WRITE, ())
        and "notify" in properties.get(_AIR_STATUS, ())
    ):
        mismatch = route.receiver_options.get("two_channel_on_reconnect", False)
        extra = {
            "both:left": method("set_pressures", "left", 35, 20),
            "both:unchanged": method("set_pressures", "left", 35, 20),
            "both:right": method("set_pressures", "right", 30, 40),
            "fault:link_loss": method("set_pressures", "right", 5, 5),
        }
        if mismatch:
            extra["probe:wrong_layout"] = method("set_pressures", "right", 50, 50)
            extra["after_reconnect:stop"] = method("stop_all")
        extra["after_reconnect:right"] = method("set_pressures", "right", 50, 50)
        return Recipe(
            FourChannelAir(two_channel_on_reconnect=mismatch),
            finite=FiniteProbe(method("set_pressures", "left", 20, 35), 700, 200),
            extra=extra,
            loss_after_ms=60,
        )
    return None
