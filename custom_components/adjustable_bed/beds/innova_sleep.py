"""INNOVA Sleep System: held keys with a running counter, one alarm and a clock."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any, Final

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ..alarm import WEEKDAYS, AlarmCapability, AlarmRequest
from ..app_session import app_session
from ..codec import innova_sleep as codec
from ..command_scheduler import note_frame_skipped
from ..const import BED_TYPE_INNOVA_SLEEP, CONF_PRODUCT_TYPE
from ..errors import BedNotConnectedError, invalid
from ..execution import HOLD_CEILING_MS, ExecutionCapabilities
from ..profiles import innova_sleep as app
from ..state_keys import ALARM_WAKE_ACTION, ALARM_WEEKDAYS, StateKey
from .base import BedController, require_controller
from .catalog_buttons import Kind, catalog_button, massage_button, save_button, unique_buttons
from .entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
)
from .okin_uart import Link, OkinUartController, _wait

if TYPE_CHECKING:
    from bleak import BleakClient, BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext
    from .lifecycle import ControllerSession

ALARM_TIME: Final = StateKey[str | None]("innova_sleep_alarm_time")
ALARM_MASSAGE: Final = StateKey[tuple[str, ...]]("alarm_massage_zones")
_ZONES: Final = {
    "head": codec.MASSAGE_HEAD,
    "feet": codec.MASSAGE_FOOT,
    "both": codec.MASSAGE_HEAD | codec.MASSAGE_FOOT,
}
_WRITE_TIMEOUT_S: Final = 1.0
# Standard buttons that are not named after their control.
_BUTTON_CONTROLS: Final = {"toggle_light": "light", "massage_all_off": "massage_off"}


@dataclass(slots=True)
class _Counter:
    """The app keeps one counter for as long as it runs, across connections."""

    value: int = 0

    def take(self) -> int:
        value = self.value
        self.value = (value + 1) & 0xFF
        return value


async def _press(controller: BedController, control: str) -> None:
    await require_controller(controller, InnovaSleepController).press(control)


async def _time_motor(controller: BedController, up: bool, ms: int, axis: str) -> None:
    await controller.hold_control(f"{axis}_{'up' if up else 'down'}", ms)


class InnovaSleepController(OkinUartController):
    """Hold the selected bed type's keys. A two-byte command is a key's opcode."""

    gatt_error_key = "innova_sleep_receiver"
    refresh_ms = app.REFRESH_MS
    release_ms = app.RELEASE_MS
    release_from_hold_end = True
    settle_writes = require_movement_write = True
    respect_lease_deadline = pace_from_submission = True
    write_timeout = _WRITE_TIMEOUT_S

    def __init__(self, coordinator: AdjustableBedCoordinator, bed: app.BedType) -> None:
        super().__init__(coordinator)
        self.bed = bed
        self._controls = bed.controls()
        self._stops: int = 2
        self._counter = app_session(
            coordinator.hass, coordinator.address, BED_TYPE_INNOVA_SLEEP, _Counter
        )

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.WRITE

    def _gatt_roles(
        self, client: BleakClient
    ) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic] | None:
        service = client.services.get_service(codec.SERVICE)
        if service is None:
            return None
        write = service.get_characteristic(codec.WRITE)
        notify = service.get_characteristic(codec.NOTIFY)
        if (
            write is None
            or not {"write", "write-without-response"}.intersection(write.properties)
            or notify is None
            or not {"notify", "indicate"}.intersection(notify.properties)
        ):
            return None
        # The app leaves the write type to Android, which prefers no response.
        self._write_with_response = "write-without-response" not in write.properties
        return write, notify

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()
        await self._write(self._live(), codec.ALARM_QUERY, asyncio.Event(), track=False)

    # Keys

    async def _write(self, link: Link, frame: bytes, cancel: asyncio.Event, **options: Any) -> bool:
        if len(frame) == 2:
            frame = codec.key(int.from_bytes(frame, "big"), self._counter.take())
        return await super()._write(link, frame, cancel, **options)

    async def _stop_link(
        self, link: Link, *, track: bool, on_submit: Callable[[], None] | None = None,
        stop_at: float | None = None,
    ) -> None:
        """Send the released key's STOP frames at both of the app's release times."""
        loop = asyncio.get_running_loop()
        first = loop.time() if stop_at is None else stop_at
        # An explicit Stop does not know which key it ends, so it sends the longer release.
        copies = 2 if track else self._stops
        delivered, error = False, None
        for when in (first, first + app.STOP_REPEAT_MS / 1000):
            await asyncio.sleep(max(0, when - loop.time()))
            for _ in range(copies):
                self._live(link)
                try:
                    await self._write(
                        link, codec.STOP.to_bytes(2, "big"), asyncio.Event(),
                        track=track, on_submit=on_submit,
                    )
                except (BleakError, ConnectionError, TimeoutError) as err:
                    error = err  # The remaining frames carry the same STOP.
                else:
                    delivered = True
        if error is not None and not delivered:
            raise error
        if self._pending_stop is link:
            self._pending_stop = None

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(self._controls)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self._controls:
            raise self.not_supported(control.replace("_", " "))
        if type(duration_ms) is not int or not 0 < duration_ms <= HOLD_CEILING_MS:
            raise invalid("hold_lease_duration", min=1, max=HOLD_CEILING_MS)

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        key = self._controls[control]
        await self._clear_pending()
        self._stops = key.stops
        await self._held(key.opcode.to_bytes(2, "big"), duration_ms)

    async def _clear_pending(self) -> None:
        """Release a key whose STOP frames were all lost, before the next one is timed."""
        if self._pending_stop is not None and not self._coordinator.cancel_command.is_set():
            await self._stop_link(self._live(self._pending_stop), track=False)

    async def press(self, control: str) -> None:
        """Hold a control for as long as one Home Assistant press asks."""
        if control.rpartition("_")[0] in self.bed.motors:
            count, _ = self.motor_pulse_settings()
            duration = min(count * app.REFRESH_MS, HOLD_CEILING_MS)
        elif control == "flat" or control.startswith("memory_"):
            duration = app.PRESET_PRESS_MS
        else:
            duration = app.TAP_MS
        await self.hold_control(control, duration)

    def _tap_hold(self, control: str) -> ControllerHoldSpec:
        return ControllerHoldSpec(control, app.TAP_MS, tap_before_hold=True)

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        control = _BUTTON_CONTROLS.get(key, key.removeprefix("preset_"))
        if control not in self._controls:
            return None
        if key.startswith("preset_"):
            return ControllerHoldSpec(control)
        return self._tap_hold(control)

    # Motors

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                axis, axis,
                partial(_press, control=f"{axis}_up"),
                partial(_press, control=f"{axis}_down"),
                lambda ctrl: ctrl.stop_all(),
                hold=ControllerMotorHoldSpec(
                    f"{axis}_up", f"{axis}_down", stop_scope="side", press_hold_ms=None,
                ),
                timed_move_fn=partial(_time_motor, axis=axis),
            )
            for axis in self.bed.motors
        )

    async def move_back_up(self) -> None:
        await self.press("back_up")

    async def move_back_down(self) -> None:
        await self.press("back_down")

    async def move_feet_up(self) -> None:
        await self.press("feet_up")

    async def move_feet_down(self) -> None:
        await self.press("feet_down")

    move_head_up = move_back_up
    move_head_down = move_back_down
    move_legs_up = move_feet_up
    move_legs_down = move_feet_down
    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = OkinUartController.stop_all

    # Presets

    async def preset_flat(self) -> None:
        await self.press("flat")

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return len(self.bed.memories)

    async def preset_memory(self, memory_num: int) -> None:
        await self.press(f"memory_{memory_num}")

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.memory_slot_count + 1))

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        """Hold settings, then settings with the memory key, and release both at once.

        A recall is never sent, so an interrupted save cannot move the bed.
        """
        if not 1 <= memory_num <= self.memory_slot_count:
            raise self.not_supported(f"memory {memory_num}")
        await self._clear_pending()
        self._stops = 1
        await self._held(
            self.bed.memories[memory_num - 1].save.to_bytes(2, "big"),
            # The frame count ends a save. On a slow link the settings frames may take up to
            # their write timeout, and the save key still gets its full time after them.
            round(app.SETTINGS_FRAMES * _WRITE_TIMEOUT_S * 1000) + app.SAVE_FRAMES * app.REFRESH_MS,
            lead=(app.SETTINGS.to_bytes(2, "big"),) * app.SETTINGS_FRAMES,
            max_writes=app.SETTINGS_FRAMES + app.SAVE_FRAMES,
        )

    # Massage and light

    @property
    def supports_massage(self) -> bool:
        return True

    auto_enable_massage = supports_massage

    @property
    def supports_head_massage_intensity_step_control(self) -> bool:
        return "head" in self.bed.massage_zones

    supports_foot_massage_intensity_step_control = supports_head_massage_intensity_step_control

    async def massage_head_up(self) -> None:
        await self.press("massage_head_up")

    async def massage_head_down(self) -> None:
        await self.press("massage_head_down")

    async def massage_foot_up(self) -> None:
        await self.press("massage_foot_up")

    async def massage_foot_down(self) -> None:
        await self.press("massage_foot_down")

    async def massage_off(self) -> None:
        await self.press("massage_off")

    @property
    def supports_lights(self) -> bool:
        return True

    async def lights_toggle(self) -> None:
        await self.press("light")

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        def save(slot: int) -> ControllerButtonSpec:
            return save_button(
                f"program_memory_{slot}", f"Save memory {slot}",
                lambda ctrl: ctrl.program_memory(slot),
                confirmed_press_fn=lambda ctrl: ctrl.program_memory_confirmed(slot),
                requires_confirmation=True, enforce_confirmation=True, combine_sides=False,
            )

        def massage(control: str, label: str) -> ControllerButtonSpec:
            return massage_button(
                control, label, partial(_press, control=control), hold=self._tap_hold(control)
            )

        zones = () if self.supports_head_massage_intensity_step_control else self.bed.massage_zones
        return unique_buttons((
            *(save(slot) for slot in sorted(self.memory_slots_programmed_by_presets)),
            *(
                massage(f"massage_{zone}_{way}", f"{verb} {zone} massage")
                for zone in zones
                for way, verb in (("up", "Increase"), ("down", "Decrease"))
            ),
            massage("massage_wave", "Massage wave"),
            *(
                catalog_button(
                    name, label, partial(_press, control=name),
                    kind=Kind.EXTRA, hold=self._tap_hold(name), invalidates_position=True,
                )
                for name, (label, _) in self.bed.extras.items()
            ),
        ))

    # Alarm and clock

    def _new_notification_receiver(self) -> Callable[[bytes], None]:
        return self._receive_alarm

    def _receive_alarm(self, data: bytes) -> None:
        if (state := codec.parse_alarm(data)) is None:
            return
        shown = state.enabled and state.hour < 24 and state.minute < 60
        slots = {memory.alarm: slot for slot, memory in enumerate(self.bed.memories, 1)}
        slot = slots.get(state.action & 0x0F)
        self.forward_controller_state_updates(
            ALARM_TIME(f"{state.hour:02}:{state.minute:02}" if shown else None),
            # A one-time alarm stores the day it goes off, but repeats on none.
            ALARM_WEEKDAYS(tuple(
                day for index, day in enumerate(WEEKDAYS)
                if state.repeat & codec.WEEKLY and state.repeat >> (index + 1) % 7 & 1
            )),
            ALARM_WAKE_ACTION(f"memory_{slot}" if shown and slot else None),
            ALARM_MASSAGE(tuple(
                zone for zone in ("head", "feet") if shown and state.action & _ZONES[zone]
            )),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec(
                "innova_sleep_alarm_time", "innova_sleep_alarm_time", ALARM_TIME, "mdi:alarm",
                attribute_keys=(ALARM_WEEKDAYS, ALARM_WAKE_ACTION, ALARM_MASSAGE),
                entity_registry_enabled_default=True, entity_category=None,
            ),
        )

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        await self.write_command(codec.clock(dt_util.now()))

    @property
    def alarm_capability(self) -> AlarmCapability:
        slots = tuple(f"memory_{slot}" for slot in range(1, self.memory_slot_count + 1))
        return AlarmCapability(
            wake_actions=("none", *slots), confirm_actions=frozenset(slots), weekdays=True,
            massage=True, massage_zones=tuple(_ZONES), default_massage_zone=False,
        )

    def _alarm_action(self, alarm: AlarmRequest) -> int:
        action = 0
        if alarm.wake_action != "none":
            slot = int(alarm.wake_action.removeprefix("memory_"))
            action = self.bed.memories[slot - 1].alarm
        if alarm.massage or alarm.massage_zone is not None:
            action |= _ZONES[alarm.massage_zone or "both"]
        return action

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if alarm.enabled and not self._alarm_action(alarm):
            raise invalid("alarm_wake_action_required", device_name=self._coordinator.name)

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        """Set the clock, then the alarm, and read the alarm back, as the app's page does."""
        self.validate_alarm(alarm)
        frame = codec.ALARM_OFF
        if alarm.enabled:
            repeat = codec.day_bit(alarm.occurrence())
            if alarm.weekdays:
                repeat = codec.WEEKLY | sum(1 << (day + 1) % 7 for day in alarm.weekdays)
            frame = codec.alarm(alarm.hour, alarm.minute, repeat, self._alarm_action(alarm))
        link, cancel = self._live(), self._coordinator.cancel_command
        await self._write(link, codec.clock(dt_util.now()), cancel, track=False)
        if await _wait(cancel, app.ALARM_STEP_MS / 1000):
            note_frame_skipped()
            return
        await self._write(link, frame, cancel)
        if not await _wait(cancel, app.ALARM_STEP_MS / 1000):
            await self._write(link, codec.ALARM_QUERY, cancel, track=False)


async def build_controller(ctx: BuildContext) -> InnovaSleepController:
    bed = app.BED_TYPES.get(str(ctx.data.get(CONF_PRODUCT_TYPE)))
    if bed is None:
        raise BedNotConnectedError("innova_sleep_bed_type")
    return InnovaSleepController(ctx.coordinator, bed)
