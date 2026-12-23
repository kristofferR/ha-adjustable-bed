"""Sleeptone S5000. Each gesture owns one frame, one link and one release."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import TYPE_CHECKING, Final

from homeassistant.util import dt as dt_util

from ..alarm import AlarmCapability, AlarmRequest
from ..card import CARD_MASSAGE_TIMER, CARD_UTILITY
from ..codec import box_status
from ..command_scheduler import CommandOutcome, current_command_context, note_frame_skipped
from ..controller_state import StateKey
from ..profiles import sleeptone as app
from ..profiles.okin_nframe import OkinNFrameProfile
from ..state_keys import ALARM_WAKE_ACTION, MASSAGE_TIMER_MINUTES
from .base import ProfileExecution, require_controller
from .catalog_buttons import massage_button
from .entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
    massage_timer_sensor_spec,
)
from .okin_uart import Link, OkinUartController, _wait

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext

HEAD: Final = StateKey[int]("head_massage_level")
FOOT: Final = StateKey[int]("foot_massage_level")
WAVE: Final = StateKey[int]("massage_wave")
ALARM: Final = StateKey[bool]("alarm_enabled")
TIME: Final = StateKey[str | None]("alarm_time")


class SleeptoneController(ProfileExecution[OkinNFrameProfile], OkinUartController):
    """Use the selected service pair, even on devices exposing both transports."""

    refresh_ms = release_ms = app.TICK_MS
    require_subscription_for_writes = True
    release_unwritten_hold = True
    tap_hold_s = 0  # The app's STOP follows its key by 200 ms anyway.
    release_from_hold_end = True
    respect_lease_deadline = True
    pace_from_submission = True
    settle_writes = True
    write_timeout = 5.0
    gatt_error_key = "sleeptone_gatt"

    def __init__(self, coordinator: AdjustableBedCoordinator, route: str) -> None:
        super().__init__(coordinator)
        self.route = route
        self.profile = app.PROFILES[route]
        self._write_with_response = True
        self.stop_frame = app.control(route, "stop")
        # The app itself sends Back up and then STOP when it hears "stop".
        self.tap_frame = app.control(route, "back_up")
        self.position_frames = frozenset(app.control(route, key) for key in app.PRESETS)
        self.motor_frames = frozenset(
            app.control(route, f"{axis}_{direction}")
            for axis in self.profile.axes
            for direction in ("up", "down")
        )

    @property
    def control_characteristic_uuid(self) -> str:
        return app.TRANSPORTS[self.route].write

    @property
    def reconnect_for_explicit_stop(self) -> bool:
        return False

    def _gatt_roles(
        self, client: BleakClient
    ) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic] | None:
        return app.gatt_roles(client.services, self.route)

    def _new_notification_receiver(self) -> Callable[[bytes], None]:
        box15 = self.route == "box15"
        parse = box_status.Box15Parser().feed if box15 else box_status.parse_box24

        def receive(data: bytes) -> None:
            record = parse(data)
            if isinstance(record, box_status.Massage):
                # A code outside 1–3 lights none of the three duration lamps.
                minutes = record.timer * 10 if 1 <= record.timer <= 3 else None
                self.forward_controller_state_updates(
                    MASSAGE_TIMER_MINUTES(minutes),
                    HEAD(record.head),
                    FOOT(record.foot),
                    WAVE(record.wave),
                )
            elif isinstance(record, box_status.Alarm):
                enabled = (
                    any((record.hour, record.minute, record.marker, record.mode))
                    if box15
                    else record.marker != 0
                )
                valid = record.hour < 24 and record.minute < 60
                effect = next(
                    (name for name, mode in app.WAKE.items() if mode == record.mode), None
                )
                self.forward_controller_state_updates(
                    ALARM(enabled),
                    TIME(f"{record.hour:02d}:{record.minute:02d}" if valid else None),
                    ALARM_WAKE_ACTION(effect),
                )

        return receive

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            massage_timer_sensor_spec(
                "massage_timer",
                "massage_timer",
                MASSAGE_TIMER_MINUTES,
                card=CARD_MASSAGE_TIMER,
                attribute_keys=(HEAD, FOOT, WAVE),
            ),
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (
            ControllerStateBinarySensorSpec(
                "sleeptone_alarm",
                "sleeptone_alarm",
                ALARM,
                "mdi:alarm",
                attribute_keys=(TIME, ALARM_WAKE_ACTION),
                entity_registry_enabled_default=True,
                card=CARD_UTILITY,
                entity_category=None,
            ),
        )

    @property
    def has_neck_support(self) -> bool:
        return True

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                axis,
                axis,
                lambda c, key=axis: require_controller(c, SleeptoneController)._move(f"{key}_up"),
                lambda c, key=axis: require_controller(c, SleeptoneController)._move(f"{key}_down"),
                lambda c: c.stop_all(),
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec(
                    f"{axis}_up", f"{axis}_down", press_hold_ms=None, stop_scope="side"
                ),
            )
            for axis in self.profile.axes
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(key for key in self.profile.keys if key != "stop")

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported(control)
        if type(duration_ms) is not int or not 1 <= duration_ms <= 60000:
            raise self.not_supported("a hold outside 1 to 60000 ms")

    def on_gesture_release(self) -> bool:
        return True

    on_gesture_cancel = on_gesture_release

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        link = self._live()
        cancel = self._coordinator.cancel_command
        immediate = control in app.PRESETS or control == "light_toggle"
        await self._held(
            app.control(self.route, control),
            self.leased_hold_ms(duration_ms),
            first_tick_ms=0 if immediate else app.TICK_MS,
        )
        if self.route != "box24" or control not in app.MASSAGE or not self._is_current(link):
            return
        if cancel.is_set():
            context = current_command_context()
            if (
                context is None
                or context.cancel_event is not cancel
                or context.cancel_reason not in (CommandOutcome.RELEASED, CommandOutcome.EXPIRED)
            ):
                return
            cancel = context.cancel_event_after(context.cancel_generation)
        # Both timers expire at release + 200 ms. STOP was registered first.
        await self._query(link, app.MASSAGE_QUERY, cancel, tab=False)

    async def _move(self, control: str) -> None:
        # The first pulse is at the first tick. Leave room for all requested ticks.
        await self.hold_control(
            control, min(60000, (self.motor_pulse_settings()[0] + 1) * app.TICK_MS)
        )

    async def move_head_up(self) -> None:
        await self._move("back_up")

    async def move_head_down(self) -> None:
        await self._move("back_down")

    async def move_feet_up(self) -> None:
        await self._move("legs_up")

    async def move_feet_down(self) -> None:
        await self._move("legs_down")

    async def move_neck_up(self) -> None:
        await self._move("neck_up")

    async def move_neck_down(self) -> None:
        await self._move("neck_down")

    move_back_up = move_head_up
    move_back_down = move_head_down
    move_legs_up = move_feet_up
    move_legs_down = move_feet_down
    move_head_stop = move_back_stop = OkinUartController.stop_all
    move_feet_stop = move_legs_stop = OkinUartController.stop_all
    move_neck_stop = OkinUartController.stop_all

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
    def supports_preset_lounge(self) -> bool:
        return True

    @property
    def supports_preset_hold(self) -> bool:
        return True

    @property
    def held_preset_options(self) -> tuple[str, ...]:
        return app.PRESETS

    async def hold_preset(self, preset: str, duration_ms: int) -> None:
        if preset not in app.PRESETS:
            raise self.not_supported(preset)
        await self.hold_control(preset, duration_ms)

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        if key == "toggle_light":
            return ControllerHoldSpec("light_toggle")
        if key.startswith("preset_") and (preset := key.removeprefix("preset_")) in app.PRESETS:
            return ControllerHoldSpec(preset)
        return None

    async def preset_flat(self) -> None:
        await self.hold_control("flat", app.SHORT_HOLD_MS)

    async def preset_zero_g(self) -> None:
        await self.hold_control("zero_g", app.SHORT_HOLD_MS)

    async def preset_anti_snore(self) -> None:
        await self.hold_control("anti_snore", app.SHORT_HOLD_MS)

    async def preset_tv(self) -> None:
        await self.hold_control("tv", app.SHORT_HOLD_MS)

    async def preset_lounge(self) -> None:
        await self.hold_control("lounge", app.SHORT_HOLD_MS)

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("memory recall")

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported("memory programming")

    @property
    def supports_lights(self) -> bool:
        return True

    async def lights_toggle(self) -> None:
        await self.hold_control("light_toggle", app.SHORT_HOLD_MS)

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def auto_enable_massage(self) -> bool:
        return True

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        link, cancel = self._live(), self._coordinator.cancel_command
        frame = app.clock(self.route, dt_util.now())
        if await _wait(cancel, app.TICK_MS / 1000):
            note_frame_skipped()
            return
        await self._write(link, frame, cancel)

    @property
    def alarm_capability(self) -> AlarmCapability:
        return AlarmCapability(
            wake_actions=tuple(app.WAKE),
            requires_wake_action=True,
            confirm_actions=frozenset({"memory_1", "memory_2"}),
            resource="*",
        )

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        link, cancel = self._live(), self._coordinator.cancel_command
        frame = app.alarm(self.route, alarm.enabled, alarm.hour, alarm.minute, alarm.wake_action)
        loop = asyncio.get_running_loop()
        refresh = loop.time() + app.ALARM_REFRESH_MS / 1000
        if await _wait(cancel, app.TICK_MS / 1000):
            note_frame_skipped()
            return
        await self._write(link, frame, cancel)
        if self.route == "box24" and not await _wait(cancel, refresh - loop.time()):
            await self._query(link, app.ALARM_QUERIES[self.route], cancel, tab=False)

    async def _query(self, link: Link, frame: bytes, cancel: asyncio.Event, *, tab: bool) -> None:
        # A tab tap schedules both the clock and query callbacks with the
        # same final query payload. Other refreshes have one delayed copy.
        deadline = asyncio.get_running_loop().time() + app.TICK_MS / 1000
        await self._write(link, frame, cancel, track=tab)
        if not await _wait(cancel, deadline - asyncio.get_running_loop().time()):
            for _ in range(2 if tab else 1):
                await self._write(link, frame, cancel, track=tab)

    async def _refresh(self, frame: bytes) -> None:
        await self._query(self._live(), frame, self._coordinator.cancel_command, tab=True)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        queries = {"alarm": app.ALARM_QUERIES[self.route]}
        if self.route == "box24":
            queries["massage"] = app.MASSAGE_QUERY
        return (
            *(
                massage_button(
                    f"sleeptone_{action}",
                    label,
                    lambda c, key=action: c.hold_control(key, app.SHORT_HOLD_MS),
                    scheduler_resource="*",
                    hold=ControllerHoldSpec(action),
                )
                for action, label in (
                    ("massage_head", "Cycle head massage"),
                    ("massage_foot", "Cycle foot massage"),
                    ("massage_wave", "Next massage wave"),
                    ("massage_timer", "Cycle massage timer"),
                )
            ),
            *(
                ControllerButtonSpec(
                    f"sleeptone_query_{kind}",
                    f"Refresh {kind}",
                    lambda c, f=frame: require_controller(c, SleeptoneController)._refresh(f),
                    translation_key=f"sleeptone_query_{kind}",
                    scheduler_resource="*",
                    diagnostic=True,
                    card=CARD_UTILITY,
                )
                for kind, frame in queries.items()
            ),
        )


async def build_controller(ctx: BuildContext) -> SleeptoneController:
    if ctx.variant is None or ctx.variant not in app.PROFILES:
        raise ValueError("Choose the Sleeptone Bluetooth name in setup")
    return SleeptoneController(ctx.coordinator, ctx.variant)
