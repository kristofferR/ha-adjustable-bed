"""Bed music, voice volume, bone conduction and Sleep Aid music in both apps.

Frames are the literal AI Bed 5.7.9 / MPE Smart Bedding 5.8.0 writes from
``mpe_bluetooth_command_manager.dart`` and the music, Settings and Sleep Aid
screens that send them.
"""

from __future__ import annotations

import asyncio
from functools import partial, reduce
from operator import xor
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.components.media_player import MediaPlayerEntityFeature as F
from homeassistant.components.media_player import MediaPlayerState
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.ai_bed import controller as bed
from custom_components.adjustable_bed.beds.ai_bed.requests import Request
from custom_components.adjustable_bed.card import CARD_UTILITY
from tests.test_ai_bed_runtime import CREATED as bed_tests_created
from tests.test_ai_bed_runtime import clock as clock
from tests.test_ai_bed_runtime import make, until, written
from tests.test_mpe_v2 import live_controller, receiver

PROBES = ("aa06a9ffff05", "aa04a30d")  # bone conduction, then capabilities
MUSIC_2304 = "bb0f23040101051400000001000c8f"  # playing, repeat one, track 5, volume 20, 12 tracks


def tracked(name, route="305"):
    c, ctrl, _ = make(route, name=name)
    c.handle_controller_state_updates = lambda *updates: c.controller_state.update(
        (update.key, update.value) for update in updates
    )
    return c, ctrl


def specs(ctrl):
    return {
        spec.key: spec
        for spec in (
            *ctrl.controller_switch_specs,
            *ctrl.controller_select_specs,
            *ctrl.controller_number_specs,
            *ctrl.controller_button_specs,
            *ctrl.controller_state_sensor_specs,
            *ctrl.controller_media_player_specs,
        )
    }


def speaker(ctrl, c):
    """The Speaker entity as setup builds it, over the real controller."""
    from custom_components.adjustable_bed.media_player import AdjustableBedMediaPlayer

    callbacks = []

    def subscribe(callback):
        callbacks.append(callback)
        return lambda: callbacks.remove(callback)

    def publish(*updates):
        c.controller_state.update((update.key, update.value) for update in updates)
        for callback in callbacks:
            callback(c.controller_state)

    async def execute(command, **_kwargs):
        await command(ctrl)

    c.handle_controller_state_updates = publish
    runtime = MagicMock(
        capability_controller=ctrl,
        controller=ctrl,
        controller_state=c.controller_state,
        device_info={},
        entity_side=None,
    )
    runtime.entity_unique_id.side_effect = lambda key: f"ai_bed_{key}"
    runtime.register_controller_state_callback.side_effect = subscribe
    runtime.async_execute_controller_command = execute
    (spec,) = ctrl.controller_media_player_specs
    player = AdjustableBedMediaPlayer(runtime, spec)
    player.async_write_ha_state = MagicMock()
    return player


def notify(ctrl, frame):
    ctrl._receive(ctrl._live(), bytes.fromhex(frame))


SETTINGS_QUERY = "aa0741020407ed"  # packages 2, 4 and 7, as opening Settings on M1-M3


def music_reply(playing: bool, track: int, volume: int) -> str:
    """``BB 0F 23 04``: play state, repeat one, track, volume, auto stop on, 12 tracks."""
    body = bytes((0xBB, 0x0F, 0x23, 0x04, int(playing), 1, track, volume, 0, 0, 0, 1, 0, 12))
    return (body + bytes((reduce(xor, body, 0),))).hex()


