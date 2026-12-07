"""The bed's own speaker as a media player.

Only a speaker that reports its state gets one: a player that guessed would
show a state the bed never confirmed. Blind speaker keys stay buttons.
Home Assistant cannot stream to these speakers, so there is no media to play
or browse: the player controls what the bed plays itself.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from functools import partial
from typing import TYPE_CHECKING, Any, Final

from homeassistant.components.media_player import (
    MediaPlayerDeviceClass,
    MediaPlayerEntity,
    MediaPlayerEntityDescription,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    RepeatMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback

from .beds.entity_specs import ControllerMediaPlayerSpec
from .controller_state import ControllerState, StateKey
from .entity import AdjustableBedEntity
from .entity_discovery import async_setup_dynamic_entities
from .entity_runtime import EntityRuntime
from .entity_sweep import PlatformEntities, records_entities
from .errors import invalid
from .paired_coordinator import entity_runtimes
from .runtime_data import entry_runtime

if TYPE_CHECKING:
    from .beds.base import BedController

# One name for the bed speaker on every bed.
SPEAKER_TRANSLATION_KEY: Final = "speaker"

type _Command = Callable[[BedController], Awaitable[None]]


async def _unchanged(_ctrl: BedController) -> None:
    """Nothing to send: the bed already reports the requested state."""


def _bind[T](
    command: Callable[[BedController, T], Awaitable[None]] | None, value: T
) -> _Command | None:
    """A declared command with its value, or None when it is not declared."""
    if command is None:
        return None
    return lambda ctrl: command(ctrl, value)


@records_entities(Platform.MEDIA_PLAYER)
async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: PlatformEntities,
) -> None:
    """Set up the bed speaker for every bed or paired side that has one."""
    coordinator = entry_runtime(hass, entry.entry_id)
    for runtime in entity_runtimes(coordinator):
        async_setup_dynamic_entities(
            entry,
            runtime,
            async_add_entities,
            partial(_media_player_entities_for, hass, runtime),
        )


def _media_player_entities_for(
    hass: HomeAssistant, coordinator: EntityRuntime
) -> list[MediaPlayerEntity]:
    """Build the speaker of a single (child or standalone) coordinator."""
    controller = coordinator.capability_controller
    if controller is None:
        return []
    return [
        AdjustableBedMediaPlayer(coordinator, spec)
        for spec in controller.controller_media_player_specs
    ]


def media_player_features(spec: ControllerMediaPlayerSpec) -> MediaPlayerEntityFeature:
    """The features a spec's declared commands provide."""
    feature = MediaPlayerEntityFeature
    toggles_playback = spec.play_pause_fn is not None
    offered = (
        (feature.TURN_ON | feature.TURN_OFF, spec.set_power_fn or spec.toggle_power_fn),
        (feature.PLAY, spec.play_fn is not None or toggles_playback),
        (feature.PAUSE, spec.pause_fn is not None or toggles_playback),
        (feature.NEXT_TRACK, spec.next_fn),
        (feature.PREVIOUS_TRACK, spec.previous_fn),
        (feature.VOLUME_SET, spec.set_volume_fn),
        # Home Assistant steps an absolute level through VOLUME_SET itself.
        (feature.VOLUME_STEP, spec.volume_up_fn and spec.volume_down_fn),
        (feature.REPEAT_SET, spec.set_repeat_fn),
        (feature.SELECT_SOURCE, spec.select_source_fn),
        (feature.SELECT_SOUND_MODE, spec.select_sound_mode_fn),
    )
    features = feature(0)
    for flag, declared in offered:
        if declared:
            features |= flag
    return features


