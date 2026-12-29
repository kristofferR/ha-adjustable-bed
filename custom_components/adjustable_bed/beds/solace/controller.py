"""Controller for the FFE1/11-byte adjustable-bed protocol family.

Accepted APK analyses prove several overlapping device-name routes with
different motor and accessory surfaces.  Profiles keep those capabilities
separate instead of exposing the historical union to every bed.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Collection
from datetime import datetime
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...card import CARD_AUDIO, CARD_HIDDEN, CARD_PRESET_SAVE, memory_card
from ...codec import ff_frame as codec
from ...command_scheduler import (
    Delivery,
    command_frames_counted,
    command_frames_not_counted,
    copy_context_without_command,
    delivered,
)
from ...const import (
    SOLACE_CHAR_UUID,
    SOLACE_VARIANT_HOMEKOBO,
    SOLACE_VARIANT_MOTION_FLEX,
    SOLACE_VARIANT_SLEEP_SOPHIE,
    SOLACE_VARIANT_WOOSA,
)
from ...controller_state import StateKey, StateUpdate
from ...errors import invalid
from ...profiles.ff_frame import (
    MOTION_FLEX_MASSAGE_REPLIES,
    SOLACE_PROFILES,
    SolaceCommands,
    SolaceProfile,
    accepts_motion_flex_name,
    resolve_solace_profile,
    solace_query_family,
)
from ...state_keys import LIGHT_LEVEL, LIGHT_TIMER_OPTION, MASSAGE_TIMER_MINUTES
from ..base import BedController, ProfileExecution, require_controller
from ..builder import BuildContext
from ..cancellation import cancellable
from ..catalog_buttons import Kind, catalog_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerMediaPlayerSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
)
from ..family_actions import SolaceAudioActions

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...controller_state import ControllerState
    from ...coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)

# The music volume the bed reports, 1 to 5, and the track last sent.
AUDIO_VOLUME: Final = StateKey[int | None]("solace_audio_volume")
MUSIC_TRACK: Final = StateKey[str | None]("solace_music_track")
# The music panel's five tracks and volume levels.
MUSIC_TRACKS: Final = tuple(str(track) for track in range(1, 6))
AUDIO_VOLUME_MAX: Final = 5
_ALARM_ACK_TIMEOUT = 1.5
AUDIO_AVAILABLE: Final = StateKey[bool]("solace_audio_available")
ALARM_ENABLED: Final = StateKey[bool]("solace_alarm_enabled")
ALARM_TIME: Final = StateKey[str]("solace_alarm_time")
ALARM_WEEKDAYS: Final = StateKey[str]("solace_alarm_weekdays")
ALARM_MODE: Final = StateKey[str]("solace_alarm_mode")
ALARM_MASSAGE: Final = StateKey[bool]("solace_alarm_massage")
ALARM_SOUND: Final = StateKey[str]("solace_alarm_sound")
MASSAGE_BACK: Final = StateKey[int]("solace_back_massage_level")
MASSAGE_FOOT: Final = StateKey[int]("solace_foot_massage_level")
MASSAGE_FREQUENCY: Final = StateKey[int]("solace_massage_frequency")
_MASSAGE_KEYS = (MASSAGE_BACK, MASSAGE_FOOT, MASSAGE_FREQUENCY)


def preset_selected(key: str) -> StateKey[bool]:
    """Whether the app last proved preset ``key`` selected."""
    return StateKey[bool](f"solace_{key}_selected")


def reported_volume(value: int) -> int | None:
    """The level in a volume reply's low nibble, which the app reads as the set level."""
    level = value & 0x0F
    return level if 1 <= level <= AUDIO_VOLUME_MAX else None


_SOLACE_ALARM_MODES = {"zero_g": 0x01, "memory_1": 0x02, "no_action": 0x03}
_MOTION_FLEX_ALARM_MODES = {
    **{value: key for key, value in _SOLACE_ALARM_MODES.items()},
    4: "zero_g_left",
    5: "zero_g_right",
    6: "zero_g",
}
_SOLACE_ALARM_SOUNDS = {
    "none": 0x00,
    "alarm": 0x01,
    "music_1": 0x11,
    "music_2": 0x12,
    "music_3": 0x13,
    "music_4": 0x14,
    "music_5": 0x15,
}
# Cover method stem and maximum angle for each axis a profile can list.
_AXES = {
    "back": ("back", 68),
    "legs": ("legs", 45),
    "head": ("head", 68),
    "hip": ("hip", 68),
    "lumbar": ("lumbar", 30),
    "bed_height": ("lift", 68),
    "tilt": ("tilt", 45),
}
__all__ = ["SolaceCommands", "SolaceController", "SolaceProfile", "resolve_solace_profile"]


def build_solace_clock_command(now: datetime) -> bytes:
    """Build the MotionFlex startup clock-sync frame."""
    return codec.clock(now, now.isoweekday())


def build_solace_alarm_command(
    *,
    enabled: bool,
    hour: int,
    minute: int,
    weekdays: Collection[int],
    mode: str,
    massage: bool,
    sound: str,
) -> bytes:
    """Build the MotionFlex alarm frame from user-facing values."""
    weekday_mask = 0
    for weekday in weekdays:
        weekday_mask |= 1 << weekday
    return codec.alarm(
        switch=0x01 if enabled else 0xA1,
        hour=hour,
        minute=minute,
        weekday_mask=weekday_mask,
        repeat=bool(weekdays),
        mode=_SOLACE_ALARM_MODES[mode],
        massage=massage,
        sound=_SOLACE_ALARM_SOUNDS[sound],
    )


# Shared wake actions and this app's mode names, default first.
_ALARM_MODES: Final = {"none": "no_action", "zero_g": "zero_g", "memory_1": "memory_1"}
_NAMED_PRESET_PROGRAM: Final = {
    "tv": (SolaceCommands.PROGRAM_TV, SolaceCommands.PROGRAM_TV_DESELECTED),
    "zero_g": (SolaceCommands.PROGRAM_ZERO_G, SolaceCommands.PROGRAM_ZERO_G_DESELECTED),
    "anti_snore": (SolaceCommands.PROGRAM_ANTI_SNORE, SolaceCommands.PROGRAM_ANTI_SNORE_DESELECTED),
}
_MEMORY_PROGRAM: Final = {
    1: (SolaceCommands.PROGRAM_MEMORY_1, SolaceCommands.PROGRAM_MEMORY_1_SELECTED),
    2: (SolaceCommands.PROGRAM_MEMORY_2, SolaceCommands.PROGRAM_MEMORY_2_SELECTED),
}
_MOTION_FLEX_PROGRAM: Final = {
    **{f"memory_{slot}": frames for slot, frames in _MEMORY_PROGRAM.items()},
    **_NAMED_PRESET_PROGRAM,
}
_MOTION_FLEX_PRESET_QUERIES: Final = dict(zip(
    ("memory_1", "memory_2", "tv", "zero_g", "anti_snore"),
    SolaceCommands.QUERY_Q2,
    strict=True,
))
_MOTION_FLEX_SAVE_CONFIRMATION: Final = "solace_confirm_save_or_clear"
_LIGHT_TIMER_DEADLINE: Final = StateKey[float | None]("solace_light_timer_deadline")
_MASSAGE_TIMER_DEADLINE: Final = StateKey[float | None]("solace_massage_timer_deadline")
_LIGHT_TIMER_SECONDS: Final = {"10 min": 600, "8 hours": 28800, "10 hours": 36000}
_TIMER_EXPIRY: Final = {
    _LIGHT_TIMER_DEADLINE: LIGHT_TIMER_OPTION("Off"),
    _MASSAGE_TIMER_DEADLINE: MASSAGE_TIMER_MINUTES(0),
}


def _has_speaker(controller: BedController) -> bool:
    return isinstance(controller, SolaceController) and controller.solace_audio_available


