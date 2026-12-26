"""Froli's accepted artifact subset, through the shared codec and real delivery."""

from __future__ import annotations

import asyncio
import json
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.vibradorm.app import (
    VibradormAppController,
    async_prepare_vibradorm_app_pairing,
)
from custom_components.adjustable_bed.beds.vibradorm.vmat_discovery import parse_vmat_manufacturer
from custom_components.adjustable_bed.codec import vibradorm as codec
from custom_components.adjustable_bed.config_flow import (
    AdjustableBedConfigFlow,
    _vibradorm_app_data,
    _vibradorm_app_errors,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.profiles.vibradorm import (
    FROLI_REMOTES,
    MEMORY,
    STORE,
    validate_vibradorm_app_profile,
)
from custom_components.adjustable_bed.services import async_register_services
from tests.test_vibradorm_vmat import frames, make_vmat

FIXTURES = json.loads((Path(__file__).parent / "fixtures/froli-vectors.json").read_text())
pytestmark = pytest.mark.usefixtures("instant_vmat_settle")


def make_froli(remote="03") -> VibradormAppController:
    selected = FROLI_REMOTES[remote]
    coordinator = make_vmat()._coordinator
    return VibradormAppController(
        coordinator, app_profile="froli", control_type=selected.control_type,
        remote=remote, floor_light=selected.floor_light, rgb=selected.rgb,
        massage=selected.massage, light_extension=selected.light_extension,
    )


@pytest.fixture(autouse=True)
def no_packet_waits(monkeypatch):
    monkeypatch.setattr("custom_components.adjustable_bed.beds.vibradorm.app._PACKET_GAP_S", 0)


@pytest.mark.parametrize("v", FIXTURES["vectors"], ids=lambda v: v["id"])
def test_all_frozen_literals_fit_existing_codec(v):
    """Codec proof includes deferred builders, without exposing them as controls."""
    p = v["inputs"]
    kind, toggle, basic = p["kind"], p.get("toggle", 0), p.get("basic", False)
    uuid = codec.CBI_CHAR_UUID
    if kind == "motor" and basic and p["code"] & 255 != 17:
        uuid, packet = codec.MOTOR_CHAR_UUID, codec.motor(p["code"] & 255)
    elif kind == "motor":
        packet = codec.command(p["code"] | (0x1000 if p["code"] == 17 and p.get("xt") else 0), toggle=toggle)
    elif kind == "stop":
        uuid, packet = (codec.MOTOR_CHAR_UUID, codec.motor(codec.STOP)) if basic else (
            uuid, codec.command(codec.STOP)
        )
    elif kind in ("store", "memory"):
        packet = codec.command(STORE if kind == "store" else MEMORY[p["slot"] - 1], toggle=toggle)
    elif kind == "light":
        if basic and not p.get("xt"):
            uuid, packet = codec.LIGHT_CHAR_UUID, codec.light(p["raw"], p["timer"])
        else:
            packet = codec.command(0x1011 if p.get("xt") and not basic else 0x11,
                                   bytes((p["raw"], p["timer"])), toggle)
    elif kind in ("color", "effect", "effect_speed"):
        parameters = (
            b"\x01\x00" + p["rgb"].to_bytes(3, "big") if kind == "color" else
            bytes((8, p["effect"])) if kind == "effect" else
            bytes((9, 20 - 2 * (p["speed"] + 1)))
        )
        packet = codec.command(0x77 if basic else 0x1077, parameters, toggle)
    elif kind == "mood_toggle":
        packet = codec.command(0x1077, toggle=toggle)
    elif kind == "massage":
        packet = codec.command(0x30 if basic else 0x1030,
                               bytes((p["effect"], p["speed"], p["zone1"], p["zone2"], 0, 0, 0, p["timer"])), toggle)
    elif kind == "massage_enable":
        packet = codec.command(0x34 if basic else 0x1034, bytes((int(p["enabled"]),)), toggle)
    elif kind == "read_register":
        packet = codec.command(0x1B3, bytes((p["address"], p["count"])))
    elif kind == "read_log":
        packet = codec.command(0x1A0, b"\xce" + p["address"].to_bytes(2, "big"))
    elif kind == "sync_status":
        packet = codec.command(0x3D, b"\x3f", toggle)
    else:
        assert kind == "setup"
        literal = bytes.fromhex(p["hex"])
        packet = codec.command(int.from_bytes(literal[:2], "big"), literal[2:])
    assert packet.hex() == v["expected_bytes"]
    assert uuid == v["characteristic"]


@pytest.mark.parametrize("remote", FROLI_REMOTES)
async def test_explicit_remote_reaches_factory_and_only_verified_entities(hass, remote):
    data = _vibradorm_app_data({const.CONF_VIBRADORM_APP_PROFILE: "froli"}, {
        const.CONF_VIBRADORM_VMAT_REMOTE: remote,
    })
    assert _vibradorm_app_errors(data) == {}
    seed = make_froli(remote)
    target = seed._coordinator
    target.hass = hass
    target.entry.data = data
    c = await create_controller(target, const.BED_TYPE_VIBRADORM_APP, "auto", target.client)
    r = FROLI_REMOTES[remote]
    assert c.profile.app_profile == "froli"
    assert c.profile.remote == remote
    assert [spec.key for spec in c.motor_control_specs] == list(r.groups)
    assert c.memory_slot_count == (0 if remote != "03" else 6)
    assert c.supports_lights == r.floor_light
    assert c.supports_massage == r.massage
    assert not c.supports_position_feedback and c.position_number_specs == ()
    assert not c.profile.sync and "sync" not in c.held_control_options
    assert c.supports_head_massage_toggle_control == r.massage
    assert c.profile.packet_gap_s == 0.1
    assert c.light_level_max == (6 if r.light_extension else 8)
    assert len(c.mood_palette) == (18 if r.rgb else 0)
    assert {s.key for s in c.controller_state_sensor_specs} == {
        "vibradorm_app_model", "vibradorm_app_firmware", "vibradorm_app_software"
    }
    assert all("automatic" not in s.key and "individual" not in s.key for s in c.controller_button_specs)
    assert not frames(c)


@pytest.mark.parametrize("remote", [None, "04", "13", True])
def test_no_sibling_remote_or_restored_flags(remote):
    with pytest.raises(ValueError):
        validate_vibradorm_app_profile("froli", 2, remote=remote)


@pytest.mark.parametrize("remote,expected,response", [("00", ["0b", "ff"], True), ("03", ["000b", "00ff"], False)])
async def test_cancelled_hold_uses_fresh_route_specific_release(remote, expected, response):
    c = make_froli(remote)
    c.profile = replace(c.profile, packet_gap_s=0)

    async def cancel_after_delivery(_char, packet, **_kwargs):
        if packet.hex() == expected[0]:
            c._coordinator.cancel_command.set()

    c.client.write_gatt_char.side_effect = cancel_after_delivery
    with pytest.raises(asyncio.CancelledError):
        await c.hold_control("back_up", 1000)
    assert frames(c) == expected
    assert all(call.kwargs["response"] == response for call in c.client.write_gatt_char.call_args_list)


async def test_release_keeps_success_callback_spacing_with_a_fresh_cancel_event():
    c = make_froli()
    await c._write(codec.CBI_CHAR_UUID, codec.command(11))
    # Hold a synthetic deadline so this assertion never depends on how quickly
    # the test runner schedules the next task. No protocol timer is awaited.
    c._next_write_at = asyncio.get_running_loop().time() + 10
    c._coordinator.cancel_command.set()
    with patch("custom_components.adjustable_bed.beds.vibradorm.app.asyncio.sleep", new_callable=AsyncMock) as sleep:
        await c.stop_all()
    assert sleep.await_count == 1
    assert 0 < sleep.await_args.args[0] <= 10
    assert frames(c) == ["000b", "00ff"]


@pytest.mark.parametrize("v", FIXTURES["sequence-vectors"], ids=lambda v: v["id"])
async def test_memory_save_keeps_source_fifth_toggle_assignment(v):
    c = make_froli()
    c.profile = replace(c.profile, packet_gap_s=0)
    c._session.toggle = v["inputs"]["initial_toggle"]
    await c.program_memory(v["inputs"]["slot"])
    assert frames(c) == v["expected_frames"]
    assert c._session.toggle == v["final_toggle"]


@pytest.mark.parametrize("remote,expected", [("01", "c8000a"), ("02", "0011060a"), ("03", "1011060a")])
async def test_floor_uses_froli_level_arithmetic_and_pending_shared_timer(remote, expected):
    c = make_froli(remote)
    await c.set_light_timer("10 min")
    assert not frames(c)
    await c.set_light_level(c.light_level_max)
    assert frames(c) == [expected]
    assert c._session.toggle == 0  # CBI consumes an extra execution toggle.


async def test_basic_mood_toggle_color_effect_speed_and_massage_are_independent():
    c = make_froli("02")
    c.profile = replace(c.profile, packet_gap_s=0)
    await c.execute_app_action("mood_toggle")
    await c.set_mood_color((255, 255, 255))
    await c.set_mood_effect("disco")
    await c.set_mood_speed(8)
    await c.set_massage_wave("2")
    await c.set_massage_speed(3)
    await c.set_massage_zone_level(0, 4)
    await c.set_massage_zone_level(1, 5)
    await c.execute_app_action("massage_off")
    assert frames(c) == [
        "1077", "80770100ffffff", "00770803", "80770902", "00300201010100000000",
        "80300203010100000000", "00300203040100000000", "80300203040500000000", "003400",
    ]
    assert all(call.kwargs["response"] is False for call in c.client.write_gatt_char.call_args_list)


async def test_failed_write_does_not_publish_froli_intent():
    c = make_froli("02")
    c.client.write_gatt_char.side_effect = OSError("lost link")
    original = asdict(c._massage)
    with pytest.raises(OSError):
        await c.set_massage_wave("2")
    assert asdict(c._massage) == original
    with pytest.raises(OSError):
        await c.set_light_level(4)
    assert c._floor_level == 0


@pytest.mark.parametrize("off_fails", [False, True])
async def test_massage_off_resets_active_speed_only_after_success(off_fails):
    c = make_froli("02")
    c.profile = replace(c.profile, packet_gap_s=0)
    await c.set_massage_speed(3)
    if off_fails:
        c.client.write_gatt_char.side_effect = OSError("lost link")
        with pytest.raises(OSError):
            await c.execute_app_action("massage_off")
        assert c._massage.speed == 3
        c.client.write_gatt_char.side_effect = None
    else:
        await c.execute_app_action("massage_off")
        assert c._massage.speed == 1
    await c.set_massage_wave("2")
    assert frames(c)[-1] == ("00300203010100000000" if off_fails else "00300201010100000000")


@pytest.mark.parametrize("effect,minimum", [("0", 0), ("2", 1)])
async def test_zone_number_uses_source_wave_minimum(effect, minimum):
    c = make_froli("02")
    c.profile = replace(c.profile, packet_gap_s=0)
    await c.set_massage_wave(effect)
    await c.set_massage_zone_level(0, 0)
    assert c._massage.zones[0] == minimum


@pytest.mark.parametrize("app,remote", [("caresse", None), ("vmat", "13")])
async def test_raw_rgb_action_rejects_siblings_and_preserves_palette(hass, app, remote):
    from tests.test_vibradorm_app import make_controller

    c = make_vmat(remote) if remote else make_controller(1, app=app, features=True)
    target = c._coordinator
    target.controller = target.capability_controller = c
    target.is_connected = True
    c._mood_intent["palette"] = "#1ba1e2"
    target.async_execute_controller_command = AsyncMock()
    await async_register_services(hass)
    with (
        patch("custom_components.adjustable_bed.services._resolve_sided_targets", return_value=([(target, const.SIDE_BOTH)], [])),
        pytest.raises(ServiceValidationError),
    ):
        await hass.services.async_call(const.DOMAIN, "vibradorm_set_mood_color", {
            "device_id": "bed", "rgb_color": [27, 161, 226],
        }, blocking=True)
    target.async_execute_controller_command.assert_not_awaited()
    with pytest.raises(ValueError):
        await c.set_mood_color((27, 161, 226))
    assert c._mood_intent == {"palette": "#1ba1e2"}
    assert frames(c) == []


async def test_raw_rgb_intent_stays_separate_from_palette_and_effect_state():
    from custom_components.adjustable_bed.beds.vibradorm.app import (
        MOOD_EFFECT_OPTION,
        MOOD_PALETTE_OPTION,
    )

    c = make_froli("02")
    c._mood_intent["palette"] = "old selection"
    c.forward_controller_state_updates = MagicMock()
    await c.set_mood_color((27, 161, 226))
    assert c._mood_intent == {"color": "#1ba1e2"}
    updates = [u for call in c.forward_controller_state_updates.call_args_list for u in call.args]
    assert [(u.key, u.value) for u in updates] == [(MOOD_PALETTE_OPTION, None)]
    assert not any(u.key == MOOD_EFFECT_OPTION for u in updates)


@pytest.mark.parametrize("vector", FIXTURES["palette_vectors"])
async def test_independent_froli_palette_literals_and_raw_rgb_have_distinct_intent(vector):
    for remote in ("02", "03"):
        for toggle in (0, codec.TOGGLE):
            c = make_froli(remote)
            c._session.toggle = toggle
            await c.set_mood_palette(vector["option"])
            word = (0x77 if remote == "02" else 0x1077) | toggle
            assert frames(c) == [f"{word:04x}0100{vector['packet_rgb']}"]
            assert c._mood_intent == {"palette": vector["option"]}


def test_froli_effect_labels_match_frozen_english_resources():
    from custom_components.adjustable_bed.profiles.vibradorm import FROLI_MOOD_EFFECTS

    strings = json.loads((Path(__file__).parents[1] / "custom_components/adjustable_bed/strings.json").read_text())
    labels = strings["entity"]["select"]["vibradorm_app_mood_effect"]["state"]
    assert {key: labels[key] for key in FROLI_MOOD_EFFECTS} == FIXTURES["effect_labels"]


async def test_froli_setup_reads_dis_and_all_verified_stages():
    c = make_froli()
    result = await async_prepare_vibradorm_app_pairing(
        c.client, "froli", 1, remote="03", deadline=asyncio.get_running_loop().time() + 1,
    )
    assert result.model == " identity "
    assert c.client.read_gatt_char.await_count == 3
    assert frames(c) == ["01b34c01", "01b3f401", "01a0c8", "01a0c9", "01a0ca00", "01a0ca", "01a0cc"]
    c.client.start_notify.assert_awaited_once()
    c.client.stop_notify.assert_awaited_once()


@pytest.mark.parametrize("v", [v for v in FIXTURES["repair-vectors"] if v["kind"] == "manufacturer"], ids=lambda v: v["id"])
def test_frozen_manufacturer_vectors_reuse_verified_parser(v):
    # Raw AD stays a test input. HA only provides a company/payload mapping.
    raw, offset, payloads = bytes.fromhex(v["input_hex"]), 0, []
    while offset < len(raw) and raw[offset]:
        length = raw[offset]
        if raw[offset + 1] == 255:
            payloads.append(raw[offset + 2:offset + length + 1])
        offset += length + 1
    fields = parse_vmat_manufacturer(b"".join(payloads) if payloads else None)
    actual = asdict(fields)
    actual["accepted"] = actual.pop("is_vib_device")
    actual["subgroup"] = actual.pop("sgid")
    actual["teach"] = actual.pop("teach_mode")
    assert actual == v["expected"]


async def test_family_picker_asks_only_froli_remote(hass):
    flow = AdjustableBedConfigFlow()
    flow.hass = hass
    flow._manual_data = {const.CONF_BED_TYPE: const.BED_TYPE_VIBRADORM}
    result = await flow.async_step_vibradorm({"choice": "froli"})
    assert {key.schema for key in result["data_schema"].schema} == {const.CONF_VIBRADORM_VMAT_REMOTE}


async def test_unverified_bond_cannot_finish_froli_setup(hass):
    from homeassistant.data_entry_flow import FlowResultType

    from custom_components.adjustable_bed.setup_operation import OperationOutcome, OperationResult

    flow = AdjustableBedConfigFlow()
    flow.hass = hass
    flow.context = {}
    flow._manual_data = _vibradorm_app_data({
        "address": "11:22:33:44:55:66", const.CONF_VIBRADORM_APP_PROFILE: "froli",
    }, {const.CONF_VIBRADORM_VMAT_REMOTE: "00"})
    flow._pairing_result_shown = True
    flow.operation.result = OperationResult(outcome=OperationOutcome.SUCCESS, payload=None)
    result = await flow.async_step_pairing_result({"action": "finish"})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "vmat_bond_required"}


