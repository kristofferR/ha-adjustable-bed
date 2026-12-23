"""The S3 mattress: firmness, sleep modes, heating, alarms, breathing light and music."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator, Mapping
from dataclasses import replace
from datetime import time
from functools import partial
from random import choice
from typing import TYPE_CHECKING, Final

from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTime

from ...alarm import ALARM_WRITE_ADMISSION, WEEKDAYS, AlarmCapability, AlarmRequest
from ...card import CARD_AUDIO, CARD_CLIMATE, CARD_FIRMNESS, CARD_LIGHTING
from ...codec import stareep_mi as codec
from ...command_scheduler import Delivery, delivered, note_frame_skipped
from ...controller_state import StateKey, StateUpdate
from ...errors import invalid
from ...profiles import stareep_s3 as s3
from ...profiles.sensai import SIDES, Side
from ..base import BedController, require_controller
from ..catalog_buttons import Kind, catalog_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerMediaPlayerSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    ControllerTemperatureSpec,
    MotorCommandCallable,
    sleep_flag_binary_sensor_spec,
    sleep_rate_sensor_spec,
)
from .controller import _CHILD_LOCK, StareepController, _cancelled_after

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from .controller import _Link


def _sided[T](kind: type[T], name: str) -> dict[Side, StateKey[T | None]]:
    return {side: StateKey[T | None](f"stareep_{side}_{name}") for side in SIDES}


FIRMNESS: Final = {zone: _sided(int, f"{zone}_firmness") for zone in s3.ZONES}
AUTO: Final = _sided(bool, "automatic_adjustment")
AUTO_FIRMNESS: Final = _sided(bool, "automatic_firmness")
SLEEP_AID: Final = _sided(str, "sleep_aid")
SNORE: Final = _sided(bool, "snore_relief")
SNORE_ACTION: Final = StateKey[str | None]("stareep_snore_action")
HEATING: Final = _sided(bool, "heating")
HEAT_TARGET: Final = _sided(float, "heating_target")
# The bed reports the chosen temperature, never a measured one.
_HEAT_MEASURED: Final = _sided(float, "heating_measured")
HEAT_TIME: Final = _sided(str, "heating_time")
HEAT_REMAINING: Final = _sided(int, "heating_remaining")
HEAT_TIMER: Final = _sided(str, "heating_timer")
ALARM_ON: Final = [_sided(bool, f"alarm_{slot}_enabled") for slot in range(1, s3.ALARM_SLOTS + 1)]
ALARM: Final = [_sided(str, f"alarm_{slot}") for slot in range(1, s3.ALARM_SLOTS + 1)]
ALARM_ACTION: Final = _sided(str, "alarm_action")
ALARM_LIFT: Final = StateKey[str | None]("stareep_alarm_lift")
SCHEDULE: Final = _sided(str, "sleep_schedule")
KEY_TONE: Final = StateKey[bool | None]("stareep_key_tone")
BREATHING: Final = StateKey[bool | None]("stareep_breathing_light")
BREATHING_INTERVAL: Final = StateKey[int | None]("stareep_breathing_interval")
BREATHING_TIME: Final = StateKey[str | None]("stareep_breathing_time")
PLAYING: Final = StateKey[bool | None]("stareep_music_playing")
VOLUME: Final = StateKey[int | None]("stareep_music_volume")
SOURCE: Final = StateKey[str | None]("stareep_music_source")
MUSIC_TIMER: Final = StateKey[str | None]("stareep_music_timer")
MUSIC_ORDER: Final = StateKey[str | None]("stareep_music_order")
MUSIC_REMAINING: Final = StateKey[int | None]("stareep_music_remaining")
HEART: Final = _sided(int, "heart_rate")
BREATH: Final = _sided(int, "breathing_rate")
SNORING: Final = _sided(bool, "snoring")
PRESENCE: Final = _sided(bool, "bed_presence")
MOVEMENT: Final = _sided(bool, "body_movement")


_MODE_SIDES: Final = {op: side for side, op in s3.MODE.items()}
_ALARM_SIDES: Final = {op: side for side, op in s3.ALARMS.items()}


def _option[K, V](options: Mapping[K, V], value: V) -> K | None:
    return next((key for key, known in options.items() if known == value), None)


def _setting(record: bytes) -> bytes:
    """What a command changes and a report shows. Both sides' heating share one code."""
    if record[0] == s3.SET_PRESSURE:
        return bytes((s3.PRESSURE,))
    return record[:2] if record[0] == s3.HEAT else record[:1]


