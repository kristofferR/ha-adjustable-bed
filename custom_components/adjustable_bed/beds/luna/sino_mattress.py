"""Luna's Sino mattress with side-specific settings, alarms and live state."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

from ...alarm import AlarmCapability, AlarmRequest
from ...codec import sino
from ...controller_state import StateKey
from ...errors import invalid
from ...profiles import luna as app
from ..base import require_controller
from ..entity_specs import ControllerNumberSpec, ControllerStateSensorSpec, sleep_rate_value
from .mattress import (
    BREATH_RATE,
    FIRMNESS,
    HEART_RATE,
    MODE,
    OCCUPIED,
    SIDES,
    SNORE,
    ZONES,
    LunaMattressController,
    Side,
)
from .transport import Link

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

_MODES: Final = {
    "manual": 0, "smart": 1, "sea": 2, "undulate": 2, "wave": 2,
    "neck_traction": 3, "back_traction": 3, "waist_traction": 3,
    "hip_traction": 3, "leg_traction": 3, "foot_traction": 3,
}
_SLEEP_PATTERNS: Final = ("sea", "undulate", "wave")
_TRACTION: Final = ("neck_traction", "back_traction", "waist_traction", "hip_traction", "leg_traction", "foot_traction")
_MODE_OPTIONS: Final = {2: _SLEEP_PATTERNS, 3: _TRACTION}
_TEMPERATURE: Final = {side: StateKey[int | None](f"luna_{side}_mattress_temperature") for side in SIDES}
_HEAT_TARGET: Final = {side: StateKey[int | None](f"luna_{side}_mattress_heat_target") for side in SIDES}
_CURRENT_FIRMNESS: Final = {
    (side, zone): StateKey[int | None](f"luna_{side}_{name}_current_firmness")
    for side in SIDES for zone, name in enumerate(ZONES)
}
_VITAL_READINGS: Final = {
    (side, index): StateKey[int | None](f"luna_{side}_{name}")
    for side in SIDES for index, name in ((2, "sleep_minutes"), (5, "body_movement_count"), (6, "snore_count"))
}
_WAKE_ACTIONS: Final = ("none", "wake_mode_1", "wake_mode_2")
_STARTUP_GROUPS: Final = (
    (7, (1, 2, 3, 4)), (3, tuple(range(1, 9))), (4, tuple(range(1, 9))),
    (5, tuple(range(1, 13))), (6, (1, 4, 7, 8)), (8, tuple(range(1, 11))),
)


class LunaSinoMattressController(LunaMattressController):
    modes: Mapping[str, int] = _MODES
    alarm_slots = 5

    def __init__(self, coordinator: AdjustableBedCoordinator, route: app.Route) -> None:
        super().__init__(coordinator, route)
        self._parser = sino.Replies()
        self._heating = False
        self._alarms: dict[int, bytes] = {}
        self._mode_properties: dict[int, int] = {}

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._parser = sino.Replies()
        self._heating = False
        self._alarms.clear()
        self._mode_properties.clear()

    async def _send_clock(self, link: Link, cancel: asyncio.Event, *, track: bool) -> None:
        await self._send(link, sino.control(9, 4, 80), cancel, track=track)
        await self._send(link, sino.control(9, 2, int(datetime.now(UTC).timestamp())), cancel, track=track)

    async def _startup(self, link: Link) -> None:
        cancel = asyncio.Event()
        await self._send_clock(link, cancel, track=False)
        for service, properties in _STARTUP_GROUPS:
            for index in range(0, len(properties), 2):
                frame = sino.query(*((service, prop) for prop in properties[index:index + 2]))
                await self._send(link, frame, cancel, track=False)

    def _heartbeat_frame(self) -> bytes:
        return sino.query()

    async def sync_clock(self) -> None:
        await self._send_clock(self._live(), self._coordinator.cancel_command, track=True)

    async def _set_firmness(self, side: Side, zone: int, value: float) -> None:
        level = min(100, max(10, round(value)))
        with self.sent_state(FIRMNESS[side, zone](level)):
            await self.write_command(sino.control(5, 13 + 6 * SIDES.index(side) + zone, level))

    async def _set_mode(self, side: Side, mode: str) -> None:
        kind = self.modes[mode]
        prop = 1 + 3 * SIDES.index(side)
        link = self._live()
        cancel = self._coordinator.cancel_command
        with self.sent_state(MODE[side](mode)):
            await self._send(link, sino.control(6, prop, kind), cancel)
            if kind == 2:
                await self._send(link, sino.control(6, prop + 1, _SLEEP_PATTERNS.index(mode)), cancel)
            elif kind == 3:
                await self._send(link, sino.control(6, prop + 2, _TRACTION.index(mode)), cancel)

    async def _set_snore(self, side: Side, enabled: bool) -> None:
        with self.sent_state(SNORE[side](enabled)):
            await self.write_command(sino.control(6, 7 + SIDES.index(side), int(enabled)))

    async def _set_heat(self, side: Side, value: float) -> None:
        if not self._heating:
            raise invalid("luna_heating_unavailable")
        target = min(60, max(0, round(value)))
        with self.sent_state(_HEAT_TARGET[side](target)):
            await self.write_command(sino.control(7, 3 + SIDES.index(side), target))

    @property
    def unavailable_controller_entity_keys(self) -> tuple[str, ...]:
        return () if self._heating else tuple(map(str, _HEAT_TARGET.values()))

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return (*super().controller_number_specs, *(
            ControllerNumberSpec(
                str(key), str(key), key, 0, 60, 1,
                lambda ctrl, value, side=side: require_controller(ctrl, LunaSinoMattressController)._set_heat(side, value),
                native_unit_of_measurement="°C",
            )
            for side, key in _HEAT_TARGET.items()
        ))

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (*super().controller_state_sensor_specs, *(
            ControllerStateSensorSpec(str(key), str(key), key, "mdi:thermometer", "°C")
            for key in _TEMPERATURE.values()
        ), *(
            ControllerStateSensorSpec(str(key), str(key), key, "mdi:bed-outline")
            for key in (*_CURRENT_FIRMNESS.values(), *_VITAL_READINGS.values())
        ))

    @property
    def alarm_capability(self) -> AlarmCapability:
        return AlarmCapability(
            weekdays=True, slots=self.alarm_slots, requires_slot=True,
            mattress_sides=SIDES, wake_actions=_WAKE_ACTIONS,
        )

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        property_id = alarm.slot + (5 if alarm.mattress_side == "right" else 0)
        if not alarm.enabled:
            record = b"\x00" + self._alarms.get(property_id, bytes(5))[1:]
        else:
            if alarm.weekdays:
                repeat = (
                    0x80 if len(alarm.weekdays) == 7
                    else 0x80 | sum(1 << ((day + 1) % 7) for day in alarm.weekdays)
                )
            else:
                repeat = 1 << ((alarm.occurrence().weekday() + 1) % 7)
            record = bytes((
                2 if alarm.enabled else 0, repeat, alarm.hour, alarm.minute,
                _WAKE_ACTIONS.index(alarm.wake_action),
            ))
        await self.write_command(sino.control(8, property_id, record.hex()))
        if not self._coordinator.cancel_command.is_set():
            self._alarms[property_id] = record

    def _receive(self, link: Link, payload: bytes) -> None:
        # Mattress replies contain raw vital signs and can include historical reports.
        now = asyncio.get_running_loop().time()
        for service, number, value, _, has_value in self._parser.feed(payload, now):
            if not has_value:
                continue
            if service == 8 and isinstance(value, str):
                try:
                    raw = bytes.fromhex(value)
                except ValueError:
                    continue
                if len(raw) == 5 and 1 <= number <= 10:
                    self._alarms[number] = raw
            elif service in (3, 4):
                side = SIDES[service - 3]
                if number == 1:
                    occupied = value in (1, "1")
                    self.forward_controller_state_updates(OCCUPIED[side](occupied))
                    if not occupied:
                        self.forward_controller_state_updates(HEART_RATE[side](None), BREATH_RATE[side](None))
                elif number in (4, 7):
                    key = HEART_RATE[side] if number == 4 else BREATH_RATE[side]
                    self.forward_controller_state_updates(key(sleep_rate_value(value)))
                elif (side, number) in _VITAL_READINGS and isinstance(value, (int, float)):
                    self.forward_controller_state_updates(_VITAL_READINGS[side, number](int(value)))
            elif service == 6 and 1 <= number <= 6:
                if isinstance(value, int):
                    self._report_mode(number, value)
            elif isinstance(value, (int, float)):
                self._setting(service, number, int(value))

    def _report_mode(self, number: int, value: int) -> None:
        side_index = (number - 1) // 3
        base = 1 + 3 * side_index
        previous = self._mode_properties.get(base)
        if number == base and previous is not None and value != previous:
            self._mode_properties.pop(base + 1, None)
            self._mode_properties.pop(base + 2, None)
        self._mode_properties[number] = value
        kind = self._mode_properties.get(base)
        match kind:
            case 0 | 1:
                mode = "manual" if kind == 0 else "smart"
            case 2 | 3:
                choices = _MODE_OPTIONS[kind]
                index = self._mode_properties.get(base + kind - 1)
                mode = choices[index] if index is not None and 0 <= index < len(choices) else None
            case _:
                return
        self.forward_controller_state_updates(MODE[SIDES[side_index]](mode))

    def _setting(self, service: int, number: int, value: int) -> None:
        if service == 5 and 1 <= number <= 24:
            slot = (number - 1) % 12
            keys = _CURRENT_FIRMNESS if number <= 12 else FIRMNESS
            self.forward_controller_state_updates(keys[SIDES[slot // 6], slot % 6](value))
        elif service == 6 and number in (7, 8):
            self.forward_controller_state_updates(SNORE[SIDES[number - 7]](bool(value)))
        elif service == 7 and 1 <= number <= 4:
            self._heating |= value > 0
            key = _TEMPERATURE[SIDES[number - 1]] if number <= 2 else _HEAT_TARGET[SIDES[number - 3]]
            self.forward_controller_state_updates(key(value))
