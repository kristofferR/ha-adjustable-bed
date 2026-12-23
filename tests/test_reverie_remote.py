"""The accepted Reverie Remote 1.2 Protocol 108 literals and native routes."""

import asyncio
import json
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
from bleak.exc import BleakError
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.reverie.remote import ReverieRemoteController
from custom_components.adjustable_bed.codec import reverie as codec
from custom_components.adjustable_bed.config_flow import (
    AdjustableBedConfigFlow,
    _confident_auto_detect,
)
from custom_components.adjustable_bed.const import (
    BED_TYPE_REVERIE,
    BED_TYPE_REVERIE_REMOTE,
    CONF_BED_TYPE,
    CONF_CONNECTION_MODE,
    DOMAIN,
    REVERIE_CHAR_UUID,
    REVERIE_SERVICE_UUID,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from tests.form_helpers import start_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.test_detection import _make_service_info

VECTORS = json.loads((Path(__file__).parent / "fixtures/reverie_remote_vectors.json").read_text())


@pytest.mark.parametrize("row", VECTORS, ids=lambda row: row["id"])
def test_frozen_vectors(row):
    inputs = row["inputs"]
    payload = list(bytes.fromhex(inputs["literal"])[1:-1])
    match inputs["builder"]:
        case "literal":
            actual = codec.frame(payload)
        case "offset":
            actual = codec.frame(((payload[0] + inputs["offset"]) & 0xFF,))
        case "value":
            actual = codec.frame((payload[0], inputs["value"] & 0xFF))
        case "brightness":
            actual = codec.nightlight_brightness(inputs["progress"])
        case "timeout":
            actual = codec.nightlight_timeout(inputs["seconds"])
        case _:
            pytest.fail(f"Unknown builder {inputs['builder']}")
    assert actual == bytes.fromhex(row["expected_bytes"])


def build_link(properties=("write", "write-without-response", "notify")):
    writer = SimpleNamespace(uuid=REVERIE_CHAR_UUID, handle=3, properties=properties)
    client = MagicMock(
        is_connected=True,
        services=[SimpleNamespace(uuid=REVERIE_SERVICE_UUID, characteristics=[writer])],
        write_gatt_char=AsyncMock(),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        read_gatt_char=AsyncMock(),
    )
    coordinator = MagicMock(
        client=client,
        cancel_command=asyncio.Event(),
        controller_state={},
        connection_generation=1,
        has_failed_hold_release=False,
    )
    controller = ReverieRemoteController(coordinator)
    session = SimpleNamespace(
        client=client,
        is_current=lambda: coordinator.client is client and client.is_connected,
        async_start_notify=controller.start_notify,
    )
    return controller, coordinator, session, writer


def written(client):
    return [call.args[1].hex() for call in client.write_gatt_char.await_args_list]


@pytest.mark.parametrize(
    ("name", "selected"), [("Reverie", True), ("reverie", False), ("Reverie Plus", False)]
)
def test_scanner_suggests_the_app_without_replacing_protocol_108(name, selected):
    result = detect_bed_type_detailed(
        _make_service_info(name=name, service_uuids=[REVERIE_SERVICE_UUID])
    )
    assert result.bed_type == BED_TYPE_REVERIE
    assert _confident_auto_detect(result) == BED_TYPE_REVERIE
    assert (BED_TYPE_REVERIE_REMOTE in (result.ambiguous_types or ())) is selected


async def test_explicit_app_set_up_by_address(hass):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {"source": SOURCE_USER}
    flow._async_transport_note = AsyncMock(return_value="")
    form = await start_new_bed(flow, "typed", BED_TYPE_REVERIE_REMOTE, address="AA:BB:CC:DD:EE:12")
    assert form["step_id"] == "finish_settings"
    with patch.object(flow, "_verification_possible", return_value=False):
        result = await flow.async_step_finish_settings({})
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    assert result["data"][CONF_BED_TYPE] == BED_TYPE_REVERIE_REMOTE


@pytest.mark.parametrize(
    ("properties", "response"),
    [
        (("write",), True),
        (("write-without-response",), False),
        (("write", "write-without-response", "notify"), False),
    ],
)
async def test_captured_writer_and_lift_release(properties, response):
    controller, _, session, writer = build_link(properties)
    await controller.async_on_connect(session)
    client = session.client
    with virtual_clock():
        await controller.move_back_up()
        await controller.hold_control("flat", 500)
        await controller.preset_anti_snore()
    expected = ["550154", "55ffaa", "550550", "55ffaa", "551643"]
    assert client.write_gatt_char.await_args_list == [
        call(writer, bytes.fromhex(payload), response=response) for payload in expected
    ]
    assert client.start_notify.await_count == int("notify" in properties)
    client.read_gatt_char.assert_not_awaited()
    assert not controller.supports_direct_position_control
    assert not controller.position_number_specs


async def test_stop_never_reaches_a_replacement_session():
    controller, coordinator, session, _ = build_link()
    await controller.async_on_connect(session)
    original = session.client
    _, _, replacement, _ = build_link()

    async def replace_after_press(*_args, **_kwargs):
        coordinator.client = replacement.client
        coordinator.cancel_command.set()

    original.write_gatt_char.side_effect = replace_after_press
    with virtual_clock(), pytest.raises(ConnectionError):
        await controller.hold_control("legs_up", 500)
    assert written(original) == ["550257"]
    replacement.client.write_gatt_char.assert_not_awaited()
    coordinator.retain_failed_hold_release.assert_called_once()


@pytest.mark.parametrize("motor_stop", [False, True])
async def test_stop_clears_failed_lift_release_only_after_retry_succeeds(hass, motor_stop):
    _, _, link, _ = build_link()
    client = link.client

    async def disconnect():
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_ADDRESS: "AA:BB:CC:DD:EE:12",
            CONF_BED_TYPE: BED_TYPE_REVERIE_REMOTE,
            CONF_CONNECTION_MODE: "idle",
        },
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    controller = await create_controller(coordinator, BED_TYPE_REVERIE_REMOTE, None, None)
    assert isinstance(controller, ReverieRemoteController)
    coordinator._client = client
    coordinator._controller = controller
    await controller.async_on_connect(SimpleNamespace(
        client=client,
        is_current=lambda: coordinator.client is client and client.is_connected,
        async_start_notify=controller.start_notify,
    ))

    async def stop():
        if motor_stop:
            await coordinator.async_stop_motor(lambda ctrl: ctrl.move_back_stop(), "motor:back")
        else:
            await coordinator.async_stop_command()

    client.write_gatt_char.side_effect = [None, BleakError("release"), BleakError("retry"), None]
    try:
        with (
            virtual_clock(),
            patch.object(coordinator, "async_ensure_connected", AsyncMock(return_value=True)),
        ):
            # One press runs Flat or Zero gravity all the way, and each Stop ends it.
            for recall, frame in ((controller.preset_flat, "550550"), (controller.preset_zero_g, "551540")):
                await coordinator.async_execute_controller_command(lambda _ctrl, recall=recall: recall())
                assert written(client) == [frame]
                await stop()
                assert written(client) == [frame, "55ffaa"]
                client.write_gatt_char.reset_mock()
            client.write_gatt_char.side_effect = [None, BleakError("release"), BleakError("retry"), None]
            with pytest.raises(BleakError):
                await controller.hold_control("back_up", 500)
            assert coordinator.has_failed_hold_release
            recalls = (
                controller.preset_flat,
                controller.preset_zero_g,
                controller.preset_anti_snore,
                *(partial(controller.preset_memory, slot) for slot in range(1, 5)),
            )
            for recall in recalls:
                with pytest.raises(HomeAssistantError) as blocked:
                    await recall()
                assert blocked.value.translation_key == "bed_stop_unconfirmed"
            assert written(client) == ["550154", "55ffaa"]
            with pytest.raises(HomeAssistantError) as err:
                await stop()
            assert err.value.translation_key == "bed_stop_unconfirmed"
            assert coordinator.has_failed_hold_release
            await stop()
            assert not coordinator.has_failed_hold_release
            client.write_gatt_char.side_effect = None
            await coordinator.async_execute_controller_command(lambda ctrl: ctrl.hold_control("back_up", 500))
        assert written(client) == ["550154", "55ffaa", "55ffaa", "55ffaa", "550154", "55ffaa"]

        client.write_gatt_char.side_effect = BleakError("explicit Stop failed")
        with pytest.raises(HomeAssistantError) as err:
            await stop()
        assert err.value.translation_key == "bluetooth_command_failed"
    finally:
        await coordinator.async_shutdown()


