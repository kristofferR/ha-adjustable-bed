"""Accepted full-source literals through the codec, runtime and public entities."""

from __future__ import annotations

import asyncio
import json
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import pytest

from custom_components.adjustable_bed.beds.vibradorm import froli_setup
from custom_components.adjustable_bed.beds.vibradorm.app import (
    MASSAGE_AUTOMATIC,
    MASSAGE_INDIVIDUAL,
)
from custom_components.adjustable_bed.beds.vibradorm.app_state import VibradormAppMassageIntent
from custom_components.adjustable_bed.beds.vibradorm.froli_setup import async_prepare_froli_pairing
from custom_components.adjustable_bed.button import ControllerActionButton
from custom_components.adjustable_bed.codec import vibradorm as codec
from custom_components.adjustable_bed.const import BED_TYPE_VIBRADORM_APP
from custom_components.adjustable_bed.controller_state import ControllerState
from custom_components.adjustable_bed.number import _number_entities_for
from custom_components.adjustable_bed.profiles.vibradorm import (
    FROLI_MOOD_PALETTE,
    FROLI_QUERY_STAGES,
)
from custom_components.adjustable_bed.switch import _switch_entities_for
from tests.test_froli import make_froli
from tests.test_malouf_app_entities import configure_entity_runtime
from tests.test_vibradorm_vmat import frames

VECTORS = json.loads((Path(__file__).parent / "fixtures/froli-full-vectors.json").read_text())
STATES = ("XMC_STATUS", "OPMODE", "INFO_ID_ARTIKEL", "INFO_ID_NAME", "REV_ID", "REV_STRING", "VARIANT")
pytestmark = pytest.mark.usefixtures("instant_vmat_settle")


@pytest.mark.parametrize("v", [v for v in VECTORS if v["kind"] == "setup"], ids=lambda v: v["id"])
def test_full_setup_parser_preserves_advancement_and_safe_wrapper_failures(v):
    state, payload = v["inputs"]["state"], v["inputs"]["payload"]
    value, advance = codec.froli_setup_response(
        STATES.index(state) if state is not None else None,
        bytes.fromhex(payload) if payload is not None else None,
    )
    expected = v["expected"]
    assert advance is (expected["error"] is None)
    assert value == (str(expected["updates"][state]) if expected["updates"] else None)


@pytest.mark.parametrize("v", [v for v in VECTORS if v["kind"] == "palette"], ids=lambda v: v["id"])
def test_full_independent_palette_literals(v):
    rgb = tuple(FROLI_MOOD_PALETTE.values())[int(v["id"].split("-")[1])]
    assert bytes(rgb).hex() == v["expected"]


@pytest.mark.parametrize("v", [v for v in VECTORS if v["kind"] == "massage"], ids=lambda v: v["id"])
def test_full_massage_settings_history_snapshots_are_distinct_from_off_wire(v):
    m = VibradormAppMassageIntent()
    callbacks = {"auto_on": 7, "auto_off": 8, "indi_on": 9, "indi_off": 10, "head": 5, "foot": 6,
                 "inc1": 1, "dec1": 2, "inc2": 3, "dec2": 4}
    for action in v["inputs"]["actions"]:
        if action.startswith("effect"):
            m.effect = int(action[-1])
            if m.effect:
                m.zones = (m.zones[0] or 1, m.zones[1] or 1)
        elif action.startswith("speed"):
            m.speed = int(action[-1])
        else:
            m.callback(callbacks[action])
    # The accepted fixture is a post-action long-packet state snapshot.
    # Actual Off is independently checked below as the short 0034/1034 packet.
    packet = codec.command(0x1030, bytes((m.effect, m.speed, *m.zones, 0, 0, 0, 0)))
    assert packet.hex() == v["expected"]["frame"]
    assert m.flags == (v["expected"]["head"], v["expected"]["foot"])


