"""The bed speaker as a media player: its features, state and commands."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.components.media_player import (
    MediaPlayerEntityFeature,
    MediaPlayerState,
    RepeatMode,
)
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed.beds.entity_specs import ControllerMediaPlayerSpec
from custom_components.adjustable_bed.card import CardSection
from custom_components.adjustable_bed.controller_state import StateKey
from custom_components.adjustable_bed.media_player import (
    AdjustableBedMediaPlayer,
    media_player_features,
)

POWER = StateKey[bool | None]("test_speaker_power")
PLAYING = StateKey[bool | None]("test_speaker_playing")
VOLUME = StateKey[int | None]("test_speaker_volume")
REPEAT = StateKey[str | None]("test_speaker_repeat")
SOURCE = StateKey[str | None]("test_speaker_source")


class Speaker:
    """A controller that records what each speaker command sent."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, Any]] = []
        self.controller_media_player_specs: tuple[ControllerMediaPlayerSpec, ...] = ()

    def record(self, name: str, value: Any = None) -> Any:
        async def send(*_args: Any) -> None:
            self.sent.append((name, value if value is not None else _args[1:] or None))

        return send


def player(
    state: dict[Any, Any] | None = None, commands: Any = None, **spec: Any
) -> tuple[AdjustableBedMediaPlayer, Speaker]:
    """A speaker entity over a recording controller and published ``state``.

    ``commands`` maps the recording controller to the spec's command fields.
    """
    bed = Speaker()
    if commands is not None:
        spec |= commands(bed)

    # The coordinator runs one command at a time.
    lock = asyncio.Lock()

    async def execute(command: Any, **_kwargs: Any) -> None:
        async with lock:
            await asyncio.sleep(0)
            await command(bed)

    runtime = SimpleNamespace(
        device_info=None,
        entity_side=None,
        entity_unique_id=lambda key: f"bed_{key}",
        controller_state=state if state is not None else {},
        capability_controller=bed,
        async_execute_controller_command=execute,
    )
    declared = ControllerMediaPlayerSpec("speaker", **spec)
    bed.controller_media_player_specs = (declared,)
    return AdjustableBedMediaPlayer(runtime, declared), bed


def test_features_follow_the_declared_commands() -> None:
    bed = Speaker()
    feature = MediaPlayerEntityFeature
    toggles = ControllerMediaPlayerSpec(
        "speaker", power_key=POWER, toggle_power_fn=bed.record("power"),
        play_pause_fn=bed.record("play_pause"), volume_up_fn=bed.record("up"),
        volume_down_fn=bed.record("down"),
    )
    assert media_player_features(toggles) == (
        feature.TURN_ON | feature.TURN_OFF | feature.PLAY | feature.PAUSE | feature.VOLUME_STEP
    )
    level = ControllerMediaPlayerSpec(
        "speaker", volume_key=VOLUME, volume_max=15, set_volume_fn=bed.record("volume"),
        next_fn=bed.record("next"), sources=("Bluetooth", "USB"),
        select_source_fn=bed.record("source"),
    )
    # Home Assistant steps an absolute level itself.
    assert media_player_features(level) == (
        feature.VOLUME_SET | feature.NEXT_TRACK | feature.SELECT_SOURCE
    )
    # Never media the bed cannot play.
    assert not media_player_features(level) & (feature.PLAY_MEDIA | feature.BROWSE_MEDIA)


