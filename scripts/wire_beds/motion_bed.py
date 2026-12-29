"""Motion Bed 1.24 and 1.36, including the corrected K4 split controls.

The GATT table, commands and HomeActivity, SmartSleep, SleepAdjust and Kuaijie
parsers supply the endpoint, frames and field meanings. Services, properties,
request/reply pairing, latency, speaker availability and stored values are
synthetic. The app leaves the write type to the stack. The receiver starts at
the four layout placeholders (10), moves a raw count per 250 ms and stops on
link loss. Neither travel nor physical disconnect behavior is established.
"""

from __future__ import annotations

from datetime import datetime

from scripts import wire_calls

from . import FiniteProbe, Notify, Recipe, Route

FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
_HEADER = bytes.fromhex("ffffffff")
_LAYOUTS = {"QMS-IQ": "K1", "S4-N": "K2M", "QMS-430": "K4"}
# SleepAdjustActivity A/B/C/D. For simulated W7 travel we assign the raw
# slots to left/right legs and left/right back, respectively.
_DIRECTIONS = {
    1: ((0,), 1),
    2: ((0,), -1),
    6: ((1,), 1),
    7: ((1,), -1),
    3: ((2,), 1),
    4: ((2,), -1),
    13: ((3,), 1),
    14: ((3,), -1),
}
_COUPLED = {
    0x35: ((2, 3), 1),
    0x36: ((2, 3), -1),
    0x37: ((0, 1), 1),
    0x38: ((0, 1), -1),
}
# The parser only proves selected flags. Pair queries with slots in askStatus
# order for this simulation. A missing slot produces no notification.
_MEMORY = {
    "0300280009": 0xAA,
    "0300310009": 0xAB,
    "0300160009": 0xA5,
    "03001f0009": 0xA9,
    "03003a0009": 0xAF,
}
_SPLIT = {"0300640009": 0x31, "03006d0009": 0x32, "0300760009": 0x33, "03007f0009": 0x34}
_MEMORY_EDITS = {
    "a00a": (0xAA, True),
    "af0a": (0xAA, False),
    "b00b": (0xAB, True),
    "bf0b": (0xAB, False),
}
_SPLIT_EDITS = {
    "1031": (0x31, True),
    "1f31": (0x31, False),
    "2032": (0x32, True),
    "2f32": (0x32, False),
    "3033": (0x33, True),
    "3f33": (0x33, False),
    "4034": (0x34, True),
    "4f34": (0x34, False),
}
# One-shot Kuaijie presets, Weitiao cycles and common Anmo/Dengguang keys.
_ORDINARY = {"0005", "0008", "0009", "000f", "5105", "a10a", "b10b"}
_PRESETS = {
    "K1": _ORDINARY | {"0028", "0029", "004e"},
    "K2M": _ORDINARY | {"006a"},
    "K4": {"0039", "003a", "003b", "003c", "003d"}
    | {"0031", "1131", "0032", "2132", "0033", "3133", "0034", "4134"},
}
_CYCLES = {"05000500e3", "05000500e4", "05000500e5", "05000500e6"}
_SLEEP = {"050000003f": True, "050000f03f": False}
_NIGHT_LIGHT = {"0200110b01": True, "0200110b00": False}
_HUB_QUERY = "010026140f000000000000000000"
_MOTOR_STATUS = "01002a1400000000000000000000"
# DiandongFragment and DianDongSetActivity one-shot motor controls.
_MOTOR_KEYS = {
    "004a", "004b", "011c", "001c", "0008", "000a", "000b", "0005", "0009", "000f", "006a",
    "a10a", "b10b", "5105", "9109", "f10f", "0015", "0014", "0011", "0010", "0013", "0012",
    "0019", "001b", "001a", "0016", "0017", "0018",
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
    loss_deadline_ms = 507  # The in-motion query after the first 500 ms wait.

    def __init__(
        self,
        layout: str,
        service: str,
        *,
        left_tv_saved: bool = False,
        speaker_after_reconnect: bool = False,
    ) -> None:
        self.layout = layout
        self.service = service
        self._directions = _DIRECTIONS | _COUPLED if layout == "K4" else _DIRECTIONS
        self._adjustments = _DIRECTIONS.keys() if layout == "K2M" else {3, 4, 6, 7}
        self.saved = {0x31} if left_tv_saved else set()
        self._speaker_after_reconnect = speaker_after_reconnect
        self.speaker = False
        self.clock: datetime | None = None
        self.alarm: bytes | None = None
        self.sleep_enabled: bool | None = None
        self.night_light_enabled: bool | None = None
        self.bedtime_slot = 0
        self.fall_slot = 0
        self.moving: tuple[int, int] | None = None
        self.positions = bytearray([10] * 4)
        self._motion_ms = 0
        self._subscribed = False
        # intended() classifies original rows after the entire capture. Later
        # positive retries have distinct IDs and must not erase this history.
        self._saw_unanswered_settings_query = False
        self._saw_no_speaker_report = False
        self._lost_adjustment = False

    def respond_gatt(
        self, action: str, service_uuid: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if service_uuid != self.service:
            raise ValueError("Motion Bed uses the last FFE1")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before" and self.moving is not None:
            raise ValueError("Motion Bed movement ended without release")
        if action == "disconnect":
            self._advance(now_ms)
            self._lost_adjustment = self.moving == (2, 3)
            self.moving = None
            self._subscribed = False
            self.speaker = self._speaker_after_reconnect
        elif action in {"subscribe", "read", "write"}:
            if uuid != FFE1 or action == "read":
                raise ValueError("Motion Bed requires FFE1 writes and notifications")
            if action == "subscribe":
                self._subscribed = True
            elif not self._subscribed:
                raise ValueError("Motion Bed write before subscription")
            elif len(data) < 10 or data[:4] != _HEADER or data[4] not in self.frame_kinds:
                raise ValueError(f"invalid Motion Bed envelope: {data.hex()}")
            elif data[-2:] != _checksum(data[:-2]):
                raise ValueError(f"invalid Motion Bed checksum: {data.hex()}")
            elif reply := self._apply(data, now_ms):
                notify(FFE1, _HEADER + reply)
        return b""

    frame_kinds = (1, 2, 3, 5)

    def _advance(self, now_ms: int) -> None:
        if self.moving is None:
            return
        slots, step = self._directions[self.moving[1]]
        ticks = (now_ms - self._motion_ms) // 250
        for slot in slots:
            self.positions[slot] = min(255, max(0, self.positions[slot] + step * ticks))
        self._motion_ms += ticks * 250

    def _apply(self, data: bytes, now_ms: int) -> bytes:
        self._advance(now_ms)
        body = data[4:-2].hex()
        split = self.layout == "K4"
        queries = _SPLIT if split else _MEMORY
        if body.startswith("01000111") and len(data) == 17:
            self.clock = _clock(*map(_decimal, data[8:-2]))
        elif body.startswith("01000213") and len(data) == 19:
            self._store_alarm(data[8:-2])
        elif body == "01000a0b0f":
            if self.alarm is None:
                self._saw_no_speaker_report |= not self.speaker
                return bytes.fromhex("0100030b") + bytes([self.speaker])
            flag = 0x1F if self.speaker else 0x0F
            if self.alarm[0] == 0xA1:
                flag |= 0xA0
            return bytes.fromhex("01000413") + bytes([flag]) + self.alarm[1:]
        elif body == "02000e0b00":
            return bytes.fromhex("02000e0b") + bytes([self.bedtime_slot, 0])
        elif len(data) == 11 and body.startswith("02000d0b") and data[8] <= 8:
            self.bedtime_slot = data[8]
        elif len(data) == 11 and body.startswith("0200150b") and data[8] <= 4:
            self.fall_slot = data[8]
        elif body == "0200160b00":
            return bytes.fromhex("0200160b") + bytes([self.fall_slot])
        elif body == "0200030b1e":
            return bytes.fromhex("020003141e50643c030501283c")
        elif body == "0100150b00" and self.layout == "K2M":
            if self.speaker:
                return bytes.fromhex("0100150b03")
        elif body in {"0100130bff", "0100130b00"} and self.speaker:
            return b""
        elif body in {"0100090b01", "0100090b00"}:
            return data[4:]
        elif body in queries:
            if (selector := queries[body]) in self.saved:
                # Keep the two trailing bytes of the K4 repair vectors.
                return bytes.fromhex("031200") + bytes([selector]) + (bytes(2) if split else b"")
        elif body == "02000a0a":
            # Initially unanswered. A later query reads both settings after writes.
            if self.sleep_enabled is None or self.night_light_enabled is None:
                self._saw_unanswered_settings_query = True
            else:
                flags = bytes([self.sleep_enabled, self.night_light_enabled, 0])
                return bytes.fromhex("02000a14") + bytes(8) + flags
        elif body in _SLEEP:
            self.sleep_enabled = _SLEEP[body]
        elif body in _NIGHT_LIGHT:
            self.night_light_enabled = _NIGHT_LIGHT[body]
        elif body == "02000f0b00":
            return bytes.fromhex("02000f0e") + self.positions
        elif body == "0500000000":
            self.moving = None
        elif body.startswith("050000") and len(data) == 11:
            return self._control(data, now_ms)
        elif split or body not in _CYCLES:
            raise ValueError(f"unknown {self.layout} command: {body}")
        return b""

    def _control(self, data: bytes, now_ms: int) -> bytes:
        arg, opcode = data[7:9]
        key = data[7:9].hex()
        edits = _SPLIT_EDITS if self.layout == "K4" else _MEMORY_EDITS
        if (arg == 0 and opcode in self._directions) or (arg == 2 and opcode in self._adjustments):
            if self.moving is not None:
                raise ValueError("Motion Bed movement already started")
            self.moving = (arg, opcode)
            self._motion_ms = now_ms
        elif key in edits:
            slot, save = edits[key]
            if save:
                self.saved.add(slot)
            else:
                self.saved.discard(slot)
            return data[4:] + (bytes(2) if self.layout == "K4" else b"")
        elif not (
            key in _PRESETS[self.layout]
            or (arg == 0 and 0x10 <= opcode <= 0x1C)
            or (arg <= 10 and opcode == 0x23)
            or key == "0208"
        ):
            raise ValueError(f"unknown {self.layout} control: {key}")
        return b""

    def _store_alarm(self, fields: bytes) -> None:
        switch, hour, minute, reserved, weekdays, repeat, mode, massage, sound = fields
        if _decimal(hour) > 23 or _decimal(minute) > 59:
            raise ValueError("Motion Bed alarm time is out of range")
        if (
            switch not in (1, 0xA1)
            or reserved
            or weekdays & 1
            or repeat not in (0, 1)
            or (weekdays and not repeat)
            or not 1 <= mode <= 6
            or massage not in (0, 1)
            or (sound and sound not in (range(0x11, 0x16) if self.speaker else (1,)))
        ):
            raise ValueError("invalid Motion Bed alarm settings")
        self.alarm = fields

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared:
            if (
                self.layout == "K4"
                and name in {"head_up", "head_down"}
                and error == "ValueError"
                and detail == "Use the explicitly named Motion Bed movement control"
            ):
                return "The W7 split and coupled pads move backs and legs only."
            return None
        if (
            self._saw_unanswered_settings_query
            and name
            in {
                "switch:motion_bed_night_light_enabled=off",
                "switch:motion_bed_sleep_enabled=off",
            }
            and error == "ValueError"
            and detail == "The bed has not reported this setting yet"
        ):
            return "The toggle defaults to ON until the first report. Retry OFF after readback."
        if (
            self.layout == "K2M"
            and self._saw_no_speaker_report
            and name in {"button:motion_bed_music", "button:motion_bed_audio_off"}
            and error == "ValueError"
            and detail == "The bed has not reported a speaker. Reconnect it and try again"
        ):
            return "Home reported no speaker. Retry both keys after the speaker appears."
        if (
            self._lost_adjustment
            and name == "fault:link_loss"
            and error == "ConnectionError"
            and detail == "Motion Bed target/session changed"
        ):
            return "Link dropped while adjusting the back, before the first position query."
        return None


def _clock(
    hour: int, minute: int, second: int, weekday: int, year: int, month: int, day: int
) -> datetime:
    clock = datetime(2000 + year, month, day, hour, minute, second)
    if weekday != clock.isoweekday():
        raise ValueError("Motion Bed clock weekday does not match the date")
    return clock


class ModularMotionBed(MotionBed):
    """Use the module parsers' layouts with synthetic values and reply latency."""

    frame_kinds = (1, 5, 0xFE, 0xFF)

    def __init__(self, route: str, service: str) -> None:
        super().__init__("K2M", service)
        self.hub = route == "TL-Q"
        self.air_only = route == "TL-A"
        standalone = {"TL-B": 10, "TL-A": 11, "TL-W": 12}
        self.modules = {10, 11, 12} if self.hub else {standalone[route]}
        self.thermal_clock: datetime | None = None
        self.thermal_mode, self.thermal_gear = 0, 0
        self.thermal_timer = False
        self.schedule = bytes.fromhex("21300104")
        self._directions = {4: ((2,), -1), 7: ((1,), -1)}

    def _apply(self, data: bytes, now_ms: int) -> bytes:
        body = data[4:-2].hex()
        self._advance(now_ms)
        if self.hub and body == _HUB_QUERY:
            return (
                bytes.fromhex("0100271400")
                + b"".join(
                    bytes([code if code in self.modules else 0, 0, 0]) for code in (10, 11, 12)
                )
                + bytes(2)
            )
        if self.hub and len(data) == 20 and body.startswith("01002814") and data[8] in (10, 11, 12):
            if any(data[9:15]) and data[15:18] == bytes(3):
                self.modules.add(data[8])
                return bytes.fromhex("0100291400")
            if data[9:18] == bytes.fromhex("000000000000000100"):
                self.modules.discard(data[8])
                return bytes.fromhex("0100281400")
        if 10 in self.modules:
            if body == _MOTOR_STATUS:
                return bytes.fromhex("01002a14000001010100000000000000")
            if body.startswith("01000213") and len(data) == 19:
                self._store_alarm(data[8:-2])
                flag = 0x0F if data[8] == 1 else 0xAF
                return bytes.fromhex("01000413") + bytes([flag]) + data[9:-2] + bytes(2)
            if body in {"0500000000", "0500000004", "0500000007"} or body.startswith("01000111"):
                return super()._apply(data, now_ms)
            if body.startswith("050000") and len(data) == 11 and body[-4:] in _MOTOR_KEYS:
                return b""
            if (
                len(data) == 11
                and data[4:7] == bytes.fromhex("050000")
                and data[7] <= 10
                and data[8] == 0x23
            ):
                return bytes.fromhex("050001") + bytes([data[7]])
            if body in ("01001c1402000000000000000000", "01001c1404000000000000000000"):
                return b""
        if 11 in self.modules and data[4] == 0xFF:
            return self._air(data, body)
        if 12 in self.modules and data[4] == 0xFE:
            return self._thermal(data, body)
        raise ValueError(f"unsupported Motion Bed module write: {data.hex()}")

    def _air(self, data: bytes, body: str) -> bytes:
        if body == "ff14020900000000000000000000":
            return bytes.fromhex("ff140209010001")
        if body in ("ff0d030c000100", "ff0d030c000000"):
            return bytes.fromhex("ff0d030c01") + bytes([data[9]])
        if (
            len(data) == 11
            and data[5:7] == bytes.fromhex("0b01")
            and data[8] == 0
            and data[7] in (0, 3, 4, 5, 6, 9, 12, 18)
        ):
            return b""
        raise ValueError(f"unsupported Motion Bed air write: {data.hex()}")

    def _thermal(self, data: bytes, body: str) -> bytes:
        if body == "fe1000000000000000aa":
            mode = self.thermal_mode | (0x10 if self.thermal_timer else 0)
            return (
                bytes.fromhex("fe14000001")
                + bytes([mode, self.thermal_gear])
                + self.schedule
                + bytes.fromhex("3025190000")
            )
        if body == "fe1000010000000000aa":
            return (
                bytes.fromhex("fe14000101")
                + bytes([self.thermal_mode, self.thermal_gear])
                + bytes(4)
                + bytes.fromhex("2503")
            )
        if len(data) == 20 and body.startswith("fe1400070000") and data[17] == 0:
            year, month, day, hour, minute, second, weekday = map(_decimal, data[10:17])
            self.thermal_clock = _clock(hour, minute, second, weekday, year, month, day)
            return bytes.fromhex("fe14000701")
        if (
            len(data) == 20
            and body.startswith("fe1400020000")
            and data[12] == 0
            and not any(data[15:18])
        ):
            hour, minute, mode, gear = data[10:12] + data[13:15]
            if (
                _decimal(hour) < 24
                and _decimal(minute) < 60
                and mode in (1, 2)
                and gear in range(1, 5)
            ):
                self.schedule = bytes([hour, minute, mode, gear])
                return bytes.fromhex("fe14000201")
        if body in ("fe1000030000010000aa", "fe1000030000000000aa"):
            self.thermal_timer = data[10] == 1
            return b""
        if len(data) == 16 and data[8:10] == bytes(2) and data[11:14] == bytes.fromhex("0000aa"):
            if (data[7] in (4, 5) and 1 <= data[10] <= 4) or (data[7] == 6 and data[10] == 0):
                self.thermal_mode = {4: 1, 5: 2, 6: 0}[data[7]]
                self.thermal_gear = data[10]
                return b""
        raise ValueError(f"unsupported Motion Bed thermal write: {data.hex()}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.air_only
            and not declared
            and (name, error, detail)
            == (
                "sync_clock",
                "ValueError",
                "Select the hub's motor or heating module first, then set its clock",
            )
        ):
            return "The standalone air module has no clock. The motor and thermal modules each accept their own clock."
        return None


def _service(name: str, **data: object) -> wire_calls.Description:
    return {"service": f"motion_bed.{name}", "data": data}


def _modular_recipe(route: str, service: str) -> Recipe:
    bed = ModularMotionBed(route, service)
    motor = route in ("TL-Q", "TL-B")
    extra: dict[str, wire_calls.Description] = {}

    def select(module: str) -> wire_calls.Description:
        return wire_calls.set_value("select", "motion_bed_active_module", module)

    if route == "TL-Q":
        extra.update(
            {
                "module:query": _service("module", operation="query"),
                "module:thermal": select("thermal"),
            }
        )
    if route in ("TL-Q", "TL-W"):
        if route == "TL-Q":
            extra["sync_clock:thermal"] = wire_calls.method("sync_clock")
        extra.update(
            {
                "thermal:schedule": _service(
                    "thermal_schedule", hour=21, minute=30, mode=2, gear=4, confirmed=True
                ),
                "thermal:timer_on": wire_calls.set_value(
                    "switch", "motion_bed_thermal_timer_enabled", True
                ),
                "thermal:status": wire_calls.method(
                    "async_execute_motion_bed_action", "lengnuan_fragment_thermal_status"
                ),
            }
        )
    if route == "TL-Q":
        extra.update(
            {
                "module:motor": select("motor"),
                "sync_clock:motor": wire_calls.method("sync_clock"),
            }
        )
    if motor:
        extra["set_alarm:enabled"] = wire_calls.method(
            "configure_alarm",
            {
                "alarm": {
                    "enabled": True,
                    "hour": 6,
                    "minute": 30,
                    "weekdays": [0, 6],
                    "wake_action": "zero_g",
                    "massage": True,
                    "sound": "alarm",
                    "reference_time": "local_start",
                    "record_identity": None,
                }
            },
        )
    if route == "TL-Q":
        extra.update(
            {
                "module:delete_air": _service(
                    "module", operation="delete", module_type=11, confirmed=True
                ),
                "module:query_after_delete": _service("module", operation="query"),
                "module:bind_air": _service(
                    "module",
                    operation="bind",
                    module_type=11,
                    address="01:23:45:67:89:AB",
                    confirmed=True,
                ),
            }
        )
    return Recipe(
        bed,
        finite=FiniteProbe(wire_calls.press("motion_bed_back_down"), expire_ms=650, stop_ms=325)
        if motor
        else None,
        blocked_hold=not motor,
        lease_setup=select("motor") if route == "TL-Q" else None,
        extra=extra,
        omit_undeclared_prefixes=("head_", "back_", "legs_", "feet_"),
    )


def build(route: Route) -> Recipe | None:
    if route.bed_type != "motion_bed" or route.variant not in (None, "auto"):
        return None
    name = route.entry_data.get("ble_device_name", "")
    layout = _LAYOUTS.get(name)
    services = [
        service for service, chars in route.layout.get("services", {}).items() if FFE1 in chars
    ]
    if not services or (len(services) > 1 and not route.layout.get("service_scoped")):
        return None
    if name in ("TL-Q", "TL-B", "TL-A", "TL-W"):
        return _modular_recipe(name, services[-1])
    if not layout:
        return None
    split = layout == "K4"
    speaker = route.receiver_options.get("speaker_after_reconnect", False)
    saved = route.receiver_options.get("left_tv_saved", False)
    if (speaker and layout != "K2M") or (saved and not split):
        return None
    bed = MotionBed(
        layout,
        services[-1],
        speaker_after_reconnect=speaker,
        left_tv_saved=saved,
    )
    status = wire_calls.method(
        "async_execute_motion_bed_internal_query", "home_activity_bed_status"
    )
    sleep_status = wire_calls.method(
        "async_execute_motion_bed_internal_query", "home_activity_smart_sleep_status"
    )
    alarm = {
        "hour": 6,
        "minute": 30,
        "wake_action": "zero_g",
        "massage": True,
        "sound": "music_1" if speaker else "alarm",
        "reference_time": "local_start",
        "record_identity": None,
    }
    extra = {
        "sync:off": wire_calls.press("motion_bed_sync"),
        "sleep_status:after_on": sleep_status,
        "sleep_switch:night_light_off_after_status": wire_calls.set_value(
            "switch", "motion_bed_night_light_enabled", False
        ),
        "sleep_status:night_light_off": sleep_status,
        "sleep_switch:sleep_off_after_status": wire_calls.set_value(
            "switch", "motion_bed_sleep_enabled", False
        ),
        "sleep_status:after_off": sleep_status,
    }
    # Keep left TV selected until last. Reusing the short-press selector
    # for any of the other long presses would now clear instead of save.
    presets = (
        ("tv_right", "zero_gravity_left", "zero_gravity_right", "tv_left")
        if split
        else ("memory1", "memory2")
    )
    for key in presets:
        extra[f"program:{key}"] = wire_calls.method(
            "async_execute_motion_bed_action",
            f"kuaijie_{layout.lower()}fragment_{key}_program",
            confirmed=True,
        )
    for key in presets:
        extra[f"recall:{key}"] = wire_calls.press("motion_bed_" + ("split_" if split else "") + key)
    extra["fault:link_loss"] = wire_calls.press("motion_bed_sleep_adjust_back_up")
    extra["position:after_reconnect"] = wire_calls.method(
        "async_execute_motion_bed_internal_query", "sleep_adjust_activity_raw_positions"
    )
    extra["recall:after_reconnect"] = wire_calls.press(
        "motion_bed_split_zero_gravity_right" if split else "motion_bed_tv"
    )
    if speaker:
        extra["audio:music"] = wire_calls.press("motion_bed_music")
        extra["audio:off"] = wire_calls.press("motion_bed_audio_off")
    extra.update(
        {
            "set_alarm:enabled": wire_calls.method(
                "configure_alarm",
                {"alarm": {**alarm, "enabled": True, "weekdays": [] if speaker else [0, 6]}},
            ),
            "alarm_status:enabled": status,
            "set_alarm:disabled": wire_calls.method(
                "configure_alarm", {"alarm": {**alarm, "enabled": False, "weekdays": [0, 6]}}
            ),
            "alarm_status:disabled": status,
        }
    )
    if layout == "K1":
        extra.update({
            "sleep_timer:bedtime": _service("sleep_timer", slot=8, confirmed=True),
            "sleep_timer:bedtime_status": wire_calls.method("async_execute_motion_bed_action", "home_activity_sleep_timer_status"),
            "sleep_timer:fall": _service("sleep_timer", slot=4, fall=True, confirmed=True),
            "sleep_report:timer": _service("sleep_report", kind="timer", offset=0),
            "sleep_report:month": _service("sleep_report", kind="month", offset=0),
        })
    back = "motion_bed_right_back" if split else "motion_bed_back"
    return Recipe(
        bed,
        finite=FiniteProbe(wire_calls.cover(back, "open"), expire_ms=650, stop_ms=325),
        extra=extra,
        loss_after_ms=375,
    )
