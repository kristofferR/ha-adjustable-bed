"""NeomotionF and Avanti Motion commands on one explicitly configured, admitted receiver."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import asdict, replace
from typing import TYPE_CHECKING, Final, cast

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...card import CARD_MASSAGE
from ...codec import jiecang as codec
from ...command_scheduler import current_command_context, note_frame_skipped
from ...const import CONF_HAS_LIGHT, CONF_HAS_MASSAGE, CONF_JIECANG_APP_TRANSPORT
from ...controller_state import StateUpdate
from ...errors import BedNotConnectedError, invalid
from ...profiles.jiecang import (
    MOTION_LIGHT_DEFAULT,
    MOTION_LIGHT_TIMERS,
    MOTION_RENAME_REPEAT_MS,
    NEOMOTION,
    NEOMOTION_LIGHT_FALLBACK,
    NEOMOTION_TRANSPORT_CHOICES,
    JiecangProfile,
    Layout,
    Tap,
    is_bilateral,
    memory_command,
    preset_command,
)
from ...state_keys import (
    AUTOMATIC_LIGHT,
    LIGHT_LEVEL,
    LIGHT_TIMER_OPTION,
    UNDER_BED_LIGHTS_ON,
    UNDER_BED_LIGHTS_RGB,
    StateKey,
    massage_intensity,
)
from ..base import require_controller
from ..entity_specs import ControllerNumberSpec
from ..family_actions import YogaPresetActions
from .qualified import QualifiedJiecangController, Receiver, _Session, receiver_roles

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from bleak import BleakClient

    from ...coordinator import AdjustableBedCoordinator
    from ..base import BedController
    from ..builder import BuildContext
    from ..entity_specs import MotorControlSpec
    from ..lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)
_ZONES: dict[str, codec.MassageZone] = {"head": "back", "left": "back", "foot": "legs", "right": "right"}
_SPLIT_BACK_ZONES: dict[str, codec.MassageZone] = {"split_left": "back", "split_right": "right"}
_PRESETS = ("flat", "zero_g", "anti_snore", "memory_1", "memory_2")
_AVAILABLE: Final = StateKey[tuple[bool, bool]]("neomotion_controls")
_LIGHT_RELEASES = ((80, codec.SHORT_RELEASE), (80, codec.LONG_RELEASE))


def select_receiver(client: BleakClient, address: str, transport: str = "auto") -> Receiver:
    if not client.is_connected:
        raise BedNotConnectedError()
    if client.address.casefold() != address.casefold():
        raise BedNotConnectedError("neomotion_address")
    choices = {
        codec.TRANSPORTS[key].service_uuid: key
        for key in NEOMOTION.transports if transport in ("auto", key)
    }
    # The app overwrites its role slots as it visits successive copies of a
    # service. Keep the last complete copy while keeping its roles together.
    candidates = {
        key: receiver for service in client.services
        if (key := choices.get(service.uuid.lower())) is not None
        and (receiver := receiver_roles(service, key, notify_only=True, require_name_notify=False)) is not None
    }
    if len(candidates) > 1:
        raise BedNotConnectedError("neomotion_transport_ambiguous")
    if not candidates:
        raise BedNotConnectedError("neomotion_gatt")
    return next(iter(candidates.values()))


class MotionController(QualifiedJiecangController[_Session], YogaPresetActions):
    """Shared clock, alarms, lights, massage and two-write Bluetooth naming."""

    app_profile: JiecangProfile
    address_error = "neomotion_address"
    gatt_error = "neomotion_gatt"
    layout_error = "neomotion_layout"
    readiness_error = "neomotion_layout_report"
    use_android_write_type = True
    brightness_repeats = 1

    def __init__(
        self, coordinator: AdjustableBedCoordinator, layout: Layout, *, light: bool, massage: bool,
        transport: str = "auto",
    ) -> None:
        super().__init__(coordinator, self.app_profile, layout, _Session)
        self._transport = transport
        self._has_light = light
        self._has_massage = massage
        self._reports_from: _Session | None = None
        self._yoga = self._color_visible = False
        self._rgb: codec.RGBState | None = None
        self._light_on: bool | None = MOTION_LIGHT_DEFAULT.on
        self._human: bool | None = None
        self._alarm: codec.AlarmState | None = None
        self._alarm_visible = False
        self._clock_requested = False
        self._clock_pending = 0
        self._clock_task: asyncio.Task[None] | None = None
        self._startup_clock_task: asyncio.Task[None] | None = None
        self._name_writable = False

    def _select_receiver(self, client: BleakClient) -> Receiver:
        raise NotImplementedError

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        await super().start_notify(callback)
        if (link := self._session) is not None and self._reports_from is link and self._clock_pending:
            self._queue_clock_reply(link)

    @property
    def has_dynamic_buttons(self) -> bool:
        return True

    @property
    def has_dynamic_controller_entities(self) -> bool:
        return True

    def _on_report(self, session: _Session, report: codec.Notification) -> None:
        if self._reports_from is not session:
            self._reports_from = session
            self._rgb = self._human = self._alarm = None
            self._light_on = MOTION_LIGHT_DEFAULT.on
            self._yoga = self._color_visible = False
            self._alarm_visible = self._clock_requested = False
            self._clock_pending = 0
        previous = self._yoga, self._color_visible
        if report.capabilities is not None:
            self._yoga = report.capabilities.yoga
            self._color_visible = self._picker_allowed(report.capabilities)
        if report.alarm_visible:
            self._alarm_visible = True
        if report.alarm is not None:
            self._alarm = report.alarm

        if self._has_light:
            self._update_light(report)
        if self._has_massage:
            self._update_massage(report)
        available = self._yoga, self._color_visible
        if session.admitted and available != previous:
            self.forward_controller_state_updates(_AVAILABLE(available))

        if report.clock_requested:
            self._clock_requested = True
            self._clock_pending += 1
            self._queue_clock_reply(session)

    def _picker_allowed(self, capabilities: codec.Capabilities) -> bool:
        return capabilities.light_config

    def _queue_clock_reply(self, link: _Session) -> None:
        if not link.subscribed or (self._clock_task is not None and not self._clock_task.done()):
            return
        startup = not link.admitted
        self._clock_task = self._coordinator.hass.async_create_task(
            self._reply_to_clock(link, startup=startup)
        )
        if startup:
            self._startup_clock_task = self._clock_task

    async def async_after_connect(self, session: ControllerSession) -> None:
        link = self._live()
        name = link.receiver.name
        self._name_writable = name is not None and bool(
            {"write", "write-without-response"}.intersection(name.properties)
        )
        self.forward_controller_state_updates(_AVAILABLE((self._yoga, self._color_visible)))
        if self._has_light:
            self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(self._light_on))
        if self._startup_clock_task is not None:
            await self._startup_clock_task

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._reports_from = None
        self._clock_task = self._startup_clock_task = None

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        specs = super().motor_control_specs
        if not self._divided and self._configured_layout != "standard_3_split_upper":
            return specs
        aliases = {"back": "motion_bed_left_back"}
        if self._divided and self._configured_layout != "split_after_bilateral":
            aliases["legs"] = "motion_bed_left_legs"
        return tuple(replace(spec, translation_key=aliases.get(spec.key, spec.translation_key)) for spec in specs)

    def _clock_frame(self) -> bytes:
        return codec.clock(dt_util.now(), iso_weekday=self.profile.clock_iso_weekday)

    async def _reply_to_clock(self, session: _Session, *, startup: bool) -> None:
        async def reply(controller: BedController) -> None:
            if controller is self and self._current(session) and session.admitted:
                await self._write(
                    session, self._clock_frame(), self._coordinator.cancel_command,
                    command_frame=False,
                )

        while self._current(session) and self._clock_pending:
            # Avanti answers each request. Neomotion coalesces overlapping requests.
            self._clock_pending = 0 if self.profile is NEOMOTION else self._clock_pending - 1
            try:
                if startup:
                    # The notification session is qualified before the app shows motion controls.
                    await self._write(session, self._clock_frame(), asyncio.Event(), command_frame=False)
                else:
                    await self._coordinator.async_execute_controller_command(reply, cancel_running=False)
            except (ConnectionError, TimeoutError, BleakError):
                _LOGGER.debug("Bed clock request expired with the connection")
            if self.profile is NEOMOTION:
                return

    @property
    def supports_clock_sync(self) -> bool:
        return self._layout_verified and self._clock_requested

    async def sync_clock(self) -> None:
        self._live()
        if not self.supports_clock_sync:
            raise invalid("clock_sync_not_supported", device_name=self._coordinator.name)
        await self.write_command(self._clock_frame())

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "alarm_supported": self._alarm_visible,
            "alarm": asdict(self._alarm) if self._alarm is not None else None,
        }

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if not self._layout_verified or not self._alarm_visible:
            return None
        return AlarmCapability(
            wake_actions=self._alarm_actions,
            weekdays=True,
            massage_levels=3 if self._has_massage else 0,
            confirm_actions=frozenset({"memory_1", "memory_2"}),
        )

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        self._live()
        capability = self.alarm_capability
        if capability is None:
            raise invalid("alarm_not_supported", device_name=self._coordinator.name)

        if not alarm.enabled and not alarm.time_provided:
            if self._alarm is None or self._alarm.wake is None:
                raise invalid("neomotion_alarm_state")
            state = replace(self._alarm, enabled=False)
        else:
            if alarm.wake_action not in capability.wake_actions:
                raise invalid(
                    "alarm_wake_action_not_supported", wake_action=alarm.wake_action,
                    wake_actions=", ".join(capability.wake_actions), device_name=self._coordinator.name,
                )
            if not self._has_massage and (alarm.head_massage_level or alarm.foot_massage_level):
                raise invalid("not_supported_by_bed", feature="alarm massage")
            state = codec.AlarmState(
                alarm.enabled, tuple(day in alarm.weekdays for day in range(7)),
                alarm.hour, alarm.minute, cast("codec.StoredWake", alarm.wake_action),
                *self._alarm_levels(alarm),
            )
        assert state.wake is not None
        frame = codec.alarm_for_code(
            state.enabled, state.weekdays, state.hour, state.minute, self.profile.wake_codes[state.wake],
            state.back_level, state.leg_level,
        )
        await self._write_alarm(state, frame)

    def _alarm_levels(self, alarm: AlarmRequest) -> tuple[int, int]:
        """The two massage bytes of a new alarm, in wire order."""
        return alarm.head_massage_level, alarm.foot_massage_level

    async def _write_alarm(self, state: codec.AlarmState, frame: bytes) -> None:
        session = self._live()

        def written() -> None:
            # Turning the alarm off later repeats this time, not an older reported one.
            if self._current(session):
                self._alarm = state

        await self._write(session, frame, self._coordinator.cancel_command, on_written=written)

    @property
    def supports_preset_yoga(self) -> bool:
        return self._layout_verified and self._yoga

    @property
    def _alarm_actions(self) -> tuple[str, ...]:
        if not self._layout_verified:
            return ()
        return (*_PRESETS, "yoga") if self.supports_preset_yoga else _PRESETS

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return self._alarm_actions

    @property
    def _divided(self) -> bool:
        return is_bilateral(self._configured_layout)

    @property
    def supports_massage(self) -> bool:
        return self._layout_verified and self._has_massage

    @property
    def supports_massage_intensity_control(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_mode_step_control(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_off_control(self) -> bool:
        return self.supports_massage

    @property
    def massage_intensity_max(self) -> int:
        return 3

    @property
    def _massage_zones(self) -> tuple[str, str]:
        if self._divided or self._configured_layout == "standard_3_split_upper":
            return ("head", "right")
        return ("head", "foot")

    @property
    def _massage_zone_groups(self) -> tuple[tuple[str, ...], ...]:
        if self._configured_layout == "split_after_bilateral":
            return (self._massage_zones, tuple(_SPLIT_BACK_ZONES))
        return (self._massage_zones,)

    @property
    def massage_intensity_zones(self) -> list[str]:
        return list(self._massage_zones) if self.supports_massage else []

    @property
    def _has_split_back_massage(self) -> bool:
        return self.supports_massage and self._configured_layout == "split_after_bilateral"

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        if not self._has_split_back_massage:
            return ()

        def setter(zone: str) -> Callable[[BedController, float], Awaitable[None]]:
            async def set_level(controller: BedController, level: float) -> None:
                await require_controller(controller, MotionController).set_massage_intensity(zone, int(level))

            return set_level

        return (
            ControllerNumberSpec(
                "neomotion_split_left_massage_intensity", "neomotion_split_left_massage_intensity",
                massage_intensity("split_left"), 0, self.massage_intensity_max, 1,
                setter("split_left"), card=CARD_MASSAGE,
            ),
            ControllerNumberSpec(
                "neomotion_split_right_massage_intensity", "neomotion_split_right_massage_intensity",
                massage_intensity("split_right"), 0, self.massage_intensity_max, 1,
                setter("split_right"), card=CARD_MASSAGE,
            ),
        )

    def _update_massage(self, report: codec.Notification) -> None:
        wires = (report.massage_back, report.massage_legs)
        for group in self._massage_zone_groups:
            for zone, wire in zip(group, wires, strict=True):
                if wire is not None:
                    self.forward_controller_state_updates(
                        massage_intensity(zone)(self.profile.massage_levels.index(wire))
                    )

    def _massage_tap(self, *, divided: bool) -> Tap:
        return Tap(release_after_ms=500, release=codec.LONG_RELEASE) if divided else Tap()

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if not 0 <= level <= self.massage_intensity_max:
            raise invalid("not_supported_by_bed", feature="selecting massage intensity")
        if zone in self.massage_intensity_zones:
            target, divided = _ZONES[zone], self._divided
        elif self._has_split_back_massage and zone in _SPLIT_BACK_ZONES:
            target, divided = _SPLIT_BACK_ZONES[zone], False
        else:
            raise invalid("not_supported_by_bed", feature="selecting massage intensity")
        frame = codec.massage(target, self.profile.massage_levels[level], bilateral=divided)
        with self.sent_state(massage_intensity(zone)(level)):
            await self._tap(frame, self._massage_tap(divided=divided))

    async def massage_mode_step(self) -> None:
        if not self.supports_massage:
            raise invalid("not_supported_by_bed", feature="changing massage mode")
        await self._tap(
            codec.massage_mode(bilateral=self._divided),
            Tap(release_after_ms=1000, release=codec.LONG_RELEASE),
        )

    async def massage_off(self) -> None:
        if not self.supports_massage:
            raise invalid("not_supported_by_bed", feature="stopping massage")
        with self.sent_state(
            *(massage_intensity(zone)(0) for group in self._massage_zone_groups for zone in group)
        ):
            await self.write_command(codec.massage_stop(bilateral=self._divided))

    @property
    def supports_lights(self) -> bool:
        return self._layout_verified and self._has_light

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.supports_lights

    @property
    def publishes_rgb_light_state(self) -> bool:
        return True

    @property
    def supports_light_color_control(self) -> bool:
        return self.supports_lights and not self._divided and self._color_visible

    @property
    def has_dynamic_light_color_modes(self) -> bool:
        return self._has_light

    @property
    def uses_native_rgb_power(self) -> bool:
        return True

    @property
    def supported_color_mode(self) -> str | None:
        if not self.supports_lights:
            return None
        return "rgb" if self.supports_light_color_control else "onoff"

    @property
    def supported_color_modes(self) -> frozenset[str]:
        return frozenset((mode,)) if (mode := self.supported_color_mode) is not None else frozenset()

    @property
    def supports_light_level_control(self) -> bool:
        return self.supports_light_color_control

    @property
    def supports_light_state_feedback(self) -> bool:
        return self.supports_lights

    @property
    def supports_light_timer(self) -> bool:
        return self.supports_light_color_control

    @property
    def light_timer_options(self) -> list[str]:
        return [str(seconds) for seconds in MOTION_LIGHT_TIMERS]

    @property
    def light_level_max(self) -> int:
        return 100

    @property
    def preserves_unknown_rgb_power(self) -> bool:
        return True

    @property
    def supports_automatic_light(self) -> bool:
        return self.supports_light_color_control

    def _update_light(self, report: codec.Notification) -> None:
        if report.automatic_light is not None and not self._divided:
            self._color_visible = True
            self._human = report.automatic_light == 0
            self.forward_controller_state_updates(AUTOMATIC_LIGHT(self._human))
        if report.rgb is not None:
            self._rgb = report.rgb
            self._light_on = report.rgb.on
            self._publish_rgb(report.rgb)
        elif report.legacy_light is not None:
            self._light_on = report.legacy_light
            self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(self._light_on))

    def _publish_rgb(self, rgb: codec.RGBState) -> None:
        self.forward_controller_state_updates(
            UNDER_BED_LIGHTS_ON(rgb.on), UNDER_BED_LIGHTS_RGB((rgb.red, rgb.green, rgb.blue)),
            LIGHT_LEVEL(rgb.brightness), self._timer_update(rgb),
        )

    @staticmethod
    def _timer_update(rgb: codec.RGBState) -> StateUpdate:
        """Another app can store a time this one does not offer."""
        return LIGHT_TIMER_OPTION(str(rgb.seconds) if rgb.seconds in MOTION_LIGHT_TIMERS else None)

    def _known_rgb(self) -> codec.RGBState:
        self._live()
        if not self.supports_light_color_control:
            raise invalid("neomotion_light_state")
        return self._rgb or MOTION_LIGHT_DEFAULT

    @staticmethod
    def _rgb_frame(state: codec.RGBState) -> bytes:
        return codec.rgb(state.red, state.green, state.blue, state.brightness, state.seconds, state.on)

    async def _set_light_power(self, on: bool | None) -> None:
        session = self._live()
        if not self.supports_lights:
            raise invalid("not_supported_by_bed", feature="changing the under-bed light")
        if on is None:
            on = not self._light_on
        elif self._light_on is None:
            raise invalid("neomotion_light_state")
        elif self._light_on == on:
            return
        state = self._rgb or MOTION_LIGHT_DEFAULT
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        sent_at: float | None = None

        def invalidate_power() -> None:
            self._light_on = None
            self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(None))

        def fallback_submitted() -> None:
            nonlocal sent_at
            sent_at = loop.time()
            invalidate_power()

        # The main light button always follows RGB with the legacy toggle.
        try:
            started = loop.time()
            if await self._write(
                session, self._rgb_frame(replace(state, on=on)), cancel, on_submit=invalidate_power,
            ):
                if not await self._pause(150 - (loop.time() - started) * 1000, cancel):
                    await self._write(session, NEOMOTION_LIGHT_FALLBACK, cancel, on_submit=fallback_submitted)
        finally:
            if sent_at is not None:
                await self._release_schedule(session, _LIGHT_RELEASES, sent_at, current_command_context())

    async def lights_on(self) -> None:
        await self._set_light_power(True)

    async def lights_off(self) -> None:
        await self._set_light_power(False)

    async def lights_toggle(self) -> None:
        await self._set_light_power(None)

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        red, green, blue = rgb_color
        state = replace(self._known_rgb(), red=red, green=green, blue=blue, on=True)
        await self._write_picker(state)

    async def set_light_color_with_level(
        self, rgb_color: tuple[int, int, int], level: int,
    ) -> None:
        red, green, blue = rgb_color
        state = replace(self._known_rgb(), red=red, green=green, blue=blue, brightness=level, on=True)
        await self._write_picker(state, repeats=self.brightness_repeats)

    async def set_light_level(self, level: int) -> None:
        state = replace(self._known_rgb(), brightness=level, on=True)
        await self._write_picker(state, repeats=self.brightness_repeats)

    async def set_light_timer(self, timer_option: str) -> None:
        if timer_option not in self.light_timer_options:
            raise invalid("neomotion_light_state")
        state = replace(self._known_rgb(), seconds=int(timer_option), on=True)
        await self._write_picker(state, repeats=1)

    async def _write_picker(self, rgb: codec.RGBState, *, repeats: int = 0) -> None:
        previous = self._rgb
        session = self._live()
        cancel = self._coordinator.cancel_command

        def written() -> None:
            if self._rgb is previous:
                self._rgb = rgb
                self._light_on = True

        with self.sent_state(
            UNDER_BED_LIGHTS_ON(True), UNDER_BED_LIGHTS_RGB((rgb.red, rgb.green, rgb.blue)),
            LIGHT_LEVEL(rgb.brightness), self._timer_update(rgb),
            is_current=lambda: self._current(session) and self._rgb is rgb,
        ):
            loop = asyncio.get_running_loop()
            started = loop.time()

            def mark_start() -> None:
                nonlocal started
                started = loop.time()

            if await self._write(
                session, self._rgb_frame(rgb), cancel, on_submit=mark_start, on_written=written,
            ):
                for sent in range(1, repeats + 1):
                    wait = sent * 100 - (loop.time() - started) * 1000 if self.profile.fixed_rate else 100
                    # Every repeat is the same complete state, so a STOP here loses nothing.
                    if await self._pause(wait, cancel):
                        return
                    await self._write(session, self._rgb_frame(rgb), cancel)

    async def set_automatic_light(self, enabled: bool) -> None:
        self._live()
        if not self.supports_automatic_light or self._human is None:
            raise invalid("neomotion_light_state")
        if self._human != enabled:
            self._human = None
            self.forward_controller_state_updates(AUTOMATIC_LIGHT(None))
            await self.write_command(codec.AUTOMATIC_LIGHT_TOGGLE)

    @property
    def supports_device_rename(self) -> bool:
        return self._layout_verified and self._name_writable

    @property
    def device_rename_needs_live_validation(self) -> bool:
        return True

    def validate_device_rename(self, name: str) -> None:
        link = self._live()
        if not self.supports_device_rename:
            raise invalid("not_supported_by_bed", feature="changing the Bluetooth name")
        try:
            self._name_rule.encode(name)
        except ValueError as error:
            raise invalid("neomotion_name") from error
        if self._wrapped_name(link.receiver) and 10 <= len(name) <= 15:
            raise invalid("neomotion_name_length")

    def _wrapped_name(self, receiver: Receiver) -> bool:
        return receiver.transport == "g3"

    def _format_command_trace_payload(self, command: bytes) -> dict[str, object] | None:
        if not command.startswith(b"\xf1\xf1"):
            return {"redacted": True, "length": len(command), "command": "rename"}
        return super()._format_command_trace_payload(command)

    async def rename_device(self, name: str) -> None:
        self.validate_device_rename(name)
        link = self._live()
        target = link.receiver.name
        assert target is not None
        frame = self._name_rule.encode(name)
        if self._wrapped_name(link.receiver):
            frame = codec.g3_name(frame)
        cancel = self._coordinator.cancel_command
        started = asyncio.get_running_loop().time()
        if await self._write(link, frame, cancel, characteristic=target):
            elapsed_ms = (asyncio.get_running_loop().time() - started) * 1000
            if await self._pause(MOTION_RENAME_REPEAT_MS - elapsed_ms, cancel):
                note_frame_skipped()
                return
            await self._write(link, frame, cancel, characteristic=target)


class NeomotionController(MotionController):
    app_profile = NEOMOTION
    tap_to_stop_recall = True

    async def preset_yoga(self) -> None:
        await self.hold_control("yoga", self.profile.recall.repeat_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        session = self._live()
        if control not in self.held_control_options:
            raise invalid("neomotion_preset")
        self.validate_hold_control(control, duration_ms)
        if control in ("memory_1", "memory_2"):
            frame = memory_command(self.profile, int(control[-1]))
        else:
            frame = preset_command(self.layout, cast("codec.Preset", control))
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        interval = self.profile.recall.repeat_ms
        deadline = loop.time() + duration_ms / 1000
        submitted = False

        def on_submit(_: float) -> None:
            nonlocal submitted
            submitted = True

        try:
            await self._repeat(
                session, frame, (duration_ms + interval - 1) // interval, interval, cancel,
                on_submit=on_submit, deadline=deadline,
            )
            await self._pause((deadline - loop.time()) * 1000, cancel)
        finally:
            if submitted:
                await self._release(session, codec.LONG_RELEASE, 0, current_command_context())

    async def _preset(self, preset: codec.Preset) -> None:
        await self.hold_control(preset, self.profile.recall.repeat_ms)

    async def preset_memory(self, memory_num: int) -> None:
        await self.hold_control(f"memory_{memory_num}", self.profile.recall.repeat_ms)

    def _select_receiver(self, client: BleakClient) -> Receiver:
        return select_receiver(client, self._coordinator.address, self._transport)


async def build_controller(ctx: BuildContext) -> NeomotionController:
    layout = next((layout for layout in NEOMOTION.layouts if layout == ctx.variant), None)
    if layout is None:
        raise BedNotConnectedError("neomotion_layout")
    transport = ctx.data.get(CONF_JIECANG_APP_TRANSPORT, "auto")
    if transport not in NEOMOTION_TRANSPORT_CHOICES:
        raise BedNotConnectedError("neomotion_gatt")
    return NeomotionController(
        ctx.coordinator, layout, light=ctx.data.get(CONF_HAS_LIGHT) is True,
        massage=ctx.data.get(CONF_HAS_MASSAGE) is True, transport=transport,
    )