async def test_music_screen_controls_send_the_app_frames():
    # A name the app never asks for its music reply keeps the blind controls.
    c, ctrl = tracked("MpeV3B-5")
    await ctrl.start_notify()
    entity = specs(ctrl)
    assert not ctrl.controller_media_player_specs
    assert entity["ai_bed_music_track"].options == ("1", "2", "3", "4", "5", "6")
    assert entity["ai_bed_music_repeat"].options == ("one", "all")
    volume = entity["ai_bed_music_volume"]
    assert (volume.native_min_value, volume.native_max_value, volume.native_step) == (0, 31, 1)

    await entity["ai_bed_music"].set_fn(ctrl, True)
    await entity["ai_bed_music"].set_fn(ctrl, False)
    await entity["ai_bed_music_track"].select_fn(ctrl, "6")
    await entity["ai_bed_music_previous"].press_fn(ctrl)
    await entity["ai_bed_music_next"].press_fn(ctrl)
    await entity["ai_bed_music_repeat"].select_fn(ctrl, "one")
    await entity["ai_bed_music_repeat"].select_fn(ctrl, "all")
    await volume.set_fn(ctrl, 31)
    await entity["ai_bed_music_auto_stop"].set_fn(ctrl, True)
    await entity["ai_bed_music_auto_stop"].set_fn(ctrl, False)
    expected = [
        "aa055901f7", "aa055902f4", "aa056306ca", "aa056201cc", "aa056202cf",
        "aa055801f6", "aa055802f5", "aa05601fd0", "aa056101cf", "aa056102cc",
    ]
    assert written(c) == expected
    state = c.controller_state
    assert state[bed.MUSIC_PLAYING] is False
    assert state[bed.MUSIC_TRACK] is None  # skipping leaves the bed's choice unknown
    assert (state[bed.MUSIC_REPEAT], state[bed.MUSIC_VOLUME]) == ("all", 31)
    with pytest.raises(ValueError, match="list"):
        await entity["ai_bed_music_track"].select_fn(ctrl, "7")
    assert len(written(c)) == len(expected)


async def test_speaker_shows_only_what_the_bed_reports():
    c, ctrl = tracked("MpeV3B-5-M2")
    await ctrl.start_notify()
    entity = specs(ctrl)
    # The Speaker replaces the music switch, volume and track keys; the screen's
    # stop switch is hidden on M1-M3 names.
    assert not {"ai_bed_music", "ai_bed_music_volume", "ai_bed_music_previous",
                "ai_bed_music_next", "ai_bed_music_auto_stop"} & entity.keys()
    player = speaker(ctrl, c)
    await player.async_added_to_hass()
    assert player.supported_features == (
        F.PLAY | F.PAUSE | F.NEXT_TRACK | F.PREVIOUS_TRACK | F.VOLUME_SET
    )
    # Each key is followed by the Settings query that asks for the music reply.
    for command, frame in (
        (player.async_media_play, "aa055901f7"),
        (player.async_media_pause, "aa055902f4"),  # the bed's stop key
        (player.async_media_previous_track, "aa056201cc"),
        (player.async_media_next_track, "aa056202cf"),
        (partial(player.async_set_volume_level, 1), "aa05601fd0"),
    ):
        c.client.write_gatt_char.reset_mock()
        await command()
        assert written(c) == [frame, SETTINGS_QUERY]
        # Without a reply nothing is shown.
        assert (player.state, player.volume_level) == (None, None)
    notify(ctrl, music_reply(True, 5, 20))
    assert (player.state, player.volume_level) == (MediaPlayerState.PLAYING, 20 / 31)
    await player.async_media_pause()
    assert player.state is MediaPlayerState.PLAYING  # until the bed says otherwise
    notify(ctrl, music_reply(False, 5, 20))
    assert player.state is MediaPlayerState.PAUSED

    # A reply that arrives while the key is written is what stays shown.
    async def write(_char, packet, response=False):
        if bytes(packet).hex() == "aa056202cf":
            notify(ctrl, music_reply(True, 6, 12))

    c.client.write_gatt_char.side_effect = write
    await player.async_media_next_track()
    assert (player.state, player.volume_level) == (MediaPlayerState.PLAYING, 12 / 31)
    assert c.controller_state[bed.MUSIC_TRACK] == "6"
    ctrl.on_disconnect()
    assert player.state is None


