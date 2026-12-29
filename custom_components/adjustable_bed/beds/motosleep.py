"""MotoSleep, Power Bob, and MOTO adjustable-bed controller."""

from __future__ import annotations

import asyncio
import logging
import re
from contextlib import nullcontext, suppress
from dataclasses import dataclass
from datetime import timedelta
from functools import partial
from math import floor
from typing import TYPE_CHECKING, Final, cast

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ..address_lock import async_get_connect_lock
from ..alarm import AlarmCapability, AlarmError, AlarmRequest
from ..bed_traits import DeviceKind
from ..bluetooth_transport import client_uses_esphome_proxy
from ..card import CARD_AUDIO_VOLUME, CARD_LIGHTING, CARD_MASSAGE, CARD_UTILITY
from ..codec.motomotion import (
    TIMER_PREFIX,
    ascii_command,
    binary_command,
    letter_command,
    wrapped_music_commands,
)
from ..command_scheduler import (
    CommandOutcome,
    Delivery,
    capture_caller_cancellation,
    command_frames_counted,
    current_command_context,
    delivered,
    note_frame_skipped,
    note_write_not_counted,
    recheck_next_frame,
)
from ..const import CONF_BLE_DEVICE_NAME, MOTOSLEEP_CHAR_UUID
from ..controller_state import StateKey, StateUpdate
from ..errors import BedNotConnectedError, invalid
from ..execution import STREAM_HOLD, ExecutionCapabilities
from ..profiles.motosleep import (
    CLOCK_DELAY_MS,
    HEADBOARD_FAN_VALUES,
    HHC_MASSAGE_MODE,
    LEGACY,
    MOTION_TIMER_MAX_SECONDS,
    MOTION_TIMER_REGISTER,
    MOTO_AMP_CLEAR,
    MOTO_AMP_STEPS,
    MOTO_RGB_TIMER_MAX_SECONDS,
    MOTO_RGB_TIMERS,
    MOTO_UNKNOWN,
    MOTOSLEEP_EQ,
    REPORT_END,
    REPORT_START,
    RGB_REGISTERS,
    SETTING_DELAY_MS,
    STATUS_ALARM_TOKENS,
    STATUS_LIGHT_TOKENS,
    WR219_MASSAGE_MINUTES,
    WR219_MASSAGE_TIMER,
    WRS_MASSAGE_BANKS,
    WRS_SOUND_BANK,
    Command,
    MotoSleepProfile,
    MotoSleepTransport,
    alarm_frame,
    clock_frame,
    configuration_words,
    reported_rgb,
    resolve_motosleep_profile,
)
from ..state_keys import (
    LIGHT_LEVEL,
    LIGHT_TIMER_OPTION,
    MASSAGE_TIMER_MINUTES,
    SYNCHRO_MODE,
    UNDER_BED_LIGHTS_ON,
    UNDER_BED_LIGHTS_RGB,
)
from .base import BedController, require_controller
from .bluez_write import native_bluez_backend, write_bluez_with_admission
from .builder import BuildContext
from .catalog_buttons import Kind, catalog_button
from .entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    MotorCommandCallable,
    MotorControlSpec,
    massage_timer_sensor_spec,
)
from .gatt_write import GattWriteDeadlineExpired, gatt_write_deadline
from .proxy_write import esphome_peer, write_proxy_response

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping

    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.service import BleakGATTService

    from ..coordinator import AdjustableBedCoordinator
    from .lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)

MOTION_TIMER: Final = StateKey[int | None]("power_bob_motion_sensor_timer")
RGB_TIMER: Final = StateKey[int | None]("motosleep_light_timer_seconds")
ALARM_TIME: Final = StateKey[str | None]("power_bob_alarm")
ALARM_STRENGTH: Final = StateKey[int | None]("power_bob_alarm_strength")
FAN_LEVEL: Final = StateKey[int | None]("motosleep_headboard_fan")
MASSAGE_LEVELS: Final = (
    StateKey[int | None]("motosleep_head_vibration"),
    StateKey[int | None]("motosleep_foot_vibration"),
    StateKey[int | None]("motosleep_sound_vibration"),
)
MUSIC_LEVELS: Final = tuple(
    (channel, StateKey[int | None](f"motosleep_{name}"))
    for channel, name in zip("MTBV", ("volume", "treble", "bass", "vibration"), strict=True)
)
MUSIC_MODE: Final = StateKey[str | None]("motosleep_sound_mode")
SYNC_MODE: Final = StateKey[str | None]("motosleep_sync_connection")
_SYNC_OPTIONS: Final = ("wireless", "wired")
_REPORT_LIMIT: Final = 8192
_REFRESH_MS: Final = 100
_SHORT_UP_TICKS: Final = 5
_GATT_TIMEOUT: Final = 0.5


@dataclass(frozen=True, slots=True)
class _GattRoute:
    service: BleakGATTService
    writer: BleakGATTCharacteristic
    notifier: BleakGATTCharacteristic | None


@dataclass(frozen=True, slots=True)
class _Link:
    client: BleakClient
    generation: int
    write_uuid: str
    service: BleakGATTService | None = None


def _decimal(value: str) -> int | None:
    return int(value) if value.isascii() and value.isdecimal() and len(value) <= 10 else None


def _moto_rgb_levels(rgb: tuple[int, int, int], brightness: int) -> tuple[int, int, int]:
    scaled = (round(channel * brightness / 255) for channel in rgb)
    red, green, blue = (channel if channel >= 30 else 0 for channel in scaled)
    return red, green, blue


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


class _MotoStatusReceiver:
    """Collect MotoSleep records ending in R, CR, and the separator byte."""

    def __init__(self) -> None:
        self._buffer = bytearray()

    def feed(self, data: bytes) -> list[str]:
        records: list[str] = []
        while data:
            end = data.find(REPORT_END)
            start = data.find(REPORT_START)
            offset = start + 1 if start != -1 and (end == -1 or start < end) else 0
            limit = len(data) if end == -1 else max(offset, end - 1)
            if len(self._buffer) + limit - offset > _REPORT_LIMIT:
                self._buffer.clear()
                return records
            self._buffer.extend(data[offset:limit])
            if end == -1:
                break
            records.append(self._buffer.decode("latin-1"))
            self._buffer.clear()
            data = data[end + 2 :]
        return records


