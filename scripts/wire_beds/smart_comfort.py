"""Smart Comfort P1, com.synargy.okin 1.1.0 (12) and com.synergy.okin 2.2.0 (16).

The sealed SYNARGY E03–E08 tables and Synergy command and parser tables
agree on the 25 actions (cluster 024). Only SYNARGY establishes a 500 ms
post-discovery wait before subscribing. ATT write mode is a GATT fixture
choice. Both cases retain the synthetic all-accessory 0x89 TurnSeat.

Accessory defaults come from each app's own device example. Replies lack
a proven seat field. We simulate separate state behind the masked queries.
Travel, saved targets and telemetry timing are synthetic. Unsolicited ripple
samples on refresh, release or changed recall are not acknowledgments.
"""

from dataclasses import dataclass, field

from scripts.wire_calls import method, set_value, steps

from . import Notify, Recipe, Route

BED_TYPES = ("smart_comfort_synargy", "smart_comfort_synergy")
_SIG = "-0000-1000-8000-00805f9b34fb"
_WRITE = "0000ffe9" + _SIG
_STATUS = "0000ffe4" + _SIG
_NAME = "0000ff91" + _SIG
_SEATS = {1: 0, 2: 1, 4: 2}
_LIMITS = (0x1F3C, 0x2E5B, 0x272C)
_VELOCITY = {
    0x0001: (1, 0, 0),
    0x0002: (-1, 0, 0),
    0x0004: (0, 1, 0),
    0x0008: (0, -1, 0),
    0x0040: (0, 0, 1),
    0x0080: (0, 0, -1),
    0x3001: (-1, -1, -1),
}

type _Offsets = tuple[int, int, int]


def _frame(body: bytes) -> bytes:
    return body + bytes((255 - sum(body) % 256,))


@dataclass
class _Seat:
    reserved: int
    read_level: int
    base_level: int
    cup_on: bool
    read_on: bool = True
    base_on: bool = True
    rgb: tuple[int, int, int] = (18, 52, 86)
    offsets: _Offsets = (0, 0, 0)
    saved: dict[int, _Offsets] = field(default_factory=dict)

    def device_fields(self) -> bytes:
        return bytes(
            (
                self.reserved,
                self.read_level,
                not self.read_on,
                0,
                not self.cup_on,
                *self.rgb,
                self.base_level,
                not self.base_on,
            )
        )

    def ripple(self) -> bytes:
        counters = b"".join((0x80000000 + n).to_bytes(4, "little") for n in self.offsets)
        return _frame(b"\xb0\xb1\xb2" + counters)


