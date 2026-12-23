"""Bevmarks 1.0.3: frozen bytes, setup, both layouts' controls and massage feedback."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.app_profiles import per_side_profile
from custom_components.adjustable_bed.beds.flexispot.controller import LEVELS, MODE, POWER
from custom_components.adjustable_bed.button import ControllerActionButton
from custom_components.adjustable_bed.codec import flexispot as codec
from custom_components.adjustable_bed.const import CONF_BED_TYPE, CONF_PRODUCT_TYPE, DOMAIN
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.light import _light_entities_for
from custom_components.adjustable_bed.profile_recommendations import recommend_profile
from custom_components.adjustable_bed.select import (
    MASSAGE_TIMER_DESCRIPTION,
    AdjustableBedMassageTimerSelect,
)
from custom_components.adjustable_bed.state_keys import MASSAGE_TIMER_MINUTES, UNDER_BED_LIGHTS_ON
from tests.form_helpers import complete, form_fields
from tests.hold_lease_wire import intervals, leased_hold
from tests.test_detection import _make_service_info
from tests.test_flexispot import _Service, frames
from tests.test_flexispot_delivery import _service_target
from tests.test_linx import _Services
from tests.test_setup_routes import _typed

VECTORS = json.loads((Path(__file__).parent / "fixtures/bevmarks_vectors.json").read_text())
FRAMES = {row["id"]: bytes.fromhex(row["expected_bytes"]) for row in VECTORS}


@pytest.mark.parametrize("row", VECTORS, ids=lambda row: row["id"])
def test_flexispot_codec_reproduces_frozen_frame(row) -> None:
    assert codec.frame(row["opcode"], row["key"]).hex() == row["expected_bytes"]


@pytest.fixture
async def target(hass):
    """Connect a bed on one layout, as its config entry sets it up."""
    created = []

    async def connect(layout: str):
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Bevmarks",
            unique_id="AA:BB:CC:45:00:01",
            data={
                CONF_ADDRESS: "AA:BB:CC:45:00:01",
                CONF_NAME: "Bed",
                CONF_BED_TYPE: "bevmarks",
                CONF_PRODUCT_TYPE: layout,
                "motor_count": 2,
                "has_massage": layout == "s5_v2",
                "disable_angle_sensing": True,
                "connection_mode": "always",
            },
        )
        entry.add_to_hass(hass)
        coord = AdjustableBedCoordinator(hass, entry)
        client = SimpleNamespace(
            is_connected=True,
            services=_Services([_Service()]),
            write_gatt_char=AsyncMock(),
            start_notify=AsyncMock(),
            stop_notify=AsyncMock(),
            disconnect=AsyncMock(),
        )
        client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
        coord._client = client
        bed = await create_controller(coord, "bevmarks", "auto", client)
        coord._controller = coord._offline_controller = bed
        await bed.async_discover_capabilities()
        await bed.start_notify()
        coord._ready = True
        created.append(coord)
        return coord, bed, client

    yield connect
    for coord in created:
        await coord.async_shutdown()


def report(bed, *, opcode=0x26, light=2, levels=0x23, minutes=9, mode=1) -> None:
    """Deliver a report. The app checks no CRC, so none is sent."""
    raw = bytearray(20)
    raw[0], raw[2], raw[19] = 0x9B, opcode, 0x9D
    raw[3:7] = bytes((light, levels, minutes, mode))
    raw[8] = 1
    bed._notification(bed._link, raw)


@pytest.mark.parametrize(("layout", "massage"), [("s5_v1", False), ("s5_v2", True)])
async def test_setup_asks_the_layout_and_derives_the_rest(
    hass, enable_custom_integrations, layout, massage
) -> None:
    result = await _typed(hass, "bevmarks")
    assert result["step_id"] == "profile_questions"
    keys = {str(marker.schema) for marker in form_fields(result["data_schema"])}
    assert CONF_PRODUCT_TYPE in keys
    assert not keys & {"motor_count", "has_massage", "has_light"}
    with patch(
        "custom_components.adjustable_bed.config_flow.AdjustableBedConfigFlow._verification_possible",
        return_value=False,
    ):
        result = await complete(hass, result, {"profile_questions": {CONF_PRODUCT_TYPE: layout}})
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_PRODUCT_TYPE] == layout
    assert result["data"]["motor_count"] == 2
    assert result["data"]["has_massage"] is massage
    assert {CONF_PRODUCT_TYPE, "has_massage"} <= per_side_profile("bevmarks", None).keys


def test_new_beds_are_offered_bevmarks_and_configured_beds_are_not_questioned() -> None:
    info = _make_service_info(name="prefixW_LeGe123")
    before = detect_bed_type_detailed(info)
    assert (before.bed_type, before.ambiguous_types) == ("ghostbed", ["flexispot"])
    new = detect_new_bed(info)
    assert (new.bed_type, new.confidence) == (before.bed_type, before.confidence)
    assert new.ambiguous_types == ["flexispot", "bevmarks"]
    # Case-sensitive, and GhostBed's own name is not in this app's filter.
    for name in ("w_lege123", "GhostBed123"):
        result = detect_new_bed(_make_service_info(name=name))
        assert "bevmarks" not in (result.bed_type, *(result.ambiguous_types or ()))
    for bed_type, product in (("flexispot", "eb632"), ("ghostbed", None), ("bevmarks", "s5_v1")):
        data = {CONF_BED_TYPE: bed_type, CONF_PRODUCT_TYPE: product}
        assert recommend_profile(data, info, {}) is None


async def test_memory_buttons_use_the_apps_crossed_slots(target) -> None:
    coord, _bed, client = await target("s5_v2")
    for slot in (1, 2, 3):
        await coord.async_execute_controller_command(lambda c, slot=slot: c.preset_memory(slot))
        await coord.async_execute_controller_command(lambda c, slot=slot: c.program_memory_confirmed(slot))
        assert frames(client)[-2:] == [FRAMES[f"recall_m{slot}"], FRAMES[f"save_m{slot}"]]


@pytest.mark.parametrize(
    ("layout", "saves"),
    [
        ("s5_v1", {"save_anti_snore": "save_snore", "save_reading": "save_read"}),
        (
            "s5_v2",
            {
                "save_anti_snore": "save_snore",
                **{f"program_memory_{slot}": f"save_m{slot}" for slot in (1, 2, 3)},
            },
        ),
    ],
)
async def test_overwriting_buttons_send_nothing_until_confirmed(target, layout, saves) -> None:
    coord, bed, client = await target(layout)
    specs = {spec.key: spec for spec in bed.controller_button_specs}
    expected = {**saves, "restore": "restore"}
    assert {key for key, spec in specs.items() if spec.requires_confirmation} == set(expected)
    for key, frame in expected.items():
        client.write_gatt_char.reset_mock()
        button = ControllerActionButton(coord, specs[key])
        with pytest.raises(ServiceValidationError):
            await button.async_press()
        assert frames(client) == []
        await button.async_press_confirmed(True)
        assert frames(client) == [FRAMES[frame]]


async def test_save_preset_action_needs_confirmation(hass, target) -> None:
    coord, _bed, client = await target("s5_v2")
    device = await _service_target(hass, coord)
    data = {"device_id": [device.id], "preset": 2}
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "save_preset", data, blocking=True)
    assert frames(client) == []
    await hass.services.async_call(
        DOMAIN, "save_preset", {**data, "confirmed": True}, blocking=True
    )
    assert frames(client) == [FRAMES["save_m2"]]


async def test_s5_v1_has_no_massage_memory_or_bed_light(hass, target) -> None:
    coord, bed, client = await target("s5_v1")
    assert not (bed.supports_massage or bed.supports_massage_timer or bed.auto_enable_massage)
    assert bed.memory_slot_count == 0 and bed.supports_preset_reading
    assert not (
        bed.controller_switch_specs or bed.controller_select_specs
        or bed.controller_state_sensor_specs or _light_entities_for(hass, coord)
    )
    for call in (
        bed.massage_off,
        bed.lights_on,
        lambda: bed.massage_step("upper", True),
        lambda: bed.set_mode("mode_1"),
        lambda: bed.set_massage_timer(10),
        lambda: bed.preset_memory(1),
    ):
        with pytest.raises(ServiceValidationError, match="Bevmarks layout"):
            await call()
    report(bed)
    assert POWER not in coord.controller_state
    assert bed.protocol_diagnostics["status"]["light"] == 2
    assert frames(client) == []


async def test_massage_report_drives_the_apps_massage_page(hass, target) -> None:
    coord, bed, _client = await target("s5_v2")
    state = coord.controller_state
    report(bed)
    assert (state[LEVELS["upper"]], state[LEVELS["feet"]]) == (2, 3)
    assert (state[POWER], state[MODE], state[MASSAGE_TIMER_MINUTES]) == (True, "mode_1", 10)
    # The app shows no time while both levels are zero, whatever the bed counts.
    report(bed, opcode=0x27, levels=0, minutes=29, mode=7)
    assert (state[POWER], state[MODE], state[MASSAGE_TIMER_MINUTES]) == (False, None, 0)
    # The longest time stays on the select, whose options are the app's 0 to 59.
    timer = AdjustableBedMassageTimerSelect(
        coord, MASSAGE_TIMER_DESCRIPTION, bed.massage_timer_options, has_off=False
    )
    for reported, shown in ((57, "58 min"), (58, "59 min"), (59, "59 min"), (200, None)):
        report(bed, minutes=reported)
        assert timer.current_option == shown
    # The app reads levels as a signed byte, so this one is on at no known level.
    report(bed, levels=0x9F)
    assert (state[POWER], state[LEVELS["upper"]], state[LEVELS["feet"]]) == (True, None, None)
    # The light byte belongs to no control: diagnostics only.
    bed._notification(bed._link, bytearray(codec.frame(4, 1)))
    assert state.get(UNDER_BED_LIGHTS_ON) is None
    assert not _light_entities_for(hass, coord)
    assert bed.protocol_diagnostics == {
        "layout": "s5_v2",
        "status": {
            "light": 2, "head_massage": -6, "foot_massage": -1, "massage_time": 9, "massage_mode": 1,
        },
    }
    bed.on_disconnect()
    assert state[POWER] is None and state[LEVELS["upper"]] is None


async def test_an_entry_without_a_layout_asks_for_one(target) -> None:
    with pytest.raises(ServiceValidationError, match="S5-V1 or S5-V2"):
        await target("missing")


@pytest.mark.parametrize("axis", ["back", "feet"])
async def test_held_movement_repeats_and_stops_its_own_axis_once(axis) -> None:
    part = "head" if axis == "back" else "foot"

    def hold(controller):
        return controller.move_axis(axis, True)

    held = await leased_hold("bevmarks", hold, end_after_s=2, end="expire")
    motion = [w for w in (*held.held, *held.after) if w.data == FRAMES[f"{part}_up"]]
    assert len(motion) > 5
    assert all(200 <= gap <= 210 for gap in intervals(tuple(motion)))
    assert [w.data for w in held.after if w.data != FRAMES[f"{part}_up"]] == [FRAMES[f"{part}_stop"]]
