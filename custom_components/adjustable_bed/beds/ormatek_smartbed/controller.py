"""OrmatekSmartBed controls over the Okin N-frame wire format."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from contextvars import Context
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from functools import partial
from math import ceil
from typing import TYPE_CHECKING, Final, cast

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.util import dt as dt_util

from ...alarm import ALARM_WRITE_ADMISSION, AlarmCapability, AlarmError, AlarmRequest
from ...card import CARD_MASSAGE, CARD_PRESETS, memory_card
from ...codec import okin_nframe as codec
from ...command_scheduler import copy_context_without_command, note_frame_skipped
from ...const import CONF_PROTOCOL_VARIANT
from ...controller_state import StateKey, StateUpdate
from ...errors import failed, invalid
from ...profiles import ormatek_smartbed as p
from ...profiles.okin_wake import MASSAGE_KEYS
from ...state_keys import MASSAGE_TIMER_MINUTES
from ..base import BedController
from ..builder import BuildContext
from ..catalog_buttons import Kind, catalog_button, save_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
)
from ..okin_wake import (
    FIRMWARE,
    OkinWakeController,
    _Link,
    _pause,
    delay_ticks,
    encode_wake,
    massage_axes,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession

MASSAGE_END: Final = StateKey[datetime | None]("ormatek_smartbed_massage_end")
MASSAGE_ACTIVE: Final = StateKey[bool | None]("ormatek_smartbed_massage_active")
MASSAGE_MODE: Final = StateKey[str | None]("ormatek_smartbed_massage_mode")
MASSAGE_LEVEL: Final = StateKey[str | None]("ormatek_smartbed_massage_level")
WAKE_COUNT: Final = StateKey[int]("ormatek_smartbed_wake_count")
WAKE_SLOTS: Final = StateKey[tuple[int, ...]]("ormatek_smartbed_enabled_slots")
_STANDARD_HOLDS: Final = {
    "preset_flat": "flat",
    "preset_zero_g": "zero_g",
    "preset_tv": "tv",
    "preset_memory_1": "memory_1",
    "preset_memory_2": "memory_2",
    "toggle_light": "light",
}


@dataclass(frozen=True, slots=True)
class Massage:
    duration: int = 10
    mode: str = "head"
    level: int = 1

    def __post_init__(self) -> None:
        if (
            type(self.duration) is not int
            or self.duration not in p.MASSAGE_DURATIONS
            or self.mode not in p.MASSAGE_MODES
            or type(self.level) is not int
            or not 1 <= self.level <= 3
        ):
            raise ValueError("Invalid massage settings")

    def words(self, *, full: bool) -> tuple[int, ...]:
        steps = tuple(MASSAGE_KEYS[key] for key in massage_axes(self.mode))
        if not full:
            return (steps[0], 0, steps[1]) if self.mode == "both" else (0, steps[0])
        actions = (MASSAGE_KEYS["massage_duration"],) * (self.duration // 10)
        actions += tuple(
            word for word in steps for _ in range(1 if self.mode == "wave" else self.level)
        )
        return tuple(word for action in actions for word in (0, action))


@dataclass(frozen=True, slots=True)
class Wake:
    target: datetime
    preset: str
    light: bool
    massage: Massage | None
    requested_time: tuple[int, int]
    enabled: bool = True

    def __post_init__(self) -> None:
        hour, minute = self.requested_time
        if (
            self.target.tzinfo is None
            or type(hour) is not int
            or not 0 <= hour <= 23
            or type(minute) is not int
            or minute not in (0, 15, 30, 45)
            or type(self.light) is not bool
            or type(self.enabled) is not bool
        ):
            raise ValueError("Invalid wake-up settings")

    @classmethod
    def from_alarm(cls, alarm: AlarmRequest) -> Wake:
        return cls(
            wake_occurrence(alarm),
            p.WAKE_PRESETS[alarm.wake_action],
            alarm.light,
            Massage(
                alarm.massage_duration or 10, alarm.massage_zone or "head", alarm.massage_intensity
            )
            if alarm.massage
            else None,
            (alarm.hour, alarm.minute),
        )

    def frames(self, remote: p.Remote, slot: int, ticks: int) -> tuple[bytes, ...]:
        if (
            not 1 <= slot <= p.WAKE_SLOTS
            or self.preset not in (p.WAKE_PRESETS[action] for action in remote.wake_actions)
            or self.light
            and not remote.light
            or self.massage is not None
            and not remote.wake_massage
        ):
            raise AlarmError("ormatek_smartbed_wake_unavailable", "Wake-up effect is unavailable")
        settings = self.massage or Massage()
        return encode_wake(
            slot,
            ticks,
            massage=self.massage is not None,
            duration=settings.duration,
            intensity=settings.level,
            kind=settings.mode,
            light=self.light,
            preset=self.preset,
        )


class OrmatekSmartBedController(OkinWakeController):
    """Only the selected remote's own immediate and scheduled controls."""

    def __init__(self, coordinator: AdjustableBedCoordinator, index: int = 0) -> None:
        super().__init__(coordinator)
        self.remote = p.REMOTES[index]
        self.profile = p.PROFILES[f"ormatek_{index}"]
        self._massage = Massage()
        self._massage_end: datetime | None = None
        self._massage_stop_failed = False
        self._massage_remaining = 0
        self._massage_tick: asyncio.TimerHandle | None = None
        self._wakes: dict[int, Wake] = {}
        self._wake_expiry: asyncio.TimerHandle | None = None
        self._timers: dict[int | str, asyncio.TimerHandle] = {}

    session_changed_message = "OrmatekSmartBed BLE session changed"
    service_changed_optional = True

    def _vendor_roles(self, client: BleakClient) -> dict[str, BleakGATTCharacteristic]:
        return {
            char.uuid.lower(): char
            for service in client.services
            if service.uuid.lower() == codec.SERVICE_UUID
            for char in service.characteristics
        }

    @property
    def retain_live_controller_offline(self) -> bool:
        return True  # Offline alarm preflight needs the latest saved rows.

    @property
    def supports_preset_flat(self) -> bool:
        return self.remote.flat

    @property
    def supports_preset_zero_g(self) -> bool:
        return self.remote.zero_g

    @property
    def supports_preset_tv(self) -> bool:
        return self.remote.tv

    @property
    def supports_preset_anti_snore(self) -> bool:
        return False  # Quiet sleep has its own label.

    @property
    def supports_lights(self) -> bool:
        return self.remote.light

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.remote.light

    @property
    def supports_memory_presets(self) -> bool:
        return self.memory_slot_count > 0

    @property
    def supports_memory_programming(self) -> bool:
        return self.supports_memory_presets

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.memory_slot_count + 1))

    @property
    def supports_massage(self) -> bool:
        return self.remote.massage

    @property
    def auto_enable_massage(self) -> bool:
        return self.remote.massage

    @property
    def supports_massage_toggle_control(self) -> bool:
        return False  # The running state makes this a switch.

    @property
    def supports_massage_off_control(self) -> bool:
        return False

    massage_head_toggle = BedController.massage_head_toggle
    massage_foot_toggle = BedController.massage_foot_toggle

    @property
    def supports_massage_timer(self) -> bool:
        return self.remote.massage

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False  # This is the stopped-state duration picker.

    @property
    def massage_timer_options(self) -> list[int]:
        return list(p.MASSAGE_DURATIONS)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                key,
                key,
                partial(_move, up),
                partial(_move, down),
                lambda c: c.stop_all(),
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec(up, down, press_hold_ms=None, stop_scope="side"),
            )
            for key, up, down in (
                ("back", "head_up", "head_down"),
                ("legs", "feet_up", "feet_down"),
            )
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return (
            *(key for key in self.profile.keys if key.endswith(("_up", "_down"))),
            *self.remote.direct_presets,
            *(("light",) if self.remote.light else ()),
        )

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        control = _STANDARD_HOLDS.get(key)
        return (
            ControllerHoldSpec(control)
            if control is not None and control in self.held_control_options
            else None
        )

    async def _write(
        self,
        link: _Link,
        data: bytes | Callable[[], bytes],
        cancel: asyncio.Event,
        *,
        admit: Callable[[], None] | None = None,
    ) -> bool:
        sent = await super()._write(link, data, cancel, admit=admit)
        if sent and self._link is link and self.remote.flat and data == self._key("flat"):
            self._reset_massage()
        return sent

    async def _press(self, key: str) -> None:
        if key not in self.held_control_options:
            raise invalid("option_unavailable")
        link = self._live()
        try:
            await self.write_command(self._key(key))
        finally:
            await self._release(link)

    async def _preset(self, name: str) -> None:
        await self._press(name)

    async def lights_toggle(self) -> None:
        await self._press("light")

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        if type(memory_num) is not int or not 1 <= memory_num <= self.memory_slot_count:
            raise invalid("option_unavailable")
        await super().program_memory(memory_num)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons: list[ControllerButtonSpec] = []
        for group, label, _, _ in self.remote.extra_controls:
            for direction in ("up", "down"):
                key = f"{group}_{direction}"
                button = catalog_button(
                    f"ormatek_smartbed_{key}",
                    f"{label} {direction}",
                    partial(_move, key),
                    kind=Kind.MOTOR,
                    scheduler_resource="*",
                    hold=ControllerHoldSpec(key),
                    invalidates_position=True,
                )
                if button is not None:
                    buttons.append(button)
        for key, label in (("qs", "Quiet sleep"), ("tilt", "Tilt")):
            if key in self.remote.direct_presets:
                buttons.append(
                    ControllerButtonSpec(
                        f"ormatek_smartbed_{key}",
                        label,
                        partial(_press, key),
                        translation_key=f"ormatek_smartbed_{key}",
                        scheduler_resource="*",
                        hold=ControllerHoldSpec(key),
                        invalidates_position=True,
                        card=CARD_PRESETS,
                    )
                )
        for slot in range(1, self.memory_slot_count + 1):
            buttons.append(
                replace(
                    save_button(
                        f"program_memory_{slot}",
                        f"Save memory {slot}",
                        partial(_save_memory, slot),
                        requires_confirmation=True,
                        enforce_confirmation=True,
                        scheduler_resource="*",
                    ),
                    card=memory_card(slot, save=True),
                )
            )
        if self.remote.massage:
            buttons.append(
                ControllerButtonSpec(
                    "ormatek_smartbed_step_intensity",
                    "Step massage intensity",
                    lambda c: _ormatek(c).step_massage(),
                    translation_key="ormatek_smartbed_step_intensity",
                    scheduler_resource="*",
                    card=CARD_MASSAGE,
                )
            )
        return tuple(buttons)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if not self.remote.massage:
            return ()
        return (
            ControllerSelectSpec(
                MASSAGE_MODE,
                MASSAGE_MODE,
                MASSAGE_MODE,
                p.MASSAGE_MODES,
                lambda c, value: _ormatek(c).set_massage_mode(value),
                card=CARD_MASSAGE,
            ),
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        if not self.remote.massage:
            return ()
        return (
            ControllerSwitchSpec(
                MASSAGE_ACTIVE,
                MASSAGE_ACTIVE,
                lambda c, on: _ormatek(c).set_massage(on),
                state_key=MASSAGE_ACTIVE,
                assumed_state=True,
                card=CARD_MASSAGE,
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        specs = [
            ControllerStateSensorSpec(
                "ormatek_smartbed_firmware", "apex_firmware", FIRMWARE, "mdi:chip"
            ),
            ControllerStateSensorSpec(
                WAKE_COUNT,
                WAKE_COUNT,
                WAKE_COUNT,
                "mdi:alarm",
                entity_registry_enabled_default=True,
                entity_category=None,
                attribute_keys=(WAKE_SLOTS,),
            ),
        ]
        if self.remote.wake_massage:
            specs.append(
                ControllerStateSensorSpec(
                    MASSAGE_END,
                    MASSAGE_END,
                    MASSAGE_END,
                    "mdi:timer",
                    entity_registry_enabled_default=True,
                    entity_category=None,
                    device_class=SensorDeviceClass.TIMESTAMP,
                    card=CARD_MASSAGE,
                )
            )
        if self.remote.massage:
            specs.append(
                ControllerStateSensorSpec(
                    MASSAGE_LEVEL,
                    MASSAGE_LEVEL,
                    MASSAGE_LEVEL,
                    "mdi:signal",
                    entity_registry_enabled_default=True,
                    entity_category=None,
                    card=CARD_MASSAGE,
                )
            )
        return tuple(specs)

    async def set_massage_timer(self, minutes: int) -> None:
        self._validate_massage_picker()
        if minutes not in p.MASSAGE_DURATIONS:
            raise invalid("option_unavailable")
        self._massage = replace(self._massage, duration=minutes)
        self._publish()

    async def set_massage_mode(self, mode: str) -> None:
        self._validate_massage_picker()
        if mode not in p.MASSAGE_MODES:
            raise invalid("option_unavailable")
        self._massage = replace(self._massage, mode=mode, level=3 if mode == "wave" else 1)
        self._publish()

    def _validate_massage_picker(self) -> None:
        if not self.remote.massage or self._massage_end is not None:
            raise invalid("option_unavailable")

    async def set_massage(self, active: bool) -> None:
        if not self.remote.massage:
            raise invalid("option_unavailable")
        if active and self._massage_end is None:
            await self._run_massage(
                self._massage,
                dt_util.utcnow() + timedelta(minutes=self._massage.duration),
                self._massage.duration * 60,
            )
        elif not active:
            await self.massage_off()

    async def massage_toggle(self) -> None:
        await self.set_massage(not self._massage_stop_failed and self._massage_end is None)

    async def massage_off(self) -> None:
        if not self.remote.massage:
            raise invalid("option_unavailable")
        await self._stop_massage(self._live())

    async def step_massage(self) -> None:
        if not self.remote.massage:
            raise invalid("option_unavailable")
        settings, end = self._massage, self._massage_end
        if settings.mode == "wave" and end is None:
            return
        level = settings.level + (-1 if settings.mode == "wave" else 1)
        if not 1 <= level <= 3:
            await self.massage_off()
        elif end is None:
            self._massage = replace(settings, level=level)
            self._publish()
        elif self._massage_remaining == 0 or end <= dt_util.utcnow():
            # A failed stop retains the end time, and disconnect pauses the tick counter.
            raise invalid("option_unavailable")
        else:
            await self._run_massage(replace(settings, level=level), end, self._massage_remaining)

    async def _run_massage(self, settings: Massage, end: datetime, remaining: int) -> None:
        link, cancel = self._live(), self._coordinator.cancel_command
        clock = asyncio.get_running_loop().time
        first_tick = clock() + 1
        # Keep an existing expiry until the new sequence or its cleanup succeeds.
        full = remaining % 600 == 0
        words = settings.words(full=full)
        complete = False
        try:
            complete = (
                await self._paced_write(
                    link,
                    tuple(codec.frame(word) for word in words),
                    cancel,
                    p.MASSAGE_INTERVAL,
                    trail=full and settings.mode != "wave",
                )
                and not cancel.is_set()
            )
            if complete:
                self._massage_stop_failed = False
                self._start_countdown(
                    link, settings, end, remaining, max(0.0, first_tick - clock())
                )
        finally:
            if not complete and self._link is link:
                await self._stop_massage(link)

    async def _stop_massage(self, link: _Link) -> None:
        try:
            await self._massage_stop(link)
        except Exception, asyncio.CancelledError:
            if self._link is link:
                self._massage_stop_failed = True
                self._publish()
            raise
        if self._link is link:
            self._reset_massage()

    def _reset_massage(self) -> None:
        self._cancel_massage_countdown()
        self._massage_stop_failed = False
        self._massage = Massage()
        self._massage_end = None
        self._massage_remaining = 0
        self._publish()

    def _cancel_massage_countdown(self) -> None:
        if self._massage_tick is not None:
            self._massage_tick.cancel()
            self._massage_tick = None
        self._cancel_timer("massage")

    def _start_countdown(
        self,
        link: _Link,
        settings: Massage,
        end: datetime,
        remaining: int,
        first_delay: float = 1,
    ) -> None:
        self._cancel_massage_countdown()
        self._massage, self._massage_end, self._massage_remaining = settings, end, remaining
        loop = asyncio.get_running_loop()

        def tick() -> None:
            if self._link is not link:
                return
            if self._massage_remaining:
                self._massage_remaining -= 1
                self._massage_tick = loop.call_later(1, tick)
            else:
                # The first tick displaying zero is followed by a separate off tick.
                self._massage_tick = None
                self._arm("massage", dt_util.utcnow(), link, self._stop_massage)

        self._massage_tick = loop.call_later(first_delay, tick)
        self._publish()

    def _resume_countdown(self, link: _Link, settings: Massage, end: datetime) -> None:
        remaining = ceil((end - dt_util.utcnow()).total_seconds())
        if remaining > 0:
            self._start_countdown(link, settings, end, remaining)
        elif self._massage_stop_failed:
            self._publish()
        else:
            self._reset_massage()

    @property
    def alarm_capability(self) -> AlarmCapability:
        remote = self.remote
        return AlarmCapability(
            wake_actions=remote.wake_actions,
            slots=p.WAKE_SLOTS,
            light=remote.light,
            massage=remote.wake_massage,
            massage_intensities=3 if remote.wake_massage else 0,
            # Wave sends one pulse at every level. The editor saves the level
            # for the first live intensity step after the wake-up handoff.
            massage_zone_default_intensities=(("wave", 3),) if remote.wake_massage else (),
            massage_durations=p.MASSAGE_DURATIONS if remote.wake_massage else (),
            massage_zones=p.MASSAGE_MODES if remote.wake_massage else (),
            confirm_actions=frozenset(remote.wake_actions) & {"memory_1", "memory_2"},
            cancel_running=True,
            resource="*",
        )

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if type(alarm.slot) is not int or not 1 <= alarm.slot <= p.WAKE_SLOTS:
            raise AlarmError("ormatek_smartbed_wake_unavailable", "Invalid wake-up slot")
        if alarm.enabled:
            if alarm.minute not in (0, 15, 30, 45):
                raise AlarmError(
                    "ormatek_smartbed_wake_time", "Choose a quarter-hour in the next 24 hours"
                )
            self._validate_wake(alarm.slot, Wake.from_alarm(alarm))

    def _validate_wake(
        self, slot: int, wake: Wake, now: datetime | None = None
    ) -> tuple[bytes, ...]:
        now = now or dt_util.now()
        seconds = wake.target.timestamp() - now.timestamp()
        if seconds < 0:
            raise AlarmError("ormatek_smartbed_wake_passed", "The selected wake-up time has passed")
        if seconds > 86400:
            raise AlarmError(
                "ormatek_smartbed_wake_time", "Choose a quarter-hour in the next 24 hours"
            )
        return wake.frames(self.remote, slot, delay_ticks(wake.target, now))

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        if alarm.enabled:
            await self._program_wake(alarm.slot, Wake.from_alarm(alarm))
        else:
            await self.change_wake(alarm.slot, "disable")

    def validate_wake_change(self, slot: int, operation: str, *, confirmed: bool = False) -> None:
        if type(slot) is not int or not 1 <= slot <= p.WAKE_SLOTS:
            raise invalid("ormatek_smartbed_wake_unavailable")
        if operation == "enable":
            wake = self._wakes.get(slot)
            if wake is None:
                raise invalid("ormatek_smartbed_wake_unavailable")
            if not confirmed and any(
                wake.preset == p.WAKE_PRESETS[action]
                for action in self.alarm_capability.confirm_actions
            ):
                raise invalid("confirmation_required", action="wake the bed at its saved position")
        elif operation == "delete":
            if not confirmed:
                raise invalid("confirmation_required", action="delete the stored alarm")
        elif operation != "disable":
            raise invalid("option_unavailable")

    async def change_wake(self, slot: int, operation: str, *, confirmed: bool = False) -> None:
        self.validate_wake_change(slot, operation, confirmed=confirmed)
        wake = self._wakes.get(slot)
        if operation == "enable":
            assert wake is not None
            time = AlarmRequest(
                enabled=True,
                hour=wake.requested_time[0],
                minute=wake.requested_time[1],
                reference_time=dt_util.now(),
            )
            await self._program_wake(
                slot, replace(wake, target=wake_occurrence(time), enabled=True)
            )
            return
        link, cancel = self._live(), self._coordinator.cancel_command
        frame = codec.schedule_step(slot, 0, 0, 0, 0)
        if await self._write(link, frame, cancel, admit=ALARM_WRITE_ADMISSION.get()):
            self._cancel_timer(slot)
            if operation == "delete":
                self._wakes.pop(slot, None)
            elif wake is not None:
                self._wakes[slot] = replace(wake, enabled=False)
            self._publish()
            await _pause(p.WAKE_INTERVAL, cancel)

    async def _program_wake(self, slot: int, wake: Wake) -> None:
        self._validate_wake(slot, wake)
        link, cancel = self._live(), self._coordinator.cancel_command
        try:
            await self._replace_wake(link, slot, wake, cancel)
        except asyncio.CancelledError as error:
            # The scheduler can cancel the task during a write or signal the
            # event between frames. Either way the service did not finish.
            if not cancel.is_set():
                raise
            raise failed("ormatek_smartbed_wake_interrupted") from error

    async def _replace_wake(
        self, link: _Link, slot: int, wake: Wake, cancel: asyncio.Event
    ) -> None:
        admit = ALARM_WRITE_ADMISSION.get()
        previous = self._wakes.get(slot)
        cleared: Wake | None = None
        if previous is not None and previous.enabled:
            clock = asyncio.get_running_loop().time
            next_write = 0.0

            def admit_edit() -> None:
                nonlocal next_write
                if admit is not None:
                    admit()
                # Allow a full delay tick beyond the mandatory inter-frame pause.
                if wake.target.timestamp() - dt_util.now().timestamp() < 1 + p.WAKE_INTERVAL:
                    raise AlarmError(
                        "ormatek_smartbed_wake_passed", "The wake-up time is too close to edit"
                    )
                next_write = clock() + p.WAKE_INTERVAL

            if not await self._write(
                link, codec.schedule_step(slot, 0, 0, 0, 0), cancel, admit=admit_edit
            ):
                raise asyncio.CancelledError
            cleared = previous
            self._cancel_timer(slot)
            self._wakes[slot] = replace(previous, enabled=False)
            self._publish()
            if await _pause(max(0.0, next_write - clock()), cancel):
                raise asyncio.CancelledError

        try:
            await self._send_wake_program(link, slot, wake, cancel, admit)
        except AlarmError as error:
            # A long GATT acknowledgement can consume the whole edit window.
            # Restore the old future program without retargeting either schedule.
            if (
                error.translation_key == "ormatek_smartbed_wake_passed"
                and cleared is not None
                and cleared.target.timestamp() > dt_util.now().timestamp()
                and self._link is link
                and not cancel.is_set()
            ):
                try:
                    await self._send_wake_program(link, slot, cleared, cancel, admit)
                except Exception as recovery_error:
                    raise error from recovery_error
            raise

    async def _send_wake_program(
        self,
        link: _Link,
        slot: int,
        wake: Wake,
        cancel: asyncio.Event,
        admit: Callable[[], None] | None,
    ) -> None:
        frames = self._validate_wake(slot, wake)
        complete = False
        sampled: datetime | None = None
        ticks = 0

        def first_frame() -> bytes:
            nonlocal sampled, ticks
            if admit is not None:
                admit()
            # Take the delay sample while the captured link owns the write lock.
            now = dt_util.now()
            first = self._validate_wake(slot, wake, now)[0]
            ticks = int.from_bytes(first[4:8], "big")
            sampled = now.astimezone(UTC)
            return first

        try:
            complete = (
                await self._paced_write(
                    link,
                    (first_frame, *frames[1:]),
                    cancel,
                    p.WAKE_INTERVAL,
                    trail=True,
                )
                and not cancel.is_set()
            )
            if complete:
                self._wakes[slot] = wake
                self._publish()
                if wake.massage is not None and sampled is not None:
                    # The app starts its callback delay after the massage prefix.
                    offset = (1 + len(wake.massage.words(full=True))) * p.WAKE_INTERVAL
                    self._arm_wake(
                        slot, wake, link, sampled + timedelta(seconds=ticks / 10 + offset)
                    )
        finally:
            if sampled is not None and not complete and self._link is link:
                await self._write(link, codec.schedule_step(slot, 0, 0, 0, 0), asyncio.Event())
        if not complete:
            raise asyncio.CancelledError

    def _arm_wake(self, slot: int, wake: Wake, link: _Link, due: datetime) -> None:
        def current() -> bool:
            return (
                self._timers.get(slot) is timer
                and self._wakes.get(slot) is wake
                and wake.enabled
                and self._link is link
                and self.client is link.client
                and link.client.is_connected
            )

        async def handoff(session: _Link) -> None:
            if not current():
                return
            settings = wake.massage
            assert settings is not None
            await self._stop_massage(session)
            if current():
                end = wake.target.astimezone(UTC) + timedelta(minutes=settings.duration)
                self._resume_countdown(session, settings, end)

        timer = self._arm(slot, due, link, handoff)

    async def _paced_write(
        self,
        link: _Link,
        frames: tuple[bytes | Callable[[], bytes], ...],
        cancel: asyncio.Event,
        interval: float,
        *,
        trail: bool,
    ) -> bool:
        clock = asyncio.get_running_loop().time
        next_write = 0.0

        def note_submission() -> None:
            nonlocal next_write
            next_write = clock() + interval

        for index, frame in enumerate(frames):
            if index and await _pause(max(0.0, next_write - clock()), cancel):
                note_frame_skipped()
                return False
            if not await self._write(link, frame, cancel, admit=note_submission):
                return False
        return not trail or not await _pause(max(0.0, next_write - clock()), cancel)

    def _arm(
        self,
        key: int | str,
        target: datetime,
        link: _Link,
        effect: Callable[[_Link], Awaitable[None]],
    ) -> asyncio.TimerHandle:
        self._cancel_timer(key)
        timer: asyncio.TimerHandle

        def current() -> bool:
            return self._timers.get(key) is timer and self._link is link

        async def apply(controller: BedController) -> None:
            if current() and controller is self:
                await effect(link)

        async def due() -> None:
            try:
                if current():
                    await self._coordinator.async_execute_controller_query(
                        apply, run_if=current, preemptible=False, preserve_idle_deadline=True
                    )
            except ConnectionError:
                if current():
                    raise
            finally:
                if current():
                    self._cancel_timer(key)

        def fire() -> None:
            if current():
                copy_context_without_command().run(self._coordinator.hass.async_create_task, due())

        seconds = max(0.0, target.timestamp() - dt_util.utcnow().timestamp())
        timer = asyncio.get_running_loop().call_later(seconds, fire)
        self._timers[key] = timer
        return timer

    def _cancel_timer(self, key: int | str) -> None:
        if (timer := self._timers.pop(key, None)) is not None:
            timer.cancel()

    async def async_on_connect(self, session: ControllerSession) -> None:
        await super().async_on_connect(session)
        end = self._massage_end
        if end is not None:
            self._resume_countdown(self._live(), self._massage, end)
        else:
            self._publish()

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._cancel_massage_countdown()
        for key in tuple(self._timers):
            self._cancel_timer(key)
        # Clear session timers. Saved wake rows are never re-armed on reconnect.

    @property
    def persisted_app_state_key(self) -> str:
        return self.profile.key

    @property
    def persisted_app_state(self) -> Mapping[str, object]:
        return {
            "massage": asdict(self._massage),
            "massage_end": self._massage_end.isoformat() if self._massage_end else None,
            "massage_stop_failed": self._massage_stop_failed,
            "wakes": {
                str(slot): {**asdict(wake), "target": wake.target.isoformat()}
                for slot, wake in self._wakes.items()
            },
        }

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        settings = state.get("massage", {})
        wakes = state.get("wakes", {})
        if not isinstance(settings, dict) or not isinstance(wakes, dict):
            raise ValueError("Invalid saved OrmatekSmartBed settings")
        massage = Massage(**settings)
        stop_failed = state.get("massage_stop_failed", False)
        if not isinstance(stop_failed, bool):
            raise ValueError("Invalid saved massage stop state")
        raw_end = state.get("massage_end")
        if raw_end is not None and not isinstance(raw_end, str):
            raise ValueError("Invalid saved massage end time")
        end = datetime.fromisoformat(raw_end) if raw_end is not None else None
        if end is not None and end.tzinfo is None:
            raise ValueError("Invalid saved massage end time")
        restored: dict[int, Wake] = {}
        for key, record in wakes.items():
            if (
                not isinstance(key, str)
                or not key.isascii()
                or not key.isdecimal()
                or not isinstance(record, dict)
            ):
                raise ValueError("Invalid saved wake-up")
            saved = record.copy()
            target = datetime.fromisoformat(saved.pop("target", ""))
            options = saved.pop("massage", None)
            requested_time = saved.pop("requested_time", (target.hour, target.minute))
            wake = Wake(
                target,
                requested_time=tuple(requested_time),
                massage=Massage(**options) if options else None,
                **saved,
            )
            try:
                wake.frames(self.remote, int(key), 0)
            except AlarmError:
                raise ValueError("Invalid saved wake-up") from None
            restored[int(key)] = wake
        self._massage, self._massage_end, self._wakes = massage, end, restored
        self._massage_stop_failed = stop_failed
        self._publish()

    def on_app_state_replaced(self) -> None:
        self._cancel_wake_expiry()
        self._cancel_massage_countdown()
        for key in tuple(self._timers):
            self._cancel_timer(key)

    def _cancel_wake_expiry(self) -> None:
        if self._wake_expiry is not None:
            self._wake_expiry.cancel()
            self._wake_expiry = None

    def _wake_updates(self) -> tuple[StateUpdate, StateUpdate]:
        # Expiry only changes the display. A massage handoff can still be due
        # after the target, and re-enabling needs the saved wall time.
        self._cancel_wake_expiry()
        now = dt_util.utcnow().timestamp()
        enabled = tuple(
            sorted(
                slot
                for slot, wake in self._wakes.items()
                if wake.enabled and wake.target.timestamp() > now
            )
        )
        if enabled:
            first = min(self._wakes[slot].target.timestamp() for slot in enabled)
            self._wake_expiry = asyncio.get_running_loop().call_later(
                first - now, self._expire_wakes, context=Context()
            )
        return WAKE_COUNT(len(enabled)), WAKE_SLOTS(enabled)

    def _expire_wakes(self) -> None:
        self.forward_controller_state_updates(*self._wake_updates())

    def _publish(self) -> None:
        self.forward_controller_state_updates(
            MASSAGE_MODE(self._massage.mode),
            MASSAGE_LEVEL(str(self._massage.level)),
            MASSAGE_TIMER_MINUTES(self._massage.duration),
            MASSAGE_END(self._massage_end),
            MASSAGE_ACTIVE(None if self._massage_stop_failed else self._massage_end is not None),
            *self._wake_updates(),
        )


def wake_occurrence(alarm: AlarmRequest) -> datetime:
    """Reproduce Dart's local wall-clock normalization at a zone transition."""
    reference = alarm.reference_time
    zone = reference.tzinfo
    if zone is None:
        raise AlarmError("ormatek_smartbed_wake_time", "Choose a wake-up time with a time zone")

    def resolve(wall: datetime) -> datetime:
        def offset(instant: datetime) -> timedelta:
            return instant.astimezone(zone).utcoffset() or timedelta()

        first = offset(wall)
        second = offset(wall - first)
        if first and second != first:
            chosen = min(second, offset(wall - second))
        else:
            earlier = offset(wall - first - timedelta(hours=2))
            chosen = (
                earlier
                if earlier > first
                and (earlier == first + timedelta(hours=2) or offset(wall - earlier) == earlier)
                else first
            )
        return (wall - chosen).astimezone(zone)

    wall = reference.replace(
        hour=alarm.hour, minute=alarm.minute, second=0, microsecond=0, tzinfo=UTC
    )
    today = resolve(wall)
    # Keep Dart's spring gap normalization, then consider both occurrences
    # of a repeated local time before advancing to the next day.
    for fold in (0, 1):
        candidate = today.replace(fold=fold)
        if candidate.timestamp() >= reference.timestamp():
            return candidate
    return resolve(wall + timedelta(days=1))


def _ormatek(controller: BedController) -> OrmatekSmartBedController:
    return cast(OrmatekSmartBedController, controller)


async def _move(key: str, controller: BedController) -> None:
    await _ormatek(controller).move(key)


async def _press(key: str, controller: BedController) -> None:
    await _ormatek(controller)._press(key)


async def _save_memory(slot: int, controller: BedController) -> None:
    await controller.program_memory_confirmed(slot)


async def build_controller(ctx: BuildContext) -> BedController:
    variant = ctx.data.get(CONF_PROTOCOL_VARIANT) if ctx.variant in (None, "auto") else ctx.variant
    return OrmatekSmartBedController(
        ctx.coordinator, p.resolve(variant, ctx.data.get(p.REMOTE_CODE, ""))
    )