async def test_309_queries_its_track_list_and_reads_music_state():
    c, ctrl = tracked("MpeV3L-9-M1")
    await ctrl.start_notify()
    await ctrl.async_after_connect(MagicMock())
    await until(lambda: "aa054104ea" in written(c))  # package 4, as opening music does
    player = speaker(ctrl, c)
    await player.async_added_to_hass()
    assert player.state is None
    notify(ctrl, MUSIC_2304)
    assert player.state is MediaPlayerState.PLAYING
    assert player.volume_level == 20 / 31
    player.async_write_ha_state.assert_called()
    state = c.controller_state
    assert state[bed.MUSIC_PLAYING] is True
    assert (state[bed.MUSIC_TRACK], state[bed.MUSIC_REPEAT]) == ("5", "one")
    assert (state[bed.MUSIC_VOLUME], state[bed.MUSIC_AUTO_STOP]) == (20, True)
    track = specs(ctrl)["ai_bed_music_track"]
    assert track.options == tuple(str(n) for n in range(1, 13))
    await track.select_fn(ctrl, "12")
    assert written(c)[-1] == "aa05630cc0"
    ctrl.on_disconnect()
    assert state[bed.MUSIC_PLAYING] is None
    assert player.state is None
    # The next connection builds a new controller; the reported list stays,
    # and the bed is asked again for the music state the Speaker shows.
    after = bed.AiBedController(c, "305", "MpeV3L-9-M1")
    bed_tests_created.append(after)
    await after.start_notify()
    await after.async_after_connect(MagicMock())
    await until(lambda: written(c).count("aa054104ea") == 2)
    await specs(after)["ai_bed_music_track"].select_fn(after, "12")
    assert written(c)[-1] == "aa05630cc0"


UP, DOWN = "aa053e0190", "aa053e0293"  # Settings' plus and minus voice volume keys


def voice_reply(volume: int) -> bytes:
    """``BB 0C 23 02``: the schedules, then the voice volume at byte 10."""
    body = bytes.fromhex("bb0c2302071e00080001") + bytes((volume,))
    return body + bytes((reduce(xor, body, 0),))


def answer_settings(
    ctrl, client, volume: int, queries: set[str], *, step: int = 1, stale: bool = False
):
    """A bed that answers its Settings query with its voice volume, and steps it
    by ``step`` within 1-10 for each plus or minus key. ``stale`` puts the reply
    to an earlier query, with the volume before the last key, ahead of each answer."""
    level = [volume]
    before = [volume]

    async def write(_char, packet, response=False):
        frame = bytes(packet).hex()
        if frame in (UP, DOWN):
            before[0] = level[0]
            level[0] = max(1, min(10, level[0] + (step if frame == UP else -step)))
        elif frame in queries and stale:
            ctrl._receive(ctrl._live(), voice_reply(before[0]))
            # The answer comes after the query's own 40 ms write pause.
            asyncio.get_running_loop().call_later(
                0.1, ctrl._receive, ctrl._live(), voice_reply(level[0])
            )
        elif frame in queries:
            ctrl._receive(ctrl._live(), voice_reply(level[0]))

    client.write_gatt_char.side_effect = write
    return level


# Each Settings route's own query: the 305 screen's status, a 309's packages
# 2, 4, 5 and 7, an M name's packages 2, 4 and 7, and the shared V2 page's
# packages 2, 4 and 7 followed by the status.
@pytest.mark.parametrize(
    ("bed_type", "model", "name", "query"),
    [
        (const.BED_TYPE_MPE_V2, "305", "MpeV3B-5", ["aa04228c"]),
        (const.BED_TYPE_MPE_V2, "309", "MpeV3L-9", ["aa084102040507e7"]),
        (const.BED_TYPE_MPE_V2, "307", "MpeV3B-7-M2", ["aa0741020407ed"]),
        (const.BED_TYPE_MPE_V2, "207", "MpeV2L-7-M2", ["aa0741020407ed", "aa04228c"]),
        (const.BED_TYPE_AI_BED, "202", "MpeV2B-2-M1", ["aa0741020407ed", "aa04228c"]),
    ],
)
async def test_voice_prompt_volume_steps_to_the_target_from_what_the_bed_reports(
    bed_type, model, name, query
):
    client, _ = receiver(name=name, model=model)
    c, ctrl = await live_controller(client, model, name, bed_type=bed_type)
    c.handle_controller_state_updates = lambda *updates: c.controller_state.update(
        (update.key, update.value) for update in updates
    )
    try:
        await ctrl.start_notify()
        number = specs(ctrl)["ai_bed_voice_volume"]
        assert (number.native_min_value, number.native_max_value, number.native_step) == (1, 10, 1)
        assert number.card == CARD_UTILITY
        assert number.entity_category is EntityCategory.CONFIG
        assert not number.assumed_state
        level = answer_settings(ctrl, client, 4, {query[0]})
        await number.set_fn(ctrl, 6)
        # Ask, then one key per step, each followed by the query for the new volume.
        assert written(c) == [*query, UP, *query, UP, *query]
        assert level[0] == c.controller_state[bed.VOICE_VOLUME] == 6
        client.write_gatt_char.reset_mock()
        await number.set_fn(ctrl, 5)
        assert written(c) == [*query, DOWN, *query]
        assert level[0] == c.controller_state[bed.VOICE_VOLUME] == 5
    finally:
        await ctrl.stop_keepalive()


