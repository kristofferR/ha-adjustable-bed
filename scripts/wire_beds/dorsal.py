"""Dorsal 1.0.4 (com.germany.dorsal, 310401) and ROOMI bed 1.0.3
(com.richmat.roomi, 103000). Sources are Dorsal's corrected scope, restored
cards, notification events and vectors and the independent S655 Plus report.

The Roomi page inside Dorsal has fixed framed buttons. S655 Plus uses the
selected transport and releases only directions. The two reports independently
give the same button numbers. Delivery after queries, the missing initial lamp
reports, stored alarm history, link loss and motion are synthetic. Raw channel
IDs, starting values and field widths follow the motor-angle vector. The axis
mapping, speed, bounds and sample interval are illustrative, with no claim
about angles in degrees, physical travel or a stop after disconnection.
"""

from __future__ import annotations

from dataclasses import dataclass

from scripts.wire_calls import method

from . import Notify, Recipe, Route
from ._richmat_layouts import ALL_OFF

_NORDIC = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_WRITERS = {
    _NORDIC: "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
    "0000fee9-0000-1000-8000-00805f9b34fb": "d44bc439-abfd-45a2-b575-925416129600",
}
_GENERIC = "00001801-0000-1000-8000-00805f9b34fb"
_CHANGED = "00002a05-0000-1000-8000-00805f9b34fb"
_RAW = (b"\x00", b"\x01", b"\x01")
_FRAMED = tuple(map(bytes.fromhex, ("6e02010071", "6e08010178", "6e0a000179")))
_CLOCK = bytes.fromhex("6e09010078")
_LIGHT = bytes.fromhex("6e0e00037f")
_WHITE = (bytes.fromhex("6e200903010200009d"), bytes.fromhex("6e200903010200019e"))
_LIST = bytes.fromhex("6e2008050100009c")
_STORED = {
    "list": bytes.fromhex("6e200d0501020200061e023e09"),
    "push": bytes.fromhex("6e200f0501030201061e003e2499c8"),
}
_SYNC = ("set_synchro_on", "set_synchro_off")


@dataclass(frozen=True)
class Panel:
    held: bytes
    release: bytes
    single: bytes
    light: int | None = 0x3C


_ROOMI_MOVES = bytes.fromhex("24 25 26 27 3f 40 41 42")
_ROOMI_BUTTONS = bytes.fromhex("31 3c 2e 2b 2f 2c 45 66 46 69 59 65 58 64 5f 63 61 5e 48 4c 4e")
_PANELS = {
    "cprn": Panel(
        bytes.fromhex("24 25 26 27 31"), bytes.fromhex("3c bc bd"), bytes.fromhex("45 66 46 69")
    ),
    "corn": Panel(
        # Head and foot carry their own short keys on this project (a9c001, a9bf01).
        bytes.fromhex("24 25 26 27 56 57 3f 40 41 42"),
        bytes.fromhex("3c bc bd"),
        bytes.fromhex("45 66 46 69 2e 2b 2f 2c"),
    ),
    "A0RM": Panel(
        bytes.fromhex("24 25 26 27 3f 40"),
        bytes.fromhex("31 4c 4e 48 5e"),
        bytes.fromhex("58 64 46 69 45 66 2e 2b 2f 2c 30 2d"),
        None,
    ),
    "A3RM": Panel(
        bytes.fromhex("24 25 26 27 29 2a"),
        bytes.fromhex("31 59 58 45 3c 5f 34 48 35 63 61"),
        bytes.fromhex("2e 2b 2f 2c"),
    ),
    "X1RM": Panel(bytes.fromhex("24 25 26 27"), b"\x31", bytes.fromhex("45 66 46 69"), None),
    "roomi": Panel(_ROOMI_MOVES, _ROOMI_BUTTONS, b""),
    "roomi_s655_plus": Panel(_ROOMI_MOVES, b"", _ROOMI_BUTTONS),
}
_A3_SINGLE = Panel(
    bytes.fromhex("35 36 37 38 39 41"),
    bytes.fromhex("31 32 33 34 46 4c 48 4a 4b 5f 63 61"),
    bytes.fromhex("42 2b 44 2c"),
    0x46,
)
_UNAVAILABLE = {
    "cprn": ("preset_tv", "memory_recall_1", "memory_program_1"),
    "corn": ("preset_flat", "preset_tv"),
    "A3RM": ("preset_anti_snore", *_SYNC),
    "A0RM": ("lights_toggle", *_SYNC),
    "X1RM": ("preset_tv", "memory_recall_1", "memory_program_1", "lights_toggle", *_SYNC),
    "roomi": ("preset_tv", *_SYNC),
    "roomi_s655_plus": _SYNC,
}


