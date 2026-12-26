"""AI Bed and MPE Smart Bedding routes with captured-link writes and release."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from functools import partial
from time import monotonic
from typing import TYPE_CHECKING, Any, Final

from bleak.exc import BleakError
from homeassistant.const import EntityCategory
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...card import (
    CARD_AUDIO,
    CARD_AUDIO_VOLUME,
    CARD_CLIMATE,
    CARD_MASSAGE,
    CARD_PRESET_SAVE,
    CARD_PRESETS,
    CARD_UTILITY,
    CardPlacement,
    CardRole,
    CardSection,
)
from ...codec import ai_bed as codec
from ...codec import richmat
from ...command_scheduler import (
    admit_frame,
    current_command_context,
    note_frame_skipped,
    note_frame_written,
)
from ...const import BED_TYPE_MPE_V2, CONF_BLE_DEVICE_NAME, CONF_HAS_LIGHT, CONF_HAS_MASSAGE
from ...controller_state import StateKey, StateUpdate
from ...errors import BedNotConnectedError, failed, invalid
from ...execution import ExecutionCapabilities
from ...profiles.ai_bed import (
    ADAPTIVE_MODELS,
    AUDIO_COMMANDS,
    PROFILES,
    SLEEP_AID_RESET_VOLUME,
    V2_DEDICATED_MODELS,
    V2_SELECTORS,
    V2_SHARED_MODELS,
    VOICE_VOLUME_RANGE,
    Profile,
    esp_name,
)
from ...profiles.mpe_v2 import COMFORT_COMMANDS, COMFORT_MODELS, SETTINGS_MODELS
from ...profiles.mpe_v2 import MODEL_PROFILES as MPE_MODEL_PROFILES
from ...profiles.richmat_stop import StopKeys, stop_keys
from ...state_keys import MASSAGE_TIMER_MINUTES, UNDER_BED_LIGHTS_ON
from ..base import BedController, require_controller
from ..builder import BuildContext
from ..cancellation import settled
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMediaPlayerSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerSwitchSpec,
)
from ..lifecycle import ControllerSession
from ..richmat_stop import RichmatStop, ends_position
from .mpe_v2 import select_receiver
from .qc import Runner, Verdict
from .requests import Request

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator

HEAT = StateKey[int | None]("ai_bed_heat")
LEFT = StateKey[int | None]("ai_bed_waist_left")
RIGHT = StateKey[int | None]("ai_bed_waist_right")
RAW = StateKey[str | None]("ai_bed_raw_state")
AUTH = StateKey[int | None]("ai_bed_auth")
CAPS = StateKey[int | None]("ai_bed_capabilities")
FIRMWARE = StateKey[str | None]("ai_bed_firmware")
TARGET = StateKey[str | None]("ai_bed_build_target")
CLOCK_ACK = StateKey[str | None]("ai_bed_clock_ack")
MASSAGE_MODE = StateKey[str | None]("ai_bed_massage_mode")
MASSAGE_HEAD = StateKey[bool | None]("ai_bed_massage_head")
MASSAGE_FOOT = StateKey[bool | None]("ai_bed_massage_foot")
MASSAGE_BOTH = StateKey[bool | None]("ai_bed_massage_both")
MUSIC_PLAYING = StateKey[bool | None]("ai_bed_music_playing")
MUSIC_TRACK = StateKey[str | None]("ai_bed_music_track")
MUSIC_REPEAT = StateKey[str | None]("ai_bed_music_repeat")
MUSIC_VOLUME = StateKey[int | None]("ai_bed_music_volume")
MUSIC_AUTO_STOP = StateKey[bool | None]("ai_bed_music_auto_stop")
VOICE_VOLUME = StateKey[int | None]("ai_bed_voice_volume")
BONE_LEFT = StateKey[bool | None]("ai_bed_bone_conduction_left")
BONE_RIGHT = StateKey[bool | None]("ai_bed_bone_conduction_right")
BONE_SIDES = {"left": BONE_LEFT, "right": BONE_RIGHT}
# Bed facts that outlive a connection and its controller, so disconnect keeps them.
MUSIC_TOTAL = StateKey[int | None]("ai_bed_music_total")
BONE_CAPABLE = StateKey[bool | None]("ai_bed_bone_conduction_capable")
BONE_PLUGGED = StateKey[bool | None]("ai_bed_bone_conduction_plugged")
MUSIC_REPEATS = {"one": "music_repeat_one", "all": "music_repeat_all"}
# How long a voice volume read waits for the bed's reply.
_VOICE_REPLY_SECONDS: Final = 2.0


def _massage_switch_states(
    head: bool | None, foot: bool | None,
) -> tuple[StateUpdate, StateUpdate, StateUpdate]:
    both = False if head is False or foot is False else True if head and foot else None
    return MASSAGE_HEAD(head), MASSAGE_FOOT(foot), MASSAGE_BOTH(both)


@dataclass(eq=False, slots=True)
class Link:
    client: BleakClient
    write: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic
    dead: asyncio.Event = field(default_factory=asyncio.Event)
    chunks: dict[int, str] = field(default_factory=dict)
    chunk_count: int | None = None
    target_complete: bool = False
    pairing_sent: bool = False
    clock_pending: bool = False
    revision: int = 0
    strengths: dict[int, tuple[int, int]] = field(default_factory=dict)
    strength_reply: asyncio.Event = field(default_factory=asyncio.Event)
    schedule_reply: asyncio.Event = field(default_factory=asyncio.Event)
    schedules: dict[str, int] | None = None
    clock_done: asyncio.Event = field(default_factory=asyncio.Event)
    qc: Runner | None = None
    caps: int | None = None
    caps_reply: asyncio.Event = field(default_factory=asyncio.Event)
    # Plugged, then the raw left and right values the app sends back unchanged.
    bone: tuple[bool, int, int] | None = None
    bone_reply: asyncio.Event = field(default_factory=asyncio.Event)
    voice: int | None = None
    voice_reply: asyncio.Event = field(default_factory=asyncio.Event)


async def pause(seconds: float, *events: asyncio.Event) -> bool:
    if any(event.is_set() for event in events):
        return True
    tasks = [asyncio.create_task(event.wait()) for event in events]
    try:
        done, _ = await asyncio.wait(tasks, timeout=seconds, return_when=asyncio.FIRST_COMPLETED)
        return bool(done)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def press(controller: BedController, action: str) -> None:
    await require_controller(controller, AiBedController).action(action)


async def set_level(controller: BedController, value: float, *, name: str) -> None:
    await require_controller(controller, AiBedController).set_level(name, int(value))


async def set_massage(controller: BedController, on: bool, *, zone: str) -> None:
    await require_controller(controller, AiBedController).set_massage(zone, on)


async def press_audio(controller: BedController, *, key: str) -> None:
    await require_controller(controller, AiBedController).audio(key)


async def set_music(controller: BedController, on: bool, *, playing: bool) -> None:
    bed = require_controller(controller, AiBedController)
    if playing:
        await bed.audio("music_play" if on else "music_stop", MUSIC_PLAYING(on))
    else:
        await bed.audio(f"music_auto_stop_{'on' if on else 'off'}", MUSIC_AUTO_STOP(on))


async def press_speaker(controller: BedController, *, key: str) -> None:
    await require_controller(controller, AiBedController).speaker(
        codec.frame(*AUDIO_COMMANDS[key]), skip=key in ("music_previous", "music_next")
    )


async def select_music_repeat(controller: BedController, option: str) -> None:
    if option not in MUSIC_REPEATS:
        raise ValueError("Select a supported repeat mode")
    await require_controller(controller, AiBedController).audio(
        MUSIC_REPEATS[option], MUSIC_REPEAT(option)
    )


async def select_music_track(controller: BedController, option: str) -> None:
    await require_controller(controller, AiBedController).play_track(int(option))


async def set_music_volume(controller: BedController, value: float) -> None:
    await require_controller(controller, AiBedController).set_music_volume(int(value))


async def set_speaker_volume(controller: BedController, level: int) -> None:
    await require_controller(controller, AiBedController).speaker(codec.music_volume(level))


async def set_voice_volume(controller: BedController, value: float) -> None:
    await require_controller(controller, AiBedController).set_voice_volume(int(value))


async def set_bone_conduction(controller: BedController, on: bool, *, side: str) -> None:
    await require_controller(controller, AiBedController).set_bone_conduction(side, on)


def bone_conduction_available(controller: BedController) -> bool:
    # Settings shows the switches once the bed reports capability bit 2 and a
    # plugged speaker: on a live link its own replies, offline the last ones.
    bed = require_controller(controller, AiBedController)
    if (link := bed._link) is not None and bed._current(link):
        return link.bone is not None and link.bone[0] and bool((link.caps or 0) & 4)
    state = bed._coordinator.controller_state
    return state.get(BONE_CAPABLE) is True and state.get(BONE_PLUGGED) is True


def track_count(total: int | None) -> int:
    """The music page lists 10 or 12 tracks when reported, otherwise six."""
    return total if total in (10, 12) else 6


async def select_massage_mode(controller: BedController, option: str) -> None:
    bed = require_controller(controller, AiBedController)
    link = bed._live()
    if option not in ("1", "2", "3"):
        raise ValueError("Select a supported massage mode")
    with bed.sent_state(MASSAGE_MODE(option), is_current=lambda: bed._current(link)):
        await bed.action(f"massage_mode_{option}")


class AiBedController(RichmatStop):
    def __init__(
        self, coordinator: AdjustableBedCoordinator, route: str | Profile, name: str = "",
        *, live_name: str | None = None,
    ) -> None:
        super().__init__(coordinator)
        self.profile = PROFILES[route] if isinstance(route, str) else route
        self.name = name
        self._live_name = live_name
        self._link: Link | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._alarm_check: tuple[Link, int, AlarmRequest] | None = None
        self._active_motion: Link | None = None
        self._pump_cache: dict[str, int] = {}

    @property
    def control_characteristic_uuid(self) -> str:
        return self.profile.write

    @property
    def supports_motor_control(self) -> bool:
        # App-labelled controls avoid assigning unknown physical axes or units.
        return False

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def supports_memory_presets(self) -> bool:
        return False

    @property
    def supports_stop_all(self) -> bool:
        return True

    @property
    def execution(self) -> ExecutionCapabilities:
        return self.profile.execution

    @property
    def held_control_options(self) -> tuple[str, ...]:
        controls = self.execution.hold_controls or frozenset()
        return tuple(key for key in self.profile.actions if key in controls)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        held = self.held_control_options
        specs = [
            ControllerButtonSpec(
                f"ai_bed_{key}",
                action.label,
                partial(press, action=key),
                translation_key=f"ai_bed_{key}",
                hold=ControllerHoldSpec(key) if key in held else None,
                requires_confirmation=action.save,
                card=CARD_UTILITY
                if action.motion
                else CARD_PRESET_SAVE
                if action.save
                else CARD_PRESETS,
            )
            for key, action in self.profile.actions.items()
        ]
        if self.profile.key == "305":
            for key in FIXED_LABELS:
                if key.startswith(("lamp_", "massage_")):
                    continue
                if key.startswith("qc_") and not (esp_name(self.name) and "M3" in self.name):
                    continue
                specs.append(_fixed_button(key))
        elif self._has_sleep_aid:
            specs.append(_fixed_button("sleep_aid_reset"))
        # Without the Speaker the music page keeps its blind track keys.
        audio = MUSIC_BUTTONS if self.profile.music_page and not self._has_speaker else ()
        specs.extend(
            ControllerButtonSpec(
                f"ai_bed_{key}",
                key.replace("_", " ").capitalize(),
                partial(press_audio, key=key),
                translation_key=f"ai_bed_{key}",
                card=_AUDIO_CARDS.get(key, CARD_UTILITY),
            )
            for key in audio
        )
        return tuple(specs)

    @property
    def controller_media_player_specs(self) -> tuple[ControllerMediaPlayerSpec, ...]:
        """The music page's speaker, showing only the bed's ``BB .. 23 04`` reply."""
        if not self._has_speaker:
            return ()
        return (
            ControllerMediaPlayerSpec(
                "speaker",
                playing_key=MUSIC_PLAYING,
                volume_key=MUSIC_VOLUME,
                volume_min=0,
                volume_max=31,
                play_fn=partial(press_speaker, key="music_play"),
                # The page has no pause: its stop key ends playback.
                pause_fn=partial(press_speaker, key="music_stop"),
                next_fn=partial(press_speaker, key="music_next"),
                previous_fn=partial(press_speaker, key="music_previous"),
                set_volume_fn=set_speaker_volume,
            ),
        )

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        audio = (
            ControllerNumberSpec(
                "ai_bed_music_volume", "ai_bed_music_volume", MUSIC_VOLUME, 0, 31, 1,
                set_music_volume, assumed_state=True, card=CARD_AUDIO_VOLUME,
            ),
        ) if self.profile.music_page and not self._has_speaker else ()
        if self._has_settings:
            # The voice prompts' setting, not the speaker: it shows what the bed reports.
            audio += (
                ControllerNumberSpec(
                    "ai_bed_voice_volume", "ai_bed_voice_volume", VOICE_VOLUME,
                    *VOICE_VOLUME_RANGE, 1, set_voice_volume,
                    card=CARD_UTILITY, entity_category=EntityCategory.CONFIG,
                ),
            )
        if self.profile.key != "305":
            return audio
        return audio + tuple(
            ControllerNumberSpec(
                f"ai_bed_{key}",
                f"ai_bed_{key}",
                state,
                low,
                high,
                step,
                partial(set_level, name=key),
                card=CARD_CLIMATE if key == "heat" else CARD_UTILITY,
            )
            for key, state, low, high, step in (
                ("heat", HEAT, 0, 4, 1),
                ("waist_left", LEFT, 5, 100, 5),
                ("waist_right", RIGHT, 5, 100, 5),
            )
        )

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        state = self._coordinator.controller_state
        return {str(key): state.get(key) for key in (RAW, AUTH, CAPS, FIRMWARE, TARGET, CLOCK_ACK)}

    @property
    def supports_discrete_light_control(self) -> bool:
        return self.supports_lights

    @property
    def supports_lights(self) -> bool:
        return self.profile.key == "305"

    @property
    def light_state_is_assumed(self) -> bool:
        return True

    async def lights_on(self) -> None:
        await self.action("lamp_on")

    async def lights_off(self) -> None:
        await self.action("lamp_off")

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        specs = [
            ControllerSwitchSpec(
                f"ai_bed_massage_{zone}",
                f"ai_bed_massage_{zone}",
                partial(set_massage, zone=zone),
                state_key=key,
                assumed_state=True,
                card=CARD_MASSAGE,
            )
            for zone, key in (
                ("head", MASSAGE_HEAD),
                ("foot", MASSAGE_FOOT),
                ("both", MASSAGE_BOTH),
            )
            if self.supports_massage and (zone != "both" or self.profile.key == "305")
        ]
        if self.profile.music_page:
            if not self._has_speaker:
                specs.append(ControllerSwitchSpec(
                    "ai_bed_music", "ai_bed_music", partial(set_music, playing=True),
                    state_key=MUSIC_PLAYING, assumed_state=True, card=CARD_AUDIO,
                ))
            # Only names without M1-M3 show the music screen's stop switch.
            if not self._m_name:
                specs.append(ControllerSwitchSpec(
                    "ai_bed_music_auto_stop", "ai_bed_music_auto_stop",
                    partial(set_music, playing=False), state_key=MUSIC_AUTO_STOP,
                    assumed_state=True, card=CARD_AUDIO,
                ))
        if self._has_bone_conduction:
            specs.extend(
                ControllerSwitchSpec(
                    f"ai_bed_bone_conduction_{side}", f"ai_bed_bone_conduction_{side}",
                    partial(set_bone_conduction, side=side), state_key=key,
                    available_fn=bone_conduction_available,
                )
                for side, key in BONE_SIDES.items()
            )
        return tuple(specs)

    async def set_massage(self, zone: str, on: bool) -> None:
        if zone not in ("head", "foot", "both"):
            raise ValueError("Select a supported massage zone")
        link = self._live()
        state = self._coordinator.controller_state
        head = on if zone in ("head", "both") else state.get(MASSAGE_HEAD)
        foot = on if zone in ("foot", "both") else state.get(MASSAGE_FOOT)
        with self.sent_state(
            *_massage_switch_states(head, foot),
            is_current=lambda: self._current(link),
        ):
            await self.action(f"massage_{zone}_{'on' if on else 'off'}")

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        specs = [
            ControllerSelectSpec(
                "ai_bed_massage_mode",
                "ai_bed_massage_mode",
                MASSAGE_MODE,
                ("1", "2", "3"),
                select_massage_mode,
                card=CARD_MASSAGE,
            ),
        ] if self.supports_massage else []
        if self.profile.music_page:
            specs += [
                ControllerSelectSpec(
                    "ai_bed_music_track", "ai_bed_music_track", MUSIC_TRACK,
                    tuple(str(track) for track in range(1, self.music_track_count + 1)),
                    select_music_track, card=CARD_AUDIO,
                ),
                ControllerSelectSpec(
                    "ai_bed_music_repeat", "ai_bed_music_repeat", MUSIC_REPEAT,
                    tuple(MUSIC_REPEATS), select_music_repeat, card=CARD_AUDIO,
                ),
            ]
        return tuple(specs)

    @property
    def music_track_count(self) -> int:
        return track_count(self._music_total)

    @property
    def _music_total(self) -> int | None:
        return self._coordinator.controller_state.get(MUSIC_TOTAL)

    @property
    def _m_name(self) -> bool:
        return any(value in self.name for value in ("M1", "M2", "M3"))

    @property
    def _name_309(self) -> bool:
        return any(value in self.name for value in ("MpeV3B-9", "MpeV3L-9"))

    @property
    def _has_settings(self) -> bool:
        """Settings is a 305-screen tab; the shared V2 page has it for M1-M3 names."""
        page = self.profile.music_page
        return page == "305" or page == "shared_v2" and self._m_name

    @property
    def _has_bone_conduction(self) -> bool:
        # ESP32 receivers answer the bone conduction query that Settings sends.
        return self._has_settings and esp_name(self.name)

    @property
    def _has_sleep_aid(self) -> bool:
        # Settings lists Sleep Aid for 309 and M1-M3 names. The AI Bed 305
        # route accepted it for every name before that gate was traced.
        return self.profile.key == "305" or self._has_settings and (
            self._name_309 or self._m_name
        )

    @property
    def _music_query(self) -> bytes | None:
        """The query the app sends this name's bed for its music reply, if any."""
        if not self.profile.music_page:
            return None
        if self._name_309:
            return codec.query((4,))  # opening the music page
        if self._m_name:
            return codec.query((2, 4, 7))  # opening Settings
        return None

    @property
    def _has_speaker(self) -> bool:
        # The Speaker shows only what the bed reports, so it needs a bed that is asked.
        return self._music_query is not None

    async def speaker(self, packet: bytes, *, skip: bool = False) -> None:
        """A Speaker command, then the music query: the Speaker shows only the bed's reply."""
        if (query := self._music_query) is None:
            raise ValueError("This control is not supported by the selected AI Bed route")
        link = self._live()
        cancel = self._coordinator.cancel_command
        if skip:
            # The bed picks the track: unknown until it reports one, which may
            # arrive while the key is still being written.
            self.forward_controller_state_updates(MUSIC_TRACK(None))
        if await self._send(link, packet, cancel):
            await self._send(link, query, cancel, reliable=True)

    async def audio(self, key: str, *states: StateUpdate) -> None:
        if not self.profile.music_page:
            raise ValueError("This control is not supported by the selected AI Bed route")
        if key in ("music_previous", "music_next"):
            states = (*states, MUSIC_TRACK(None))  # the bed picks the track
        await self._audio_frame(codec.frame(*AUDIO_COMMANDS[key]), *states)

    async def play_track(self, track: int) -> None:
        if not self.profile.music_page or not 1 <= track <= self.music_track_count:
            raise ValueError("Select a track from this bed's list")
        await self._audio_frame(codec.music_track(track), MUSIC_TRACK(str(track)))

    async def set_music_volume(self, volume: int) -> None:
        if not self.profile.music_page:
            raise ValueError("This control is not supported by the selected AI Bed route")
        await self._audio_frame(codec.music_volume(volume), MUSIC_VOLUME(volume))

    async def set_voice_volume(self, volume: int) -> None:
        """Step the voice prompt volume to ``volume`` with Settings' minus and plus keys.

        The bed takes no absolute volume, so each key waits for the volume the
        bed then reports, and stepping stops once a key does not move it
        towards ``volume``.
        """
        low, high = VOICE_VOLUME_RANGE
        if not self._has_settings or not low <= volume <= high:
            raise ValueError("Voice prompt volume is unavailable for this AI Bed route")
        link = self._live()
        cancel = self._coordinator.cancel_command
        current = await self._voice_volume(link)
        while current != volume:
            if current is None:
                if self._current(link) and not cancel.is_set():
                    raise failed("ai_bed_voice_volume")
                return
            up = volume > current
            key = "voice_volume_up" if up else "voice_volume_down"
            if not await self._send(link, codec.frame(*AUDIO_COMMANDS[key]), cancel):
                return
            reported = await self._voice_volume(link, current)
            if reported is not None and not (
                current < reported <= volume if up else volume <= reported < current
            ):
                return  # At its end, or past it: the number shows what the bed reports.
            current = reported

    async def _voice_volume(self, link: Link, previous: int | None = None) -> int | None:
        """Ask for Settings' state and wait for a voice volume other than ``previous``.

        A reply still on its way from an earlier query repeats ``previous``, so
        it does not end the wait. After ``_VOICE_REPLY_SECONDS`` this returns
        the last volume the bed reported, or None without one.
        """
        cancel = self._coordinator.cancel_command
        link.voice = None
        link.voice_reply.clear()
        await self._query_settings(link, cancel)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + _VOICE_REPLY_SECONDS
        while (
            self._current(link)
            and not cancel.is_set()
            and (remaining := deadline - loop.time()) > 0
            and (link.voice is None or link.voice == previous)
        ):
            link.voice_reply.clear()
            await pause(remaining, link.dead, cancel, link.voice_reply)
        if not self._current(link) or cancel.is_set():
            return None
        return link.voice

    async def _query_settings(self, link: Link, cancel: asyncio.Event) -> None:
        """Send the route's Settings query, as opening Settings does."""
        if self._has_v2_settings:
            if await self._send(link, codec.query((2, 4, 7)), cancel, reliable=True):
                await self._send(link, codec.frame(0x22), cancel, reliable=True)
            return
        packages = (2, 4, 5, 7) if self._name_309 else (2, 4, 7) if self._m_name else ()
        await self._send(
            link, codec.query(packages) if packages else codec.frame(0x22), cancel, reliable=True
        )

    async def _ask(self, link: Link, query: bytes, reply: asyncio.Event) -> bool:
        """Query and wait up to 2 s for the reply; False once the command ends."""
        cancel = self._coordinator.cancel_command
        reply.clear()
        if not await self._send(link, query, cancel, reliable=True):
            return False
        await pause(2, link.dead, cancel, reply)
        return self._current(link) and not cancel.is_set()

    async def _audio_frame(self, packet: bytes, *states: StateUpdate) -> None:
        link = self._live()
        with self.sent_state(*states, is_current=lambda: self._current(link)):
            await self._send(link, packet, self._coordinator.cancel_command)

    async def set_bone_conduction(self, side: str, on: bool) -> None:
        if side not in BONE_SIDES or not self._has_bone_conduction:
            raise ValueError("Bone conduction is unavailable for this AI Bed route")
        link = self._live()
        cancel = self._coordinator.cancel_command
        # Settings shows the switches only once this link reports a plugged
        # speaker and capability bit 2.
        if link.bone is None and not await self._ask(link, codec.BONE_CONDUCTION_QUERY, link.bone_reply):
            return
        if link.bone is not None and link.bone[0] and link.caps is None:
            if not await self._ask(link, codec.frame(0xA3), link.caps_reply):
                return
        if link.bone is None or not link.bone[0] or link.caps is None or not link.caps & 4:
            raise invalid("ai_bed_bone_conduction")
        _, left, right = link.bone
        if side == "left":
            left = int(on)
        else:
            right = int(on)
        with self.sent_state(
            BONE_LEFT(left == 1), BONE_RIGHT(right == 1), is_current=lambda: self._current(link)
        ):
            if await self._send(link, codec.bone_conduction(left, right), cancel):
                link.bone = (True, left, right)

    @property
    def supports_massage(self) -> bool:
        return self.profile.key == "305"

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_timer(self) -> bool:
        return self.supports_massage

    @property
    def massage_timer_is_assumed(self) -> bool:
        return True

    @property
    def massage_timer_options(self) -> list[int]:
        return [10, 20, 30] if self.supports_massage else []

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False

    async def set_massage_timer(self, minutes: int) -> None:
        if minutes not in self.massage_timer_options:
            raise ValueError("Select a supported massage timer")
        link = self._live()
        with self.sent_state(
            MASSAGE_TIMER_MINUTES(minutes), is_current=lambda: self._current(link)
        ):
            await self._send(
                link,
                codec.frame(*FIXED[f"massage_timer_{minutes}"]),
                self._coordinator.cancel_command,
            )

    def _live(self) -> Link:
        link = self._link
        if link is None or not self._current(link):
            raise BleakError("AI Bed connection changed")
        return link

    def _current(self, link: Link) -> bool:
        return (
            self._link is link
            and self.client is link.client
            and link.client.is_connected
            and not link.dead.is_set()
        )

    def _spawn(self, operation: Coroutine[Any, Any, None]) -> None:
        task = self._coordinator.hass.async_create_background_task(operation, "AI Bed session")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _send(
        self,
        link: Link,
        packet: bytes | Callable[[], bytes],
        cancel: asyncio.Event | None = None,
        *,
        reliable: bool = False,
        heartbeat: bool = False,
        mutation: bool = False,
        expected_revision: int | None = None,
        on_attempt: Callable[[], None] | None = None,
        on_written: Callable[[], None] | None = None,
        deadline: float | None = None,
    ) -> bool:
        def skipped() -> bool:
            context = current_command_context()
            if context is not None and cancel is context.cancel_event and not heartbeat:
                note_frame_skipped()
            return False

        async with self._ble_lock:
            if (
                not self._current(link)
                or cancel is not None and cancel.is_set()
                or deadline is not None and monotonic() > deadline
            ):
                return skipped()
            if expected_revision is not None and link.revision != expected_revision:
                raise ValueError("AI Bed state changed after preflight")
            if not isinstance(packet, bytes):
                packet = packet()  # Built once it is its turn, for a clock.
            properties = link.write.properties
            response = (
                "write" in properties if reliable else "write-without-response" not in properties
            )
            if heartbeat:
                response = False
            if mutation:
                # Invalidate before the attempt, even if transport fails or is cancelled.
                link.revision += 1
                self._alarm_check = None
                link.schedules = None
                link.schedule_reply.clear()
            for _attempt in range(3 if reliable else 1):
                if not self._current(link) or cancel is not None and cancel.is_set():
                    return skipped()
                self._record_command_trace(
                    self.profile.write, packet, response=response, characteristic=link.write
                )
                try:

                    async def write() -> bool:
                        if deadline is not None and (
                            not self._current(link)
                            or cancel is not None and cancel.is_set()
                            or monotonic() > deadline
                        ):
                            return False
                        admit_frame(cancel)
                        if on_attempt is not None:
                            on_attempt()
                        self._frame_submitted(packet)
                        async with asyncio.timeout(2 if reliable else 10):
                            await link.client.write_gatt_char(link.write, packet, response=response)
                        self._frame_written(packet)
                        note_frame_written(cancel)
                        if on_written is not None and self._current(link):
                            on_written()
                        return True

                    if not await settled(write()):
                        return skipped()
                    if reliable and not response:
                        await pause(0.04, link.dead)
                    return True if self._current(link) else skipped()
                except BleakError, TimeoutError:
                    if not reliable:
                        raise
                    await pause(0.12, link.dead)
            return skipped()

    def _gatt_roles(
        self, client: BleakClient
    ) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic]:
        if self.profile.key == "unselected":
            raise ValueError("Choose an AI Bed route in Reconfigure")
        service = client.services.get_service(self.profile.service)
        write = service.get_characteristic(self.profile.write) if service else None
        notify = service.get_characteristic(self.profile.notify) if service else None
        if (
            write is None
            or notify is None
            or not {"write", "write-without-response"}.intersection(write.properties)
        ):
            raise BleakError("AI Bed selected route GATT is unavailable")
        return write, notify

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        client = self.client
        if client is None or not client.is_connected:
            raise BleakError("AI Bed is disconnected")
        if self._link is not None and self._current(self._link):
            return
        write, notify = self._gatt_roles(client)
        self.on_disconnect()
        link = self._link = Link(client, write, notify)

        def notification(_sender, value: bytearray) -> None:
            if self._current(link):
                self._receive(link, bytes(value))

        try:
            if {"notify", "indicate"}.intersection(notify.properties):
                await client.start_notify(notify, notification)
        except (Exception, asyncio.CancelledError):
            if self._link is link:
                self.on_disconnect()
            raise
        if not self._current(link):
            raise BleakError("AI Bed changed during notification setup")
        if self.profile.key == "305" or (
            self.profile.heartbeat and "write-without-response" in write.properties
        ):
            self._spawn(self._heartbeat(link))

    async def async_on_connect(self, session: ControllerSession) -> None:
        # Direct-bed notifications remain useful when position sensing is disabled.
        await self.start_notify()

    async def async_after_connect(self, session: ControllerSession) -> None:
        if self.profile.key == "305":
            link = self._live()
            self._spawn(self._initial_clock(link))
        elif self.profile.key in V2_DEDICATED_MODELS:
            self._spawn(self._sync_clock(self._live()))
        if (query := self._music_query) is not None:
            # Ask for the music reply the Speaker shows, as the app's music page
            # (309) or Settings (M1-M3) does; a 309's reply also has its track count.
            self._spawn(self._query(self._live(), query))
        if self._has_bone_conduction:
            # Like opening Settings: ask for the speaker, and the capability byte.
            self._spawn(self._query(
                self._live(), codec.BONE_CONDUCTION_QUERY, codec.frame(0xA3)
            ))

    async def _query(self, link: Link, *packets: bytes) -> None:
        try:
            for packet in packets:
                await self._send(link, packet, reliable=True)
        except BleakError, TimeoutError:
            return

    async def _initial_clock(self, link: Link) -> None:
        try:
            if not await pause(1, link.dead):
                await self._sync_clock(link)
        finally:
            link.clock_done.set()

    async def _heartbeat(self, link: Link) -> None:
        while not await pause(15, link.dead):
            try:
                if not await self._send(link, codec.frame(0xC9, (0, 0, 0)), heartbeat=True):
                    return
            except BleakError, TimeoutError:
                return

    async def _sync_clock(self, link: Link, cancel: asyncio.Event | None = None) -> None:
        for _ in range(3):
            try:
                if not await self._send(link, codec.frame(0x22), cancel) or await pause(
                    0.5, link.dead, *((cancel,) if cancel is not None else ())
                ):
                    return
                link.clock_pending = True
                await self._send(link, lambda: codec.clock(dt_util.now()), cancel)
                return
            except BleakError, TimeoutError:
                if await pause(3, link.dead):
                    return

    @property
    def supports_clock_sync(self) -> bool:
        return self.profile.key == "305" or self.profile.key in V2_DEDICATED_MODELS

    async def sync_clock(self) -> None:
        if not self.supports_clock_sync:
            raise ValueError("Clock sync is unavailable for this AI Bed route")
        await self._sync_clock(self._live(), self._coordinator.cancel_command)

    @property
    def supports_production_qc(self) -> bool:
        return self.profile.key in ("305", *V2_SHARED_MODELS)

    async def run_production_qc(self, items: tuple[str, ...]) -> dict[str, Verdict]:
        link = self._live()
        name = self._live_name
        if not self.supports_production_qc or not name or not esp_name(name) or "M3" not in name:
            raise invalid("ai_bed_qc_receiver")

        async def send(
            packet: bytes, cancel: asyncio.Event, on_attempt: Callable[[], None] | None,
        ) -> bool:
            opcode = packet[2]
            if opcode not in (0x10, 0x12, 0x16):
                return await self._send(link, packet, cancel, reliable=True, on_attempt=on_attempt)

            def publish_massage(*, written: bool) -> None:
                state = self._coordinator.controller_state
                levels = {1: True, 2: False} if written else {}
                head, foot = (
                    levels.get(level) if level else state.get(key)
                    for level, key in zip(packet[3:5], (MASSAGE_HEAD, MASSAGE_FOOT), strict=True)
                )
                self.forward_controller_state_updates(*_massage_switch_states(head, foot))

            def attempt() -> None:
                if on_attempt is not None:
                    on_attempt()
                if not self._current(link):
                    return
                if opcode == 0x16:
                    publish_massage(written=False)
                elif opcode == 0x12:
                    self.forward_controller_state_updates(HEAT(None))
                else:
                    # QC sends explicit levels outside set_level's cache, including on abort.
                    if packet[3]:
                        self._pump_cache.pop("waist_left", None)
                    if packet[4]:
                        self._pump_cache.pop("waist_right", None)

            # Abort writes use a fresh event and do not count toward command delivery.
            return await self._send(
                link, packet, cancel, reliable=True,
                on_attempt=attempt,
                on_written=partial(publish_massage, written=True) if opcode == 0x16 else None,
            )

        runner = link.qc = Runner(send, pause, self._coordinator.cancel_command, link.dead)
        try:
            return await runner.run(items)
        finally:
            link.qc = None

    def _receive(self, link: Link, data: bytes) -> None:
        self.forward_raw_notification(self.profile.notify, data)
        if self.profile.music_page:
            self._receive_audio(link, data)
        if self.profile.key not in ("305", "hj001") and self.profile.key not in V2_SELECTORS:
            return
        import json

        state = codec.parse_state(data)
        sample = codec.qc_sample(data)
        load = codec.qc_stm32(data) if sample is None else None
        qc = sample or load or codec.qc_wave(data)
        if (runner := link.qc) is not None:
            if sample is not None:
                runner.sample.receive(sample)
            elif load is not None:
                runner.load.receive(load)
        if state is not None:
            self.forward_controller_state_updates(RAW(json.dumps(state, sort_keys=True)))
            if "heatLevel" in state:
                self.forward_controller_state_updates(HEAT(state["heatLevel"]))
            if self.profile.key in V2_SHARED_MODELS and data[3] == 1:
                self._receive_v2_comfort(state)
            # Raw pressure reports are diagnostics, not commanded pump levels.
        if qc is not None:
            self.forward_controller_state_updates(RAW(json.dumps(qc, sort_keys=True)))
        if codec.valid(data, 0x23, 11) and data[3] == 2:
            link.schedules = {
                "inflation_hour": data[4],
                "inflation_minute": data[5],
                "inflation_week": data[6],
                "wake_hour": data[7],
                "wake_minute": data[8],
                "wake_week": data[9],
            }
            link.schedule_reply.set()
        elif codec.valid(data, 0xA2, 14) and data[1] == 14:
            link.strengths = {i: (data[7 + i], data[10 + i]) for i in range(3)}
            link.strength_reply.set()
        elif (caps := codec.capability_byte(data)) is not None:
            self.forward_controller_state_updates(CAPS(caps))
        elif codec.valid(data, 0xA6, 8):
            self.forward_controller_state_updates(FIRMWARE(f"{data[4]}.{data[5]}.{data[6]}"))
        elif codec.valid(data, 0x55, 4):
            self.forward_controller_state_updates(FIRMWARE("".join(chr(v) for v in data[3:-1])))
        elif (
            codec.valid(data, 0xA8, 8)
            and data[5]
            and data[4] < data[5]
            and len(data) >= data[6] + 8
        ):
            if link.target_complete or link.chunk_count not in (None, data[5]):
                return
            link.chunk_count = data[5]
            link.chunks[data[4]] = "".join(chr(v) for v in data[7 : 7 + data[6]])
            if len(link.chunks) == link.chunk_count:
                link.target_complete = True
                self.forward_controller_state_updates(
                    TARGET("".join(link.chunks[i] for i in range(link.chunk_count)))
                )
        elif codec.valid(data, 5, 17) and data[1] == 0x11 and link.clock_pending:
            link.clock_pending = False
            self.forward_controller_state_updates(CLOCK_ACK(dt_util.now().isoformat()))
        elif codec.valid(data, 0x9C):
            self.forward_controller_state_updates(AUTH(data[3]))
            if self.profile.key not in V2_SELECTORS and data[3] == 1 and not link.pairing_sent:
                link.pairing_sent = True
                self._spawn(self._after_auth(link))

    def _receive_audio(self, link: Link, data: bytes) -> None:
        if (music := codec.music_state(data)) is not None:
            total = music.total if music.total is not None else self._music_total
            track = music.track if 1 <= music.track <= track_count(total) else None
            self.forward_controller_state_updates(
                *((MUSIC_TOTAL(music.total),) if music.total is not None else ()),
                MUSIC_PLAYING(music.playing),
                MUSIC_REPEAT("one" if music.repeat_one else "all"),
                MUSIC_TRACK(None if track is None else str(track)),
                MUSIC_VOLUME(music.volume),
                MUSIC_AUTO_STOP(music.auto_stop),
            )
        elif (volume := codec.voice_volume(data)) is not None:
            # A level outside Settings' 1-10 is no volume: it neither shows nor ends a wait.
            low, high = VOICE_VOLUME_RANGE
            if low <= volume <= high:
                link.voice = volume
                link.voice_reply.set()
                self.forward_controller_state_updates(VOICE_VOLUME(volume))
        elif (caps := codec.capability_byte(data)) is not None:
            link.caps = caps
            link.caps_reply.set()
            self.forward_controller_state_updates(BONE_CAPABLE(bool(caps & 4)))
        elif (bone := codec.bone_conduction_state(data)) is not None:
            link.bone = bone
            link.bone_reply.set()
            plugged, left, right = bone
            self.forward_controller_state_updates(
                BONE_PLUGGED(plugged),
                BONE_LEFT(left == 1 if plugged else None),
                BONE_RIGHT(right == 1 if plugged else None),
            )

    def _receive_v2_comfort(self, state: dict[str, int]) -> None:
        if self.supports_lights and (lamp := state["lampSwitch"]) in (0, 1):
            self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(bool(lamp)))
        if not self.supports_massage:
            return
        if (switch := state["shockSwitch"]) in range(4):
            self.forward_controller_state_updates(
                MASSAGE_HEAD(bool(switch & 1)), MASSAGE_FOOT(bool(switch & 2)),
            )
        if (mode := state["shockMode"]) in (1, 2, 3):
            self.forward_controller_state_updates(MASSAGE_MODE(str(mode)))
        if (timer := state["shockTime"]) in (1, 2, 3):
            self.forward_controller_state_updates(MASSAGE_TIMER_MINUTES(timer * 10))

    def _format_command_trace_payload(self, command: bytes) -> dict[str, Any] | None:
        if len(command) >= 3 and command[0] == 0xAA and command[2] == 0x9D:
            return {"hex": "**REDACTED**", "action": "AI Bed privacy PIN"}
        return super()._format_command_trace_payload(command)

    async def _after_auth(self, link: Link) -> None:
        if not await pause(0.5, link.dead):
            await self._send(link, codec.frame(0x34), reliable=True)
        if self.profile.key == "305" and esp_name(self.name):
            await link.clock_done.wait()
            if not self._current(link):
                return
            await self._sync_clock(link)
            await self._send(link, codec.frame(0xA3))

    def on_disconnect(self) -> None:
        if self._link is not None:
            self._link.dead.set()
            self._link.clock_done.set()
        self._link = None
        self._alarm_check = None
        self._pump_cache.clear()
        self.forward_controller_state_updates(
            HEAT(None),
            LEFT(None),
            RIGHT(None),
            RAW(None),
            AUTH(None),
            CAPS(None),
            FIRMWARE(None),
            TARGET(None),
            CLOCK_ACK(None),
            MASSAGE_MODE(None),
            MASSAGE_HEAD(None),
            MASSAGE_FOOT(None),
            MASSAGE_BOTH(None),
            MASSAGE_TIMER_MINUTES(None),
        )
        if self.profile.music_page:
            self.forward_controller_state_updates(
                MUSIC_PLAYING(None), MUSIC_TRACK(None), MUSIC_REPEAT(None), MUSIC_VOLUME(None),
                MUSIC_AUTO_STOP(None), VOICE_VOLUME(None), BONE_LEFT(None), BONE_RIGHT(None),
            )
        if self.profile.key in V2_SHARED_MODELS and self.supports_lights:
            self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(None))

    async def stop_keepalive(self) -> None:
        self.on_disconnect()
        tasks = tuple(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def stop_notify(self) -> None:
        link = self._link
        await self.stop_keepalive()
        if link is not None and self.client is link.client and link.client.is_connected:
            await link.client.stop_notify(link.notify)

    async def _release(self, link: Link) -> None:
        error: Exception | None = None
        for _ in range(self.profile.release_count):
            try:
                await self._send(link, codec.frame(8, (0, 0, 0, 0)), asyncio.Event())
            except (BleakError, TimeoutError) as exc:
                error = exc
        if error is not None:
            raise error
        if context := current_command_context():
            context.cleanup_stop_sent = True

    async def hold_control(self, control: str, duration_ms: int) -> None:
        await self._hold_on_link(control, duration_ms, self._live())

    async def _hold_on_link(
        self, control: str, duration_ms: int, link: Link, *, started_at: float | None = None
    ) -> None:
        self.validate_hold_control(control, duration_ms)
        if not self._current(link):
            return
        action = self.profile.actions[control]
        cancel = self._coordinator.cancel_command
        start = monotonic() if started_at is None else started_at
        end = start + self.leased_hold_ms(duration_ms) / 1000
        self._active_motion = link
        try:
            # Periodic timers first emit on their scheduled tick, never eagerly.
            interval = self.profile.refresh_ms / 1000
            next_tick = start + interval
            while True:
                remaining = end - monotonic()
                if remaining <= 0:
                    break
                if next_tick > end:
                    await pause(remaining, link.dead, cancel)
                    break
                if await pause(max(0, next_tick - monotonic()), link.dead, cancel):
                    break
                if monotonic() > end:
                    break
                if not await self._send(link, self.profile.encode(action), cancel, deadline=end):
                    break
                next_tick += interval
        finally:
            await settled(self._release(link))
            if self._active_motion is link:
                self._active_motion = None

    async def action(self, key: str) -> None:
        link = self._live()
        started_at = monotonic()
        if key == "sleep_aid_reset":
            if not self._has_sleep_aid:
                raise ValueError("Sleep Aid settings are unavailable for this AI Bed route")
            # Restoring defaults sets the music first, then the gears 1.5 s later.
            cancel = self._coordinator.cancel_command
            await self._send(link, codec.sleep_aid_music(None, SLEEP_AID_RESET_VOLUME), cancel)
            await pause(1.5, link.dead, cancel)
            await self._send(link, codec.frame(*FIXED[key]), cancel)
            return
        if action := self.profile.actions.get(key):
            if action.motion and self.profile.release_count:
                await self._hold_on_link(key, 1000, link)
            else:
                sent = await self._send(
                    link, self.profile.encode(action), self._coordinator.cancel_command
                )
                if sent and self.profile.hold_recalls and key == "deep_program":
                    await self._hold_on_link("deep_recall", 1000, link, started_at=started_at)
            return
        if key in COMFORT_COMMANDS:
            allowed = self.supports_lights if key.startswith("lamp_") else self.supports_massage
        else:
            allowed = self.profile.key == "305" and key in FIXED
        if not allowed:
            raise ValueError("This control is not supported by the selected AI Bed route")
        if key.startswith("qc_") and not (esp_name(self.name) and "M3" in self.name):
            raise ValueError("QC readings require an ESP M3 bed")
        opcode, parameters = FIXED[key]
        if key == "qc_stm32":
            if not await self._send(
                link,
                codec.frame(0x46, (2,)),
                self._coordinator.cancel_command,
                reliable=True,
            ):
                return
        await self._send(
            link,
            codec.frame(opcode, parameters),
            self._coordinator.cancel_command,
            reliable=key.startswith("qc_"),
            mutation=key == "calibrate",
        )

    async def set_level(self, key: str, value: int) -> None:
        if self.profile.key != "305":
            raise ValueError("This control requires the primary AI Bed route")
        link = self._live()
        if key == "heat":
            if not 0 <= value <= 4:
                raise ValueError("Heat gear must be 0..4")
            self.forward_controller_state_updates(HEAT(None))
            await self._send(link, codec.heat(value), self._coordinator.cancel_command)
            return
        if key not in ("waist_left", "waist_right") or not 5 <= value <= 100 or value % 5:
            raise ValueError("Waist pump level must be 5..100 in steps of 5")
        # Channel 0 means unchanged. Never fill an unknown peer with a guessed value.
        cached = self._pump_cache.pop(key, None)
        amount = value if cached != value else 0
        left = amount if key == "waist_left" else 0
        right = amount if key == "waist_right" else 0
        self.forward_controller_state_updates(LEFT(None), RIGHT(None))
        if await self._send(link, codec.waist(left, right), self._coordinator.cancel_command):
            self._pump_cache[key] = value

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if self.profile.key == "305" or self.profile.key in V2_SELECTORS:
            return AlarmCapability(weekdays=True, live_check=True)
        return None

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        if self.alarm_capability is None or alarm.enabled and not alarm.weekdays:
            raise ValueError("AI Bed wake schedules need at least one weekday")
        self._alarm_check = (self._live(), self._live().revision, alarm)

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        stamp = self._alarm_check
        if stamp is None or stamp != (self._live(), self._live().revision, alarm):
            raise ValueError("AI Bed schedule changed after preflight")
        week = sum(1 << day for day in set(alarm.weekdays)) if alarm.enabled else 0
        packet = codec.schedule(
            0x20, alarm.hour if alarm.enabled else 0, alarm.minute if alarm.enabled else 0, week
        )
        await self._send(
            stamp[0],
            packet,
            self._coordinator.cancel_command,
            mutation=True,
            expected_revision=stamp[1],
        )

    @property
    def _has_v2_settings(self) -> bool:
        return self.profile.music_page == "shared_v2" and self._m_name

    def _sleep_aid_music(self, request: Request) -> bytes:
        if not request.music_stop:
            return codec.sleep_aid_music(None)
        minutes, volume, track = request.music_minutes, request.music_volume, request.music_track
        if minutes is None or volume is None or track is None:
            raise ValueError("A timed music stop needs music_track, music_volume and music_minutes")
        # Sleep Aid lists 10 tracks when the bed reports 10, otherwise 12.
        if track > (10 if self._music_total == 10 else 12):
            raise ValueError("This bed's Sleep Aid music list has 10 tracks")
        return codec.sleep_aid_music(minutes, volume, track)

    def validate_request(self, request: Request) -> None:
        if request.action == "sleep_aid":
            if not self._has_sleep_aid:
                raise ValueError("Sleep Aid settings are unavailable for this AI Bed route")
            codec.sleep_aid(request.head, request.foot, request.duration)
            self._sleep_aid_music(request)
            return
        if request.action == "settings_query" and self._has_settings:
            return
        if self.profile.key != "305":
            raise ValueError("This action requires the primary AI Bed route")
        if request.action == "inflation":
            if (
                not 0 <= request.hour <= 23
                or not 0 <= request.minute <= 59
                or any(day not in range(7) for day in request.weekdays)
            ):
                raise ValueError("Invalid inflation schedule")
            if request.enabled and not request.weekdays:
                raise ValueError("Select at least one weekday")
        elif request.action in ("vibration_apply", "vibration_preview"):
            if not any(value in self.name for value in ("M2", "M3")):
                raise ValueError("Vibration strengths require the app's M2/M3 name gate")
            codec.vibration_both(
                request.mode, request.head, request.foot, request.action == "vibration_preview"
            )
            if request.seconds not in (3, 5, 10, 15, 30):
                raise ValueError("Preview duration must be 3,5,10,15 or 30 seconds")
        elif request.action == "privacy_pin":
            codec.privacy(request.pin)
        elif request.action != "settings_query":
            raise ValueError("Unknown AI Bed action")

    async def prepare_request(self, request: Request) -> tuple[Link, int]:
        self.validate_request(request)
        link = self._live()
        if request.action == "inflation" and not request.enabled:
            # Cached diagnostics do not authorize preserving a schedule's time.
            link.schedules = None
            link.schedule_reply.clear()
            if not await self._send(link, codec.frame(0x22), self._coordinator.cancel_command):
                raise ValueError("AI Bed schedule query was not delivered")
            if await pause(2, link.dead, self._coordinator.cancel_command, link.schedule_reply):
                if not self._current(link) or not link.schedule_reply.is_set():
                    raise ValueError("AI Bed schedule query cancelled")
            if link.schedules is None:
                raise ValueError("No fresh AI Bed schedule reply")
        if request.action == "vibration_preview" and request.mode not in link.strengths:
            # A sequential pair opens a fresh child session for each operation.
            # Hydrate rollback state on this same link before preview can mutate it.
            link.strength_reply.clear()
            await self.execute_request(Request(action="settings_query"), (link, link.revision))
            await pause(2, link.dead, self._coordinator.cancel_command, link.strength_reply)
            if (
                not self._current(link)
                or self._coordinator.cancel_command.is_set()
                or request.mode not in link.strengths
            ):
                raise ValueError("No fresh AI Bed vibration strengths for preview")
        return link, link.revision

    async def execute_request(self, request: Request, stamp: tuple[Link, int]) -> None:
        self.validate_request(request)
        link, revision = stamp
        if not self._current(link) or revision != link.revision:
            raise ValueError("AI Bed changed after preflight")
        cancel = self._coordinator.cancel_command
        if request.action == "inflation":
            if request.enabled:
                hour, minute = request.hour, request.minute
            else:
                if link.schedules is None:
                    raise ValueError("Inflation schedule is no longer fresh")
                hour, minute = link.schedules["inflation_hour"], link.schedules["inflation_minute"]
            week = sum(1 << day for day in set(request.weekdays)) if request.enabled else 0
            await self._send(
                link,
                codec.schedule(0x1E, hour, minute, week),
                cancel,
                mutation=True,
                expected_revision=revision,
            )
        elif request.action == "privacy_pin":
            if await self._send(
                link, codec.privacy(request.pin), cancel, mutation=True, expected_revision=revision
            ):
                if not await pause(0.3, link.dead, cancel) and self._current(link):
                    await self._coordinator.async_disconnect()
        elif request.action == "sleep_aid":
            # Save writes the music setting, then the gears five seconds later.
            await self._send(
                link, self._sleep_aid_music(request), cancel, expected_revision=revision
            )
            await pause(5, link.dead, cancel)
            await self._send(link, codec.sleep_aid(request.head, request.foot, request.duration), cancel)
        elif request.action == "settings_query":
            await self._query_settings(link, cancel)
        elif request.action == "vibration_apply":
            link.strengths.pop(request.mode, None)
            await self._send(
                link, codec.vibration_both(request.mode, request.head, request.foot, False), cancel
            )
        else:
            original = link.strengths.pop(request.mode)
            attempted = False

            def mark_attempt() -> None:
                nonlocal attempted
                attempted = True
                # Preview and its cleanup change the same controls as the
                # native entities, without supplying measured state.
                if self._current(link):
                    self.forward_controller_state_updates(
                        MASSAGE_HEAD(None),
                        MASSAGE_FOOT(None),
                        MASSAGE_BOTH(None),
                        MASSAGE_MODE(None),
                    )

            # Cancellation and dispose finish on the captured session only.
            try:
                if not await self._send(
                    link,
                    codec.vibration_both(request.mode, request.head, request.foot, True),
                    cancel,
                    expected_revision=revision,
                    on_attempt=mark_attempt,
                ):
                    return
                if await pause(0.06, link.dead, cancel):
                    return
                if not await self._send(
                    link, codec.frame(0x18, (request.mode,)), cancel
                ) or await pause(0.06, link.dead, cancel):
                    return
                if await self._send(link, codec.frame(0x16, (1, 1)), cancel):
                    await pause(request.seconds, link.dead, cancel)
            finally:

                async def cleanup() -> None:
                    error: Exception | None = None
                    packets = [codec.frame(0x16, (2, 2))]
                    # The bed can report a strength that no command can set, such as 0.
                    if all(1 <= strength <= 15 for strength in original):
                        packets.append(codec.vibration_both(request.mode, *original, True))
                    for packet in packets:
                        try:
                            await self._send(link, packet, asyncio.Event())
                        except (BleakError, TimeoutError) as exc:
                            error = exc
                    await pause(0.06, link.dead)
                    if error is not None:
                        raise error

                if attempted:
                    await settled(cleanup())

    @property
    def stop_keys(self) -> StopKeys | None:
        if self.profile.codec != "richmat":
            return None
        codes = (action.code for action in self.profile.actions.values())
        return stop_keys(codes, sends_all_off=False)

    async def _write_stop_key(self, code: int) -> None:
        await self._send(self._live(), richmat.command(code), asyncio.Event())

    @ends_position
    async def stop_all(self) -> None:
        # Only the running hold owns cleanup, never a newly connected replacement.
        self._coordinator.cancel_command.set()

    move_head_stop = stop_all
    move_back_stop = stop_all
    move_legs_stop = stop_all
    move_feet_stop = stop_all

    async def _unsupported(self, *args, **kwargs) -> None:
        raise NotImplementedError("Use the AI Bed app-labelled controls")

    move_head_up = _unsupported
    move_head_down = _unsupported
    move_back_up = _unsupported
    move_back_down = _unsupported
    move_legs_up = _unsupported
    move_legs_down = _unsupported
    move_feet_up = _unsupported
    move_feet_down = _unsupported
    preset_flat = _unsupported
    preset_memory = _unsupported
    program_memory = _unsupported


FIXED = {
    **COMFORT_COMMANDS,
    "massage_both_on": (0x16, (1, 1)),
    "massage_both_off": (0x16, (2, 2)),
    "status": (0x22, ()),
    "capabilities": (0xA3, ()),
    "firmware": (0xA5, ()),
    "build_target": (0xA7, ()),
    "calibrate": (0x26, ()),
    "sleep_aid_reset": (0x39, (15, 1, 1, 0, 0, 0)),
    "qc_sample": (0x46, ()),
    "qc_stm32": (0x47, ()),
    "qc_wave": (0x49, ()),
}
FIXED_LABELS = {key: key.replace("_", " ").capitalize() for key in FIXED}
DIAGNOSTICS = {"status", "capabilities", "firmware", "build_target"}
MUSIC_BUTTONS = ("music_previous", "music_next")
_AUDIO_CARDS: Final = {
    "music_previous": CardPlacement(CardSection.AUDIO, CardRole.PREVIOUS),
    "music_next": CardPlacement(CardSection.AUDIO, CardRole.NEXT),
}


def _fixed_button(key: str) -> ControllerButtonSpec:
    confirmed = key in ("calibrate", "sleep_aid_reset")
    return ControllerButtonSpec(
        f"ai_bed_{key}",
        FIXED_LABELS[key],
        partial(press, action=key),
        translation_key=f"ai_bed_{key}",
        diagnostic=key.startswith("qc_") or key in DIAGNOSTICS,
        requires_confirmation=confirmed,
        enforce_confirmation=confirmed,
        entity_registry_enabled_default=not confirmed,
        card=CARD_UTILITY,
    )


class MpeV2Controller(AiBedController):
    def __init__(self, ctx: BuildContext) -> None:
        model = ctx.variant or ""
        self._is_mpe_app = ctx.bed_type == BED_TYPE_MPE_V2
        profiles = MPE_MODEL_PROFILES if self._is_mpe_app else PROFILES
        name = ctx.live_device_name or str(ctx.data.get(CONF_BLE_DEVICE_NAME, ""))
        super().__init__(
            ctx.coordinator, profiles.get(model, PROFILES["unselected"]), name,
            live_name=ctx.live_device_name,
        )
        self._model = model
        self._receiver_client = ctx.client
        self._has_massage = model in COMFORT_MODELS and ctx.data.get(CONF_HAS_MASSAGE) is True
        self._has_light = model in COMFORT_MODELS and ctx.data.get(CONF_HAS_LIGHT) is True
        self._settings: dict[str, dict[str, int | bool]] = {}

    @property
    def supports_massage(self) -> bool:
        return self._has_massage

    @property
    def supports_lights(self) -> bool:
        return self._has_light

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs = super().controller_button_specs
        if not self._is_mpe_app or self._model not in COMFORT_MODELS:
            return specs
        return (*specs, ControllerButtonSpec(
            "mpe_read_settings", "Refresh bed settings", partial(press, action="mpe_read_settings"),
            translation_key="mpe_read_settings", diagnostic=True, inspection=True,
            cancel_movement=False, entity_registry_enabled_default=False,
        ))

    async def action(self, key: str) -> None:
        if not self._is_mpe_app or key != "mpe_read_settings" or self._model not in COMFORT_MODELS:
            await super().action(key)
            return
        link = self._live()
        cancel = self._coordinator.cancel_command
        if await self._send(link, codec.frame(0x22), cancel) and esp_name(self.name):
            await self._send(link, codec.frame(0xA3), cancel)
        elif esp_name(self.name):
            note_frame_skipped()

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        return {**super().protocol_diagnostics, **self._settings}

    def _receive(self, link: Link, data: bytes) -> None:
        super()._receive(link, data)
        if (
            self._is_mpe_app
            and self._model in SETTINGS_MODELS
            and (reply := codec.parse_mpe_settings(data))
        ):
            kind, values = reply
            self._settings[kind] = values

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._settings.clear()

    def _gatt_roles(
        self, client: BleakClient
    ) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic]:
        # The observed name belongs to this connection attempt's receiver.
        if client is not self._receiver_client:
            raise BedNotConnectedError("mpe_v2_address")
        return select_receiver(client, self._coordinator.address, self._model)


async def build_controller(ctx: BuildContext) -> AiBedController:
    # Both apps open the same adaptive screens for H122, M62BS and M61S.
    if ctx.bed_type == BED_TYPE_MPE_V2 or ctx.variant in V2_SELECTORS or ctx.variant in ADAPTIVE_MODELS:
        if ctx.variant in ADAPTIVE_MODELS:
            await ctx.preload("ai_bed.adaptive")
            from .adaptive import MpeAdaptiveController

            return MpeAdaptiveController(ctx)
        return MpeV2Controller(ctx)
    route = ctx.variant if ctx.variant in PROFILES else "unselected"
    name = ctx.live_device_name or str(ctx.data.get(CONF_BLE_DEVICE_NAME, ""))
    return AiBedController(ctx.coordinator, route, name, live_name=ctx.live_device_name)
