"""Current-link control for the MLILY 1.0.3 app."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak.backends.characteristic import BleakGATTCharacteristic
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...card import CARD_LIGHTING
from ...codec import richmat
from ...command_scheduler import current_command_context, note_frame_skipped
from ...const import BED_TYPE_MLILY_CLASSIC, CONF_RICHMAT_CLASSIC_THIRD_SERVICE
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, invalid
from ...execution import ExecutionCapabilities
from ...profiles.mlily_classic import FACEPLATES, Y6RM_TIMERS, Action, Faceplate, Preset
from ...state_keys import MASSAGE_TIMER_MINUTES
from ..base import CONTROLLER_GESTURE_RELEASE, BedController, require_controller
from ..builder import BuildContext
from ..cancellation import settled
from ..catalog_buttons import catalog_button, save_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    MotorControlSpec,
)
from ..richmat_classic import protocol
from ..richmat_classic.transport import Transport
from .receive import SettingsReplies
from .transport import select_link

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

_ALARM_ACTIONS = {"anti_snore": 0x46, "memory_1": 0x2E, "zero_g": 0x45, "memory_2": 0x2F}
_LED_TIMEOUT: Final = StateKey[int | None]("mlily_classic_led_timeout")
_SIDE: Final = StateKey[str | None]("mlily_classic_side")
_SIDE_MODES: Final = {"left": 0, "right": 1}
_LED_REPLIES: Final = ("led_on", "led_off")


class MlilyClassicController(BedController):
    """Faceplate choices and GATT encoding are independent."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        faceplate: str,
        device_name: str | None = None,
        third_service: bool = False,
    ) -> None:
        super().__init__(coordinator)
        if faceplate not in FACEPLATES:
            raise invalid("mlily_classic_faceplate")
        self.faceplate = faceplate
        self.profile: Faceplate = FACEPLATES[faceplate]
        self._device_name = device_name
        self._third_service = third_service
        self._link: Transport | None = None
        self._subscribed = False
        self._replies = SettingsReplies()
        self._seen: set[str] = set()
        self._side = "left"

    @property
    def persisted_app_state_key(self) -> str:
        return f"{BED_TYPE_MLILY_CLASSIC}:{self.faceplate}"

    @property
    def persisted_app_state(self) -> Mapping[str, object] | None:
        return {"side": self._side} if self.faceplate == "FNRM" else None

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        side = state.get("side", "left")
        if not isinstance(side, str) or side not in _SIDE_MODES:
            raise ValueError("Invalid saved control side")
        self._side = side

    @property
    def _side_available(self) -> bool:
        link = self._link
        return (
            self.faceplate == "FNRM" and link is not None
            and link.wire == "FRAMED" and self._is_current(link)
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if self.faceplate != "FNRM":
            return ()
        return (ControllerSelectSpec(
            "mlily_classic_side", "comfort_bed_side", _SIDE, tuple(_SIDE_MODES), self._select_side,
            available_fn=lambda ctrl: require_controller(ctrl, MlilyClassicController)._side_available,
        ),)

    @staticmethod
    async def _select_side(controller: BedController, side: str) -> None:
        target = require_controller(controller, MlilyClassicController)
        if not target._side_available or side not in _SIDE_MODES:
            raise invalid("option_unavailable")
        target._side = side
        target.forward_controller_state_updates(_SIDE(side))

    @property
    def execution(self) -> ExecutionCapabilities:
        return self.profile.execution

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def commands_share_timer(self) -> bool:
        return True

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def control_characteristic_uuid(self) -> str:
        return self._link.write.uuid if self._link else ""

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "faceplate": self.faceplate,
            "route": self._link.wire if self._link else None,
            "settings_replies": sorted(self._seen),
        }

    def _is_current(self, link: Transport) -> bool:
        return self._link is link and self.client is link.client and link.client.is_connected

    def _check_link(self, link: Transport) -> None:
        if not self._is_current(link):
            raise BedNotConnectedError

    def _current(self) -> Transport:
        if self.command_side is not None:
            raise invalid("side_not_supported")
        if self._link is None:
            raise BedNotConnectedError
        self._check_link(self._link)
        return self._link

    def _notification(
        self, link: Transport, sender: BleakGATTCharacteristic, data: bytearray
    ) -> None:
        if self._is_current(link):
            packet = bytes(data)
            self.forward_raw_notification(sender.uuid, packet)
            self._seen.update(self._replies.feed(packet))

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        client = self.client
        if client is None or not client.is_connected:
            raise BedNotConnectedError
        link = self._link
        first_subscription = link is None or not self._is_current(link)
        if first_subscription:
            link = select_link(client, third_service=self._third_service)
            self._replies = SettingsReplies()
            self._seen.clear()
            self._subscribed = False
            self._link = link
        assert link is not None
        if self._subscribed or not link.has_notifications:
            return
        try:
            result = await client.start_notify(link.notify, partial(self._notification, link))
            self._check_link(link)
            self._subscribed = result is not False
            if first_subscription and self._subscribed and link.wire == "FRAMED":
                await asyncio.sleep(protocol.STARTUP_MS / 1000)
                await self._write(link, protocol.INITIALIZE, asyncio.Event(), tracked=False)
            if first_subscription and self._side_available:
                self.forward_controller_state_updates(_SIDE(self._side))
        except BaseException:
            if self._link is link:
                self.on_disconnect()
            raise

    async def stop_notify(self) -> None:
        link = self._link
        if self._subscribed and link is not None and self._is_current(link):
            await link.client.stop_notify(link.notify)
            if self._is_current(link):
                self._subscribed = False

    def on_disconnect(self) -> None:
        self._link = None
        self._subscribed = False
        self._replies = SettingsReplies()
        self._seen.clear()
        if self.faceplate == "FNRM":
            self.forward_controller_state_updates(_SIDE(None))
        if self.supports_massage_timer:
            self.forward_controller_state_updates(MASSAGE_TIMER_MINUTES(None))
        super().on_disconnect()

    async def _write(
        self, link: Transport, packet: bytes, cancel: asyncio.Event, *,
        tracked: bool = True, on_submit: Callable[[], None] | None = None,
        command_factory: Callable[[], bytes] | None = None,
        repeat_count: int = 1, repeat_delay_ms: int = 100,
    ) -> None:
        await self._write_gatt_with_retry(
            link.write.uuid,
            packet,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel,
            response=link.response,
            characteristic=link.write,
            expected_client=link.client,
            before_write=partial(self._check_link, link),
            command_factory=command_factory,
            track_command_write=tracked,
            settle_write=True,
            write_timeout=10,
            on_submit=on_submit,
        )

    async def write_command(
        self, command: bytes, repeat_count: int = 1, repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._write(
            self._current(),
            command,
            cancel_event if cancel_event is not None else self._coordinator.cancel_command,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
        )

    async def _release(self, link: Transport, delay_ms: int, *, cleanup: bool, mode: int) -> None:
        await asyncio.sleep(delay_ms / 1000)
        if not self._is_current(link):
            return
        try:
            await self._write(link, protocol.release(link.wire, mode), asyncio.Event(), tracked=not cleanup)
        except ConnectionError:
            if self._is_current(link):
                raise
            return
        if cleanup and (context := current_command_context()) is not None:
            context.cleanup_stop_sent = True

    def motor_pulse_settings(self) -> tuple[int, int]:
        name, link = self._device_name, self._link
        tick_ms = (
            protocol.worker_interval(name, link.wire, rise=True)
            if link is not None and name is not None and len(name.strip()) >= 4
            else protocol.TICK_MS
        )
        return self._coordinator.motor_pulse_count, tick_ms

    async def _press(self, action: Action | None, *, held: bool = False) -> None:
        if action is None:
            raise self.not_supported("this remote control")
        link = self._current()
        mode = _SIDE_MODES[self._side]
        packet = protocol.control(action.payload(raw=link.wire == "RAW"), link.wire, mode)
        cancel = self._coordinator.cancel_command
        count, tick_ms = self.motor_pulse_settings()
        repeats = (self.leased_hold_refreshes(tick_ms) or count) if held else 1
        loop = asyncio.get_running_loop()
        submitted_at: float | None = None

        def submit() -> None:
            nonlocal submitted_at
            submitted_at = loop.time()

        async def release() -> None:
            if submitted_at is not None:
                delay = protocol.HELD_RELEASE_MS if held else protocol.TAP_RELEASE_MS
                await self._release(link, delay, cleanup=True, mode=mode)

        async with self.releasing(release):
            for index in range(repeats):
                if cancel.is_set():
                    note_frame_skipped()
                    break
                await self._write(link, packet, cancel, on_submit=submit)
                if index + 1 < repeats and submitted_at is not None:
                    # Time spent waiting for a writer cannot advance its interval.
                    remaining_ms = tick_ms - (loop.time() - submitted_at) * 1000
                    if remaining_ms > 0:
                        await self._wait_for_cancel(cancel, remaining_ms)

    async def move_back_up(self) -> None:
        await self._press(self.profile.back[0], held=True)

    async def move_back_down(self) -> None:
        await self._press(self.profile.back[1], held=True)

    async def move_legs_up(self) -> None:
        await self._press(self.profile.legs[0], held=True)

    async def move_legs_down(self) -> None:
        await self._press(self.profile.legs[1], held=True)

    async def stop_all(self) -> None:
        context = current_command_context()
        if CONTROLLER_GESTURE_RELEASE.get() or (
            context is not None
            and any(owner.cleanup_stop_sent for owner in context.preempted_contexts)
        ):
            return
        mode = _SIDE_MODES[self._side]
        await settled(self._release(self._current(), protocol.HELD_RELEASE_MS, cleanup=False, mode=mode))

    move_head_up = move_back_up
    move_head_down = move_back_down
    move_feet_up = move_legs_up
    move_feet_down = move_legs_down
    move_back_stop = move_legs_stop = move_head_stop = move_feet_stop = stop_all

    async def _move_both(self, up: bool) -> None:
        both = self.profile.both
        await self._press(both[0 if up else 1] if both is not None else None, held=True)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        # Only the back and legs positions have established actuator roles.
        axes = tuple(replace(axis, stop_scope="side") for axis in super().motor_control_specs[:2])
        if self.profile.both is None or None in self.profile.both:
            return axes
        return (*axes, MotorControlSpec(
            key="back_legs",
            translation_key="back_legs",
            open_fn=lambda controller: require_controller(controller, MlilyClassicController)._move_both(True),
            close_fn=lambda controller: require_controller(controller, MlilyClassicController)._move_both(False),
            stop_fn=lambda controller: controller.stop_all(),
            scheduler_resource="motor:*",
            stop_scope="side",
        ))

    @property
    def supports_preset_flat(self) -> bool:
        return self.profile.flat is not None

    @property
    def supports_preset_zero_g(self) -> bool:
        return self.profile.zero_g is not None

    @property
    def supports_preset_anti_snore(self) -> bool:
        return self.profile.anti_snore is not None

    @property
    def supports_preset_tv(self) -> bool:
        return self.profile.tv is not None

    @property
    def supports_preset_lounge(self) -> bool:
        return self.profile.lounge is not None

    @property
    def memory_slot_count(self) -> int:
        return len(self.profile.memories)

    @property
    def supports_memory_presets(self) -> bool:
        return self.memory_slot_count > 0

    @property
    def supports_memory_programming(self) -> bool:
        return self.supports_memory_presets

    def is_memory_slot_recallable(self, memory_num: int) -> bool:
        return (
            super().is_memory_slot_recallable(memory_num)
            and self.profile.memories[memory_num - 1] is not None
        )

    is_memory_slot_programmable = is_memory_slot_recallable

    async def preset_flat(self) -> None:
        await self._press(self.profile.flat)

    async def preset_zero_g(self) -> None:
        await self._press(self.profile.zero_g.recall if self.profile.zero_g else None)

    async def preset_anti_snore(self) -> None:
        await self._press(self.profile.anti_snore.recall if self.profile.anti_snore else None)

    async def preset_tv(self) -> None:
        await self._press(self.profile.tv.recall if self.profile.tv else None)

    async def preset_lounge(self) -> None:
        await self._press(self.profile.lounge.recall if self.profile.lounge else None)

    def _memory(self, memory_num: int) -> Preset:
        self.validate_memory_recall(memory_num)
        preset = self.profile.memories[memory_num - 1]
        assert preset is not None
        return preset

    async def preset_memory(self, memory_num: int) -> None:
        await self._press(self._memory(memory_num).recall)

    async def program_memory(self, memory_num: int) -> None:
        await self._press(self._memory(memory_num).save)

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.profile.light is not None

    @property
    def supports_lights(self) -> bool:
        return self.supports_light_toggle_control

    async def lights_toggle(self) -> None:
        await self._press(self.profile.light)

    @property
    def supports_massage(self) -> bool:
        return self.profile.has_massage

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_off_control(self) -> bool:
        return self.profile.massage_off is not None

    @property
    def supports_massage_toggle_control(self) -> bool:
        return self.profile.popup

    @property
    def supports_massage_mode_step_control(self) -> bool:
        return self.profile.massage_mode is not None

    @property
    def supports_head_massage_intensity_step_control(self) -> bool:
        return self.profile.massage_down is not None and self.profile.massage_down[0] is not None

    @property
    def supports_foot_massage_intensity_step_control(self) -> bool:
        return self.profile.massage_down is not None and self.profile.massage_down[1] is not None

    @property
    def supports_head_massage_intensity_up_control(self) -> bool:
        return self.profile.massage_up is not None and self.profile.massage_up[0] is not None

    @property
    def supports_foot_massage_intensity_up_control(self) -> bool:
        return self.profile.massage_up is not None and self.profile.massage_up[1] is not None

    @property
    def supports_massage_timer(self) -> bool:
        return self.profile.popup

    @property
    def massage_timer_options(self) -> list[int]:
        return list(Y6RM_TIMERS) if self.supports_massage_timer else []

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False

    @property
    def massage_timer_is_assumed(self) -> bool:
        return self.supports_massage_timer

    async def set_massage_timer(self, minutes: int) -> None:
        if not self.supports_massage_timer or minutes not in Y6RM_TIMERS:
            raise invalid("option_unavailable")
        await self._write_popup(richmat.command(Y6RM_TIMERS[minutes]), minutes)

    async def _write_popup(self, frame: bytes, minutes: int | None) -> None:
        link = self._current()
        with self.sent_state(MASSAGE_TIMER_MINUTES(minutes), is_current=partial(self._is_current, link)):
            await self._write(link, frame, self._coordinator.cancel_command)

    async def massage_off(self) -> None:
        await self._press(self.profile.massage_off)

    async def massage_toggle(self) -> None:
        if not self.profile.popup:
            raise self.not_supported("massage toggle")
        await self._write_popup(protocol.massage_popup("toggle"), None)

    async def massage_mode_step(self) -> None:
        await self._press(self.profile.massage_mode)

    async def _massage_step(self, zone: int, up: bool) -> None:
        actions = self.profile.massage_up if up else self.profile.massage_down
        await self._press(actions[zone] if actions is not None else None)

    async def massage_head_up(self) -> None:
        await self._massage_step(0, True)

    async def massage_head_down(self) -> None:
        await self._massage_step(0, False)

    async def massage_foot_up(self) -> None:
        await self._massage_step(1, True)

    async def massage_foot_down(self) -> None:
        await self._massage_step(1, False)

    @staticmethod
    async def _reset_settings(controller: BedController) -> None:
        target = require_controller(controller, MlilyClassicController)
        await target._press(target.profile.reset)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs: list[ControllerButtonSpec] = []

        async def save(controller: BedController, preset: Preset) -> None:
            await require_controller(controller, MlilyClassicController)._press(preset.save)

        for key, label, preset in (
            ("zero_g", "Save zero gravity", self.profile.zero_g),
            ("anti_snore", "Save anti-snore", self.profile.anti_snore),
            ("tv", "Save TV position", self.profile.tv),
            ("lounge", "Save lounge position", self.profile.lounge),
        ):
            if preset is not None:
                specs.append(save_button(f"mlily_classic_save_{key}", label, partial(save, preset=preset)))
        if self.profile.reset is not None:
            reset = catalog_button(
                "mlily_classic_reset", "Reset bed settings",
                self._reset_settings,
                requires_confirmation=True, enforce_confirmation=True,
            )
            assert reset is not None
            specs.append(reset)
        if self.profile.both is not None and None in self.profile.both:
            up = self.profile.both[0] is not None
            direction = "up" if up else "down"
            combined = catalog_button(
                f"mlily_classic_back_legs_{direction}", f"Back and legs {direction}",
                lambda controller: require_controller(controller, MlilyClassicController)._move_both(up),
                cancel_movement=True,
            )
            assert combined is not None
            specs.append(combined)
        refresh = catalog_button(
            "mlily_classic_refresh_settings", "Refresh available settings",
            lambda controller: controller.async_refresh_diagnostics(), diagnostic=True, enabled=False,
        )
        assert refresh is not None
        return (*specs, refresh)

    async def async_refresh_diagnostics(self) -> None:
        link = self._current()
        cancel = self._coordinator.cancel_command
        probes = [protocol.LAMP_QUERY, protocol.AROMA_QUERY]
        if self.profile.alarm:
            probes.insert(0, protocol.ALARM_QUERY)
        for index, packet in enumerate(probes):
            if index and await self._wait_for_cancel(cancel, protocol.QUERY_SPACING_MS):
                return
            await self._write(link, packet, cancel)

    @staticmethod
    async def _wait_for_cancel(cancel: asyncio.Event, delay_ms: float) -> bool:
        try:
            await asyncio.wait_for(cancel.wait(), delay_ms / 1000)
        except TimeoutError:
            return False
        return True

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if not self.profile.alarm:
            return None
        return AlarmCapability(
            wake_actions=tuple(_ALARM_ACTIONS), requires_wake_action=True, live_check=True,
        )

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if not self.profile.alarm:
            raise invalid("alarm_not_supported", device_name=self._coordinator.name)
        if alarm.enabled and alarm.wake_action not in _ALARM_ACTIONS:
            raise invalid(
                "alarm_wake_action_not_supported", device_name=self._coordinator.name,
                wake_action=alarm.wake_action, wake_actions=", ".join(_ALARM_ACTIONS),
            )

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        link = self._current()
        if "alarm_capable" not in self._seen:
            await self._query_setting(link, protocol.ALARM_QUERY)
        if "alarm_capable" not in self._seen:
            raise invalid("alarm_not_supported", device_name=self._coordinator.name)

    async def _query_setting(self, link: Transport, probe: bytes) -> None:
        cancel = self._coordinator.cancel_command
        await self._write(link, probe, cancel, tracked=False)
        if await self._wait_for_cancel(cancel, protocol.QUERY_SPACING_MS):
            raise asyncio.CancelledError
        self._check_link(link)

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return (ControllerNumberSpec(
            "mlily_classic_led_timeout",
            "richmat_resource_lamp_timeout",
            _LED_TIMEOUT,
            0, 300, 1,
            lambda controller, value: require_controller(controller, MlilyClassicController)._set_led_timeout(value),
            "s",
            assumed_state=True,
            entity_registry_enabled_default=False,
            card=CARD_LIGHTING,
        ),)

    async def _set_led_timeout(self, value: float) -> None:
        if not 0 <= value <= 300 or value != int(value):
            raise invalid("mlily_classic_led_timeout")
        link = self._current()
        await self._require_led(link)
        seconds = int(value)
        with self.sent_state(_LED_TIMEOUT(seconds), is_current=partial(self._is_current, link)):
            await self._write(
                link, richmat.light_timer(seconds >> 8, seconds),
                self._coordinator.cancel_command,
            )

    async def _require_led(self, link: Transport) -> None:
        if self._seen.isdisjoint(_LED_REPLIES):
            await self._query_setting(link, protocol.LAMP_QUERY)
        if self._seen.isdisjoint(_LED_REPLIES):
            raise invalid("mlily_classic_led_missing")

    async def set_led_color(self, rgb: tuple[int, int, int]) -> None:
        """Set the Settings accessory's color independently of the handset's light button."""
        link = self._current()
        await self._require_led(link)
        cancel = self._coordinator.cancel_command
        await self._write(link, richmat.rgb(*rgb), cancel)
        await self._wait_for_cancel(cancel, protocol.SETTINGS_SPACING_MS)

    async def set_aroma_timers(self, times: tuple[int, int, int]) -> None:
        link = self._current()
        if "aroma_capable" not in self._seen:
            await self._query_setting(link, protocol.AROMA_QUERY)
        if "aroma_capable" not in self._seen:
            raise invalid("mlily_classic_aroma_missing")
        cancel = self._coordinator.cancel_command
        for index, value in enumerate(times):
            if index and await self._wait_for_cancel(cancel, protocol.SETTINGS_SPACING_MS):
                note_frame_skipped()
                return
            await self._write(link, protocol.aroma(0x1B + index, value), cancel)

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        link = self._current()
        await self.check_alarm(alarm)
        self._check_link(link)
        cancel = self._coordinator.cancel_command
        second: bytes | None = None

        def first_frame() -> bytes:
            nonlocal second
            minutes = action = 0
            if alarm.enabled:
                minutes = alarm.minutes_until(dt_util.now()) if alarm.time_provided else 24 * 60
                action = _ALARM_ACTIONS[alarm.wake_action]
            first, second = richmat.countdown(minutes, action)
            return first

        await self._write(link, b"", cancel, command_factory=first_frame)
        if second is None:
            return
        if await self._wait_for_cancel(cancel, protocol.ALARM_SPACING_MS):
            note_frame_skipped()
            return
        await self._write(link, second, cancel)


async def build_controller(ctx: BuildContext) -> MlilyClassicController:
    return MlilyClassicController(
        ctx.coordinator,
        faceplate=ctx.variant or "",
        device_name=ctx.live_device_name,
        third_service=ctx.data.get(CONF_RICHMAT_CLASSIC_THIRD_SERVICE) is True,
    )
