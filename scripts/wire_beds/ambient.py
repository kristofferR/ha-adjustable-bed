"""M3 Ambient (com.projectcaruso.ambientbed 1.1.11), queue A46.

The revised audit's model, feedback, massage-exact-echo and heat-confirmation
findings define the P1/P2 replies. Initial readings, notification delivery,
unused reply bytes, heat settling and travel rates are synthetic. Split
feedback can report different positions per selector. The app's shared feet
cache leaves the physical actuator topology unresolved. One-shot targets
finish without a receiver STOP.
"""

from dataclasses import dataclass

from scripts.wire_beds import Notify, Recipe, Route
from scripts.wire_calls import method, press, set_value, steps

_SERVICE = "6e40fffe-b5a3-f393-e0a9-e50e24dcca9e"
_WRITE = "6e40aa02-b5a3-f393-e0a9-e50e24dcca9e"
_NOTIFY = "6e40aa03-b5a3-f393-e0a9-e50e24dcca9e"
_P1 = b"\x24\x23"
_SPLIT = b"\x26\x25"
_P2 = b"\x51\x9f"
_TARGET_TAIL = bytes.fromhex("00 00 41 0a 13")
_STATUS_TAIL = bytes.fromhex("00 00 41 0a")
_STATUS = bytes.fromhex("24 23 9c 42 00 00 de 41 0d")
_FLAT = bytes.fromhex("24 23 55 55 00 00 00 41 0d")
_LIGHT = {
    bytes.fromhex("24 23 80 f1 00 00 71 41 0d"): True,
    bytes.fromhex("24 23 80 f2 00 00 72 41 0d"): False,
}
_MASSAGE = {0x79: (0, 0x15, 0x3D, 0x78), 0x7A: (0, 0x17, 0x3C, 0x78)}
_TRAVEL_STEP_MS = 40
_HEAT_SETTLE_MS = 250


@dataclass(frozen=True)
class _Travel:
    start: bytes
    target: bytes
    started_ms: int

    def position(self, now_ms: int) -> bytes:
        distance = (now_ms - self.started_ms) // _TRAVEL_STEP_MS
        return bytes(
            max(target, start - distance) if target < start else min(target, start + distance)
            for start, target in zip(self.start, self.target, strict=True)
        )


def _climate_frame(body: bytes) -> bytes:
    frame = _P2 + body
    return frame + bytes((sum(frame) & 0xFF,))