async def test_voice_prompt_volume_waits_past_a_reply_to_an_earlier_query():
    """A reply still on its way, with the volume before the key, is not the answer."""
    client, _ = receiver(name="MpeV3B-5", model="305")
    c, ctrl = await live_controller(client, "305", "MpeV3B-5")
    c.handle_controller_state_updates = lambda *updates: c.controller_state.update(
        (update.key, update.value) for update in updates
    )
    try:
        await ctrl.start_notify()
        status = "aa04228c"
        level = answer_settings(ctrl, client, 4, {status}, stale=True)
        await specs(ctrl)["ai_bed_voice_volume"].set_fn(ctrl, 6)
        assert written(c) == [status, UP, status, UP, status]
        assert level[0] == c.controller_state[bed.VOICE_VOLUME] == 6
    finally:
        await ctrl.stop_keepalive()


@pytest.mark.parametrize(
    ("start", "step", "target", "keys", "end"),
    [
        (9, 0, 10, [UP], 9),  # the bed ignores the key, or is at its end
        (4, 2, 7, [UP, UP], 8),  # a bed that steps by two stops past the target
    ],
)
async def test_voice_prompt_volume_stops_when_a_key_does_not_move_it_closer(
    start, step, target, keys, end
):
    client, _ = receiver(name="MpeV3B-5", model="305")
    c, ctrl = await live_controller(client, "305", "MpeV3B-5")
    c.handle_controller_state_updates = lambda *updates: c.controller_state.update(
        (update.key, update.value) for update in updates
    )
    try:
        await ctrl.start_notify()
        status = "aa04228c"
        level = answer_settings(ctrl, client, start, {status}, step=step)
        with patch.object(bed, "_VOICE_REPLY_SECONDS", 0.01):
            await specs(ctrl)["ai_bed_voice_volume"].set_fn(ctrl, target)
        assert written(c) == [status, *(item for key in keys for item in (key, status))]
        assert level[0] == c.controller_state[bed.VOICE_VOLUME] == end
    finally:
        await ctrl.stop_keepalive()


async def test_voice_prompt_volume_ignores_a_level_outside_settings_range():
    """A level outside 1-10 neither shows nor ends the wait for the real answer."""
    client, _ = receiver(name="MpeV3B-5", model="305")
    c, ctrl = await live_controller(client, "305", "MpeV3B-5")
    c.handle_controller_state_updates = lambda *updates: c.controller_state.update(
        (update.key, update.value) for update in updates
    )
    try:
        await ctrl.start_notify()
        status = "aa04228c"
        level = answer_settings(ctrl, client, 4, {status})
        answer = client.write_gatt_char.side_effect

        async def write(char, packet, response=False):
            if bytes(packet).hex() != status:
                await answer(char, packet, response)
                return
            # The real answer follows an out-of-range one.
            ctrl._receive(ctrl._live(), voice_reply(12))
            assert c.controller_state.get(bed.VOICE_VOLUME) != 12
            asyncio.get_running_loop().call_later(
                0.1, ctrl._receive, ctrl._live(), voice_reply(level[0])
            )

        client.write_gatt_char.side_effect = write
        await specs(ctrl)["ai_bed_voice_volume"].set_fn(ctrl, 5)
        assert written(c) == [status, UP, status]
        assert level[0] == c.controller_state[bed.VOICE_VOLUME] == 5
    finally:
        await ctrl.stop_keepalive()


async def test_voice_prompt_volume_refuses_without_a_reported_volume():
    client, _ = receiver(name="MpeV3B-5", model="305")
    c, ctrl = await live_controller(client, "305", "MpeV3B-5")
    try:
        await ctrl.start_notify()
        number = specs(ctrl)["ai_bed_voice_volume"]
        with (
            patch.object(bed, "_VOICE_REPLY_SECONDS", 0.01),
            pytest.raises(HomeAssistantError, match="voice prompt volume"),
        ):
            await number.set_fn(ctrl, 6)
        # Only the query went out: no key without the volume it steps from.
        assert written(c) == ["aa04228c"]
    finally:
        await ctrl.stop_keepalive()


