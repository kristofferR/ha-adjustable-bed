"""Member's Mark Base Remote 1.1.0 receiver fixture.

Service grouping, ATT write properties and changing pulse samples are synthetic.
The FFE4 notification format, key and release timing, and table formats come
from the app. No reads or application acknowledgments are modeled.
"""

from __future__ import annotations

from scripts.wire_calls import Description, method

from . import Notify, Recipe, Route

TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
_SIDES = (0, 1, 2)
_AXIS = {1: (0, 1), 2: (0, -1), 4: (1, 1), 8: (1, -1)}
_COMMON_TAPS = {0x8000000, 0x1000, 0x100}
_COMMON_HOLDS = {*_AXIS, 0x2000}
_TAPS = {
    "H": _COMMON_TAPS | {0x800, 0x400, 0x400000, 0x20000, 0x100000, 0x200000, 0x80000},
    "M1": _COMMON_TAPS | {0x800, 0x400, 0x400000, 0x20000},
    "M2": _COMMON_TAPS | {0x800, 0x400, 0x8000},
    "M3": _COMMON_TAPS,
}
_HOLDS = {
    "H": _COMMON_HOLDS | {0x10, 0x20, 0x40, 0x80, 0x8000, 0x4000},
    "M1": _COMMON_HOLDS | {0x8000, 0x4000},
    "M2": _COMMON_HOLDS | {0x10, 0x20, 0x4000},
    "M3": _COMMON_HOLDS,
}


class MembersMark:
    def __init__(self, layout: str, side: int, roles: dict[str, str], status: str) -> None:
        self.layout = layout
        self.side = side
        self.roles = roles
        self.status = status
        self.subscribed = False
        self.held = 0
        self.last_ms = 0
        self.pulses = [327, 570]

    def _position(self, notify: Notify) -> None:
        packet = bytearray(19 if self.side else 16)
        for index, pulse in enumerate(self.pulses):
            offset = 3 + index * 2
            packet[offset : offset + 2] = pulse.to_bytes(2, "little")
        packet[13] = 3 if self.held else 0
        packet[15 if self.side else 14] = 2
        if self.side:
            packet[16] = 1
        notify(self.status, bytes(packet))

    def _key(self, data: bytes, now_ms: int, notify: Notify) -> None:
        header = b"\xe6\xfe\x16" if self.side else b"\xe5\xfe\x16"
        if (
            len(data) != 8 + bool(self.side)
            or data[:3] != header
            or (self.side and data[7] != self.side)
        ):
            raise ValueError("Invalid Member's Mark side frame")
        key = int.from_bytes(data[3:7], "little")
        if key and key not in _TAPS[self.layout] and key not in _HOLDS[self.layout]:
            raise ValueError("Key is absent from the selected Member's Mark remote")
        if self.held and key not in (0, self.held):
            raise ValueError("A held key was replaced without a release")
        had_motor = self.held in _AXIS
        if had_motor:
            axis, direction = _AXIS[self.held]
            limit = (20413, 8718)[axis]
            self.pulses[axis] = min(
                limit, max(0, self.pulses[axis] + direction * 5 * (now_ms - self.last_ms))
            )
        self.held = key if key in _HOLDS[self.layout] else 0
        self.last_ms = now_ms
        if had_motor:
            self._position(notify)

    @staticmethod
    def _alarm(data: bytes) -> None:
        for offset in (3, 7, 11):
            hour, minute, day_or_second, posture = data[offset : offset + 4]
            if not any(data[offset : offset + 4]):
                continue
            third = 1 <= day_or_second <= 127 if data[2] == 3 else day_or_second < 60
            if hour >= 24 or minute >= 60 or not third or posture not in (0, 0x10, 0x20, 0x30):
                raise ValueError("Invalid Member's Mark alarm record")

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.held:
                raise ValueError("Member's Mark key did not settle before the next command")
        elif action == "disconnect":
            self.subscribed = False
            self.held = 0
        elif action == "subscribe" and uuid == RX:
            self.subscribed = True
            self._position(notify)
        elif action != "write" or uuid != TX or not self.subscribed:
            raise ValueError("Unexpected Member's Mark GATT operation")
        elif sum(data) & 255 != 255:
            raise ValueError("Invalid Member's Mark checksum")
        elif data[:3] == b"\xe7\x80\x01" and len(data) == 10:
            _, month, day, hour, minute, second = data[3:9]
            if not (month < 12 and 1 <= day <= 31 and hour < 24 and minute < 60 and second < 60):
                raise ValueError("Invalid Member's Mark clock")
        elif (
            data[:2] == b"\xef\x02"
            and len(data) == 18
            and data[2]
            and data[16] == 0
            or data == b"\xe1\x80\x04\x9a"
        ):
            pass
        elif len(data) == 16 and data[:3] in (b"\xed\x80\x02", b"\xed\x80\x03"):
            self._alarm(data)
        else:
            self._key(data, now_ms, notify)
        return b""

    def respond_gatt(
        self,
        action: str,
        service: str,
        uuid: str,
        data: bytes,
        now_ms: int,
        notify: Notify,
    ) -> bytes:
        if action == "write" and service != self.roles.get(uuid):
            raise ValueError("Member's Mark did not select the last matching characteristic")
        if action == "subscribe" and service != self.roles.get(uuid) and uuid == RX:
            return b""
        return self.respond(action, uuid, data, now_ms, notify)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


def _alarm(
    slot: int, hour: int, days: list[int], posture: str, *, enabled: bool = True
) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "slot": slot,
                "hour": hour,
                "minute": 30,
                "weekdays": days,
                "wake_action": posture,
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    layout = route.entry_data.get("product_type", "M2")
    side = route.entry_data.get("cb24_bed_selection", 0)
    if layout not in _HOLDS or side not in _SIDES:
        return None
    roles = {
        uuid: service
        for service, chars in route.layout.get("services", {}).items()
        for uuid in chars
        if uuid in (TX, RX)
    }
    if len(roles) != 2:
        return None
    return Recipe(
        MembersMark(layout, side, roles, route.notification_target(roles[RX], RX)),
        lease_control="head_up",
        renew=(1200, 800),
        stop_ms=1055,
        extra={
            "alarm:weekly_zero_g": _alarm(1, 7, [0, 6], "zero_g"),
            "alarm:weekly_lounge": _alarm(2, 6, [1], "lounge"),
            "alarm:move_to_one_time_tv": _alarm(1, 20, [], "tv"),
            "alarm:clear_one_time": _alarm(1, 0, [], "none", enabled=False),
            "rename:multibyte": method("rename_device", " éA "),
        },
    )
