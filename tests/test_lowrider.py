"""LowRider setup, Home Assistant controls, replacement and release on the original link."""

import asyncio
from collections import defaultdict
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
from bleak.exc import BleakError
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.bed_traits import reads_positions
from custom_components.adjustable_bed.beds.lowrider import LowRiderController
from custom_components.adjustable_bed.button import BUTTON_DESCRIPTIONS, AdjustableBedButton
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import (
    BED_TYPE_LOWRIDER,
    CONF_BED_TYPE,
    CONF_HAS_MASSAGE,
    CONF_MOTOR_COUNT,
    DOMAIN,
    PAIR_CONNECTION_MODE_SEQUENTIAL,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.cover import AdjustableBedCover, _build_cover_description
from custom_components.adjustable_bed.detection import get_bed_type_options
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.number import AdjustableBedControllerNumber
from custom_components.adjustable_bed.paired_coordinator import (
    PairedBedCoordinator,
    PairedSideProxy,
)
from custom_components.adjustable_bed.paired_devices import child_device_info
from custom_components.adjustable_bed.pairing import build_pair_entry_data
from custom_components.adjustable_bed.services import async_register_services
from custom_components.adjustable_bed.state_keys import MASSAGE_ACTIVE, massage_intensity
from custom_components.adjustable_bed.switch import AdjustableBedControllerSwitch
from tests.entity_sends import entity_sends, scenario
from tests.form_helpers import form_fields, options_of, start_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.lowrider_vectors import FRAMES
from tests.test_config_flow import _patch_gate

ADDRESS = "AA:BB:CC:DD:EE:FF"
SERVICE = "12345678-ff02-1000-8000-00805f9b34fb"
WRITE = "0000c002-0000-1000-8000-00805f9b34fb"
WIRE = {name: bytes.fromhex(frame) for name, frame in FRAMES.items()}


def receiver():
    writer = SimpleNamespace(uuid=WRITE, handle=4, properties=["write", "write-without-response"])
    client = MagicMock(
        address=ADDRESS,
        is_connected=True,
        services=[
            SimpleNamespace(
                uuid="0000ff02-0000-1000-8000-00805f9b34fb",
                characteristics=[
                    SimpleNamespace(uuid=WRITE, handle=2, properties=["write"]),
                ],
            ),
            SimpleNamespace(uuid=SERVICE, characteristics=[writer]),
        ],
        write_gatt_char=AsyncMock(),
        read_gatt_char=AsyncMock(),
        start_notify=AsyncMock(),
    )
    client.disconnect = AsyncMock(side_effect=lambda: setattr(client, "is_connected", False))
    return client, writer


@pytest.mark.parametrize(
    "case",
    [
        "valid",
        "advertised_name",
        "wrong_service",
        "wrong_characteristic",
        "read_only",
        "other_peer",
        "unnamed",
        "still_connected",
    ],
)
async def test_explicit_setup_requires_named_peer_and_last_matching_writer(hass, case):
    assert [row["value"] for row in get_bed_type_options() if "LowRider" in row["label"]] == [
        BED_TYPE_LOWRIDER
    ]
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {"source": SOURCE_USER}
    flow._async_transport_note = AsyncMock(return_value="")
    client, writer = receiver()
    gate = _patch_gate("hci0", -55)
    gate._result[1].name = None if case == "unnamed" else "Bedroom"
    match case:
        case "advertised_name":
            gate._result[1].name = ADDRESS.lower()
        case "wrong_service":
            client.services = [SimpleNamespace(uuid=WRITE, characteristics=[writer])]
        case "wrong_characteristic":
            client.services = client.services[1:]
            writer.uuid = "1234c002-0000-1000-8000-00805f9b34fb"
        case "read_only":
            writer.properties = ["read"]
        case "other_peer":
            client.address = "AA:BB:CC:DD:EE:01"
        case "still_connected":
            client.disconnect.side_effect = None

    form = await start_new_bed(flow, "typed", BED_TYPE_LOWRIDER, address=ADDRESS)
    assert form["step_id"] == "finish_settings"
    with (
        gate,
        patch(
            "bleak_retry_connector.establish_connection", AsyncMock(return_value=client)
        ) as connect,
        patch(
            "custom_components.adjustable_bed.config_flow.async_last_advertised_local_name",
            return_value="Bedroom" if case == "advertised_name" else None,
        ),
        patch(
            "custom_components.adjustable_bed.config_flow.read_ble_device_info", AsyncMock()
        ) as read_info,
    ):
        progress = await flow.async_step_finish_settings({})
        assert progress["type"] is FlowResultType.SHOW_PROGRESS
        task = progress["progress_task"]
        assert task is not None
        await task
        await flow.async_step_setup_progress()
        verify = await flow.async_step_verify_connection()
        assert connect.await_args.kwargs["use_services_cache"] is False
        client.disconnect.assert_awaited()
        client.start_notify.assert_not_awaited()
        client.write_gatt_char.assert_not_awaited()
        read_info.assert_not_awaited()
        if case not in ("valid", "advertised_name"):
            assert "finish" not in options_of(form_fields(verify["data_schema"])["action"])
            return
        result = await flow.async_step_verify_connection({"action": "finish"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    data = result["data"]
    assert data[CONF_ADDRESS] == ADDRESS and data[CONF_BED_TYPE] == BED_TYPE_LOWRIDER
    assert data[CONF_MOTOR_COUNT] == 2 and data[CONF_HAS_MASSAGE] is True
    assert not reads_positions(data)


@pytest.mark.parametrize("sid", ["lowrider", "lowrider:write"])
async def test_lift_and_massage_entities_send_their_own_frames(sid):
    drive = await entity_sends(scenario(sid))
    sent = defaultdict(list)
    for send in drive.sends:
        assert send.char == WRITE
        sent[send.source].append(send.payload)
    assert not drive.failures
    for axis in ("head", "feet"):
        for action, direction in (("open", "up"), ("close", "down")):
            key = f"{axis}_{direction}"
            edges = [WIRE[key], WIRE[f"{key}_release"]]
            assert sent[f"cover:{axis}:{action}"] == edges
            assert sent[f"action:hold_control={key}:1000ms"] == edges
    for preset, command in (
        ("flat", "flat"),
        ("zero_g", "zero_gravity"),
        ("anti_snore", "anti_snore"),
        ("lounge", "lounge"),
    ):
        assert sent[f"button:preset_{preset}:press"] == [WIRE[command]]
    for power in ("on", "off"):
        assert sent[f"switch:controller_switch_massage:{power}"] == [WIRE[f"massage_{power}"]]
    for level, name in enumerate(("off", "low", "medium", "high")):
        assert sent[f"number:controller_number_massage_intensity={level}"] == [
            WIRE[f"massage_{name}"]
        ]


@pytest.fixture
async def bed(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_ADDRESS: ADDRESS, CONF_BED_TYPE: BED_TYPE_LOWRIDER, CONF_HAS_MASSAGE: True},
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    client, writer = receiver()
    coordinator._client = client
    controller = await create_controller(coordinator, BED_TYPE_LOWRIDER, "auto", client)
    assert isinstance(controller, LowRiderController)
    coordinator._controller = controller
    await controller.async_on_connect(
        SimpleNamespace(
            client=client, address=ADDRESS, is_current=lambda: coordinator.client is client
        )
    )
    try:
        with patch.object(coordinator, "async_ensure_connected", AsyncMock(return_value=True)):
            yield coordinator, client, writer
    finally:
        await coordinator.async_shutdown()


async def press(coordinator, key):
    button = AdjustableBedButton(
        coordinator, next(desc for desc in BUTTON_DESCRIPTIONS if desc.key == key)
    )
    button.hass = coordinator.hass
    await button.async_press()


@pytest.mark.parametrize(("name", "seconds"), [("anti_snore", 6), ("zero_g", 20), ("lounge", 15)])
async def test_flat_guard_only_blocks_flat_and_never_schedules_a_write(bed, name, seconds):
    coordinator, client, _ = bed
    with virtual_clock():
        await press(coordinator, f"preset_{name}")
        await asyncio.sleep(seconds - 0.01)
        with pytest.raises(ServiceValidationError, match="Flat"):
            await press(coordinator, "preset_flat")
        await asyncio.sleep(0.02)
        assert client.write_gatt_char.await_count == 1
        await press(coordinator, "preset_flat")
    assert client.write_gatt_char.await_args.args[1] == WIRE["flat"]


@pytest.mark.parametrize("replacement", ["preset_zero_g", "blocked_flat", "feet_up", "stop"])
async def test_replacing_a_submitted_head_raise_settles_before_the_next_action(bed, replacement):
    coordinator, client, writer = bed
    submitted = asyncio.Event()
    settle = asyncio.Event()

    async def write(_writer, data, *, response):
        if data == WIRE["head_up"]:
            submitted.set()
            await settle.wait()

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        if replacement == "blocked_flat":
            await press(coordinator, "preset_lounge")
            client.write_gatt_char.reset_mock()
        move = asyncio.create_task(
            coordinator.async_execute_controller_command(
                lambda ctrl: ctrl.hold_control("head_up", 5000)
            )
        )
        await submitted.wait()
        expected = ["head_up", "pre_release"]
        if replacement == "stop":
            next_action = coordinator.admit_stop_command()
            expected[-1] = "head_up_release"
        elif replacement == "feet_up":
            next_action = asyncio.create_task(
                coordinator.async_execute_controller_command(lambda ctrl: ctrl.move_feet_up())
            )
            expected.extend(["feet_up", "feet_up_release"])
        elif replacement == "blocked_flat":
            next_action = asyncio.create_task(press(coordinator, "preset_flat"))
        else:
            next_action = asyncio.create_task(press(coordinator, replacement))
            expected.append("zero_gravity")
        await asyncio.sleep(0)
        assert client.write_gatt_char.await_count == 1
        settle.set()
        if replacement == "blocked_flat":
            with pytest.raises(ServiceValidationError, match="Flat"):
                await next_action
        else:
            await next_action
        await asyncio.gather(move, return_exceptions=True)
    assert client.write_gatt_char.await_args_list == [
        call(writer, WIRE[name], response=False) for name in expected
    ]


async def test_reconnect_never_receives_a_stale_release(bed):
    coordinator, client, _ = bed
    other, _ = receiver()
    client.write_gatt_char.side_effect = lambda *args, **kwargs: setattr(
        coordinator, "_client", other
    )
    with virtual_clock(), pytest.raises(BedNotConnectedError, match="original"):
        await coordinator.controller.move_head_up()
    with pytest.raises(HomeAssistantError, match="original"):
        await coordinator.controller.move_feet_down()
    other.write_gatt_char.assert_not_awaited()


async def test_massage_switch_and_slider_show_only_successfully_sent_levels(bed):
    coordinator, client, _ = bed
    controller = coordinator.controller
    (switch,) = controller.controller_switch_specs
    await controller.set_massage_intensity("all", 3)
    assert coordinator.controller_state.get(MASSAGE_ACTIVE) is True
    level = massage_intensity("all")
    assert coordinator.controller_state.get(level) == 3
    client.write_gatt_char.side_effect = BleakError("failed")
    with pytest.raises(BleakError):
        await switch.set_fn(controller, False)
    assert coordinator.controller_state.get(level) == 3
    client.write_gatt_char.side_effect = None
    await switch.set_fn(controller, False)
    assert coordinator.controller_state.get(MASSAGE_ACTIVE) is False
    assert coordinator.controller_state.get(level) == 0


@pytest.mark.parametrize("control", ["switch", "level"])
async def test_massage_waits_for_lift_without_interrupting_the_release(bed, control):
    coordinator, client, _ = bed
    submitted = asyncio.Event()
    client.write_gatt_char.side_effect = lambda *args, **kwargs: submitted.set()
    with virtual_clock():
        move = asyncio.create_task(
            coordinator.async_execute_controller_command(lambda ctrl: ctrl.move_head_up())
        )
        await submitted.wait()
        if control == "switch":
            switch = AdjustableBedControllerSwitch(
                coordinator, coordinator.controller.controller_switch_specs[0]
            )
            action = switch.async_turn_on()
        else:
            number = AdjustableBedControllerNumber(
                coordinator, coordinator.controller.controller_number_specs[0]
            )
            action = number.async_set_native_value(1)
        await asyncio.gather(move, action)
    assert [args.args[1] for args in client.write_gatt_char.await_args_list] == [
        WIRE["head_up"],
        WIRE["head_up_release"],
        WIRE["massage_on"],
    ]


async def test_failed_release_blocks_lifts_and_presets_until_stop_retries_on_same_link(bed):
    coordinator, client, _ = bed
    client.write_gatt_char.side_effect = [None, BleakError("failed"), None]
    with virtual_clock(), pytest.raises(BedNotConnectedError, match="original"):
        await coordinator.async_execute_controller_command(lambda ctrl: ctrl.move_head_up())
    with pytest.raises(HomeAssistantError, match="original"):
        await press(coordinator, "preset_lounge")
    with pytest.raises(HomeAssistantError, match="original"):
        await coordinator.async_execute_controller_command(lambda ctrl: ctrl.move_feet_down())
    await coordinator.async_stop_command()
    assert not coordinator.has_failed_hold_release
    assert [args.args[1] for args in client.write_gatt_char.await_args_list] == [
        WIRE["head_up"],
        WIRE["head_up_release"],
        WIRE["head_up_release"],
    ]


@pytest.mark.parametrize("cancelled_press", [False, True])
async def test_stop_retries_the_retained_tap_release_before_pressing_another_key(bed, cancelled_press):
    coordinator, client, _ = bed
    await press(coordinator, "preset_flat")
    release = WIRE["head_up_release"]
    press_result = asyncio.CancelledError() if cancelled_press else None
    client.write_gatt_char.side_effect = [press_result, BleakError("refused"), BleakError("refused"), None]
    error = asyncio.CancelledError if cancelled_press else HomeAssistantError
    with virtual_clock(), pytest.raises(error):
        await coordinator.async_stop_command()
    assert coordinator.has_failed_hold_release
    assert coordinator.reconnect_for_explicit_stop

    await coordinator.async_stop_command()
    assert not coordinator.has_failed_hold_release
    assert [args.args[1] for args in client.write_gatt_char.await_args_list] == [
        WIRE["flat"], WIRE["head_up"], release, release, release,
    ]


async def test_each_preset_timer_can_clear_a_newer_flat_guard(bed):
    coordinator, client, _ = bed
    with virtual_clock():
        await press(coordinator, "preset_anti_snore")
        await asyncio.sleep(1)
        await press(coordinator, "preset_zero_g")
        await asyncio.sleep(5.01)
        await press(coordinator, "preset_flat")
        await asyncio.sleep(15)  # Let the second local timer expire too.
    assert [args.args[1] for args in client.write_gatt_char.await_args_list] == [
        WIRE["anti_snore"],
        WIRE["zero_gravity"],
        WIRE["flat"],
    ]


@pytest.mark.parametrize(
    ("action", "fields", "motion"),
    [
        ("timed_move", {"motor": "feet", "direction": "down", "duration_ms": 750}, "feet_down"),
        ("hold_control", {"control": "head_up", "duration": 0.75}, "head_up"),
        (
            "hold_control",
            {"control": "head_up", "duration": 0.75, "hold_owner": "card", "hold_generation": 1},
            "head_up",
        ),
    ],
)
async def test_registered_actions_measure_from_the_submitted_press(
    hass, bed, action, fields, motion
):
    coordinator, client, writer = bed
    await async_register_services(hass)
    entry = coordinator.entry
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    entry.mock_state(hass, ConfigEntryState.LOADED)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, ADDRESS)}
    )
    times = []

    async def write(_writer, data, *, response):
        times.append(asyncio.get_running_loop().time())
        if data == WIRE[motion]:
            await asyncio.sleep(0.1)

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await hass.services.async_call(
            DOMAIN, action, {"device_id": [device.id], **fields}, blocking=True
        )
    assert client.write_gatt_char.await_args_list == [
        call(writer, WIRE[motion], response=False),
        call(writer, WIRE[f"{motion}_release"], response=False),
    ]
    assert times[1] - times[0] == pytest.approx(0.75)