async def test_bone_conduction_needs_the_reported_speaker_and_keeps_the_other_side():
    c, ctrl = tracked("MpeV3B-5E")
    await ctrl.start_notify()
    entity = specs(ctrl)
    left = asyncio.create_task(entity["ai_bed_bone_conduction_left"].set_fn(ctrl, True))
    await until(lambda: written(c)[-1:] == ["aa06a9ffff05"])
    notify(ctrl, "bb07a901000115")  # plugged, left off, right on
    await until(lambda: written(c)[-1:] == ["aa04a30d"])
    notify(ctrl, "bb07a40301041e")  # capability bit 2
    await left
    assert written(c)[-1] == "aa06a9010105"
    assert c.controller_state[bed.BONE_LEFT] is True
    await entity["ai_bed_bone_conduction_right"].set_fn(ctrl, False)
    assert written(c)[-1] == "aa06a9010004"
    assert c.controller_state[bed.BONE_RIGHT] is False


async def test_bone_conduction_refuses_an_unplugged_speaker():
    c, ctrl = tracked("MpeV3B-5E")
    await ctrl.start_notify()
    right = asyncio.create_task(specs(ctrl)["ai_bed_bone_conduction_right"].set_fn(ctrl, True))
    await until(lambda: written(c)[-1:] == ["aa06a9ffff05"])
    notify(ctrl, "bb07a900000114")
    with pytest.raises(ServiceValidationError):
        await right
    assert written(c) == ["aa06a9ffff05"]
    assert c.controller_state[bed.BONE_RIGHT] is None


async def test_bone_conduction_shows_only_after_each_connection_reports_a_speaker():
    c, ctrl = tracked("MpeV3B-5E")
    switch = specs(ctrl)["ai_bed_bone_conduction_left"]
    assert switch.available_fn is not None and not switch.available_fn(ctrl)
    for plugged in (True, False):
        await ctrl.start_notify()
        before = len(written(c))
        await ctrl.async_after_connect(MagicMock())
        # Like opening Settings on an ESP32 receiver.
        await until(lambda start=before: [f for f in written(c)[start:] if f in PROBES] == list(PROBES))
        notify(ctrl, "bb07a40301041e")
        notify(ctrl, "bb07a901000115" if plugged else "bb07a900000114")
        assert switch.available_fn(ctrl) is plugged
        ctrl.on_disconnect()
    assert not switch.available_fn(ctrl)
    # Offline the last reports count; a live link needs its own.
    notify_plugged = "bb07a901000115"
    await ctrl.start_notify()
    notify(ctrl, notify_plugged)
    notify(ctrl, "bb07a40301041e")
    ctrl.on_disconnect()
    assert switch.available_fn(ctrl)
    await ctrl.start_notify()
    notify(ctrl, "bb07a40301041e")  # this connection has no speaker reply yet
    assert not switch.available_fn(ctrl)
    notify(ctrl, notify_plugged)
    assert switch.available_fn(ctrl)


@pytest.mark.parametrize(
    ("music", "frame"),
    [
        ({"music_stop": True, "music_track": 4, "music_volume": 19, "music_minutes": 30},
         "aa0961011e011304cb"),
        ({}, "aa09610200000001c1"),
    ],
)
async def test_sleep_aid_save_writes_music_then_gears(clock, music, frame):
    c, ctrl = tracked("MpeV3L-9")
    await ctrl.start_notify()
    request = Request("sleep_aid", head=2, foot=3, duration=15, **music)
    start = clock[0]
    await ctrl.execute_request(request, await ctrl.prepare_request(request))
    assert written(c) == [frame, "aa0a390f010102030f98"]
    assert clock[0] - start == 5


async def test_sleep_aid_music_needs_every_value_and_the_reported_list():
    _, ctrl = tracked("MpeV3L-9")
    with pytest.raises(ValueError, match="music_track"):
        ctrl.validate_request(Request("sleep_aid", music_stop=True, music_track=1))
    ctrl._coordinator.controller_state[bed.MUSIC_TOTAL] = 10
    with pytest.raises(ValueError, match="10 tracks"):
        ctrl.validate_request(Request(
            "sleep_aid", music_stop=True, music_track=11, music_volume=0, music_minutes=1,
        ))