class SmartComfort:
    # Two 107 ms refresh intervals, then a delayed release on the lost link.
    loss_deadline_ms = 314

    def __init__(self, *, synargy: bool) -> None:
        # NEX0 vs device-fields. Byte 3 is ignored by both parsers.
        self.seats = [
            _Seat(1, 30, 100, False) if synargy else _Seat(0, 100, 30, True) for _ in range(3)
        ]
        self.name: str | None = None
        self.subscribed = self.ready = False
        self._motion: tuple[int, int] | None = None
        self._motion_at = self._sample_at = 0
        self._prepared: int | None = None
        self.interrupted: tuple[int, int] | None = None

    def _motor(self, address: int, key: int, now: int, notify: Notify) -> None:
        seat = self.seats[address]
        if self._motion is not None:
            moving, direction = self._motion
            if address != moving or key not in (direction, 0):
                raise ValueError("expected same-seat refresh or release")
            elapsed = now - self._motion_at
            head, back, lumbar = (
                min(limit, max(0, value + elapsed * rate))
                for limit, value, rate in zip(
                    _LIMITS, seat.offsets, _VELOCITY[direction], strict=True
                )
            )
            seat.offsets = (head, back, lumbar)
            self._motion_at = now
            if key == 0 or now - self._sample_at >= 350:
                notify(_STATUS, seat.ripple())
                self._sample_at = now
            if key == 0:
                self._motion = None
        elif self._prepared is not None:
            if address != self._prepared or key not in (0x1001, 0x1002, 0x2001, 0x2002):
                raise ValueError("expected same-seat memory save or recall")
            self._prepared = None
            slot = key & 3
            if key & 0x1000:
                seat.saved[slot] = seat.offsets
            elif (target := seat.saved.get(slot)) is not None and target != seat.offsets:
                seat.offsets = target
                notify(_STATUS, seat.ripple())
        elif key in _VELOCITY:
            self._motion_at = self._sample_at = now
            self._motion = (address, key)
        elif key == 0x4000:
            # Check the app's button-down sequence. Its firmware effect is unknown.
            self._prepared = address
        elif key:
            raise ValueError("unknown motor key or missing memory prepare")

    def _control(self, data: bytes, now: int, notify: Notify) -> None:
        value, mode, mask, group = data[3:7]
        if group == 1 and mask in _SEATS:
            self._motor(_SEATS[mask], value + 256 * mode, now, notify)
            return
        self._idle()
        if group in (0x11, 0x12, 0x14):
            # RGB uses all three payload bytes, with the seat mask in the group.
            self.seats[_SEATS[group & 0x0F]].rgb = (mask, mode, value)
            return
        if mask not in _SEATS:
            raise ValueError("Smart Comfort requires one seat mask")
        seat = self.seats[_SEATS[mask]]
        if group == 0x08 and mode == 0 and value in (0, 1):
            seat.cup_on = value == 0
        elif group == 0x10 and mode == 1 and value in (0, 1):
            seat.base_on = value == 0
        elif group == 0x04 and mode == 1 and value in (1, 2):
            seat.read_on = value == 1
        elif group == 0x10 and mode == 0 and 4 <= value <= 100:
            seat.base_level = value
        elif group == 0x04 and mode == 0 and 4 <= value <= 100:
            seat.read_level = value
        else:
            raise ValueError("unknown Smart Comfort accessory group, mode or value")

    def _idle(self) -> None:
        if self._motion is not None or self._prepared is not None:
            raise ValueError("incomplete Smart Comfort move or memory sequence")

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            self._idle()
        elif action == "disconnect":
            self.subscribed = self.ready = False
            self.interrupted = self._motion
            self._motion = self._prepared = None
        elif action == "subscribe" and uuid == _STATUS:
            self.subscribed = True
        elif action == "write" and uuid == _NAME and self.ready and 1 <= len(data) <= 16:
            self._idle()
            self.name = data.decode("utf-8")
        elif action == "write" and uuid == _WRITE and self.subscribed:
            if len(data) != 8 or sum(data) % 256 != 255:
                raise ValueError("invalid Smart Comfort frame length or checksum")
            if data[:7] == b"\xa0\xb1\x56\0\0\0\0":
                self._idle()
                self.ready = True
                notify(_STATUS, _frame(b"\xa0\xb1\x56\x89\x07\x07\x07"))
            elif not self.ready:
                raise ValueError("missing Smart Comfort system query")
            elif data[:6] == b"\xa0\xb1\x55\0\0\0" and data[6] in _SEATS:
                self._idle()
                seat = self.seats[_SEATS[data[6]]]
                notify(_STATUS, _frame(data[:3] + seat.device_fields()))
            elif data[:3] == b"\xe5\xfe\x16":
                self._control(data, now_ms, notify)
            else:
                raise ValueError("unknown Smart Comfort query")
        else:
            raise ValueError("unexpected Smart Comfort GATT operation")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            name == "fault:link_loss"
            and declared
            and self.interrupted == (0, 0x0002)
            and error == "ConnectionError"
            and detail == "Smart Comfort is disconnected"
        ):
            return "The link drops during head travel, before the delayed release can be written."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type not in BED_TYPES or route.variant is not None:
        return None
    services = route.layout.get("services", {})
    properties = route.layout.get("properties", {})
    if (
        _WRITE not in services.get("0000ffe5" + _SIG, ())
        or _STATUS not in services.get("0000ffe0" + _SIG, ())
        or _NAME not in services.get("0000ff90" + _SIG, ())
        or "notify" not in properties.get(_STATUS, ())
        or any("write" not in properties.get(char, ()) for char in (_WRITE, _NAME))
    ):
        return None

    synargy = route.bed_type == "smart_comfort_synargy"
    extra = {"probe:rename": method("rename_device", "Seat A" if synargy else "Seat")}
    # The standard plan moves and saves only on seat 0. Repeat on the other
    # two seats, saving at distinct heights and recalling after returning home.
    for address, level in enumerate((30, 100, 4) if synargy else (30, 30, 30)):
        prefix = f"seat:{address}:"
        select = set_value("select", "smart_comfort_seat", str(address))
        extra[prefix + "select"] = select
        if address:
            for axis in ("head", "reclining", "lumbar"):
                for direction in ("up", "down"):
                    key = f"{axis}_{direction}"
                    extra[prefix + key] = method("hold_control", key, 250)
                    if direction == "up" and axis != "lumbar":
                        slot = 1 if axis == "head" else 2
                        extra[prefix + f"save_{slot}"] = method("program_memory", slot)
            extra[prefix + "home"] = method("hold_control", "home", 250)
            for slot in (1, 2):
                extra[prefix + f"recall_{slot}"] = method("preset_memory", slot)
            for state in ("on", "off"):
                extra[prefix + "base_" + state] = method("lights_" + state)
                for light in ("read", "cup"):
                    extra[prefix + f"{light}_{state}"] = set_value(
                        "switch", f"smart_comfort_{light}", state == "on"
                    )
        extra[prefix + "base_brightness"] = method("set_light_level", level)
        extra[prefix + "read_brightness"] = set_value(
            "number", "smart_comfort_read_brightness", level
        )
        extra[prefix + "color"] = method("set_light_color", (18, 52, 86))
        extra[prefix + "refresh"] = select

    extra["probe:return_to_seat_0"] = set_value("select", "smart_comfort_seat", "0")
    extra["fault:link_loss"] = method("move_head_down")
    extra["after_reconnect:head_down"] = method("move_head_down")
    extra["after_reconnect:seat_2"] = set_value("select", "smart_comfort_seat", "2")
    extra["after_reconnect:back_down"] = method("move_back_down")
    extra["stop_after_memory"] = steps(method("preset_memory", 1), method("stop_all"))
    return Recipe(
        SmartComfort(synargy=synargy),
        extra=extra,
        lease_control="head_up",
        renew=(1200, 800),
        loss_after_ms=155,
    )