def _clock(hour: int, minute: int) -> str:
    # The app shows an impossible hour or minute as zero.
    return f"{hour if hour < 24 else 0:02}:{minute if minute < 60 else 0:02}"


def _days(mask: int) -> str:
    return " ".join(day[:3].title() for index, day in enumerate(WEEKDAYS) if mask & 1 << index)


def _bed(controller: BedController) -> MattressController:
    return require_controller(controller, MattressController)


class MattressController(StareepController):
    """An S3 Air, S3, S3 Pro or S3 Ultra, on a frame with or without motors."""

    def __init__(
        self, coordinator: AdjustableBedCoordinator, variant: str, *,
        version_106: bool = False, base: bool = True,
    ) -> None:
        super().__init__(coordinator, variant, version_106=version_106)
        self.model = s3.MODELS[variant]
        self._moves = base
        self._quiet_until: dict[bytes, float] = {}
        self._versions: dict[str, str] = {}
        self._slots: dict[Side, bytes] = {}
        # The app starts at its lowest temperature and shortest time.
        self._heat: dict[Side, tuple[int, str]] = dict.fromkeys(
            SIDES, (s3.HEAT_TEMPERATURE.minimum, next(iter(s3.HEAT_MINUTES)))
        )
        # Per link: the coordinator's state can be from before a reconnect.
        self._heating: dict[Side, bool] = {}
        self._breathing: s3.Breathing | None = None
        self._music_last: int | None = None
        self._last_random: tuple[int, int] | None = None

    # --- App-local choices -------------------------------------------------------------

    @property
    def persisted_app_state(self) -> Mapping[str, object] | None:
        state = super().persisted_app_state
        if not self.model.heat:
            return state
        return {
            **(state or {}),
            **{f"{side}_heating": list(chosen) for side, chosen in self._heat.items()},
        }

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        super().restore_persisted_app_state(state)
        for side in SIDES if self.model.heat else ():
            match state.get(f"{side}_heating"):
                case [int(celsius), str(option)] if (
                    s3.HEAT_TEMPERATURE.in_range(celsius) and option in s3.HEAT_MINUTES
                ):
                    self._heat[side] = celsius, option

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        await super().start_notify(callback)
        if self.model.heat:
            for side, (celsius, option) in self._heat.items():
                self.forward_controller_state_updates(
                    HEAT_TARGET[side](float(celsius)), HEAT_TIME[side](option)
                )

    # --- Reports -----------------------------------------------------------------------

    @property
    def _reports_sleep(self) -> bool:
        return self.model.sleep_signs

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {"motor_base": self._moves, **self._versions}

    def _quiet(self, record: bytes) -> bool:
        """Whether a report may still show the setting from before a change."""
        return asyncio.get_running_loop().time() < self._quiet_until.get(_setting(record), 0)

    def _receive_mi(self, link: _Link, elements: codec.Elements) -> None:
        super()._receive_mi(link, elements)
        for op, payload in elements:
            if not self._quiet(bytes((op,)) + payload):
                self._record(op, payload)

    def _record(self, op: int, data: bytes) -> None:
        publish = self.forward_controller_state_updates
        model = self.model
        match op:
            case s3.PRESSURE if levels := s3.pressures(data):
                publish(*(
                    FIRMNESS[zone][side](levels[cell - 1])
                    for zone, cells in model.zones.items()
                    for side, cell in zip(SIDES, cells, strict=True)
                ))
            case 0x68 | 0x69 if len(data) >= 3:
                self._record_mode(_MODE_SIDES[op], data)
            case s3.HEAT if model.heat and len(data) >= 11 and data[0] in s3.HEAT_SIDES:
                self._record_heating(s3.HEAT_SIDES[data[0]], data)
            case 0x6A | 0x6B if len(data) >= 4 * s3.ALARM_SLOTS:
                self._record_alarms(_ALARM_SIDES[op], data[: 4 * s3.ALARM_SLOTS])
            case s3.ALARM_ACTION if len(data) >= 2:
                publish(*(
                    ALARM_ACTION[side](_option(s3.ALARM_ACTIONS, data[index]))
                    for index, side in enumerate(SIDES)
                ))
            case s3.ALARM_LIFT if len(data) >= 2:
                publish(ALARM_LIFT(_option(s3.ALARM_LIFTS, data[1]) if data[0] == 1 else "off"))
            case s3.SNORE_ACTION if model.snore_relief and data:
                publish(SNORE_ACTION(_option(s3.SNORE_ACTIONS, data[0])))
            case s3.SCHEDULE if len(data) >= 8:
                for index, side in enumerate(SIDES):
                    end_hour, end_minute, hour, minute = data[4 * index: 4 * index + 4]
                    if 0xFF not in (hour, end_hour):
                        publish(SCHEDULE[side](
                            f"{_clock(hour, minute)} – {_clock(end_hour, end_minute)}"
                        ))
            case s3.CHILD_LOCK if model.locks and data:
                publish(_CHILD_LOCK(data[0] == 1))
            case s3.KEY_TONE if data:
                publish(KEY_TONE(data[0] == 1))
            case s3.BREATHING if model.ultra and (light := s3.Breathing.parse(data)):
                self._record_breathing(light)
            case s3.MUSIC if model.ultra and len(data) > len(s3.MUSIC_FIELDS):
                self._record_music(data)
            case codec.SLEEP_SIGNS if model.sleep_signs and len(data) >= 8:
                for index, side in enumerate(SIDES):
                    self._record_sleep(side, *data[4 * index: 4 * index + 4])
            case 0x14 | 0x3F | 0x15:
                self._versions[s3.VERSIONS[op]] = data.decode(errors="replace").strip("\x00 ")[:64]

    def _record_mode(self, side: Side, data: bytes) -> None:
        first, aid, snore = data[:3]
        publish = self.forward_controller_state_updates
        if self.model.ultra and first in s3.AUTO_FIRMNESS.values():
            publish(AUTO_FIRMNESS[side](first == s3.AUTO_FIRMNESS[True]))
        else:
            publish(AUTO[side](first == 1))
        publish(SLEEP_AID[side](_option(s3.SLEEP_AIDS, aid)))
        if self.model.snore_relief:
            publish(SNORE[side](snore == 1))

    def _record_heating(self, side: Side, data: bytes) -> None:
        timer_on, hour, minute, end_hour, end_minute, days, timer_celsius, celsius = data[1:9]
        left = int.from_bytes(data[9:11], "big")
        self._heating[side] = heating = 0 < left <= max(s3.HEAT_MINUTES.values())
        if heating and s3.HEAT_TEMPERATURE.in_range(celsius):
            self._heat[side] = celsius, self._heat[side][1]
        self.forward_controller_state_updates(
            HEATING[side](heating),
            HEAT_REMAINING[side](left if heating else 0),
            HEAT_TARGET[side](float(self._heat[side][0])),
            HEAT_TIMER[side](
                f"{_clock(hour, minute)} – {_clock(end_hour, end_minute)} "
                f"{_days(days)} {timer_celsius} °C"
                if timer_on == 1 else "Off"
            ),
        )

    def _record_alarms(self, side: Side, slots: bytes) -> None:
        self._slots[side] = slots
        for index in range(s3.ALARM_SLOTS):
            on, hour, minute, days = slots[4 * index: 4 * index + 4]
            known = on in (0, 1)
            self.forward_controller_state_updates(
                ALARM_ON[index][side](on == 1 if known else None),
                ALARM[index][side](f"{_clock(hour, minute)} {_days(days)}".rstrip() if known else None),
            )

    def _record_breathing(self, light: s3.Breathing) -> None:
        self._breathing = light
        self.forward_controller_state_updates(
            BREATHING(light.on),
            BREATHING_INTERVAL(
                light.interval if s3.BREATHING_INTERVAL.in_range(light.interval) else None
            ),
            BREATHING_TIME(_option(s3.BREATHING_MINUTES, light.minutes)),
        )

    def _record_music(self, data: bytes) -> None:
        _, play, _, _, volume, timer, order, source, self._music_last = data[:9]
        self.forward_controller_state_updates(
            PLAYING(play == 1 if play in (0, 1) else None),
            VOLUME(volume if s3.VOLUME.in_range(volume) else None),
            MUSIC_TIMER(_option(s3.MUSIC_MINUTES, timer)),
            MUSIC_ORDER(_option(s3.MUSIC_ORDERS, order)),
            SOURCE(_option(s3.MUSIC_SOURCES, source)),
            MUSIC_REMAINING(self._music_last if timer else 0),
        )

    def _record_sleep(self, side: Side, heart: int, breath: int, snore: int, movement: int) -> None:
        # 0 is nothing and 4 is out of bed; the app then shows no rates either.
        present = movement not in (0, 4)
        self.forward_controller_state_updates(
            PRESENCE[side](present),
            HEART[side](heart or None if present else None),
            BREATH[side](breath or None if present else None),
            SNORING[side](snore == 1),
            MOVEMENT[side](movement in (1, 6)),
        )

    # --- Commands ----------------------------------------------------------------------

    async def _set(
        self, record: bytes, *updates: StateUpdate,
        repeat: bool = False, base: bool = False, remember: Callable[[], None] | None = None,
    ) -> None:
        """Write one setting and show it once it was sent.

        ``repeat`` sends it twice, as the app does for its settings pages, and
        ``base`` marks one that needs the motor base.
        """
        link = self._live()
        cancel = self._coordinator.cancel_command
        frame = codec.mattress_frame(record)
        write = partial(self._write, link, frame, cancel, moves=base)

        def submitted() -> None:
            setting = _setting(record)
            self._quiet_until[setting] = (
                asyncio.get_running_loop().time() + s3.QUIET_SECONDS.get(setting[0], 0)
            )

        def sent(delivery: Delivery) -> None:
            if remember is not None and delivery is Delivery.SENT and self._is_current(link):
                remember()

        with self.sent_state(*updates, is_current=lambda: self._is_current(link)), delivered(sent):
            await write(on_submit=submitted)
        if repeat:
            if await _cancelled_after(cancel, s3.REPEAT_MS):
                note_frame_skipped()
                return
            await write()

    async def _query(self, link: _Link, *selector: int, probe: bool = False) -> None:
        await self._write(
            link, codec.mattress_frame(s3.query(*selector)), self._coordinator.cancel_command,
            probe=probe, moves=False,
        )

    def cells(self, zones: list[str]) -> tuple[int, ...]:
        """The mattress cells of zones such as ``left_waist``."""
        available = {
            f"{side}_{zone}": cells[index]
            for zone, cells in self.model.zones.items()
            for index, side in enumerate(SIDES)
        }
        if not zones or not set(zones) <= available.keys():
            raise invalid("stareep_zones")
        return tuple(available[zone] for zone in dict.fromkeys(zones))

    async def set_firmness(self, zones: list[str], percent: float) -> None:
        cells = self.cells(zones)
        if percent not in s3.FIRMNESS.values:
            raise invalid("option_unavailable")
        await self._set(
            s3.firmness(cells, int(percent)),
            *(
                FIRMNESS[zone][side](int(percent))
                for zone in self.model.zones for side in SIDES if f"{side}_{zone}" in zones
            ),
        )

    async def set_mode(
        self, side: Side, field: int, value: int, update: StateUpdate, *, repeat: bool = False
    ) -> None:
        await self._set(s3.mode(side, field, value), update, repeat=repeat)

    async def _heat_for(self, side: Side, celsius: int, option: str, *, on: bool) -> None:
        minutes = s3.HEAT_MINUTES[option] if on else 0

        def remember() -> None:
            self._heat[side] = celsius, option
            self._heating[side] = on

        await self._set(
            s3.heating(side, celsius, minutes),
            HEATING[side](on), HEAT_TARGET[side](float(celsius)), HEAT_TIME[side](option),
            HEAT_REMAINING[side](minutes), remember=remember,
        )

    async def _reported(self, known: Callable[[], bool]) -> bool:
        """Wait for state this link has not reported. False when the command was stopped."""
        self._live()
        if await self.await_report(known, self._poll):
            return True
        if not self._coordinator.cancel_command.is_set():
            raise invalid("stareep_report_needed")
        note_frame_skipped()
        return False

    async def _choose_heat(self, side: Side, *, celsius: int | None = None, option: str | None = None) -> None:
        """Change a running heating at once, or keep the choice for the next start as the app does."""
        if not await self._reported(lambda: side in self._heating):
            return
        chosen = celsius or self._heat[side][0], option or self._heat[side][1]
        if self._heating[side]:
            await self._heat_for(side, *chosen, on=True)
            return
        self._heat[side] = chosen
        self.forward_controller_state_updates(
            HEAT_TARGET[side](float(chosen[0])), HEAT_TIME[side](chosen[1])
        )

    async def set_heating(self, side: Side, power: bool | None, target: float | None) -> None:
        if not self.model.heat or target is not None and not s3.HEAT_TEMPERATURE.in_range(target):
            raise invalid("option_unavailable")
        celsius = round(target) if target is not None else self._heat[side][0]
        if power is None:
            await self._choose_heat(side, celsius=celsius)
        else:
            await self._heat_for(side, celsius, self._heat[side][1], on=power)

    async def set_heating_time(self, side: Side, option: str) -> None:
        if not self.model.heat or option not in s3.HEAT_MINUTES:
            raise invalid("option_unavailable")
        await self._choose_heat(side, option=option)

    async def set_heating_timer(
        self, side: Side, start: time, end: time, days: int, celsius: int
    ) -> None:
        if not self.model.heat or not days or not s3.HEAT_TEMPERATURE.in_range(celsius):
            raise invalid("option_unavailable")
        await self._set(
            s3.heating_timer(side, start, end, days, celsius),
            HEAT_TIMER[side](f"{start:%H:%M} – {end:%H:%M} {_days(days)} {celsius} °C"),
            repeat=True,
        )

    async def turn_off_heating_timer(self, side: Side) -> None:
        if not self.model.heat:
            raise invalid("option_unavailable")
        await self._set(s3.heating_timer_off(side), HEAT_TIMER[side]("Off"))

    async def set_sleep_schedule(self, side: Side, start: time, end: time) -> None:
        await self._set(
            s3.schedule(side, start, end),
            SCHEDULE[side](f"{start:%H:%M} – {end:%H:%M}"),
            repeat=True,
        )

    async def set_locked(self, on: bool) -> None:
        if not self.model.locks:
            raise self.not_supported("child lock")
        await self._set(bytes((s3.CHILD_LOCK, on)), _CHILD_LOCK(on), repeat=True)

    async def refresh(self) -> None:
        """Ask for the settings the app reads only when their pages open."""
        queries: list[tuple[int, ...]] = [
            (s3.ALARMS["left"],), (s3.ALARMS["right"],), (s3.SCHEDULE,)
        ]
        if self._moves:
            queries += [(s3.ALARM_ACTION,), (s3.ALARM_LIFT, 1)]
            if self.model.snore_relief:
                queries.append((s3.SNORE_ACTION,))
        link = self._live()
        for selector in queries:
            await self._query(link, *selector)

    # --- Alarms ------------------------------------------------------------------------

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        return AlarmCapability(weekdays=True, slots=s3.ALARM_SLOTS, mattress_sides=SIDES)

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        fields = None
        if alarm.time_provided:
            fields = bytes((alarm.hour, alarm.minute, sum(1 << day for day in alarm.weekdays)))
        side: Side = "right" if alarm.mattress_side == "right" else "left"
        await self.set_alarm_slot(side, alarm.slot - 1, alarm.enabled, fields)

    async def set_alarm_slot(
        self, side: Side, slot: int, enabled: bool, fields: bytes | None = None
    ) -> None:
        """Change one alarm. One record holds all three, so the bed's own come first.

        Like the app, this leaves alarms the bed has not reported as they are.
        """
        if (admit := ALARM_WRITE_ADMISSION.get()) is not None:
            admit()
        if not self._quiet(bytes((s3.ALARMS[side],))):
            self._slots.pop(side, None)
        # Right after a change the bed can still answer with the alarms from before it.
        await self.await_report(
            lambda: side in self._slots,
            # A question only prepares the alarm, so it is not the frame a stopped call holds back.
            lambda: self._query(self._live(), s3.ALARMS[side], probe=True),
        )
        if self._coordinator.cancel_command.is_set():
            note_frame_skipped()
            return
        slots = self._slots.get(side, b"\xff" * 4 * s3.ALARM_SLOTS)
        at = 4 * slot
        # A slot without a time cannot be switched on or off by itself.
        if fields is None and 0xFF in slots[at + 1:at + 4]:
            raise invalid("stareep_alarms")
        changed = slots[:at] + bytes((enabled,)) + (fields or slots[at + 1:at + 4]) + slots[at + 4:]

        def remember() -> None:
            self._record_alarms(side, changed)

        await self._set(s3.alarms(side, changed), remember=remember, repeat=True)

    # --- S3 Ultra: breathing light and music -------------------------------------------

    async def _change_breathing(self, change: Callable[[s3.Breathing], s3.Breathing]) -> None:
        if not self.model.ultra:
            raise invalid("option_unavailable")
        if not await self._reported(lambda: self._breathing is not None):
            return
        assert self._breathing is not None
        light = change(self._breathing)
        await self._set(light.record(), remember=lambda: self._record_breathing(light))

    async def _change_music(self, *updates: StateUpdate, **fields: int) -> None:
        if not self.model.ultra:
            raise invalid("option_unavailable")
        if not await self._reported(lambda: self._music_last is not None):
            return
        assert self._music_last is not None
        # A new timer has no minutes left to repeat.
        last = 0 if "timer" in fields else self._music_last
        await self._set(s3.music(last=last, **fields), *updates)

    async def _poll(self) -> None:
        await self._write(
            self._live(), codec.BASE_QUERY, self._coordinator.cancel_command, probe=True
        )

    # --- Motor base --------------------------------------------------------------------

    @property
    def supports_preset_anti_snore(self) -> bool:
        return self._moves

    async def preset_anti_snore(self) -> None:
        await self._go_to(*s3.ANTI_SNORE_ANGLES)

    async def _go_to(self, back: int, legs: int) -> None:
        if not self._moves:
            raise self.not_supported("this preset")
        await self._set(s3.angles(back, legs), base=True)

    async def _random_position(self) -> None:
        self._last_random = choice(
            tuple(pair for pair in s3.RANDOM_ANGLES if pair != self._last_random)
        )
        await self._go_to(*self._last_random)

    async def _mi_scene(self, name: str) -> None:
        if self._moves and name in s3.OLD_COMFORT_ANGLES:
            # The poll on connecting also asks for the version.
            await self.await_report(lambda: "firmware" in self._versions)
        firmware = s3.version(self._versions.get("firmware", ""))
        if (
            firmware is not None and firmware < s3.COMFORT_MODE_FIRMWARE
            and (angles := s3.OLD_COMFORT_ANGLES.get(name)) is not None
        ):
            await self._go_to(*angles)
            return
        await super()._mi_scene(name)

    # --- Entities ----------------------------------------------------------------------

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (*super().controller_button_specs, *self._buttons())

    def _buttons(self) -> Iterator[ControllerButtonSpec]:
        if self._moves:
            for name, (label, angles) in s3.SCENES.items():
                yield _preset(
                    name, label, lambda ctrl, angles=angles: _bed(ctrl)._go_to(*angles)
                )
            yield _preset("random", "Random position", lambda ctrl: _bed(ctrl)._random_position())
        if self.model.locks:
            for on, key, name in (
                (True, "stareep_lock", "Enable child lock"),
                (False, "stareep_unlock", "Disable child lock"),
            ):
                yield ControllerButtonSpec(
                    key, name, lambda ctrl, on=on: _bed(ctrl).set_locked(on), translation_key=key,
                    requires_confirmation=True, enforce_confirmation=True, config=True,
                    entity_registry_enabled_default=False, cancel_movement=False,
                )
        if self._moves and self.model.locks:
            for name, (label, record) in s3.TRAVEL.items():
                button = catalog_button(
                    f"stareep_{name}", label,
                    lambda ctrl, record=record: _bed(ctrl)._set(record, base=True),
                    kind=Kind.EXTRA, config=True, enabled=False, invalidates_position=True,
                    requires_confirmation=True, enforce_confirmation=True,
                )
                assert button is not None
                yield button
        yield ControllerButtonSpec(
            "stareep_refresh", "Refresh alarms and bedtime", lambda ctrl: _bed(ctrl).refresh(),
            translation_key="stareep_refresh", diagnostic=True, cancel_movement=False,
            inspection=True,
        )

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        numbers = [
            ControllerNumberSpec(
                str(key), str(key), key, *s3.FIRMNESS,
                lambda ctrl, value, zone=f"{side}_{zone}": _bed(ctrl).set_firmness([zone], value),
                PERCENTAGE, cancel_running=False, card=CARD_FIRMNESS,
            )
            for side in SIDES for zone in self.model.zones for key in (FIRMNESS[zone][side],)
        ]
        if self.model.ultra:
            numbers.append(ControllerNumberSpec(
                str(BREATHING_INTERVAL), str(BREATHING_INTERVAL), BREATHING_INTERVAL,
                *s3.BREATHING_INTERVAL,
                lambda ctrl, value: _bed(ctrl)._change_breathing(
                    lambda light: replace(light, interval=int(value))
                ),
                UnitOfTime.SECONDS, cancel_running=False,
            ))
        return (*super().controller_number_specs, *numbers)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        switches = [spec for side in SIDES for spec in self._switches(side)]
        switches.append(ControllerSwitchSpec(
            str(KEY_TONE), str(KEY_TONE),
            lambda ctrl, on: _bed(ctrl)._set(bytes((s3.KEY_TONE, on)), KEY_TONE(on), repeat=True),
            KEY_TONE, cancel_running=False, entity_category=EntityCategory.CONFIG,
        ))
        if self.model.ultra:
            switches.append(ControllerSwitchSpec(
                str(BREATHING), str(BREATHING),
                lambda ctrl, on: _bed(ctrl)._change_breathing(lambda light: replace(light, on=on)),
                BREATHING, cancel_running=False, card=CARD_LIGHTING,
            ))
        return (*super().controller_switch_specs, *switches)

    def _switches(self, side: Side) -> Iterator[ControllerSwitchSpec]:
        yield ControllerSwitchSpec(
            str(AUTO[side]), str(AUTO[side]),
            lambda ctrl, on: _bed(ctrl).set_mode(side, s3.AUTO, int(on), AUTO[side](on)),
            AUTO[side], cancel_running=False, card=CARD_FIRMNESS,
        )
        if self.model.ultra:
            yield ControllerSwitchSpec(
                str(AUTO_FIRMNESS[side]), str(AUTO_FIRMNESS[side]),
                lambda ctrl, on: _bed(ctrl).set_mode(
                    side, s3.AUTO, s3.AUTO_FIRMNESS[on], AUTO_FIRMNESS[side](on)
                ),
                AUTO_FIRMNESS[side], cancel_running=False, card=CARD_FIRMNESS,
            )
        if self.model.snore_relief:
            yield ControllerSwitchSpec(
                str(SNORE[side]), str(SNORE[side]),
                lambda ctrl, on: _bed(ctrl).set_mode(
                    side, s3.SNORE, int(on), SNORE[side](on), repeat=True
                ),
                SNORE[side], cancel_running=False,
            )
        for slot, keys in enumerate(ALARM_ON):
            yield ControllerSwitchSpec(
                str(keys[side]), str(keys[side]),
                lambda ctrl, on, slot=slot: _bed(ctrl).set_alarm_slot(side, slot, on),
                keys[side], icon="mdi:alarm", cancel_running=False,
            )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return (*super().controller_select_specs, *self._selects())

    def _selects(self) -> Iterator[ControllerSelectSpec]:
        for side in SIDES:
            yield ControllerSelectSpec(
                str(SLEEP_AID[side]), str(SLEEP_AID[side]), SLEEP_AID[side],
                ("off", *self.model.sleep_aids),
                lambda ctrl, option, side=side: _bed(ctrl).set_mode(
                    side, s3.SLEEP_AID, s3.SLEEP_AIDS[option], SLEEP_AID[side](option)
                ),
                cancel_running=False, card=CARD_FIRMNESS,
            )
            if self.model.heat:
                yield ControllerSelectSpec(
                    str(HEAT_TIME[side]), str(HEAT_TIME[side]), HEAT_TIME[side],
                    tuple(s3.HEAT_MINUTES),
                    lambda ctrl, option, side=side: _bed(ctrl).set_heating_time(side, option),
                    cancel_running=False, card=CARD_CLIMATE,
                )
            if self._moves:
                yield ControllerSelectSpec(
                    str(ALARM_ACTION[side]), str(ALARM_ACTION[side]), ALARM_ACTION[side],
                    tuple(s3.ALARM_ACTIONS),
                    lambda ctrl, option, side=side: _bed(ctrl)._set(
                        s3.alarm_action(side, option), ALARM_ACTION[side](option),
                        repeat=True, base=True,
                    ),
                    cancel_running=False, entity_category=EntityCategory.CONFIG,
                )
        if self._moves:
            yield ControllerSelectSpec(
                str(ALARM_LIFT), str(ALARM_LIFT), ALARM_LIFT, tuple(s3.ALARM_LIFTS),
                lambda ctrl, option: _bed(ctrl)._set(
                    s3.alarm_lift(option), ALARM_LIFT(option), repeat=True, base=True
                ),
                cancel_running=False, entity_category=EntityCategory.CONFIG,
            )
        if self._moves and self.model.snore_relief:
            yield ControllerSelectSpec(
                str(SNORE_ACTION), str(SNORE_ACTION), SNORE_ACTION, tuple(s3.SNORE_ACTIONS),
                lambda ctrl, option: _bed(ctrl)._set(
                    s3.snore_action(option), SNORE_ACTION(option), repeat=True, base=True
                ),
                cancel_running=False, entity_category=EntityCategory.CONFIG,
            )
        if self.model.ultra:
            yield ControllerSelectSpec(
                str(BREATHING_TIME), str(BREATHING_TIME), BREATHING_TIME,
                tuple(s3.BREATHING_MINUTES),
                lambda ctrl, option: _bed(ctrl)._change_breathing(
                    lambda light: replace(light, minutes=s3.BREATHING_MINUTES[option])
                ),
                cancel_running=False, card=CARD_LIGHTING,
            )
            yield ControllerSelectSpec(
                str(MUSIC_TIMER), str(MUSIC_TIMER), MUSIC_TIMER, tuple(s3.MUSIC_MINUTES),
                lambda ctrl, option: _bed(ctrl)._change_music(
                    MUSIC_TIMER(option), MUSIC_REMAINING(s3.MUSIC_MINUTES[option]),
                    timer=s3.MUSIC_MINUTES[option],
                ),
                cancel_running=False, card=CARD_AUDIO,
            )
            yield ControllerSelectSpec(
                str(MUSIC_ORDER), str(MUSIC_ORDER), MUSIC_ORDER, tuple(s3.MUSIC_ORDERS),
                lambda ctrl, option: _bed(ctrl)._change_music(
                    MUSIC_ORDER(option), order=s3.MUSIC_ORDERS[option]
                ),
                cancel_running=False, card=CARD_AUDIO,
            )

    @property
    def controller_temperature_specs(self) -> tuple[ControllerTemperatureSpec, ...]:
        if not self.model.heat:
            return ()
        return tuple(
            ControllerTemperatureSpec(
                str(HEATING[side]), HEATING[side], _HEAT_MEASURED[side], HEAT_TARGET[side],
                *s3.HEAT_TEMPERATURE,
                lambda ctrl, power, target, side=side: _bed(ctrl).set_heating(side, power, target),
                heating_only=True,
            )
            for side in SIDES
        )

    @property
    def controller_media_player_specs(self) -> tuple[ControllerMediaPlayerSpec, ...]:
        if not self.model.ultra:
            return ()

        def change(*updates: StateUpdate, **fields: int) -> MotorCommandCallable:
            return lambda ctrl: _bed(ctrl)._change_music(*updates, **fields)

        return (
            ControllerMediaPlayerSpec(
                "speaker",
                playing_key=PLAYING,
                play_fn=change(PLAYING(True), play=1),
                pause_fn=change(PLAYING(False), play=0),
                next_fn=change(track=1),
                previous_fn=change(track=0),
                volume_key=VOLUME,
                volume_max=s3.VOLUME.maximum,
                set_volume_fn=lambda ctrl, level: _bed(ctrl)._change_music(
                    VOLUME(level), volume=level
                ),
                source_key=SOURCE,
                sources=tuple(s3.MUSIC_SOURCES),
                select_source_fn=lambda ctrl, source: _bed(ctrl)._change_music(
                    SOURCE(source), source=s3.MUSIC_SOURCES[source]
                ),
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (*super().controller_state_sensor_specs, *self._sensors())

    def _sensors(self) -> Iterator[ControllerStateSensorSpec]:
        remaining = [HEAT_REMAINING[side] for side in SIDES if self.model.heat]
        if self.model.ultra:
            remaining.append(MUSIC_REMAINING)
        for key in remaining:
            yield ControllerStateSensorSpec(
                str(key), str(key), key, "mdi:timer-outline",
                native_unit_of_measurement=UnitOfTime.MINUTES,
                entity_registry_enabled_default=True, entity_category=None,
            )
        for side in SIDES:
            texts = [(keys[side], "mdi:alarm") for keys in ALARM]
            texts.append((SCHEDULE[side], "mdi:bed-clock"))
            if self.model.heat:
                texts.append((HEAT_TIMER[side], "mdi:radiator"))
            for text, icon in texts:
                yield ControllerStateSensorSpec(str(text), str(text), text, icon)
            if self.model.sleep_signs:
                yield sleep_rate_sensor_spec("heart_rate", str(HEART[side]), HEART[side], side)
                yield sleep_rate_sensor_spec(
                    "breathing_rate", str(BREATH[side]), BREATH[side], side
                )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        sensors = [*super().controller_state_binary_sensor_specs]
        if self.model.locks:
            sensors.append(ControllerStateBinarySensorSpec(
                str(_CHILD_LOCK), str(_CHILD_LOCK), _CHILD_LOCK, "mdi:lock",
                entity_registry_enabled_default=True,
            ))
        for side in SIDES if self.model.sleep_signs else ():
            sensors.extend((
                sleep_flag_binary_sensor_spec("bed_presence", str(PRESENCE[side]), PRESENCE[side], side),
                sleep_flag_binary_sensor_spec("snoring", str(SNORING[side]), SNORING[side], side),
                sleep_flag_binary_sensor_spec("body_movement", str(MOVEMENT[side]), MOVEMENT[side], side),
            ))
        return tuple(sensors)


def _preset(name: str, label: str, press: MotorCommandCallable) -> ControllerButtonSpec:
    button = catalog_button(
        f"stareep_mi_{name}", label, press, kind=Kind.PRESET, invalidates_position=True
    )
    assert button is not None
    return button