class MotoSleepController(BedController):
    """Profile-driven controller matching both shipped HHC applications."""

    def __init__(
        self, coordinator: AdjustableBedCoordinator, device_name: str | None = None, *,
        advertised_local_name: str | None = None,
    ) -> None:
        super().__init__(coordinator)
        self._advertised_local_name = advertised_local_name
        self._device_name = advertised_local_name or device_name or coordinator.ble_device_name
        self.profile: MotoSleepProfile = resolve_motosleep_profile(self._device_name)
        if self.profile.moto_page in ("A", "B"):
            self.detected_device_kind = DeviceKind.HEADBOARD
        elif self.profile.moto_page == "T":
            self.detected_device_kind = DeviceKind.LIFT
        self._write_with_response = self.profile.write_with_response
        self._receiver = _StatusReceiver()
        self._moto_receiver = _MotoStatusReceiver()
        self._status_seen = False
        self._fan_index = 0
        self._setting_report_count = 0
        self._headboard_power_report: tuple[BleakClient, int] | None = None
        self._headboard_rgb_write: tuple[_Link, tuple[int, int, int]] | None = None
        self._massage_mode = 1
        self._custom_eq = MOTOSLEEP_EQ["custom"]
        self._startup_task: asyncio.Task[None] | None = None
        _LOGGER.info("MotoSleep receiver resolved to profile %s", self.profile.profile_id)

    @property
    def control_characteristic_uuid(self) -> str:
        route = self._gatt_route()
        return route.writer.uuid if route is not None else MOTOSLEEP_CHAR_UUID

    def _can_write(self, characteristic: BleakGATTCharacteristic) -> bool:
        properties = characteristic.properties
        # Power Bob has historically sent no-response writes on its FFE1,
        # including receivers that only advertise the generic write property.
        return not properties or "write" in properties or (
            not self._write_with_response and "write-without-response" in properties
        )

    def _gatt_route(self) -> _GattRoute | None:
        """Select the last usable service, keeping its write and report roles together."""
        client = self.client
        if client is None or not client.is_connected:
            return None
        routes: list[_GattRoute] = []
        for service in client.services or ():
            uuid = service.uuid.lower()
            if "ffe0" in uuid:
                write_token, notify_token = "ffe1", "ffe1"
            elif "fff0" in uuid:
                write_token, notify_token = "fff1", "fff2"
            else:
                continue
            writer = notifier = fallback = None
            for characteristic in service.characteristics:
                uuid = characteristic.uuid.lower()
                if write_token in uuid and self._can_write(characteristic):
                    writer = characteristic
                if {"notify", "indicate"}.intersection(characteristic.properties):
                    if notify_token in uuid:
                        notifier = characteristic
                    elif write_token == "ffe1" and "ffe2" in uuid:
                        # Older integrations also reached receivers that report on FFE2.
                        fallback = characteristic
            if writer is not None:
                routes.append(_GattRoute(service, writer, notifier or fallback))
        if not routes:
            return None
        if self.profile.key in {"power_bob", "legacy"}:
            ffe_routes = [route for route in routes if "ffe0" in route.service.uuid.lower()]
            if ffe_routes:
                return next(
                    (route for route in ffe_routes if route.writer.uuid.lower() == MOTOSLEEP_CHAR_UUID),
                    ffe_routes[0],
                )
        return next((route for route in reversed(routes) if route.notifier is not None), routes[-1])

    @property
    def requires_notification_channel(self) -> bool:
        # The apps subscribe to an HHC receiver's status reports once it is found.
        return self.profile.motion_timer or self.profile.moto_page is not None

    def _report_characteristic(self) -> BleakGATTCharacteristic | None:
        if not self.requires_notification_channel or (route := self._gatt_route()) is None:
            return None
        if route.notifier is None and "ffe0" in route.service.uuid.lower() and not route.writer.properties:
            # Some bundled receivers omit FFE1 properties from discovery.
            return route.writer
        return route.notifier

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if not self.requires_notification_channel:
            await super().start_notify(callback)
            return
        self._notify_callback = callback
        client, characteristic = self.client, self._report_characteristic()
        if client is None or characteristic is None:
            return
        self._receiver = _StatusReceiver()
        self._moto_receiver = _MotoStatusReceiver()
        self._status_seen = False
        self._fan_index = 0
        if self.supports_light_state_feedback and not self.profile.rgb_light:
            self._invalidate_headboard_power()
        generation = self._coordinator.connection_generation

        def on_notification(characteristic: BleakGATTCharacteristic, data: bytearray) -> None:
            if (
                self.client is client
                and client.is_connected
                and self._coordinator.connection_generation == generation
            ):
                self._on_notification(characteristic, data)

        try:
            async with self._ble_lock:
                await client.start_notify(characteristic, on_notification)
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
        if self.profile.key != "power_bob":
            for text in self._moto_receiver.feed(raw):
                self._apply_status(text)
            return
        text = self._receiver.feed(raw)
        if text is not None:
            self._apply_status(text)

    def _apply_status(self, text: str) -> None:
        """Apply model-specific feedback from one status report.

        The HHC app reads cached colour and alarm fields when a settings page
        opens, so those fields only fill gaps in Home Assistant state.
        """
        filtered = text if self.profile.key == "power_bob" else re.sub(r"[^0-9 ]", "", text)
        tokens = filtered.strip(" ").split(" ")
        if len(tokens) == 44 and self.profile.key == "power_bob":
            return
        if len(tokens) == 89 and self.profile.moto_page is not None:
            self._status_seen = True
            # Each stripped leading space also drops one field from the original report.
            leading_fields = len(filtered) - len(filtered.lstrip(" "))
            self._apply_moto_status(tokens, text.split(" ")[leading_fields:])
            return
        layout = STATUS_LIGHT_TOKENS.get(len(tokens))
        if layout is None:
            return
        state = self._coordinator.controller_state
        red, green, blue, seconds = (_decimal(tokens[index]) for index in layout)
        updates: list[StateUpdate] = []
        if self.profile.key != "power_bob" and len(tokens) == 39:
            if self.supports_synchro:
                updates.append(SYNCHRO_MODE({"00065": True, "00066": False}.get(tokens[27])))
            mode = _decimal(tokens[24])
            if self.profile.sync_mode and mode in (0, 1):
                self._setting_report_count += 1
                updates.append(SYNC_MODE(_SYNC_OPTIONS[mode]))
        if self.profile.motion_timer and seconds is not None and state.get(MOTION_TIMER) is None:
            updates.append(MOTION_TIMER(min(seconds, MOTION_TIMER_MAX_SECONDS)))
        if self.supports_light_timer and seconds is not None:
            updates.extend(self._timer_state(min(65535, seconds)))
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

    def _apply_moto_status(self, tokens: list[str], raw_tokens: list[str]) -> None:
        updates: list[StateUpdate] = []
        profile = self.profile
        if profile.shared_vibrators or profile.moto_page == "9":
            mode = _decimal(tokens[88])
            if mode in (0, 1, 2):
                self._massage_mode = mode
            indices = (76, 77, 78) if profile.vibration else (18, 19)
            for key, index in zip(MASSAGE_LEVELS, indices, strict=False):
                value = _decimal(tokens[index])
                if value is not None:
                    if not profile.vibration:
                        value = max(0, (value - 15) // 10)
                    updates.append(key(value))
            if not profile.vibration and (seconds := _decimal(tokens[25])) is not None:
                updates.append(MASSAGE_TIMER_MINUTES(seconds // 60))
        if profile.moto_page in HEADBOARD_FAN_VALUES:
            speed = _decimal(tokens[18])
            if speed is not None:
                if profile.moto_page == "A":
                    level = 2 if speed >= 245 else 1 if speed >= 190 else 0
                    self._fan_index = level
                else:
                    level = 0 if speed <= 2 else 1 if speed <= 24 else 2
                    self._fan_index = 2 - level
                self._setting_report_count += 1
                updates.append(FAN_LEVEL(level))
            red, green, blue = (_decimal(raw_tokens[i]) for i in (20, 21, 22))
            if red is not None and green is not None and blue is not None:
                channels = (red & 255, green & 255, blue & 255)
                if profile.rgb_light:
                    updates.extend(self._headboard_rgb_updates(channels))
                else:
                    if (client := self.client) is not None:
                        self._headboard_power_report = (client, self._coordinator.connection_generation)
                    updates.extend(
                        (UNDER_BED_LIGHTS_ON(max(red, green, blue) > 0), UNDER_BED_LIGHTS_RGB(channels))
                    )
        if profile.binary_alarm:
            flag, value, minute = (_decimal(tokens[i]) for i in (0, 80, 81))
            if flag is not None and value is not None and minute is not None:
                remaining = value - minute if flag == 0 else 1441 - minute
                time = (
                    "00:00"
                    if not remaining and flag == 1
                    else (dt_util.now() + timedelta(minutes=remaining - 1)).strftime("%H:%M")
                )
                updates.append(ALARM_TIME(time))
        if updates:
            self.forward_controller_state_updates(*updates)

    def _headboard_rgb_updates(self, channels: tuple[int, int, int]) -> tuple[StateUpdate, ...]:
        level = max(channels)
        power = UNDER_BED_LIGHTS_ON(level > 0)
        if not level:
            return (power,)
        if (pending := self._headboard_rgb_write) is not None:
            link, output = pending
            if channels == output and self._owns_link(link):
                # The write publishes its exact selection once all channels are delivered.
                return (power,)
        state = self._coordinator.controller_state
        selected, brightness = state.get(UNDER_BED_LIGHTS_RGB), state.get(LIGHT_LEVEL)
        if (
            selected is not None
            and brightness is not None
            and channels == _moto_rgb_levels(selected, brightness)
        ):
            return (power,)
        red, green, blue = (round(channel * 255 / level) for channel in channels)
        return power, UNDER_BED_LIGHTS_RGB((red, green, blue)), LIGHT_LEVEL(level)

    @property
    def supports_clock_sync(self) -> bool:
        return self.profile.alarm

    async def _write_setting_prefix(self) -> None:
        """Send the apps' ``$z``, which MotoSleep's writer drops for wrapped names."""
        if not self.profile.wrapped:
            await self.write_command(TIMER_PREFIX)

    async def sync_clock(self) -> None:
        if not self.profile.alarm:
            raise NotImplementedError("Clock synchronization is not present on this model")
        await self._write_setting_prefix()
        await self.write_command(clock_frame(dt_util.now()))

    async def async_after_connect(self, session: ControllerSession) -> None:
        if (
            (name := self._advertised_local_name) is not None
            and self.profile not in (LEGACY, MOTO_UNKNOWN)
            and session.is_current()
            and self._coordinator.entry.data.get(CONF_BLE_DEVICE_NAME) != name
        ):
            self._coordinator.persist_internal_entry_data({CONF_BLE_DEVICE_NAME: name})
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
        self._status_seen = False
        # The app starts a new cycle on connect. Keep the last displayed level.
        self._fan_index = 0
        self._massage_mode = 1
        if self.profile.shared_vibrators or self.profile.moto_page == "9":
            self.forward_controller_state_updates(
                *(key(None) for key in MASSAGE_LEVELS), MASSAGE_TIMER_MINUTES(None)
            )
        if self.supports_light_state_feedback and not self.profile.rgb_light:
            self._invalidate_headboard_power()
        if self._startup_task is not None:
            self._startup_task.cancel()
            self._startup_task = None

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if self.profile.binary_alarm:
            return AlarmCapability(cancel_running=True)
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
            or (not self.profile.binary_alarm and alarm.massage_intensity not in (1, 2))
            or (self.profile.binary_alarm and not alarm.enabled)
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
        if self.profile.binary_alarm:
            now = alarm.reference_time
            when = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            difference = int((now - when).total_seconds() / 60)
            value = (1 if difference <= 0 else 1441) - difference
            with self.sent_state(ALARM_TIME(f"{hour:02d}:{minute:02d}")):
                await self._send_action(0x8444, data=value)
            return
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
        sensors = []
        if self.profile.alarm or self.profile.binary_alarm:
            sensors.append(
                ControllerStateSensorSpec(
                    "power_bob_alarm",
                    "power_bob_alarm",
                    ALARM_TIME,
                    "mdi:alarm",
                    entity_registry_enabled_default=True,
                    entity_category=None,
                )
            )
        if self.profile.alarm:
            sensors.append(
                ControllerStateSensorSpec(
                    "power_bob_alarm_strength",
                    "power_bob_alarm_strength",
                    ALARM_STRENGTH,
                    "mdi:vibrate",
                    entity_category=None,
                )
            )
        if self.profile.moto_page in HEADBOARD_FAN_VALUES:
            sensors.append(
                ControllerStateSensorSpec(
                    str(FAN_LEVEL),
                    str(FAN_LEVEL),
                    FAN_LEVEL,
                    "mdi:fan",
                    entity_registry_enabled_default=True,
                    entity_category=None,
                )
            )
        if self.profile.shared_vibrators or self.profile.moto_page == "9":
            sensors.extend(
                ControllerStateSensorSpec(str(key), str(key), key, "mdi:vibrate")
                for key in MASSAGE_LEVELS[
                    : 3 if self.profile.speaker and self.profile.vibration else 2
                ]
            )
        if self.supports_massage_timer:
            sensors.append(massage_timer_sensor_spec(
                "massage_timer_remaining", "massage_timer", MASSAGE_TIMER_MINUTES,
            ))
        return tuple(sensors)

    @property
    def auto_stops_on_idle(self) -> bool:
        return not self._release_enabled

    @property
    def _release_enabled(self) -> bool:
        return self.profile.stop is not None and (
            self._model_stop_enabled
            or bool(self.profile.motors.keys() - self.profile.model_stop_motors)
        )

    @property
    def _model_stop_enabled(self) -> bool:
        return self.profile.named_stop or not self._status_seen

    @property
    def execution(self) -> ExecutionCapabilities:
        return STREAM_HOLD if self.profile.periodic else super().execution

    @property
    def stop_session_token(self) -> object | None:
        return self.client if self.profile.periodic else None

    @property
    def stop_on_active_sequential_link(self) -> bool:
        return self.profile.periodic and self.profile.stop is not None

    @property
    def sequential_stop_on_current_link(self) -> bool:
        return self.stop_on_active_sequential_link

    def on_gesture_release(self) -> bool | None:
        # The scheduler uses a separate cancellation outcome for a normal let-go.
        if self.profile.periodic:
            return True
        return None

    @property
    def releases_hold_after_prepare(self) -> bool:
        return bool(self.profile.presets.keys() & self.profile.short_up_actions)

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
    def publishes_rgb_light_state(self) -> bool:
        return self.profile.moto_page is not None and self.has_dynamic_light_color_modes

    @property
    def preserves_unknown_rgb_power(self) -> bool:
        return self.profile.moto_page is not None

    @property
    def has_dynamic_light_color_modes(self) -> bool:
        return self.profile.rgb_light or self.supports_light_state_feedback

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.profile.light_toggle is not None

    @property
    def supports_light_state_feedback(self) -> bool:
        return self.profile.moto_page in HEADBOARD_FAN_VALUES

    @property
    def exposes_light_toggle_with_feedback(self) -> bool:
        return self.supports_light_state_feedback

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
        if self.profile.rgb_light:
            return "rgb"
        return "onoff" if self.supports_light_state_feedback else None

    @property
    def supported_color_modes(self) -> frozenset[str]:
        mode = self.supported_color_mode
        return frozenset((mode,)) if mode is not None else frozenset()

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
        return bool(self.profile.massage) or self.profile.shared_vibrators or self.profile.moto_page == "9"

    @property
    def supports_massage_timer(self) -> bool:
        return self.profile.moto_page == "9"

    @property
    def massage_timer_options(self) -> list[int]:
        return list(WR219_MASSAGE_MINUTES) if self.supports_massage_timer else []

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False

    async def set_massage_timer(self, minutes: int) -> None:
        if not self.supports_massage_timer or minutes not in WR219_MASSAGE_MINUTES:
            raise self.not_supported("Massage timer")
        link = self._link()
        with self.sent_state(MASSAGE_TIMER_MINUTES(minutes), is_current=partial(self._owns_link, link)):
            await self._periodic_action(link, WR219_MASSAGE_TIMER, _REFRESH_MS, value=minutes * 60)

    @property
    def supports_synchro(self) -> bool:
        return self.profile.synchro is not None

    @property
    def supports_auxiliary_action(self) -> bool:
        return self.profile.auxiliary_action is not None

    @property
    def auto_enable_massage(self) -> bool:
        """Expose app-proven massage controls without a legacy manual toggle."""
        return self.supports_massage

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
    def supports_motor_control(self) -> bool:
        return bool(self.profile.motors)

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
                translation_key="motosleep_rocker"
                if key.startswith("rocker_")
                else labels.get(key, key),
                translation_placeholders={"number": key[-1]} if key.startswith("rocker_") else None,
                open_fn=_open(key),
                close_fn=_close(key),
                stop_fn=_stop,
                max_angle=45 if labels.get(key, key) in {"legs", "feet", "tilt"} else 68,
                entity_registry_enabled_default=key in self.profile.motors,
                hold=ControllerMotorHoldSpec(
                    f"{key}_up",
                    f"{key}_down",
                    stop_scope="side",
                    press_hold_ms=None,
                )
                if self.profile.periodic
                else None,
            )
            for key in (*self.profile.motors, *self.profile.spare_motors)
        )

    def _encode_action(self, action: Command, data: int = 0) -> bytes:
        if isinstance(action, int):
            return binary_command(action, data)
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
        if isinstance(action, int) and cancel_event is None:
            await self._write_on_link(
                self._link(), self._encode_action(action, data),
                repeat_count=repeat_count, interval_ms=repeat_delay_ms,
            )
            return
        await self.write_command(
            self._encode_action(action, data),
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel_event,
        )

    def _link(self) -> _Link:
        client = self.client
        if client is None or not client.is_connected:
            raise BedNotConnectedError
        route = self._gatt_route()
        if route is None and client.services:
            raise BedNotConnectedError
        return _Link(
            client,
            self._coordinator.connection_generation,
            route.writer.uuid if route is not None else MOTOSLEEP_CHAR_UUID,
            route.service if route is not None else None,
        )

    def _live_writer(self, link: _Link) -> BleakGATTCharacteristic | None:
        """Find the pinned role again after acquiring the write lane."""
        self._check_link(link)
        services = link.client.services
        if link.service is None:
            if services:
                raise BedNotConnectedError
            return None
        matches = [
            service for service in services or () if service.uuid.lower() == link.service.uuid.lower()
        ]
        service = matches[0] if len(matches) == 1 else next(
            (service for service in matches if service is link.service), None
        )
        if service is not None:
            for characteristic in reversed(service.characteristics):
                if characteristic.uuid.lower() == link.write_uuid.lower() and self._can_write(characteristic):
                    return characteristic
        raise BedNotConnectedError

    async def _write_live(self, link: _Link, frame: bytes) -> None:
        characteristic = self._live_writer(link)
        await link.client.write_gatt_char(
            characteristic if characteristic is not None else link.write_uuid,
            frame,
            response=self._write_with_response,
        )
        note_write_not_counted()  # The shared retry writer accounts for delivery.

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        link = self._link()
        await self._write_gatt_with_retry(
            link.write_uuid,
            command,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel_event,
            response=self._write_with_response,
            expected_client=link.client,
            write_operation=partial(self._write_live, link),
        )

    def _owns_link(self, link: _Link) -> bool:
        return (
            self.client is link.client
            and link.client.is_connected
            and self._coordinator.connection_generation == link.generation
        )

    def _check_link(self, link: _Link) -> None:
        if not self._owns_link(link):
            raise ConnectionError("MotoSleep command belongs to a previous BLE connection")

    async def _write_on_link(
        self,
        link: _Link,
        frame: bytes,
        *,
        repeat_count: int = 1,
        interval_ms: int = _REFRESH_MS,
        release: bool = False,
        deadline: float | None = None,
        on_write: Callable[[], None] | None = None,
        gesture_cancel: asyncio.Event | None = None,
        command_factory: Callable[[], bytes] | None = None,
    ) -> None:
        loop = asyncio.get_running_loop()
        context = current_command_context() if not release and gesture_cancel is None else None
        caller_is_cancelling = capture_caller_cancellation()
        cancel = gesture_cancel if gesture_cancel is not None else self._coordinator.cancel_command

        def admit() -> None:
            self._check_link(link)
            now = loop.time()
            if (deadline is not None and now >= deadline) or (
                context is not None
                and context.hold_deadline is not None
                and now >= context.hold_deadline
            ):
                raise GattWriteDeadlineExpired
            if not release and (
                cancel.is_set()
                or caller_is_cancelling()
                or (
                    context is not None
                    and context.caller_is_cancelling is not None
                    and context.caller_is_cancelling()
                )
            ):
                note_frame_skipped()
                raise asyncio.CancelledError

        use_deadline = deadline
        write_timeout: float | None = _GATT_TIMEOUT
        write_operation: Callable[[bytes], Awaitable[None]] = partial(self._write_live, link)
        proxy = (
            esphome_peer(link.client, self._coordinator.address)
            if self._write_with_response
            else None
        )
        if self._write_with_response and proxy is None and client_uses_esphome_proxy(link.client):
            raise BedNotConnectedError
        native = native_bluez_backend(link.client) if deadline is not None else None
        if proxy is not None:
            lock = async_get_connect_lock(self._coordinator.hass, self._coordinator.address)
            owner = asyncio.current_task()

            async def write_proxy(outbound: bytes) -> None:
                # A proxy reply has no request ID. Let a submitted write settle
                # within its I/O cap before handing the lane to STOP.
                characteristic = self._live_writer(link)
                if characteristic is None or not proxy.is_connected:
                    raise BedNotConnectedError
                try:
                    await write_proxy_response(
                        link.client, proxy, lock, characteristic, outbound,
                        loop.time() + _GATT_TIMEOUT, admit=admit, on_submit=None,
                        owner=owner, release=release,
                    )
                except BedNotConnectedError as error:
                    if not release or not link.client.is_connected:
                        raise
                    self._check_link(link)
                    # An unanswered release still attempts its other frames.
                    raise BleakError(str(error)) from error

            use_deadline = write_timeout = None
            write_operation = write_proxy
        elif native is not None:

            async def write_native(outbound: bytes) -> None:
                characteristic = self._live_writer(link)
                if characteristic is None:
                    raise BedNotConnectedError

                def admit_native() -> None:
                    admit()
                    if self._live_writer(link) is not characteristic:
                        raise BedNotConnectedError

                await write_bluez_with_admission(
                    link.client, native, characteristic, outbound,
                    response=self._write_with_response, admit=admit_native, on_submit=None,
                )

            write_operation = write_native

        await self._write_gatt_with_retry(
            link.write_uuid,
            frame,
            repeat_count=repeat_count,
            repeat_delay_ms=interval_ms,
            cancel_event=asyncio.Event() if release else gesture_cancel,
            response=self._write_with_response,
            expected_client=link.client,
            before_write=admit,
            command_factory=command_factory,
            wall_clock_pacing=True,
            settle_write=True,
            write_timeout=write_timeout,
            write_deadline=use_deadline,
            write_operation=write_operation,
            on_write=on_write,
        )

    async def _send_stop(self) -> None:
        if self.profile.periodic:
            if not self._release_enabled:
                note_frame_skipped()
                return
            context = current_command_context()
            link = self._link()
            if context and any(
                previous.cleanup_stop_matches(link.generation, link.client)
                for previous in context.preempted_contexts
            ):
                return
            await self._stop_on_link(link)
            return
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

    async def _stop_on_link(self, link: _Link, *, alternate: bool = False) -> None:
        if self.profile.stop is None:
            return
        self._check_link(link)
        action, count, interval = self.profile.stop
        assert not isinstance(action, tuple)
        frame = binary_command(0x9088, 1) if alternate else self._encode_action(action)
        await self._write_on_link(
            link, frame, repeat_count=count, interval_ms=interval, release=True
        )
        if not alternate and (context := current_command_context()) is not None:
            context.cleanup_stop_sent = True
            context.cleanup_stop_session = (link.generation, link.client)

    async def _periodic_action(
        self, link: _Link, action: Command | Callable[[], bytes], duration_ms: int,
        *, bounded: bool = False, value: int = 0,
    ) -> int:
        """Attempt the next current tick, letting slow acknowledgments consume missed ticks."""
        loop = asyncio.get_running_loop()
        start = loop.time()
        end = start + duration_ms / 1000
        deadline = end if bounded else None
        cancel = self._coordinator.cancel_command
        if isinstance(action, (int, str)):
            frame, command_factory = self._encode_action(action, value), None
        else:
            frame, command_factory = b"", action
        attempts = 0
        # A tap budgets whole refreshes, including its last tick. A duration
        # budgets elapsed time and leaves the boundary itself for release.
        for tick in range(_REFRESH_MS, duration_ms if bounded else duration_ms + 1, _REFRESH_MS):
            delay = start + tick / 1000 - loop.time()
            if delay <= 0:
                continue
            with suppress(TimeoutError):
                await asyncio.wait_for(cancel.wait(), delay)
            if cancel.is_set():
                note_frame_skipped()
                return attempts
            try:
                async with gatt_write_deadline(deadline) if deadline is not None else nullcontext():
                    await self._write_on_link(
                        link, frame, deadline=deadline, command_factory=command_factory,
                    )
            except asyncio.CancelledError:
                context = current_command_context()
                if context is not None and context.cancel_reason is CommandOutcome.RELEASED and not (
                    (task := asyncio.current_task()) is not None and task.cancelling()
                ):
                    return attempts
                raise
            except GattWriteDeadlineExpired:
                note_frame_skipped()
                if (task := asyncio.current_task()) is not None and task.cancelling():
                    raise asyncio.CancelledError from None
                context = current_command_context()
                if context is not None and context.lease is not None and not cancel.is_set():
                    # Admission can see the lease deadline before the scheduler
                    # signals expiry. Let the scheduler classify the ending.
                    with suppress(TimeoutError):
                        await asyncio.wait_for(cancel.wait(), max(0, end - loop.time()))
                return attempts
            attempts += 1
        remaining = end - loop.time()
        if remaining > 0 and not cancel.is_set():
            with suppress(TimeoutError):
                await asyncio.wait_for(cancel.wait(), remaining)
        return attempts

    async def _periodic_motor(
        self, key: str, action: Command, duration_ms: int, *, bounded: bool = False,
    ) -> None:
        link = self._link()
        if (
            self._write_with_response
            and esphome_peer(link.client, self._coordinator.address) is not None
            and async_get_connect_lock(self._coordinator.hass, self._coordinator.address).proxy_disconnect_pending
        ):
            raise BedNotConnectedError("bed_stop_unconfirmed")
        normal_up = False

        async def release() -> None:
            if key in self.profile.model_stop_motors and not self._model_stop_enabled:
                return
            context = current_command_context()
            up = normal_up or (
                context is not None and context.cancel_reason is CommandOutcome.RELEASED
            )
            await self._stop_on_link(link, alternate=up and key in self.profile.alternate_stop)

        async with self.releasing(release):
            await self._periodic_action(link, action, duration_ms, bounded=bounded)
            context = current_command_context()
            lease_deadline = context.hold_deadline if context is not None else None
            normal_up = not self._coordinator.cancel_command.is_set() and (
                lease_deadline is None or asyncio.get_running_loop().time() < lease_deadline
            )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        if not self.profile.periodic:
            return ()
        motors = tuple(
            f"{key}_{direction}"
            for key in (*self.profile.motors, *self.profile.spare_motors)
            for direction in ("up", "down")
        )
        if not self.profile.held_presets:
            return motors
        return (
            *motors,
            *(f"preset_{key}" for key in self.profile.presets),
            *(f"preset_memory_{index}" for index in range(1, self.memory_slot_count + 1)),
        )

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        if (
            self.profile.held_presets
            and key.startswith("preset_")
            and key in self.held_control_options
        ):
            return ControllerHoldSpec(key)
        return None

    async def hold_control(self, control: str, duration_ms: int) -> None:
        key, _, direction = control.rpartition("_")
        if control not in self.held_control_options:
            raise self.not_supported(control)
        # A release while opening the link can still own a short preset.
        # A rocker never starts or sends cleanup when its press already ended.
        if not control.startswith("preset_") and self._coordinator.cancel_command.is_set():
            return
        if control.startswith("preset_"):
            preset = control.removeprefix("preset_")
            action = (
                self.profile.memory_recall[int(control.rsplit("_", 1)[-1]) - 1]
                if control.startswith("preset_memory_")
                else self.profile.presets[preset]
            )
            link = self._link()
            context = current_command_context()
            already_released = self._coordinator.cancel_command.is_set()
            attempts = 0 if already_released else await self._periodic_action(
                link, action, self.leased_hold_ms(duration_ms), bounded=True,
            )
            if (
                preset in self.profile.short_up_actions
                and context is not None
                and context.cancel_reason is CommandOutcome.RELEASED
                and attempts < _SHORT_UP_TICKS
                and (
                    not already_released
                    or (
                        context.hold_preparation_started_at is not None
                        and context.cancellation_started_at is not None
                        and context.cancellation_started_at - context.hold_preparation_started_at
                        < _SHORT_UP_TICKS * _REFRESH_MS / 1000
                    )
                )
            ):
                # Only a normal up edge owns the short recall. A later STOP
                # can still cancel the remaining frames, even at BLE admission.
                with command_frames_counted():
                    await self._write_on_link(
                        link, self._encode_action(action), repeat_count=3,
                        gesture_cancel=context.cancel_event_after(context.cancel_generation),
                    )
            return
        pair = self.profile.motors.get(key) or self.profile.spare_motors[key]
        if control in self.profile.short_up_actions:
            # This remote's alternate short-press tail is a tap behavior. A
            # released or expired lease must not start another movement.
            await self._periodic_action(
                self._link(), pair[direction == "down"], self.leased_hold_ms(duration_ms), bounded=True
            )
            return
        await self._periodic_motor(
            key, pair[direction == "down"], self.leased_hold_ms(duration_ms), bounded=True,
        )

    async def _move_motor(self, key: str, upward: bool) -> None:
        pair = self.profile.motors.get(key) or self.profile.spare_motors.get(key)
        if pair is None:
            raise NotImplementedError(f"{key} motor is not present on {self.profile.profile_id}")
        if not upward and f"{key}_down" in self.profile.short_up_actions:
            link = self._link()
            action = pair[1]
            count = await self._periodic_action(
                link, action, self._coordinator.motor_pulse_count * _REFRESH_MS
            )
            if count < _SHORT_UP_TICKS and not self._coordinator.cancel_command.is_set():
                await self._write_on_link(link, self._encode_action(action), repeat_count=3)
            return
        if self.profile.periodic:
            await self._periodic_motor(
                key,
                pair[not upward],
                self.leased_hold_ms(self._coordinator.motor_pulse_count * _REFRESH_MS),
            )
            return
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
        if key in self.profile.short_up_actions:
            await self._write_on_link(self._link(), self._encode_action(action), repeat_count=3)
            return
        await self._recall(action)

    async def _recall(self, action: Command) -> None:
        if self.profile.held_presets:
            await self._periodic_action(self._link(), action, _REFRESH_MS)
        else:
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
        with self.sent_state(SYNCHRO_MODE(enabled)):
            await self.write_command(ascii_command(self.profile.synchro[0 if enabled else 1]))

    async def auxiliary_action(self) -> None:
        """Store the position for Anti-snore: the app's snore key in its save mode."""
        if self.profile.auxiliary_action is None:
            raise NotImplementedError("Saving Anti-snore is not present on this model")
        await self._send_action(self.profile.auxiliary_action)

    async def preset_memory(self, memory_num: int) -> None:
        if not 1 <= memory_num <= len(self.profile.memory_recall):
            raise ValueError(f"Unsupported memory slot: {memory_num}")
        await self._recall(self.profile.memory_recall[memory_num - 1])

    async def program_memory(self, memory_num: int) -> None:
        if not 1 <= memory_num <= len(self.profile.memory_save):
            raise ValueError(f"Unsupported memory slot: {memory_num}")
        await self._send_action(self.profile.memory_save[memory_num - 1])

    async def lights_on(self) -> None:
        if self.profile.rgb_light:
            await self.set_light_color(self._last_light()[0])
            return
        await self._set_toggle_light_power(True)

    async def lights_off(self) -> None:
        if self.profile.rgb_light:
            await self._write_rgb((0, 0, 0))
            return
        await self._set_toggle_light_power(False)

    def _invalidate_headboard_power(self) -> None:
        self._headboard_power_report = None
        self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(None), UNDER_BED_LIGHTS_RGB(None))

    async def _set_toggle_light_power(self, enabled: bool) -> None:
        if self.supports_light_state_feedback:
            report = self._headboard_power_report
            current = self._coordinator.controller_state.get(UNDER_BED_LIGHTS_ON)
            if (
                report is None
                or report[0] is not self.client
                or not report[0].is_connected
                or report[1] != self._coordinator.connection_generation
                or current is None
            ):
                raise invalid("light_state_unknown")
            if current is enabled:
                note_frame_skipped()
                return
        await self.lights_toggle()

    async def lights_toggle(self) -> None:
        if self.profile.light_toggle is None:
            raise NotImplementedError("Light toggle is not present on this model")
        if self.profile.light_toggle == 0x812E:
            await self._binary_sequence(((0x812E, 0), (MOTO_AMP_CLEAR, 0)))
        elif (report := self._headboard_power_report) is None:
            await self._send_action(self.profile.light_toggle)
        else:
            def invalidate_delivered_toggle(delivery: Delivery) -> None:
                # Keep any new report received while the write was in flight.
                if delivery is not Delivery.NONE and self._headboard_power_report is report:
                    self._invalidate_headboard_power()

            with delivered(invalidate_delivered_toggle):
                await self._send_action(self.profile.light_toggle)

    @property
    def supports_light_timer(self) -> bool:
        return self.profile.moto_page is not None and self.profile.rgb_light

    @property
    def light_timer_options(self) -> list[str]:
        return list(MOTO_RGB_TIMERS) if self.supports_light_timer else []

    async def set_light_timer(self, timer_option: str) -> None:
        if timer_option not in self.light_timer_options:
            raise self.not_supported(timer_option)
        await self._set_rgb_timer(MOTO_RGB_TIMERS[timer_option])

    @staticmethod
    def _timer_state(seconds: int) -> tuple[StateUpdate, ...]:
        quick = next(
            (option for option, value in MOTO_RGB_TIMERS.items() if value == seconds), None
        )
        return (RGB_TIMER(seconds), LIGHT_TIMER_OPTION(quick))

    async def _set_rgb_timer(self, seconds: float) -> None:
        if not self.supports_light_timer:
            raise self.not_supported("Light timer")
        if not 0 <= seconds <= MOTO_RGB_TIMER_MAX_SECONDS:
            raise invalid("value_out_of_range", min=0, max=MOTO_RGB_TIMER_MAX_SECONDS, step=1)
        value = int(seconds)
        with self.sent_state(*self._timer_state(value)):
            await self._send_action(0x8133, data=value)

    def _last_light(self) -> tuple[tuple[int, int, int], int]:
        """The last colour and level sent, kept in published state across reconnects."""
        state = self._coordinator.controller_state
        rgb, level = state.get(UNDER_BED_LIGHTS_RGB), state.get(LIGHT_LEVEL)
        if not (isinstance(rgb, tuple) and len(rgb) == 3 and all(type(c) is int for c in rgb)):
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
        await self._write_rgb(rgb_color, rgb_color if level else None, LIGHT_LEVEL(level), brightness=level)

    async def _write_rgb(
        self,
        rgb_color: tuple[int, int, int],
        shown: tuple[int, int, int] | None = None,
        *updates: StateUpdate,
        brightness: int = 255,
    ) -> None:
        """Publish selected colour independently of the quantized LED output."""
        if not self.profile.rgb_light:
            raise NotImplementedError("RGB light is not present on this model")
        moto_levels = (
            _moto_rgb_levels(rgb_color, brightness) if self.profile.moto_page is not None else None
        )
        if moto_levels is None:
            levels = tuple(int(round(c * brightness / 255) / 255 * 120) for c in rgb_color)
            if shown is not None and any(shown) and not any(levels):
                # A lit request below the first step keeps its brightest channels on.
                levels = tuple(1 if c == max(shown) else 0 for c in shown)
        else:
            levels = moto_levels
        on = any(levels)
        if shown is not None and (on or (moto_levels is not None and any(shown))):
            updates = (UNDER_BED_LIGHTS_RGB(shown), *updates)
        link = self._link()
        if moto_levels is not None:
            if self.profile.moto_page in HEADBOARD_FAN_VALUES:
                self._headboard_rgb_write = (link, moto_levels)
            try:
                with self.sent_state(UNDER_BED_LIGHTS_ON(on), *updates, is_current=partial(self._owns_link, link)):
                    await self._binary_sequence(
                        tuple(zip((0x8122, 0x8123, 0x8124), levels, strict=True)), link=link,
                    )
            finally:
                self._headboard_rgb_write = None
            return
        frames = [
            ascii_command(selector, level)
            for selector, level in zip(RGB_REGISTERS, levels, strict=True)
        ]
        if not self.profile.wrapped:
            # A single colour change in the apps writes $z before each channel.
            frames = [frame for channel in frames for frame in (TIMER_PREFIX, channel)]
        with self.sent_state(UNDER_BED_LIGHTS_ON(on), *updates, is_current=partial(self._owns_link, link)):
            await self._write_sequence(link, tuple(frames), self.profile.rgb_step_ms, wall_clock=False)

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        specs = list(self._timer_specs)
        if self.supports_light_timer:
            specs.append(
                ControllerNumberSpec(
                    str(RGB_TIMER),
                    str(RGB_TIMER),
                    RGB_TIMER,
                    0,
                    MOTO_RGB_TIMER_MAX_SECONDS,
                    1,
                    lambda bed, seconds: require_controller(
                        bed, MotoSleepController
                    )._set_rgb_timer(seconds),
                    "s",
                    card=CARD_LIGHTING,
                )
            )
        if self._has_music_mixer:
            specs.extend(
                ControllerNumberSpec(
                    str(key),
                    f"l2motion_{name}",
                    key,
                    0,
                    22,
                    1,
                    self._number_callback(channel),
                    assumed_state=True,
                    card={"M": CARD_AUDIO_VOLUME, "V": CARD_MASSAGE}.get(channel, CARD_UTILITY),
                )
                for (channel, key), name in zip(
                    MUSIC_LEVELS, ("volume", "treble", "bass", "vibration"), strict=True
                )
            )
        return tuple(specs)

    @property
    def _timer_specs(self) -> tuple[ControllerNumberSpec, ...]:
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

    async def _binary_sequence(
        self,
        commands: tuple[tuple[int, int], ...],
        *,
        link: _Link | None = None,
        interval_ms: int = _REFRESH_MS,
    ) -> None:
        frames = tuple(binary_command(opcode, value) for opcode, value in commands)
        await self._write_sequence(link or self._link(), frames, interval_ms)

    async def _write_sequence(
        self, link: _Link, frames: tuple[bytes, ...], interval_ms: int, *, wall_clock: bool = True,
    ) -> None:
        loop = asyncio.get_running_loop()
        started = loop.time()
        acknowledged = 0

        def mark_written() -> None:
            nonlocal acknowledged
            acknowledged += 1

        try:
            for index, frame in enumerate(frames):
                if index:
                    delay = interval_ms / 1000
                    if wall_clock:
                        delay = max(0, started + delay - loop.time())
                    await asyncio.sleep(delay)
                started = loop.time()
                await self._write_on_link(link, frame, on_write=mark_written)
                if self._coordinator.cancel_command.is_set():
                    break
        finally:
            if acknowledged < len(frames):
                note_frame_skipped()

    async def _cycle_vibration(self, zone: int) -> None:
        if self.profile.moto_page == "9":
            await self._cycle_wr219_vibration(zone)
            return
        if not self.profile.shared_vibrators:
            raise self.not_supported("Vibration")
        if self._massage_mode == 0:
            if not (self.profile.speaker and self.profile.vibration):
                note_frame_skipped()
                return
            zone, bank = 2, WRS_SOUND_BANK
        else:
            bank = WRS_MASSAGE_BANKS[self.profile.vibration][zone]
        key = MASSAGE_LEVELS[zone]
        level = ((self._coordinator.controller_state.get(key) or 0) + 1) % 4
        link = self._link()
        with self.sent_state(key(level), is_current=partial(self._owns_link, link)):
            await self._write_on_link(link, self._encode_action(bank + level))

    async def _cycle_wr219_vibration(self, zone: int) -> None:
        def next_frame() -> bytes:
            level = ((self._coordinator.controller_state.get(MASSAGE_LEVELS[zone]) or 0) + 1) % 4
            return binary_command(WRS_MASSAGE_BANKS[1][zone] + level)

        link = self._link()
        if zone == 0:
            await self._periodic_action(link, next_frame, _REFRESH_MS)
        else:
            async with self.releasing(partial(self._stop_on_link, link)):
                await self._periodic_action(link, next_frame, _REFRESH_MS)

    async def _cycle_fan(self) -> None:
        page = self.profile.moto_page
        if page is None or page not in HEADBOARD_FAN_VALUES:
            raise self.not_supported("Fan")
        values = HEADBOARD_FAN_VALUES[page]
        # Both pages start at index zero. Only receiver feedback advances the cycle.
        index = (self._fan_index + 1) % len(values)
        value = values[index]
        level = index if page == "A" else 2 - index
        link = self._link()
        reports = self._setting_report_count
        with self.sent_state(
            FAN_LEVEL(level),
            is_current=lambda: self._owns_link(link) and reports == self._setting_report_count,
        ):
            await self._binary_sequence(((0x8120, value), (0x8121, value)), link=link)

    @property
    def _has_music_mixer(self) -> bool:
        return self.profile.speaker and self.profile.moto_page is None

    @property
    def persisted_app_state(self) -> Mapping[str, object] | None:
        return {"custom_sound": list(self._custom_eq)} if self._has_music_mixer else None

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        if not self._has_music_mixer or "custom_sound" not in state:
            return
        settings = state["custom_sound"]
        if (
            not isinstance(settings, list)
            or len(settings) != 3
            or not all(type(value) is int and 0 <= value <= 22 for value in settings)
        ):
            raise ValueError("Invalid stored MotoSleep sound settings")
        treble, bass, vibration = settings
        self._custom_eq = (treble, bass, vibration)

    def _number_callback(self, channel: str) -> Callable[[BedController, float], Awaitable[None]]:
        async def set_value(controller: BedController, value: float) -> None:
            await require_controller(controller, MotoSleepController)._set_music_level(
                channel, value
            )

        return set_value

    async def _set_music_level(self, channel: str, value: float) -> None:
        if not self._has_music_mixer:
            raise self.not_supported("Sound level")
        if not 0 <= value <= 22:
            raise invalid("value_out_of_range", min=0, max=22, step=1)
        state = self._coordinator.controller_state
        mode = state.get(MUSIC_MODE) or "custom"
        if mode != "custom" and channel in "TB":
            raise invalid("music_custom_mode_required")
        key = dict(MUSIC_LEVELS)[channel]
        level = int(value)

        def keep_custom(delivery: Delivery) -> None:
            if delivery is Delivery.SENT and mode == "custom" and channel != "M":
                treble, bass, vibration = self._custom_eq
                self._custom_eq = (
                    level if channel == "T" else treble,
                    level if channel == "B" else bass,
                    level if channel == "V" else vibration,
                )

        with delivered(keep_custom), self.sent_state(key(level)):
            await self.write_command(wrapped_music_commands(((channel, level),)))

    async def _set_music_mode(self, mode: str) -> None:
        if not self._has_music_mixer:
            raise self.not_supported("Sound mode")
        state = self._coordinator.controller_state
        volume = state.get(MUSIC_LEVELS[0][1])
        levels = (
            volume if volume is not None else 0,
            *(self._custom_eq if mode == "custom" else MOTOSLEEP_EQ[mode]),
        )
        records = tuple(zip(MUSIC_LEVELS, levels, strict=True))
        frame = wrapped_music_commands((channel, level) for (channel, _), level in records)
        with self.sent_state(MUSIC_MODE(mode), *(key(level) for (_, key), level in records)):
            await self.write_command(frame)

    @property
    def unavailable_controller_entity_keys(self) -> tuple[str, ...]:
        unavailable = () if self.has_dynamic_light_color_modes else ("under_bed_lights",)
        if self._has_music_mixer and self._coordinator.controller_state.get(MUSIC_MODE) not in (
            None,
            "custom",
        ):
            return (*unavailable, "controller_number_motosleep_treble", "controller_number_motosleep_bass")
        return unavailable

    async def _set_sync_mode(self, mode: str) -> None:
        if not self.profile.sync_mode:
            raise self.not_supported("Synchronization mode")
        link = self._link()
        reports = self._setting_report_count
        with self.sent_state(
            SYNC_MODE(mode),
            is_current=lambda: self._owns_link(link) and reports == self._setting_report_count,
        ):
            await self._write_on_link(link, ascii_command(33049, _SYNC_OPTIONS.index(mode)))

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        specs: list[ControllerSelectSpec] = []
        if self._has_music_mixer:
            specs.append(
                ControllerSelectSpec(
                    str(MUSIC_MODE),
                    "l2motion_sound_mode",
                    MUSIC_MODE,
                    tuple(MOTOSLEEP_EQ),
                    lambda controller, value: require_controller(
                        controller, MotoSleepController
                    )._set_music_mode(value),
                )
            )
        if self.profile.sync_mode:
            specs.append(
                ControllerSelectSpec(
                    str(SYNC_MODE),
                    str(SYNC_MODE),
                    SYNC_MODE,
                    _SYNC_OPTIONS,
                    lambda controller, value: require_controller(
                        controller, MotoSleepController
                    )._set_sync_mode(value),
                )
            )
        return tuple(specs)

    async def _amplifier_key(self, opcode: int) -> None:
        link = self._link()
        if 0x88B8 <= opcode <= 0x88BF:
            await asyncio.sleep(0.1)
        await self._binary_sequence(((MOTO_AMP_CLEAR, 0), (opcode, 0)), link=link)

    async def _calibrate(self) -> None:
        if self.profile.moto_page is None:
            raise self.not_supported("Calibrate level position")
        await self._send_action(0x843A)

    async def _reset_receiver(self) -> None:
        if self.profile.moto_page is None:
            raise self.not_supported("Factory reset")
        link = self._link()
        loop = asyncio.get_running_loop()
        started = loop.time()
        await self._write_on_link(link, binary_command(0x6AAA))
        await asyncio.sleep(max(0, started + 1 - loop.time()))
        await self._write_on_link(link, binary_command(0), repeat_count=5, interval_ms=200)
        await asyncio.sleep(max(0, started + 2 - loop.time()))
        await self._write_on_link(link, binary_command(0x5555), repeat_count=4, interval_ms=200)

    @property
    def supports_receiver_configuration(self) -> bool:
        # A MOTO name outside the model pattern can reach CONFIG NAME directly.
        return (
            self.profile.transport is MotoSleepTransport.MOTO_BINARY
            and "AUDIO" not in (self._device_name or "").upper()
        )

    async def configure_receiver(self, name: str) -> None:
        if not self.supports_receiver_configuration:
            raise self.not_supported("Receiver configuration")
        await self._binary_sequence(configuration_words(name), interval_ms=200)

    @property
    def has_dynamic_buttons(self) -> bool:
        return True

    def controller_button_available(self, key: str) -> bool:
        if not key.startswith("motosleep_"):
            return super().controller_button_available(key)
        return any(spec.key == key for spec in self.controller_button_specs)

    @property
    def _speaker_keys(self) -> dict[str, tuple[str, int]]:
        page = self.profile.moto_page
        if page is None or not self.profile.speaker:
            return {}
        keys = dict(MOTO_AMP_STEPS)
        if page != "A":
            keys["light"] = ("Toggle speaker light", 0x88C2)
        return keys

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs: list[ControllerButtonSpec | None] = []
        page = self.profile.moto_page
        if self.profile.shared_vibrators or page == "9":
            for zone, label in enumerate(("Cycle head vibration", "Cycle foot vibration")):
                specs.append(
                    catalog_button(
                        f"motosleep_vibration_{zone}",
                        label,
                        partial(_vibration_button, zone=zone),
                        kind=Kind.MASSAGE,
                    )
                )
        if page in HEADBOARD_FAN_VALUES:
            specs.append(
                catalog_button(
                    "motosleep_fan",
                    "Cycle fan speed",
                    _fan_button,
                    kind=Kind.CLIMATE,
                )
            )
        if page == "0":
            for key, label, opcode in (
                ("up", "Music volume up", 0x83A6),
                ("down", "Music volume down", 0x83A7),
            ):
                specs.append(
                    catalog_button(
                        f"motosleep_volume_{key}",
                        label,
                        partial(_wrs_volume_button, opcode=opcode),
                        kind=Kind.AUDIO,
                    )
                )
        specs.extend(
            catalog_button(
                f"motosleep_speaker_{key}",
                label,
                partial(_amp_button, key=key),
                kind=Kind.AUDIO,
                config=key.startswith("pair"),
            )
            for key, (label, _) in self._speaker_keys.items()
        )
        if page is not None:
            specs.extend(
                catalog_button(
                    f"motosleep_{key}",
                    label,
                    _confirmation_required,
                    confirmed_press_fn=operation,
                    enforce_confirmation=True,
                    config=True,
                    combine_sides=False,
                    enabled=False,
                )
                for key, label, operation in (
                    ("calibrate", "Calibrate level position", _calibrate_button),
                    ("reset", "Factory reset", _reset_button),
                )
            )
        if self.profile.massage_mode_toggle:
            specs.append(catalog_button(
                "motosleep_massage_mode", "Cycle massage mode", _massage_mode_button, kind=Kind.MASSAGE,
            ))
        if self.profile.preset_saves:
            specs.extend(
                catalog_button(
                    f"motosleep_save_{key}",
                    f"Save {label} position",
                    _confirmation_required,
                    confirmed_press_fn=partial(_save_preset_button, key=key),
                    kind=Kind.SAVE,
                    enforce_confirmation=True,
                    combine_sides=False,
                )
                for key, label in (
                    ("flat", "flat"), ("anti_snore", "anti-snore"), ("tv", "TV"), ("zero_g", "zero gravity"),
                )
                if key in self.profile.preset_saves
            )
        return tuple(spec for spec in specs if spec is not None)

    async def _massage(self, key: str) -> None:
        action = self.profile.massage.get(key)
        if action is None:
            raise NotImplementedError(f"{key} massage control is not present")
        if key in self.profile.short_up_actions:
            await self._write_on_link(self._link(), self._encode_action(action), repeat_count=3)
            return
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
    """Route by the receiver's local name even when the OS supplies an alias."""
    local_name = ctx.advertisement_local_name
    if resolve_motosleep_profile(local_name) is not LEGACY:
        return MotoSleepController(ctx.coordinator, advertised_local_name=local_name)
    for name in (
        ctx.data.get(CONF_BLE_DEVICE_NAME),
        ctx.device_name,
        ctx.advertisement_name,
    ):
        if isinstance(name, str) and resolve_motosleep_profile(name) not in (LEGACY, MOTO_UNKNOWN):
            return MotoSleepController(ctx.coordinator, device_name=name)
    return MotoSleepController(ctx.coordinator, device_name=local_name or ctx.device_name)


