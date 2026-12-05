"""Bounded direct control for the Harlequin adjustable mattress app."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from homeassistant.util import dt as dt_util

from ..alarm import AlarmCapability, AlarmRequest
from ..card import CARD_MASSAGE
from ..command_scheduler import command_frames_counted
from ..errors import BedNotConnectedError
from ..execution import HOLD_CEILING_MS, STREAM_HOLD, ExecutionCapabilities
from ..profiles import harlequin
from .base import CONTROLLER_GESTURE_RELEASE, require_controller
from .catalog_buttons import Kind, catalog_button, massage_button, save_button
from .entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
)
from .okin_uart import OkinUartController, _wait

if TYPE_CHECKING:
    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext


class HarlequinController(OkinUartController):
    """One ordinary Okin or XiaoBao receiver on the shared UART runtime."""

    gatt_error_key = "harlequin_receiver_mismatch"
    settle_writes = respect_lease_deadline = require_subscription_for_writes = True
    require_movement_write = True
    pace_from_submission = True
    write_timeout = 1.0
    refresh_ms = harlequin.REFRESH_MS
    release_ms = 0

    def __init__(
        self, coordinator: AdjustableBedCoordinator, profile: harlequin.HarlequinProfile
    ) -> None:
        super().__init__(coordinator)
        self.profile = profile
        self.stop_frame = profile.position(0)

    @property
    def execution(self) -> ExecutionCapabilities:
        return STREAM_HOLD

    @property
    def held_control_options(self) -> tuple[str, ...]:
        presets = () if self.profile.sleep else tuple(harlequin.PRESETS)
        return (*harlequin.DIRECTIONS, *presets, "stretch")

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported(control)
        if type(duration_ms) is not int or not 0 < duration_ms <= HOLD_CEILING_MS:
            raise self.not_supported("this hold duration")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        if control in harlequin.DIRECTIONS:
            await self._held(self.profile.position(harlequin.DIRECTIONS[control]), duration_ms)
        else:
            frame = self.profile.stretch if control == "stretch" else self.profile.recall(control)
            await self._held(
                frame, min(duration_ms, harlequin.PRESET_HOLD_LIMIT_MS)
            )

    async def _tap(self, control: str) -> None:
        count, _ = self.motor_pulse_settings()
        await self.hold_control(control, min(count * self.refresh_ms, HOLD_CEILING_MS))

    async def move_head_up(self) -> None:
        await self._tap("head_up")

    async def move_head_down(self) -> None:
        await self._tap("head_down")

    async def move_feet_up(self) -> None:
        await self._tap("foot_up")

    async def move_feet_down(self) -> None:
        await self._tap("foot_down")

    async def move_head_stop(self) -> None:
        await super()._send_stop()

    move_back_up = move_head_up
    move_back_down = move_head_down
    move_back_stop = move_legs_stop = move_feet_stop = move_head_stop
    move_legs_up = move_feet_up
    move_legs_down = move_feet_down

    async def _send_stop(self) -> None:
        if CONTROLLER_GESTURE_RELEASE.get():
            await super()._send_stop()
            return
        with command_frames_counted():
            await self.write_command(self.profile.stop, cancel_event=asyncio.Event())

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return (
            MotorControlSpec(
                "head", "head", lambda ctrl: ctrl.move_head_up(), lambda ctrl: ctrl.move_head_down(),
                lambda ctrl: ctrl.move_head_stop(),
                hold=ControllerMotorHoldSpec("head_up", "head_down", stop_scope="side", press_hold_ms=None),
                timed_move_fn=lambda ctrl, up, ms: ctrl.hold_control("head_up" if up else "head_down", ms),
            ),
            MotorControlSpec(
                "feet", "feet", lambda ctrl: ctrl.move_feet_up(), lambda ctrl: ctrl.move_feet_down(),
                lambda ctrl: ctrl.move_feet_stop(),
                hold=ControllerMotorHoldSpec("foot_up", "foot_down", stop_scope="side", press_hold_ms=None),
                timed_move_fn=lambda ctrl, up, ms: ctrl.hold_control("foot_up" if up else "foot_down", ms),
            ),
        )

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        preset = key.removeprefix("preset_")
        if not self.profile.sleep and preset in harlequin.PRESETS:
            return ControllerHoldSpec(preset)
        return None

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        stretch = catalog_button(
            "harlequin_stretch", "Stretch", lambda ctrl: ctrl.hold_control("stretch", harlequin.PRESET_HOLD_LIMIT_MS),
            kind=Kind.PRESET, hold=ControllerHoldSpec("stretch"),
        )
        assert stretch is not None
        saves = (
            save_button(
                f"harlequin_save_{key}", label,
                lambda ctrl, preset=key: require_controller(ctrl, HarlequinController)._save(preset),
            )
            for key, label in (
                ("zero_g", "Save zero gravity"), ("reading", "Save reading position"),
                ("tv", "Save TV position"), ("anti_snore", "Save anti-snore"),
            )
        ) if self.profile.sleep else ()
        return (
            ControllerButtonSpec(
                "harlequin_status_refresh", "Refresh bed status",
                lambda ctrl: ctrl.async_refresh_diagnostics(), "mdi:refresh",
                cancel_movement=False, combine_sides=False, diagnostic=True, inspection=True,
            ),
            stretch,
            massage_button(
                "harlequin_massage_timer", "Cycle massage timer",
                lambda ctrl: require_controller(ctrl, HarlequinController)._massage("timer"),
            ),
            *saves,
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        if not self.profile.sleep:
            return ()
        return (ControllerSwitchSpec(
            "harlequin_massage", "harlequin_massage",
            lambda ctrl, on: require_controller(ctrl, HarlequinController)._massage("on" if on else "off"),
            icon="mdi:vibrate", card=CARD_MASSAGE,
        ),)

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def auto_enable_massage(self) -> bool:
        return True

    @property
    def supports_massage_toggle_control(self) -> bool:
        return not self.profile.sleep

    @property
    def supports_head_massage_intensity_up_control(self) -> bool:
        return True

    @property
    def supports_foot_massage_intensity_up_control(self) -> bool:
        return True

    async def _massage(self, control: str) -> None:
        link, cancel = self._live(), self._coordinator.cancel_command
        if await self._write(link, self.profile.massage(control), cancel):
            await self._write(link, self.profile.status_queries[0], cancel, track=False)

    async def massage_toggle(self) -> None:
        if self.profile.sleep:
            raise self.not_supported("massage toggle")
        await self._massage("toggle")

    async def massage_head_up(self) -> None:
        await self._massage("head")

    async def massage_foot_up(self) -> None:
        await self._massage("foot")

    async def massage_mode_step(self) -> None:
        await self._massage("mode")

    async def async_refresh_diagnostics(self) -> None:
        link, cancel = self._live(), self._coordinator.cancel_command
        for query in self.profile.status_queries:
            await self._write(link, query, cancel)

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        await self.write_command(self.profile.clock_frame(dt_util.now()))

    @property
    def alarm_capability(self) -> AlarmCapability:
        return AlarmCapability()

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if alarm.enabled:
            raise self.not_supported("enabling the bed alarm")

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        link, cancel = self._live(), self._coordinator.cancel_command
        if await self._write(link, self.profile.alarm_close, cancel) and not await _wait(
            cancel, harlequin.ALARM_REFRESH_SECONDS,
        ):
            await self._write(link, self.profile.status_queries[1], cancel, track=False)

    async def _recall(self, key: str) -> None:
        if self.profile.sleep:
            await self.write_command(self.profile.recall(key))
        else:
            await self.hold_control(key, harlequin.PRESET_HOLD_LIMIT_MS)

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def supports_preset_tv(self) -> bool:
        return True

    @property
    def supports_preset_reading(self) -> bool:
        return True

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 2

    @property
    def supports_memory_programming(self) -> bool:
        return self.profile.sleep

    async def preset_flat(self) -> None:
        await self._recall("flat")

    async def preset_zero_g(self) -> None:
        await self._recall("zero_g")

    async def preset_reading(self) -> None:
        await self._recall("reading")

    async def preset_tv(self) -> None:
        await self._recall("tv")

    async def preset_anti_snore(self) -> None:
        await self._recall("anti_snore")

    async def preset_memory(self, memory_num: int) -> None:
        if memory_num not in (1, 2):
            raise self.not_supported("this memory position")
        await self._recall(f"memory_{memory_num}")

    async def program_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self._save(f"memory_{memory_num}")

    async def _save(self, key: str) -> None:
        if not self.profile.sleep:
            raise self.not_supported("memory programming")
        await self.write_command(self.profile.save(key))


async def build_controller(ctx: BuildContext) -> HarlequinController:
    """Bind the configured model only when the same receiver advertises it."""
    profile = harlequin.PROFILES.get(ctx.variant or "")
    if profile is None or (
        ctx.client is not None
        and not harlequin.matches_receiver(
            profile, ctx.advertisement_local_name or ctx.live_device_name, ctx.manufacturer_data or {},
        )
    ):
        raise BedNotConnectedError("harlequin_receiver_mismatch")
    return HarlequinController(ctx.coordinator, profile)