class AdjustableBedMediaPlayer(AdjustableBedEntity, MediaPlayerEntity):
    """The bed speaker, showing only what the bed reports."""

    _attr_should_poll = False

    def __init__(self, coordinator: EntityRuntime, spec: ControllerMediaPlayerSpec) -> None:
        super().__init__(coordinator, spec.card)
        self._spec = spec
        self.entity_description = MediaPlayerEntityDescription(
            key=f"controller_media_player_{spec.key}",
            translation_key=SPEAKER_TRANSLATION_KEY,
            device_class=MediaPlayerDeviceClass.SPEAKER,
            entity_registry_enabled_default=spec.entity_registry_enabled_default,
        )
        self._attr_unique_id = coordinator.entity_unique_id(self.entity_description.key)
        self._attr_translation_key = SPEAKER_TRANSLATION_KEY
        self._attr_supported_features = media_player_features(spec)
        self._attr_source_list = list(spec.sources) or None
        self._attr_sound_mode_list = list(spec.sound_modes) or None
        # One of the bed's own steps, for Home Assistant's volume up and down.
        self._attr_volume_step = 1 / (spec.volume_max - spec.volume_min)
        self._unregister_callbacks: list[Callable[[], None]] = []
        # The state a toggle key was sent for, until the bed reports that key.
        self._toggled: dict[StateKey[bool | None], bool] = {}

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._unregister_callbacks = [
            self._coordinator.register_controller_state_callback(
                self._handle_controller_state_update
            ),
        ]

    async def async_will_remove_from_hass(self) -> None:
        for unregister in self._unregister_callbacks:
            unregister()
        self._unregister_callbacks = []
        await super().async_will_remove_from_hass()

    @callback
    def _handle_controller_state_update(self, state: ControllerState) -> None:
        spec = self._spec
        for key in [key for key in self._toggled if key in state]:
            del self._toggled[key]
        keys = (
            spec.power_key,
            spec.playing_key,
            spec.volume_key,
            spec.repeat_key,
            spec.source_key,
            spec.sound_mode_key,
        )
        if spec.available_fn is not None or any(key is not None and key in state for key in keys):
            self.async_write_ha_state()

    def _reported(self, key: StateKey[Any] | None, kind: type) -> Any:
        """A declared key's value, or None while it is unknown or malformed."""
        if key is None:
            return None
        value = self._coordinator.controller_state.get(key)
        return value if type(value) is kind else None

    @property
    def available(self) -> bool:
        if not super().available:
            return False
        if self._spec.available_fn is None:
            return True
        controller = self._coordinator.capability_controller
        if controller is None:
            return False
        with self._side_scope():
            return self._spec.available_fn(controller)

    @property
    def state(self) -> MediaPlayerState | None:
        power = self._reported(self._spec.power_key, bool)
        if power is False:
            return MediaPlayerState.OFF
        if power is None and self._spec.power_key is not None:
            # Playback says nothing until the bed reports whether it is on.
            return None
        playing = self._reported(self._spec.playing_key, bool)
        if playing is not None:
            return MediaPlayerState.PLAYING if playing else MediaPlayerState.PAUSED
        if power:
            return MediaPlayerState.ON
        # A speaker with no power to report is on while it reports its volume.
        if self._spec.power_key is None and self.volume_level is not None:
            return MediaPlayerState.ON
        return None

    @property
    def volume_level(self) -> float | None:
        spec = self._spec
        level = self._reported(spec.volume_key, int)
        if level is None or not spec.volume_min <= level <= spec.volume_max:
            return None
        return (level - spec.volume_min) / (spec.volume_max - spec.volume_min)

    @property
    def repeat(self) -> RepeatMode | None:
        repeat = self._reported(self._spec.repeat_key, str)
        return RepeatMode(repeat) if repeat in set(RepeatMode) else None

    @property
    def source(self) -> str | None:
        source = self._reported(self._spec.source_key, str)
        return source if source in self._spec.sources else None

    @property
    def sound_mode(self) -> str | None:
        mode = self._reported(self._spec.sound_mode_key, str)
        return mode if mode in self._spec.sound_modes else None

    async def _async_run(
        self, command: Callable[[ControllerMediaPlayerSpec], _Command | None]
    ) -> None:
        """Send the live spec's command; music never interrupts a movement."""

        async def apply(ctrl: BedController) -> None:
            live = next(
                (s for s in ctrl.controller_media_player_specs if s.key == self._spec.key), None
            )
            send = command(live) if live is not None else None
            if send is None:
                raise invalid("option_unavailable")
            await send(ctrl)

        await self._coordinator.async_execute_controller_command(apply, cancel_running=False)

    def _toggle_now(
        self, key: StateKey[bool | None] | None, target: bool, toggle: _Command | None
    ) -> _Command | None:
        """A toggle key, sent only when the bed reports the opposite state.

        Read inside the queued command, after earlier commands and the
        connection, so two requests in a row never toggle twice, even before
        the bed reports the first.
        """
        if toggle is None:
            return None
        if key is None:
            # The bed never reports it: the key is its own play/pause button.
            return toggle
        # A toggle the bed has not reported yet already changed the state.
        current = self._toggled.get(key, self._reported(key, bool))
        if current is None:
            raise invalid("speaker_state_unknown")
        if current is target:
            return _unchanged

        async def send(ctrl: BedController) -> None:
            await toggle(ctrl)
            self._toggled[key] = target

        return send

    async def _async_set_power(self, on: bool) -> None:
        await self._async_run(
            lambda spec: _bind(spec.set_power_fn, on)
            if spec.set_power_fn is not None
            else self._toggle_now(spec.power_key, on, spec.toggle_power_fn)
        )

    async def async_turn_on(self) -> None:
        await self._async_set_power(True)

    async def async_turn_off(self) -> None:
        await self._async_set_power(False)

    async def _async_playback(self, playing: bool) -> None:
        def command(spec: ControllerMediaPlayerSpec) -> _Command | None:
            discrete = spec.play_fn if playing else spec.pause_fn
            return discrete or self._toggle_now(spec.playing_key, playing, spec.play_pause_fn)

        await self._async_run(command)

    async def async_media_play(self) -> None:
        await self._async_playback(True)

    async def async_media_pause(self) -> None:
        await self._async_playback(False)

    async def async_media_play_pause(self) -> None:
        if self._spec.play_pause_fn is None:
            await super().async_media_play_pause()
            return
        await self._async_run(lambda spec: spec.play_pause_fn)

    async def async_media_next_track(self) -> None:
        await self._async_run(lambda spec: spec.next_fn)

    async def async_media_previous_track(self) -> None:
        await self._async_run(lambda spec: spec.previous_fn)

    async def async_set_volume_level(self, volume: float) -> None:
        spec = self._spec
        level = spec.volume_min + round(min(max(volume, 0.0), 1.0) * (spec.volume_max - spec.volume_min))

        def command(live: ControllerMediaPlayerSpec) -> _Command | None:
            if live.set_volume_fn is None or not live.volume_min <= level <= live.volume_max:
                return None
            return _bind(live.set_volume_fn, level)

        await self._async_run(command)

    async def async_volume_up(self) -> None:
        # Without volume keys Home Assistant steps the level instead.
        if self._spec.volume_up_fn is None:
            await super().async_volume_up()
            return
        await self._async_run(lambda spec: spec.volume_up_fn)

    async def async_volume_down(self) -> None:
        if self._spec.volume_down_fn is None:
            await super().async_volume_down()
            return
        await self._async_run(lambda spec: spec.volume_down_fn)

    async def async_set_repeat(self, repeat: RepeatMode) -> None:
        await self._async_run(lambda spec: _bind(spec.set_repeat_fn, repeat.value))

    async def async_select_source(self, source: str) -> None:
        await self._async_run(
            lambda spec: _bind(spec.select_source_fn, source) if source in spec.sources else None
        )

    async def async_select_sound_mode(self, sound_mode: str) -> None:
        await self._async_run(
            lambda spec: (
                _bind(spec.select_sound_mode_fn, sound_mode)
                if sound_mode in spec.sound_modes
                else None
            )
        )
