"""P1 from Octo Smart Control 1.03.02 and Cosyworld 1.0.09 frozen reports.

Demo identity, receiver configuration and response timing are synthetic.
Neither app decodes NORMAL position reports. Star2 is a different, write-only
receiver, documented by the field command table in docs/beds/octo.md.
"""

from __future__ import annotations

from scripts.wire_calls import method

from . import Notify, Recipe, Route

BED_TYPES = ("octo", "cosyworld")

_P1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
_STAR = "00005a55-0000-1000-8000-00805f9b34fb"
_ESCAPED = (0x40, 0x3C, 0x4F, 0x41)
_NO_LINK = (
    "BedNotConnectedError",
    "The bed is not connected. Check that it is powered on and in range, then try again.",
)


def _frame(kind: int, cmd: int, payload: bytes = b"") -> bytes:
    header = bytes((kind, cmd)) + len(payload).to_bytes(2, "big")
    check = (-0x80 - sum(header) - sum(payload)) & 0xFF
    wire = bytearray([0x40])
    for byte in header + bytes([check]) + payload:
        if byte in _ESCAPED:
            wire.extend((0x3C, 1 + _ESCAPED.index(byte)))
        else:
            wire.append(byte)
    return bytes(wire) + b"@"


def _parse(data: bytes) -> tuple[int, int, bytes]:
    source = iter(data[1:-1])
    body = bytearray()
    for byte in source:
        if byte == 0x3C:
            code = next(source, 0)
            if code not in range(1, 5):
                raise ValueError("invalid P1 escape")
            byte = _ESCAPED[code - 1]
        body.append(byte)
    if len(body) < 5 or data != _frame(body[0], body[1], bytes(body[5:])):
        raise ValueError("invalid P1 length, escaping or checksum")
    return body[0], body[1], bytes(body[5:])


def _record(key: int, value: bytes, attribute: bytes = b"\x01") -> bytes:
    return (
        key.to_bytes(3, "big")
        + bytes((key == 0x10, len(attribute)))
        + attribute
        + bytes([2 if key == 0x106 else 1])
        + value
    )


