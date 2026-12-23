"""Bounded direct control for the Harlequin adjustable mattress app."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ..alarm import ALARM_WRITE_ADMISSION, WEEKDAYS, AlarmCapability, AlarmRequest
from ..app_session import app_session
from ..card import CARD_CONTROLLED_SIDE, CARD_MASSAGE, CARD_MASSAGE_TIMER
from ..codec import xiaobao
from ..command_scheduler import command_frames_counted, note_frame_skipped
from ..command_target import admitted_command_target
from ..const import SIDE_LEFT, SIDE_RIGHT
from ..controller_state import StateKey, StateUpdate
from ..errors import BedNotConnectedError, invalid
from ..execution import HOLD_CEILING_MS, STREAM_HOLD, ExecutionCapabilities
from ..profiles import harlequin
from ..state_keys import MASSAGE_ACTIVE, MASSAGE_TIMER_MINUTES
from .base import CONTROLLER_GESTURE_RELEASE, BedController, require_controller
from .cancellation import cancellable
from .catalog_buttons import Kind, catalog_button, massage_button, save_button
from .entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
    massage_timer_sensor_spec,
)
from .lifecycle import CapabilitySnapshotPolicy, ControllerSession
from .okin_uart import OkinUartController, _wait

if TYPE_CHECKING:
    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext
    from .okin_uart import Link

SELECTED_SIDE: Final = StateKey[str | None]("harlequin_side")
ALARM_TIME: Final = StateKey[str | None]("harlequin_alarm_time")
ALARM_ENABLED: Final = StateKey[bool | None]("harlequin_alarm_enabled")
ALARM_WAKE: Final = StateKey[str | None]("harlequin_alarm_wake")
ALARM_WEEKDAYS: Final = StateKey[tuple[str, ...] | None]("harlequin_alarm_weekdays")
ANTI_SNORE: Final = StateKey[bool | None]("harlequin_anti_snore")
DEMO: Final = StateKey[bool | None]("harlequin_anti_snore_demo")
STRENGTH: Final = StateKey[str | None]("harlequin_anti_snore_strength")
PWM: Final = StateKey[int | None]("harlequin_anti_snore_pwm")
SENSITIVITY_LEFT: Final = StateKey[str | None]("harlequin_sensitivity_left")
SENSITIVITY_RIGHT: Final = StateKey[str | None]("harlequin_sensitivity_right")
_LOGGER = logging.getLogger(__name__)


@dataclass(slots=True)
class Settings:
    side: str = SIDE_LEFT
    strength: int | None = None
    pwm: int | None = None
    slow_supported: bool | None = None


def _level(value: int) -> str | None:
    return next((name for name, level in harlequin.LEVELS.items() if level == value), None)


class HarlequinController(OkinUartController):
    """One Okin or XiaoBao receiver on the shared UART runtime."""

    gatt_error_key = "harlequin_receiver_mismatch"
    settle_writes = respect_lease_deadline = require_subscription_for_writes = True
    require_movement_write = True
    pace_from_submission = True
    write_timeout = 1.0
    refresh_ms = harlequin.REFRESH_MS
    release_ms = 0

    def __init__(
        self, coordinator: AdjustableBedCoordinator, profile: harlequin.HarlequinProfile,
        *, cached_slow: bool | None = None,
    ) -> None:
        super().__init__(coordinator)
        self.profile = profile
        self._settings = app_session(coordinator.hass, coordinator.address, ("harlequin", profile.model), Settings)
        if self._settings.slow_supported is None:
            self._settings.slow_supported = cached_slow
        self._alarm: xiaobao.AlarmStatus | None = None
        self._split_alarms: dict[int, xiaobao.AlarmStatus] = {}
        self._alarm_events = (asyncio.Event(), asyncio.Event())
        self._split_massage: tuple[xiaobao.MassageStatus, xiaobao.MassageStatus] | None = None
        self._massage_levels: xiaobao.MassageLevels | None = None
        self._massage_event = asyncio.Event()
        self._sleep_state: xiaobao.SleepSettings | None = None
        self._reported_anti_snore: xiaobao.SleepSettings | None = None
        self._settings_event = asyncio.Event()
        self._mfp_light: bool | None = None
        self._mfp_features: tuple[int, ...] = ()
        self._capability_session: ControllerSession | None = None
        if profile.split:
            self.forward_controller_state_updates(SELECTED_SIDE(self._settings.side))
        if profile.sleep:
            self._publish_strength()

    @property
    def selected_command_target(self) -> str | None:
        return self._settings.side if self.profile.split else None

    def _wire_side(self) -> int:
        side = admitted_command_target(self._coordinator) or self._settings.side
        return 2 if side == SIDE_RIGHT else 1

    def _displayed_side(self) -> int:
        return 2 if self._settings.side == SIDE_RIGHT else 1

    def _select_side(self, side: str) -> None:
        if not self.profile.split or side not in (SIDE_LEFT, SIDE_RIGHT):
            raise invalid("option_unavailable")
        self._settings.side = side
        self._publish_alarm(self._split_alarms.get(self._displayed_side()), SELECTED_SIDE(side))
        if self.profile.split_sleep:
            self._publish_massage()

    def _idle_release_frame(self) -> bytes:
        return self.profile.position(0, self._wire_side())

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
        if self.profile.sleep and control == "stretch":
            await self._stretch()
            return
        side = self._wire_side()
        release = self.profile.position(0, side)
        if control in harlequin.DIRECTIONS:
            await self._held(
                self.profile.position(harlequin.DIRECTIONS[control], side),
                duration_ms, release_frame=release,
            )
        else:
            frame = self.profile.stretch(side) if control == "stretch" else self.profile.recall(control, side)
            await self._held(
                frame, min(duration_ms, harlequin.PRESET_HOLD_LIMIT_MS), release_frame=release,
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
            await self.write_command(self.profile.stop(self._wire_side()), cancel_event=asyncio.Event())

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
            "harlequin_stretch", "Stretch",
            lambda ctrl: require_controller(ctrl, HarlequinController)._stretch(),
            kind=Kind.PRESET, hold=None if self.profile.sleep else ControllerHoldSpec("stretch"),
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
        massage = (massage_button(
            "harlequin_massage_timer", "Cycle massage timer",
            lambda ctrl: require_controller(ctrl, HarlequinController)._massage("timer"),
        ),)
        if self.profile.split_sleep:
            massage += (massage_button(
                "harlequin_massage_intensity", "Cycle massage intensity",
                lambda ctrl: require_controller(ctrl, HarlequinController)._massage("intensity"),
            ),)
        elif self.profile.split:
            massage += tuple(
                massage_button(
                    f"harlequin_massage_{key}", label,
                    lambda ctrl, action=key: require_controller(ctrl, HarlequinController)._massage(action),
                )
                for key, label in (("head", "Step left massage intensity"), ("foot", "Step right massage intensity"))
            )
        return (
            ControllerButtonSpec(
                "harlequin_status_refresh", "Refresh bed status",
                lambda ctrl: ctrl.async_refresh_diagnostics(), "mdi:refresh",
                cancel_movement=False, combine_sides=False, diagnostic=True, inspection=True,
            ),
            stretch,
            *massage,
            *saves,
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        if not self.profile.sleep:
            return ()
        return (ControllerSwitchSpec(
            "harlequin_massage", "harlequin_massage",
            lambda ctrl, on: require_controller(ctrl, HarlequinController)._massage("on" if on else "off"),
            state_key=MASSAGE_ACTIVE if self.profile.split_sleep else None,
            icon="mdi:vibrate", card=CARD_MASSAGE,
        ), ControllerSwitchSpec(
            "harlequin_anti_snore", "harlequin_anti_snore",
            lambda ctrl, on: require_controller(ctrl, HarlequinController)._set_anti_snore(int(on)),
            state_key=ANTI_SNORE,
        ), ControllerSwitchSpec(
            "harlequin_anti_snore_demo", "harlequin_anti_snore_demo",
            lambda ctrl, on: require_controller(ctrl, HarlequinController)._set_demo(on),
            state_key=DEMO,
        ))

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_toggle_control(self) -> bool:
        return not self.profile.sleep

    @property
    def supports_head_massage_intensity_up_control(self) -> bool:
        return not self.profile.split

    @property
    def supports_foot_massage_intensity_up_control(self) -> bool:
        return not self.profile.split

    async def _massage(self, control: str) -> None:
        if self.profile.split_sleep and control in ("head", "foot"):
            raise self.not_supported("massage")
        link, cancel = self._live(), self._coordinator.cancel_command
        levels = xiaobao.MASSAGE_OFF
        if self.profile.massage_needs_levels and control not in ("on", "off"):
            levels = await self._current_massage(link, cancel)
        frame = self.profile.massage(control, self._wire_side(), levels)
        # A level-based bed is asked before each step, so a reply here could only be mistaken for that one.
        if await self._write(link, frame, cancel) and not self.profile.massage_needs_levels:
            if self.profile.split_sleep and await _wait(cancel, harlequin.MASSAGE_REFRESH_SECONDS):
                return
            await self._write(link, self.profile.status_queries[0], cancel, track=False)

    async def _current_massage(self, link: Link, cancel: asyncio.Event) -> xiaobao.MassageLevels:
        """Read the levels before every step: the handset and the timer change them too."""
        self._massage_levels = None
        self._massage_event.clear()
        if not await self._write(link, xiaobao.MASSAGE_QUERY, cancel, track=False):
            raise asyncio.CancelledError
        try:
            async with asyncio.timeout(1):
                await cancellable(self._massage_event.wait(), cancel)
        except TimeoutError as error:
            raise invalid("dauphin_massage_state_unknown") from error
        self._live(link)
        if self._massage_levels is None:
            raise invalid("dauphin_massage_state_unknown")
        return self._massage_levels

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
        queries = self.profile.status_queries
        if self.profile.split_sleep:
            queries = (queries[0], self.profile.alarm_query(1), self.profile.alarm_query(2))
        for query in queries:
            await self._write(link, query, cancel)
        if self.profile.sleep:
            for query in (xiaobao.MFP_QUERY, xiaobao.STATE_QUERY):
                await self._write(link, query, cancel)

    async def async_after_connect(self, session: ControllerSession) -> None:
        if self.profile.sleep and session.is_current():
            self._capability_session = session
            try:
                await self._write(self._live(), xiaobao.MFP_QUERY, asyncio.Event(), track=False)
            except (BleakError, TimeoutError):
                _LOGGER.debug("Unable to read Harlequin's optional settings on connect", exc_info=True)

    @property
    def capability_snapshot_policy(self) -> CapabilitySnapshotPolicy | None:
        if self.profile.sleep:
            return CapabilitySnapshotPolicy(deferred_reload=True, after_operations=True)
        return None

    def capability_snapshot(self) -> dict[str, object]:
        return {"slow_anti_snore": self._settings.slow_supported}

    def _new_notification_receiver(self) -> Callable[[bytes], None]:
        return self._notification

    def _notification(self, data: bytes) -> None:
        if self.profile.split_sleep:
            if (report := xiaobao.split_alarm_status(data)) is not None:
                side, alarm = report
                self._split_alarms[side] = alarm
                self._alarm_events[side - 1].set()
                if side == self._displayed_side():
                    self._publish_alarm(alarm)
            if (massage := xiaobao.split_massage_status(data)) is not None:
                self._split_massage = massage
                self._publish_massage()
        elif self.profile.split:
            for side in (1, 2):
                if (alarm := self.profile.alarm_status(data, side)) is not None:
                    self._split_alarms[side] = alarm
                    if side == self._displayed_side():
                        self._publish_alarm(alarm)
        elif (alarm := self.profile.alarm_status(data)) is not None:
            self._alarm = alarm
            self._publish_alarm(alarm)
        elif self.profile.massage_needs_levels and (levels := xiaobao.massage_levels(data)) is not None:
            self._massage_levels = levels
            self._massage_event.set()
        if not self.profile.sleep:
            return
        if (mfp := xiaobao.mfp_status(data)) is not None:
            if mfp.normal_light is not None:
                self._mfp_light = mfp.normal_light
            if mfp.feature_ids is not None:
                self._mfp_features = mfp.feature_ids
            if mfp.slow is not None:
                changed = self._settings.slow_supported is not mfp.slow
                self._settings.slow_supported = mfp.slow
                self._publish_strength()
                if changed and (session := self._capability_session) is not None and session.is_current():
                    session.persist_capability_snapshot()
        if (settings := xiaobao.sleep_settings(data)) is not None:
            self._sleep_state = settings
            self._settings_event.set()
            if settings.mode in (1, 2):
                self._reported_anti_snore = settings
                self._publish_strength()
            known_mode = settings.mode in (0, 1, 2)
            self.forward_controller_state_updates(
                ANTI_SNORE(settings.mode == 1 if known_mode else None),
                DEMO(settings.mode == 2 if known_mode else None),
                SENSITIVITY_LEFT(_level(settings.left)), SENSITIVITY_RIGHT(_level(settings.right)),
            )

    def _publish_massage(self) -> None:
        status = self._split_massage[self._displayed_side() - 1] if self._split_massage else None
        self.forward_controller_state_updates(
            MASSAGE_ACTIVE(status.timer_minutes > 0 if status is not None else None),
            MASSAGE_TIMER_MINUTES(status.timer_minutes if status is not None else None),
        )

    def _publish_alarm(self, alarm: xiaobao.AlarmStatus | None, *also: StateUpdate) -> None:
        if alarm is not None and alarm.enabled:
            schedule = (
                ALARM_TIME(f"{alarm.hour:02}:{alarm.minute:02}"
                           if alarm.hour < 24 and alarm.minute < 60 else None),
                ALARM_WEEKDAYS(tuple(day for i, day in enumerate(WEEKDAYS)
                                     if alarm.repeat & (1 << ((i + 1) % 7)))),
                ALARM_WAKE(harlequin.WAKE_NAMES.get(alarm.wake)),
            )
        else:
            schedule = ALARM_TIME(None), ALARM_WEEKDAYS(None), ALARM_WAKE(None)
        self.forward_controller_state_updates(
            *also, *schedule, ALARM_ENABLED(alarm.enabled if alarm is not None else None)
        )

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._alarm = self._sleep_state = None
        self._split_alarms.clear()
        for event in self._alarm_events:
            event.set()
        self._split_massage = self._massage_levels = None
        self._massage_event.set()
        self._reported_anti_snore = None
        self._mfp_light = None
        self._mfp_features = ()
        self._capability_session = None
        self._settings_event.set()
        self.forward_controller_state_updates(
            ALARM_TIME(None), ALARM_ENABLED(None), ALARM_WEEKDAYS(None), ALARM_WAKE(None),
            ANTI_SNORE(None), DEMO(None), SENSITIVITY_LEFT(None), SENSITIVITY_RIGHT(None),
        )
        if self.profile.sleep:
            self._publish_strength()
        if self.profile.split_sleep:
            self._publish_massage()

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        diagnostics = {
            "alarm": asdict(self._alarm) if self._alarm is not None else None,
            "sleep_settings": asdict(self._sleep_state) if self._sleep_state is not None else None,
            "slow_anti_snore": self._settings.slow_supported,
            "mfp_normal_light": self._mfp_light,
            "mfp_feature_ids": self._mfp_features,
        }
        if self.profile.split:
            diagnostics["split_alarms"] = {
                label: {key: value for key, value in asdict(self._split_alarms[side]).items() if key != "flag"}
                for side, label in ((1, SIDE_LEFT), (2, SIDE_RIGHT)) if side in self._split_alarms
            }
        if self.profile.split_sleep:
            diagnostics["split_massage"] = (
                dict(zip((SIDE_LEFT, SIDE_RIGHT), map(asdict, self._split_massage), strict=True))
                if self._split_massage else None
            )
        return diagnostics

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        alarm = ControllerStateSensorSpec(
            "harlequin_alarm_time", "harlequin_alarm_time", ALARM_TIME, "mdi:alarm",
            attribute_keys=(ALARM_ENABLED, ALARM_WEEKDAYS, ALARM_WAKE),
        )
        if self.profile.split_sleep:
            return alarm, massage_timer_sensor_spec(
                "harlequin_massage_timer_remaining", "massage_timer", MASSAGE_TIMER_MINUTES,
                card=CARD_MASSAGE_TIMER,
            )
        return (alarm,)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        result = []
        if self.profile.split:
            result.append(ControllerSelectSpec(
                "harlequin_side", "harlequin_side", SELECTED_SIDE, (SIDE_LEFT, SIDE_RIGHT),
                self._async_select_side, local_select_fn=self._select_side, card=CARD_CONTROLLED_SIDE,
            ))
        if self.profile.sleep:
            levels = tuple(harlequin.LEVELS)
            result.append(ControllerSelectSpec(
                "harlequin_anti_snore_strength", "harlequin_anti_snore_strength", STRENGTH,
                (*levels, "custom") if self._settings.slow_supported else levels,
                self._async_select_strength, local_select_fn=self._select_strength,
            ))
            result.append(ControllerSelectSpec(
                "harlequin_sensitivity_left", "harlequin_sensitivity_left", SENSITIVITY_LEFT, levels,
                lambda ctrl, value: require_controller(ctrl, HarlequinController)._set_sensitivity(value),
            ))
            if self.profile.double:
                result.append(ControllerSelectSpec(
                    "harlequin_sensitivity_right", "harlequin_sensitivity_right", SENSITIVITY_RIGHT, levels,
                    lambda ctrl, value: require_controller(ctrl, HarlequinController)._set_sensitivity(value, right=True),
                ))
        return tuple(result)

    @staticmethod
    async def _async_select_side(ctrl: BedController, value: str) -> None:
        require_controller(ctrl, HarlequinController)._select_side(value)

    @staticmethod
    async def _async_select_strength(ctrl: BedController, value: str) -> None:
        require_controller(ctrl, HarlequinController)._select_strength(value)

    def _anti_snore_setpoint(self) -> tuple[int, int]:
        reported = self._reported_anti_snore
        strength = self._settings.strength
        if strength is None:
            strength = reported.strength if reported is not None else harlequin.LEVELS["low"]
        pwm = self._settings.pwm
        if pwm is None:
            pwm = (
                reported.pwm
                if reported is not None and self._settings.slow_supported
                else harlequin.SLOW_PWM["low"]
            )
        return strength, pwm

    def _publish_strength(self) -> None:
        selected, pwm = self._anti_snore_setpoint()
        strength = _level(selected)
        if self._settings.slow_supported and selected == 4:
            strength = "custom"
        self.forward_controller_state_updates(
            STRENGTH(strength), PWM(pwm - harlequin.SLOW_PWM_OFFSET),
        )

    def _select_strength(self, value: str) -> None:
        if value in harlequin.LEVELS:
            self._settings.strength = harlequin.LEVELS[value]
            self._settings.pwm = harlequin.SLOW_PWM[value]
        elif value == "custom" and self._settings.slow_supported:
            _, pwm = self._anti_snore_setpoint()
            self._settings.strength, self._settings.pwm = 4, pwm
        else:
            raise invalid("option_unavailable")
        self._publish_strength()

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return (ControllerNumberSpec(
            "harlequin_anti_snore_pwm", "harlequin_anti_snore_pwm", PWM,
            0, harlequin.SLOW_PWM_SLIDER_MAX, 1,
            lambda ctrl, value: require_controller(ctrl, HarlequinController)._set_pwm(value),
            cancel_running=False,
        ),) if self.profile.sleep and self._settings.slow_supported else ()

    async def _set_pwm(self, value: float) -> None:
        if not self._settings.slow_supported or not float(value).is_integer() or not 0 <= value <= harlequin.SLOW_PWM_SLIDER_MAX:
            raise invalid("option_unavailable")
        self._settings.pwm = harlequin.SLOW_PWM_OFFSET + int(value)
        self._select_strength("custom")

    async def _current_settings(self, link: Link, cancel: asyncio.Event) -> xiaobao.SleepSettings:
        if self._sleep_state is None:
            self._settings_event.clear()
            if not await self._write(link, xiaobao.STATE_QUERY, cancel, track=False):
                raise asyncio.CancelledError
            try:
                async with asyncio.timeout(1):
                    await cancellable(self._settings_event.wait(), cancel)
            except TimeoutError as error:
                raise invalid("harlequin_settings_reply") from error
        self._live(link)
        if self._sleep_state is None:
            raise invalid("harlequin_settings_reply")
        return self._sleep_state

    async def _refresh_settings(self, link: Link, cancel: asyncio.Event, delay: float) -> None:
        if not await _wait(cancel, delay):
            await self._write(link, xiaobao.STATE_QUERY, cancel, track=False)

    def _invalidate_settings(self) -> None:
        self._sleep_state = None

    async def _set_sensitivity(self, value: str, *, right: bool = False) -> None:
        if not self.profile.sleep or (right and not self.profile.double) or value not in harlequin.LEVELS:
            raise invalid("option_unavailable")
        link, cancel = self._live(), self._coordinator.cancel_command
        settings = await self._current_settings(link, cancel)
        level = harlequin.LEVELS[value]
        frame = xiaobao.sensitivity(settings.part, settings.left if right else level,
                                    level if right else settings.right)
        if await self._write(link, frame, cancel, before_send=self._invalidate_settings):
            await self._refresh_settings(link, cancel, harlequin.SENSITIVITY_REFRESH_SECONDS)

    async def _set_anti_snore(self, mode: int) -> None:
        if not self.profile.sleep:
            raise invalid("option_unavailable")
        link, cancel = self._live(), self._coordinator.cancel_command
        slow = bool(mode) and self._settings.slow_supported
        strength, pwm = self._anti_snore_setpoint() if mode else (1, 0)
        if await self._write(
            link,
            xiaobao.anti_snore(mode, strength, pwm if slow else 0, harlequin.SLOW_TIMER if slow else 0),
            cancel,
            before_send=self._invalidate_settings,
        ):
            await self._refresh_settings(link, cancel, harlequin.ANTI_SNORE_REFRESH_SECONDS)

    async def _set_demo(self, enabled: bool) -> None:
        link, cancel = self._live(), self._coordinator.cancel_command
        state = await self._current_settings(link, cancel)
        if state.mode not in (0, 1, 2):
            raise invalid("harlequin_settings_reply")
        if enabled and state.mode != 2:
            await self._set_anti_snore(2)
        elif not enabled and state.mode == 2:
            if await self._write(
                link, self.profile.stop(self._wire_side()), cancel, before_send=self._invalidate_settings,
            ):
                await self._refresh_settings(link, cancel, harlequin.ANTI_SNORE_REFRESH_SECONDS)

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        await self.write_command(self.profile.clock_frame(dt_util.now()))

    @property
    def alarm_capability(self) -> AlarmCapability:
        return AlarmCapability(
            weekdays=True, wake_actions=tuple(harlequin.WAKE_ACTIONS),
            confirm_actions=frozenset(("memory_1", "memory_2")),
            live_check=self.profile.split_sleep,
        )

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if alarm.enabled and (
            alarm.wake_action not in harlequin.WAKE_ACTIONS
            or not 0 <= alarm.hour < 24
            or not 0 <= alarm.minute < 60
            or any(type(day) is not int or day not in range(7) for day in alarm.weekdays)
        ):
            raise invalid("option_unavailable")

    def alarm_record_identity(self, alarm: AlarmRequest) -> tuple[int, int] | None:
        if not self.profile.split_sleep:
            return None
        # Keep the side admitted in preflight and track changes to the other alarm's time.
        side = alarm.record_identity[0] if alarm.record_identity else self._wire_side()
        other = self._split_alarms.get(3 - side)
        if not alarm.enabled:
            return side, 0
        if other is None:
            return side, -2
        return side, other.hour * 60 + other.minute if other.enabled else -1

    def _check_split_alarm(self, side: int, alarm: AlarmRequest) -> None:
        other = self._split_alarms.get(3 - side)
        if other is None:
            raise invalid("alarm_refresh_needed")
        if other.enabled and (other.hour, other.minute) == (alarm.hour, alarm.minute):
            raise invalid("harlequin_alarm_conflict")

    async def _read_split_alarm(self, link: Link, cancel: asyncio.Event, side: int) -> None:
        reported = self._alarm_events[side - 1]
        reported.clear()
        if not await self._write(link, self.profile.alarm_query(side), cancel, track=False):
            raise asyncio.CancelledError
        try:
            async with asyncio.timeout(1):
                await cancellable(reported.wait(), cancel)
        except TimeoutError as error:
            raise invalid("alarm_refresh_needed") from error
        self._live(link)

    async def _prepare_split_alarm(
        self, link: Link, cancel: asyncio.Event, side: int, alarm: AlarmRequest, *, refresh: bool,
    ) -> None:
        peer = 3 - side
        if refresh or peer not in self._split_alarms:
            await self._read_split_alarm(link, cancel, peer)
        self._check_split_alarm(side, alarm)
        if refresh or side not in self._split_alarms:
            await self._read_split_alarm(link, cancel, side)

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        if self.profile.split_sleep and alarm.enabled:
            await self._prepare_split_alarm(
                self._live(), self._coordinator.cancel_command, self._wire_side(), alarm, refresh=True,
            )

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        link, cancel = self._live(), self._coordinator.cancel_command
        side = alarm.record_identity[0] if self.profile.split_sleep and alarm.record_identity else self._wire_side()
        admit = ALARM_WRITE_ADMISSION.get()

        def before_send() -> None:
            if admit is not None:
                admit()
            if self.profile.split_sleep and alarm.enabled:
                self._check_split_alarm(side, alarm)

        def invalidate_side() -> None:
            if self.profile.split_sleep:
                self._split_alarms.pop(side, None)
                if side == self._displayed_side():
                    self._publish_alarm(None)

        frame = self.profile.alarm_close(side)
        if alarm.enabled:
            if self.profile.split_sleep:
                await self._prepare_split_alarm(link, cancel, side, alarm, refresh=alarm.record_identity is None)
            now = dt_util.now()
            if not await self._write(
                link, self.profile.clock_frame(now), cancel, track=False, before_send=before_send,
            ):
                note_frame_skipped()
                return
            flag = self._alarm.flag if self._alarm is not None and not self.profile.split else False
            if self.profile.split_sleep:
                reported = self._split_alarms.get(side)
                flag = not (reported is not None and reported.enabled and reported.flag)
            frame = self.profile.alarm_setup(
                alarm.hour, alarm.minute, harlequin.alarm_repeat(alarm.weekdays, now, alarm.hour, alarm.minute),
                harlequin.WAKE_ACTIONS[alarm.wake_action],
                flag,
                side,
            )
        if await self._write(link, frame, cancel, before_send=before_send, on_submit=invalidate_side) and not await _wait(
            cancel, harlequin.ALARM_REFRESH_SECONDS,
        ):
            await self._write(link, self.profile.alarm_query(side), cancel, track=False)

    async def _recall(self, key: str) -> None:
        if self.profile.sleep:
            await self.write_command(self.profile.recall(key, self._wire_side()))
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
        await self.write_command(self.profile.save(key, self._wire_side()))

    async def _stretch(self) -> None:
        if self.profile.sleep:
            await self.write_command(self.profile.stretch(self._wire_side()))
        else:
            await self.hold_control("stretch", harlequin.PRESET_HOLD_LIMIT_MS)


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
    snapshot = ctx.stored_capabilities("harlequin") if profile.sleep else None
    cached_slow = (snapshot or {}).get("slow_anti_snore")
    return HarlequinController(
        ctx.coordinator, profile, cached_slow=cached_slow if isinstance(cached_slow, bool) else None,
    )