def _checked(body: bytes) -> bytes:
    return body + bytes([sum(body) & 0xFF])


class Dorsal:
    loss_deadline_ms = 300

    def __init__(
        self,
        project: str,
        tx: str,
        rx: str,
        *,
        raw: bool,
        changed: bool,
        delay_light: bool,
        stored_alarm: str = "push",
        fragment_angle: bool = False,
    ) -> None:
        self.project = project
        self.tx, self.rx = tx, rx
        self.subscriptions = (_CHANGED, rx) if changed else (rx,)
        self.raw = raw
        self.panel = _A3_SINGLE if raw and project == "A3RM" else _PANELS[project]
        self.s655 = project == "roomi_s655_plus"
        probes = _RAW if raw else _FRAMED
        if self.s655:
            self.startup = probes
        elif project == "roomi":
            self.startup = probes[:1]
        else:
            self.startup = (probes[0], *probes)
        self.query_light = probes[2]
        self.step = -len(self.subscriptions)
        self.delay_light = delay_light
        self.missed = 0
        self.light = True
        self.alarms: dict[int, bytes] = {}
        if project == "cprn":
            self.alarms[2] = _STORED[stored_alarm]
        elif project == "X1RM":
            # A normal mode and an opaque mode, both initially enabled.
            self.alarms[1] = _checked(bytes.fromhex("6e200d0501020100061e4601"))
            self.alarms[2] = _checked(bytes.fromhex("6e200e0501020200061eff3f24"))
        self.listed = False
        self.lost_moving = False
        self.held: int | None = None
        self.angles = [110, 300]
        self.fragment_angle = fragment_angle
        self.last_ms = self.next_sample_ms = 0

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_moving = self.held == 0x24
            self.held = None
            self.listed = False
            self.step = -len(self.subscriptions)
        elif action == "subscribe" and self.step < 0 and uuid == self.subscriptions[self.step]:
            self.step += 1
        elif action == "before":
            if self.step != len(self.startup):
                raise ValueError("incomplete Dorsal startup")
            if self.held is not None:
                raise ValueError("missing Dorsal STOP")
            self.listed = False
        elif action == "write" and uuid == self.tx and self.step >= 0:
            if self.step < len(self.startup):
                if data != self.startup[self.step]:
                    raise ValueError("unexpected Dorsal startup frame")
                self.step += 1
                if len(self.startup) > 1 and self.step == len(self.startup) - 1:
                    notify(self.rx, _CLOCK)
                elif len(self.startup) > 1 and self.step == len(self.startup):
                    notify(self.rx, _LIGHT)
            elif self.held is None and data == self.query_light:
                if self.delay_light and self.missed < 2:
                    self.missed += 1
                elif not self.s655 and self.panel.light is not None:
                    notify(self.rx, _WHITE[self.light])
            elif (
                self.held is None
                and self.project in ("cprn", "X1RM")
                and data.startswith(b"\x6e\x20")
            ):
                self._alarm(data, notify)
            else:
                self._control(data, now_ms, notify)
        else:
            raise ValueError("unexpected Dorsal GATT operation")
        return b""

    def _alarm(self, data: bytes, notify: Notify) -> None:
        if data == _LIST:
            self.listed = True
            for record in self.alarms.values():
                notify(self.rx, record)
            return
        if not self.listed or len(data) < 8 or data[6] not in self.alarms:
            raise ValueError("Dorsal alarm must be read before modification")
        self.listed = False
        slot = data[6]
        if data == _checked(bytes.fromhex("6e2008050201") + bytes([slot])):
            del self.alarms[slot]
            return
        previous = self.alarms[slot]
        if self.project == "X1RM" and previous[10] in (0x45, 0x46):
            if (
                len(data) != 13
                or data[2:6] != b"\x0d\x05\x01\x01"
                or data[7] != 0
                or data[8] >= 24
                or data[9] >= 60
                or data[10] not in (0x45, 0x46)
                or _checked(data[:-1]) != data
            ):
                raise ValueError("invalid X1RM alarm edit")
        else:
            # Toggle bit 0 only. Preserve the days, mode, selector and opaque tail.
            toggle = bytearray(previous[:-1])
            toggle[5] = 1
            toggle[11] ^= 1
            if data != _checked(bytes(toggle)):
                raise ValueError("invalid Dorsal alarm toggle")
        self.alarms[slot] = _checked(previous[:6] + data[6:-1])

    def _control(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if self.raw and self.project != "roomi":
            if len(data) != 1:
                raise ValueError("expected one Dorsal byte")
            key = data[0]
        elif self.project == "roomi" and self.held is None and data == b"\x46":
            # The separate trigger bypasses the fixed widget builder on Nordic.
            return
        else:
            if len(data) != 5 or data[:3] != b"\x6e\x01\x00" or data != _checked(data[:4]):
                raise ValueError("invalid Dorsal control frame")
            key = data[3]
        if key == 0x6E:
            self.held = None
            return
        if self.held is not None and (key != self.held or key not in self.panel.held):
            raise ValueError("Dorsal control changed before STOP")
        if key in self.panel.held:
            if not self.s655:
                self._motion(key, now_ms, notify)
            self.held = key
        elif key in self.panel.release or key == ALL_OFF:
            self.held = key
        elif key not in self.panel.single:
            raise ValueError("unknown Dorsal project control")
        if key == self.panel.light and not self.s655:
            self.light = not self.light
            if not self.delay_light or self.missed >= 2:
                notify(self.rx, _WHITE[self.light])

    def _motion(self, key: int, now_ms: int, notify: Notify) -> None:
        # Sample the two synthetic channels on the first refresh and every second.
        moves = (
            (0x35, 0x38, 0x37, 0x41, 0x36, 0x39)
            if self.panel is _A3_SINGLE
            else (0x24, 0x25, 0x26, 0x27, 0x56, 0x57)
            if self.project == "corn"
            else (0x24, 0x25, 0x26, 0x27, 0x29, 0x2A)
        )
        if key not in moves:
            return
        if self.held is None:
            self.last_ms = self.next_sample_ms = now_ms
        index = moves.index(key)
        delta = (now_ms - self.last_ms) // 100 * (-1 if index % 2 else 1)
        self.last_ms = now_ms
        for channel in range(2):
            if index // 2 in (channel, 2):
                self.angles[channel] = max(0, min(65535, self.angles[channel] + delta))
        if now_ms >= self.next_sample_ms:
            self.next_sample_ms = now_ms + 1000
            body = (
                b"\x6e\x20\x0d\x01\x03\x02\x01"
                + self.angles[0].to_bytes(2)
                + b"\x02"
                + self.angles[1].to_bytes(2)
            )
            packet = _checked(body)
            if self.fragment_angle:
                # The first sample spans callbacks. Its tail shares a callback
                # with the common packed motor report (RX-FOCUSED-02).
                self.fragment_angle = False
                notify(self.rx, packet[:9])
                notify(self.rx, packet[9:] + bytes.fromhex("6e90391400"))
            else:
                notify(self.rx, packet)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.lost_moving
            and self.project == "cprn"
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The link dropped with head up active, before the next refresh."
        if declared or error != "ServiceValidationError":
            return None
        if (
            name in _UNAVAILABLE[self.project]
            and detail == "The selected Dorsal project does not offer this control."
        ):
            return f"The {self.project} layout has no {name} control."
        if (
            self.delay_light
            and self.missed == 2
            and name in ("lights_on", "lights_off")
            and detail
            == "The light's state is not known yet. Use the bed's remote or Toggle light once so the bed reports it, then try again."
        ):
            return "This probe precedes the first white LED status. A capability reply alone is insufficient."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "dorsal" or not route.variant:
        return None
    project = route.variant
    product = route.entry_data.get("product_type")
    if project == "restored" and product in ("A0RM", "A3RM", "X1RM"):
        project = product
    elif project not in ("cprn", "corn") and not (
        project in ("roomi", "roomi_s655_plus") and product == ""
    ):
        return None
    services = route.layout.get("services", {})
    candidates = [service for service in services if service in _WRITERS]
    if len(candidates) != 1:
        return None
    service = candidates[0]
    raw = service == _NORDIC
    if project == "roomi" and not raw:
        return None
    chars = services[service]
    props = route.layout.get("properties", {})
    default = props.get("*", ("write", "notify", "indicate"))
    tx = _WRITERS[service]
    if chars.count(tx) != 1 or "write" not in props.get(tx, default):
        return None
    rx = next((char for char in chars if "notify" in props.get(char, default)), None)
    if rx is None:
        return None
    changed = _CHANGED in services.get(_GENERIC, ()) and bool(
        {"notify", "indicate"}.intersection(props.get(_CHANGED, default))
    )
    delay = route.receiver_options.get("delay_light", False)
    drop = route.receiver_options.get("drop_motion", False)
    extra = {}
    if delay:
        extra["confirmed:lights_on"] = method("lights_on")
        extra["confirmed:lights_off"] = method("lights_off")
    if project == "cprn":
        extra.update(
            {
                "alarm:enable": method("change_stored_alarm", 2, True),
                "alarm:readback": method("refresh_alarms"),
                "alarm:disable": method("change_stored_alarm", 2, False),
                "alarm:delete": method("change_stored_alarm", 2, None),
                "alarm:empty": method("refresh_alarms"),
            }
        )
    elif project == "X1RM":
        # Product 0592 offers zero gravity and anti-snore in the alarm editor.
        extra["alarm:weekly"] = method(
            "configure_alarm",
            {
                "alarm": {
                    "enabled": True,
                    "slot": 1,
                    "hour": 7,
                    "minute": 15,
                    "weekdays": [0, 2, 4],
                    "wake_action": "zero_g",
                    "reference_time": "local_start",
                    "record_identity": None,
                }
            },
        )
        extra["alarm:readback"] = method("refresh_alarms")
        extra["alarm:delete"] = method("change_stored_alarm", 1, None)
        extra["alarm:disable"] = method("change_stored_alarm", 2, False)
        extra["alarm:remaining"] = method("refresh_alarms")
    if drop:
        extra["fault:link_loss"] = method("move_head_up")
        extra["after_reconnect:head_down"] = method("move_head_down")
    return Recipe(
        Dorsal(
            project,
            tx,
            rx,
            raw=raw,
            changed=changed,
            delay_light=delay,
            stored_alarm=route.receiver_options.get("stored_alarm", "push"),
            fragment_angle=route.receiver_options.get("fragment_angle", False),
        ),
        connect=("async_discover_capabilities", "async_on_connect", "async_after_connect"),
        observe_after_notify=("dorsal",),
        observe_after={"alarm:empty": ("dorsal",)} if project == "cprn" else {},
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=250 if drop else None,
    )
