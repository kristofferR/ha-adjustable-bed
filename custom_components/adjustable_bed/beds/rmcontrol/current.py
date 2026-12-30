"""The RMControl 21.4.1 session for explicitly selected products."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, replace
from datetime import datetime
from functools import partial
from typing import TYPE_CHECKING, Final, Literal

from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...card import CARD_LIGHTING, CardRole
from ...codec import richmat as codec
from ...command_scheduler import (
    CommandKind,
    Delivery,
    command_frames_counted,
    current_command_context,
    delivered,
    note_frame_skipped,
)
from ...const import (
    CONF_RMCONTROL_SIDE,
    RICHMAT_VARIANT_NORDIC,
    RICHMAT_VARIANT_WILINKE,
)
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, invalid
from ...profiles.richmat import RMCONTROL_2141_PREFIX
from ...state_keys import (
    LIGHT_TIMER_OPTION,
    MASSAGE_TIMER_MINUTES,
    UNDER_BED_LIGHTS_ON,
    UNDER_BED_LIGHTS_RGB,
)
from ..base import require_controller
from ..cancellation import settled
from ..catalog_buttons import confirmed_memory_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerMediaPlayerSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
)
from ..gatt_write import GattWriteDeadlineExpired
from ..richmat.labels import tap_saves
from .alarm_list import remember_alarm_list, remembered_alarm_list, select_alarm_rows
from .controller import (
    _MOTOR_ACTIONS,
    WRITE_RESPONSE_TIMEOUT,
    WRITE_SPACING_MS,
    RmcontrolController,
)
from .products_2141 import DESKS, DETAILS, DETAILS_CLOCK_PRODUCTS, product_profile
from .protocol import (
    Notification,
    RepeatAlarm,
    StateValue,
    build_light_color,
    build_light_timer,
    delete_repeat_alarm,
    query_anti_snore_config,
    query_anti_snore_switch,
    query_repeat_alarms,
    query_sleep_advertisement,
)
from .protocol_2141 import (
    Notifications2141,
    action_frame,
    alarm_clock,
    countdown_minutes,
    repeat_alarm,
    toggle_alarm,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..base import BedController
    from ..builder import BuildContext
    from ..entity_specs import MotorControlSpec
    from .profiles import RichmatAction, RichmatProductProfile

_TRANSPORTS = {
    transport.service_uuid: (key != "n1", transport.write_uuid)
    for key, transport in codec.TRANSPORTS.items()
    if key in {"w1", "w2", "w3", "w4", "w5", "n1"}
}
LIGHT_TIMERS: Final = {"Always On": 0, "5 min": 300, "10 min": 600, "15 min": 900}
RNRN_LIGHT_TIMERS: Final = {
    "Always On": 0,
    "30 min": 1800,
    "1 hr": 3600,
    "4 hr": 14400,
    "8 hr": 28800,
}
MASSAGE_COUNTDOWNS: Final = {
    "D1RM": {0: 0x5E, 10: 0x5F, 20: 0x63, 30: 0x61},
    "D9RM": {0: 0x8B, 10: 0x5F, 20: 0x63, 30: 0x61},
}
_LIGHT_COLORS: Final = ("yellow", "green", "azure", "blue", "violet", "white", "red", "orange")
_LIGHT_COLOR = StateKey[str | None]("rmcontrol_light_color")
_ANTI_SNORE_ENABLED = StateKey[bool | None]("rmcontrol_anti_snore_enabled")
_ANTI_SNORE_TIME = StateKey[str | None]("rmcontrol_anti_snore_time_option")
_ANTI_SNORE_COUNT = StateKey[str | None]("rmcontrol_anti_snore_count_option")
_SPEAKER_PLAYING = StateKey[bool | None]("rmcontrol_music_playing")
# This records capability for the configured product across BLE sessions.
_SPEAKER_PROFILE = StateKey[str | None]("richmat_2141_speaker_profile")
_ALARM_COUNT = StateKey[int | None]("rmcontrol_repeat_alarm_count")
_ALARM_ROWS = StateKey[list[dict[str, int | bool | str]] | None]("rmcontrol_repeat_alarm_rows")
_MEDIA_KEYS: Final = frozenset(
    {
        "MusicPausePlay",
        "MusicNextSong",
        "MusicPreviousSong",
        "MusicVolumuUp",
        "MusicVolumuDown",
    }
)
_ALARM_REPLY_WINDOW = 0.5
_ANTI_SNORE_COUNTS = range(1, 31)
_ANTI_SNORE_TIMES = range(5, 31, 5)


class _PlaybackAlreadySet(Exception):
    """A playback reply superseded a queued toggle."""


@dataclass(frozen=True, slots=True)
class Transport:
    framed: bool
    write: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic


def select_transport(client: BleakClient) -> Transport:
    """Select independent characteristic roles across the app's ordered service list."""
    framed = None
    write = notify = None
    for service in client.services:
        transport = _TRANSPORTS.get(service.uuid.lower())
        if transport is None:
            continue
        framed, write_uuid = transport
        for char in service.characteristics:
            if write is None and char.uuid.lower() == write_uuid and "write" in char.properties:
                write = char
            if notify is None and "notify" in char.properties:
                notify = char
    if framed is None or write is None or notify is None:
        raise ValueError(
            "RMControl 21.4.1 requires a write-with-response and notify characteristic"
        )
    return Transport(framed, write, notify)


