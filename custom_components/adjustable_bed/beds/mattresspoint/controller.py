"""MattressPoint controls on the shared single-record UART session."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import asdict
from typing import TYPE_CHECKING, Final

from homeassistant.const import UnitOfTime
from homeassistant.util import dt as dt_util

from ...alarm import WEEKDAYS, AlarmCapability, AlarmRequest
from ...card import CARD_HIDDEN, CARD_MASSAGE, CARD_PRESET_SAVE, CARD_UTILITY
from ...codec import okin_nframe as codec
from ...command_scheduler import note_frame_skipped
from ...controller_state import StateKey
from ...errors import BedCommandTimedOutError, invalid
from ...profiles import mattresspoint as app
from ...profiles.okin_nframe import OkinNFrameProfile
from ..base import BedController, ProfileExecution, require_controller
from ..builder import BuildContext
from ..cancellation import cancellable, settled
from ..catalog_buttons import massage_button, save_button, save_name
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorCommandCallable,
    MotorControlSpec,
)
from ..lifecycle import ControllerSession
from ..okin_uart import Link, OkinUartController, _wait

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

MASSAGE_ACTIVE: Final = StateKey[bool | None]("mattresspoint_massage_active")
MASSAGE_TIMER: Final = StateKey[int | None]("mattresspoint_massage_timer")
MASSAGE_MODE: Final = StateKey[int | None]("mattresspoint_massage_mode")
MASSAGE_HEAD: Final = StateKey[int | None]("mattresspoint_massage_head_level")
MASSAGE_FOOT: Final = StateKey[int | None]("mattresspoint_massage_foot_level")
ALARM_ENABLED: Final = StateKey[bool | None]("mattresspoint_alarm_enabled")
ALARM_TIME: Final = StateKey[str | None]("mattresspoint_alarm_time")
ALARM_CAPABILITY: Final = AlarmCapability(
    wake_actions=tuple(app.ALARM_ACTIONS),
    weekdays=True,
    confirm_actions=frozenset(app.ALARM_ACTIONS) - {"massage"},
)
_RELEASE: Final = "mattresspoint_release"


def _move(control: str) -> MotorCommandCallable:
    async def move(ctrl: BedController) -> None:
        await require_controller(ctrl, MattressPointController).press_motor(control)

    return move


class MattressPointController(ProfileExecution[OkinNFrameProfile], OkinUartController):
    """Require an explicit app/box choice and exact live GATT properties."""

    settle_writes = True
    gatt_error_key = "mattresspoint_gatt"
    stop_frame = app.STOP

    def __init__(self, coordinator: AdjustableBedCoordinator, variant: str) -> None:
        super().__init__(coordinator)
        self.variant = variant
        self.profile = app.PROFILES[variant]
        self.tap_frame = codec.frame40(app.MOTORS["back"][0])
        self.position_frames = frozenset(
            codec.frame40(app.PRESETS[key]) for key in app.PRESETS_BY_BOX[variant]
        )
        self.motor_frames = frozenset(
            codec.frame40(word) for axis in self.profile.axes for word in app.MOTORS[axis]
        )
        self._massage_version = self._alarm_version = 0
        self._massage_reply: asyncio.Event | None = None
        self._raw_report: codec.MassageReport | codec.ShortAlarmReport | None = None
        self._alarm_report: dict[str, object] | None = None
        self._alarm_position = "memory_1"
        self._alarm_mask = 0xFF
        self._alarm_local_time = dt_util.now()

    @property
    def has_dynamic_buttons(self) -> bool:
        return True

    @property
    def has_dynamic_controller_entities(self) -> bool:
        return True

    def on_disconnect(self) -> None:
        self._massage_version += 1
        self._alarm_version += 1
        self._raw_report = None
        self._alarm_report = None
        self._alarm_position = "memory_1"
        self._alarm_mask = 0xFF
        self._alarm_local_time = dt_util.now()
        self.forward_controller_state_updates(
            MASSAGE_ACTIVE(None), MASSAGE_TIMER(None), MASSAGE_MODE(None),
            MASSAGE_HEAD(None), MASSAGE_FOOT(None), ALARM_ENABLED(None), ALARM_TIME(None),
        )
        if self._massage_reply is not None:
            self._massage_reply.set()
        super().on_disconnect()

    @property
    def requires_linked_live_readiness(self) -> bool:
        return True

    def _live(self, expected: Link | None = None) -> Link:
        from ...errors import BedNotConnectedError
        from ..uart_roles import gatt_roles

        link = super()._live(expected)
        roles = gatt_roles(link.client.services)
        if roles is None or roles[0] is not link.write or roles[1] is not link.notify:
            raise BedNotConnectedError("mattresspoint_gatt")
        return link

    def _current(self, link: Link) -> bool:
        return self._link is link and self.client is link.client and link.client.is_connected

    def _receive(self, report: codec.MassageReport | codec.ShortAlarmReport | None) -> None:
        if report is None:
            return
        self._raw_report = report
        if isinstance(report, codec.MassageReport):
            self._massage_version += 1
            active = bool(report.head or report.foot)
            mode = report.mode if report.mode in (1, 2, 3, 4) else None
            self.forward_controller_state_updates(
                MASSAGE_ACTIVE(active),
                MASSAGE_TIMER(10 * app.massage_timer_bucket(report.seconds) if active else 0),
                MASSAGE_MODE(mode if active else 0),
                MASSAGE_HEAD(min(report.head, 3)),
                MASSAGE_FOOT(min(report.foot, 3)),
            )
            if self._massage_reply is not None:
                self._massage_reply.set()
        else:
            self._receive_alarm(report)

    def _receive_alarm(self, report: codec.ShortAlarmReport) -> None:
        self._alarm_version += 1
        enabled = bool(report.enabled)
        if enabled:
            self._alarm_mask = report.week
            action = next((key for key, code in app.ALARM_ACTIONS.items() if code == report.mode), "tv")
            if action != "massage":
                self._alarm_position = action
            hour, minute = report.hour, report.minute
        else:
            self._alarm_mask = 0xFF
            self._alarm_position = "memory_1"
            action = "massage"
            hour, minute = self._alarm_local_time.hour, self._alarm_local_time.minute
        time = f"{hour:02d}:{minute:02d}" if hour < 24 and minute < 60 else None
        self._alarm_report = {
            "enabled": enabled, "time": time, "wake_action": action,
            "position": self._alarm_position, "repeat_mask": self._alarm_mask,
            "weekdays": [day for i, day in enumerate(WEEKDAYS) if self._alarm_mask & app.weekday_bit(i)],
        }
        self.forward_controller_state_updates(ALARM_ENABLED(enabled), ALARM_TIME(time if enabled else None))

    async def _sequence(
        self,
        link: Link,
        frame: bytes,
        offsets: tuple[int, ...],
        cancel: asyncio.Event,
        *,
        track: bool = True,
        after_write: Callable[[], None] | None = None,
    ) -> None:
        start = asyncio.get_running_loop().time()
        remaining = len(offsets)

        def written() -> None:
            nonlocal remaining
            remaining -= 1
            if after_write is not None:
                after_write()

        try:
            for offset in offsets:
                if await _wait(cancel, start + offset / 1000 - asyncio.get_running_loop().time()):
                    if track:
                        note_frame_skipped()
                    return
                # Finish a submitted write before cancellation may settle sent state.
                await self._write(link, frame, cancel, track=track, on_write=written)
        except BaseException:
            if track and remaining:
                note_frame_skipped()
            raise

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()
        await asyncio.sleep(0.2)
        await self._sequence(
            self._live(), app.clock(dt_util.now()), app.CLOCK_OFFSETS, asyncio.Event(), track=False
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return (
            *(f"{axis}_{d}" for axis in self.profile.axes for d in ("up", "down")),
            *app.PRESETS_BY_BOX[self.variant],
            *app.MASSAGE_HOLDS,
        )

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported(control)
        if type(duration_ms) is not int or not 1 <= duration_ms <= 60_000:
            raise invalid("mattresspoint_hold")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        duration = self.leased_hold_ms(duration_ms)
        if control in app.MASSAGE_HOLDS:
            await self.massage(app.MASSAGE_HOLDS[control], duration)
        elif control in app.PRESETS:
            if control != "flat":
                # A recall hold must release before the gesture becomes Save.
                duration = min(duration, app.SAVE_MS - app.REFRESH_MS)
            await self._preset(control, duration)
        else:
            await self._held(codec.frame40(self.profile.keys[control]), duration)

    def motor_pulse_settings(self) -> tuple[int, int]:
        return self._coordinator.motor_pulse_count, app.REFRESH_MS

    async def press_motor(self, control: str) -> None:
        await self.hold_control(
            control, min(60_000, self._coordinator.motor_pulse_count * app.REFRESH_MS)
        )

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                "tilt" if axis == "head_tilt" else axis,
                axis,
                _move(f"{axis}_up"),
                _move(f"{axis}_down"),
                lambda c: c.stop_all(),
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec(
                    f"{axis}_up",
                    f"{axis}_down",
                    release_button_key=_RELEASE,
                    press_hold_ms=None,
                    stop_scope="side",
                ),
            )
            for axis in self.profile.axes
        )

    async def move_head_up(self) -> None:
        await self.press_motor("back_up")

    async def move_head_down(self) -> None:
        await self.press_motor("back_down")

    async def move_feet_up(self) -> None:
        await self.press_motor("legs_up")

    async def move_feet_down(self) -> None:
        await self.press_motor("legs_down")

    move_back_up = move_head_up
    move_back_down = move_head_down
    move_legs_up = move_feet_up
    move_legs_down = move_feet_down
    move_head_stop = move_back_stop = move_feet_stop = move_legs_stop = OkinUartController.stop_all

    async def preset_flat(self) -> None:
        await self._preset("flat")

    async def preset_zero_g(self) -> None:
        await self._preset("zero_g")

    async def preset_tv(self) -> None:
        await self._preset("tv")

    async def preset_lounge(self) -> None:
        await self._preset("lounge")

    async def preset_anti_snore(self) -> None:
        await self._preset("anti_snore")

    async def _preset(self, preset: str, duration_ms: int | None = None) -> None:
        if preset not in app.PRESETS_BY_BOX[self.variant]:
            raise self.not_supported(preset)
        initial_writes = 2 if preset in ("flat", "zero_g") else 1
        await self._held(
            codec.frame40(app.PRESETS[preset]), duration_ms or app.REFRESH_MS,
            initial_writes=initial_writes, max_writes=initial_writes if duration_ms is None else None,
            save_ms=app.SAVE_MS if preset != "flat" else None,
        )

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        control = key.removeprefix("preset_")
        if control in app.PRESETS_BY_BOX[self.variant]:
            return ControllerHoldSpec(control, release_button_key=_RELEASE)
        return None

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported("program_memory")

    @property
    def exposes_assumed_toggle_light(self) -> bool:
        return False

    @property
    def supports_preset_flat(self) -> bool:
        return True

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_tv(self) -> bool:
        return "tv" in app.PRESETS_BY_BOX[self.variant]

    @property
    def supports_preset_lounge(self) -> bool:
        return "lounge" in app.PRESETS_BY_BOX[self.variant]

    @property
    def supports_preset_anti_snore(self) -> bool:
        return "anti_snore" in app.PRESETS_BY_BOX[self.variant]

    @property
    def supports_lights(self) -> bool:
        return True

    async def lights_toggle(self) -> None:
        await self._held(app.LIGHT, app.REFRESH_MS, single=True, release_delay_ms=app.LIGHT_RELEASE_DELAY_MS)

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def auto_enable_massage(self) -> bool:
        return True

    @property
    def supports_massage_toggle_control(self) -> bool:
        return False

    @property
    def supports_massage_off_control(self) -> bool:
        return False

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return (
            ControllerSwitchSpec(
                "mattresspoint_massage",
                "mattresspoint_massage",
                lambda c, on: require_controller(c, MattressPointController).massage(
                    "on" if on else "off"
                ),
                state_key=MASSAGE_ACTIVE,
                icon="mdi:vibrate",
                card=CARD_MASSAGE,
            ),
        )

    async def massage(self, action: str, duration_ms: int | None = None) -> None:
        link = self._live()
        version = self._massage_version
        power = action in ("on", "off")
        cancel = self._coordinator.cancel_command
        if not power:
            await self._require_massage_active(link, cancel)
        loop = asyncio.get_running_loop()
        start = loop.time()
        written = False

        def mark_written() -> None:
            nonlocal written
            written = True

        updates = (MASSAGE_ACTIVE(action == "on"),) if power else ()
        try:
            with self.sent_state(
                *updates, is_current=lambda: self._current(link) and self._massage_version == version
            ):
                await self._sequence(
                    link, codec.frame40(app.MASSAGE[action]),
                    tuple(range(0, duration_ms or 1, app.REFRESH_MS)), cancel, after_write=mark_written,
                )
                if duration_ms is not None:
                    await _wait(cancel, start + duration_ms / 1000 - loop.time())
        finally:
            if written and (power or action == "timer") and self._current(link):
                await settled(self._write(link, app.MASSAGE_QUERY, asyncio.Event(), track=False))
        if not (power or action == "timer") and not await _wait(cancel, app.MASSAGE_REFRESH_MS / 1000):
            await self._write(link, app.MASSAGE_QUERY, cancel, track=False)

    async def _require_massage_active(self, link: Link, cancel: asyncio.Event) -> None:
        if self._coordinator.controller_state.get(MASSAGE_ACTIVE) is None:
            reply = self._massage_reply = asyncio.Event()
            try:
                await self._write(link, app.MASSAGE_QUERY, cancel, track=False)
                async with asyncio.timeout(app.MASSAGE_REPLY_TIMEOUT_S):
                    await cancellable(reply.wait(), cancel)
            except TimeoutError as err:
                raise BedCommandTimedOutError() from err
            finally:
                self._massage_reply = None
            self._live(link)
        if self._coordinator.controller_state.get(MASSAGE_ACTIVE) is not True:
            raise invalid("mattresspoint_massage_inactive")

    async def massage_off(self) -> None:
        await self.massage("off")

    async def disable_alarm(self) -> None:
        await self._set_alarm(app.ALARM_DISABLE, None)

    @property
    def alarm_capability(self) -> AlarmCapability:
        return ALARM_CAPABILITY

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if not alarm.enabled:
            return
        if not alarm.time_provided or not (0 <= alarm.hour < 24 and 0 <= alarm.minute < 60):
            raise invalid("alarm_time_required")
        if alarm.wake_action not in app.ALARM_ACTIONS:
            raise invalid("alarm_wake_action_required", device_name=self._coordinator.name)
        if alarm.wake_action in ALARM_CAPABILITY.confirm_actions and not alarm.confirm_custom_position:
            raise invalid("alarm_confirmation_required", device_name=self._coordinator.name)

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        if not alarm.enabled:
            await self.disable_alarm()
            return
        repeat = 0x80
        if alarm.weekdays:
            repeat = self._alarm_mask & 0x80
            for day in alarm.weekdays:
                repeat |= app.weekday_bit(day)
        now = alarm.reference_time
        frame = app.alarm(
            repeat=repeat, mode=app.ALARM_ACTIONS[alarm.wake_action], hour=alarm.hour,
            minute=alarm.minute, now_hour=now.hour, now_minute=now.minute, weekday=now.isoweekday(),
        )
        await self._set_alarm(frame, f"{alarm.hour:02d}:{alarm.minute:02d}")

    async def _set_alarm(self, frame: bytes, time: str | None) -> None:
        link, version = self._live(), self._alarm_version
        cancel = self._coordinator.cancel_command
        with self.sent_state(
            ALARM_ENABLED(time is not None),
            ALARM_TIME(time),
            is_current=lambda: self._current(link) and self._alarm_version == version,
        ):
            await self._sequence(link, frame, app.ALARM_OFFSETS, cancel)
        # The phone's refresh can overwrite the delayed settings. Run it after them.
        await self._sequence(link, app.ALARM_QUERY, app.ALARM_REFRESH_OFFSETS, cancel, track=False)

    async def query_alarm(self) -> None:
        await self._sequence(
            self._live(), app.ALARM_QUERY, app.QUERY_OFFSETS, self._coordinator.cancel_command
        )

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        await self._sequence(
            self._live(),
            app.clock(dt_util.now()),
            app.CLOCK_OFFSETS,
            self._coordinator.cancel_command,
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            *(
                save_button(
                    f"mattresspoint_save_{preset}", save_name(preset),
                    lambda c, p=preset: require_controller(c, MattressPointController)._preset(p, app.SAVE_MS),
                    scheduler_resource="*", enforce_confirmation=True,
                )
                for preset in app.PRESETS_BY_BOX[self.variant]
                if preset != "flat"
            ),
            ControllerButtonSpec(
                "mattresspoint_reset_positions", "Reset saved positions",
                lambda c: require_controller(c, MattressPointController)._held(app.RESET, app.SAVE_MS),
                translation_key="mattresspoint_reset_positions", scheduler_resource="*",
                requires_confirmation=True, enforce_confirmation=True,
                entity_registry_enabled_default=False, card=CARD_PRESET_SAVE,
            ),
            *(
                massage_button(
                    f"mattresspoint_{action}",
                    label,
                    lambda c, a=action: require_controller(c, MattressPointController).massage(a),
                    scheduler_resource="*",
                    hold=ControllerHoldSpec("massage_timer", release_button_key=_RELEASE) if action == "timer" else None,
                )
                for action, label in (
                    ("timer", "Cycle massage timer"),
                    ("head_up", "Increase head massage"),
                    ("head_down", "Decrease head massage"),
                    ("foot_up", "Increase foot massage"),
                    ("foot_down", "Decrease foot massage"),
                    ("wave_up", "Next massage wave"),
                    ("wave_down", "Previous massage wave"),
                )
            ),
            ControllerButtonSpec(
                "mattresspoint_disable_alarm",
                "Disable alarm",
                lambda c: require_controller(c, MattressPointController).disable_alarm(),
                translation_key="mattresspoint_disable_alarm",
                scheduler_resource="*",
            ),
            ControllerButtonSpec(
                "mattresspoint_query_alarm",
                "Refresh alarm",
                lambda c: require_controller(c, MattressPointController).query_alarm(),
                translation_key="mattresspoint_query_alarm",
                scheduler_resource="*",
                diagnostic=True,
            ),
            ControllerButtonSpec(
                "mattresspoint_query_massage",
                "Refresh massage",
                lambda c: c.write_command(app.MASSAGE_QUERY),
                translation_key="mattresspoint_query_massage",
                scheduler_resource="*",
                diagnostic=True,
            ),
            ControllerButtonSpec(
                _RELEASE,
                "Release held control",
                lambda c: c.stop_all(),
                translation_key=_RELEASE,
                release_only=True,
                card=CARD_HIDDEN,
            ),
        )

    def controller_button_available(self, key: str) -> bool:
        if key.startswith("mattresspoint_save_"):
            return key.removeprefix("mattresspoint_save_") in app.PRESETS_BY_BOX[self.variant]
        return super().controller_button_available(key)

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (
            ControllerStateBinarySensorSpec(
                "mattresspoint_alarm",
                "mattresspoint_alarm",
                ALARM_ENABLED,
                "mdi:alarm",
                entity_category=None,
                entity_registry_enabled_default=True,
                card=CARD_UTILITY,
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec(
                "mattresspoint_alarm_time",
                "mattresspoint_alarm_time",
                ALARM_TIME,
                "mdi:alarm",
                entity_category=None,
                entity_registry_enabled_default=True,
                card=CARD_UTILITY,
            ),
            ControllerStateSensorSpec(MASSAGE_TIMER, MASSAGE_TIMER, MASSAGE_TIMER, "mdi:timer-outline", UnitOfTime.MINUTES),
            ControllerStateSensorSpec(MASSAGE_MODE, MASSAGE_MODE, MASSAGE_MODE, "mdi:sine-wave"),
            ControllerStateSensorSpec(MASSAGE_HEAD, MASSAGE_HEAD, MASSAGE_HEAD, "mdi:vibrate"),
            ControllerStateSensorSpec(MASSAGE_FOOT, MASSAGE_FOOT, MASSAGE_FOOT, "mdi:vibrate"),
        )

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        report = self._raw_report
        last_report = asdict(report) if report is not None else None
        if isinstance(report, codec.MassageReport) and last_report is not None:
            last_report["timer_bucket"] = app.massage_timer_bucket(report.seconds)

        return {
            "app": "com.okin.MattressPoint 1.0.3 (5)",
            "box": self.variant,
            "hardware": "UNVERIFIED",
            "last_report": last_report,
            "alarm_report": self._alarm_report,
        }


async def build_controller(ctx: BuildContext) -> MattressPointController:
    box = app.advertised_box(ctx.manufacturer_data or {}) if ctx.client is not None else None
    variant = box or ctx.variant
    if variant is None or variant not in app.PROFILES:
        raise invalid("mattresspoint_variant")
    return MattressPointController(ctx.coordinator, variant)