@pytest.mark.parametrize("remote", ["02", "03"])
async def test_setup_delivers_all_seven_stages_and_preserves_nul_metadata(remote, monkeypatch):
    # Replies drive this test; the shortened timer fixture can race them on CI.
    monkeypatch.setattr(froli_setup, "FROLI_QUERY_STAGES", FROLI_QUERY_STAGES)
    c = make_froli(remote)
    callbacks = []
    progress = {}
    c.client.start_notify.side_effect = lambda char, cb: callbacks.append((char, cb))
    c.client.read_gatt_char.return_value = b"model\x00"
    replies = (b"\x21\xb3\xff", b"\x21\xb3\xff", b"\x21\xa0\xc8A\x00",
               b"\x21\xa0\xc9", b"\x21\xa0\xcaR1", b"\x21\xa0\xcaR2", b"\x21\xa0\xcc\xff")

    async def write(_char, packet, **kwargs):
        assert kwargs["response"] is False
        index = [s[1] for s in FROLI_QUERY_STAGES].index(packet)
        await asyncio.sleep(0)  # Nordic posts before; it never runs inline.
        callbacks[0][1](callbacks[0][0], bytearray(replies[index]))

    c.client.write_gatt_char.side_effect = write
    result = await async_prepare_froli_pairing(
        c.client, basic=remote == "02", deadline=asyncio.get_running_loop().time() + 1,
        metadata_progress=progress.update,
    )
    assert frames(c) == [s[1].hex() for s in FROLI_QUERY_STAGES]
    assert result.model == "model\x00" and result.main_firmware_article == "A\x00"
    assert progress["xmc_status"] == "255" and progress["opmode"] == "-1"
    assert progress["device_name"] == "" and progress["variant"] == "�"
    assert progress["revision_id"] == "R1" and progress["revision_string"] == "R2"
    before = dict(progress)
    callbacks[0][1](callbacks[0][0], bytearray(b"\x21\xa0\xccLATE"))
    assert progress == before
    c.client.stop_notify.assert_awaited_once()


async def test_setup_does_not_inline_cascade_and_keeps_queued_duplicate_stage():
    c = make_froli()
    callbacks = []
    c.client.start_notify.side_effect = lambda char, cb: callbacks.append((char, cb))
    progress = {}
    first = True

    async def write(_char, packet, **_kwargs):
        nonlocal first
        await asyncio.sleep(0)
        cb = callbacks[0]
        index = [s[1] for s in FROLI_QUERY_STAGES].index(packet)
        if first:
            first = False
            cb[1](cb[0], bytearray(b"\x21\xb3\x01"))
            cb[1](cb[0], bytearray(b"\x21\xb3\x02"))
            assert progress["xmc_status"] == "2"  # Both see the same posted state.
            assert "opmode" not in progress
        else:
            cb[1](cb[0], bytearray(FROLI_QUERY_STAGES[index][2] + b"X"))

    c.client.write_gatt_char.side_effect = write
    await async_prepare_froli_pairing(c.client, basic=False, deadline=asyncio.get_running_loop().time() + 1,
                                     metadata_progress=progress.update)
    assert frames(c)[:3] == ["01b34c01", "01b3f401", "01b3f401"]
    assert set(frames(c)) == {s[1].hex() for s in FROLI_QUERY_STAGES}


@pytest.mark.parametrize("when", ["before_dis", "queued_stage"])
async def test_setup_timer_uses_enqueue_time_and_repeats_current_posted_state(monkeypatch, when):
    c = make_froli()
    callbacks, timers = [], []
    c.client.start_notify.side_effect = lambda char, cb: callbacks.append((char, cb))
    loop = asyncio.get_running_loop()
    call_later = loop.call_later
    monkeypatch.setattr(froli_setup, "FROLI_QUERY_STAGES", FROLI_QUERY_STAGES)

    def schedule(delay, callback, *args, **kwargs):
        if callback.__name__ == "advance":
            timers.append((delay, callback))
            return Mock(spec=asyncio.TimerHandle)
        return call_later(delay, callback, *args, **kwargs)

    async def read(_char):
        if when == "before_dis" and c.client.read_gatt_char.await_count == 1:
            timers[0][1]()
        return b"identity"

    async def write(_char, packet, **_kwargs):
        await asyncio.sleep(0)
        if packet == FROLI_QUERY_STAGES[0][1]:
            timers[0][1]()
            timers[-1][1]()  # Still stage zero: the next request has not started.
        else:
            index = [s[1] for s in FROLI_QUERY_STAGES].index(packet)
            char, cb = callbacks[0]
            cb(char, bytearray(FROLI_QUERY_STAGES[index][2] + b"x"))

    c.client.read_gatt_char.side_effect = read
    c.client.write_gatt_char.side_effect = write
    with patch.object(loop, "call_later", side_effect=schedule):
        if when == "before_dis":
            with pytest.raises(ConnectionError, match="before its first request"):
                await async_prepare_froli_pairing(c.client, basic=False, deadline=loop.time() + 1)
            assert frames(c) == []
        else:
            await async_prepare_froli_pairing(c.client, basic=False, deadline=loop.time() + 1)
            assert frames(c)[:3] == ["01b34c01", "01b3f401", "01b3f401"]
            assert [item[0] for item in timers[:3]] == [2, 1, 1]
        assert timers[0][0] == 2
    c.client.stop_notify.assert_awaited_once()


