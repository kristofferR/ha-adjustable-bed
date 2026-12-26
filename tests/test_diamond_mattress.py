"""Diamond Mattress 17: frozen bytes, setup, both layouts, holds and memory saves."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import SOURCE_BLUETOOTH
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.app_profiles import per_side_profile
from custom_components.adjustable_bed.button import ControllerActionButton, _button_entities_for
from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.pairing import build_pair_entry_data
from custom_components.adjustable_bed.profile_recommendations import recommend_profile
from custom_components.adjustable_bed.profiles.diamond_mattress import PROFILES
from scripts import wire_inputs
from scripts.wire_snapshot import FakeServices
from tests.diamond_mattress_vectors import FRAMES
from tests.entity_sends import entity_sends, scenario
from tests.form_helpers import complete, form_fields, options_of
from tests.hold_lease_wire import intervals, leased_hold
from tests.test_detection import _make_service_info
from tests.test_flexispot_delivery import _service_target
from tests.test_setup_routes import _typed
from tests.test_vmatbasic_public import close

BED = const.BED_TYPE_DIAMOND_MATTRESS
FEE9 = "0000fee9-0000-1000-8000-00805f9b34fb"
WRITE = "d44bc439-abfd-45a2-b575-925416129600"
SCENARIOS = {"af_dm05": "diamond_mattress", "af_dm06": "diamond_mattress:af_dm06"}


@pytest.mark.parametrize("layout", FRAMES)
def test_the_richmat_codec_reproduces_every_frozen_frame(layout) -> None:
    profile = PROFILES[layout]
    codes = {*profile.codes.values(), *(recall for recall, _ in profile.memory)}
    if layout == "af_dm05":
        codes |= {save for _, save in profile.memory}
    assert {codec.command(code) for code in codes} == set(FRAMES[layout].values())


@pytest.mark.parametrize(("layout", "massage"), [("af_dm05", True), ("af_dm06", False)])
async def test_setup_asks_the_layout_and_sets_the_rest(
    hass, enable_custom_integrations, layout, massage
) -> None:
    result = await _typed(hass, BED)
    assert result["step_id"] == "profile_questions"
    keys = {str(marker.schema) for marker in form_fields(result["data_schema"])}
    assert const.CONF_PRODUCT_TYPE in keys
    assert not keys & {"motor_count", "has_massage", "has_light"}
    with patch(
        "custom_components.adjustable_bed.config_flow.AdjustableBedConfigFlow._verification_possible",
        return_value=False,
    ):
        result = await complete(
            hass, result, {"profile_questions": {const.CONF_PRODUCT_TYPE: layout}}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    data = result["data"]
    assert (data[const.CONF_BED_TYPE], data[const.CONF_PRODUCT_TYPE]) == (BED, layout)
    assert data[const.CONF_MOTOR_COUNT] == 2
    assert data[const.CONF_HAS_MASSAGE] is massage
    assert data[const.CONF_MOTOR_PULSE_COUNT] == 7
    assert {const.CONF_PRODUCT_TYPE, const.CONF_HAS_MASSAGE} <= per_side_profile(BED, None).keys


async def test_a_discovered_receiver_can_be_set_up_with_the_app(
    hass, enable_custom_integrations, mock_bluetooth_service_info
) -> None:
    info = mock_bluetooth_service_info
    info.name = info.device.name = info.advertisement.local_name = "QRRM123456"
    info.service_uuids, info.manufacturer_data = [FEE9], {}
    result = await hass.config_entries.flow.async_init(
        const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info
    )
    assert result["step_id"] == "richmat_family"
    # Auto Pilot 2.0, the same maker's mattress app, is not a choice for this receiver.
    assert "auto_pilot_2" not in options_of(result["data_schema"].schema["choice"])
    with patch(
        "custom_components.adjustable_bed.config_flow.AdjustableBedConfigFlow._verification_possible",
        return_value=False,
    ):
        result = await complete(
            hass,
            result,
            {
                "richmat_family": {"choice": "diamond_mattress"},
                "profile_questions": {const.CONF_PRODUCT_TYPE: "af_dm06"},
            },
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    data = result["data"]
    assert (data[const.CONF_BED_TYPE], data[const.CONF_PRODUCT_TYPE]) == (BED, "af_dm06")
    assert const.CONF_RICHMAT_REMOTE not in data


@pytest.mark.parametrize("name", ["QRRM123456", "qrrm123456"])
@pytest.mark.parametrize("uuids", [[], [FEE9]])
@pytest.mark.parametrize("manufacturer", [{}, {const.BEDTECH_MANUFACTURER_ID: b"\x01\x02"}])
def test_only_a_new_bed_is_offered_the_app(name, uuids, manufacturer) -> None:
    info = _make_service_info(
        name=name, service_uuids=uuids, manufacturer_data=manufacturer
    )
    configured = detect_bed_type_detailed(info)
    assert BED not in {configured.bed_type, *(configured.ambiguous_types or ())}
    new = detect_new_bed(info)
    assert new.bed_type == configured.bed_type
    assert BED in new.ambiguous_types
    # The owner's own choice is not questioned, on whichever receiver it is.
    assert recommend_profile({const.CONF_BED_TYPE: BED}, info, {}) is None


@pytest.mark.parametrize("name", ["XQRRM1", "QRR", "Bed"])
def test_other_names_are_not_offered_the_app(name) -> None:
    found = detect_new_bed(_make_service_info(name=name, service_uuids=[FEE9]))
    assert BED not in {found.bed_type, *(found.ambiguous_types or ())}


ENTITIES = {
    "cover:back:open": "head_up",
    "cover:back:close": "head_down",
    "cover:legs:open": "foot_up",
    "cover:legs:close": "foot_down",
    "button:preset_flat:press": "flat",
    "button:preset_tv:press": "tv",
    "button:preset_lounge:press": "lounge",
    "button:preset_zero_g:press": "zero_gravity",
    "button:preset_anti_snore:press": "anti_snore",
    "button:preset_memory_1:press": "m1_recall",
    "button:preset_memory_2:press": "m2_recall",
    "button:toggle_light:press": "light",
    "button:massage_head_toggle:press": "head_massage",
    "button:massage_foot_toggle:press": "foot_massage",
    "button:massage_mode_step:press": "massage_mode",
}


@pytest.mark.parametrize("layout", FRAMES)
async def test_every_button_of_the_layout_is_an_entity(layout) -> None:
    drive = await entity_sends(scenario(SCENARIOS[layout]))
    sent: dict[str, set[bytes]] = {}
    for send in drive.sends:
        assert send.char == WRITE
        sent.setdefault(send.source, set()).add(send.payload)
    frames = FRAMES[layout]
    for source, row in ENTITIES.items():
        assert sent.get(source) == ({frames[row]} if row in frames else None), source
    # Stop lets go of the Head up that ends a running position. The app has no such frame.
    assert set().union(*sent.values()) - {bytes.fromhex("6e01006edd")} == set(frames.values())


def _client(properties=("write", "write-without-response"), *, layout="atlas_lift:w1"):
    gatt = wire_inputs.layouts()[layout]
    gatt = {**gatt, "properties": {**gatt.get("properties", {}), WRITE: list(properties)}}
    client = SimpleNamespace(
        is_connected=True,
        services=FakeServices(gatt),
        write_gatt_char=AsyncMock(),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        disconnect=AsyncMock(),
    )
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    return client


def _frames(client) -> list[bytes]:
    return [call.args[1] for call in client.write_gatt_char.await_args_list]


@pytest.fixture
async def link(hass):
    """Connect a base on one layout, as its config entry sets it up."""
    created = []

    async def connect(layout, client=None, address="AA:BB:CC:DD:EE:01"):
        entry = MockConfigEntry(
            domain=const.DOMAIN,
            title="Diamond Mattress",
            unique_id=address,
            data={
                CONF_ADDRESS: address,
                CONF_NAME: "Bed",
                const.CONF_BED_TYPE: BED,
                const.CONF_PRODUCT_TYPE: layout,
                const.CONF_MOTOR_COUNT: 2,
                const.CONF_HAS_MASSAGE: layout == "af_dm05",
                const.CONF_DISABLE_ANGLE_SENSING: True,
                const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_ALWAYS,
            },
        )
        entry.add_to_hass(hass)
        coordinator = AdjustableBedCoordinator(hass, entry)
        created.append(coordinator)
        client = coordinator._client = client or _client()
        controller = coordinator._controller = await create_controller(coordinator, BED, None, client)
        await controller.async_on_connect(SimpleNamespace(client=client, async_start_notify=AsyncMock()))
        coordinator._link_ready = True
        return coordinator, client

    yield connect
    for coordinator in created:
        await close(coordinator)


async def test_saving_a_memory_asks_first(hass, link) -> None:
    coordinator, client = await link("af_dm05")
    buttons = {
        entity.unique_id.partition("_")[2]: entity
        for entity in _button_entities_for(hass, coordinator)
        if isinstance(entity, ControllerActionButton)
    }
    assert set(buttons) == {"program_memory_1", "program_memory_2"}
    for slot, frame in ((1, "m1_save"), (2, "m2_save")):
        client.write_gatt_char.reset_mock()
        with pytest.raises(ServiceValidationError):
            await buttons[f"program_memory_{slot}"].async_press()
        with pytest.raises(ServiceValidationError):
            await coordinator.controller.program_memory(slot)
        assert _frames(client) == []
        await buttons[f"program_memory_{slot}"].async_press_confirmed(True)
        assert _frames(client) == [FRAMES["af_dm05"][frame]]


@pytest.mark.parametrize("layout", FRAMES)
async def test_the_save_action_follows_the_layout(hass, link, layout) -> None:
    coordinator, client = await link(layout)
    device = await _service_target(hass, coordinator)
    data = {"device_id": [device.id], "preset": 2}
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(const.DOMAIN, "save_preset", data, blocking=True)
    assert _frames(client) == []
    confirmed = {**data, "confirmed": True}
    if layout == "af_dm05":
        await hass.services.async_call(const.DOMAIN, "save_preset", confirmed, blocking=True)
        assert _frames(client) == [FRAMES[layout]["m2_save"]]
        return
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(const.DOMAIN, "save_preset", confirmed, blocking=True)
    with pytest.raises(ServiceValidationError):
        await coordinator.controller.program_memory_confirmed(2)
    names = {entity.unique_id for entity in _button_entities_for(hass, coordinator)}
    assert not {name for name in names if "program" in name or "massage" in name}
    assert _frames(client) == []


async def test_only_the_two_memories_exist(link) -> None:
    coordinator, client = await link("af_dm05")
    for call in (coordinator.controller.preset_memory, coordinator.controller.program_memory_confirmed):
        for slot in (0, 3):
            with pytest.raises(ServiceValidationError):
                await call(slot)
    assert _frames(client) == []


@pytest.mark.parametrize(
    ("properties", "response"),
    [
        (("write",), True),
        (("write-without-response",), False),
        (("write", "write-without-response"), False),
    ],
)
async def test_writes_follow_androids_default_write_type(link, properties, response) -> None:
    coordinator, client = await link("af_dm05", _client(properties))
    await coordinator.controller.preset_flat()
    client.write_gatt_char.assert_awaited_once_with(
        WRITE, FRAMES["af_dm05"]["flat"], response=response
    )


@pytest.mark.parametrize(
    "client", [_client(layout="atlas_lift:n1"), _client(("read",))], ids=["missing", "read_only"]
)
async def test_a_device_without_the_control_channel_is_refused(link, client) -> None:
    with pytest.raises(HomeAssistantError, match="control channel"):
        await link("af_dm05", client)


async def test_an_entry_without_a_layout_asks_for_one(link) -> None:
    with pytest.raises(ServiceValidationError, match="AF-DM05 or AF-DM06"):
        await link("missing")


@pytest.mark.parametrize("end", ["expire", "stop"])
@pytest.mark.parametrize(
    ("move", "frame"), [("move_back_up", "head_up"), ("move_legs_down", "foot_down")]
)
async def test_a_held_motor_repeats_every_150ms_and_release_sends_nothing(end, move, frame) -> None:
    held = await leased_hold(
        "diamond_mattress", lambda ctrl: getattr(ctrl, move)(), end_after_s=2, end=end
    )
    writes = (*held.held, *held.after)
    assert {write.data for write in writes} == {FRAMES["af_dm05"][frame]}
    assert len(writes) == 14 and intervals(writes) == {150}
    assert not held.after


async def test_both_receivers_of_a_split_base_get_the_same_frame(hass, link) -> None:
    sides = {
        side: await link("af_dm06", address=address)
        for side, address in (("left", "AA:BB:CC:DD:EE:01"), ("right", "AA:BB:CC:DD:EE:02"))
    }
    children = {side: coordinator for side, (coordinator, _) in sides.items()}
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        data=build_pair_entry_data(
            children["left"].entry.data, children["right"].entry.data, name="Pair"
        ),
    )
    pair = PairedBedCoordinator(
        hass, entry, children, connection_mode=const.PAIR_CONNECTION_MODE_CONCURRENT
    )
    await pair.async_execute_controller_command(
        lambda ctrl: ctrl.preset_lounge()
    )
    for _, client in sides.values():
        assert _frames(client) == [FRAMES["af_dm06"]["lounge"]]