async def test_two_address_profiles_keep_each_froli_remote(hass):
    from homeassistant.data_entry_flow import FlowResultType
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed.config_flow import AdjustableBedOptionsFlow
    from custom_components.adjustable_bed.pairing import build_pair_entry_data

    left = _vibradorm_app_data({
        "address": "11:22:33:44:55:66", const.CONF_BED_TYPE: const.BED_TYPE_VIBRADORM_APP,
        const.CONF_VIBRADORM_APP_PROFILE: "froli",
    }, {const.CONF_VIBRADORM_VMAT_REMOTE: "01"})
    right = _vibradorm_app_data({**left, "address": "22:33:44:55:66:77"}, {
        const.CONF_VIBRADORM_VMAT_REMOTE: "03",
    })
    entry = MockConfigEntry(domain=const.DOMAIN, data=build_pair_entry_data(left, right, name="Beds"))
    entry.add_to_hass(hass)
    flow = AdjustableBedOptionsFlow(entry)
    flow.handler, flow.hass = entry.entry_id, hass
    form = await flow.async_step_settings()
    schema = form["data_schema"]
    assert callable(schema)
    submission = schema({})
    submission[const.CONF_IDLE_DISCONNECT_SECONDS] = 55
    assert (await flow.async_step_settings(submission))["type"] is FlowResultType.CREATE_ENTRY
    assert [side[const.CONF_VIBRADORM_VMAT_REMOTE] for side in entry.data[const.CONF_PAIR_CHILDREN]] == ["01", "03"]