async def test_sleep_aid_reset_restores_music_before_the_gears(clock):
    c, ctrl = tracked("MpeV3L-9")
    await ctrl.start_notify()
    start = clock[0]
    await specs(ctrl)["ai_bed_sleep_aid_reset"].press_fn(ctrl)
    assert written(c) == ["aa09610200001301d2", "aa0a390f010100000096"]
    assert clock[0] - start == 1.5


# Music on the shared V2 page and the 305 screen. Settings (voice volume,
# Sleep Aid) on the 305 screen, and on the shared page only for M1-M3 names.
@pytest.mark.parametrize(
    ("bed_type", "model", "name", "expected"),
    [
        (const.BED_TYPE_MPE_V2, "201", "MpeV2B-1", set()),
        (const.BED_TYPE_MPE_V2, "202", "MpeV2B-2", {"music", "auto_stop"}),
        (const.BED_TYPE_MPE_V2, "207", "MpeV2L-7-M2", {"speaker", "voice", "sleep_aid"}),
        (const.BED_TYPE_MPE_V2, "305", "MpeV3B-5", {"music", "auto_stop", "voice"}),
        (const.BED_TYPE_MPE_V2, "309", "MpeV3L-9", {"speaker", "auto_stop", "voice", "sleep_aid"}),
        (const.BED_TYPE_MPE_V2, "309", "MpeV3L-9E", {"speaker", "auto_stop", "voice", "sleep_aid", "bone"}),
        (const.BED_TYPE_AI_BED, "203", "MpeV2L-3", set()),
        (const.BED_TYPE_AI_BED, "209", "MpeV2B-9", {"music", "auto_stop"}),
        (const.BED_TYPE_AI_BED, "202", "MpeV2B-2-M1", {"speaker", "voice", "sleep_aid"}),
    ],
)
async def test_audio_follows_each_page_and_name_gate(bed_type, model, name, expected):
    client, _ = receiver(name=name, model=model)
    _, controller = await live_controller(client, model, name, bed_type=bed_type)
    keys = specs(controller).keys()
    found = {
        feature
        for feature, key in (
            ("music", "ai_bed_music"),
            ("speaker", "speaker"),
            ("auto_stop", "ai_bed_music_auto_stop"),
            ("voice", "ai_bed_voice_volume"),
            ("sleep_aid", "ai_bed_sleep_aid_reset"),
            ("bone", "ai_bed_bone_conduction_left"),
        )
        if key in keys
    }
    assert found == expected
    # Names whose bed is asked for its music reply get the Speaker instead
    # of the blind music switch, volume and track keys.
    blind = {"ai_bed_music_previous", "ai_bed_music_next", "ai_bed_music_volume"}
    assert blind <= keys if "music" in expected else not blind & keys
    music = {"ai_bed_music_track", "ai_bed_music_repeat"}
    assert music <= keys if expected & {"music", "speaker"} else not music & keys
    if "sleep_aid" in expected:
        controller.validate_request(Request("sleep_aid"))
    else:
        with pytest.raises(ValueError, match="Sleep Aid"):
            controller.validate_request(Request("sleep_aid"))


async def test_mpe_settings_query_requests_what_its_settings_page_reads():
    name = "MpeV3B-9"
    client, _ = receiver(name=name, model="309")
    _, controller = await live_controller(client, "309", name)
    try:
        await controller.start_notify()
        request = Request("settings_query")
        await controller.execute_request(request, await controller.prepare_request(request))
        # A 309's Settings page queries packages 2, 4, 5 and 7.
        client.write_gatt_char.assert_awaited_once()
        assert client.write_gatt_char.await_args.args[1].hex() == "aa084102040507e7"
    finally:
        await controller.stop_keepalive()


async def test_mpe_309_sleep_aid_and_music_reach_the_bed():
    name = "MpeV3L-9-M3"
    client, control = receiver(name=name, model="309")
    _, controller = await live_controller(client, "309", name)
    try:
        await controller.start_notify()
        await specs(controller)["speaker"].play_fn(controller)
        request = Request(
            "sleep_aid", head=0, foot=0, duration=0,
            music_stop=True, music_track=1, music_volume=0, music_minutes=60,
        )
        await controller.execute_request(request, await controller.prepare_request(request))
        assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
            "aa055901f7", "aa054104ea", "aa0961013c010001ff", "aa0a390f010100000096",
        ]
    finally:
        await controller.stop_keepalive()
