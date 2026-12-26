"""Explicit meise.motion route with verified GATT roles and link-bound release."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING, Final, Literal, cast

from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...card import CARD_MASSAGE
from ...codec import mline as wire
from ...codec import okin_nframe
from ...codec import sinca_comfort as settings
from ...command_scheduler import current_command_context, note_frame_skipped
from ...const import CONF_HAS_LIGHT, CONF_HAS_MASSAGE, CONF_MLINE_CHILD_MODE, CONF_PRODUCT_TYPE
from ...controller_state import StateKey
from ...detection import is_mac_like_name
from ...errors import BedNotConnectedError, invalid
from ...execution import HOLD_CEILING_MS
from ...profiles import meise_motion as app
from ...profiles.mline import resolve_protocol
from ..base import ProfileExecution
from ..builder import BuildContext
from ..catalog_buttons import Kind, catalog_button, save_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
    sleep_flag_binary_sensor_spec,
    sleep_rate_sensor_spec,
)
from ..lifecycle import ControllerSession
from ..mline.transport import Link, MLineTransportController
from ..running_position import RunningPosition
from .history import HistoryRead

if TYPE_CHECKING:
    from homeassistant.util.json import JsonValueType

    from ...coordinator import AdjustableBedCoordinator

PRIVACY: Final = StateKey[bool | None]("meise_motion_privacy")
ANTI_SNORE: Final = StateKey[bool | None]("meise_motion_anti_snore")
ANTI_SNORE_LEVEL: Final = StateKey[str | None]("meise_motion_anti_snore_level")
HEART_RATE: Final = StateKey[int | None]("meise_motion_heart_rate")
BREATHING_RATE: Final = StateKey[int | None]("meise_motion_breathing_rate")
PRESENCE: Final = StateKey[bool | None]("meise_motion_bed_presence")
MOVEMENT: Final = StateKey[bool | None]("meise_motion_body_movement")
MOVEMENT_SAMPLES: Final = StateKey[tuple[bool, ...] | None]("recent_movement_samples")
CLEAR_LIVE: Final = (
    HEART_RATE(None), BREATHING_RATE(None), PRESENCE(None), MOVEMENT(None), MOVEMENT_SAMPLES(None),
)
ALARM_ENABLED: Final = StateKey[bool | None]("meise_motion_alarm_enabled")
ALARM_TIME: Final = StateKey[str | None]("meise_motion_alarm_time")
ALARM_WEEKDAYS: Final = StateKey[tuple[str, ...] | None]("weekdays")
ALARM_POSITION: Final = StateKey[str | None]("wake_action")
WEEKDAYS: Final = ("sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday")
WRITE_ROLES: Final = {wire.NORDIC_SERVICE: wire.NORDIC_WRITE, wire.FFE_SERVICE: wire.FFE_WRITE}
RECEIVE_ROLES: Final = {wire.NORDIC_SERVICE: wire.NORDIC_NOTIFY, wire.FFE_NOTIFY_SERVICE: wire.FFE_NOTIFY}
ANTI_SNORE_REPEAT_SECONDS: Final = 0.3


class MeiseMotionController(ProfileExecution[app.Profile], MLineTransportController, RunningPosition):
    def __init__(self, coordinator: AdjustableBedCoordinator, profile: app.Profile) -> None:
        super().__init__(coordinator)
        self.profile = profile
        self._subscription: object | None = None
        self._subscribed = False
        self._assembler = wire.Assembler()
        self._new_privacy: bool | None = None
        self._last_live: float | None = None
        self._pending_privacy: dict[bool, bool] = {}
        self._history: HistoryRead | None = None

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def commands_share_timer(self) -> bool:
        return True

    @property
    def auto_stops_on_idle(self) -> bool:
        return False

    @property
    def stop_session_token(self) -> object | None:
        return self._subscription

    @property
    def protocol_diagnostics(self) -> dict[str, str]:
        return {"receiver": self.profile.protocol, "layout": self.profile.layout.name}

    def _link_error(self, reason: Literal["disconnected", "roles"]) -> Exception:
        return BedNotConnectedError("meise_motion_gatt_roles") if reason == "roles" else BedNotConnectedError()

    async def async_discover_capabilities(self) -> None:
        self.on_disconnect()
        client = self.client
        if client is None or not client.is_connected:
            raise self._link_error("disconnected")
        write = receive = firmware = protocol = None
        for service in client.services:
            uuid = service.uuid.lower()
            if (write_uuid := WRITE_ROLES.get(uuid)) is not None:
                write = service.get_characteristic(write_uuid) or write
            if (receive_uuid := RECEIVE_ROLES.get(uuid)) is not None:
                receive = service.get_characteristic(receive_uuid) or receive
            if uuid == wire.INFO_SERVICE:
                firmware = service.get_characteristic(wire.FIRMWARE) or firmware
                protocol = service.get_characteristic(wire.PROTOCOL_STRING) or protocol
        if (
            write is None
            or receive is None
            or "write-without-response" not in write.properties
            or not {"notify", "indicate"}.intersection(receive.properties)
        ):
            raise self._link_error("roles")
        self._link = Link(client, write, receive, firmware, protocol)

    def _validate_write_link(self, link: Link) -> None:
        self._live(link)
        if not self._subscribed:
            raise self._link_error("disconnected")

    async def async_validate_linked_readiness(self) -> None:
        self._validate_write_link(self._live())

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._live()
        async with self._ble_lock:
            self._live(link)
            if self._subscribed:
                return
            token = self._subscription = object()
            try:
                await link.client.start_notify(
                    link.notify, lambda sender, data: self._receive(link, token, sender, bytes(data))
                )
                self._live(link)
                self._subscribed = True
            except BaseException:
                if self._subscription is token:
                    self._clear_receive()
                raise

    async def stop_notify(self) -> None:
        async with self._ble_lock:
            link = self._link
            if link is None or self._subscription is None:
                return
            # If this client is retained, rereading the same services must not
            # revive a pending command from its previous subscription.
            self._link = replace(link)
            self._clear_receive()
            if self.client is link.client and link.client.is_connected:
                await link.client.stop_notify(link.notify)

    def _clear_receive(self) -> None:
        self._subscription = None
        self._subscribed = False
        self._pending_privacy.clear()
        self._assembler = wire.Assembler()
        self._last_live = None
        if self.sleep_settings:
            self.forward_controller_state_updates(*CLEAR_LIVE)
        if self._history is not None:
            self._history.activity.set()

    def on_disconnect(self) -> None:
        self._link = None
        self._clear_receive()
        self._new_privacy = None
        self.forward_controller_state_updates(
            PRIVACY(None), ANTI_SNORE(None), ANTI_SNORE_LEVEL(None), ALARM_ENABLED(None), ALARM_TIME(None),
            ALARM_WEEKDAYS(None), ALARM_POSITION(None),
        )

    async def _read_string(self, link: Link, char: BleakGATTCharacteristic | None) -> str | None:
        if char is None or "read" not in char.properties:
            return None
        async with self._ble_lock:
            self._live(link)
            try:
                value = await link.client.read_gatt_char(char)
            except (BleakError, TimeoutError):
                return None
            self._live(link)
        try:
            return bytes(value).decode("utf-8").rstrip("\0")
        except UnicodeDecodeError:
            return None

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()

    async def _read_privacy_layout(self, link: Link) -> None:
        firmware = await self._read_string(link, link.firmware)
        model = await self._read_string(link, link.protocol)
        self._live(link)
        self._new_privacy = settings.newer_sensor(model, firmware) if model else None
        if self._new_privacy is not None:
            self._publish_privacy(self._pending_privacy.get(self._new_privacy))
            self._pending_privacy.clear()

    async def async_after_connect(self, session: ControllerSession) -> None:
        link = self._live()
        cancel = asyncio.Event()
        await self._sync_clock(link, cancel, track=False)
        await self._check_state(link, cancel, track=False)
        if self.sleep_settings:
            await self._read_privacy_layout(link)

    def _publish_privacy(self, privacy: bool | None) -> None:
        if privacy is not None:
            self.forward_controller_state_updates(PRIVACY(privacy), *(CLEAR_LIVE if privacy else ()))

    def _receive_privacy(self, data: bytes) -> None:
        if self._new_privacy is not None:
            self._publish_privacy(settings.privacy_state(data, self._new_privacy))
            return
        # Short settings replies can omit either privacy field. Keep the last
        # decodable value for each layout until Device Information selects one.
        for newer in (False, True):
            if (privacy := settings.privacy_state(data, newer)) is not None:
                self._pending_privacy[newer] = privacy
        if any(self._pending_privacy.values()):
            self.forward_controller_state_updates(*CLEAR_LIVE)

    def _publish_live(self, live: wire.Live) -> None:
        state = self._coordinator.controller_state
        if state.get(PRIVACY) is True or any(self._pending_privacy.values()):
            return
        now = asyncio.get_running_loop().time()
        if self._last_live is not None and now - self._last_live <= app.LIVE_INTERVAL_SECONDS:
            return
        self._last_live = now
        present = not live.projection
        samples = (*(state.get(MOVEMENT_SAMPLES) or ()), live.moving)[-app.MOVEMENT_WINDOW_SIZE:]
        self.forward_controller_state_updates(
            HEART_RATE(live.heart if present else None),
            BREATHING_RATE(live.breath if present else None),
            PRESENCE(present), MOVEMENT(live.moving), MOVEMENT_SAMPLES(samples),
        )

    def _receive(
        self, link: Link, token: object, sender: BleakGATTCharacteristic, raw: bytes
    ) -> None:
        if (
            self._link is not link
            or self._subscription is not token
            or self.client is not link.client
            or not link.client.is_connected
            or sender.handle != link.notify.handle
        ):
            return
        if raw[:1] != b"\xa6" and (
            self._assembler.pending is None or self._assembler.pending[:1] != b"\xa6"
        ):
            self.forward_raw_notification(sender.uuid, raw)
        if (data := self._assembler.feed(raw)) is None:
            return
        if self.sleep_settings and data[:2] == b"\xa5\x0b" and len(data) >= 17:
            self._receive_privacy(data)
            enabled = data[15] == 1
            self.forward_controller_state_updates(
                ANTI_SNORE(enabled), ANTI_SNORE_LEVEL(app.LEVEL_NAMES.get(data[16], "Low") if enabled else "Low"),
            )
        elif self.sleep_settings and (live := wire.live(data)) is not None:
            self._publish_live(live)
        elif (alarm := wire.alarm_state(data)) is not None:
            self.forward_controller_state_updates(
                ALARM_ENABLED(alarm.enabled),
                ALARM_TIME(f"{alarm.hour:02}:{alarm.minute:02}" if alarm.enabled else None),
                ALARM_WEEKDAYS(tuple(
                    weekday for index, weekday in enumerate(WEEKDAYS) if alarm.wake & (1 << index)
                ) if alarm.enabled else None),
                ALARM_POSITION(self.profile.alarm_reply_action(alarm.mode) if alarm.enabled else None),
            )
        elif self._history is not None and data[:2] in settings.HISTORY_HEADERS:
            self._history.feed(data)

    def validate_user_control(self) -> None:
        if self._coordinator.entry.data.get(CONF_MLINE_CHILD_MODE, False):
            raise invalid("meise_motion_child_mode")

    @property
    def held_control_options(self) -> tuple[str, ...]:
        presets = ["flat", "zero_g", "memory_1"]
        if self.supports_preset_anti_snore:
            presets.append("anti_snore")
        if self.supports_preset_tv:
            presets.append("tv")
        if self.memory_slot_count == 2:
            presets.append("memory_2")
        return (
            *(f"{axis}_{direction}" for axis in self.profile.layout.axes for direction in ("up", "down")),
            *presets,
        )

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_user_control()
        if control not in self.held_control_options or not 1 <= duration_ms <= 60000:
            raise invalid("meise_motion_hold")

    async def _release(self, link: Link, generation: int, *, track: bool = False) -> None:
        subscription = self._subscription
        await asyncio.sleep(self.profile.release_ms / 1000)
        if (
            self._link is not link
            or self.client is not link.client
            or not link.client.is_connected
            or self._coordinator.connection_generation != generation
            or subscription is None
            or self._subscription is not subscription
        ):
            if track:
                note_frame_skipped()
                raise self._link_error("disconnected")
            return
        await self._write(link, wire.control("stopCommand", self.profile.protocol), asyncio.Event(), track=track)
        if (context := current_command_context()) is not None:
            context.cleanup_stop_sent = True
            context.cleanup_stop_session = generation, subscription

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        link = self._live()
        self._validate_write_link(link)
        generation = self._coordinator.connection_generation
        axis, _, direction = control.rpartition("_")
        duration = self.leased_hold_ms(duration_ms)
        motor = direction in ("up", "down")
        if motor:
            frame = self.profile.motor(cast(app.Axis, axis), direction == "up")
            interval = app.MOTOR_REFRESH_MS / 1000
        else:
            frame = self.profile.preset(control)
            interval = app.PRESET_REFRESH_MS / 1000
            duration = min(duration, HOLD_CEILING_MS)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + duration / 1000
        cancel = self._coordinator.cancel_command
        if cancel.is_set():
            note_frame_skipped()
            return
        async with self.releasing(lambda: self._release(link, generation)):
            while not cancel.is_set() and loop.time() < deadline - 1e-9:
                started = loop.time()
                await self._write(
                    link, frame, cancel, deadline,
                    on_submit=None if motor else self._position_started,
                    on_write=self._position_ended if motor else None,
                )
                now = loop.time()
                # Skip missed refreshes when a GATT write takes longer than a tick.
                next_tick = started + (int((now - started) / interval) + 1) * interval
                if now >= deadline or await self._pause(min(next_tick, deadline) - now, cancel):
                    break

    async def move_axis(self, axis: str, up: bool) -> None:
        duration = min(60000, max(1, self._coordinator.motor_pulse_count) * app.MOTOR_REFRESH_MS)
        await self.hold_control(f"{axis}_{'up' if up else 'down'}", duration)

    async def move_head_up(self) -> None:
        await self.move_axis("neck", True)

    async def move_head_down(self) -> None:
        await self.move_axis("neck", False)

    async def move_back_up(self) -> None:
        await self.move_axis("back", True)

    async def move_back_down(self) -> None:
        await self.move_axis("back", False)

    async def move_legs_up(self) -> None:
        await self.move_axis("legs", True)

    async def move_legs_down(self) -> None:
        await self.move_axis("legs", False)

    move_feet_up = move_legs_up
    move_feet_down = move_legs_down

    async def stop_all(self) -> None:
        generation = self._coordinator.connection_generation
        if not self._position_may_run and (context := current_command_context()) is not None:
            if context.cleanup_stop_matches(generation, self.stop_session_token):
                return
            for preempted in context.preempted_contexts:
                if preempted.cleanup_stop_matches(generation, self.stop_session_token):
                    preempted.cleanup_stop_sent = False
                    return
        link = self._live()
        frame = self.profile.motor("back", True)
        await self._press_then_stop(
            lambda: self._write(link, frame, asyncio.Event()),
            lambda: self._release(link, generation, track=True),
            repeat=True,
            interval_s=app.MOTOR_REFRESH_MS / 1000,
        )

    move_head_stop = stop_all
    move_back_stop = stop_all
    move_legs_stop = stop_all
    move_feet_stop = stop_all

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                axis, axis,
                lambda c, axis=axis: cast(MeiseMotionController, c).move_axis(axis, True),
                lambda c, axis=axis: cast(MeiseMotionController, c).move_axis(axis, False),
                lambda c: c.stop_all(),
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec(
                    f"{axis}_up", f"{axis}_down", stop_scope="side", press_is_native=True
                ),
            )
            for axis in self.profile.layout.axes
        )

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return not self.profile.layout.six

    @property
    def supports_preset_tv(self) -> bool:
        return self.profile.layout.tv

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def supports_memory_programming(self) -> bool:
        return self.profile.layout.six

    @property
    def memory_slot_count(self) -> int:
        return self.profile.layout.memory_slots

    def is_memory_slot_programmable(self, memory_num: int) -> bool:
        return self.supports_memory_programming and memory_num == 1

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        name = key.removeprefix("preset_")
        return ControllerHoldSpec(name) if name in self.held_control_options else None

    async def preset_flat(self) -> None:
        await self.hold_control("flat", app.PRESET_REFRESH_MS)

    async def preset_zero_g(self) -> None:
        await self.hold_control("zero_g", app.PRESET_REFRESH_MS)

    async def preset_tv(self) -> None:
        await self.hold_control("tv", app.PRESET_REFRESH_MS)

    async def preset_anti_snore(self) -> None:
        await self.hold_control("anti_snore", app.PRESET_REFRESH_MS)

    def validate_memory_recall(self, memory_num: int) -> None:
        self.validate_user_control()
        if not self.is_memory_slot_recallable(memory_num):
            raise invalid("meise_motion_memory_slot")

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self.hold_control(f"memory_{memory_num}", app.PRESET_REFRESH_MS)

    async def recall_memory(self, slot: int, *, hold_ms: int) -> None:
        self.validate_memory_recall(slot)
        await self.hold_control(f"memory_{slot}", hold_ms)

    async def program_memory(self, memory_num: int) -> None:
        if not self.is_memory_slot_programmable(memory_num):
            raise invalid("meise_motion_memory_slot")
        await self.save_position(f"memory_{memory_num}")

    async def save_position(self, name: str) -> None:
        self.validate_user_control()
        if not self.profile.layout.six or name not in app.SAVE_WORDS:
            raise invalid("meise_motion_memory_slot")
        link, cancel = self._live(), self._coordinator.cancel_command
        self._validate_write_link(link)
        loop = asyncio.get_running_loop()
        selected_at = loop.time() + app.SAVE_SELECTION_MS / 1000
        if await self._pause(app.SAVE_INTERRUPT_MS / 1000, cancel):
            note_frame_skipped()
            return
        await self._write(link, okin_nframe.frame40(app.SAVE_INTERRUPT), cancel, track=False)
        if await self._pause(max(0, selected_at - loop.time()), cancel):
            note_frame_skipped()
            return
        await self._write(link, self.profile.save(name), cancel)

    @property
    def supports_lights(self) -> bool:
        return not self.profile.layout.six and bool(self._coordinator.entry.data.get(CONF_HAS_LIGHT))

    @property
    def supports_light_toggle_control(self) -> bool:
        # The catalog button below belongs to the physical side only.
        return False

    async def lights_toggle(self) -> None:
        self.validate_user_control()
        if not self.supports_lights:
            raise self.not_supported("ambient light")
        await self.write_command(wire.control("light", self.profile.protocol))

    @property
    def supports_massage(self) -> bool:
        return bool(self._coordinator.entry.data.get(CONF_HAS_MASSAGE))

    async def massage_action(self, action: str) -> None:
        self.validate_user_control()
        if not self.supports_massage:
            raise self.not_supported("massage")
        link, cancel = self._live(), self._coordinator.cancel_command
        await self._write(link, wire.control(action, self.profile.protocol), cancel)
        await self._check_state(link, cancel, track=False)

    async def set_massage(self, enabled: bool) -> None:
        await self.massage_action("massageAll" if enabled else "massageStopAll")

    async def _check_state(self, link: Link, cancel: asyncio.Event, *, track: bool) -> None:
        if (delay := self.profile.status_repeat_ms) is None:
            return
        frame = wire.AUXILIARY["checkState"]
        await self._write(link, frame, cancel, track=track)
        if not await self._pause(delay / 1000, cancel):
            await self._write(link, frame, cancel, track=track)
        elif track:
            note_frame_skipped()

    async def settings_refresh(self) -> None:
        link, cancel = self._live(), self._coordinator.cancel_command
        await self._write(link, wire.AUXILIARY["checkState"], cancel)
        await self._check_state(link, cancel, track=True)

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def _sync_clock(self, link: Link, cancel: asyncio.Event, *, track: bool) -> None:
        frame = wire.clock(self.profile.protocol, dt_util.now())
        for _ in range(self.profile.clock_count):
            await self._write(link, frame, cancel, track=track)

    async def sync_clock(self) -> None:
        await self._sync_clock(self._live(), self._coordinator.cancel_command, track=True)

    @property
    def alarm_capability(self) -> AlarmCapability:
        return AlarmCapability(
            wake_actions=self.profile.alarm_choices, weekdays=True, resource="*"
        )

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_user_control()
        if alarm.enabled and alarm.wake_action not in self.profile.alarm_choices:
            raise invalid("meise_motion_alarm_mode")

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        link, cancel = self._live(), self._coordinator.cancel_command
        if alarm.enabled:
            occurrence = alarm.occurrence() if not alarm.weekdays else alarm.reference_time
            data = self.profile.alarm(
                app.alarm_mask(alarm.weekdays, occurrence),
                alarm.wake_action, alarm.hour, alarm.minute,
            )
        else:
            data = self.profile.alarm_clear
        await self._write(link, data, cancel)
        if not await self._pause(0.3, cancel):
            await self._write(link, self.profile.alarm_query, cancel, track=False)

    async def alarm_refresh(self) -> None:
        await self.write_command(self.profile.alarm_query)

    @property
    def sleep_settings(self) -> bool:
        return self.profile.protocol == "sleep"

    def validate_sleep_settings(self) -> None:
        if not self.sleep_settings:
            raise invalid("meise_motion_sleep_required")

    async def set_privacy(self, enabled: bool) -> None:
        self.validate_sleep_settings()
        link, cancel = self._live(), self._coordinator.cancel_command
        with self.sent_state(
            PRIVACY(enabled), *(CLEAR_LIVE if enabled else ()),
            is_current=lambda: self._link is link and self.client is link.client and link.client.is_connected,
        ):
            await self._write(
                link, wire.AUXILIARY["openPrivacyMode" if enabled else "closePrivacyMode"], cancel
            )
        await self._check_state(link, cancel, track=False)

    async def set_anti_snore(self, enabled: bool, position: int, level: int) -> None:
        self.validate_sleep_settings()
        self.validate_user_control()
        link, cancel = self._live(), self._coordinator.cancel_command
        frame = wire.anti_snore(enabled, level, position)
        await self._write(link, frame, cancel)
        if await self._pause(ANTI_SNORE_REPEAT_SECONDS, cancel):
            note_frame_skipped()
            return
        await self._write(link, frame, cancel)
        await self._check_state(link, cancel, track=False)

    async def anti_snore_demo(self, position: int) -> None:
        self.validate_sleep_settings()
        self.validate_user_control()
        link, cancel = self._live(), self._coordinator.cancel_command
        self._validate_write_link(link)
        generation = self._coordinator.connection_generation
        frame = wire.anti_snore(True, 1, position, demo=True)
        if cancel.is_set():
            note_frame_skipped()
            return
        async with self.releasing(lambda: self._release(link, generation)):
            await self._write(link, frame, cancel, on_submit=self._position_started)
            if await self._pause(ANTI_SNORE_REPEAT_SECONDS, cancel):
                note_frame_skipped()
                return
            await self._write(link, frame, cancel, on_submit=self._position_started)

    async def _write_history_pair(self, link: Link, frame: bytes, cancel: asyncio.Event) -> None:
        await self._write(link, frame, cancel)
        if await self._pause(0.1, cancel):
            note_frame_skipped()
            raise invalid("meise_motion_history_cancelled")
        await self._write(link, frame, cancel)
        if cancel.is_set():
            raise invalid("meise_motion_history_cancelled")

    async def read_history(
        self, *, all_records: bool, acknowledge: bool = False
    ) -> dict[str, JsonValueType]:
        self.validate_sleep_settings()
        if self._history is not None:
            raise invalid("meise_motion_history_busy")
        link, cancel = self._live(), self._coordinator.cancel_command
        self._validate_write_link(link)
        key = "gainAllHistoricalData" if all_records else "gainNewHistoricalData"
        transfer = self._history = HistoryRead()
        try:
            await self._write_history_pair(link, wire.AUXILIARY[key], cancel)
            await transfer.collect(lambda: self._validate_write_link(link), cancel)
            response = transfer.response()
            if acknowledge:
                if transfer.has_reply:
                    await self._write_history_pair(link, wire.AUXILIARY["confirmGainHistoryData"], cancel)
                response["acknowledged"] = transfer.has_reply
            return response
        finally:
            self._history = None

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs = [
            ControllerButtonSpec(
                "meise_motion_settings_refresh", "Refresh settings",
                lambda c: cast(MeiseMotionController, c).settings_refresh(), diagnostic=True,
            ),
            ControllerButtonSpec(
                "meise_motion_alarm_refresh", "Refresh alarm",
                lambda c: cast(MeiseMotionController, c).alarm_refresh(), diagnostic=True,
            ),
        ]
        if self.supports_lights and (light := catalog_button(
            "meise_motion_light", "Toggle light", lambda c: c.lights_toggle(),
            kind=Kind.LIGHT, combine_sides=False, cancel_movement=False, scheduler_resource="*",
        )) is not None:
            specs.append(light)
        if self.profile.layout.six:
            specs.extend(
                save_button(
                    f"meise_motion_save_{key}", label,
                    lambda c, name=key: cast(MeiseMotionController, c).save_position(name),
                    enforce_confirmation=True,
                )
                for key, label in (("zero_g", "Save zero gravity"), ("tv", "Save TV position"))
            )
        if self.sleep_settings:
            specs.extend(
                ControllerButtonSpec(
                    f"meise_motion_anti_snore_demo_{name}",
                    f"Test anti-snore {name} movement",
                    lambda c, position=position: cast(MeiseMotionController, c).anti_snore_demo(position),
                    translation_key=f"meise_motion_anti_snore_demo_{name}",
                    icon="mdi:sleep",
                    requires_confirmation=True,
                    enforce_confirmation=True,
                    combine_sides=False,
                    cancel_movement=True,
                    invalidates_position=True,
                    scheduler_resource="*",
                )
                for name, position in app.POSITIONS.items()
            )
        if self.supports_massage:
            for key, label, action in app.MASSAGE:
                button = catalog_button(
                    f"meise_motion_massage_{key}", label,
                    lambda c, action=action: cast(MeiseMotionController, c).massage_action(action),
                    kind=Kind.MASSAGE,
                )
                if button is not None:
                    specs.append(button)
        return tuple(specs)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        specs = []
        if self.supports_massage:
            specs.append(ControllerSwitchSpec(
                "meise_motion_massage", "meise_motion_massage",
                lambda c, enabled: cast(MeiseMotionController, c).set_massage(enabled),
                icon="mdi:vibrate", card=CARD_MASSAGE, assumed_state=True,
            ))
        if self.sleep_settings:
            specs.append(ControllerSwitchSpec(
                "meise_motion_privacy", "meise_motion_privacy",
                lambda c, enabled: cast(MeiseMotionController, c).set_privacy(enabled),
                state_key=PRIVACY, icon="mdi:eye-off",
            ))
        return tuple(specs)

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        alarm = ControllerStateBinarySensorSpec(
            "meise_motion_alarm_enabled", "meise_motion_alarm_enabled",
            ALARM_ENABLED, "mdi:alarm", entity_registry_enabled_default=True,
        )
        if not self.sleep_settings:
            return (alarm,)
        return (
            alarm,
            ControllerStateBinarySensorSpec(
                "meise_motion_anti_snore", "meise_motion_anti_snore", ANTI_SNORE, "mdi:sleep",
            ),
            sleep_flag_binary_sensor_spec("bed_presence", str(PRESENCE), PRESENCE),
            sleep_flag_binary_sensor_spec(
                "body_movement", str(MOVEMENT), MOVEMENT, attribute_keys=(MOVEMENT_SAMPLES,),
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        alarm = ControllerStateSensorSpec(
            "meise_motion_alarm_time", "meise_motion_alarm_time", ALARM_TIME, "mdi:alarm",
            entity_registry_enabled_default=True,
            attribute_keys=(ALARM_WEEKDAYS, ALARM_POSITION),
        )
        if not self.sleep_settings:
            return (alarm,)
        return (
            alarm,
            ControllerStateSensorSpec(
                str(ANTI_SNORE_LEVEL), str(ANTI_SNORE_LEVEL), ANTI_SNORE_LEVEL, "mdi:sleep",
                entity_registry_enabled_default=True,
            ),
            sleep_rate_sensor_spec("heart_rate", str(HEART_RATE), HEART_RATE),
            sleep_rate_sensor_spec("breathing_rate", str(BREATHING_RATE), BREATHING_RATE),
        )


async def build_controller(ctx: BuildContext) -> MeiseMotionController:
    if (layout := app.LAYOUTS.get(str(ctx.data.get(CONF_PRODUCT_TYPE)))) is None:
        raise invalid("meise_motion_layout")
    name = next((
        candidate for candidate in (
            ctx.live_device_name, ctx.advertisement_local_name, ctx.advertisement_name,
        )
        if candidate and not is_mac_like_name(candidate)
    ), "")
    if ctx.client is not None and not app.admits_name(name):
        raise BedNotConnectedError("meise_motion_receiver")
    protocol = (
        resolve_protocol(name, ctx.manufacturer_data or {}) if ctx.client is not None else "unknown"
    )
    return MeiseMotionController(ctx.coordinator, app.Profile(layout, protocol))