async def test_sequential_cover_stop_releases_head_up_instead_of_replacing_it(hass, bed):
    left, client, writer = bed
    peer_entry = MockConfigEntry(
        domain=DOMAIN, data={**left.entry.data, CONF_ADDRESS: "AA:BB:CC:DD:EE:02"}
    )
    peer_entry.add_to_hass(hass)
    right = AdjustableBedCoordinator(hass, peer_entry)
    entry = MockConfigEntry(
        domain=DOMAIN, data=build_pair_entry_data(left.entry.data, right.entry.data, name="Pair")
    )
    entry.add_to_hass(hass)
    pair = PairedBedCoordinator(
        hass, entry, {"left": left, "right": right}, connection_mode=PAIR_CONNECTION_MODE_SEQUENTIAL
    )
    registry = dr.async_get(hass)
    registry.async_get_or_create_from_info(
        config_entry_id=entry.entry_id, device_info=pair.device_info
    )
    registry.async_get_or_create_child_from_info(
        config_entry_id=entry.entry_id, device_info=child_device_info(pair, "left")
    )
    head = next(spec for spec in left.controller.motor_control_specs if spec.key == "head")
    cover = AdjustableBedCover(PairedSideProxy(pair, left, "left"), _build_cover_description(head))
    cover.hass = hass
    submitted = asyncio.Event()
    client.write_gatt_char.side_effect = lambda *args, **kwargs: submitted.set()
    try:
        with (
            virtual_clock(),
            patch.object(cover, "async_write_ha_state"),
            patch.object(left, "async_connect", AsyncMock(return_value=True)),
        ):
            move = asyncio.create_task(cover.async_open_cover())
            await submitted.wait()
            await cover.async_stop_cover()
            await move
    finally:
        await right.async_shutdown()
    assert client.write_gatt_char.await_args_list == [
        call(writer, WIRE["head_up"], response=False),
        call(writer, WIRE["head_up_release"], response=False),
    ]
