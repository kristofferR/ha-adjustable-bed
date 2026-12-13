"""QMS-IQ (K1/W1), from com.sn.blackdianqi 1.24 (34), FF-frame P1.

The frozen GATT table, command rows, HomeActivity and SmartSleepFragment
parsers, and checksum/position vectors define the exchange. Status values,
request/notification timing and the initially unanswered sleep query are
synthetic. Positions start at the layout's placeholder 10 and travel one raw
count per 250 ms of virtual motion. The app parses alarm readback but does not establish exact frame
pairing or trailing bytes, so the simulated Home status query returns the
fields its parser consumes. Travel units and hardware timing are unknown.
"""

from __future__ import annotations

from datetime import datetime

from scripts import wire_calls

from . import FiniteProbe, Notify, Recipe, Route

FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
_HEADER = bytes.fromhex("ffffffff")
# The sleep adjustment layout binds A to head, B to legs, C to back and D
# to lumbar. Follow the received opcode, including when an action is misnamed.
_DIRECTIONS = {
    1: (0, 1), 2: (0, -1), 6: (1, 1), 7: (1, -1),
    3: (2, 1), 4: (2, -1), 13: (3, 1), 14: (3, -1),
}
_SLEEP = {bytes.fromhex("050000003f"): True, bytes.fromhex("050000f03f"): False}
_NIGHT_LIGHT = {bytes.fromhex("0200110b01"): True, bytes.fromhex("0200110b00"): False}
_SILENT_CRC = {
    # KuaijieK1 status queries and one-shot presets / comfort programs.
    "0300280009", "0300310009", "0300160009", "03001f0009", "03003a0009",
    "0500000005", "0500000008", "0500000009", "050000000f", "0500000028",
    "0500000029", "050000004e", "05000500e3", "05000500e4", "05000500e5", "05000500e6",
    # Anmo steps and timer keys, Dengguang timer keys, calibration flat action.
    "0500000010", "0500000011", "0500000012", "0500000013", "0500000014", "0500000015",
    "0500000016", "0500000017", "0500000018", "0500000019", "050000001a", "050000001b",
    "050000001c", "0500000208",
}


def _checksum(prefix: bytes) -> bytes:
    if prefix[4] in (1, 2):
        # The shipped sum has minimal width. P1's FF header makes it two bytes.
        return sum(prefix).to_bytes(2, "little")
    crc = 0xFFFF
    for byte in prefix:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    return crc.to_bytes(2, "little")


def _decimal(byte: int) -> int:
    high, low = divmod(byte, 16)
    if high > 9 or low > 9:
        raise ValueError("Motion Bed time field must be BCD")
    return high * 10 + low


