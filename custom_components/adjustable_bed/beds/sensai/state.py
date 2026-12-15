"""SensAI feedback. Offsets below start after the record's length and opcode."""

from __future__ import annotations

import asyncio
from typing import Final

from ...alarm import WEEKDAYS
from ...controller_state import StateKey
from ...profiles import sensai as app
from . import protocol
from .transport import Transport


def _sided[T](kind: type[T], name: str) -> dict[app.Side, StateKey[T | None]]:
    return {side: StateKey[T | None](f"sensai_{side}_{name}") for side in app.SIDES}


LOCK: Final = StateKey[bool | None]("sensai_child_lock")
MOTOR_COUNT: Final = StateKey[int]("sensai_motor_count")
FIRMWARE: Final = StateKey[str]("sensai_firmware")
BLUETOOTH: Final = StateKey[str]("sensai_bluetooth")
PRESET = _sided(str, "preset")
LEVEL = {axis: _sided(int, axis) for axis in ("head", "foot")}
INTENSITY = _sided(str, "intensity")
WINDOW = _sided(str, "sleep_window")
ALARM = [_sided(str, f"alarm_{slot}") for slot in range(1, 4)]
ENABLED = [_sided(bool, f"alarm_{slot}_enabled") for slot in range(1, 4)]
AUTO = _sided(bool, "auto")
AIR = _sided(str, "air_mode")
SNORE = _sided(bool, "anti_snore")
FIRMNESS = {zone: _sided(int, f"{zone}_firmness") for zone in app.ZONES}
PRESSURE = {zone: _sided(int, f"{zone}_pressure") for zone in app.ZONES}
HEART = _sided(int, "heart_rate")
BREATH = _sided(int, "breathing_rate")
CALM = _sided(bool, "calm")
KNEAD = _sided(str, "knead")
VIBRATION = _sided(bool, "vibration")
GEAR = _sided(int, "vibration_level")
HEAT = [_sided(int, f"zone_{zone}_temperature") for zone in (1, 2)]
MINUTES = [_sided(int, f"zone_{zone}_timer") for zone in (1, 2)]
HEATING = [_sided(bool, f"zone_{zone}_heating") for zone in (1, 2)]
WATER_ALERT = _sided(bool, "water_alert")
POWER = _sided(bool, "pad")
CURRENT = _sided(float, "pad_temperature")
TARGET = _sided(float, "pad_target")
PAD_MODE = _sided(str, "pad_mode")
PAD_TIMER = _sided(int, "pad_timer")
DIRECTION = _sided(str, "pad_direction")
_PRESET_NAMES = {value: label for label, value in app.PRESETS.items()}


def _time(data: bytes) -> str:
    return f"{data[0]:02}:{data[1]:02}"