@pytest.mark.parametrize("second_profile", ["froli_no_rgb", "vmat", "caresse"])
async def test_registered_color_action_preflights_every_selected_side(hass, second_profile):
    from tests.test_vibradorm_app import make_controller

    await async_register_services(hass)
    first = make_froli("02")
    second = (
        make_froli("01") if second_profile == "froli_no_rgb" else
        make_vmat("13") if second_profile == "vmat" else
        make_controller(1, features=True)
    )
    targets = []
    for c in (first, second):
        target = c._coordinator
        target.controller = target.capability_controller = c
        target.is_connected = True
        target.name = "Bed"

        async def execute(command, controller=c, **_kwargs):
            await command(controller)

        target.async_execute_controller_command = AsyncMock(side_effect=execute)
        targets.append((target, const.SIDE_BOTH))
    with (
        patch("custom_components.adjustable_bed.services._resolve_sided_targets", return_value=(targets, [])),
        pytest.raises(ServiceValidationError),
    ):
        await hass.services.async_call(const.DOMAIN, "vibradorm_set_mood_color", {
            "device_id": "bed", "rgb_color": [18, 52, 86],
        }, blocking=True)
    assert frames(first) == frames(second) == []
    targets.pop()
    with patch("custom_components.adjustable_bed.services._resolve_sided_targets", return_value=(targets, [])):
        await hass.services.async_call(const.DOMAIN, "vibradorm_set_mood_color", {
            "device_id": "bed", "rgb_color": [18, 52, 86],
        }, blocking=True)
    assert frames(first) == ["00770100123456"]