@pytest.mark.parametrize("failure", ["cancel", "write", "timeout", "subscribe", "subscribe_cancel", "null_dis", "drop"])
async def test_setup_failure_fences_callbacks_and_never_uses_successor_client(failure):
    c, successor = make_froli(), make_froli()
    original = c.client
    callbacks = []
    def subscribe(char, cb):
        callbacks.append((char, cb))
        if failure == "subscribe":
            raise OSError("subscribe failed")
        if failure == "subscribe_cancel":
            raise asyncio.CancelledError

    original.start_notify.side_effect = subscribe
    if failure == "null_dis":
        original.read_gatt_char.return_value = None
    progress = {}

    async def write(*_args, **_kwargs):
        c._coordinator.client = successor.client
        if failure == "cancel":
            raise asyncio.CancelledError
        if failure == "write":
            raise OSError("write failed")
        if failure == "drop":
            original.is_connected = False
            return
        # An issued transport operation settles after the caller's deadline;
        # teardown must wait for it rather than hand off the live wire early.
        await asyncio.sleep(.03)

    original.write_gatt_char.side_effect = write
    expected = asyncio.CancelledError if failure in ("cancel", "subscribe_cancel") else OSError if failure in ("write", "subscribe", "null_dis", "drop") else TimeoutError
    with pytest.raises(expected):
        await async_prepare_froli_pairing(original, basic=False, deadline=asyncio.get_running_loop().time() + .02,
                                         metadata_progress=progress.update)
    before = dict(progress)
    callbacks[0][1](callbacks[0][0], bytearray(b"\x21\xb3\x01"))
    await asyncio.sleep(0)
    assert progress == before
    original.stop_notify.assert_awaited_once()
    successor.client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("remote", ["02", "03"])
async def test_public_mode_switch_entities_restore_history_and_transition_off_first(hass, remote):
    c = make_froli(remote)
    c.profile = replace(c.profile, packet_gap_s=0)
    runtime = configure_entity_runtime(hass, c, BED_TYPE_VIBRADORM_APP)

    async def execute(command, **_kwargs):
        await command(c)

    runtime.async_execute_controller_command = AsyncMock(side_effect=execute)
    switches = {e._spec.state_key: e for e in _switch_entities_for(hass, runtime) if hasattr(e, "_spec")}
    auto, individual = switches[MASSAGE_AUTOMATIC], switches[MASSAGE_INDIVIDUAL]
    for entity in (auto, individual):
        entity.hass = hass
    with patch("custom_components.adjustable_bed.beds.vibradorm.app._PACKET_GAP_S", 0):
        await auto.async_turn_on()
        await c.set_massage_speed(5)
        await c.set_massage_wave("4")
        await auto.async_turn_off()
        assert c._massage.speed == 1 and c._massage.saved_speed == 5
        await auto.async_turn_on()
        assert (c._massage.effect, c._massage.speed, c._massage.zones) == (4, 5, (3, 3))
        before = len(frames(c))
        await individual.async_turn_on()
    delivered = [int(x[:4], 16) & 0x7FFF for x in frames(c)]
    assert delivered[before:] == ([0x34, 0x30] if remote == "02" else [0x1034, 0x1030])
    assert c._massage.flags == (False, False)
    assert auto._spec.assumed_state and individual._spec.assumed_state
    assert auto._spec.card == individual._spec.card
    assert runtime.async_execute_controller_command.await_count == 4
    await c.massage_head_toggle()
    await c.set_massage_zone_level(0, 0)
    assert c._massage.flags == (True, False) and c._massage.zones == (0, 0)
    await individual.async_turn_off()
    await individual.async_turn_on()
    assert c._massage.flags == (True, False) and c._massage.zones == (3, 0)


async def test_failed_second_transition_packet_keeps_delivered_off_intent():
    c = make_froli()
    c.profile = replace(c.profile, packet_gap_s=0)
    await c.set_massage_mode(True, True)
    c.client.write_gatt_char.side_effect = [None, OSError("ON failed")]
    with patch("custom_components.adjustable_bed.beds.vibradorm.app._PACKET_GAP_S", 0), pytest.raises(OSError):
        await c.set_massage_mode(False, True)
    assert c._massage.effect == 0 and c._massage.zones == (0, 0)
    assert c._committed_massage.effect == 0