class Octo:
    loss_write_count = 2
    loss_deadline_ms = 700

    def __init__(
        self,
        *,
        star: bool = False,
        cosy: bool = False,
        motors: int = 2,
        locked: bool = False,
    ) -> None:
        self.star = star
        self.cosy = cosy
        self.motors = motors
        self.pin = b"\x01\x02\x03\x04" if locked else None
        self.unlocked = self.pin is None
        self.stage = "disconnected"
        self.motion: bytes | None = None
        self.lost_moving = False
        self.records = {
            1: _record(1, b"", bytes([self.motors])),
            2: _record(2, b"", b"\x03"),
            4: _record(4, b"\x01\x02\x03", b"\x03\x01\x01"),
            0x10: _record(0x10, b"\x01"),
            0x103: _record(0x103, b"\x05@<" if self.cosy else b"\x05"),
        }
        for key in (0x11, 0x101, 0x102):
            self.records[key] = _record(key, b"\x00@" if self.cosy else b"\x00")
        if not self.cosy:
            self.records.update(
                {
                    0x104: _record(0x104, bytes((255, 0, 128, 64, 200))),
                    0x105: _record(0x105, b"\x00"),
                    0x106: _record(0x106, b"\x00\x23"),
                    0x107: _record(0x107, b"\x00\x80\xff"),
                }
            )

    def respond(
        self,
        action: str,
        uuid: str,
        data: bytes,
        now_ms: int,
        notify: Notify,
    ) -> bytes:
        if action == "disconnect":
            self.lost_moving = self.motion is not None
            self.unlocked = self.pin is None
            self.motion = None
            self.stage = "disconnected"
        if action == "subscribe" and uuid == _P1:
            self.stage = "subscribed"
        if action != "write":
            return b""
        if self.star:
            if (
                uuid != _STAR
                or len(data) != 15
                or data[:10] != b"h010000001"
                or data[-1] != 0x16
                or data[10:14] not in (b"0618", b"091;", b"0416", b"0719", b"271;", b"281<")
            ):
                raise ValueError("unknown Star2 movement")
            self.motion = data
            return b""
        if uuid != _P1:
            raise ValueError("unexpected P1 endpoint")
        kind, cmd, payload = _parse(data)
        if (kind, cmd, payload) == (0x20, 0x7F, b"") and self.stage == "subscribed":
            self.stage = "pinged"
            notify(uuid, _frame(0x21, 0x7F))
        elif (kind, cmd, payload) == (0x20, 0x70, b"") and self.stage == "pinged":
            self.stage = "identified"
            notify(uuid, _frame(0x21, 0x70, bytes.fromhex("00000000543298760123")))
        elif (kind, cmd, payload) == (0x20, 0x71, b"") and self.stage in {"identified", "ready"}:
            enabled = bytes([self.pin is not None])
            self.records[3] = _record(3, enabled + bytes([self.unlocked]), enabled)
            for _, record in sorted(self.records.items()):
                notify(uuid, _frame(0x21, 0x71, record))
            notify(uuid, _frame(0x21, 0x71, bytes.fromhex("ffffff000000")))
            self.stage = "ready"
        elif self.stage != "ready":
            raise ValueError("P1 command out of order")
        elif (kind, cmd) == (0x20, 0x43):
            if self.pin is not None:
                self.unlocked = payload == self.pin
                notify(uuid, _frame(0x21, 0x43, bytes([self.unlocked])))
        elif (kind, cmd, payload) == (2, 0x73, b""):
            self.motion = None
        elif not self.unlocked:
            notify(uuid, _frame(0x21, 0x43, b"\x00"))
        elif kind == 2 and cmd in {0x70, 0x71, 0x72} and len(payload) == 1:
            self.motion = data
        elif (kind, cmd) == (0x10, 0x70):
            notify(uuid, _frame(0x11, 0x7F))
        elif (kind, cmd) == (0x20, 0x72):
            key = int.from_bytes(payload[:3], "big")
            previous = self.records[key]
            metadata = previous[: 6 + previous[4]]
            if not payload.startswith(metadata):
                raise ValueError("P1 capability metadata changed")
            # Both apps write a single duration byte, even on a longer Cosyworld read.
            size = 1 if key == 0x103 else len(previous) - len(metadata)
            if not size or len(payload) != len(metadata) + size:
                raise ValueError("invalid P1 capability value")
            self.records[key] = payload
            notify(uuid, _frame(0x21, 0x71, payload))
        elif (kind, cmd, payload) != (0x20, 0xAE, b""):
            raise ValueError("unknown P1 command")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.lost_moving
            and self.pin is not None
            and declared
            and name == "fault:link_loss"
            and (error, detail) == _NO_LINK
        ):
            return "The Octo hold loses its authenticated link before the next refresh and STOP"
        if self.cosy and error == "ValueError":
            if (name, detail) in {
                ("light_color", "OCTO RGB color control is not active"),
                ("light_color_rgbw", "OCTO RGBW color control is not active"),
                ("set_automatic_light_on", "OCTO automatic lighting is not available"),
                ("set_automatic_light_off", "OCTO automatic lighting is not available"),
            }:
                return "Cosyworld exposes on/off and duration only"
            if (
                self.motors == 3
                and name == "preset_flat"
                and detail == "OCTO motor count is invalid; select an explicit layout to move"
            ):
                return "Cosyworld has no three-motor layout for Flat"
        return None


def build(route: Route) -> Recipe:
    options = dict(route.receiver_options)
    loss = options.pop("link_loss", False)
    extra = {}
    if loss:
        extra["fault:link_loss"] = method("hold_control", "back_up", 1000)
        extra["fault:recovered"] = method("hold_control", "back_down", 600)
    return Recipe(
        Octo(star=route.variant == "star2", cosy=route.bed_type == "cosyworld", **options),
        extra=extra,
        loss_after_ms=425 if loss else None,
    )