class AmbientBed:
    def __init__(self, *, split: bool) -> None:
        self.split = split
        left = bytes((41, 16, 7, 9))
        self.positions = {0xAA: left, 0xBB: bytes((23, 24, 0, 0))} if split else {0: left}
        self.travel: dict[int, _Travel] = {}
        self.lighting = True
        self.rgb = bytearray((0, 83, 106))
        self.massage = bytearray((0x15, 0x17))
        self.fans = {8: 25, 9: 0}
        self.heat = bytes((0, 0, 0, 6, 0, 9))
        self.pending_heat: tuple[int, bytes] | None = None
        self.awaiting_heat_readback = False
        self.heat_confirmed_ms: int | None = None
        self.heat_expires_ms: int | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        for side, motion in tuple(self.travel.items()):
            self.positions[side] = motion.position(now_ms)
            if self.positions[side] == motion.target:
                del self.travel[side]
        if self.heat_expires_ms is not None and now_ms >= self.heat_expires_ms:
            self.heat = bytes(6)
            self.heat_expires_ms = None
        if self.pending_heat is not None and now_ms >= self.pending_heat[0]:
            _, self.heat = self.pending_heat
            self.pending_heat = None
            if not any(self.heat):
                self.heat_expires_ms = None

        if action in ("before", "disconnect") or (action == "subscribe" and uuid == _NOTIFY):
            return b""
        if action != "write" or uuid != _WRITE:
            raise ValueError(f"unexpected Ambient {action} on {uuid}")
        if data.startswith(_P2):
            self._climate(data, now_ms, notify)
        else:
            self._controls(data, now_ms, notify)
        return b""

    def _controls(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if data == _STATUS:
            for side, coordinates in self.positions.items():
                header = _SPLIT + b"\x9f\x79" + bytes((side,)) if self.split else _P1 + b"\x9f\x79"
                color = self.rgb if self.lighting else bytes(3)
                notify(_NOTIFY, header + coordinates + self.massage + color + _STATUS_TAIL)
        elif data == _FLAT and not self.split:
            self.travel[0] = _Travel(self.positions[0], bytes(4), now_ms)
            notify(_NOTIFY, data)
        elif data.startswith((_P1 + b"\x80\x09", _SPLIT + b"\x80\x09")):
            offset = int(self.split)
            prefix = _SPLIT if self.split else _P1
            if len(data) != 17 + offset or not data.startswith(prefix) or not data.endswith(_TARGET_TAIL):
                raise ValueError("invalid Ambient target layout or tail")
            side = data[4] if self.split else 0
            head, feet, neck = data[5 + offset:10 + offset:2]
            if side not in self.positions or head > 60 or feet > 24 or neck > 7:
                raise ValueError("invalid Ambient target selector or coordinates")
            if self.split and any(data[index] for index in (5, 7, 9, 11, 12)):
                raise ValueError("nonzero reserved byte in Ambient split target")
            position = self.positions[side]
            self.travel[side] = _Travel(position, bytes((head, feet, neck, position[3])), now_ms)
        elif data in _LIGHT:
            self.lighting = _LIGHT[data]
            notify(_NOTIFY, data)
        elif len(data) == 9 and data.startswith(_P1) and data[4] == 0 and data[7:] == b"\x41\x0d":
            command, channel, _, value, check = data[2:7]
            if check != command ^ channel ^ value:
                raise ValueError("invalid Ambient RGB or massage checksum")
            if command == 0x82 and value in _MASSAGE.get(channel, ()):
                self.massage[channel - 0x79] = value
            elif command == 0x80 and channel in (0xE8, 0xE9, 0xEA):
                self.rgb[channel - 0xE8] = value
            else:
                raise ValueError(f"unknown Ambient P1 control {data.hex()}")
            notify(_NOTIFY, data)
        else:
            raise ValueError(f"unknown Ambient P1 frame {data.hex()}")

    def _climate(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if data[-1] != sum(data[:-1]) & 0xFF:
            raise ValueError("invalid Ambient P2 checksum")
        body = data[2:-1]
        if body == b"\x03\x01\x03":
            if self.awaiting_heat_readback and self.pending_heat is None:
                self.awaiting_heat_readback = False
                self.heat_confirmed_ms = now_ms
            notify(_NOTIFY, _climate_frame(b"\x02\x08\x03\x06" + self.heat))
        elif body in (b"\x03\x01\x04", b"\x03\x01\x08", b"\x03\x01\x09"):
            selector = body[2]
            notify(_NOTIFY, _climate_frame(bytes((2, 3, selector, 1, self.fans.get(selector, 0)))))
        elif body == b"\x03\x01\x22":
            notify(_NOTIFY, bytes.fromhex("51 9f 06 01 02 03 04 00"))
        elif len(body) == 10 and body.startswith(b"\x01\x08\x03\x06") and max(body[4:]) <= 30:
            self.pending_heat = (now_ms + _HEAT_SETTLE_MS, body[4:]) if body[4:] != self.heat else None
            self.awaiting_heat_readback = True
            self.heat_confirmed_ms = None
        elif len(body) == 5 and body[:2] == b"\x01\x03" and body[2] in self.fans and body[3] == 1:
            if body[4] > 50 or body[4] % 5:
                raise ValueError("invalid Ambient fan level")
            self.fans[body[2]] = body[4]
        elif len(body) == 5 and body[:4] == b"\x55\x03\xaa\x01" and body[4] in (2, 12):
            if self.heat_confirmed_ms is None or now_ms < self.heat_confirmed_ms + 3000:
                raise ValueError("Ambient heat timer sent before readback and its 3 s delay")
            self.heat_expires_ms = now_ms + body[4] * 3_600_000
            self.heat_confirmed_ms = None
        else:
            raise ValueError(f"unknown Ambient P2 frame {data.hex()}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared or error != "ServiceValidationError":
            return None
        if name == "stop_all" and detail == (
            "M3 Ambient moves to one-shot targets and offers no receiver stop command. "
            "Pending Home Assistant movement requests were cancelled."
        ):
            return "Ambient 1.1.11 has no reachable receiver STOP or held motion."
        if self.split and name == "preset_flat" and detail == (
            "Choose left or right for a split M3 Ambient bed and omit the side for a one-piece bed."
        ):
            return "The split position route requires an AA or BB selector."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "ambient" or route.variant not in ("one_piece", "split"):
        return None
    if route.layout.get("services") != {_SERVICE: [_WRITE, _NOTIFY]}:
        return None
    properties = route.layout.get("properties", {})
    if "write" not in properties.get(_WRITE, ()) or "notify" not in properties.get(_NOTIFY, ()):
        return None
    return Recipe(
        AmbientBed(split=route.variant == "split"),
        blocked_hold=True,
        extra={
            "heat:low_power": steps(
                *(set_value("number", f"ambient_{side}_{zone}_heat", 0)
                  for side in ("right", "left") for zone in ("shoulder", "torso", "legs")),
                set_value("number", "ambient_left_torso_heat", 9),
            ),
            "heat:expired": {**press("ambient_refresh"), "before": {"wait_ms": 43_200_000}},
            "link:unsubscribe": method("stop_notify"),
        },
    )
