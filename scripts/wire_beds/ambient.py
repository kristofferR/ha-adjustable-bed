"""M3 Ambient 1.1.11 (1111), revised A46 report and 2026-12-05 addendum.

P1 and P2 use one BLE link. Q1 specifies position and exact accessory echoes,
Q2 excludes the legacy heater query and Q3 covers six-zone timer selection.
Initial values, firmware, unused bytes, travel speed, report delivery, heat
settling and expiry are synthetic. Shared feet and lumbar follow the app's
split display model. The physical actuator arrangement is unverified.
"""

from __future__ import annotations

from dataclasses import dataclass

from scripts.wire_calls import method, press, set_value, steps

from . import FiniteProbe, Notify, Recipe, Route

_SERVICE = "6e40fffe-b5a3-f393-e0a9-e50e24dcca9e"
_WRITE = "6e40aa02-b5a3-f393-e0a9-e50e24dcca9e"
_NOTIFY = "6e40aa03-b5a3-f393-e0a9-e50e24dcca9e"
_ONE = b"\x24\x23"
_SPLIT = b"\x26\x25"
_P2 = b"\x51\x9f"
_TAIL = bytes.fromhex("00 00 41 0a 13")
_STATUS = bytes.fromhex("24 23 9c 42 00 00 de 41 0d")
_FLAT = bytes.fromhex("24 23 55 55 00 00 00 41 0d")
_LIGHT = {
    bytes.fromhex("24 23 80 f1 00 00 71 41 0d"): True,
    bytes.fromhex("24 23 80 f2 00 00 72 41 0d"): False,
}
_MASSAGE = {0x79: (0, 0x15, 0x3D, 0x78), 0x7A: (0, 0x17, 0x3C, 0x78)}
_LUMBAR = 8


@dataclass
class _Axis:
    target: int
    start: int | None = None
    started_ms: int = 0

    def at(self, now_ms: int) -> int:
        if self.start is None:
            return self.target
        distance = (now_ms - self.started_ms) // 40
        return min(self.start + distance, max(self.start - distance, self.target))

    def move(self, target: int, now_ms: int) -> None:
        self.start = self.at(now_ms)
        self.target = target
        self.started_ms = now_ms


def _climate_reply(body: bytes) -> bytes:
    frame = _P2 + body
    return frame + bytes((sum(frame) & 0xFF,))


def _timer_hours(zones: bytes) -> int:
    return 2 if max(zones) >= 24 else 12 if any(zones) else 0