@pytest.mark.parametrize(
    "spec",
    [
        {},
        {"volume_key": VOLUME, "volume_max": 0},
        {"power_key": POWER, "set_volume_fn": object()},
        {"power_key": POWER, "sources": ("USB",)},
        {"power_key": POWER, "set_repeat_fn": object()},
        {"power_key": POWER, "volume_up_fn": object()},
        # Power control needs reported power.
        {"volume_key": VOLUME, "volume_max": 15, "set_power_fn": object()},
    ],
)
def test_a_spec_must_report_state_and_pair_its_options_with_a_command(spec: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        ControllerMediaPlayerSpec("speaker", **spec)


@pytest.mark.parametrize(
    ("state", "keys", "expected"),
    [
        ({POWER: False, PLAYING: True}, {"power_key": POWER, "playing_key": PLAYING}, MediaPlayerState.OFF),
        ({POWER: True, PLAYING: True}, {"power_key": POWER, "playing_key": PLAYING}, MediaPlayerState.PLAYING),
        ({PLAYING: False}, {"playing_key": PLAYING}, MediaPlayerState.PAUSED),
        ({POWER: True}, {"power_key": POWER, "playing_key": PLAYING}, MediaPlayerState.ON),
        # Playback says nothing while the declared power is unknown.
        ({PLAYING: False}, {"power_key": POWER, "playing_key": PLAYING}, None),
        # A speaker that reports only its volume is on while the level is known.
        ({VOLUME: 4}, {"volume_key": VOLUME, "volume_max": 15}, MediaPlayerState.ON),
        ({}, {"volume_key": VOLUME, "volume_max": 15}, None),
        # A malformed value is unknown, never a guess.
        ({POWER: "on"}, {"power_key": POWER}, None),
    ],
)
def test_state_shows_only_what_the_bed_reports(
    state: dict[Any, Any], keys: dict[str, Any], expected: MediaPlayerState | None
) -> None:
    entity, _ = player(state, **keys)
    assert entity.state == expected


def test_card_places_the_speaker_in_audio() -> None:
    entity, _ = player({}, power_key=POWER)
    assert entity._card.section is CardSection.AUDIO
    assert entity.translation_key == "speaker"
    assert entity.unique_id == "bed_controller_media_player_speaker"


async def test_volume_maps_the_beds_steps_to_a_level() -> None:
    state: dict[Any, Any] = {VOLUME: 5}
    entity, bed = player(
        state, lambda bed: {"set_volume_fn": bed.record("volume")},
        volume_key=VOLUME, volume_min=1, volume_max=9,
    )
    assert entity.volume_level == 0.5
    await entity.async_set_volume_level(0.3)
    # Home Assistant's step is one of the bed's.
    await entity.async_volume_up()
    state[VOLUME] = 12
    assert entity.volume_level is None
    assert bed.sent == [("volume", (3,)), ("volume", (6,))]


async def test_a_toggle_key_is_sent_only_to_change_the_state() -> None:
    state: dict[Any, Any] = {POWER: True, PLAYING: True}
    entity, bed = player(
        state,
        lambda bed: {"toggle_power_fn": bed.record("power"), "play_pause_fn": bed.record("play_pause")},
        power_key=POWER, playing_key=PLAYING,
    )
    await entity.async_turn_on()
    await entity.async_media_play()
    assert bed.sent == []
    await entity.async_media_pause()
    await entity.async_media_play_pause()
    await entity.async_turn_off()
    assert [name for name, _ in bed.sent] == ["play_pause", "play_pause", "power"]



async def test_an_unknown_state_is_never_toggled_toward_a_guess() -> None:
    entity, bed = player(
        {},
        lambda bed: {"toggle_power_fn": bed.record("power"), "play_pause_fn": bed.record("play_pause")},
        power_key=POWER, playing_key=PLAYING,
    )
    for call in (entity.async_turn_off(), entity.async_media_pause()):
        with pytest.raises(ServiceValidationError):
            await call
    assert bed.sent == []


async def test_a_play_pause_key_without_reported_playback_is_the_beds_button() -> None:
    entity, bed = player(
        {VOLUME: 3}, lambda bed: {"play_pause_fn": bed.record("play_pause")},
        volume_key=VOLUME, volume_max=15,
    )
    await entity.async_media_play()
    await entity.async_media_pause()
    assert [name for name, _ in bed.sent] == ["play_pause", "play_pause"]


async def test_a_toggle_reads_the_state_when_its_command_runs() -> None:
    """Two requests in a row toggle once, even before the bed reports the first."""
    entity, bed = player(
        {POWER: False}, lambda bed: {"toggle_power_fn": bed.record("power")}, power_key=POWER
    )
    await asyncio.gather(entity.async_turn_on(), entity.async_turn_on())
    assert bed.sent == [("power", None)]
    # Turning it back off toggles again.
    await entity.async_turn_off()
    assert len(bed.sent) == 2


async def test_discrete_commands_and_options() -> None:
    entity, bed = player(
        {REPEAT: "one", SOURCE: "USB"},
        lambda bed: {
            "set_power_fn": bed.record("power"),
            "play_fn": bed.record("play"),
            "pause_fn": bed.record("pause"),
            "set_repeat_fn": bed.record("repeat"),
            "select_source_fn": bed.record("source"),
        },
        power_key=POWER, repeat_key=REPEAT, source_key=SOURCE,
        sources=("Bluetooth", "USB"),
    )
    assert (entity.repeat, entity.source) == (RepeatMode.ONE, "USB")
    await entity.async_turn_off()
    await entity.async_media_play()
    await entity.async_set_repeat(RepeatMode.ALL)
    await entity.async_select_source("Bluetooth")
    assert bed.sent == [
        ("power", (False,)),
        ("play", None),
        ("repeat", ("all",)),
        ("source", ("Bluetooth",)),
    ]
    for call in (
        entity.async_select_source("Radio"),
        entity.async_media_next_track(),
    ):
        with pytest.raises(ServiceValidationError):
            await call