async def _vibration_button(controller: BedController, *, zone: int) -> None:
    await require_controller(controller, MotoSleepController)._cycle_vibration(zone)


async def _fan_button(controller: BedController) -> None:
    await require_controller(controller, MotoSleepController)._cycle_fan()


async def _amp_button(controller: BedController, *, key: str) -> None:
    bed = require_controller(controller, MotoSleepController)
    if (command := bed._speaker_keys.get(key)) is None:
        raise bed.not_supported("Speaker")
    await bed._amplifier_key(command[1])


async def _wrs_volume_button(controller: BedController, *, opcode: int) -> None:
    bed = require_controller(controller, MotoSleepController)
    if bed.profile.moto_page != "0":
        raise bed.not_supported("Music volume")
    await bed._send_action(opcode)


async def _massage_mode_button(controller: BedController) -> None:
    bed = require_controller(controller, MotoSleepController)
    if not bed.profile.massage_mode_toggle:
        raise bed.not_supported("Massage mode")
    await bed._binary_sequence(((HHC_MASSAGE_MODE, 0), (MOTO_AMP_CLEAR, 0)))


async def _save_preset_button(controller: BedController, *, key: str) -> None:
    bed = require_controller(controller, MotoSleepController)
    if (opcode := bed.profile.preset_saves.get(key)) is None:
        raise bed.not_supported("Save preset position")
    await bed._send_action(opcode)


async def _confirmation_required(controller: BedController) -> None:
    raise invalid("button_confirmation_required")


async def _calibrate_button(controller: BedController) -> None:
    await require_controller(controller, MotoSleepController)._calibrate()


async def _reset_button(controller: BedController) -> None:
    await require_controller(controller, MotoSleepController)._reset_receiver()