class AmbientBed:
    """One-shot targets and independently queried physical state."""

    loss_deadline_ms = 107

    def __init__(self, *, split: bool) -> None:
        self.split = split
        feet = _Axis(16)
        self.axes = {0xAA if split else 0: (_Axis(41), feet, _Axis(7))}
        if split:
            self.axes[0xBB] = (_Axis(23), feet, _Axis(0))
        self.moving: set[int] = set()
        self.template_lumbar = 0
        self.subscribed = False
        self.last_write = b""
        self.lost_after_query = False
        self.lighting = True
        self.rgb = bytearray((0, 83, 106))
        self.massage = bytearray((0x15, 0x17))
        self.fans = {8: 25, 9: 0}
        self.heat = bytes(6)
        self.pending_heat: tuple[int, bytes] | None = None
        self.timer_hours = 0
        self.confirmed_ms: int | None = None
        self.expires_ms: int | None = None

    def respond(
        self,
        action: str,
        uuid: str,
        data: bytes,
        now_ms: int,
        notify: Notify,
    ) -> bytes:
        if action == "disconnect":
            self.lost_after_query = self.last_write == _STATUS
            self.subscribed = False
            self.template_lumbar = 0
            self.last_write = b""
            # A timer still due needs confirmation on the new link. A running one persists.
            self.confirmed_ms = None
        elif action == "subscribe" and uuid == _NOTIFY and not self.subscribed:
            self.subscribed = True
        elif action == "before":
            if self.subscribed:
                self._report_arrivals(now_ms, notify)
        elif action == "write" and uuid == _WRITE and self.subscribed:
            if data.startswith(_P2):
                self._climate(data, now_ms, notify)
            else:
                self._controls(data, now_ms, notify)
            self.last_write = data
        else:
            raise ValueError(f"Unexpected Ambient {action} on {uuid}")
        return b""

    def _report_arrivals(self, now_ms: int, notify: Notify) -> None:
        # The first command boundary after arrival carries a measured position.
        for side in sorted(self.moving):
            axes = self.axes[side]
            if any(axis.at(now_ms) != axis.target for axis in axes):
                continue
            head, feet, neck = (axis.target for axis in axes)
            if self.split:
                header = _SPLIT + b"\x80\x09" + bytes((side,))
            else:
                header = _ONE + b"\x80\x09"
                self.template_lumbar = _LUMBAR
            notify(_NOTIFY, header + bytes((0, head, 0, feet, 0, neck, 0, _LUMBAR)) + _TAIL)
            self.moving.remove(side)

    def _move(self, side: int, target: bytes, now_ms: int) -> None:
        if side not in self.axes or target[0] > 60 or target[1] > 24 or target[2] > 7:
            raise ValueError("Invalid Ambient target selector or coordinates")
        for axis, value in zip(self.axes[side], target, strict=True):
            axis.move(value, now_ms)
        self.moving.add(side)

    def _controls(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if data == _STATUS:
            for side, axes in self.axes.items():
                header = _SPLIT + b"\x9f\x79" + bytes((side,)) if self.split else _ONE + b"\x9f\x79"
                position = bytes(axis.at(now_ms) for axis in axes) + bytes((_LUMBAR,))
                color = self.rgb if self.lighting else bytes(3)
                notify(_NOTIFY, header + position + self.massage + color + _TAIL[:-1])
        elif data == _FLAT:
            if self.split:
                raise ValueError("Ambient Home flat requires a one-piece bed")
            self._move(0, bytes(3), now_ms)
            notify(_NOTIFY, data)
        elif data.startswith((_SPLIT if self.split else _ONE) + b"\x80\x09"):
            offset = int(self.split)
            if len(data) != 17 + offset or not data.endswith(_TAIL):
                raise ValueError("Invalid Ambient target length or tail")
            if any(data[4 + offset : 11 + offset : 2]) or data[11 + offset] != self.template_lumbar:
                raise ValueError("Invalid Ambient target template")
            self._move(data[4] if self.split else 0, data[5 + offset : 10 + offset : 2], now_ms)
        elif data in _LIGHT:
            self.lighting = _LIGHT[data]
            notify(_NOTIFY, data)
        elif len(data) == 9 and data.startswith(_ONE) and data[4] == 0 and data[7:] == b"\x41\x0d":
            command, channel, _, value, check = data[2:7]
            if check != command ^ channel ^ value:
                raise ValueError("Invalid Ambient RGB or massage checksum")
            if command == 0x82 and value in _MASSAGE.get(channel, ()):
                self.massage[channel - 0x79] = value
            elif command == 0x80 and channel in (0xE8, 0xE9, 0xEA):
                self.rgb[channel - 0xE8] = value
            else:
                raise ValueError(f"Unknown Ambient accessory frame {data.hex()}")
            notify(_NOTIFY, data)
        else:
            raise ValueError(f"Unknown Ambient P1 frame {data.hex()}")

    def _climate(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if data[-1] != sum(data[:-1]) & 0xFF:
            raise ValueError("Invalid Ambient P2 checksum")
        if self.expires_ms is not None and now_ms >= self.expires_ms:
            self.heat = bytes(6)
            self.expires_ms = None
        if self.pending_heat is not None and now_ms >= self.pending_heat[0]:
            _, self.heat = self.pending_heat
            self.pending_heat = None
            if not any(self.heat):
                self.expires_ms = None
        body = data[2:-1]
        if body == b"\x03\x01\x03":
            if self.timer_hours and self.pending_heat is None and self.confirmed_ms is None:
                self.confirmed_ms = now_ms
            notify(_NOTIFY, _climate_reply(b"\x02\x08\x03\x06" + self.heat))
        elif body in (b"\x03\x01\x04", b"\x03\x01\x08", b"\x03\x01\x09"):
            selector = body[2]
            notify(_NOTIFY, _climate_reply(bytes((2, 3, selector, 1, self.fans.get(selector, 0)))))
        elif body == b"\x03\x01\x22":
            notify(_NOTIFY, bytes.fromhex("51 9f 06 01 02 03 04 00"))
        elif len(body) == 10 and body.startswith(b"\x01\x08\x03\x06") and max(body[4:]) <= 30:
            requested = body[4:]
            hours = _timer_hours(requested)
            # A timer the bed never got stays due for as long as the heat is on.
            due = self.timer_hours or hours != _timer_hours(self.heat)
            self.timer_hours = hours if due else 0
            self.confirmed_ms = None
            self.pending_heat = (now_ms + 250, requested) if requested != self.heat else None
        elif len(body) == 5 and body[:2] == b"\x01\x03" and body[2] in self.fans and body[3] == 1:
            if body[4] > 50 or body[4] % 5:
                raise ValueError("Invalid Ambient fan level")
            self.fans[body[2]] = body[4]
        elif len(body) == 5 and body[:4] == b"\x55\x03\xaa\x01":
            if not self.timer_hours or body[4] != self.timer_hours:
                raise ValueError("Unexpected Ambient timer for the six-zone power transition")
            if self.confirmed_ms is None or now_ms < self.confirmed_ms + 3000:
                raise ValueError("Ambient timer requires confirmed heat and a three-second delay")
            self.expires_ms = now_ms + self.timer_hours * 3_600_000
            self.timer_hours = 0
        else:
            raise ValueError(f"Unknown Ambient P2 frame {data.hex()}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.lost_after_query
            and declared
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The link dropped after the position query and before the one-shot target."
        if declared or error != "ServiceValidationError":
            return None
        if name == "stop_all" and detail == (
            "M3 Ambient moves to one-shot targets and offers no receiver stop command. "
            "Pending Home Assistant movement requests were cancelled."
        ):
            return "M3 Ambient sends one-shot position targets and has no receiver STOP."
        if (
            self.split
            and name == "preset_flat"
            and detail
            == (
                "Choose left or right for a split M3 Ambient bed and omit the side for a one-piece bed."
            )
        ):
            return "The split position route requires an AA or BB selector."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "ambient" or route.variant not in ("one_piece", "split"):
        return None
    if not {_WRITE, _NOTIFY}.issubset(route.layout.get("services", {}).get(_SERVICE, ())):
        return None
    properties = route.layout.get("properties", {})
    for char, required in ((_WRITE, "write"), (_NOTIFY, "notify")):
        props = properties.get(char, properties.get("*"))
        if props is not None and required not in props:
            return None
    split = route.variant == "split"
    prefix = "ambient_right_" if split else "ambient_"
    head = set_value("number", prefix + "head", 60)
    return Recipe(
        AmbientBed(split=split),
        # Interrupt both in-flight writes, accounting for pacing after refresh.
        lease_setup=press("ambient_refresh"),
        finite=FiniteProbe(press(prefix + "zero_g"), expire_ms=103, stop_ms=3, cancel_only=True),
        loss_after_ms=50,
        extra={
            "position:tv": press("ambient_left_tv" if split else "ambient_tv"),
            "massage:levels": steps(
                *(
                    set_value("number", f"ambient_{zone}_massage", level)
                    for zone in ("shoulder", "feet")
                    for level in (1, 2)
                )
            ),
            "light:raw_rgb": {
                **steps(method("lights_on"), method("set_raw_rgb", (0, 83, 106))),
                "before": {"wait_ms": 1500},  # Sample the settled TV position with the lights.
            },
            "heat:low_power": steps(
                *(
                    set_value("number", f"ambient_{side}_{zone}_heat", 10)
                    for side in ("right", "left")
                    for zone in ("shoulder", "torso", "legs")
                )
            ),
            "heat:expired": {**press("ambient_refresh"), "before": {"wait_ms": 43_200_000}},
            "fault:link_loss": {**head, "before": {"wait_ms": 250}},
            "position:retry": head,
            "position:arrived": {**press("ambient_refresh"), "before": {"wait_ms": 2500}},
            "link:unsubscribe": method("stop_notify"),
        },
    )
