"""MotoSleep, Power Bob, and MOTO adjustable-bed controller."""

from __future__ import annotations

import asyncio
import logging
from math import floor
from typing import TYPE_CHECKING, Final, cast

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ..alarm import AlarmCapability, AlarmError, AlarmRequest
from ..card import CARD_LIGHTING
from ..codec.motomotion import TIMER_PREFIX, ascii_command, binary_command, letter_command
from ..command_scheduler import recheck_next_frame
from ..const import MOTOSLEEP_CHAR_UUID
from ..controller_state import StateKey, StateUpdate
from ..errors import invalid
from ..profiles.motosleep import (
    CLOCK_DELAY_MS,
    MOTION_TIMER_MAX_SECONDS,
    MOTION_TIMER_REGISTER,
    REPORT_END,
    REPORT_START,
    RGB_REGISTERS,
    RGB_STEP_MS,
    SETTING_DELAY_MS,
    STATUS_ALARM_TOKENS,
    STATUS_LIGHT_TOKENS,
    Command,
    MotoSleepProfile,
    MotoSleepTransport,
    alarm_frame,
    clock_frame,
    reported_rgb,
    resolve_motosleep_profile,
)
from ..state_keys import LIGHT_LEVEL, UNDER_BED_LIGHTS_ON, UNDER_BED_LIGHTS_RGB
from .base import BedController, require_controller
from .builder import BuildContext
from .entity_specs import (
    ControllerNumberSpec,
    ControllerStateSensorSpec,
    MotorCommandCallable,
    MotorControlSpec,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)

MOTION_TIMER: Final = StateKey[int | None]("power_bob_motion_sensor_timer")
ALARM_TIME: Final = StateKey[str | None]("power_bob_alarm")
ALARM_STRENGTH: Final = StateKey[int | None]("power_bob_alarm_strength")
_REPORT_LIMIT: Final = 8192
_FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
_FFF1 = "0000fff1-0000-1000-8000-00805f9b34fb"


def _decimal(value: str) -> int | None:
    return int(value) if value.isascii() and value.isdecimal() and len(value) <= 10 else None


def _alarm_time(time: object) -> tuple[int, int] | None:
    if not isinstance(time, str) or time.count(":") != 1:
        return None
    hour, minute = (_decimal(part) for part in time.split(":"))
    if hour is None or minute is None or hour > 23 or minute > 59:
        return None
    return hour, minute


class _StatusReceiver:
    """Power Bob's report framing: a sticky `$` latch and a report ending at CR.

    A latched notification first ends the report at its CR, then a `$` anywhere
    in it starts collecting again, so one notification never opens and ends a
    report. The buffer bound is the integration's, the app has none.
    """

    def __init__(self) -> None:
        self._latched = False
        self._buffer = bytearray()

    def feed(self, data: bytes) -> str | None:
        text = None
        if self._latched:
            end = data.find(REPORT_END)
            self._append(data if end == -1 else data[:end])
            if end != -1:
                text = self._buffer.decode("latin-1").strip()
                self._buffer.clear()
        start = data.find(REPORT_START)
        if start != -1:
            self._latched = True
            self._append(data[start + 1 :])
        return text

    def _append(self, data: bytes) -> None:
        if len(self._buffer) + len(data) > _REPORT_LIMIT:
            self._buffer.clear()
            return
        self._buffer.extend(data)


