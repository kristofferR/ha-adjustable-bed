"""BedFlex 1.0: frozen bytes, setup, one frame for each press, and the zero gravity save."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import SOURCE_BLUETOOTH
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import _async_ensure_paired_device_registry, const
from custom_components.adjustable_bed.button import ControllerActionButton, _button_entities_for
from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.cover import _cover_entities_for
from custom_components.adjustable_bed.detection import (
    detect_bed_type_detailed,
    detect_new_bed,
    get_bed_type_options,
)
from custom_components.adjustable_bed.fitting_apps import fitting_app_choices
from custom_components.adjustable_bed.paired_coordinator import (
    PairedBedCoordinator,
    entity_runtimes,
)
from custom_components.adjustable_bed.pairing import build_pair_entry_data
from custom_components.adjustable_bed.profile_recommendations import recommend_profile
from custom_components.adjustable_bed.profiles.bedflex import PROFILE
from scripts import wire_inputs
from scripts.wire_snapshot import FakeServices
from tests.bedflex_vectors import FRAMES
from tests.entity_sends import entity_sends, scenario
from tests.form_helpers import complete, form_fields, options_of
from tests.test_detection import _make_service_info
from tests.test_flexispot_delivery import _service_target
from tests.test_setup_routes import _typed
from tests.test_vmatbasic_public import close

BED = const.BED_TYPE_BEDFLEX
FEE9 = "0000fee9-0000-1000-8000-00805f9b34fb"
WRITE = "d44bc439-abfd-45a2-b575-925416129600"
RELEASE = bytes.fromhex("6e01006edd")
NO_VERIFY = patch(
    "custom_components.adjustable_bed.config_flow.AdjustableBedConfigFlow._verification_possible",
    return_value=False,
)


def test_the_richmat_codec_reproduces_every_frozen_frame() -> None:
    assert PROFILE.codes is not None
    codes = {*PROFILE.codes.values(), *(recall for recall, _ in PROFILE.memory)}
    assert {codec.command(code) for code in codes} == set(FRAMES.values())


def test_the_app_list_tells_bedflex_from_ibedflex() -> None:
    found = {
        option["value"]: option["label"]
        for option in get_bed_type_options()
        if "bedflex" in option["label"].lower()
    }
    assert found[BED] == "BedFlex app (adjustable bed)"
    assert "tube mattress" in found[const.BED_TYPE_IBEDFLEX]


async def test_setup_by_app_name_asks_nothing_about_the_bed(
    hass, enable_custom_integrations
) -> None:
    result = await _typed(hass, BED)
    keys = {str(marker.schema) for marker in form_fields(result["data_schema"])}
    assert not keys & {"motor_count", "has_massage", "has_light", const.CONF_MOTOR_PULSE_COUNT}
    with NO_VERIFY:
        result = await complete(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    data = result["data"]
    assert data[const.CONF_BED_TYPE] == BED
    assert data[const.CONF_MOTOR_COUNT] == 2
    assert data[const.CONF_HAS_MASSAGE] is False
    assert data[const.CONF_MOTOR_PULSE_COUNT] == 1


@pytest.mark.parametrize("name", ["QRRM123456", "Sleep base"])
async def test_a_discovered_receiver_can_be_set_up_with_the_app(
    hass, enable_custom_integrations, mock_bluetooth_service_info, name
) -> None:
    """The app lists every name with this service, and setup already asks which app it is."""
    info = mock_bluetooth_service_info
    info.name = info.device.name = info.advertisement.local_name = name
    info.service_uuids, info.manufacturer_data = [FEE9], {}
    result = await hass.config_entries.flow.async_init(
        const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info
    )
    with NO_VERIFY:
        for _ in range(6):
            if result["step_id"] == "richmat_family":
                break
            answer = {"bluetooth_disambiguate": {"bed_type_choice": const.BED_TYPE_RICHMAT}}
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], answer.get(result["step_id"], {})
            )
        assert BED in options_of(result["data_schema"].schema["choice"])
        result = await complete(hass, result, {"richmat_family": {"choice": BED}})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][const.CONF_BED_TYPE] == BED
    assert const.CONF_RICHMAT_REMOTE not in result["data"]


@pytest.mark.parametrize("name", ["QRRM123456", "BURM0001", "Sleep base", "BedFlex"])
def test_detection_never_suggests_the_app(name) -> None:
    """Dozens of apps share the service, and nothing on the bed names this one."""
    info = _make_service_info(name=name, service_uuids=[FEE9])
    for found in (detect_bed_type_detailed(info), detect_new_bed(info)):
        assert BED not in {found.bed_type, *(found.ambiguous_types or ())}
    assert recommend_profile({const.CONF_BED_TYPE: BED}, info, {}) is None


def test_reconfigure_offers_the_app_on_its_service(hass) -> None:
    data = {const.CONF_BED_TYPE: const.BED_TYPE_RICHMAT, CONF_ADDRESS: "AA:BB:CC:DD:EE:01"}
    assert BED in fitting_app_choices(hass, data, [FEE9])
    assert BED not in fitting_app_choices(hass, data, [codec.TRANSPORTS["w2"].service_uuid])


async def test_every_button_of_the_app_is_an_entity() -> None:
    drive = await entity_sends(scenario("bedflex"))
    sent: dict[str, set[bytes]] = {}
    for send in drive.sends:
        assert send.char == WRITE
        sent.setdefault(send.source, set()).add(send.payload)
    for source, row in {
        "cover:back:open": "head_up",
        "cover:back:close": "head_down",
        "cover:legs:open": "feet_up",
        "cover:legs:close": "feet_down",
        "button:preset_flat:press": "flat",
        "button:preset_memory_1:press": "memory_1",
        "button:preset_memory_2:press": "memory_2",
        "button:preset_memory_3:press": "memory_3",
        "button:bedflex_save_zero_g:press": "zero_gravity",
    }.items():
        assert sent.get(source) == {FRAMES[row]}, source
    # Stop lets go of the Head up that ends a running position. The app has no such frame.
    assert set().union(*sent.values()) - {RELEASE} == set(FRAMES.values())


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
    """Connect a bed as its config entry sets it up."""
    created = []

    async def connect(client=None, address="AA:BB:CC:DD:EE:01"):
        entry = MockConfigEntry(
            domain=const.DOMAIN,
            title="BedFlex",
            unique_id=address,
            data={
                CONF_ADDRESS: address,
                CONF_NAME: "Bed",
                const.CONF_BED_TYPE: BED,
                const.CONF_MOTOR_COUNT: 2,
                const.CONF_HAS_MASSAGE: False,
                const.CONF_DISABLE_ANGLE_SENSING: True,
                const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_ALWAYS,
            },
        )
        entry.add_to_hass(hass)
        coordinator = AdjustableBedCoordinator(hass, entry)
        created.append(coordinator)
        client = coordinator._client = client or _client()
        controller = coordinator._controller = await create_controller(
            coordinator, BED, None, client
        )
        await controller.async_on_connect(
            SimpleNamespace(client=client, async_start_notify=AsyncMock())
        )
        coordinator._link_ready = True
        return coordinator, client

    yield connect
    for coordinator in created:
        await close(coordinator)


async def test_the_zero_gravity_key_is_a_save_that_asks_first(hass, link) -> None:
    coordinator, client = await link()
    names = {entity.unique_id for entity in _button_entities_for(hass, coordinator)}
    assert not {name for name in names if "preset_zero_g" in name or "program" in name}
    [save] = [
        entity
        for entity in _button_entities_for(hass, coordinator)
        if isinstance(entity, ControllerActionButton)
    ]
    assert save.unique_id.endswith("bedflex_save_zero_g")
    assert save.extra_state_attributes["requires_confirmation"] is True
    with pytest.raises(ServiceValidationError):
        await save.async_press()
    assert _frames(client) == []
    await save.async_press_confirmed(True)
    assert _frames(client) == [FRAMES["zero_gravity"]]


async def test_a_memory_is_recalled_and_never_saved(hass, link) -> None:
    coordinator, client = await link()
    controller = coordinator.controller
    device = await _service_target(hass, coordinator)
    for confirmed in ({}, {"confirmed": True}):
        with pytest.raises(ServiceValidationError, match="cannot save memory"):
            await hass.services.async_call(
                const.DOMAIN,
                "save_preset",
                {"device_id": [device.id], "preset": 1, **confirmed},
                blocking=True,
            )
    for call in (controller.program_memory, controller.program_memory_confirmed):
        with pytest.raises(ServiceValidationError):
            await call(1)
    for slot in (0, 4):
        with pytest.raises(ServiceValidationError):
            await controller.preset_memory(slot)
    assert _frames(client) == []
    for slot in (1, 2, 3):
        await controller.preset_memory(slot)
    assert _frames(client) == [FRAMES[f"memory_{slot}"] for slot in (1, 2, 3)]


@pytest.mark.parametrize(
    ("properties", "response"),
    [
        (("write",), True),
        (("write", "write-without-response"), True),
        (("write-without-response",), False),
    ],
)
async def test_writes_ask_for_a_response_where_the_bed_allows_it(
    link, properties, response
) -> None:
    coordinator, client = await link(_client(properties))
    await coordinator.controller.preset_flat()
    client.write_gatt_char.assert_awaited_once_with(WRITE, FRAMES["flat"], response=response)


@pytest.mark.parametrize(
    "client", [_client(layout="atlas_lift:n1"), _client(("read",))], ids=["missing", "read_only"]
)
async def test_a_device_without_the_control_channel_is_refused(link, client) -> None:
    with pytest.raises(HomeAssistantError, match="control channel"):
        await link(client)


async def test_a_timed_move_is_refused_before_it_sends_anything(hass, link) -> None:
    """The app never repeats a key, so nothing says how to keep a motor running."""
    coordinator, client = await link()
    device = await _service_target(hass, coordinator)
    with pytest.raises(ServiceValidationError, match="timed movement"):
        await hass.services.async_call(
            const.DOMAIN,
            "timed_move",
            {"device_id": [device.id], "motor": "back", "direction": "up", "duration_ms": 1000},
            blocking=True,
        )
    assert _frames(client) == []


@pytest.mark.parametrize(
    ("press", "stops"),
    [
        # A motor key is one frame that has already ended.
        (lambda ctrl: ctrl.move_back_up(), []),
        (lambda ctrl: ctrl.move_legs_down(), []),
        (lambda ctrl: ctrl.preset_flat(), [FRAMES["head_up"], FRAMES["head_up"], RELEASE]),
        (lambda ctrl: ctrl.preset_memory(3), [FRAMES["head_up"], FRAMES["head_up"], RELEASE]),
        # The app does not say whether this key also moves the bed.
        (lambda ctrl: ctrl.save_zero_g(), [FRAMES["head_up"], FRAMES["head_up"], RELEASE]),
    ],
    ids=["head", "feet", "flat", "memory", "zero_gravity"],
)
async def test_stop_only_acts_while_a_position_may_run(link, press, stops) -> None:
    coordinator, client = await link()
    await coordinator.async_execute_controller_command(press)
    assert len(_frames(client)) == 1
    client.write_gatt_char.reset_mock()
    await coordinator.async_stop_command()
    assert _frames(client) == stops


async def test_a_motor_press_does_not_hide_a_running_position_from_stop(link) -> None:
    """The press is one frame, and the box can miss it."""
    coordinator, client = await link()
    for press in (lambda ctrl: ctrl.preset_flat(), lambda ctrl: ctrl.move_feet_up()):
        await coordinator.async_execute_controller_command(press)
    assert _frames(client) == [FRAMES["flat"], FRAMES["feet_up"]]
    client.write_gatt_char.reset_mock()
    await coordinator.async_stop_command()
    assert _frames(client) == [FRAMES["head_up"], FRAMES["head_up"], RELEASE]


async def test_the_card_presses_a_motor_once_and_sends_no_stop_on_release(hass, link) -> None:
    """Its Stop would answer a Head down with two Head ups while a position may run."""
    children = {
        "left": (await link())[0],
        "right": (await link(address="AA:BB:CC:DD:EE:02"))[0],
    }
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        data=build_pair_entry_data(
            children["left"].entry.data, children["right"].entry.data, name="Pair"
        ),
    )
    pair = PairedBedCoordinator(
        hass, entry, children, connection_mode=const.PAIR_CONNECTION_MODE_CONCURRENT
    )
    entry.add_to_hass(hass)
    _async_ensure_paired_device_registry(hass, entry, pair)
    for runtime in (children["left"], *entity_runtimes(pair)):
        covers = _cover_entities_for(hass, runtime)
        assert [cover.entity_description.key for cover in covers] == ["back", "legs"]
        assert all(cover.extra_state_attributes["single_press"] is True for cover in covers)