class Feedback(Transport):
    def _reset_state(self) -> None:
        self.motor_count: int | None = None
        self.volume_format: int | None = None
        self._pressure_received = False
        self._rates: bytes = b""
        self.slots: dict[app.Side, bytes] = {}
        self.pending: dict[int, float] = {}
        self.pad_enabled: dict[app.Side, bool] = {}
        self.warmth: dict[int, tuple[int, int]] = {}
        self.gear = dict.fromkeys(app.SIDES, 1)

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._reset_state()

    @property
    def motor_sides(self) -> tuple[app.Side, ...]:
        if not self.profile.motors:
            return ()
        return self.profile.sides if (self.motor_count or 2) > 2 else app.SIDES[:1]

    @property
    def has_dynamic_controller_entities(self) -> bool:
        return self.profile.motors and len(self.profile.sides) > 1

    @property
    def has_dynamic_buttons(self) -> bool:
        return self.has_dynamic_controller_entities

    @property
    def controller_entity_discovery_complete(self) -> bool:
        return not self.has_dynamic_controller_entities or self.motor_count is not None

    def _pending(self, op: int) -> bool:
        return self.pending.get(op, 0) > asyncio.get_running_loop().time()

    def _record(self, op: int, data: bytes) -> None:
        publish = self.forward_controller_state_updates
        profile = self.profile
        match op, len(data):
            case 0x5B, 3:
                # An echo clears pending UI state, never proves physical completion.
                echo = data[1]
                if echo == 0x58:
                    self._send_later(lambda: protocol.SETTINGS)
                elif echo in (0x18, 0x53, 0x68, 0x69, 0x75, 0x7E):
                    self.pending.pop(echo, None)
            case 0x14 | 0x15, _:
                publish(
                    (FIRMWARE if op == 0x14 else BLUETOOTH)(data.decode(errors="replace")[:255])
                )
            case 0x8D, 1 if profile.motors and not self._pending(op):
                publish(LOCK(data[0] == 1))
            case 0x81, 4 if profile.motors:
                self.motor_count = 2 if data[2] != 1 else 4 if data[3] == 1 else 3
                publish(MOTOR_COUNT(self.motor_count))
            case 0x55, 14 if profile.motors and not (self._pending(0x18) or self._pending(0x53)):
                for i, side in enumerate(self.motor_sides):
                    publish(
                        PRESET[side](_PRESET_NAMES.get(data[i])),
                        LEVEL["head"][side](data[6 + 2 * i]),
                        LEVEL["foot"][side](data[9 if i and self.motor_count == 4 else 7]),
                    )
            case ((0x68 | 0x69), 3) if profile.zones and not self._pending(op):
                side = app.SIDES[op - 0x68]
                if side in profile.sides:
                    publish(
                        AUTO[side](data[0] == 1),
                        SNORE[side](data[2] == 1),
                        AIR[side](app.AIR_MODES[data[1]] if data[1] <= 2 else None),
                    )
            case (0x62, 24) | (0x8B, 40) | (0x63, 60) | (0x8C, 100) if profile.zones:
                self._pressure(op, data)
            case 0x72, 8 if profile.rates:
                self._rates = data
                for i, side in enumerate(profile.sides):
                    if i or self._pressure_received:
                        self._publish_rates(side, i)
            case 0x66, 11 if profile.heat:
                for i, side in enumerate(profile.sides):
                    if data[0] in app.HEAT_ZONES[i]:
                        zone = app.HEAT_ZONES[i].index(data[0])
                        minutes = int.from_bytes(data[9:], "big")
                        if app.TILE_TEMPERATURE.in_range(data[8]) and app.TIMER_MINUTES.in_range(
                            minutes
                        ):
                            self.warmth[data[0]] = (data[8], minutes)
                            publish(HEAT[zone][side](data[8]), MINUTES[zone][side](minutes))
                        else:
                            self.warmth.pop(data[0], None)
                            publish(HEAT[zone][side](None), MINUTES[zone][side](None))
            case 0x6F, 5 if profile.heat:
                for i, side in enumerate(profile.sides):
                    publish(*(HEATING[j][side](data[1 + 2 * i + j] == 1) for j in range(2)))
            case 0x7E, 26 if profile.knead and not self._pending(op):
                for i, side in enumerate(profile.sides):
                    offset = 13 * i
                    publish(CALM[side](data[offset] == 1))
                    if (mode := data[offset + 4]) <= 2:
                        publish(KNEAD[side](app.KNEAD_MODES[mode]))
                    if profile.vibration:
                        publish(VIBRATION[side](data[offset + 8] == 1))
                        if app.VIBRATION_LEVEL.in_range(level := data[offset + 10]):
                            self.gear[side] = level
                            publish(GEAR[side](level))
            case 0xE7, 12 if profile.pad and not self._pending(0xE7):
                for i, side in enumerate(profile.sides):
                    self.pad_enabled[side] = data[i] == 1
                    mode = data[6 + i]
                    publish(
                        WATER_ALERT[side](data[8 + i] == 1),
                        POWER[side](self.pad_enabled[side]),
                        CURRENT[side](float(data[2 + i * 2])),
                        TARGET[side](float(data[3 + i * 2])),
                        PAD_MODE[side](app.PAD_MODES[mode - 1] if 1 <= mode <= 4 else None),
                        DIRECTION[side]("heating" if data[10 + i] == 1 else "cooling"),
                    )
            case 0xE8, 20 if profile.pad and not self._pending(0xE7):
                for i, side in enumerate(profile.sides):
                    publish(PAD_TIMER[side](int.from_bytes(data[8 + 10 * i : 10 + 10 * i], "big")))
            case 0x75, 2 if not self._pending(op):
                for i, side in enumerate(profile.sides):
                    if data[i] < len(app.INTENSITY):
                        publish(INTENSITY[side](app.INTENSITY[data[i]]))
            case 0x58, 8:
                for i, side in enumerate(profile.sides):
                    fields = data[i * 4 : i * 4 + 4]
                    publish(WINDOW[side](f"{_time(fields[2:])} – {_time(fields)}"))
            case ((0x6A | 0x6B), 12) if profile.alarms:
                side = app.SIDES[op - 0x6A]
                if side in profile.sides:
                    self._alarms(side, data)

    def _alarms(self, side: app.Side, data: bytes) -> None:
        self.slots[side] = data
        for slot in range(3):
            fields = data[slot * 4 : slot * 4 + 4]
            days = " ".join(
                day[:3].title() for i, day in enumerate(WEEKDAYS) if fields[3] & (1 << i)
            )
            self.forward_controller_state_updates(
                ENABLED[slot][side](fields[0] == 1),
                ALARM[slot][side](f"{_time(fields[1:])} {days}".rstrip()),
            )

    def _publish_rates(self, side: app.Side, index: int) -> None:
        self.forward_controller_state_updates(
            HEART[side](self._rates[4 * index] or None),
            BREATH[side](self._rates[4 * index + 1] or None),
        )

    def _pressure(self, op: int, data: bytes) -> None:
        volume = op in (0x62, 0x8B)
        if volume:
            self.volume_format = protocol.pressure_format(op, data, self.volume_format or 0x62)
        elif not self._pressure_received:
            self._pressure_received = True
            # The left chart waits for current pressure. The right one does not.
            if self._rates:
                self._publish_rates("left", 0)
        keys = FIRMNESS if volume else PRESSURE
        count = len(self.profile.zones)
        for i, side in enumerate(self.profile.sides):
            for index, zone in enumerate(self.profile.zones):
                word = i * count + (protocol.ZONE_ORDER[index] if count == 6 else index)
                self.forward_controller_state_update(
                    keys[zone][side], int.from_bytes(data[2 * word : 2 * word + 2], "big")
                )