class MotionBed:
    def __init__(self) -> None:
        self.clock: datetime | None = None
        self.alarm: bytes | None = None
        self.sleep_enabled: bool | None = None
        self.night_light_enabled: bool | None = None
        self.moving: tuple[int, int] | None = None
        self.positions = bytearray([10] * 4)
        self._motion_ms = 0

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.moving = None
        if action not in {"subscribe", "write", "read"}:
            return b""
        if uuid != FFE1:
            raise ValueError("Motion Bed uses FFE1")
        if action == "read":
            raise ValueError("Motion Bed status uses notifications")
        if action == "write":
            if len(data) < 10 or data[:4] != _HEADER or data[4] not in (1, 2, 3, 5):
                raise ValueError(f"invalid Motion Bed P1 envelope: {data.hex()}")
            if data[-2:] != _checksum(data[:-2]):
                raise ValueError(f"invalid Motion Bed checksum: {data.hex()}")
            if reply := self._apply(data[4:-2], now_ms):
                notify(FFE1, _HEADER + reply)
        return b""

    def _apply(self, body: bytes, now_ms: int) -> bytes:
        if self.moving is not None:
            slot, direction = _DIRECTIONS[self.moving[1]]
            ticks = (now_ms - self._motion_ms) // 250
            self.positions[slot] = min(255, max(0, self.positions[slot] + direction * ticks))
            self._motion_ms += ticks * 250
        if body[:4] == bytes.fromhex("01000111") and len(body) == 11:
            hour, minute, second, weekday, year, month, day = map(_decimal, body[4:])
            clock = datetime(2000 + year, month, day, hour, minute, second)
            if weekday != clock.isoweekday():
                raise ValueError("Motion Bed clock weekday does not match the date")
            self.clock = clock
        elif body[:4] == bytes.fromhex("01000213") and len(body) == 13:
            self._store_alarm(body[4:])
        elif body == bytes.fromhex("01000a0b0f"):
            if self.alarm is None:
                return bytes.fromhex("0100030b00")
            flag = 0x0F if self.alarm[0] == 1 else 0xAF
            return bytes.fromhex("01000413") + bytes([flag]) + self.alarm[1:]
        elif body == bytes.fromhex("02000a0a"):
            # Keep the initial missing-report case. Later explicit queries read back
            # the written settings, without inventing a push after either toggle.
            if self.sleep_enabled is not None and self.night_light_enabled is not None:
                return bytes.fromhex("02000a14") + bytes(8) + bytes([
                    self.sleep_enabled, self.night_light_enabled, 0,
                ])
        elif body in _SLEEP:
            self.sleep_enabled = _SLEEP[body]
        elif body in _NIGHT_LIGHT:
            self.night_light_enabled = _NIGHT_LIGHT[body]
        elif body == bytes.fromhex("02000f0b00"):
            return bytes.fromhex("02000f0e") + self.positions
        elif body == bytes.fromhex("0500000000"):
            self.moving = None
        elif len(body) == 5 and body[:3] == bytes.fromhex("050000") and body[3] in (0, 2) and body[4] in _DIRECTIONS:
            self.moving = (body[3], body[4])
            self._motion_ms = now_ms
        elif not self._known_silent(body):
            raise ValueError(f"unknown QMS-IQ command: {body.hex()}")
        return b""

    def _store_alarm(self, fields: bytes) -> None:
        switch, hour, minute, reserved, weekdays, repeat, mode, massage, sound = fields
        if _decimal(hour) > 23 or _decimal(minute) > 59:
            raise ValueError("Motion Bed alarm time is out of range")
        if (
            switch not in (1, 0xA1) or reserved or weekdays & 1 or repeat not in (0, 1)
            or (weekdays and not repeat) or not 1 <= mode <= 6 or massage not in (0, 1)
            or sound not in (0, 1)
        ):
            raise ValueError("invalid QMS-IQ buzzer alarm settings")
        self.alarm = fields

    def _known_silent(self, body: bytes) -> bool:
        return (
            body.hex() in _SILENT_CRC
            or body in (bytes.fromhex("02000e0b00"), bytes.fromhex("0100090b01"))
            or (len(body) == 5 and body[:3] == bytes.fromhex("050000") and body[4] == 0x23 and body[3] <= 10)
        )

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared and name in {
                "switch:motion_bed_night_light_enabled=off", "switch:motion_bed_sleep_enabled=off",
            }
            and error == "ValueError" and detail == "The bed has not reported this setting yet"
        ):
            return "Without a status report the toggle would send ON. OFF is retried after readback."
        return None


def build(route: Route) -> Recipe | None:
    if (
        route.bed_type != "motion_bed" or route.entry_data.get("ble_device_name") != "QMS-IQ"
        or route.variant not in (None, "auto")
        or not any(FFE1 in chars for chars in route.layout.get("services", {}).values())
    ):
        return None

    status = wire_calls.method("async_execute_motion_bed_internal_query", "home_activity_bed_status")
    sleep_status = wire_calls.method("async_execute_motion_bed_internal_query", "home_activity_smart_sleep_status")
    alarm = {
        "hour": 6, "minute": 30, "weekdays": [0, 6], "wake_action": "zero_g",
        "massage": True, "sound": "alarm", "reference_time": "local_start", "record_identity": None,
    }
    return Recipe(
        MotionBed(),
        finite=FiniteProbe(wire_calls.cover("motion_bed_back", "open"), expire_ms=650, stop_ms=325),
        extra={
            "set_alarm:enabled": wire_calls.method("configure_alarm", {"alarm": {**alarm, "enabled": True}}),
            "alarm_status:enabled": status,
            "set_alarm:disabled": wire_calls.method("configure_alarm", {"alarm": {**alarm, "enabled": False}}),
            "alarm_status:disabled": status,
            "sleep_status:after_on": sleep_status,
            "sleep_switch:night_light_off_after_status": wire_calls.set_value("switch", "motion_bed_night_light_enabled", False),
            "sleep_switch:sleep_off_after_status": wire_calls.set_value("switch", "motion_bed_sleep_enabled", False),
            "sleep_status:after_off": sleep_status,
        },
    )