def massage_entities(hass, remote):
    c = make_froli(remote)
    c.profile = replace(c.profile, packet_gap_s=0)
    runtime = configure_entity_runtime(hass, c, BED_TYPE_VIBRADORM_APP)
    runtime.controller_state = ControllerState()

    def update(*updates):
        for value in updates:
            runtime.controller_state[value.key] = value.value

    c._coordinator.handle_controller_state_updates.side_effect = update
    c._publish_massage()

    async def execute(command, **_kwargs):
        await command(c)

    runtime.async_execute_controller_command = AsyncMock(side_effect=execute)
    switches = {e._spec.state_key: e for e in _switch_entities_for(hass, runtime) if hasattr(e, "_spec")}
    numbers = {e._spec.key: e for e in _number_entities_for(hass, runtime) if hasattr(e, "_spec")}
    stop = ControllerActionButton(runtime, next(s for s in c.controller_button_specs if s.key == "vibradorm_app_massage_off"))
    for entity in (*switches.values(), *numbers.values(), stop):
        entity.hass = hass
    return c, switches, numbers, stop


@pytest.mark.parametrize("remote", ["02", "03"])
async def test_global_stop_from_ha_numbers_clears_active_values_before_speed_write(hass, remote):
    c, switches, numbers, stop = massage_entities(hass, remote)
    head, foot, speed = (numbers[k] for k in (
        "vibradorm_app_massage_zone_1", "vibradorm_app_massage_zone_2", "vibradorm_app_massage_speed",
    ))
    await head.async_set_native_value(2)
    await foot.async_set_native_value(4)
    before = len(frames(c))
    await stop.async_press()
    assert len(frames(c)) == before + 1
    assert (int(frames(c)[-1][:4], 16) & 0x7FFF) == (0x34 if remote == "02" else 0x1034)
    assert (head.native_value, foot.native_value, speed.native_value) == (0, 0, 1)
    assert switches[MASSAGE_AUTOMATIC].is_on is False
    assert switches[MASSAGE_INDIVIDUAL].is_on is False
    await speed.async_set_native_value(3)
    assert bytes.fromhex(frames(c)[-1])[2:] == bytes((0, 3, 0, 0, 0, 0, 0, 0))


async def test_global_stop_after_automatic_off_preserves_history_for_actual_switch(hass):
    c, switches, numbers, stop = massage_entities(hass, "03")
    auto = switches[MASSAGE_AUTOMATIC]
    await auto.async_turn_on()
    await c.set_massage_wave("3")
    await numbers["vibradorm_app_massage_speed"].async_set_native_value(4)
    await auto.async_turn_off()
    await stop.async_press()
    await stop.async_press()
    assert (c._massage.saved_effect, c._massage.saved_speed) == (3, 4)
    await auto.async_turn_on()
    assert auto.is_on is True
    assert (c._massage.effect, c._massage.speed, c._massage.zones) == (3, 4, (3, 3))


@pytest.mark.parametrize("failure", [OSError, asyncio.CancelledError])
async def test_failed_global_stop_does_not_mutate_active_or_saved_intent(hass, failure):
    c, _, numbers, stop = massage_entities(hass, "03")
    await numbers["vibradorm_app_massage_zone_1"].async_set_native_value(2)
    await numbers["vibradorm_app_massage_zone_2"].async_set_native_value(4)
    before = asdict(c._massage)
    c.client.write_gatt_char.side_effect = failure
    with pytest.raises(failure):
        await stop.async_press()
    assert asdict(c._massage) == before
    assert asdict(c._committed_massage) == before


@pytest.mark.parametrize("remote", ["02", "03"])
async def test_explicit_individual_off_owns_published_switch_despite_numeric_history(hass, remote):
    c, switches, numbers, stop = massage_entities(hass, remote)
    individual = switches[MASSAGE_INDIVIDUAL]
    await individual.async_turn_on()
    await numbers["vibradorm_app_massage_zone_1"].async_set_native_value(2)
    await numbers["vibradorm_app_massage_zone_2"].async_set_native_value(4)
    assert c._massage.flags == (False, False)
    assert individual.is_on is True
    await individual.async_turn_off()
    assert individual.is_on is False
    assert c._massage.zones == (2, 4) and c._massage.saved_flags == (False, False)
    await numbers["vibradorm_app_massage_speed"].async_set_native_value(3)
    assert individual.is_on is False
    before = len(frames(c))
    await individual.async_turn_off()
    assert len(frames(c)) == before  # Explicit off is idempotent.

    # A real OFF retains numeric settings; global Stop must not save those
    # inactive numbers over the history already recorded by that OFF.
    await individual.async_turn_on()
    await individual.async_turn_off()
    saved = (c._massage.saved_effect, c._massage.saved_speed,
             c._massage.saved_zones, c._massage.saved_flags)
    await stop.async_press()
    assert (c._massage.saved_effect, c._massage.saved_speed,
            c._massage.saved_zones, c._massage.saved_flags) == saved
    assert (numbers["vibradorm_app_massage_zone_1"].native_value,
            numbers["vibradorm_app_massage_zone_2"].native_value) == (0, 0)