class SolaceController(ProfileExecution[SolaceProfile], BedController, SolaceAudioActions):
    """Controller for Solace beds."""

    def __init__(
        self, coordinator: AdjustableBedCoordinator, *, homekobo: bool = False,
        motion_flex: bool = False,
    ) -> None:
        """Initialize the name route or an explicit Solace app choice."""
        super().__init__(coordinator)
        self._homekobo = homekobo
        self._explicit_motion_flex = motion_flex
        self._query_task: asyncio.Task[None] | None = None
        self._notification_token: object | None = None
        self._reported_presets: set[str] = set()
        self._solace_notify_targets: tuple[str | BleakGATTCharacteristic, ...] = ()
        self._reapplicable_alarm: codec.MotionFlexAlarmStatus | None = None
        self._reported_alarm_massage: bool | None = None
        self._reported_speaker: bool | None = None
        self._alarm_reported = asyncio.Event()
        self._alarm_ack: asyncio.Event | None = None
        self._alarm_report_revision = 0
        _LOGGER.debug("SolaceController initialized")

    # ProfileExecution only reads profile; this controller derives it.
    @property
    def profile(self) -> SolaceProfile:  # ty: ignore[incompatible-property-override]
        """Return the profile for the latest observed BLE name."""
        if self._explicit_motion_flex:
            return SOLACE_PROFILES["motion_flex"]
        return resolve_solace_profile(self._coordinator.ble_device_name, homekobo=self._homekobo)

    @property
    def _motion_flex(self) -> bool:
        return self.profile.key == "motion_flex"

    @property
    def protocol_diagnostics(self) -> dict[str, str]:
        """Expose the selected evidence profile in support bundles."""
        return {
            "solace_profile": self.profile.key,
            "solace_query_family": self._query_family or "none",
        }

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        """The music panel's track picker."""
        if not self.supports_solace_audio:
            return ()

        async def track(c: BedController, option: str) -> None:
            controller = require_controller(c, SolaceController)
            if not controller.supports_solace_audio:
                raise invalid("solace_audio_unavailable")
            await controller.solace_select_music(int(option))

        return (
            ControllerSelectSpec(
                "solace_music_track",
                "solace_music_track",
                MUSIC_TRACK,
                MUSIC_TRACKS,
                track,
                # Like the music buttons, a track waits for a movement instead of stopping it.
                cancel_running=False,
                card=CARD_AUDIO,
                available_fn=_has_speaker,
            ),
        )

    @property
    def controller_media_player_specs(self) -> tuple[ControllerMediaPlayerSpec, ...]:
        """The bed speaker, at the volume the bed reports."""
        if not self.supports_solace_audio:
            return ()

        async def volume(c: BedController, level: int) -> None:
            controller = require_controller(c, SolaceController)
            if not controller.supports_solace_audio:
                raise invalid("solace_audio_unavailable")
            await controller.solace_set_audio_volume(level)

        return (
            ControllerMediaPlayerSpec(
                "speaker",
                volume_key=AUDIO_VOLUME,
                volume_min=1,
                volume_max=AUDIO_VOLUME_MAX,
                set_volume_fn=volume,
                available_fn=_has_speaker,
            ),
        )

    @property
    def reports_no_audio(self) -> bool:
        """Whether the bed's alarm reply said it has no audio; the profile decides until then."""
        return self._coordinator.controller_state.get(AUDIO_AVAILABLE) is False

    @property
    def solace_audio_available(self) -> bool:
        if self._motion_flex:
            return self._coordinator.controller_state.get(AUDIO_AVAILABLE) is True
        return self.supports_solace_audio and not self.reports_no_audio

    @property
    def solace_audio_needs_live_report(self) -> bool:
        return self._motion_flex

    async def async_prepare_solace_audio(self) -> Callable[[], None]:
        if not self._motion_flex:
            return await super().async_prepare_solace_audio()
        await self._wait_for_motion_flex_alarm_report("solace_audio_unavailable")
        token = self._notification_token

        def check_speaker() -> None:
            if token is None or self._notification_token is not token or self._reported_speaker is not True:
                raise invalid("solace_audio_unavailable")

        check_speaker()
        return check_speaker

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        if not self._motion_flex:
            return ()
        return tuple(
            ControllerStateSensorSpec(
                key, key, key, "mdi:vibrate",
                entity_registry_enabled_default=True, entity_category=None,
            )
            for key in _MASSAGE_KEYS
        )

    @property
    def controller_state_binary_sensor_specs(
        self,
    ) -> tuple[ControllerStateBinarySensorSpec, ...]:
        """Expose the decoded MotionFlex alarm reply and its configuration."""
        if not self.supports_solace_alarm:
            return ()
        return (
            ControllerStateBinarySensorSpec(
                key="solace_alarm_enabled",
                translation_key="solace_alarm_enabled",
                state_key=ALARM_ENABLED,
                icon="mdi:alarm",
                attribute_keys=(
                    ALARM_TIME,
                    ALARM_WEEKDAYS,
                    ALARM_MODE,
                    ALARM_MASSAGE,
                    ALARM_SOUND,
                    AUDIO_AVAILABLE,
                ),
                entity_registry_enabled_default=True,
                entity_category=None,
            ),
        )

    @property
    def control_characteristic_uuid(self) -> str:
        """Return the UUID of the control characteristic."""
        return SOLACE_CHAR_UUID

    @property
    def requires_notification_channel(self) -> bool:
        """Keep FFE1 subscribed where a route queries preset and accessory state."""
        return self.profile.queries is not None

    @property
    def _query_family(self) -> str | None:
        """Return the accepted preset-status query family for this name route."""
        return solace_query_family(self.profile, self._coordinator.ble_device_name)

    def _motion_flex_characteristics(
        self, client: BleakClient | None,
    ) -> tuple[BleakGATTCharacteristic, ...]:
        if not self._motion_flex or client is None:
            return ()
        return tuple(
            char for service in client.services for char in service.characteristics
            if char.uuid.lower() == SOLACE_CHAR_UUID
        )

    async def write_command(
        self, command: bytes, repeat_count: int = 1, repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        client = self.client
        chars = self._motion_flex_characteristics(client)
        if not chars:
            await super().write_command(command, repeat_count, repeat_delay_ms, cancel_event)
            return
        await self._write_gatt_with_retry(
            SOLACE_CHAR_UUID, command, repeat_count=repeat_count, repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel_event, response=self._write_with_response,
            characteristic=chars[-1], expected_client=client,
        )

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        """Subscribe to FFE1 and request the five preset-selection states."""
        self._notify_callback = callback
        client = self.client
        if client is None or not client.is_connected:
            _LOGGER.warning("Cannot start Solace notifications: not connected")
            return

        if self._motion_flex:
            self._clear_alarm_session()
        token = self._notification_token = object()
        generation = self._coordinator.connection_generation
        self._reported_presets.clear()
        if self._motion_flex:
            self.forward_controller_state_updates(
                *(StateUpdate(preset_selected(key), None) for key in _MOTION_FLEX_PRESET_QUERIES)
            )

        def current() -> bool:
            return (
                self._notification_token is token
                and self.client is client
                and self._coordinator.connection_generation == generation
            )

        def receive(sender: object, data: bytearray) -> None:
            if current():
                self._handle_notification(sender, data)

        # The app subscribes to each discovered FFE1 but writes to the last one.
        self._solace_notify_targets = ()
        for target in self._motion_flex_characteristics(client) or (SOLACE_CHAR_UUID,):
            try:
                await client.start_notify(target, receive)
            except BleakError as err:
                _LOGGER.debug("Could not start Solace notifications: %s", err)
            else:
                if not current():
                    return
                self._solace_notify_targets += (target,)
        if not self._solace_notify_targets or not current():
            return
        query_family = self._query_family
        if query_family is None:
            return
        if (
            query_family in ("q1", "q2")
            and not self._motion_flex
            and self._coordinator.controller is self
        ):
            # A report can arrive inside start_notify. Default only silent slots
            # and only after a successful subscription.
            self.forward_controller_state_updates(
                *(
                    preset_selected(key)(False)
                    for key in ("tv", "zero_g", "memory_1", "memory_2", "anti_snore")
                    if preset_selected(key) not in self._reported_presets
                )
            )

        if self._query_task is not None:
            self._query_task.cancel()
        # Not the connecting command's: its cancel event would end every query.
        self._query_task = asyncio.create_task(
            self._async_query_preset_states(query_family),
            name=f"solace-preset-state-{self._coordinator.address}",
            context=copy_context_without_command(),
        )

    async def _async_query_preset_states(self, query_family: str) -> None:
        """Issue the app-proven startup query sequence without delaying setup."""
        if self._coordinator.controller is not self:
            return
        queries = SolaceCommands.QUERY_Q1 if query_family == "q1" else SolaceCommands.QUERY_Q2

        async def run_queries(controller: BedController) -> None:
            if controller is not self:
                return
            if self.profile.clock_sync:
                await controller.write_command(
                    build_solace_clock_command(dt_util.now()),
                    cancel_event=asyncio.Event(),
                )
                queries_with_accessories = (*queries, SolaceCommands.LIGHT_STATUS_QUERY)
            else:
                queries_with_accessories = queries
            if self.supports_solace_audio and not self.reports_no_audio:
                queries_with_accessories = (
                    *queries_with_accessories,
                    SolaceCommands.AUDIO_VOLUME_QUERY,
                )
            for index, command in enumerate(queries_with_accessories):
                await controller.write_command(command, cancel_event=asyncio.Event())
                if command == SolaceCommands.AUDIO_VOLUME_QUERY:
                    volume_asked.set()
                if index < len(queries_with_accessories) - 1:
                    await asyncio.sleep(self.profile.query_spacing_ms / 1000)

        volume_asked = asyncio.Event()
        task = asyncio.current_task()
        generation = self._coordinator.connection_generation

        def current() -> bool:
            return (
                self._query_task is task
                and self._coordinator.controller is self
                and self._coordinator.connection_generation == generation
            )

        try:
            await asyncio.sleep(self.profile.query_delay_ms / 1000)
            try:
                await self._coordinator.async_execute_controller_query(
                    run_queries, skip_disconnect=True, preemptible=True, run_if=current
                )
            except asyncio.CancelledError:
                if (
                    task is None
                    or task.cancelling()
                    or volume_asked.is_set()
                    or not self.supports_solace_audio
                    or self.reports_no_audio
                ):
                    raise
            else:
                return
            # A command preempted the batch before the volume query: ask on its own.
            await self._query_until_sent(
                lambda: self.write_command(
                    SolaceCommands.AUDIO_VOLUME_QUERY, cancel_event=asyncio.Event()
                ),
                current,
            )
        except (BleakError, ConnectionError, RuntimeError) as err:
            # State is advisory. A failed query must not prevent bed controls.
            _LOGGER.debug("Solace preset-state query failed: %s", err)
        finally:
            if self._query_task is asyncio.current_task():
                self._query_task = None

    async def _query_until_sent(
        self, send: Callable[[], Awaitable[None]], current: Callable[[], bool]
    ) -> None:
        """Queue one state query, again after every command that preempts it.

        A cancellation no new command caused ends the query instead of retrying,
        so it can never spin. A command that preempts it mid-write may get it
        sent twice: a read asked again costs one more reply, while one not asked
        again leaves its state unknown.
        """

        async def query(controller: BedController) -> None:
            if controller is self and current():
                await send()

        while current():
            preemptions = self._coordinator.cancel_counter
            try:
                await self._coordinator.async_execute_controller_query(
                    query, skip_disconnect=True, preemptible=True, run_if=current
                )
                return
            except asyncio.CancelledError:
                task = asyncio.current_task()
                if task is None or task.cancelling():
                    raise
                if self._coordinator.cancel_counter == preemptions:
                    return

    async def stop_notify(self) -> None:
        """Stop the FFE1 state subscription."""
        targets = self._solace_notify_targets
        self._clear_alarm_session()
        client = self.client
        if self._query_task is not None:
            self._query_task.cancel()
            self._query_task = None
        if client is None or not client.is_connected:
            return
        for target in targets:
            try:
                await client.stop_notify(target)
            except BleakError as err:
                _LOGGER.debug("Could not stop Solace notifications: %s", err)

    def on_disconnect(self) -> None:
        self._clear_alarm_session()
        super().on_disconnect()

    def _clear_alarm_session(self) -> None:
        self._notification_token = None
        self._solace_notify_targets = ()
        self._reapplicable_alarm = None
        self._reported_alarm_massage = None
        self._reported_speaker = None
        self._alarm_reported.set()
        self._alarm_reported = asyncio.Event()
        if self._alarm_ack is not None:
            self._alarm_ack.set()
            self._alarm_ack = None

    def _handle_notification(self, _: object, data: bytearray) -> None:
        """Forward and parse the app-proven substring-based state replies."""
        payload = bytes(data)
        self.forward_raw_notification(SOLACE_CHAR_UUID, payload)
        self._parse_notification(payload)

    def _parse_notification(self, data: bytes) -> None:
        """Update selected preset flags from Q1/Q2 replies and command echoes."""
        updates: list[StateUpdate] = []
        if self._query_family == "q1":
            prefix = bytes.fromhex("FF FF FF FF 03 12 00")
            selectors = {
                0xA9: "zero_g",
                0xAA: "memory_1",
                0xAB: "memory_2",
                0xAF: "anti_snore",
            }
            # HomeKobo K2 tests AB twice. Only a TV program echo can
            # independently establish its TV state on that route.
            if self.profile.key == "home_k1":
                selectors[0xA5] = "tv"
        else:
            prefix = bytes.fromhex("FF FF FF FF 03 06 00")
            selectors = {
                0x05: "tv",
                0x09: "zero_g",
                0x0A: "memory_1",
                0x0B: "memory_2",
                0x0F: "anti_snore",
            }
        for selector, key in selectors.items():
            if prefix + bytes([selector]) in data:
                updates.append(preset_selected(key)(True))

        state_frames = {
            SolaceCommands.PROGRAM_MEMORY_1: ("memory_1", True),
            SolaceCommands.PROGRAM_MEMORY_1_SELECTED: ("memory_1", False),
            SolaceCommands.PROGRAM_MEMORY_2: ("memory_2", True),
            SolaceCommands.PROGRAM_MEMORY_2_SELECTED: ("memory_2", False),
            SolaceCommands.PROGRAM_TV: ("tv", True),
            SolaceCommands.PROGRAM_TV_DESELECTED: ("tv", False),
            SolaceCommands.PROGRAM_ZERO_G: ("zero_g", True),
            SolaceCommands.PROGRAM_ZERO_G_DESELECTED: ("zero_g", False),
            SolaceCommands.PROGRAM_ANTI_SNORE: ("anti_snore", True),
            SolaceCommands.PROGRAM_ANTI_SNORE_DESELECTED: ("anti_snore", False),
        }
        for frame, (key, selected) in state_frames.items():
            if frame in data:
                updates.append(preset_selected(key)(selected))

        self._reported_presets.update(update.key for update in updates)
        if self._motion_flex:
            self._parse_motion_flex_status(data, updates)
            if updates:
                self.forward_controller_state_updates(*updates)
            return

        volume_prefix = bytes.fromhex("FF FF FF FF 01 00 15 0B")
        if (volume_index := data.find(volume_prefix)) >= 0 and len(data) > volume_index + 8:
            updates.append(AUDIO_VOLUME(reported_volume(data[volume_index + 8])))

        light_prefix = bytes.fromhex("FF FF FF FF 05 00 01")
        if (light_index := data.find(light_prefix)) >= 0 and len(data) > light_index + 7:
            light_level = data[light_index + 7]
            if 0 <= light_level <= self.light_level_max:
                updates.append(LIGHT_LEVEL(light_level))

        alarm_none_prefix = bytes.fromhex("FF FF FF FF 01 00 03 0B")
        if (alarm_none_index := data.find(alarm_none_prefix)) >= 0 and len(
            data
        ) > alarm_none_index + 8:
            updates += [
                ALARM_ENABLED(False),
                AUDIO_AVAILABLE(data[alarm_none_index + 8] != 0),
            ]

        alarm_prefix = bytes.fromhex("FF FF FF FF 01 00 04 13")
        if (alarm_index := data.find(alarm_prefix)) >= 0 and len(data) >= alarm_index + 17:
            payload = data[alarm_index + 8 : alarm_index + 17]
            enabled = payload[0] in {0x0F, 0x1F}
            weekdays = [str(day) for day in range(1, 8) if payload[4] & (1 << day)]
            mode = {value: key for key, value in _SOLACE_ALARM_MODES.items()}.get(
                payload[6], f"unknown_{payload[6]:02x}"
            )
            sound = {value: key for key, value in _SOLACE_ALARM_SOUNDS.items()}.get(
                payload[8], f"unknown_{payload[8]:02x}"
            )
            updates += [
                ALARM_ENABLED(enabled),
                ALARM_TIME(f"{payload[1]:02x}:{payload[2]:02x}"),
                ALARM_WEEKDAYS(",".join(weekdays)),
                ALARM_MODE(mode),
                ALARM_MASSAGE(payload[7] == 1),
                ALARM_SOUND(sound),
                # The switch byte of a stored alarm also tells whether the bed has a speaker.
                AUDIO_AVAILABLE(payload[0] not in {0x0F, 0xAF}),
            ]
        if updates:
            self.forward_controller_state_updates(*updates)

    def _parse_motion_flex_status(self, data: bytes, updates: list[StateUpdate]) -> None:
        if (volume := codec.motionflex_volume_digit(data)) is not None:
            updates.append(AUDIO_VOLUME(reported_volume(volume)))
        if codec.HEADER + b"\x05\x00\x01" in data and len(data) > 7:
            level = data[7]
            updates.append(LIGHT_LEVEL(level if level <= self.light_level_max else None))
            if level == 0:
                updates.extend(self._light_timer_off())
        for key, replies in zip(_MASSAGE_KEYS, MOTION_FLEX_MASSAGE_REPLIES, strict=True):
            if replies[0][:8] not in data:
                continue
            for level, reply in enumerate(replies, start=int(key is MASSAGE_FREQUENCY)):
                if reply in data:
                    updates.append(key(level))
                    break
            break

        if self._alarm_ack is not None and codec.motionflex_alarm_ack(data):
            self._alarm_ack.set()
        if (alarm := codec.motionflex_alarm_status(data)) is None:
            return
        self._reapplicable_alarm = None
        self._alarm_report_revision += 1
        self._reported_alarm_massage = bool(alarm.schedule and alarm.schedule[6] == 1)
        self._reported_speaker = alarm.audio
        self._alarm_reported.set()
        updates.extend((ALARM_ENABLED(alarm.enabled), AUDIO_AVAILABLE(alarm.audio)))
        if not alarm.schedule:
            updates.extend(StateUpdate(key, None) for key in (
                ALARM_TIME, ALARM_WEEKDAYS, ALARM_MODE, ALARM_MASSAGE, ALARM_SOUND,
            ))
            return
        hour, minute, _, days, _, mode, massage, sound = alarm.schedule
        time = f"{hour:02x}{minute:02x}"
        valid_time = time.isdecimal() and int(time[:2]) < 24 and int(time[2:]) < 60
        wake_action = _MOTION_FLEX_ALARM_MODES.get(mode)
        if valid_time and wake_action is not None:
            self._reapplicable_alarm = alarm
        if alarm.audio:
            sound_name = f"music_{sound - 0x10}" if 0x11 <= sound <= 0x15 else "none"
        else:
            sound_name = "alarm" if sound == 1 else "none"
        updates.extend((
            ALARM_TIME(f"{time[:2]}:{time[2:]}") if valid_time else StateUpdate(ALARM_TIME, None),
            ALARM_WEEKDAYS(",".join(str(day) for day in range(1, 8) if days & (1 << day))),
            ALARM_MODE(wake_action) if wake_action is not None else StateUpdate(ALARM_MODE, None),
            ALARM_MASSAGE(massage == 1),
            ALARM_SOUND(sound_name),
        ))

    # Capability properties
    @property
    def supports_preset_flat(self) -> bool:
        """Avoid sending either flat variant to an unidentified manual route."""
        return self.profile.presets

    @property
    def supports_preset_zero_g(self) -> bool:
        return self.profile.presets

    @property
    def supports_preset_anti_snore(self) -> bool:
        return self.profile.presets

    @property
    def supports_preset_tv(self) -> bool:
        return self.profile.presets

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        async def recall(ctrl: BedController, frame: bytes) -> None:
            await require_controller(ctrl, SolaceController)._send_preset(frame)

        buttons = (
            catalog_button(
                key, name, partial(recall, frame=frame), kind=Kind.PRESET, invalidates_position=True
            )
            for key, name, frame in self.profile.scenes
        )
        specs = tuple(button for button in buttons if button is not None)
        if not self._motion_flex:
            return specs
        return specs + tuple(
            ControllerButtonSpec(
                f"program_memory_{slot}",
                f"Save or clear memory {slot}",
                lambda ctrl, slot=slot: require_controller(ctrl, SolaceController)._program_motion_flex_preset(
                    f"memory_{slot}", _MEMORY_PROGRAM[slot],
                ),
                translation_key=f"solace_program_memory_{slot}",
                card=memory_card(slot, save=True),
                requires_confirmation=True,
                enforce_confirmation=True,
                confirmation_key=_MOTION_FLEX_SAVE_CONFIRMATION,
                combine_confirmed=True,
                prepare_combined_fn=lambda ctrl, slot=slot: require_controller(
                    ctrl, SolaceController,
                ).prepare_memory_programming(slot),
            )
            for slot in (1, 2)
        ) + tuple(
            ControllerButtonSpec(
                f"solace_program_{key}",
                f"Save or clear {label} position",
                lambda ctrl, key=key: require_controller(ctrl, SolaceController)._program_named_position(key),
                translation_key=f"solace_program_{key}",
                card=CARD_PRESET_SAVE,
                requires_confirmation=True,
                enforce_confirmation=True,
                confirmation_key=_MOTION_FLEX_SAVE_CONFIRMATION,
                combine_confirmed=True,
                prepare_combined_fn=lambda ctrl, key=key: require_controller(
                    ctrl, SolaceController,
                )._prepare_motion_flex_preset(key),
            )
            for key, label in (("tv", "TV"), ("zero_g", "zero gravity"), ("anti_snore", "anti-snore"))
        ) + (
            ControllerButtonSpec(
                "solace_reapply_alarm",
                "Reapply reported alarm",
                lambda ctrl: require_controller(ctrl, SolaceController).reapply_motion_flex_alarm(),
                translation_key="solace_reapply_alarm",
                requires_confirmation=True,
                enforce_confirmation=True,
                requires_live_connection=True,
                combine_sides=False,
                entity_registry_enabled_default=False,
            ),
        ) + tuple(
            ControllerButtonSpec(
                f"solace_save_{key}",
                "Save current position",
                lambda ctrl, key=key: require_controller(ctrl, SolaceController)._save_motion_flex_position(key),
                translation_key=f"solace_save_{key}",
                card=CARD_HIDDEN,
                config=True,
                requires_confirmation=True,
                enforce_confirmation=True,
                confirmation_key="solace_confirm_explicit_save",
                combine_sides=False,
                entity_registry_enabled_default=False,
            )
            for key in _MOTION_FLEX_PROGRAM
        ) + tuple(
            ControllerButtonSpec(
                f"solace_alarm_preview_{track}",
                f"Preview alarm sound {track}",
                lambda ctrl, track=track: require_controller(ctrl, SolaceController)._preview_alarm_sound(track),
                translation_key=f"solace_alarm_preview_{track}",
                cancel_movement=False,
                prepare_combined_fn=lambda ctrl: require_controller(
                    ctrl, SolaceController,
                ).async_prepare_solace_audio(),
            )
            for track in range(1, 6)
        )

    async def _program_named_position(self, key: str) -> None:
        await self._program_motion_flex_preset(key, _NAMED_PRESET_PROGRAM[key])

    async def _prepare_motion_flex_preset(self, key: str) -> Callable[[], None]:
        """Read the slot on this link before deciding whether the gesture saves or clears."""
        client = self.client
        token = self._notification_token

        def require_link() -> None:
            if (
                not self._motion_flex or token is None or self._notification_token is not token
                or self.client is not client or client is None or not client.is_connected
                or not self._solace_notify_targets
            ):
                raise invalid("solace_preset_needs_status")

        require_link()
        selected = preset_selected(key)
        if self._coordinator.controller_state.get(selected) is None:
            # This command owns the lane, so the detached startup scan cannot
            # answer for it. The app receives a positive marker for saved slots.
            with command_frames_not_counted():
                await self.write_command(_MOTION_FLEX_PRESET_QUERIES[key])
            await cancellable(
                asyncio.sleep(self.profile.query_spacing_ms / 1000),
                self._coordinator.cancel_command,
            )

        saved = self._coordinator.controller_state.get(selected)
        if saved is None:
            raise invalid("solace_preset_state_unknown")

        def require_status() -> None:
            require_link()
            if self._coordinator.controller_state.get(selected) is not saved:
                raise invalid("solace_preset_state_unknown")

        require_status()
        return require_status

    async def _program_motion_flex_preset(self, key: str, frames: tuple[bytes, bytes]) -> None:
        require_status = await self._prepare_motion_flex_preset(key)
        saved = self._coordinator.controller_state.get(preset_selected(key)) is True
        await self._write_motion_flex_memory(
            key, frames[saved], before_write=require_status,
        )

    async def _write_motion_flex_memory(
        self, key: str, frame: bytes, *,
        before_write: Callable[[], None] | None = None,
    ) -> None:
        client = self.client
        chars = self._motion_flex_characteristics(client)
        await self._write_gatt_with_retry(
            SOLACE_CHAR_UUID, frame, response=self._write_with_response,
            characteristic=chars[-1] if chars else None, expected_client=client,
            before_write=before_write,
            on_submit=lambda: self.forward_controller_state_updates(StateUpdate(preset_selected(key), None)),
        )

    async def _save_motion_flex_position(self, key: str) -> None:
        """Write the save frame only when the user selects the explicit save action."""
        if not self._motion_flex:
            raise invalid("not_supported_by_bed", feature="Save current position")
        await self._write_motion_flex_memory(key, _MOTION_FLEX_PROGRAM[key][0])

    @property
    def replaced_standard_button_keys(self) -> frozenset[str]:
        if self._motion_flex:
            return frozenset({"program_memory_1", "program_memory_2"})
        return super().replaced_standard_button_keys

    def controller_button_available(self, key: str) -> bool:
        if key.startswith("solace_alarm_preview_"):
            return self.solace_audio_available
        if self._motion_flex:
            if key == "solace_reapply_alarm":
                return self._reapplicable_alarm is not None
        return super().controller_button_available(key)

    @property
    def supports_relaxing_bedtime(self) -> bool:
        """Return whether MotionFlex exposes its relaxing-bedtime preset."""
        return self.profile.relaxing_bedtime

    @property
    def supports_solace_audio(self) -> bool:
        """Return whether MotionFlex exposes music and volume controls."""
        return self.profile.audio

    @property
    def supports_solace_alarm(self) -> bool:
        """Return whether the route exposes the alarm packet family."""
        return self.profile.alarm

    @property
    def solace_alarm_sound_options(self) -> tuple[str, ...]:
        """Sounds accepted by this app profile's alarm action."""
        if self._motion_flex:
            if self.solace_audio_available:
                return ("none", "music_1", "music_2", "music_3", "music_4", "music_5")
            if self.reports_no_audio:
                return ("alarm", "none")
        return ("none", "alarm", "music_1", "music_2", "music_3", "music_4", "music_5")

    @property
    def supports_memory_presets(self) -> bool:
        """Return whether the identified route has numbered memories."""
        return self.profile.presets

    @property
    def memory_slot_count(self) -> int:
        """Return only the two slots that are not overloaded named presets."""
        return self.profile.memory_slots

    @property
    def supports_memory_programming(self) -> bool:
        """Return whether the two numbered memories can be programmed."""
        return self.profile.presets

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        """The same gesture clears a slot that is already programmed."""
        return self._motion_flex

    def command_capabilities_require_live(self, action: str) -> bool:
        return (action == "memory_save" and self._motion_flex) or super().command_capabilities_require_live(action)

    @property
    def command_capability_session(self) -> object | None:
        # Legacy routes can retain a checked connection without subscribing to FFE1.
        if self._motion_flex:
            return self._notification_token
        return super().command_capability_session

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        """Return only the motors proven for the selected profile."""

        def spec(axis: str) -> MotorControlSpec:
            stem, max_angle = _AXES[axis]
            return MotorControlSpec(
                key=axis,
                translation_key=axis,
                open_fn=lambda ctrl: getattr(ctrl, f"move_{stem}_up")(),
                close_fn=lambda ctrl: getattr(ctrl, f"move_{stem}_down")(),
                stop_fn=lambda ctrl: getattr(ctrl, f"move_{stem}_stop")(),
                max_angle=max_angle,
            )

        return tuple(spec(axis) for axis in self.profile.axes)

    # HA cover actions have no button-release event. Keep the existing timeout as
    # an integration safety cap, while still allowing an explicit stop to cancel it.
    _MOVEMENT_SAFETY_TIMEOUT: float = 5.0

    async def _send_stop(self) -> None:
        """Send STOP command with fresh cancel event."""
        await self.write_command(SolaceCommands.MOTOR_STOP, cancel_event=asyncio.Event())

    async def _move_with_stop(self, command: bytes) -> None:
        """Send a press command and guarantee its protocol STOP cleanup."""
        async with self.releasing(lambda: self._send_stop()):
            # Send move command once (latched — controller holds motor state)
            await self.write_command(command, cancel_event=asyncio.Event())
            # Wait for movement duration, interruptible by coordinator's cancel event
            try:
                await asyncio.wait_for(
                    self._coordinator.cancel_command.wait(),
                    timeout=self.leased_hold_ms(round(self._MOVEMENT_SAFETY_TIMEOUT * 1000))
                    / 1000,
                )
            except TimeoutError:
                pass  # Normal: completed full movement duration

    # Motor control methods
    async def move_head_up(self) -> None:
        """Move head up (separate pillow-top motor)."""
        await self._move_with_stop(SolaceCommands.MOTOR_HEAD_UP)

    async def move_head_down(self) -> None:
        """Move head down (separate pillow-top motor)."""
        await self._move_with_stop(SolaceCommands.MOTOR_HEAD_DOWN)

    async def move_head_stop(self) -> None:
        """Stop head motor."""
        await self.write_command(
            SolaceCommands.MOTOR_STOP,
            cancel_event=asyncio.Event(),
        )

    async def move_back_up(self) -> None:
        """Move back up."""
        await self._move_with_stop(SolaceCommands.MOTOR_BACK_UP)

    async def move_back_down(self) -> None:
        """Move back down."""
        await self._move_with_stop(SolaceCommands.MOTOR_BACK_DOWN)

    async def move_back_stop(self) -> None:
        """Stop back motor."""
        await self.move_head_stop()

    async def move_legs_up(self) -> None:
        """Move legs up."""
        await self._move_with_stop(SolaceCommands.MOTOR_LEGS_UP)

    async def move_legs_down(self) -> None:
        """Move legs down."""
        await self._move_with_stop(SolaceCommands.MOTOR_LEGS_DOWN)

    async def move_legs_stop(self) -> None:
        """Stop legs motor."""
        await self.move_head_stop()

    async def move_feet_up(self) -> None:
        """Move feet up (same as legs for Solace)."""
        await self.move_legs_up()

    async def move_feet_down(self) -> None:
        """Move feet down (same as legs for Solace)."""
        await self.move_legs_down()

    async def move_feet_stop(self) -> None:
        """Stop feet motor."""
        await self.move_head_stop()

    async def stop_all(self) -> None:
        """Stop all motors."""
        await self.write_command(
            SolaceCommands.MOTOR_STOP,
            cancel_event=asyncio.Event(),
        )

    async def _send_preset(self, command: bytes) -> None:
        """Send the accepted apps' single-write autonomous preset command."""
        await self.write_command(command, cancel_event=asyncio.Event())

    # Preset methods
    async def preset_flat(self) -> None:
        """Go to flat position (single-shot, bed moves autonomously)."""
        await self._send_preset(self.profile.flat)

    async def preset_memory(self, memory_num: int) -> None:
        """Go to memory preset (single-shot, bed moves autonomously)."""
        commands = {
            1: SolaceCommands.PRESET_MEMORY_1,
            2: SolaceCommands.PRESET_MEMORY_2,
        }
        if command := commands.get(memory_num):
            if self._motion_flex:
                self.validate_memory_recall(memory_num)
            await self._send_preset(command)
        else:
            _LOGGER.warning("Invalid memory preset number: %d (valid: 1-2)", memory_num)

    def validate_memory_recall(self, memory_num: int) -> None:
        super().validate_memory_recall(memory_num)
        if (
            self._motion_flex
            and self._coordinator.controller_state.get(preset_selected(f"memory_{memory_num}")) is False
        ):
            raise invalid("solace_memory_empty")

    async def program_memory(self, memory_num: int) -> None:
        """Program current position to memory."""
        if self._motion_flex:
            raise invalid("button_confirmation_required")
        if frames := _MEMORY_PROGRAM.get(memory_num):
            key = f"memory_{memory_num}"
            await self.write_command(frames[self._preset_is_selected(key)])
        else:
            _LOGGER.warning("Invalid memory program number: %d (valid: 1-2)", memory_num)

    async def prepare_memory_programming(self, memory_num: int) -> Callable[[], None]:
        return await self._prepare_motion_flex_preset(f"memory_{memory_num}")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        if self._motion_flex and (frames := _MEMORY_PROGRAM.get(memory_num)) is not None:
            await self._program_motion_flex_preset(f"memory_{memory_num}", frames)
        else:
            await super().program_memory_confirmed(memory_num)

    async def preset_zero_g(self) -> None:
        """Go to zero gravity position (single-shot, bed moves autonomously)."""
        command = (
            SolaceCommands.PRESET_ZERO_G_SELECTED
            if self._preset_is_selected("zero_g")
            else SolaceCommands.PRESET_ZERO_G
        )
        await self._send_preset(command)

    async def preset_anti_snore(self) -> None:
        """Go to anti-snore position (single-shot, bed moves autonomously)."""
        command = (
            SolaceCommands.PRESET_ANTI_SNORE_SELECTED
            if self._preset_is_selected("anti_snore")
            else SolaceCommands.PRESET_ANTI_SNORE
        )
        await self._send_preset(command)

    async def preset_tv(self) -> None:
        """Go to TV position (single-shot, bed moves autonomously)."""
        command = (
            SolaceCommands.PRESET_TV_SELECTED
            if self._preset_is_selected("tv")
            else SolaceCommands.PRESET_TV
        )
        await self._send_preset(command)

    async def preset_relaxing_bedtime(self) -> None:
        """Run the relaxing-bedtime preset through the selected profile."""
        frame = SolaceCommands.PRESET_RELAXING_BEDTIME
        if self._motion_flex:
            await self._write_motion_flex_audio(frame)
        else:
            await self._send_preset(frame)

    async def _write_motion_flex_audio(self, frame: bytes) -> None:
        if not self._motion_flex:
            raise invalid("solace_audio_unavailable")
        check_speaker = await self.async_prepare_solace_audio()
        client = self.client
        chars = self._motion_flex_characteristics(client)
        await self._write_gatt_with_retry(
            SOLACE_CHAR_UUID, frame, response=self._write_with_response,
            characteristic=chars[-1] if chars else None, expected_client=client,
            before_write=check_speaker,
        )

    async def _write_audio(self, frame: bytes) -> None:
        if self._motion_flex:
            await self._write_motion_flex_audio(frame)
        else:
            await self.write_command(frame, cancel_event=asyncio.Event())

    async def solace_music_toggle(self) -> None:
        """Send the MotionFlex short-press music action."""
        await self._write_audio(SolaceCommands.MUSIC_TOGGLE)

    async def solace_music_off(self) -> None:
        """Send the MotionFlex long-press/dialog-save music action."""
        await self._write_audio(SolaceCommands.MUSIC_OFF)

    async def solace_select_music(self, track: int) -> None:
        """Play one of the music panel's five tracks."""
        if not 1 <= track <= len(MUSIC_TRACKS):
            raise ValueError("Choose a track from 1 to 5")
        with self.sent_state(MUSIC_TRACK(str(track))):
            await self._write_audio(codec.summed(0x01, 0x13, bytes((track,))))

    async def solace_set_audio_volume(self, level: int) -> None:
        """Set the music volume to one of the app's levels, 1 to 5.

        The bed reports its volume only when asked, so the query follows the set.
        """
        if not 1 <= level <= AUDIO_VOLUME_MAX:
            raise ValueError("Choose a volume from 1 to 5")
        if not self._motion_flex and self.reports_no_audio:
            raise self.not_supported("music on a bed that reports no audio")
        await self._write_audio(codec.summed(0x01, 0x14, bytes((level,))))
        await self._write_audio(SolaceCommands.AUDIO_VOLUME_QUERY)

    async def _preview_alarm_sound(self, track: int) -> None:
        await self._write_motion_flex_audio(SolaceCommands.ALARM_MUSIC_PREVIEWS[track - 1])

    @property
    def supports_clock_sync(self) -> bool:
        return self._motion_flex

    async def sync_clock(self) -> None:
        if not self.supports_clock_sync:
            await super().sync_clock()
            return
        await self.write_command(build_solace_clock_command(dt_util.now()))

    @property
    def _alarm_massage_allowed(self) -> bool:
        name = self._coordinator.ble_device_name
        return not self._motion_flex or (accepts_motion_flex_name(name) and "QMS2" not in name.upper())

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if not self.supports_solace_alarm:
            return None
        return AlarmCapability(
            wake_actions=tuple(_ALARM_MODES),
            weekdays=True,
            massage=self._alarm_massage_allowed,
            sounds=self.solace_alarm_sound_options if self._motion_flex
            else ("alarm", *(s for s in self.solace_alarm_sound_options if s != "alarm")),
            writes_disabled_schedule=self._motion_flex,
            live_check=self._motion_flex,
        )

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        await self._check_motion_flex_alarm(alarm.massage, alarm.sound)

    async def _check_motion_flex_alarm(self, massage: bool, sound: str) -> None:
        if massage and not self._alarm_massage_allowed:
            raise invalid("solace_alarm_massage_hidden")
        if not self._alarm_massage_allowed:
            await self._wait_for_motion_flex_alarm_report("solace_alarm_needs_status")
        elif sound != "none":
            await self._wait_for_motion_flex_alarm_report("solace_alarm_sound_unavailable")
        if sound not in self.solace_alarm_sound_options:
            raise invalid("solace_alarm_sound_unavailable")

    async def _wait_for_motion_flex_alarm_report(self, error_key: str) -> None:
        token = self._notification_token
        if token is not None and not self._alarm_reported.is_set():
            try:
                async with asyncio.timeout(_ALARM_ACK_TIMEOUT):
                    await cancellable(self._alarm_reported.wait(), self._coordinator.cancel_command)
            except TimeoutError as err:
                raise invalid(error_key) from err
        if token is None or self._notification_token is not token or not self._alarm_reported.is_set():
            raise invalid(error_key)

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        # The app numbers Monday 1 through Sunday 7.
        await self.program_solace_alarm(
            enabled=alarm.enabled,
            hour=alarm.hour,
            minute=alarm.minute,
            weekdays=tuple(day + 1 for day in alarm.weekdays),
            mode=_ALARM_MODES[alarm.wake_action],
            massage=alarm.massage,
            sound=alarm.sound,
        )

    async def program_solace_alarm(
        self,
        *,
        enabled: bool,
        hour: int,
        minute: int,
        weekdays: Collection[int],
        mode: str,
        massage: bool,
        sound: str,
    ) -> None:
        """Program the MotionFlex alarm surface."""
        if self._motion_flex:
            await self._check_motion_flex_alarm(massage, sound)
            if not self._alarm_massage_allowed:
                assert self._reported_alarm_massage is not None
                massage = self._reported_alarm_massage
        frame = build_solace_alarm_command(
            enabled=enabled,
            hour=hour,
            minute=minute,
            weekdays=weekdays,
            mode=mode,
            massage=massage,
            sound=sound,
        )
        if self._motion_flex:
            await self._write_motion_flex_alarm(frame)
            return
        with command_frames_counted():
            await self.write_command(frame, cancel_event=asyncio.Event())
        self.forward_controller_state_updates(
            ALARM_ENABLED(enabled),
            ALARM_TIME(f"{hour:02d}:{minute:02d}"),
            ALARM_WEEKDAYS(",".join(str(day) for day in sorted(set(weekdays)))),
            ALARM_MODE(mode),
            ALARM_MASSAGE(massage),
            ALARM_SOUND(sound),
        )

    async def reapply_motion_flex_alarm(self) -> None:
        """Resave a schedule from this connection, including its retained wake mode."""
        alarm = self._reapplicable_alarm
        if not self._motion_flex or alarm is None:
            raise invalid("solace_alarm_needs_report")
        h, m, _, days, _, mode, massage, sound = alarm.schedule
        time = f"{h:02x}{m:02x}"
        if alarm.audio:
            sound = sound if 0x11 <= sound <= 0x15 else 0
        else:
            sound = int(sound == 1)
        days &= 0xFE
        await self._write_motion_flex_alarm(codec.alarm(
            switch=0x01 if alarm.enabled else 0xA1,
            hour=int(time[:2]), minute=int(time[2:]), weekday_mask=days, repeat=bool(days),
            mode=mode, massage=massage == 1, sound=sound,
        ))

    async def _write_motion_flex_alarm(self, frame: bytes) -> None:
        ack = asyncio.Event()
        token = self._notification_token
        revision = self._alarm_report_revision
        acknowledged = False

        def require_report() -> None:
            if (
                token is None or self._notification_token is not token
                or self._alarm_report_revision != revision
            ):
                raise invalid("solace_alarm_needs_status")

        def arm_ack() -> None:
            ack.clear()
            self._alarm_ack = ack
            self._reapplicable_alarm = None
            self.forward_controller_state_updates(
                *(StateUpdate(key, None) for key in (
                    ALARM_ENABLED, ALARM_TIME, ALARM_WEEKDAYS,
                    ALARM_MODE, ALARM_MASSAGE, ALARM_SOUND,
                )),
            )

        try:
            client = self.client
            chars = self._motion_flex_characteristics(client)
            with command_frames_counted():
                await self._write_gatt_with_retry(
                    SOLACE_CHAR_UUID, frame, response=self._write_with_response,
                    characteristic=chars[-1] if chars else None,
                    expected_client=client, before_write=require_report, on_submit=arm_ack,
                )
            if self._alarm_ack is None and not ack.is_set():
                return  # The shared writer skipped this frame.
            try:
                async with asyncio.timeout(_ALARM_ACK_TIMEOUT):
                    await cancellable(ack.wait(), self._coordinator.cancel_command)
            except TimeoutError as err:
                raise invalid("solace_alarm_no_ack") from err
            if self._alarm_ack is not ack:
                raise invalid("solace_alarm_needs_status")
            acknowledged = True
        finally:
            if self._alarm_ack is ack:
                self._alarm_ack = None
                if not acknowledged and self._alarm_report_revision == revision:
                    self._reported_alarm_massage = None
                    self._reported_speaker = None
                    self._alarm_reported = asyncio.Event()
                    self.forward_controller_state_updates(StateUpdate(AUDIO_AVAILABLE, None))

    def _preset_is_selected(self, key: str) -> bool:
        """Return the last state proven by a query response or command echo."""
        return bool(self._coordinator.controller_state.get(preset_selected(key), False))

    # Massage methods
    @property
    def supports_massage(self) -> bool:
        """Return whether the selected Home profile exposes massage."""
        return self.profile.massage

    @property
    def auto_enable_massage(self) -> bool:
        """Auto-enable massage only where the app proves it is always present."""
        return self.supports_massage

    @property
    def supports_massage_off_control(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_intensity_step_control(self) -> bool:
        # The overall +/- label was historical; 0x14/0x15 are wave controls.
        return False

    @property
    def supports_head_massage_intensity_step_control(self) -> bool:
        return self.supports_massage

    @property
    def supports_foot_massage_intensity_step_control(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_wave_frequency_control(self) -> bool:
        return self.supports_massage

    async def massage_wave_frequency_up(self) -> None:
        """Increase the Home profile's massage wave frequency."""
        await self.write_command(SolaceCommands.MASSAGE_FREQUENCY_UP)

    async def massage_wave_frequency_down(self) -> None:
        """Decrease the Home profile's massage wave frequency."""
        await self.write_command(SolaceCommands.MASSAGE_FREQUENCY_DOWN)

    async def massage_head_up(self) -> None:
        """Increase head massage intensity."""
        await self.write_command(SolaceCommands.MASSAGE_HEAD_UP)

    async def massage_head_down(self) -> None:
        """Decrease head massage intensity."""
        await self.write_command(SolaceCommands.MASSAGE_HEAD_DOWN)

    async def massage_foot_up(self) -> None:
        """Increase foot massage intensity."""
        await self.write_command(SolaceCommands.MASSAGE_FOOT_UP)

    async def massage_foot_down(self) -> None:
        """Decrease foot massage intensity."""
        await self.write_command(SolaceCommands.MASSAGE_FOOT_DOWN)

    async def massage_intensity_up(self) -> None:
        """Increase massage frequency."""
        await self.write_command(SolaceCommands.MASSAGE_FREQUENCY_UP)

    async def massage_intensity_down(self) -> None:
        """Decrease massage frequency."""
        await self.write_command(SolaceCommands.MASSAGE_FREQUENCY_DOWN)

    async def massage_off(self) -> None:
        """Stop all massage."""
        if self._motion_flex:
            await self.set_massage_timer(0)
            return
        await self.write_command(SolaceCommands.MASSAGE_STOP)

    # Hip motor support — not all Solace/QMS beds have a hip motor.
    # The smartbed-mqtt reference only exposes Back, Legs, Lift, Tilt.
    # Hip commands (0x0D/0x0E) exist in the protocol but are model-specific.

    async def move_hip_up(self) -> None:
        """Move hip motor up."""
        await self._move_with_stop(SolaceCommands.MOTOR_HIP_UP)

    async def move_hip_down(self) -> None:
        """Move hip motor down."""
        await self._move_with_stop(SolaceCommands.MOTOR_HIP_DOWN)

    async def move_hip_stop(self) -> None:
        """Stop hip motor."""
        await self.move_head_stop()

    async def move_lumbar_up(self) -> None:
        """Raise the lumbar axis used by Home K2 layouts."""
        await self._move_with_stop(SolaceCommands.MOTOR_HIP_UP)

    async def move_lumbar_down(self) -> None:
        """Lower the lumbar axis used by Home K2 layouts."""
        await self._move_with_stop(SolaceCommands.MOTOR_HIP_DOWN)

    async def move_lumbar_stop(self) -> None:
        """Stop the lumbar motor."""
        await self.move_head_stop()

    async def move_lift_up(self) -> None:
        """Raise the height axis on the hardware-confirmed S4-Y layout."""
        await self._move_with_stop(SolaceCommands.MOTOR_LIFT_UP)

    async def move_lift_down(self) -> None:
        """Lower the height axis on the hardware-confirmed S4-Y layout."""
        await self._move_with_stop(SolaceCommands.MOTOR_LIFT_DOWN)

    async def move_lift_stop(self) -> None:
        """Stop the height axis."""
        await self.move_head_stop()

    async def move_tilt_up(self) -> None:
        """Raise the tilt axis on the hardware-confirmed S4-Y layout."""
        await self._move_with_stop(SolaceCommands.MOTOR_TILT_UP)

    async def move_tilt_down(self) -> None:
        """Lower the tilt axis on the hardware-confirmed S4-Y layout."""
        await self._move_with_stop(SolaceCommands.MOTOR_TILT_DOWN)

    async def move_tilt_stop(self) -> None:
        """Stop the tilt axis."""
        await self.move_head_stop()

    # Light control
    @property
    def supports_lights(self) -> bool:
        """Return whether the route proves direct brightness control."""
        return self.profile.light_levels

    async def lights_on(self) -> None:
        """Turn lights on (set to max brightness)."""
        await self.write_command(SolaceCommands.LIGHT_LEVELS[10])
        self.forward_controller_state_update(LIGHT_LEVEL, 10)

    async def lights_off(self) -> None:
        """Turn lights off."""
        await self._write_light_level(0)

    @property
    def supports_light_level_control(self) -> bool:
        """Return whether the route proves levels 0 through 10."""
        return self.profile.light_levels

    @property
    def light_level_max(self) -> int:
        """Return maximum light level (10)."""
        return 10

    async def set_light_level(self, level: int) -> None:
        """Set light level (0-10)."""
        if 0 <= level <= 10:
            await self._write_light_level(level)
        else:
            _LOGGER.warning("Invalid light level: %d (valid: 0-10)", level)

    async def _write_light_level(self, level: int) -> None:
        updates = [LIGHT_LEVEL(level)]
        if self._motion_flex and level == 0:
            updates.extend(self._light_timer_off())
        with self.sent_state(*updates):
            await self.write_command(SolaceCommands.LIGHT_LEVELS[level])

    def _light_timer_off(self) -> tuple[StateUpdate, ...]:
        if self._coordinator.controller_state.get(_LIGHT_TIMER_DEADLINE) is not None:
            return LIGHT_TIMER_OPTION("Off"), _LIGHT_TIMER_DEADLINE(None)
        return (LIGHT_TIMER_OPTION("Off"),)

    # Light timer control
    @property
    def supports_light_timer(self) -> bool:
        """Return whether the accepted profile exposes the timer frames."""
        return self.profile.light_timer

    @property
    def light_timer_options(self) -> list[str]:
        """Return available light timer options."""
        options = ["10 min", "8 hours", "10 hours"]
        if self.profile.light_levels:
            return ["Off", *options]
        return options

    async def set_light_timer(self, timer_option: str) -> None:
        """Set light timer.

        Args:
            timer_option: One of "Off", "10 min", "8 hours", "10 hours"
        """
        commands = {
            "Off": SolaceCommands.LIGHT_LEVELS[0],  # Turn off light
            "10 min": SolaceCommands.LIGHT_TIMER_10_MIN,
            "8 hours": SolaceCommands.LIGHT_TIMER_8_HOURS,
            "10 hours": SolaceCommands.LIGHT_TIMER_10_HOURS,
        }
        if self._motion_flex and timer_option == "Off":
            await self.lights_off()
        elif cmd := commands.get(timer_option):
            if self._motion_flex:
                current = self._coordinator.controller_state.get(LIGHT_TIMER_OPTION)
                if timer_option == current and self._timer_is_running(_LIGHT_TIMER_DEADLINE):
                    timer_option = "Off"
                await self._set_timer(
                    cmd, _LIGHT_TIMER_DEADLINE, _LIGHT_TIMER_SECONDS.get(timer_option, 0),
                    LIGHT_TIMER_OPTION(timer_option),
                )
            else:
                await self.write_command(cmd)
        else:
            _LOGGER.warning("Invalid light timer option: %s", timer_option)

    # Movement loops, on the motor page of the HomeKobo app ("FULL CYCLE", "HEAD CYCLE")
    @property
    def supports_circulation_massage(self) -> bool:
        """Expose the full body, head and leg cycles where the app offers them."""
        return self.profile.circulation

    @property
    def supports_hip_circulation_massage(self) -> bool:
        """The fourth cycle zone is the hip on layouts with a hip axis (K1)."""
        return self.profile.circulation and "hip" in self.profile.axes

    @property
    def supports_lumbar_circulation_massage(self) -> bool:
        """The fourth cycle zone is the lumbar on layouts with a lumbar axis (K2)."""
        return self.profile.circulation and "lumbar" in self.profile.axes

    async def massage_circulation_full_body(self) -> None:
        """Raise and lower the whole bed until Stop."""
        await self.write_command(SolaceCommands.MASSAGE_CIRCULATION_FULL_BODY)

    async def massage_circulation_head(self) -> None:
        """Raise and lower the head until Stop."""
        await self.write_command(SolaceCommands.MASSAGE_CIRCULATION_HEAD)

    async def massage_circulation_leg(self) -> None:
        """Raise and lower the legs until Stop."""
        await self.write_command(SolaceCommands.MASSAGE_CIRCULATION_LEG)

    async def massage_circulation_hip(self) -> None:
        """Raise and lower the hips until Stop."""
        await self.write_command(SolaceCommands.MASSAGE_CIRCULATION_HIP)

    async def massage_circulation_lumbar(self) -> None:
        """Raise and lower the lumbar until Stop; K2 sends K1's hip cycle frame."""
        await self.write_command(SolaceCommands.MASSAGE_CIRCULATION_HIP)

    # Massage timer support
    @property
    def supports_massage_timer(self) -> bool:
        """Return whether the selected Home profile exposes massage timers."""
        return self.supports_massage

    @property
    def massage_timer_options(self) -> list[int]:
        """Return available timer durations in minutes."""
        return [10, 20, 30]

    def _timer_is_running(self, deadline: StateKey[float | None]) -> bool:
        end = self._coordinator.controller_state.get(deadline)
        return end is not None and end > asyncio.get_running_loop().time()

    async def _set_timer(
        self, frame: bytes, deadline: StateKey[float | None], seconds: int, *updates: StateUpdate,
    ) -> None:
        def record(result: Delivery) -> None:
            if result is Delivery.SENT:
                end = asyncio.get_running_loop().time() + seconds if seconds else None
                self.forward_controller_state_updates(*updates, deadline(end))
                if end is not None:
                    self._schedule_timer_expiry(deadline, end)

        with delivered(record):
            await self.write_command(frame)

    def _schedule_timer_expiry(self, deadline: StateKey[float | None], end: float) -> None:
        """Expire the last commanded timer across BLE disconnects, without a write."""
        coordinator = self._coordinator

        async def expire() -> None:
            task = asyncio.current_task()
            assert task is not None

            def cancel_superseded(state: ControllerState) -> None:
                if state.get(deadline) != end:
                    task.cancel()

            if coordinator.controller_state.get(deadline) != end:
                return
            unregister = coordinator.register_controller_state_callback(cancel_superseded)
            try:
                await asyncio.sleep(max(0, end - asyncio.get_running_loop().time()))
            finally:
                unregister()
            if coordinator.controller_state.get(deadline) == end:
                coordinator.handle_controller_state_updates(_TIMER_EXPIRY[deadline], deadline(None))

        copy_context_without_command().run(
            coordinator.entry.async_create_background_task,
            coordinator.hass, expire(), "Expire MotionFlex timer", eager_start=False,
        )

    async def set_massage_timer(self, minutes: int) -> None:
        """Set massage auto-off timer (0=off, 10/20/30 minutes)."""
        commands = {
            0: SolaceCommands.MASSAGE_STOP,
            10: SolaceCommands.MASSAGE_TIMER_10_MIN,
            20: SolaceCommands.MASSAGE_TIMER_20_MIN,
            30: SolaceCommands.MASSAGE_TIMER_30_MIN,
        }
        if (
            self._motion_flex and minutes == self._coordinator.controller_state.get(MASSAGE_TIMER_MINUTES)
            and self._timer_is_running(_MASSAGE_TIMER_DEADLINE)
        ):
            minutes = 0
        if (cmd := commands.get(minutes)) and self._motion_flex:
            updates = [MASSAGE_TIMER_MINUTES(minutes)]
            if minutes == 0:
                updates.extend(key(0) for key in _MASSAGE_KEYS)
            await self._set_timer(cmd, _MASSAGE_TIMER_DEADLINE, minutes * 60, *updates)
        elif cmd:
            await self.write_command(cmd)
        else:
            _LOGGER.warning("Invalid massage timer: %d min (valid: 0, 10, 20, 30)", minutes)


async def build_controller(ctx: BuildContext) -> BedController:
    """Build the Solace controller, or Woosa's for its app profile."""
    if ctx.variant == "flexirest":
        await ctx.preload("solace.flexirest")
        from .flexirest import FlexirestController

        return FlexirestController(
            ctx.coordinator, capability_snapshot=ctx.stored_capabilities("solace")
        )
    if ctx.variant == SOLACE_VARIANT_SLEEP_SOPHIE:
        await ctx.preload("solace.sleep_sophie")
        from .sleep_sophie import SleepSophieController

        return SleepSophieController(ctx.coordinator)
    if ctx.variant == "sophie":
        await ctx.preload("solace.sophie")
        from .sophie import SophieController

        return SophieController(ctx.coordinator)
    if ctx.variant == SOLACE_VARIANT_WOOSA:
        await ctx.preload("woosa")
        from ..woosa import WoosaController

        return WoosaController(ctx.coordinator)
    return SolaceController(
        ctx.coordinator, homekobo=ctx.variant == SOLACE_VARIANT_HOMEKOBO,
        motion_flex=ctx.variant == SOLACE_VARIANT_MOTION_FLEX,
    )