class Rmcontrol2141Controller(RmcontrolController):
    """Use the selected link and the version's framing for the whole session."""

    _record: codec.Record = staticmethod(codec.record_len_20)
    _alarm_actions = {
        **RmcontrolController._alarm_actions,
        "memory_4": "MemoryPosition4",
        "wake_mode_1": "AlarmMode1",
        "wake_mode_2": "AlarmMode2",
    }

    def __init__(
        self,
        ctx: BuildContext,
        profile: RichmatProductProfile,
        client: BleakClient,
        transport: Transport,
    ) -> None:
        super().__init__(
            ctx.coordinator,
            profile.code,
            ctx.data.get(CONF_RMCONTROL_SIDE, "left"),
            is_wilinke=transport.framed,
            char_uuid=transport.write.uuid,
            profile=profile,
        )
        self._session_client = client
        self._session_services = client.services
        self._transport = transport
        self._notification_buffer = Notifications2141()
        self._stop_receipts = (object(), object(), object())
        self._repeat_alarms: list[RepeatAlarm] = []
        self._alarm_list_reported = False
        self._alarm_list_querying = False
        self._alarm_list_generation = 0
        self._auxiliary_reports: dict[str, dict[str, dict[str, StateValue]]] = {}

    @property
    def stop_keys(self) -> None:
        # This app releases with the explicit STOP byte.
        return None

    def _stop_receipt(self) -> tuple[int, object]:
        side = 0 if self._nordic else self._side_value
        return self._coordinator.connection_generation, self._stop_receipts[side]

    async def _send_stop(self) -> None:
        context = current_command_context()
        if context is not None and context.kind is CommandKind.STOP and self._session_is_current():
            receipt = self._stop_receipt()
            if any(
                owner.cleanup_stop_sent and owner.cleanup_stop_session == receipt
                for owner in context.preempted_contexts
            ):
                return
        await super()._send_stop()

    def _lookup(self, name: str) -> RichmatAction | None:
        matches = self._details(name)
        matches = tuple(
            action
            for action in matches
            if action.operate != "longPress" and not tap_saves(action.action, action.short_opcode)
        )
        if not matches:
            return None
        first = matches[0]
        return (
            first
            if all(action.command_signature == first.command_signature for action in matches)
            else None
        )

    def _details(self, name: str) -> tuple[RichmatAction, ...]:
        return self.product_profile.find_actions("deviceFunctionItem" + name, getter=DETAILS)

    def is_memory_slot_programmable(self, memory_num: int) -> bool:
        return self._memory_save(memory_num) is not None

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(
            slot for slot in range(1, self.memory_slot_count + 1)
            if self.is_memory_slot_programmable(slot)
        )

    @property
    def replaced_standard_button_keys(self) -> frozenset[str]:
        return frozenset(f"program_memory_{slot}" for slot in self.memory_slots_programmed_by_presets)

    def _memory_save(self, slot: int) -> tuple[RichmatAction, bool] | None:
        matches = self._details(f"MemoryPosition{slot}")
        saves = [
            (action, long_press)
            for action in matches
            for long_press in (False, True)
            if (
                action.operate in ("shortAndLongPress", "longPress")
                and long_press
                and action.long_opcode != 0
            )
            or (
                action.operate == "shortPress"
                and not long_press
                and tap_saves(action.action, action.short_opcode)
            )
        ]
        if not saves:
            return None
        first, long_press = saves[0]
        return (
            saves[0]
            if all(
                self._frames(action, long) == self._frames(first, long_press)
                for action, long in saves
            )
            else None
        )

    async def program_memory(self, memory_num: int) -> None:
        save = self._memory_save(memory_num)
        if save is None:
            raise ValueError("This memory position cannot be saved")
        action, long = save
        await self.async_execute_product_action(
            action.action,
            long_press=long,
            getter=action.getter,
            occurrence=action.occurrence,
        )

    def _button_actions(self) -> tuple[RichmatAction, ...]:
        return tuple(
            action
            for action in self.product_profile.actions
            if action.getter == DETAILS
            and (
                not self._has_playback
                or action.action.removeprefix("deviceFunctionItem") not in _MEDIA_KEYS
            )
        )

    @property
    def _has_playback(self) -> bool:
        return self._has("MusicPausePlay") and (
            "rmcontrol_music_playing" in self._reported_state
            or self._coordinator.controller_state.get(_SPEAKER_PROFILE) == self.rmcontrol_product
        )

    @property
    def controller_media_player_specs(self) -> tuple[ControllerMediaPlayerSpec, ...]:
        if not self._has_playback:
            return ()

        def control(name: str):
            return partial(_speaker_action, name) if self._has(name) else None

        return (
            ControllerMediaPlayerSpec(
                "rmcontrol_speaker",
                playing_key=_SPEAKER_PLAYING,
                play_fn=partial(_speaker_playback, True),
                pause_fn=partial(_speaker_playback, False),
                play_pause_fn=control("MusicPausePlay"),
                next_fn=control("MusicNextSong"),
                previous_fn=control("MusicPreviousSong"),
                volume_up_fn=control("MusicVolumuUp"),
                volume_down_fn=control("MusicVolumuDown"),
            ),
        )

    @property
    def _massage_off_long_press(self) -> bool:
        return self.rmcontrol_product == "T5RN"

    def _button_name(self, action: RichmatAction, long_press: bool, name: str) -> str:
        if action.action == "deviceFunctionItemControlBoxLock":
            return "Control box lock"
        if (
            self._massage_off_long_press
            and not long_press
            and action.action == "deviceFunctionItemMassageModeAllOff"
        ):
            return "Increase head massage intensity (alternate button)"
        return name

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            replace(spec, timed_move_fn=partial(_timed_move, spec.key))
            if all(
                (item := self._lookup(name)) and item.operate == "sustainPress"
                for name in _MOTOR_ACTIONS[spec.key]
            )
            else spec
            for spec in super().motor_control_specs
        )

    @property
    def alarm_capability_requires_live(self) -> bool:
        return self._has_alarm_catalog

    def command_capabilities_require_live(self, action: str) -> bool:
        return action == "alarm" and self._has_alarm_catalog

    @property
    def command_capability_session(self) -> object | None:
        if self._notify_uuid is not None and self._session_is_current():
            return self._notification_buffer
        return None

    async def massage_head_toggle(self) -> None:
        await self._execute("MassageHeadToggle")

    async def massage_foot_toggle(self) -> None:
        await self._execute("MassageFootToggle")

    @property
    def supports_light_color_control(self) -> bool:
        return not self._light_palette and self.supports_light_timer

    @property
    def light_color_control_pending(self) -> bool:
        return not self._light_palette and self.light_timer_pending

    @property
    def initial_light_turn_on_color(self) -> tuple[int, int, int] | None:
        return (255, 255, 255) if self.supports_light_color_control and not self.supports_lights else None

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        if self.initial_light_turn_on_color is None:
            await super().set_light_color(rgb_color)
            return
        # Keep an older strip report from resurfacing on the next power update.
        with self.sent_state(UNDER_BED_LIGHTS_RGB(rgb_color), UNDER_BED_LIGHTS_ON(True)):
            await super().set_light_color(rgb_color)

    @property
    def supports_explicit_light_off_control(self) -> bool:
        return super().supports_explicit_light_off_control or (
            self.supports_light_color_control and not self.supports_light_toggle_control
        )

    async def lights_off(self) -> None:
        if self.supports_light_color_control and not self.supports_lights:
            await self.turn_off_light_strip()
        else:
            await super().lights_off()

    async def turn_off_light_strip(self) -> None:
        if not self.supports_light_color_control or self.command_side not in (None, "left"):
            raise self.not_supported("turning off the light strip")
        # The Settings control uses the sender's default left side and no release.
        with self.sent_state(UNDER_BED_LIGHTS_ON(False)):
            await self.write_command(action_frame(0x75, 0, self._nordic))

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        specs = []
        if self._light_palette and self.supports_light_timer:
            specs.append(
                ControllerSelectSpec(
                    "rmcontrol_light_color",
                    "rmcontrol_light_color",
                    _LIGHT_COLOR,
                    _LIGHT_COLORS,
                    _select_color,
                    card=CARD_LIGHTING,
                )
            )
        if self.supports_rmcontrol_anti_snore:
            specs.extend(
                (
                    ControllerSelectSpec(
                        "rmcontrol_anti_snore_count",
                        "rmcontrol_anti_snore_count",
                        _ANTI_SNORE_COUNT,
                        tuple(str(count) for count in _ANTI_SNORE_COUNTS),
                        _select_anti_snore_count,
                    ),
                    ControllerSelectSpec(
                        "rmcontrol_anti_snore_time",
                        "rmcontrol_anti_snore_time",
                        _ANTI_SNORE_TIME,
                        tuple(str(minutes) for minutes in _ANTI_SNORE_TIMES),
                        _select_anti_snore_time,
                    ),
                )
            )
        return tuple(specs)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        if not self.supports_rmcontrol_anti_snore:
            return ()
        return (
            ControllerSwitchSpec(
                "rmcontrol_anti_snore",
                "rmcontrol_anti_snore",
                _set_anti_snore,
                state_key=_ANTI_SNORE_ENABLED,
            ),
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        # Sparse slots keep their catalog buttons and exact product commands.
        specs = tuple(
            replace(
                spec,
                requires_confirmation=True,
                enforce_confirmation=True,
                combine_confirmed=not spec.requires_confirmation,
            )
            if spec.card.role is CardRole.SAVE else spec
            for spec in super().controller_button_specs
        )
        specs += tuple(
            confirmed_memory_button(slot) for slot in sorted(self.memory_slots_programmed_by_presets)
        )
        if self.supports_light_color_control and self.supports_lights:
            specs += (
                ControllerButtonSpec(
                    "rmcontrol_light_strip_off",
                    "Turn off light strip",
                    _light_strip_off,
                    card=CARD_LIGHTING,
                    combine_sides=False,
                    cancel_movement=False,
                    entity_registry_enabled_default=False,
                ),
            )
        if self.supports_rmcontrol_anti_snore:
            specs += (
                ControllerButtonSpec(
                    "rmcontrol_refresh_anti_snore",
                    "Refresh anti-snore settings",
                    _refresh_anti_snore,
                    diagnostic=True,
                    inspection=True,
                    cancel_movement=False,
                ),
            )
        return specs

    @property
    def retained_entity_keys(self) -> frozenset[tuple[str, str]]:
        keys = super().retained_entity_keys
        if self._light_palette and self.product_profile.settings.is_have_light_strip:
            keys |= {("select", "rmcontrol_light_color")}
        if self.product_profile.settings.rmc_sleep_monitoring_type == "deviceSleepMonitoringBle":
            keys |= {
                ("switch", "rmcontrol_anti_snore"),
                ("select", "rmcontrol_anti_snore_count"),
                ("select", "rmcontrol_anti_snore_time"),
                ("button", "rmcontrol_refresh_anti_snore"),
            }
        if self._has("MusicPausePlay"):
            keys |= {("media_player", "rmcontrol_speaker")}
        return keys

    @property
    def supports_massage_timer(self) -> bool:
        return (
            self.product_profile.settings.is_have_bottom_massage_count_down
            or super().supports_massage_timer
        )

    @property
    def massage_timer_options(self) -> list[int]:
        if self.product_profile.settings.is_have_bottom_massage_count_down:
            return [minutes for minutes in MASSAGE_COUNTDOWNS[self.rmcontrol_product] if minutes]
        return super().massage_timer_options

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return self.product_profile.settings.is_have_bottom_massage_count_down

    async def set_massage_timer(self, minutes: int) -> None:
        if not self.product_profile.settings.is_have_bottom_massage_count_down:
            await super().set_massage_timer(minutes)
            return
        opcode = MASSAGE_COUNTDOWNS[self.rmcontrol_product].get(minutes)
        if opcode is None:
            raise self.not_supported("massage timer")
        with self.sent_state(MASSAGE_TIMER_MINUTES(minutes)):
            await self.write_command(self._action_frame(opcode))

    @property
    def supports_rmcontrol_alarm(self) -> bool:
        return (
            self.rmcontrol_product in DETAILS_CLOCK_PRODUCTS and self._has_alarm_catalog
        ) or super().supports_rmcontrol_alarm

    @property
    def _timers(self) -> dict[str, int]:
        return RNRN_LIGHT_TIMERS if self.rmcontrol_product == "RNRN" else LIGHT_TIMERS

    @property
    def light_timer_options(self) -> list[str]:
        return list(self._timers) if self.supports_light_timer else []

    def _reported_light_timer(self, seconds: object) -> str | None:
        if seconds == 65535:
            return "Always On"
        return next((option for option, value in self._timers.items() if value == seconds), None)

    async def set_light_timer(self, timer_option: str) -> None:
        if timer_option not in self.light_timer_options:
            raise self.not_supported("light timer")
        with self.sent_state(LIGHT_TIMER_OPTION(timer_option)):
            await self.write_command(build_light_timer(self._timers[timer_option]))

    def _action_frame(self, command_byte: int, action: str = "") -> bytes:
        return action_frame(command_byte, self._side_value, self._nordic, action)

    def _clock_frames(self, now: datetime) -> tuple[bytes, ...]:
        return alarm_clock(now)

    def _repeat_alarm_frame(self, alarm: RepeatAlarm) -> bytes:
        return repeat_alarm(alarm)

    def _accept_notification(self, notification: Notification) -> None:
        if notification.kind in {"diagnostic", "press_mode", "blanket", "fan", "aroma", "heating"}:
            # These producers have no app consumer with a renderable value.
            values = notification.values
            if "channel" in values:
                key = f"{values['channel']}:{values['selector']}"
            else:
                branch = str(values["branch"])
                key = f"{branch}:{values['position']}" if "position" in values else branch
            self._auxiliary_reports.setdefault(notification.kind, {})[key] = values
            return
        if notification.kind in ("repeat_alarm", "alarm_escalation"):
            self._accept_repeat_alarm(notification)
            return
        if notification.kind == "anti_snore":
            if (
                self.product_profile.settings.rmc_sleep_monitoring_type
                != "deviceSleepMonitoringBle"
            ):
                return
            if "sleep_advertisement" in notification.values:
                # The reply gates bed settings. The separately paired monitor's
                # advertisement is irrelevant to the setting and stays private.
                notification = Notification("anti_snore", {"sleep_advertisement": True})
            super()._accept_notification(notification)
            count = notification.values.get("intervention_count")
            time = notification.values.get("intervention_time")
            if isinstance(count, int) and count in _ANTI_SNORE_COUNTS:
                self.forward_controller_state_updates(_ANTI_SNORE_COUNT(str(count)))
            if isinstance(time, int) and time in _ANTI_SNORE_TIMES:
                self.forward_controller_state_updates(_ANTI_SNORE_TIME(str(time)))
            return
        if notification.kind == "rgb" and self._light_palette:
            rgb = notification.values.get("rgb")
            if isinstance(rgb, tuple):
                color = next(
                    (
                        name
                        for name, channels in zip(_LIGHT_COLORS, self._light_palette, strict=True)
                        if channels == rgb
                    ),
                    None,
                )
                self.forward_controller_state_updates(_LIGHT_COLOR(color))
        if notification.kind in {
            "capability",
            "motor_angle",
            "motor_travel",
            "motor_height",
            "single_alarm",
            "light_timer",
            "rgb",
            "white_light",
            "lock",
            "music",
            "massage",
        }:
            super()._accept_notification(notification)
            if notification.kind == "music" and "playing" in notification.values:
                if (
                    self._coordinator.controller_state.get(_SPEAKER_PROFILE)
                    != self.rmcontrol_product
                ):
                    self.forward_controller_state_updates(_SPEAKER_PROFILE(self.rmcontrol_product))

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {**super().protocol_diagnostics, "auxiliary_reports": dict(self._auxiliary_reports)}

    def _accept_repeat_alarm(self, notification: Notification) -> None:
        values = notification.values
        slot, kind, hour, minute, action, mask, trailer = (
            values.get(key, ())
            for key in (
                "alarm_id",
                "record_flag",
                "hour",
                "minute",
                "command",
                "repeat_mask",
                "extra",
            )
        )
        if not (
            isinstance(slot, int)
            and isinstance(kind, int)
            and isinstance(hour, int)
            and isinstance(minute, int)
            and isinstance(action, int)
            and isinstance(mask, int)
            and isinstance(trailer, tuple)
        ):
            return
        try:
            alarm = RepeatAlarm(slot, hour, minute, action, mask, bytes(trailer), kind)
        except ValueError:
            return
        if notification.kind == "repeat_alarm":
            self._alarm_list_reported = True
        if notification.kind == "alarm_escalation":
            for index, previous in enumerate(self._repeat_alarms):
                if previous.alarm_id == slot:
                    self._repeat_alarms[index] = alarm
                    break
            else:
                return
        elif alarm in self._repeat_alarms:
            return
        else:
            self._repeat_alarms.append(alarm)
        super()._accept_notification(Notification("repeat_alarm", values))
        if not self._alarm_list_querying:
            self._publish_alarm_list()

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        specs = super().controller_state_sensor_specs
        if self.product_profile.settings.is_support_repeat_alarm and self._has_alarm_catalog:
            specs += (
                ControllerStateSensorSpec(
                    "rmcontrol_alarms",
                    "rmcontrol_alarms",
                    _ALARM_COUNT,
                    "mdi:alarm-multiple",
                    attribute_keys=(_ALARM_ROWS,),
                ),
            )
        return specs

    def _publish_alarm_list(self) -> None:
        remember_alarm_list(self._coordinator, tuple(self._repeat_alarms))
        occurrences: dict[int, int] = {}
        records: list[dict[str, int | bool | str]] = []
        for alarm in self._repeat_alarms:
            slot = alarm.alarm_id
            occurrences[slot] = occurrences.get(slot, 0) + 1
            records.append(
                {
                    "slot": slot,
                    "occurrence": occurrences[slot],
                    "time": f"{alarm.hour:02d}:{alarm.minute:02d}",
                    "enabled": bool(alarm.repeat_mask & 1),
                    "weekdays": ", ".join(
                        name
                        for index, name in enumerate(
                            ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
                        )
                        if alarm.repeat_mask & (1 << (7 - index))
                    ),
                }
            )
        self.forward_controller_state_updates(_ALARM_COUNT(len(records)), _ALARM_ROWS(records))

    def _invalidate_alarm_list(self) -> None:
        self._alarm_list_reported = False
        self._repeat_alarms.clear()
        remember_alarm_list(self._coordinator, None)
        self._clear_repeat_alarm_observations()
        self.forward_controller_state_updates(_ALARM_COUNT(None), _ALARM_ROWS(None))

    async def rmcontrol_query_alarms(self) -> None:
        if not await self.refresh_alarm_list(preparation=False):
            if not self._coordinator.cancel_command.is_set():
                raise invalid("rmcontrol_alarm_query_no_reply")

    async def refresh_alarm_list(self, *, preparation: bool = True) -> bool:
        """Collect the list on this subscription. Silence leaves the list unknown."""
        self._require_alarm(repeat=True)
        session = self.command_capability_session
        cancel = self._coordinator.cancel_command
        started = False
        received = False

        def start_query() -> None:
            nonlocal started
            started = True
            self._alarm_list_generation += 1
            self._alarm_list_querying = True
            self._invalidate_alarm_list()

        try:
            await self._write_series(
                query_repeat_alarms(build=self._record),
                1,
                on_submit=start_query,
                track_command_write=not preparation,
            )
            if not started or cancel.is_set():
                return False
            if session is None or session is not self.command_capability_session:
                raise BedNotConnectedError
            try:
                async with asyncio.timeout(_ALARM_REPLY_WINDOW):
                    await cancel.wait()
            except TimeoutError:
                if session is None or session is not self.command_capability_session:
                    raise BedNotConnectedError from None
                received = not cancel.is_set() and self._alarm_list_reported
            return received
        finally:
            if started and session is self.command_capability_session:
                self._alarm_list_querying = False
                if received:
                    self._publish_alarm_list()
                elif self._alarm_list_reported:
                    self._invalidate_alarm_list()

    @property
    def alarm_list_has_reply(self) -> bool:
        return self._alarm_list_reported and not self._alarm_list_querying

    def validate_anti_snore_config(
        self, mode: Literal["count", "time"], value: int | float
    ) -> None:
        allowed = _ANTI_SNORE_COUNTS if mode == "count" else _ANTI_SNORE_TIMES
        if isinstance(value, bool) or value not in allowed:
            raise invalid("rmcontrol_anti_snore_value")
        super().validate_anti_snore_config(mode, value)

    async def rmcontrol_anti_snore_config(self, mode: Literal["count", "time"], value: int) -> None:
        self.validate_anti_snore_config(mode, value)
        await super().rmcontrol_anti_snore_config(mode, value)

    def alarm_list_selection(
        self,
        slot: int,
        occurrence: int | None,
        enabled: bool | None,
    ) -> tuple[RepeatAlarm, ...]:
        self._require_alarm(repeat=True)
        rows = self._repeat_alarms if self.alarm_list_has_reply else ()
        return select_alarm_rows(rows, slot, occurrence, enabled)

    async def change_alarm_list_record(
        self,
        slot: int,
        occurrence: int | None,
        enabled: bool | None,
        *,
        on_delivered: Callable[[], None] | None = None,
    ) -> None:
        selection = self.alarm_list_selection(slot, occurrence, enabled)
        session = self.command_capability_session

        def require_record() -> None:
            self.require_alarm_list_selection(slot, occurrence, enabled, selection, session)

        frame = (
            delete_repeat_alarm(slot, build=self._record)
            if enabled is None
            else toggle_alarm(selection[0], enabled)
        )
        result: list[Delivery] = []
        with delivered(result.append):
            await self._write_series(frame, 1, before_submit=require_record)
        if result == [Delivery.SENT]:
            if on_delivered is not None:
                on_delivered()
            await self._refresh_after_alarm_write()

    def require_alarm_list_selection(
        self,
        slot: int,
        occurrence: int | None,
        enabled: bool | None,
        expected: tuple[RepeatAlarm, ...],
        session: object | None,
    ) -> None:
        if session is not None and session is self.command_capability_session:
            try:
                current = self.alarm_list_selection(slot, occurrence, enabled)
                if current == expected or (enabled is None and set(current) == set(expected)):
                    return
            except ServiceValidationError as err:
                raise invalid("rmcontrol_alarm_changed") from err
        raise invalid("rmcontrol_alarm_changed")

    async def _refresh_after_alarm_write(self, delay: float = 0) -> None:
        if not self._session_is_current():
            return
        self._invalidate_alarm_list()
        if delay:
            await asyncio.sleep(delay)
        if not self._coordinator.cancel_command.is_set() and self._session_is_current():
            await self.refresh_alarm_list()

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        # No weekday bits is the application's Once choice.
        if alarm.enabled:
            self.validate_rmcontrol_alarm_action(self._alarm_action(alarm))
        if self.supports_rmcontrol_repeat_alarm:
            if alarm.slot_provided:
                self._require_unambiguous_alarm_slot(alarm.slot)
            else:
                self._require_alarm_allocation(alarm)

    def _require_unambiguous_alarm_slot(self, slot: int) -> None:
        rows = (
            self._repeat_alarms
            if self.alarm_list_has_reply
            else remembered_alarm_list(self._coordinator)
        )
        if sum(row.alarm_id == slot for row in rows) > 1:
            raise invalid("rmcontrol_alarm_ambiguous_slot")

    def _require_alarm_allocation(self, alarm: AlarmRequest) -> None:
        if not alarm.enabled:
            raise invalid("alarm_slot_required", device_name=self._coordinator.name)
        if not alarm.confirm_slot_overwrite:
            raise invalid("rmcontrol_alarm_confirm_slot")

    async def prepare_alarm_capability(self, alarm: AlarmRequest) -> tuple[int, int] | None:
        if alarm.slot_provided or not self.supports_rmcontrol_repeat_alarm:
            return None
        self._require_alarm_allocation(alarm)
        if not await self.refresh_alarm_list():
            raise invalid("rmcontrol_alarm_list_unread")
        # The app hides Add at seven records, even if some share a slot.
        if len(self._repeat_alarms) >= 7:
            raise invalid("richmat_repeat_alarm_full")
        occupied = {record.alarm_id for record in self._repeat_alarms}
        slot = next(slot for slot in range(1, 8) if slot not in occupied)
        return slot, self._alarm_list_generation

    def alarm_record_identity(self, alarm: AlarmRequest) -> tuple[int, int] | None:
        identity = alarm.record_identity
        if identity is not None:
            slot, generation = identity
            if (
                generation != self._alarm_list_generation
                or not self._alarm_list_reported
                or len(self._repeat_alarms) >= 7
                or any(row.alarm_id == slot for row in self._repeat_alarms)
            ):
                raise invalid("rmcontrol_alarm_changed")
        return identity

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        capability = super().alarm_capability
        if capability is not None and self.supports_rmcontrol_repeat_alarm:
            return replace(capability, requires_slot=False, allows_slot_overwrite=True)
        return capability

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        if not self.supports_rmcontrol_repeat_alarm:
            if alarm.enabled:
                await self.rmcontrol_single_alarm(
                    countdown_minutes(alarm.occurrence(), dt_util.now()), self._alarm_action(alarm)
                )
            else:
                await self.rmcontrol_single_alarm(0, None)
            return
        result: list[Delivery] = []
        if not alarm.slot_provided:
            self.validate_alarm(alarm)
            if alarm.record_identity is None:
                # Direct controller callers still prepare on their own link.
                alarm = replace(alarm, record_identity=await self.prepare_alarm_capability(alarm))
            identity = self.alarm_record_identity(alarm)
            assert identity is not None
            record = self._repeat_alarm_record(
                identity[0], alarm.hour, alarm.minute, alarm.weekdays, self._alarm_action(alarm)
            )

            def require_free_slot() -> None:
                self.alarm_record_identity(alarm)

            with delivered(result.append):
                await self._write_series(
                    self._repeat_alarm_frame(record),
                    1,
                    before_submit=require_free_slot,
                )
        else:
            if alarm.enabled:
                record = self._repeat_alarm_record(
                    alarm.slot, alarm.hour, alarm.minute, alarm.weekdays, self._alarm_action(alarm)
                )
                frame = self._repeat_alarm_frame(record)
            else:
                frame = delete_repeat_alarm(alarm.slot, build=self._record)
            with delivered(result.append):
                await self._write_series(
                    frame,
                    1,
                    before_submit=partial(self._require_unambiguous_alarm_slot, alarm.slot),
                )
        if result == [Delivery.SENT]:
            await self._refresh_after_alarm_write(delay=0.2)

    async def rmcontrol_single_alarm(self, minutes: int, action: str | None) -> None:
        low, high = self._single_alarm_frames(minutes, action)
        cancel = self._coordinator.cancel_command
        generation = self._coordinator.connection_generation
        caller = asyncio.current_task()
        submitted = False

        def admit_start() -> None:
            if caller is not None and caller.cancelling():
                note_frame_skipped()
                raise asyncio.CancelledError

        def started() -> None:
            nonlocal submitted
            submitted = True

        async def send_pair() -> None:
            await self._write_series(
                low,
                1,
                cancel,
                started,
                generation=generation,
                before_submit=admit_start,
                lane_reserved=True,
            )
            if submitted:
                # The low byte is already on this link. Finish the countdown before STOP.
                with command_frames_counted():
                    await self._write_series(
                        high,
                        1,
                        asyncio.Event(),
                        generation=generation,
                        lane_reserved=True,
                    )

        async with self.ble_lock:
            await settled(send_pair(), eager_start=True)

    async def _startup_frames(self) -> AsyncIterator[bytes]:
        yield action_frame(0, 0, self._nordic, "deviceFunctionItemExitLimit")
        loop = asyncio.get_running_loop()
        menu_started = loop.time()
        if self._has_alarm_catalog:
            for frame in self._clock_frames(dt_util.now()):
                yield frame
        if self.product_profile.settings.rmc_sleep_monitoring_type == "deviceSleepMonitoringBle":
            yield query_sleep_advertisement(build=self._record)
        await asyncio.sleep(max(0, menu_started + 0.3 - loop.time()))
        yield self._query("CheckClock")
        await asyncio.sleep(max(0, menu_started + 0.6 - loop.time()))
        yield self._query("CheckLight")

    async def _write_startup_frame(self, frame: bytes) -> None:
        await self._write_series(frame, 1, track_command_write=False)

    def _session_is_current(self) -> bool:
        client = self._session_client
        return (
            self.client is client
            and client.is_connected
            and client.services is self._session_services
        )

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        self._notify_callback = callback
        if self._notify_uuid is not None:
            return
        client = self._session_client
        characteristic = self._transport.notify
        self._reset_session()
        buffer = self._new_notification_buffer()
        self._notification_buffer = buffer

        def receive(_sender: object, data: bytearray) -> None:
            if (
                not self._session_is_current()
                or self._notify_uuid is None
                or self._notification_buffer is not buffer
            ):
                return
            payload = bytes(data)
            self._forward_notification(characteristic.uuid, payload)
            for notification in buffer.feed(payload):
                self._accept_notification(notification)

        async with self.ble_lock:
            if not self._session_is_current():
                raise BedNotConnectedError
            self._notify_uuid = characteristic.uuid
            try:
                await client.start_notify(characteristic, receive)
            except BaseException:
                self._notify_uuid = None
                raise
        await self._probe_menus()
        if self.supports_rmcontrol_anti_snore:
            try:
                for query in (query_anti_snore_switch, query_anti_snore_config):
                    await self._write_startup_frame(query(build=self._record))
            except BaseException:
                await self.stop_notify()
                raise

    def _reset_session(self) -> None:
        super()._reset_session()
        self._repeat_alarms.clear()
        self._alarm_list_reported = False
        self._alarm_list_querying = False
        self._auxiliary_reports.clear()
        self.forward_controller_state_updates(
            _LIGHT_COLOR(None),
            _ANTI_SNORE_COUNT(None),
            _ANTI_SNORE_TIME(None),
            _ALARM_COUNT(None),
            _ALARM_ROWS(None),
        )

    def _new_notification_buffer(self) -> Notifications2141:
        return Notifications2141()

    async def stop_notify(self) -> None:
        enabled = self._notify_uuid is not None
        self._notify_uuid = None
        self._notify_callback = None
        self._notification_buffer.clear()
        client = self._session_client
        if enabled:
            async with self.ble_lock:
                if self._session_is_current():
                    await client.stop_notify(self._transport.notify)

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = WRITE_SPACING_MS,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._write_series(command, repeat_count, cancel_event)

    async def _write_series(
        self,
        command: bytes,
        count: int,
        cancel: asyncio.Event | None = None,
        on_submit: Callable[[], None] | None = None,
        *,
        track_command_write: bool = True,
        settle_write: bool = False,
        generation: int | None = None,
        before_submit: Callable[[], None] | None = None,
        lane_reserved: bool = False,
    ) -> None:
        if generation is None:
            generation = self._coordinator.connection_generation
        cancel = cancel if cancel is not None else self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        if self._last_write_at is not None:
            delay = self._last_write_at + WRITE_SPACING_MS / 1000 - loop.time()
            if delay > 0:
                await asyncio.sleep(delay)
        if cancel.is_set():
            if track_command_write:
                note_frame_skipped()
            return

        def record_time() -> None:
            if (
                generation != self._coordinator.connection_generation
                or not self._session_is_current()
            ):
                raise ConnectionError("Command belongs to a previous BLE connection")
            if before_submit is not None:
                try:
                    before_submit()
                except Exception:
                    if track_command_write:
                        note_frame_skipped()
                    raise
            self._last_write_at = loop.time()

        await self._write_gatt_with_retry(
            self._transport.write.uuid,
            command,
            repeat_count=count,
            repeat_delay_ms=WRITE_SPACING_MS,
            wall_clock_pacing=True,
            cancel_event=cancel,
            characteristic=self._transport.write,
            expected_client=self._session_client,
            before_write=record_time,
            on_submit=on_submit,
            response=True,
            track_command_write=track_command_write,
            settle_write=settle_write,
            write_timeout=WRITE_RESPONSE_TIMEOUT,
            lane_reserved=lane_reserved,
        )

    async def _send_product_gesture(
        self, packet: bytes, action: RichmatAction, holds: bool
    ) -> None:
        if action.operate not in ("shortPress", "sustainPress"):
            await self.write_command(packet)
            return
        await self._send_gesture(packet, holds)

    async def _send_gesture(
        self,
        packet: bytes,
        holds: bool,
        duration_ms: int | None = None,
        *,
        before_submit: Callable[[], None] | None = None,
    ) -> None:
        cancel = self._coordinator.cancel_command
        stop = self._build_stop_command()
        receipt = self._stop_receipt()
        if holds:
            # The app arms a periodic timer and sends nothing before its first tick.
            try:
                async with asyncio.timeout(WRITE_SPACING_MS / 1000):
                    await cancel.wait()
            except TimeoutError:
                pass
        if cancel.is_set():
            note_frame_skipped()
            return

        context = current_command_context()
        lease_count = self.leased_hold_refreshes(WRITE_SPACING_MS) if holds else None
        finite = duration_ms is not None and lease_count is None
        repeat_count = lease_count or (self._coordinator.motor_pulse_count if holds else 1)
        if finite:
            assert duration_ms is not None
            repeat_count = (duration_ms + WRITE_SPACING_MS - 1) // WRITE_SPACING_MS

        loop = asyncio.get_running_loop()
        deadline = asyncio.timeout(None)
        sent = False

        def submitted() -> None:
            nonlocal sent
            now = loop.time()
            limit = context.hold_deadline if lease_count and context else deadline.when()
            if limit is not None and now >= limit:
                note_frame_skipped()
                raise GattWriteDeadlineExpired
            if not sent and finite:
                assert duration_ms is not None
                deadline.reschedule(now + duration_ms / 1000)
            sent = True

        async def release() -> None:
            if sent:
                await self._write_series(
                    stop, 1, asyncio.Event(), track_command_write=False, generation=receipt[0]
                )
                if context is not None:
                    context.cleanup_stop_sent = True
                    context.cleanup_stop_session = receipt

        async with self.releasing(release):
            write_timed_out = False
            try:
                async with deadline:
                    try:
                        await self._write_series(
                            packet,
                            repeat_count,
                            cancel,
                            submitted,
                            settle_write=True,
                            generation=receipt[0],
                            before_submit=before_submit,
                        )
                    except TimeoutError:
                        # A submitted write can fail while settling past the travel deadline.
                        write_timed_out = True
                        raise
                    if finite and sent:
                        # The last refresh still owns the remainder of the window.
                        await cancel.wait()
            except GattWriteDeadlineExpired:
                pass
            except TimeoutError:
                if write_timed_out or not deadline.expired():
                    raise


async def _timed_move(motor: str, controller: BedController, up: bool, duration_ms: int) -> None:
    current = require_controller(controller, Rmcontrol2141Controller)
    action = current._lookup(_MOTOR_ACTIONS[motor][0 if up else 1])
    if action is None or action.operate != "sustainPress":
        raise current.not_supported(motor)
    opcode, holds = current._frames(action, False)
    await current._send_gesture(current._action_frame(opcode, action.action), holds, duration_ms)


async def _select_color(controller: BedController, color: str) -> None:
    current = require_controller(controller, Rmcontrol2141Controller)
    if not current.supports_light_timer or not current._light_palette or color not in _LIGHT_COLORS:
        raise current.not_supported("light color")
    rgb = current._light_palette[_LIGHT_COLORS.index(color)]
    with current.sent_state(_LIGHT_COLOR(color), UNDER_BED_LIGHTS_RGB(rgb)):
        await current.write_command(build_light_color(rgb))


async def _speaker_action(name: str, controller: BedController) -> None:
    await require_controller(controller, Rmcontrol2141Controller)._execute(name)


async def _light_strip_off(controller: BedController) -> None:
    await require_controller(controller, Rmcontrol2141Controller).turn_off_light_strip()


async def _speaker_playback(playing: bool, controller: BedController) -> None:
    current = require_controller(controller, Rmcontrol2141Controller)
    action = current._lookup("MusicPausePlay")
    if action is None:
        raise invalid("option_unavailable")

    def require_toggle() -> None:
        reported = current._reported_state.get("rmcontrol_music_playing")
        if not isinstance(reported, bool):
            raise invalid("speaker_playback_unknown")
        if reported == playing:
            raise _PlaybackAlreadySet

    opcode, holds = current._frames(action, False)
    packet = current._action_frame(opcode, action.action)
    try:
        require_toggle()
        if action.operate in ("shortPress", "sustainPress"):
            await current._send_gesture(packet, holds, before_submit=require_toggle)
        else:
            await current._write_series(packet, 1, before_submit=require_toggle)
    except _PlaybackAlreadySet:
        return


async def _select_anti_snore_count(controller: BedController, count: str) -> None:
    current = require_controller(controller, Rmcontrol2141Controller)
    with current.sent_state(_ANTI_SNORE_COUNT(count)):
        await current.rmcontrol_anti_snore_config("count", int(count))


async def _select_anti_snore_time(controller: BedController, time: str) -> None:
    current = require_controller(controller, Rmcontrol2141Controller)
    with current.sent_state(_ANTI_SNORE_TIME(time)):
        await current.rmcontrol_anti_snore_config("time", int(time))


async def _set_anti_snore(controller: BedController, enabled: bool) -> None:
    current = require_controller(controller, Rmcontrol2141Controller)
    with current.sent_state(_ANTI_SNORE_ENABLED(enabled)):
        await current.rmcontrol_anti_snore_switch(enabled)


async def _refresh_anti_snore(controller: BedController) -> None:
    await require_controller(controller, Rmcontrol2141Controller).rmcontrol_query_anti_snore()


async def build_2141_controller(ctx: BuildContext, selector: str) -> Rmcontrol2141Controller:
    code = selector.removeprefix(RMCONTROL_2141_PREFIX)
    client = ctx.client
    if client is None or not client.is_connected:
        raise BedNotConnectedError
    transport = select_transport(client)
    if (ctx.variant == RICHMAT_VARIANT_NORDIC and transport.framed) or (
        ctx.variant == RICHMAT_VARIANT_WILINKE and not transport.framed
    ):
        raise ValueError("Configured RMControl transport disagrees with the GATT service")
    if code in DESKS:
        await ctx.preload("rmcontrol.desk")
        from .desk import RmcontrolDeskController

        return RmcontrolDeskController(ctx, code, client, transport)
    try:
        profile = product_profile(code)
    except KeyError:
        raise ValueError("Unknown RMControl 21.4.1 product") from None
    return Rmcontrol2141Controller(ctx, profile, client, transport)