async def test_custom_specs_use_the_reconnected_controller():
    original, _, old_session, _ = build_link()
    await original.async_on_connect(old_session)
    buttons = {spec.key: spec for spec in original.controller_button_specs}
    wave = original.controller_select_specs[0]
    back, foot = original.controller_number_specs
    original.on_disconnect()
    old_session.client.is_connected = False

    live, _, session, _ = build_link()
    await live.async_on_connect(session)
    await buttons["reverie_remote_full_body"].press_fn(live)
    await buttons["reverie_remote_flat_massage_off"].press_fn(live)
    await wave.select_fn(live, "2")
    await back.set_fn(live, 25)
    await foot.set_fn(live, 10)

    old_session.client.write_gatt_char.assert_not_awaited()
    assert written(session.client) == [
        "55540a0b", "55530a0c", "550550", "553560", "553560", "554217", "5551191d", "55520a0d",
    ]


async def test_directions_and_auxiliary_writes_match_reported_order():
    controller, _, session, _ = build_link()
    await controller.async_on_connect(session)
    await controller.massage_head_up()
    await controller.controller_select_specs[0].select_fn(controller, "2")
    full_body = next(
        spec
        for spec in controller.controller_button_specs
        if spec.key == "reverie_remote_full_body"
    )
    await full_body.press_fn(controller)
    flatten = next(
        spec
        for spec in controller.controller_button_specs
        if spec.key == "reverie_remote_flat_massage_off"
    )
    await flatten.press_fn(controller)
    back, foot = controller.controller_number_specs
    await back.set_fn(controller, 25)
    await foot.set_fn(controller, 10)
    await controller.lights_toggle()
    await controller.set_light_level(5)
    await controller.set_light_timer("65 min")
    await controller.set_light_level(10)
    await controller.preset_memory(2)
    with pytest.raises(ServiceValidationError):
        await controller.program_memory(2)
    save = next(
        spec for spec in controller.controller_button_specs if spec.key == "program_memory_2"
    )
    assert save.enforce_confirmation and save.confirmed_press_fn is not None
    await save.confirmed_press_fn(controller)
    assert written(session.client) == [
        "553164",
        "550055",
        "553560",
        "554217",
        "55540a0b",
        "55530a0c",
        "550550",
        "553560",
        "5551191d",
        "55520a0d",
        "5555",
        "555a0aeb",
        "555f0f3c",
        "555a7cfe",
        "555f0f3c",
        "551247",
        "552277",
    ]


async def test_requires_the_fixed_service_and_a_writable_characteristic():
    controller, _, session, _ = build_link(("notify",))
    with pytest.raises(BedNotConnectedError):
        await controller.async_on_connect(session)
    session.client.write_gatt_char.assert_not_awaited()
    session.client.start_notify.assert_not_awaited()


async def test_held_massage_releases_once_after_the_requested_duration():
    controller, _, session, _ = build_link()
    await controller.async_on_connect(session)
    times = []

    async def timestamp(*_args, **_kwargs):
        times.append(asyncio.get_running_loop().time())

    session.client.write_gatt_char.side_effect = timestamp
    with virtual_clock():
        await controller.hold_control("massage_foot_down", 400)
    assert written(session.client) == ["553461", "550055"]
    assert times[1] - times[0] == pytest.approx(0.4)
