"""Reply-gated Best Mattress settings and their session state."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import suppress
from dataclasses import asdict
from functools import partial
from typing import TYPE_CHECKING

from ...codec import richmat as codec
from ...command_scheduler import Delivery, delivered, note_frame_skipped
from ...controller_state import StateKey
from ...errors import invalid
from ...profiles.best_mattress import GEAR_MODELS, Item
from ...state_keys import LIGHT_LEVEL, UNDER_BED_LIGHTS_ON, UNDER_BED_LIGHTS_RGB
from ..catalog_buttons import Kind, catalog_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerMediaPlayerSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorCommandCallable,
)
from .protocol import BlanketSchedule, blanket_delay, massage_gears, repeat_alarm, sound, week_mask

if TYPE_CHECKING:
    from ...alarm import AlarmRequest
    from ..base import BedController
    from .controller import BestMattressController

BLANKET_POWER = StateKey[bool | None]("best_mattress_blanket_power")
BLANKET_MITE = StateKey[bool | None]("best_mattress_blanket_mite")
MASK_NAMES = ("child_lock", "protection", "anti_freezing", "prompt_tone", "light", "screen_off")
MASK_KEYS = tuple(StateKey[bool | None]("best_mattress_blanket_" + name) for name in MASK_NAMES)
SNORE = StateKey[bool | None]("best_mattress_anti_snore")
LOCK = StateKey[bool | None]("best_mattress_lock")
SPEAKER_BLE = StateKey[bool | None]("best_mattress_speaker_bluetooth")
SPEAKER_USB = StateKey[bool | None]("best_mattress_speaker_usb")
SPEAKER_PLAY = StateKey[bool | None]("best_mattress_speaker_playing")
HEAD_GEAR = StateKey[int | None]("best_mattress_head_massage_level")
FOOT_GEAR = StateKey[int | None]("best_mattress_foot_massage_level")
THERAPY_COLOR = StateKey[str | None]("best_mattress_therapy_color")
THERAPY_TIMER = StateKey[str | None]("best_mattress_therapy_timer")
STRIP_TONE = StateKey[str | None]("best_mattress_strip_tone")
GROOVE_MODE = StateKey[str | None]("best_mattress_groove_mode")
COLOR_MODE = StateKey[str | None]("best_mattress_color_mode")
THERAPY_SOUND = StateKey[str | None]("best_mattress_therapy_sound")
INTERVENTION = StateKey[str | None]("best_mattress_snore_position")

THERAPY_COLORS = {"warm": (255, 140, 20), "neutral": (255, 220, 120), "cool": (255, 255, 255)}
THERAPY_BEDTIME = frozenset({"P6RN", "PCRN", "PDRN", "Q3RN", "RCRN", "RDRN"})
THERAPY_SOUND_MODELS = THERAPY_BEDTIME | {"HKRN", "LGRN", "LQRN", "LURN"}
THERAPY_HIDE_TIMER = frozenset({"LQRN", "LURN", "P6RN", "PCRN", "PDRN", "Q3RN", "R3RN", "RCRN"})
WHITE_NOISE_MODELS = frozenset({"HKRN", "LGRN"})
SOUND_MODES = {"white": 1, "pink": 2, "brown": 3}
GROOVE_MODES = {"energy": 2, "rhythm": 3, "spectrum": 1, "scroll": 4}
COLOR_MODES = {"cycling": 3, "flowing_water": 5, "multicolor_red": 2, "breathing": 0}
_SNORE_QUERY = codec.record_20_len(6, 0, 0, (0,))
WATCHED_AUDIO = {
    "MusicBlueToothSwitch",
    "MusicSwitchSoundTrack",
    "MusicPausePlay",
    "MusicVolumuUp",
    "MusicVolumuDown",
    "MusicNextSong",
    "MusicPreviousSong",
}


class _SpeakerStateAlreadySet(Exception):
    """A report satisfied the request before its toggle was sent."""


class Accessories:
    def __init__(self, controller: BestMattressController) -> None:
        self.controller = controller
        self.diagnostics: dict[str, object] = {}
        self.schedules: dict[int, BlanketSchedule] = {}
        self.alarms: dict[int, tuple[int, int, int, int]] = {}
        self.reset()

    def reset(self) -> None:
        self.diagnostics.clear()
        self.schedules.clear()
        self.alarms.clear()
        self.light_seen = False
        self.snore_seen = False
        self.detection_seen = False
        self.blanket_seen = False
        self.blanket_mask: int | None = None
        self._speaker_reported = False
        self.speaker_ble = False
        self.speaker_playing: bool | None = None
        self._playback_report: object | None = None
        self.strip_tone = "cool"
        self.strip_level = 255
        self.track_ready_at = 0.0
        self.gears: tuple[int | None, int | None] = (None, None)
        self._gear_revisions = [0, 0]

    def clear_session(self) -> None:
        had_gears = self.gears != (None, None)
        had_speaker = self._speaker_reported
        self.reset()
        if had_gears:
            self.controller.forward_controller_state_updates(HEAD_GEAR(None), FOOT_GEAR(None))
        if had_speaker:
            self.controller.forward_controller_state_updates(
                SPEAKER_BLE(None), SPEAKER_USB(None), SPEAKER_PLAY(None)
            )

    @property
    def has_strip(self) -> bool:
        return self.light_seen and any(
            gate in self.controller.model.capabilities
            for gate in ("groove_strip", "legacy_strip", "cold_warm_strip")
        )

    @property
    def has_groove(self) -> bool:
        return self.light_seen and "groove_strip" in self.controller.model.capabilities

    @property
    def has_cold_warm(self) -> bool:
        return self.light_seen and "cold_warm_strip" in self.controller.model.capabilities

    @property
    def therapy(self) -> bool:
        gates = self.controller.model.capabilities
        return "therapy_in_menu" in gates or (self.light_seen and "therapy_on_reply" in gates)

    @property
    def blanket_model(self) -> bool:
        return "blanket" in self.controller.model.capabilities

    async def probe_blanket(self) -> None:
        await self.controller._send(codec.record_20_len(13, 1, 0, (0, 0)), track=False)

    def require_blanket(self) -> None:
        if not self.blanket_seen:
            raise invalid("best_mattress_control_unavailable")

    def _require_therapy(self) -> None:
        if not self.therapy:
            raise invalid("best_mattress_control_unavailable")

    def _require_snore(self) -> None:
        if not self.snore_seen or not self.controller.model.snore:
            raise invalid("best_mattress_control_unavailable")

    async def probe_snore(self) -> None:
        # The 21/00 common event is not a valid length-framed record. A 06/01
        # reply to this read can establish the same feature on an eligible bed.
        await self.controller._send(_SNORE_QUERY, cancel=asyncio.Event(), track=False)

    def require_repeat(self) -> None:
        if not self.controller.repeat_alarms or self.controller.alarm_capability is None:
            raise invalid("best_mattress_control_unavailable")

    async def _write(self, frame: bytes, check: Callable[[], None]) -> bool:
        check()
        return await self.controller._send(frame, before_write=check)

    async def refresh_blanket(self, _controller: BedController) -> None:
        for sub, payload in ((0, ()), (8, (0, 0)), (7, (1,)), (7, (2,))):
            await self._write(codec.record_20_len(13, sub, 0, payload), self.require_blanket)

    async def set_repeat_alarm(self, request: AlarmRequest, action: int) -> None:
        frame = (
            repeat_alarm(
                request.slot,
                request.hour,
                request.minute,
                action,
                week_mask(request.weekdays, request.enabled),
            )
            if request.enabled or request.time_provided
            else codec.record_20_len(5, 2, 1, (request.slot,))
        )
        if await self._write(frame, self.require_repeat) and not (
            request.enabled or request.time_provided
        ):
            self.alarms.pop(request.slot, None)
            self.diagnostics["repeat_alarms"] = self.alarms.copy()

    async def read_alarms(self, _controller: BedController) -> None:
        self.require_repeat()
        self.alarms.clear()
        self.diagnostics.pop("repeat_alarms", None)
        await self._write(codec.record_20_len(5, 1, 0, (0,)), self.require_repeat)

    async def _blanket_switch(self, bit: int, _controller: BedController, enabled: bool) -> None:
        if bit == -1:
            sub, payload, key = 1, int(enabled), BLANKET_POWER
        elif bit == -2:
            sub, payload, key = 6, int(enabled), BLANKET_MITE
        else:
            if self.blanket_mask is None:
                raise invalid("best_mattress_control_unavailable")
            sub, key = 8, MASK_KEYS[bit]
            payload = (self.blanket_mask & ~(1 << bit)) | (int(enabled) << bit)
        previous = self.blanket_mask

        def check() -> None:
            self.require_blanket()
            if sub == 8 and self.blanket_mask != previous:
                raise invalid("best_mattress_control_unavailable")

        with self.controller.sent_state(key(enabled)):
            written = await self._write(codec.record_20_len(13, sub, 1, (0, payload)), check)
        if written and sub == 8 and self.blanket_mask == previous:
            self.blanket_mask = payload

    async def blanket_mode(self, cool: bool, first: int, second: int) -> None:
        low, high = (16, 25) if cool else (25, 55)
        if not (low <= first <= high and low <= second <= high):
            raise invalid("best_mattress_control_unavailable")
        await self._write(
            codec.record_20_len(13, 5, 1, (0, 1 if cool else 2, first, second)),
            self.require_blanket,
        )

    async def blanket_delay(self, enabled: bool, minutes: int) -> None:
        await self._write(blanket_delay(enabled, minutes), self.require_blanket)

    async def blanket_schedule(self, schedule: BlanketSchedule) -> None:
        await self._write(schedule.frame(), self.require_blanket)

    async def restore_blanket(self, zone: int) -> None:
        self.require_blanket()

        def restore_frame() -> bytes:
            if (last := self.schedules.get(zone)) is None:
                raise invalid("best_mattress_control_unavailable")
            return BlanketSchedule.defaults(zone, last.enabled, last.cool).frame()

        await self.controller._send(
            b"", before_write=self.require_blanket, command_factory=restore_frame
        )

    async def _snore_switch(self, _controller: BedController, enabled: bool) -> None:
        with self.controller.sent_state(SNORE(enabled)):
            await self._write(codec.record_20_len(6, 1, 1, (0, int(enabled))), self._require_snore)

    async def _read_snore(self, _controller: BedController) -> None:
        await self._write(_SNORE_QUERY, self._require_snore)

    async def _intervention(self, _controller: BedController, value: str) -> None:
        keys = {
            "off": 0,
            **{
                {"AntiSnoring": "anti_snore", "ZeroGravity": "zero_g"}[item.name]: item.key
                for item in self.controller.model.snore
            },
        }
        with self.controller.sent_state(INTERVENTION(value)):
            await self._write(codec.frame(0x6E, 0x13, 0, keys[value]), self._require_snore)

    async def _therapy_color(self, _controller: BedController, value: str) -> None:
        frame = (
            codec.record_20_len(4, 4, 1, (0, 0))
            if value == "off"
            else codec.record_20_len(4, 1, 1, (0, *THERAPY_COLORS[value]))
        )
        with self.controller.sent_state(THERAPY_COLOR(value)):
            await self._write(frame, self._require_therapy)

    async def _therapy_timer(self, _controller: BedController, value: str) -> None:
        with self.controller.sent_state(THERAPY_TIMER(value)):
            await self._write(
                codec.record_20_len(4, 2, 1, (0, *int(value).to_bytes(2, "big"))),
                self._require_therapy,
            )

    async def _therapy_bedtime(self, key: int, _controller: BedController) -> None:
        await self._write(self.controller._frame(key, side=0), self._require_therapy)

    async def _therapy_sound(self, _controller: BedController, value: str) -> None:
        source, mode = (0, 0) if value == "off" else (2, SOUND_MODES[value])
        group = 6 if self.controller.code in WHITE_NOISE_MODELS else 4
        with self.controller.sent_state(THERAPY_SOUND(value)):
            await self._write(sound(group, source, mode), self._require_therapy)

    def _require_cold_warm(self) -> None:
        if not self.has_cold_warm:
            raise invalid("best_mattress_control_unavailable")

    async def set_strip_level(self, level: int, tone: str | None = None) -> None:
        self._require_cold_warm()
        selected = tone or self.strip_tone
        rgb = THERAPY_COLORS[selected]
        frame = codec.rgb(*((channel * level + 127) // 255 for channel in rgb))
        with self.controller.sent_state(
            LIGHT_LEVEL(level), UNDER_BED_LIGHTS_ON(level > 0), STRIP_TONE(selected)
        ):
            if await self._write(frame, self._require_cold_warm):
                self.strip_tone, self.strip_level = selected, level

    async def _strip_tone(self, _controller: BedController, tone: str) -> None:
        await self.set_strip_level(self.strip_level, tone)

    def _require_groove(self) -> None:
        if not self.has_groove:
            raise invalid("best_mattress_control_unavailable")

    async def _groove_mode(self, _controller: BedController, value: str) -> None:
        with self.controller.sent_state(GROOVE_MODE(value)):
            await self._write(
                codec.record_20_len(4, 5, 1, (0, 2, GROOVE_MODES[value])), self._require_groove
            )

    async def _color_mode(self, _controller: BedController, value: str) -> None:
        frame = (
            codec.record_20_len(4, 6, 1, (0,))
            if value == "breathing"
            else codec.record_20_len(4, 5, 1, (0, 1, COLOR_MODES[value]))
        )
        with self.controller.sent_state(COLOR_MODE(value)):
            await self._write(frame, self._require_groove)

    async def _therapy_demo(self, _controller: BedController) -> None:
        await self._write(sound(4, 3, 1), self._require_therapy)

    def _require_gears(self) -> None:
        if self.controller._version != 1 or self.controller.code not in GEAR_MODELS:
            raise invalid("best_mattress_control_unavailable")

    async def _gear(self, zone: int, _controller: BedController, value: float) -> None:
        requested = int(value)
        session = self.controller._notify_session
        revision = self._gear_revisions[zone]
        updates = (requested, None) if zone == 0 else (None, requested)

        def gear_frame() -> bytes:
            nonlocal revision
            adjacent = self.gears[1 - zone]
            if not 0 <= requested <= 7 or adjacent is None or not 0 <= adjacent <= 7:
                raise invalid("best_mattress_control_unavailable")
            revision = self._gear_revisions[zone]
            return massage_gears(requested, adjacent) if zone == 0 else massage_gears(adjacent, requested)

        def show(delivery: Delivery) -> None:
            if (
                delivery is Delivery.SENT and revision == self._gear_revisions[zone]
                and session is self.controller._notify_session
            ):
                self._gears(*updates)

        with delivered(show):
            await self.controller._send(b"", before_write=self._require_gears, command_factory=gear_frame)

    async def track(self, item: Item) -> None:
        now = asyncio.get_running_loop().time()
        if now < self.track_ready_at:
            return
        session = self.controller._notify_session
        client = self.controller.client
        self.track_ready_at = now + 2

        def require_track() -> None:
            if (
                self.controller.client is not client or self.controller._notify_session is not session
                or item not in self.controller._massage or self.controller._version is None
            ):
                raise invalid("best_mattress_control_unavailable")

        def check_bluetooth() -> None:
            require_track()
            if self.speaker_ble:
                note_frame_skipped()
                raise _SpeakerStateAlreadySet

        if not self.speaker_ble:
            with suppress(_SpeakerStateAlreadySet):
                if not await self.controller._send(self.controller._frame(0xD8, side=0), before_write=check_bluetooth):
                    return
        await asyncio.sleep(0.9)
        if self.controller.client is client and self.controller._notify_session is session:
            await self.controller._send_item(item, "massage", side=0, before_write=require_track)

    def _require_detection(self) -> None:
        if not self.detection_seen:
            raise invalid("best_mattress_control_unavailable")

    async def _detection(self, start: bool, _controller: BedController) -> None:
        if start:
            frame = self.controller._frame(0x10, "deviceFunctionItemSendStartDetection")
        else:
            frame = self.controller._frame(0)
        await self._write(frame, self._require_detection)

    def button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        candidates: list[ControllerButtonSpec | None] = []
        if self.detection_seen:
            for start, label in ((True, "Start bed self-test"), (False, "Stop bed self-test")):
                candidates.append(
                    catalog_button(
                        "best_mattress_detection_start"
                        if start
                        else "best_mattress_detection_stop",
                        label,
                        partial(self._detection, start),
                        diagnostic=True,
                        enforce_confirmation=start,
                    )
                )
        if self.blanket_seen:
            candidates.append(
                catalog_button(
                    "best_mattress_refresh_blanket",
                    "Refresh blanket settings",
                    self.refresh_blanket,
                    diagnostic=True,
                    inspection=True,
                )
            )
        if self.controller.alarm_capability is not None and self.controller.repeat_alarms:
            candidates.append(
                catalog_button(
                    "best_mattress_refresh_alarms",
                    "Refresh wake alarms",
                    self.read_alarms,
                    diagnostic=True,
                    inspection=True,
                )
            )
        if self.snore_seen and self.controller.model.snore:
            candidates.append(
                catalog_button(
                    "best_mattress_refresh_snore",
                    "Refresh anti-snore settings",
                    self._read_snore,
                    diagnostic=True,
                    inspection=True,
                )
            )
        if self.therapy and self.controller.code in THERAPY_BEDTIME:
            for key, label in (
                (0x87, "Bedtime mode"),
                (0x86, "Sleep soothing"),
                (0x89, "Sleep memory"),
            ):
                candidates.append(
                    catalog_button(
                        f"best_mattress_therapy_{key}",
                        label,
                        partial(self._therapy_bedtime, key),
                        kind=Kind.PRESET,
                    )
                )
        if self.therapy and self.controller.code in THERAPY_SOUND_MODELS:
            candidates.append(
                catalog_button(
                    "best_mattress_therapy_demo",
                    "Toggle bed sound demo",
                    self._therapy_demo,
                    kind=Kind.AUDIO,
                )
            )
        return tuple(spec for spec in candidates if spec is not None)

    def select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        specs = []
        if self.has_cold_warm:
            specs.append(
                ControllerSelectSpec(
                    "best_mattress_strip_tone",
                    "best_mattress_strip_tone",
                    STRIP_TONE,
                    ("warm", "cool"),
                    self._strip_tone,
                )
            )
        if self.has_groove:
            specs.extend(
                (
                    ControllerSelectSpec(
                        "best_mattress_groove_mode",
                        "best_mattress_groove_mode",
                        GROOVE_MODE,
                        tuple(GROOVE_MODES),
                        self._groove_mode,
                    ),
                    ControllerSelectSpec(
                        "best_mattress_color_mode",
                        "best_mattress_color_mode",
                        COLOR_MODE,
                        tuple(COLOR_MODES),
                        self._color_mode,
                    ),
                )
            )
        if self.therapy:
            specs.append(
                ControllerSelectSpec(
                    "best_mattress_therapy_color",
                    "best_mattress_therapy_color",
                    THERAPY_COLOR,
                    ("off", *THERAPY_COLORS),
                    self._therapy_color,
                )
            )
            if self.controller.code not in THERAPY_HIDE_TIMER:
                specs.append(
                    ControllerSelectSpec(
                        "best_mattress_therapy_timer",
                        "best_mattress_therapy_timer",
                        THERAPY_TIMER,
                        ("30", "60", "480"),
                        self._therapy_timer,
                    )
                )
            if self.controller.code in THERAPY_SOUND_MODELS:
                specs.append(
                    ControllerSelectSpec(
                        "best_mattress_therapy_sound",
                        "best_mattress_therapy_sound",
                        THERAPY_SOUND,
                        ("off", *SOUND_MODES),
                        self._therapy_sound,
                    )
                )
        if self.snore_seen and self.controller.model.snore:
            options = tuple(
                {"AntiSnoring": "anti_snore", "ZeroGravity": "zero_g"}[item.name]
                for item in self.controller.model.snore
            )
            specs.append(
                ControllerSelectSpec(
                    "best_mattress_snore_position",
                    "best_mattress_snore_position",
                    INTERVENTION,
                    ("off", *options),
                    self._intervention,
                )
            )
        return tuple(specs)

    def switch_specs(
        self, mask_ready: Callable[[BedController], bool]
    ) -> tuple[ControllerSwitchSpec, ...]:
        specs = []
        if self.blanket_seen:
            for bit, key in ((-1, BLANKET_POWER), (-2, BLANKET_MITE), *enumerate(MASK_KEYS)):
                specs.append(
                    ControllerSwitchSpec(
                        str(key),
                        str(key),
                        partial(self._blanket_switch, bit),
                        state_key=key,
                        available_fn=mask_ready if bit >= 0 else None,
                    )
                )
        if self.snore_seen and self.controller.model.snore:
            specs.append(
                ControllerSwitchSpec(
                    str(SNORE),
                    str(SNORE),
                    self._snore_switch,
                    state_key=SNORE,
                )
            )
        return tuple(specs)

    def number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        if self.controller._version != 1 or self.controller.code not in GEAR_MODELS:
            return ()
        return tuple(
            ControllerNumberSpec(str(key), str(key), key, 0, 7, 1, partial(self._gear, i))
            for i, key in enumerate((HEAD_GEAR, FOOT_GEAR))
        )

    def sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        if not any(item.name in WATCHED_AUDIO for item in self.controller._massage):
            return ()
        return tuple(
            ControllerStateSensorSpec(
                key=key, translation_key=str(key), state_key=key, icon="mdi:speaker"
            )
            for key in (SPEAKER_BLE, SPEAKER_USB)
        )

    def _audio_item(self, name: str) -> Item | None:
        return next((item for item in self.controller._massage if item.name == name), None)

    def media_specs(self) -> tuple[ControllerMediaPlayerSpec, ...]:
        audio = {item.name for item in self.controller._massage}.intersection(WATCHED_AUDIO)
        if not audio:
            return ()

        def press(name: str) -> MotorCommandCallable | None:
            return partial(self._media_key, name) if name in audio else None

        volume = {"MusicVolumuUp", "MusicVolumuDown"} <= audio
        playback = "MusicPausePlay" in audio
        return (
            ControllerMediaPlayerSpec(
                "best_mattress_speaker",
                playing_key=SPEAKER_PLAY,
                play_fn=partial(self._set_playback, True) if playback else None,
                pause_fn=partial(self._set_playback, False) if playback else None,
                play_pause_fn=press("MusicPausePlay"),
                next_fn=press("MusicNextSong"),
                previous_fn=press("MusicPreviousSong"),
                volume_up_fn=press("MusicVolumuUp") if volume else None,
                volume_down_fn=press("MusicVolumuDown") if volume else None,
            ),
        )

    async def _set_playback(self, playing: bool, controller: BedController) -> None:
        if self.speaker_playing is None:
            raise invalid("speaker_playback_unknown")
        if self.speaker_playing != playing:
            await self._media_key("MusicPausePlay", controller, playing=playing)

    async def _media_key(
        self, name: str, _controller: BedController, *, playing: bool | None = None
    ) -> None:
        if (item := self._audio_item(name)) is None:
            raise invalid("best_mattress_control_unavailable")
        if name != "MusicPausePlay":
            await self.controller.accessory(item)
            return
        report = self._playback_report

        def check_playback() -> None:
            nonlocal report
            if playing is not None:
                if self.speaker_playing is None:
                    raise invalid("speaker_playback_unknown")
                if self.speaker_playing == playing:
                    note_frame_skipped()
                    raise _SpeakerStateAlreadySet
            report = self._playback_report

        def invalidate_old_playback(delivery: Delivery) -> None:
            if delivery is not Delivery.NONE and report is self._playback_report and self.speaker_playing is not None:
                self.speaker_playing = None
                self.controller.forward_controller_state_updates(SPEAKER_PLAY(None))

        with suppress(_SpeakerStateAlreadySet), delivered(invalidate_old_playback):
            await self.controller._send_item(item, "massage", before_write=check_playback)

    def receive(self, frame: bytes) -> None:
        if len(frame) == 5:
            self._common(frame)
        if len(frame) >= 7 and frame[1] == 0x20:
            group, sub, flag = frame[3:6]
            if group == 10 and 1 <= sub <= 6:
                self.diagnostics[f"check_{sub}"] = frame.hex(" ")
            if flag in (2, 3):
                self._extended(group, sub, flag, frame[6:-1])

    def _common(self, frame: bytes) -> None:
        if frame in (b"\x6e\x23\x01\x84\x16", b"\x6e\x23\x00\x84\x15"):
            self.controller.forward_controller_state_updates(LOCK(frame[2] == 1))
        if frame == b"\x6e\x0e\x00\x03\x7f":
            self.light_seen = True
        if frame[1] != 0x90:
            return
        if frame == b"\x6e\x90\xc1\x01\xc0":
            self.detection_seen = True
        selector, value = frame[2:4]
        match selector >> 4:
            case 1:
                self.diagnostics["bed_mode"] = selector & 15
            case 3:
                self.diagnostics[f"motor_{(selector >> 2) & 3}_status"] = selector & 3
            case 5:
                packed = ((selector & 15) << 8) | value
                self.diagnostics.update(massage_mode=packed >> 9, massage3=(packed >> 6) & 7)
                self._gears(packed & 7, (packed >> 3) & 7)
            case 11:
                self._speaker(ble=bool(value & 4), usb=bool(selector & 1), play=bool(value & 1))
                self.diagnostics["speaker_shake"] = bool(value & 2)
            case 12:
                match selector & 15:
                    case 2:
                        self.diagnostics["self_test"] = {
                            1: "started",
                            2: "stopped",
                            3: "paused",
                            4: "repeating",
                        }.get(value >> 4, "started")
                    case 3 | 4 | 5 | 6 as part:
                        name = {3: "motor", 4: "massage", 5: "light", 6: "usb"}[part]
                        self.diagnostics[f"self_test_{name}_{value >> 4}"] = {
                            0: "abnormal",
                            1: "normal",
                            2: "control_box_fault",
                            3: "not_connected",
                        }.get(value & 15, "not_connected")
            case 13 if selector in (0xD1, 0xD2):
                self.diagnostics["speaker_volume" if selector == 0xD1 else "speaker_shake_gear"] = (
                    value
                )

    def _speaker(
        self,
        *,
        ble: bool | None = None,
        usb: bool | None = None,
        play: bool | None = None,
    ) -> None:
        self._speaker_reported = True
        if ble is not None:
            self.speaker_ble = ble
            self.controller.forward_controller_state_updates(SPEAKER_BLE(ble))
        if usb is not None:
            self.controller.forward_controller_state_updates(SPEAKER_USB(usb))
        if play is not None:
            self._playback_report = object()
            self.speaker_playing = play
            self.controller.forward_controller_state_updates(SPEAKER_PLAY(play))

    def _gears(self, head: int | None, foot: int | None) -> None:
        self.gears = (self.gears[0] if head is None else head, self.gears[1] if foot is None else foot)
        updates = []
        for zone, (key, level) in enumerate(((HEAD_GEAR, head), (FOOT_GEAR, foot))):
            if level is not None:
                self._gear_revisions[zone] += 1
                updates.append(key(level))
        self.controller.forward_controller_state_updates(*updates)

    def _extended(self, group: int, sub: int, flag: int, data: bytes) -> None:
        if group == 5 and sub == 1 and len(data) >= 6 and self.controller.repeat_alarms:
            slot, _reserved, hour, minute, action, repeat = data[:6]
            if flag == 2 and hour < 24 and minute < 60:
                self.alarms[slot] = (hour, minute, action, repeat)
                self.diagnostics["repeat_alarms"] = self.alarms.copy()
            elif flag == 3:
                self.diagnostics["last_wake_alarm"] = slot
        if group == 13 and self.blanket_model:
            self._blanket_reply(sub, data)
        if group == 2 and sub == 1 and len(data) % 2 == 0:
            levels = dict(zip(data[::2], data[1::2], strict=True))
            if 1 in levels or 2 in levels:
                self._gears(levels.get(1), levels.get(2))
        if group == 1 and sub == 2 and len(data) >= 4:
            self.diagnostics["motor_height"] = int.from_bytes(data[1:3], "big") / 10
            self.diagnostics["motor_height_type"] = data[3]
            if len(data) >= 5:
                self.diagnostics["motor_height_angle"] = data[4]
            if len(data) >= 7:
                self.diagnostics["monitor_height"] = int.from_bytes(data[5:7], "big") / 10
        if group == 4 and sub == 1 and len(data) >= 4:
            self.controller.forward_controller_state_updates(
                UNDER_BED_LIGHTS_RGB((data[1], data[2], data[3]))
            )
        if group == 17 and sub == 5 and data:
            self.diagnostics["heating_mode"] = data[0]
        if len(data) < 2:
            return
        kind, value = data[:2]
        match group, sub:
            case 2, 2 | 4 | 5 | 6:
                self.diagnostics[f"massage_{sub}"] = value
            case (3, 1) | (4, 4):
                self.controller.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(value == 1))
            case 4, 2 if len(data) >= 3:
                # The write takes total minutes. The reply splits hours and minutes.
                self.diagnostics["strip_timer_minutes"] = 60 * value + data[2]
            case 4, 3:
                self.diagnostics["strip_motion"] = value == 1
            case 6, 1:
                self.snore_seen = bool(self.controller.model.snore)
                self.controller.forward_controller_state_updates(SNORE(value == 1))
            case 6, 2:
                self.diagnostics["off_bed"] = value == 1
            case 6, 4 if len(data) >= 3:
                self.diagnostics["phone_stop_requested"] = value == data[2] == 1
            case 6, 5 if len(data) >= 3 and value in (1, 2):
                self.diagnostics["snore_count" if value == 1 else "snore_time"] = data[2]
            case 7, 2:
                self.controller.forward_controller_state_updates(LOCK(value == 1))
            case 9, 1:
                self._speaker(play=value == 1)
            case 9, 2 if kind in (2, 3):
                self.diagnostics["speaker_volume" if kind == 2 else "speaker_mute"] = value
            case 9, 3:
                self._speaker(ble=value == 1)
            case 9, 4:
                self._speaker(usb=value == 1)
            case 11, 1 | 2 | 4:
                self.diagnostics[f"press_{sub}"] = value if sub != 2 else value == 2
            case 14, 1:
                self.diagnostics["fan_gear"] = value
            case 16, 1:
                self.diagnostics["atomization"] = value
            case 16, 2 if len(data) >= 3:
                self.diagnostics["atomization_timer"] = data[2]
            case 17, 2 if len(data) >= 3:
                raw = int.from_bytes(data[1:3], "big")
                self.diagnostics[f"heat_timer_{kind}"] = (
                    ("off", 0) if raw == 0 else ("always_on", 0) if raw == 65535 else ("timed", raw)
                )
            case 17, 3:
                self.diagnostics[f"heat_temperature_{kind}"] = value

    def _blanket_reply(self, sub: int, data: bytes) -> None:
        if sub == 7 and (schedule := BlanketSchedule.reported(data)) is not None:
            self.schedules[schedule.zone] = schedule
            self.diagnostics[f"blanket_schedule_{schedule.zone}"] = {
                **asdict(schedule),
                "start": schedule.start.isoformat(),
                "end": schedule.end.isoformat(),
            }
        if len(data) < 2:
            return
        value = data[1]
        match sub:
            case 1:
                self.blanket_seen = True
                self.controller.forward_controller_state_updates(BLANKET_POWER(value == 1))
            case 2 if len(data) >= 4:
                self.diagnostics["blanket_delay"] = (
                    value == 1,
                    int.from_bytes(data[2:4], "big") // 60,
                )
            case 5 if len(data) >= 4:
                self.diagnostics["blanket_mode"] = (value == 1, data[2], data[3])
            case 6:
                self.controller.forward_controller_state_updates(BLANKET_MITE(value == 1))
            case 8:
                self.blanket_mask = value & 0x3F
                self.controller.forward_controller_state_updates(
                    *(key(bool(value & (1 << bit))) for bit, key in enumerate(MASK_KEYS))
                )