class MotoSleepController(BedController):
    """Profile-driven controller matching both shipped HHC applications."""

    def __init__(
        self, coordinator: AdjustableBedCoordinator, device_name: str | None = None
    ) -> None:
        super().__init__(coordinator)
        self._device_name = device_name or coordinator.ble_device_name
        self.profile: MotoSleepProfile = resolve_motosleep_profile(self._device_name)
        self._write_with_response = self.profile.write_with_response
        self._receiver = _StatusReceiver()
        self._startup_task: asyncio.Task[None] | None = None
        _LOGGER.info(
            "MotoSleep local name %r resolved to profile %s",
            self._device_name,
            self.profile.profile_id,
        )

    @property
    def control_characteristic_uuid(self) -> str:
        """Prefer the app's FFE1 role, with its FFF1 fallback."""
        client = self.client
        if client is not None and client.services:
            for candidate in (_FFE1, _FFF1):
                for service in client.services:
                    for characteristic in service.characteristics:
                        if str(characteristic.uuid).lower() == candidate:
                            return str(characteristic.uuid)
        return MOTOSLEEP_CHAR_UUID

    @property
    def requires_notification_channel(self) -> bool:
        # The apps subscribe to an HHC receiver's status reports once it is found.
        return self.profile.motion_timer

    def _report_characteristic(self) -> BleakGATTCharacteristic | None:
        """The receiver's report channel: the one that can notify, or else FFE1.

        Power Bob uses FFE1 itself, MotoSleep FFE2 or, under FFF0, FFF2.
        """
        client = self.client
        if not self.requires_notification_channel or client is None or not client.is_connected:
            return None
        roles = [
            characteristic
            for role in ("FFE0", "FFF0")
            for service in client.services or ()
            if role in str(service.uuid).upper()
            for characteristic in service.characteristics
        ]
        ffe1 = (char for char in roles if "FFE1" in str(char.uuid).upper())
        return next((char for char in roles if "notify" in char.properties), next(ffe1, None))

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if not self.requires_notification_channel:
            await super().start_notify(callback)
            return
        self._notify_callback = callback
        client, characteristic = self.client, self._report_characteristic()
        if client is None or characteristic is None:
            return
        self._receiver = _StatusReceiver()
        try:
            async with self._ble_lock:
                await client.start_notify(characteristic, self._on_notification)
        except BleakError as error:
            _LOGGER.debug("Status reports are unavailable: %s", error)

    async def stop_notify(self) -> None:
        await super().stop_notify()
        client, characteristic = self.client, self._report_characteristic()
        if client is None or characteristic is None:
            return
        try:
            async with self._ble_lock:
                await client.stop_notify(characteristic)
        except BleakError:
            pass

    def _on_notification(self, characteristic: BleakGATTCharacteristic, data: bytearray) -> None:
        raw = bytes(data)
        if not raw:
            return
        self.forward_raw_notification(characteristic.uuid, raw)
        text = self._receiver.feed(raw)
        if text is not None:
            self._apply_status(text)

    def _apply_status(self, text: str) -> None:
        """Fill in what Home Assistant does not know yet from one status report.

        The app only reads its cached report when a settings page opens, and a
        report can describe the bed before or during a write Home Assistant just
        made, so values Home Assistant sent itself stay.
        """
        tokens = text.split(" ")
        layout = STATUS_LIGHT_TOKENS.get(len(tokens))
        if layout is None:
            return
        state = self._coordinator.controller_state
        red, green, blue, seconds = (_decimal(tokens[index]) for index in layout)
        updates: list[StateUpdate] = []
        if self.profile.motion_timer and seconds is not None and state.get(MOTION_TIMER) is None:
            updates.append(MOTION_TIMER(min(seconds, MOTION_TIMER_MAX_SECONDS)))
        if self.profile.rgb_light and red is not None and green is not None and blue is not None:
            r, g, b = reported_rgb(red, green, blue)
            # The report carries brightness in the channels, as the app's colour does.
            level = max(r, g, b)
            if state.get(UNDER_BED_LIGHTS_ON) is None:
                updates.append(UNDER_BED_LIGHTS_ON(level > 0))
            if state.get(LIGHT_LEVEL) is None:
                updates.append(LIGHT_LEVEL(level))
            if level and state.get(UNDER_BED_LIGHTS_RGB) is None:
                full = (round(r * 255 / level), round(g * 255 / level), round(b * 255 / level))
                updates.append(UNDER_BED_LIGHTS_RGB(full))
        if self.profile.alarm and len(tokens) == 75:
            hour, minute, strength = (tokens[index] for index in STATUS_ALARM_TOKENS)
            if state.get(ALARM_TIME) is None and _alarm_time(f"{hour}:{minute}") is not None:
                updates.append(ALARM_TIME(f"{hour}:{minute}"))
            if state.get(ALARM_STRENGTH) is None and (value := _decimal(strength)) is not None:
                updates.append(ALARM_STRENGTH(value))
        if updates:
            self.forward_controller_state_updates(*updates)

    @property
    def supports_clock_sync(self) -> bool:
        return self.profile.alarm

    async def _write_setting_prefix(self) -> None:
        """Send Power Bob's ``$z``, which MotoSleep's writer drops for wrapped names."""
        if not self.profile.wrapped:
            await self.write_command(TIMER_PREFIX)

    async def sync_clock(self) -> None:
        if not self.profile.alarm:
            raise NotImplementedError("Clock synchronization is not present on this model")
        await self._write_setting_prefix()
        await self.write_command(clock_frame(dt_util.now()))

    async def async_after_connect(self, session: ControllerSession) -> None:
        if self.profile.alarm:
            self._startup_task = self._coordinator.entry.async_create_background_task(
                session.hass, self._startup(session), "Power Bob clock"
            )

    async def _startup(self, session: ControllerSession) -> None:
        """Set the clock 500 ms after connecting, as the app does on finding the receiver."""

        async def set_clock(controller: BedController) -> None:
            if controller is self and session.is_current() and self._report_characteristic():
                await self.sync_clock()

        try:
            await asyncio.sleep(CLOCK_DELAY_MS / 1000)
            if session.is_current():
                await self._coordinator.async_execute_controller_query(
                    set_clock,
                    skip_disconnect=True,
                    run_if=session.is_current,
                    preserve_idle_deadline=True,
                )
        except (BleakError, ConnectionError, RuntimeError, TimeoutError) as error:
            _LOGGER.debug("Power Bob clock was not set: %s", error)
        finally:
            if self._startup_task is asyncio.current_task():
                self._startup_task = None

    def on_disconnect(self) -> None:
        if self._startup_task is not None:
            self._startup_task.cancel()
            self._startup_task = None

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        return (
            AlarmCapability(massage_intensities=2, cancel_running=True)
            if self.profile.alarm
            else None
        )

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if self.alarm_capability is None:
            raise AlarmError("alarm_not_supported", "This bed has no alarm", device_name="")
        if (
            not 0 <= alarm.hour <= 23
            or not 0 <= alarm.minute <= 59
            or alarm.massage_intensity not in (1, 2)
            or alarm.weekdays
            or alarm.slot != 1
            or alarm.wake_action != "none"
            or alarm.sound != "none"
            or alarm.light
            or alarm.massage
            or alarm.head_massage_level
            or alarm.foot_massage_level
            or alarm.massage_duration is not None
            or alarm.massage_zone is not None
            or alarm.mattress_side is not None
            or alarm.confirm_custom_position
        ):
            raise AlarmError(
                "alarm_option_not_supported",
                "Unsupported alarm option",
                device_name="",
                option="alarm",
            )

    def _known_alarm_time(self) -> tuple[int, int] | None:
        return _alarm_time(self._coordinator.controller_state.get(ALARM_TIME))

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        hour, minute = alarm.hour, alarm.minute
        if not alarm.enabled and not alarm.time_provided:
            # Off carries the time the app shows: the last known, else 00:00.
            hour, minute = self._known_alarm_time() or (0, 0)
        strength = alarm.massage_intensity if alarm.enabled else 0
        await self._write_setting_prefix()
        await asyncio.sleep(SETTING_DELAY_MS / 1000)
        recheck_next_frame()
        with self.sent_state(ALARM_TIME(f"{hour:02d}:{minute:02d}"), ALARM_STRENGTH(strength)):
            await self.write_command(alarm_frame(hour, minute, strength))

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        if not self.profile.alarm:
            return ()
        return (
            ControllerStateSensorSpec(
                "power_bob_alarm",
                "power_bob_alarm",
                ALARM_TIME,
                "mdi:alarm",
                entity_registry_enabled_default=True,
                entity_category=None,
            ),
            ControllerStateSensorSpec(
                "power_bob_alarm_strength",
                "power_bob_alarm_strength",
                ALARM_STRENGTH,
                "mdi:vibrate",
                entity_category=None,
            ),
        )

    @property
    def auto_stops_on_idle(self) -> bool:
        return self.profile.stop is None

    @property
    def supports_stop_all(self) -> bool:
        return self.profile.stop is not None

    @property
    def supports_preset_flat(self) -> bool:
        return "flat" in self.profile.presets

    @property
    def supports_preset_zero_g(self) -> bool:
        return "zero_g" in self.profile.presets

    @property
    def supports_preset_anti_snore(self) -> bool:
        return "anti_snore" in self.profile.presets

    @property
    def supports_preset_tv(self) -> bool:
        return "tv" in self.profile.presets

    @property
    def supports_preset_swing(self) -> bool:
        return self.profile.swing is not None

    @property
    def supports_memory_presets(self) -> bool:
        return bool(self.profile.memory_recall)

    @property
    def memory_slot_count(self) -> int:
        return len(self.profile.memory_recall)

    @property
    def supports_memory_programming(self) -> bool:
        return bool(self.profile.memory_save)

    @property
    def supports_lights(self) -> bool:
        return self.profile.light_toggle is not None or self.profile.rgb_light

    @property
    def supports_light_color_control(self) -> bool:
        return self.profile.rgb_light

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.profile.light_toggle is not None

    @property
    def supports_light_level_control(self) -> bool:
        # Power Bob's brightness is the colour's HSV value: it scales the channels.
        return self.profile.rgb_light

    @property
    def light_level_max(self) -> int:
        return 255

    @property
    def light_color_carries_level(self) -> bool:
        return self.supports_light_level_control

    @property
    def exposes_light_toggle_beside_light(self) -> bool:
        # The apps show the remote's light button beside their colour page.
        return True

    @property
    def supported_color_mode(self) -> str | None:
        return "rgb" if self.profile.rgb_light else None

    @property
    def default_light_rgb_color(self) -> tuple[int, int, int] | None:
        return (255, 255, 255) if self.profile.rgb_light else None

    @property
    def supports_discrete_light_control(self) -> bool:
        # RGB channels are absolute: a non-zero colour turns the LEDs on and
        # three zero channels turn them off.  Treat that as discrete power so
        # Home Assistant does not try the unrelated $A toggle on RGB profiles.
        return self.profile.rgb_light

    @property
    def supports_explicit_light_on_control(self) -> bool:
        # set_light_color() itself is the idempotent on operation.  Returning
        # False avoids sending the three RGB channels twice on turn-on.
        return False

    @property
    def supports_massage(self) -> bool:
        return bool(self.profile.massage)

    @property
    def supports_synchro(self) -> bool:
        return self.profile.synchro is not None

    @property
    def supports_auxiliary_action(self) -> bool:
        return self.profile.auxiliary_action is not None

    @property
    def auto_enable_massage(self) -> bool:
        """Expose app-proven massage controls without a legacy manual toggle."""
        return bool(self.profile.massage)

    @property
    def supports_massage_off_control(self) -> bool:
        return "off" in self.profile.massage

    @property
    def supports_head_massage_toggle_control(self) -> bool:
        return "head_toggle" in self.profile.massage

    @property
    def supports_head_massage_intensity_step_control(self) -> bool:
        return {"head_up", "head_down"} <= self.profile.massage.keys()

    @property
    def supports_foot_massage_toggle_control(self) -> bool:
        return "foot_toggle" in self.profile.massage

    @property
    def supports_foot_massage_intensity_step_control(self) -> bool:
        return {"foot_up", "foot_down"} <= self.profile.massage.keys()

    @property
    def has_lumbar_support(self) -> bool:
        return "lumbar" in self.profile.motors

    @property
    def has_neck_support(self) -> bool:
        return "neck" in self.profile.motors

    @property
    def has_tilt_support(self) -> bool:
        return "tilt" in self.profile.motors

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        """The motors the app draws for this model, then those kept from earlier versions."""

        def _open(key: str) -> MotorCommandCallable:
            async def command(controller: BedController) -> None:
                await cast(MotoSleepController, controller)._move_motor(key, True)

            return command

        def _close(key: str) -> MotorCommandCallable:
            async def command(controller: BedController) -> None:
                await cast(MotoSleepController, controller)._move_motor(key, False)

            return command

        async def _stop(controller: BedController) -> None:
            await cast(MotoSleepController, controller)._send_stop()

        labels = self.profile.motor_labels
        return tuple(
            MotorControlSpec(
                key=key,
                translation_key=labels.get(key, key),
                open_fn=_open(key),
                close_fn=_close(key),
                stop_fn=_stop,
                max_angle=45 if labels.get(key, key) in {"legs", "feet", "tilt"} else 68,
                entity_registry_enabled_default=key in self.profile.motors,
            )
            for key in (*self.profile.motors, *self.profile.spare_motors)
        )

    def _encode_action(self, action: Command, data: int = 0) -> bytes:
        if self.profile.transport is MotoSleepTransport.MOTO_BINARY:
            if not isinstance(action, int):
                raise TypeError("MOTO binary actions must be integers")
            return binary_command(action, data)

        if not isinstance(action, str):
            raise TypeError("HHC actions must be one ASCII character")
        # The APK's wrapped path also drops the special $z query.  The
        # integration does not send that initialization-only action.
        return letter_command(action, wrapped=self.profile.wrapped)

    async def _send_action(
        self,
        action: Command,
        *,
        data: int = 0,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self.write_command(
            self._encode_action(action, data),
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel_event,
        )

    async def _send_stop(self) -> None:
        stop = self.profile.stop
        if stop is None:
            return
        action, repeat_count, repeat_delay_ms = stop
        data = 0
        if isinstance(action, tuple):
            action, data = action
        await self._send_action(
            action,
            data=data,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=asyncio.Event(),
        )

    async def _move_motor(self, key: str, upward: bool) -> None:
        pair = self.profile.motors.get(key) or self.profile.spare_motors.get(key)
        if pair is None:
            raise NotImplementedError(f"{key} motor is not present on {self.profile.profile_id}")
        try:
            if self.profile.transport is MotoSleepTransport.POWER_BOB_ASCII:
                # Power Bob's repeating ImageButton has no immediate write;
                # its first movement pulse fires after one 100 ms interval.
                await asyncio.sleep(0.1)
            await self._send_action(
                pair[0 if upward else 1],
                repeat_count=self._coordinator.motor_pulse_count,
                repeat_delay_ms=100,
            )
        finally:
            await self._send_stop()

    async def move_head_up(self) -> None:
        await self._move_motor("head" if "head" in self.profile.motors else "back", True)

    async def move_head_down(self) -> None:
        await self._move_motor("head" if "head" in self.profile.motors else "back", False)

    async def move_head_stop(self) -> None:
        await self._send_stop()

    async def move_back_up(self) -> None:
        await self._move_motor("back", True)

    async def move_back_down(self) -> None:
        await self._move_motor("back", False)

    async def move_back_stop(self) -> None:
        await self._send_stop()

    async def move_legs_up(self) -> None:
        await self._move_motor("legs", True)

    async def move_legs_down(self) -> None:
        await self._move_motor("legs", False)

    async def move_legs_stop(self) -> None:
        await self._send_stop()

    async def move_feet_up(self) -> None:
        await self._move_motor("feet" if "feet" in self.profile.motors else "legs", True)

    async def move_feet_down(self) -> None:
        await self._move_motor("feet" if "feet" in self.profile.motors else "legs", False)

    async def move_feet_stop(self) -> None:
        await self._send_stop()

    async def move_neck_up(self) -> None:
        await self._move_motor("neck", True)

    async def move_neck_down(self) -> None:
        await self._move_motor("neck", False)

    async def move_neck_stop(self) -> None:
        await self._send_stop()

    async def move_lumbar_up(self) -> None:
        await self._move_motor("lumbar", True)

    async def move_lumbar_down(self) -> None:
        await self._move_motor("lumbar", False)

    async def move_lumbar_stop(self) -> None:
        await self._send_stop()

    async def move_tilt_up(self) -> None:
        await self._move_motor("tilt", True)

    async def move_tilt_down(self) -> None:
        await self._move_motor("tilt", False)

    async def move_tilt_stop(self) -> None:
        await self._send_stop()

    async def stop_all(self) -> None:
        await self._send_stop()

    async def _preset(self, key: str) -> None:
        action = self.profile.presets.get(key)
        if action is None:
            raise NotImplementedError(f"{key} preset is not present on {self.profile.profile_id}")
        await self._send_action(action)

    async def preset_flat(self) -> None:
        await self._preset("flat")

    async def preset_zero_g(self) -> None:
        await self._preset("zero_g")

    async def preset_anti_snore(self) -> None:
        await self._preset("anti_snore")

    async def preset_tv(self) -> None:
        await self._preset("tv")

    async def preset_swing(self) -> None:
        if self.profile.swing is None:
            raise NotImplementedError("Swing is not present on this model")
        await self._send_action(self.profile.swing)

    async def set_synchro(self, enabled: bool) -> None:
        if self.profile.synchro is None:
            raise NotImplementedError("Synchronization is not present on this model")
        await self.write_command(ascii_command(self.profile.synchro[0 if enabled else 1]))

    async def auxiliary_action(self) -> None:
        """Store the position for Anti-snore: the app's snore key in its save mode."""
        if self.profile.auxiliary_action is None:
            raise NotImplementedError("Saving Anti-snore is not present on this model")
        await self._send_action(self.profile.auxiliary_action)

    async def preset_memory(self, memory_num: int) -> None:
        if not 1 <= memory_num <= len(self.profile.memory_recall):
            raise ValueError(f"Unsupported memory slot: {memory_num}")
        await self._send_action(self.profile.memory_recall[memory_num - 1])

    async def program_memory(self, memory_num: int) -> None:
        if not 1 <= memory_num <= len(self.profile.memory_save):
            raise ValueError(f"Unsupported memory slot: {memory_num}")
        await self._send_action(self.profile.memory_save[memory_num - 1])

    async def lights_on(self) -> None:
        if self.profile.rgb_light:
            await self.set_light_color(self._last_light()[0])
            return
        await self.lights_toggle()

    async def lights_off(self) -> None:
        if self.profile.rgb_light:
            await self._write_rgb((0, 0, 0))
            return
        await self.lights_toggle()

    async def lights_toggle(self) -> None:
        if self.profile.light_toggle is None:
            raise NotImplementedError("Light toggle is not present on this model")
        await self._send_action(self.profile.light_toggle)

    def _last_light(self) -> tuple[tuple[int, int, int], int]:
        """The last colour and level sent, kept in published state across reconnects."""
        state = self._coordinator.controller_state
        rgb, level = state.get(UNDER_BED_LIGHTS_RGB), state.get(LIGHT_LEVEL)
        if not (
            isinstance(rgb, tuple) and len(rgb) == 3 and all(type(c) is int for c in rgb)
        ):
            rgb = (255, 255, 255)
        return rgb, level if type(level) is int and 0 < level <= 255 else 255

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        if self.supports_light_level_control:
            await self.set_light_color_with_level(rgb_color, self._last_light()[1])
            return
        await self._write_rgb(rgb_color, rgb_color)

    async def set_light_level(self, level: int) -> None:
        await self.set_light_color_with_level(self._last_light()[0], level)

    async def set_light_color_with_level(self, rgb_color: tuple[int, int, int], level: int) -> None:
        if not self.supports_light_level_control:
            raise NotImplementedError("Light brightness is not present on this model")
        red, green, blue = (round(c * level / 255) for c in rgb_color)
        await self._write_rgb((red, green, blue), rgb_color if level else None, LIGHT_LEVEL(level))

    async def _write_rgb(
        self,
        rgb_color: tuple[int, int, int],
        shown: tuple[int, int, int] | None = None,
        *updates: StateUpdate,
    ) -> None:
        """Write the three channels and publish the light as sent: on with ``shown``
        when a channel is lit, otherwise off with the last colour kept.

        The light entity also settles its own commands, so a cut-off write it
        sent shows unknown; this state covers the Light level number.
        """
        if not self.profile.rgb_light:
            raise NotImplementedError("RGB light is not present on this model")
        levels = [int(c / 255 * 120) for c in rgb_color]
        if shown is not None and any(shown) and not any(levels):
            # A lit request below the first step keeps its brightest channels on.
            levels = [1 if c == max(shown) else 0 for c in shown]
        on = any(levels)
        if on and shown is not None:
            updates = (UNDER_BED_LIGHTS_RGB(shown), *updates)
        # Power Bob sends the channel selector before its level; MotoSleep after.
        moto = self.profile.moto_rgb
        frames = [
            ascii_command(level, selector) if moto else ascii_command(selector, level)
            for selector, level in zip(RGB_REGISTERS, levels, strict=True)
        ]
        if not moto and not self.profile.wrapped:
            # A single colour change in Power Bob writes $z before each channel.
            frames = [frame for channel in frames for frame in (TIMER_PREFIX, channel)]
        with self.sent_state(UNDER_BED_LIGHTS_ON(on), *updates):
            for index, frame in enumerate(frames):
                if index:
                    await asyncio.sleep(RGB_STEP_MS / 1000)
                await self.write_command(frame)

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        if not self.profile.motion_timer:
            return ()
        return (
            ControllerNumberSpec(
                "power_bob_motion_sensor_timer",
                "power_bob_motion_sensor_timer",
                MOTION_TIMER,
                0,
                MOTION_TIMER_MAX_SECONDS,
                1,
                lambda ctrl, value: require_controller(ctrl, MotoSleepController).set_motion_timer(
                    value
                ),
                "s",
                assumed_state=True,
                card=CARD_LIGHTING,
            ),
        )

    async def set_motion_timer(self, seconds: float) -> None:
        """Set how long the motion-sensor light stays on; 0 turns it off."""
        if not self.profile.motion_timer:
            raise NotImplementedError("Motion sensor timer is not present on this model")
        if not 0 <= seconds <= MOTION_TIMER_MAX_SECONDS:
            raise invalid("value_out_of_range", min=0, max=MOTION_TIMER_MAX_SECONDS, step=1)
        value = floor(seconds + 0.5)
        await self._write_setting_prefix()
        await asyncio.sleep(SETTING_DELAY_MS / 1000)
        with self.sent_state(MOTION_TIMER(value)):
            await self.write_command(ascii_command(MOTION_TIMER_REGISTER, value))

    async def _massage(self, key: str) -> None:
        action = self.profile.massage.get(key)
        if action is None:
            raise NotImplementedError(f"{key} massage control is not present")
        await self._send_action(action)

    async def massage_off(self) -> None:
        await self._massage("off")

    async def massage_head_toggle(self) -> None:
        await self._massage("head_toggle")

    async def massage_foot_toggle(self) -> None:
        await self._massage("foot_toggle")

    async def massage_head_up(self) -> None:
        await self._massage("head_up")

    async def massage_head_down(self) -> None:
        await self._massage("head_down")

    async def massage_foot_up(self) -> None:
        await self._massage("foot_up")

    async def massage_foot_down(self) -> None:
        await self._massage("foot_down")


async def build_controller(ctx: BuildContext) -> MotoSleepController:
    """Build the controller with the BLE name."""
    return MotoSleepController(ctx.coordinator, device_name=ctx.device_name)
