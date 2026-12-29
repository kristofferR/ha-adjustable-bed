"""Adjustable bed (Lumbar) profile wiring: setup, entities, services and pairs."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS, CONF_NAME, STATE_OFF, STATE_UNAVAILABLE
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import _build_paired_children, const
from custom_components.adjustable_bed.bed_traits import (
    bed_traits,
    bed_type_has_position_feedback,
    default_connection_mode,
)
from custom_components.adjustable_bed.button import _button_entities_for
from custom_components.adjustable_bed.config_flow import (
    _family_rows,
    _motor_count_options,
    _name_rule_setup_name,
)
from custom_components.adjustable_bed.const import (
    ADJUSTABLE_LUMBAR_VARIANTS,
    BED_TYPE_ADJUSTABLE_LUMBAR,
    BED_TYPE_DIAGNOSTIC,
    CONF_BED_TYPE,
    CONF_BLE_DEVICE_NAME,
    CONF_CONNECTION_MODE,
    CONF_DISABLE_ANGLE_SENSING,
    CONF_MOTOR_COUNT,
    CONF_PROTOCOL_VARIANT,
    CONNECTION_MODE_RELEASE,
    DOMAIN,
    OFFLINE_CAPABILITY_SAFE_BED_TYPES,
    SIDE_BOTH,
    VARIANT_AUTO,
    get_motor_pulse_defaults,
    requires_pairing,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type, get_bed_type_options
from custom_components.adjustable_bed.entity_sweep import built_unique_ids
from custom_components.adjustable_bed.errors import BedCommandFailedError
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.runtime_data import entry_runtime
from custom_components.adjustable_bed.services import async_register_services
from custom_components.adjustable_bed.validators import (
    get_variants_for_bed_type,
    is_valid_variant_for_bed_type,
)
from tests.conftest import make_controller_mock
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock
from tests.test_adjustable_lumbar import LONG_ROWS, STAR_ROWS, make_controller, okin_services
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_malouf_app_entities import configure_entity_runtime
from tests.test_paired_setup import _paired_entry_data


@pytest.mark.parametrize(
    ("variant", "stored", "branch"),
    [
        (VARIANT_AUTO, "OKIN-1", "okin"),
        (VARIANT_AUTO, "Star25", "star"),
        (VARIANT_AUTO, None, None),
        ("adjustable_lumbar_okin", "Star25", "okin"),
        ("adjustable_lumbar_star", None, "star"),
    ],
)
async def test_offline_factory_never_reads_the_display_name(variant, stored, branch):
    coordinator = _FactoryCoordinator()
    coordinator.entry.data[CONF_BLE_DEVICE_NAME] = stored
    controller = await create_controller(
        coordinator, BED_TYPE_ADJUSTABLE_LUMBAR, variant, None, device_name="OKIN display"
    )
    assert controller.protocol_diagnostics["adjustable_lumbar_branch"] == branch
    assert {spec.key for spec in controller.motor_control_specs} == {"head", "feet", "lumbar"}


@pytest.mark.parametrize(
    ("live_name", "slots", "timer"),
    [(None, 2, True), ("AA:BB:CC:DD:EE:FF", 2, False), ("STAR252202123", 0, False)],
)
async def test_fixed_star_restores_layout_but_checks_the_live_table(live_name, slots, timer):
    coordinator = _FactoryCoordinator()
    coordinator.entry.data.pop(CONF_BLE_DEVICE_NAME, None)
    coordinator.entry.data["capabilities"] = {
        BED_TYPE_ADJUSTABLE_LUMBAR: {"three_motor_layout": True, "star_5a": True}
    }
    controller = await create_controller(
        coordinator,
        BED_TYPE_ADJUSTABLE_LUMBAR,
        "adjustable_lumbar_star",
        MagicMock() if live_name else None,
        device_name=live_name or "Legacy display name",
    )
    assert controller.memory_slot_count == slots
    assert controller.supports_massage_timer is timer


def test_profile_constants_and_setup_options():
    assert BED_TYPE_ADJUSTABLE_LUMBAR in OFFLINE_CAPABILITY_SAFE_BED_TYPES
    assert bed_traits(BED_TYPE_ADJUSTABLE_LUMBAR).no_angle_feedback
    assert default_connection_mode(BED_TYPE_ADJUSTABLE_LUMBAR) == CONNECTION_MODE_RELEASE
    assert not bed_type_has_position_feedback(BED_TYPE_ADJUSTABLE_LUMBAR, VARIANT_AUTO)
    assert not requires_pairing(BED_TYPE_ADJUSTABLE_LUMBAR)
    assert get_motor_pulse_defaults(BED_TYPE_ADJUSTABLE_LUMBAR) == (10, 100)
    assert _motor_count_options(BED_TYPE_ADJUSTABLE_LUMBAR) == [3]
    assert get_variants_for_bed_type(BED_TYPE_ADJUSTABLE_LUMBAR) == ADJUSTABLE_LUMBAR_VARIANTS
    assert is_valid_variant_for_bed_type(BED_TYPE_ADJUSTABLE_LUMBAR, "adjustable_lumbar_star")
    assert not is_valid_variant_for_bed_type(BED_TYPE_ADJUSTABLE_LUMBAR, "simmons_okin")
    assert BED_TYPE_ADJUSTABLE_LUMBAR in dict(_family_rows())
    assert any(option["value"] == BED_TYPE_ADJUSTABLE_LUMBAR for option in get_bed_type_options())
    assert _name_rule_setup_name(BED_TYPE_ADJUSTABLE_LUMBAR, "Star25") == {
        CONF_BLE_DEVICE_NAME: "Star25"
    }
    assert _name_rule_setup_name(BED_TYPE_ADJUSTABLE_LUMBAR, "AA:BB:CC:DD:EE:FF") == {}


@pytest.mark.parametrize("name", ["OKIN-112233", "Star252201", "SmartBed-1"])
@pytest.mark.parametrize(
    "service", ["6e400001-b5a3-f393-e0a9-e50e24dcca9e", "62741523-52f9-8864-b1ab-3b3a8d65950b"]
)
def test_shared_names_and_services_never_select_the_app(name, service):
    info = MagicMock()
    info.name = name
    info.address = "AA:BB:CC:DD:EE:FF"
    info.service_uuids = [service]
    info.manufacturer_data = {}
    assert detect_bed_type(info) != BED_TYPE_ADJUSTABLE_LUMBAR


async def test_buttons_expose_the_app_surface(hass):
    runtime = configure_entity_runtime(hass, make_controller("OKIN-1"), BED_TYPE_ADJUSTABLE_LUMBAR)
    keys = {
        entity.unique_id.removeprefix("bed_").removesuffix("_left")
        for entity in _button_entities_for(hass, runtime)
    }
    assert {
        "preset_flat",
        "preset_zero_g",
        "preset_lounge",
        "preset_incline",
        "preset_anti_snore",
        "toggle_light",
        "massage_all_off",
        "massage_all_up",
        "massage_all_down",
        "adjustable_lumbar_save_zero_g",
        "adjustable_lumbar_wave_1",
        "adjustable_lumbar_massage_on",
        "adjustable_lumbar_check_massage",
    } <= keys
    assert not {"preset_tv", "preset_memory_1", "program_memory_1", "massage_all_toggle"} & keys


@pytest.mark.parametrize("retain", [True, False])
async def test_app_buttons_follow_the_profile(hass, retain):
    controller = (
        make_controller("OKIN-1")
        if retain
        else make_controller_mock(
            controller_state_sensor_specs=(),
            controller_button_specs=(),
            position_number_specs=(),
        )
    )
    runtime = configure_entity_runtime(
        hass, controller, BED_TYPE_ADJUSTABLE_LUMBAR if retain else BED_TYPE_DIAGNOSTIC
    )
    buttons = {entity.unique_id for entity in _button_entities_for(hass, runtime)}
    assert ("bed_adjustable_lumbar_save_incline_left" in buttons) is retain


def _service_target(profile=BED_TYPE_ADJUSTABLE_LUMBAR, *, controller=None):
    if controller is None:
        controller = make_controller("OKIN-1")
    controller.hold_control = AsyncMock()
    coordinator = MagicMock(spec=AdjustableBedCoordinator)
    coordinator.name = "Lumbar"
    coordinator.bed_type = profile
    coordinator.entry = SimpleNamespace(data={})
    coordinator.controller_side = None
    coordinator.capability_controller = controller

    async def execute(command, **kwargs):
        await command(controller)

    coordinator.async_execute_controller_command = AsyncMock(side_effect=execute)
    return coordinator, controller


@pytest.mark.parametrize(
    ("control", "error"),
    [
        ("save_lounge", None),
        ("massage_stop", "held_control_not_supported"),
        ("tv", "held_control_not_supported"),
    ],
)
async def test_hold_service_preflights_before_writing(hass, control, error):
    await async_register_services(hass)
    coordinator, controller = _service_target()
    call = {"device_id": "bed", "control": control, "duration": 6}
    with patch(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        return_value=([(coordinator, SIDE_BOTH)], []),
    ):
        if error:
            with raises_key(error, ServiceValidationError):
                await hass.services.async_call(DOMAIN, "hold_control", call, blocking=True)
            coordinator.async_execute_controller_command.assert_not_awaited()
        else:
            await hass.services.async_call(DOMAIN, "hold_control", call, blocking=True)
            controller.hold_control.assert_awaited_once_with("save_lounge", 6000)


async def test_hold_service_refuses_a_mixed_selection_before_any_write(hass):
    await async_register_services(hass)
    lumbar, lumbar_controller = _service_target()
    other, _ = _service_target("okin_64bit")
    other.controller_side = None
    other.capability_controller = SimpleNamespace(
        held_control_options=(),
        held_control_options_require_live=False,
        requires_disconnected_transport=False,
        requires_connection_reset=False,
    )
    with (
        patch(
            "custom_components.adjustable_bed.services._resolve_sided_targets",
            return_value=([(lumbar, SIDE_BOTH), (other, SIDE_BOTH)], []),
        ),
        raises_key("held_controls_not_supported", ServiceValidationError),
    ):
        await hass.services.async_call(
            DOMAIN,
            "hold_control",
            {"device_id": ["a", "b"], "control": "flat", "duration": 1},
            blocking=True,
        )
    lumbar.async_execute_controller_command.assert_not_awaited()
    lumbar_controller.hold_control.assert_not_awaited()


def _side(address: str, variant: str) -> dict[str, object]:
    return {
        CONF_ADDRESS: address,
        CONF_NAME: address,
        CONF_BED_TYPE: BED_TYPE_ADJUSTABLE_LUMBAR,
        CONF_PROTOCOL_VARIANT: variant,
        CONF_MOTOR_COUNT: 3,
        CONF_DISABLE_ANGLE_SENSING: True,
    }


@pytest.fixture
def star_client(mock_bleak_client: MagicMock) -> MagicMock:
    def char(uuid: str, handle: int, *props: str) -> MagicMock:
        return MagicMock(uuid=uuid, handle=handle, properties=list(props), descriptors=[])

    nus = MagicMock(uuid="6e400001-b5a3-f393-e0a9-e50e24dcca9e", handle=0)
    nus.characteristics = [
        char("6e400002-b5a3-f393-e0a9-e50e24dcca9e", 1, "write-without-response"),
        char("6e400003-b5a3-f393-e0a9-e50e24dcca9e", 2, "notify"),
    ]
    info = MagicMock(uuid="0000180a-0000-1000-8000-00805f9b34fb", handle=3)
    info.characteristics = [char("00002a29-0000-1000-8000-00805f9b34fb", 4, "read")]
    mock_bleak_client.services.__iter__ = lambda self: iter([nus, info])
    mock_bleak_client.services.__len__ = lambda self: 2
    mock_bleak_client.read_gatt_char = AsyncMock(return_value=bytearray(b"STAR"))
    return mock_bleak_client


@pytest.mark.usefixtures("mock_coordinator_connected")
async def test_connection_reads_the_manufacturer_once_and_persists_the_raw_name(
    hass, star_client: MagicMock, mock_async_ble_device_from_address: MagicMock
) -> None:
    mock_async_ble_device_from_address.return_value.name = "Star252201"
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_ADDRESS: "AA:BB:CC:DD:EE:FF",
            CONF_NAME: "Bedroom",
            CONF_BED_TYPE: BED_TYPE_ADJUSTABLE_LUMBAR,
            CONF_PROTOCOL_VARIANT: VARIANT_AUTO,
            CONF_MOTOR_COUNT: 3,
            CONF_DISABLE_ANGLE_SENSING: True,
        },
        unique_id="AA:BB:CC:DD:EE:FF",
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    with patch("asyncio.sleep", new=AsyncMock()):
        assert await coordinator.async_connect()
    assert coordinator.controller.table == "35_22_01"
    # The generic Device Information pass is skipped: one app read only.
    assert star_client.read_gatt_char.await_count == 1
    assert entry.data[CONF_BLE_DEVICE_NAME] == "Star252201"
    await coordinator.async_disconnect()


def _paired_star_entry(hass, bed_type, name, product):
    data = _paired_entry_data()
    data[CONF_BED_TYPE] = bed_type
    data[const.CONF_PRODUCT_TYPE] = product
    for side in data[const.CONF_PAIR_CHILDREN]:
        side.update({
            CONF_BED_TYPE: bed_type,
            CONF_MOTOR_COUNT: 3 if bed_type == BED_TYPE_ADJUSTABLE_LUMBAR else 2,
            CONF_BLE_DEVICE_NAME: name,
            CONF_PROTOCOL_VARIANT: VARIANT_AUTO,
            const.CONF_PRODUCT_TYPE: product,
            const.CONF_HAS_MASSAGE: True,
            "capabilities": {},
        })
    entry = MockConfigEntry(domain=DOMAIN, data=data, unique_id=data[const.CONF_PAIR_ID], version=5)
    entry.add_to_hass(hass)
    return entry


@pytest.mark.usefixtures("mock_coordinator_connected")
@pytest.mark.parametrize(
    ("bed_type", "name", "product"),
    [
        (const.BED_TYPE_ADJUSTABLE_BED, "Star254205", "auto"),
        (const.BED_TYPE_ADJUSTABLE_BED, "Star252202", "massage"),
        (BED_TYPE_ADJUSTABLE_LUMBAR, "Star254201", "auto"),
    ],
)
async def test_paired_star_controls_survive_offline_reload(
    hass, star_client, mock_async_ble_device_from_address, bed_type, name, product
):
    entry = _paired_star_entry(hass, bed_type, name, product)
    mock_async_ble_device_from_address.return_value.name = name
    left = _build_paired_children(hass, entry)[const.SIDE_LEFT]
    with patch("asyncio.sleep", new=AsyncMock()):
        assert await left.async_connect()
    assert left.controller.supports_massage_timer
    motors = [spec.key for spec in left.controller.motor_control_specs]
    selects = [spec.key for spec in left.controller.controller_select_specs]
    await left.async_disconnect()

    # A failed read limits this connection, but does not disprove the saved table.
    star_client.read_gatt_char.side_effect = TimeoutError
    with patch("asyncio.sleep", new=AsyncMock()):
        assert await left.async_connect()
    assert not left.controller.supports_massage_timer
    await left.async_disconnect()

    restored = _build_paired_children(hass, entry)[const.SIDE_LEFT]
    await restored.async_prime_offline_controller()
    offline = restored.capability_controller
    assert offline.supports_massage_timer
    assert [spec.key for spec in offline.motor_control_specs] == motors
    assert [spec.key for spec in offline.controller_select_specs] == selects
    star_client.read_gatt_char.side_effect = None
    star_client.read_gatt_char.return_value = bytearray(b"other")
    with patch("asyncio.sleep", new=AsyncMock()):
        assert await restored.async_connect()
    await restored.async_disconnect()
    changed = _build_paired_children(hass, entry)[const.SIDE_LEFT]
    await changed.async_prime_offline_controller()
    assert not changed.capability_controller.supports_massage_timer
    assert not entry.data[const.CONF_PAIR_CHILDREN][1]["capabilities"]


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("sequential", [False, True])
async def test_manufacturer_timeout_keeps_the_paired_timer_but_blocks_both_saves(
    hass, mock_establish_connection, mock_async_ble_device_from_address, sequential
):
    name = "Star254205"
    entry = _paired_star_entry(hass, const.BED_TYPE_ADJUSTABLE_BED, name, "auto")
    if sequential:
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, "pair_connection_mode": const.PAIR_CONNECTION_MODE_SEQUENTIAL},
        )
    right = entry.data[const.CONF_PAIR_CHILDREN][1][CONF_ADDRESS]
    writes = []
    mock_async_ble_device_from_address.side_effect = lambda _hass, address, **kw: SimpleNamespace(
        address=address, name=name, details={"source": "local"},
    )
    timeout = False

    def connect(_cls, device, *args, disconnected_callback, **kwargs):
        response = TimeoutError() if timeout and device.address == right else b"STAR"
        client = make_controller(name, manufacturer=response).client
        client.address = device.address

        async def disconnect():
            client.is_connected = False
            disconnected_callback(client)
            return True

        client.disconnect = disconnect
        client.write_gatt_char.side_effect = lambda _char, frame, **kw: writes.append(frame)
        for service in client.services:
            for char in service.characteristics:
                char.descriptors = []
        return client

    mock_establish_connection.side_effect = connect
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    timer = registry.async_get_entity_id("select", DOMAIN, f"{right}_massage_timer")
    row = registry.async_update_entity(timer, name="Right timer")
    device = next(
        item.device_id
        for item in er.async_entries_for_config_entry(registry, entry.entry_id)
        if item.unique_id.endswith("_stop_both")
    )
    for missing in (True, False):
        timeout = missing
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        current = registry.async_get(timer)
        assert current is not None and current.id == row.id and current.name == "Right timer"
        if missing:
            writes.clear()
            with pytest.raises(HomeAssistantError):
                await hass.services.async_call(
                    DOMAIN, "save_preset", {"device_id": device, "preset": 1, "confirmed": True},
                    blocking=True,
                )
            assert not writes
        else:
            assert row.unique_id in built_unique_ids(hass, entry)


@pytest.fixture
def setup_adjustable_star_pair(
    hass, mock_establish_connection, mock_async_ble_device_from_address, enable_custom_integrations
):
    async def setup(
        *, sequential, timeouts=False, fixed_5a_sides=(), bed_type=const.BED_TYPE_ADJUSTABLE_BED,
    ):
        name = "Star254201" if bed_type == BED_TYPE_ADJUSTABLE_LUMBAR else "Star254205"
        entry = _paired_star_entry(hass, bed_type, name, "auto")
        if fixed_5a_sides:
            children = [
                {**child, CONF_PROTOCOL_VARIANT: "adjustable_bed_star_5a"}
                if child[const.CONF_SIDE] in fixed_5a_sides else child
                for child in entry.data[const.CONF_PAIR_CHILDREN]
            ]
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, const.CONF_PAIR_CHILDREN: children},
            )
        if sequential:
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, "pair_connection_mode": const.PAIR_CONNECTION_MODE_SEQUENTIAL},
            )
        addresses = tuple(row[CONF_ADDRESS] for row in entry.data[const.CONF_PAIR_CHILDREN])
        replies = dict.fromkeys(addresses, TimeoutError() if timeouts else b"STAR")
        traffic = []
        mock_async_ble_device_from_address.side_effect = lambda _hass, address, **kw: SimpleNamespace(
            address=address, name=name, details={"source": "local"},
        )

        def connect(_cls, device, *args, disconnected_callback, **kwargs):
            address = device.address
            client = make_controller(name, manufacturer=replies[address]).client
            client.address = address
            traffic.append((address, "connect"))

            async def disconnect():
                client.is_connected = False
                disconnected_callback(client)
                return True

            client.disconnect = disconnect
            client.write_gatt_char.side_effect = lambda _char, frame, **kw: traffic.append(
                (address, frame.hex())
            )
            for service in client.services:
                for char in service.characteristics:
                    char.descriptors = []
            return client

        mock_establish_connection.side_effect = connect
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        pair = entry_runtime(hass, entry.entry_id)
        assert isinstance(pair, PairedBedCoordinator)
        device_id = next(
            entity.device_id
            for entity in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
            if entity.unique_id.endswith("_stop_both")
        )
        return entry, pair, addresses, replies, traffic, device_id

    return setup


@pytest.mark.parametrize("sequential", [False, True])
async def test_save_preset_checks_cold_split_receivers_before_writing(
    hass, setup_adjustable_star_pair, sequential,
):
    _, pair, (left, right), replies, traffic, device_id = await setup_adjustable_star_pair(
        sequential=sequential
    )
    for child in pair.children.values():
        if child.is_connected:
            await child.async_disconnect(reason="idle_timeout")
        assert child.capability_controller.supports_memory_programming
    replies[right] = TimeoutError("manufacturer read timed out")
    traffic.clear()
    action = {"device_id": device_id, "preset": 1, "confirmed": True}
    if sequential:
        with raises_key("live_capabilities_sequential", ServiceValidationError):
            await hass.services.async_call(DOMAIN, "save_preset", action, blocking=True)
        assert not traffic
    else:
        with pytest.raises(HomeAssistantError):
            await hass.services.async_call(DOMAIN, "save_preset", action, blocking=True)
        assert (left, "5a0b00a5") in traffic and (right, "000b") in traffic
        assert all(frame in {"connect", "5a0b00a5", "5ab000a5", "000b", "0204"} for _, frame in traffic)

    for child in pair.children.values():
        if child.is_connected:
            await child.async_disconnect(reason="idle_timeout")
    replies[right] = b"STAR"
    traffic.clear()
    with virtual_clock():
        await hass.services.async_call(
            DOMAIN, "save_preset", {**action, **({"side": "left"} if sequential else {})}, blocking=True,
        )
    saves = [address for address, frame in traffic if frame == "5a010410309401a5"]
    assert set(saves) == ({left} if sequential else {left, right})
    if not sequential:
        first_save = next(i for i, (_, frame) in enumerate(traffic) if frame == "5a010410309401a5")
        assert {(left, "5ab000a5"), (right, "5ab000a5")} <= set(traffic[:first_save])


@pytest.mark.parametrize(
    ("fixed_5a", "action", "left_key", "right_key"),
    [
        (True, "save_preset", "5a010410309401a5", "5a010410309401a5"),
        (False, "goto_preset", "5a010410301a01a5", "08020001000000000000"),
    ],
)
async def test_sequential_split_keeps_stable_saves_and_table_independent_recalls(
    hass, setup_adjustable_star_pair, fixed_5a, action, left_key, right_key,
):
    _, _, (left, right), replies, traffic, device_id = await setup_adjustable_star_pair(
        sequential=True, fixed_5a_sides=(const.SIDE_LEFT, const.SIDE_RIGHT) if fixed_5a else (),
    )
    replies[right] = TimeoutError("manufacturer read timed out")
    traffic.clear()
    payload = {"device_id": device_id, "preset": 1}
    if fixed_5a:
        payload["confirmed"] = True
    with virtual_clock():
        await hass.services.async_call(DOMAIN, action, payload, blocking=True)
    assert (left, left_key) in traffic and (right, right_key) in traffic


@pytest.mark.parametrize("side", [const.SIDE_LEFT, const.SIDE_BOTH])
async def test_split_timed_head_rechecks_after_manufacturer_timeout(
    hass, setup_adjustable_star_pair, side,
):
    _, pair, (left, right), replies, traffic, device_id = await setup_adjustable_star_pair(
        sequential=False, timeouts=True,
    )
    for child in pair.children.values():
        if child.is_connected:
            await child.async_disconnect(reason="idle_timeout")
    replies[left] = replies[right] = b"STAR"
    traffic.clear()
    with virtual_clock():
        await hass.services.async_call(
            DOMAIN, "timed_move",
            {"device_id": device_id, "side": side, "motor": "head", "direction": "up", "duration_ms": 200},
            blocking=True,
        )
    moving = {address for address, frame in traffic if frame == "5a010410300001a5"}
    assert moving == ({left} if side == const.SIDE_LEFT else {left, right}), traffic
    for address in moving:
        assert (address, "5a010310300fa5") in traffic


@pytest.mark.parametrize("sequential", [False, True])
async def test_split_head_press_requires_both_live_receivers(
    hass, setup_adjustable_star_pair, sequential,
):
    _, pair, (left, right), replies, traffic, _ = await setup_adjustable_star_pair(sequential=sequential)
    registry = er.async_get(hass)

    async def press_both(motor):
        entity = registry.async_get_entity_id("button", DOMAIN, pair.entity_unique_id(f"{motor}_up_both"))
        assert entity is not None
        await hass.services.async_call("button", "press", {"entity_id": entity}, blocking=True)

    for child in pair.children.values():
        if child.is_connected:
            await child.async_disconnect(reason="idle_timeout")
    replies[right] = TimeoutError("manufacturer read timed out")
    traffic.clear()
    with virtual_clock():
        if sequential:
            # Home Assistant skips an unavailable entity before calling async_press.
            await press_both("head")
            assert traffic == []
        else:
            with pytest.raises(HomeAssistantError):
                await press_both("head")
    assert all(frame in {"connect", "5a0b00a5", "5ab000a5", "000b", "0204"} for _, frame in traffic)

    # Feet remain available on both tables, even on a sequential connection.
    traffic.clear()
    with virtual_clock():
        await press_both("feet")
    assert (left, "5a010410300201a5") in traffic
    assert (right, "08020000000400000000") in traffic


@pytest.mark.parametrize("sequential", [False, True])
async def test_split_receiver_recovers_own_buttons_while_peer_is_unresolved(
    hass, setup_adjustable_star_pair, sequential,
):
    entry, pair, (left, right), replies, _, _ = await setup_adjustable_star_pair(
        sequential=sequential, timeouts=True,
    )
    registry = er.async_get(hass)
    save = "adjustable_bed_save_memory_1"
    assert all(registry.async_get_entity_id("button", DOMAIN, f"{address}_{save}") is None
               for address in (left, right))
    coordinator = pair.children[const.SIDE_LEFT]
    if coordinator.is_connected:
        await coordinator.async_disconnect(reason="idle_timeout")
    replies[left] = b"STAR"
    assert await coordinator.async_connect()
    await hass.async_block_till_done()
    assert pair.children[const.SIDE_RIGHT].capability_controller.defer_entity_reconciliation
    assert registry.async_get_entity_id("button", DOMAIN, f"{left}_{save}") is not None
    assert registry.async_get_entity_id("button", DOMAIN, f"{right}_{save}") is None
    assert not any(uid.endswith("_head_up_both") for uid in built_unique_ids(hass, entry))


@pytest.mark.parametrize("bed_type", [const.BED_TYPE_ADJUSTABLE_BED, BED_TYPE_ADJUSTABLE_LUMBAR])
async def test_confirmed_star_save_reconnects_after_recovery_and_idle_disconnect(
    hass, setup_adjustable_star_pair, bed_type,
):
    split_app = bed_type == const.BED_TYPE_ADJUSTABLE_BED
    entry, _, (left, right), replies, traffic, _ = await setup_adjustable_star_pair(
        sequential=True, bed_type=bed_type,
    )
    registry = er.async_get(hass)
    key = "adjustable_bed_save_memory_1" if split_app else "program_memory_1"
    button = registry.async_get_entity_id("button", DOMAIN, f"{left}_{key}")
    assert button is not None
    row_id = registry.async_get(button).id
    for address in (left, right):
        replies[address] = TimeoutError("manufacturer read timed out during reload")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    pair = entry_runtime(hass, entry.entry_id)
    assert isinstance(pair, PairedBedCoordinator)
    coordinator = pair.children[const.SIDE_LEFT]
    saved_capabilities = coordinator.entry.data["capabilities"]
    cached_at_reload = coordinator._offline_controller
    assert saved_capabilities[bed_type] == (
        {"star_table": True} if split_app else {"star_5a": True, "three_motor_layout": True}
    )
    assert not coordinator.is_connected
    assert not coordinator.capability_controller.supports_memory_programming
    replies[left] = b"STAR"
    assert await coordinator.async_connect()
    await hass.async_block_till_done()
    recovered = coordinator.controller
    assert recovered is not None and recovered.supports_memory_programming
    if split_app:
        assert recovered.command_capability_session is not None
    assert pair.children[const.SIDE_RIGHT].capability_controller.defer_entity_reconciliation
    assert f"{left}_{key}" in built_unique_ids(hass, entry)
    coordinator.pause_disconnect_timer()
    await coordinator._async_idle_disconnect()
    await hass.async_block_till_done()
    assert not coordinator.is_connected
    assert coordinator.capability_controller is recovered
    assert recovered.command_capability_session is None
    assert coordinator.entry.data["capabilities"] == saved_capabilities

    traffic.clear()
    action = {"entity_id": button, "confirmed": True}
    with virtual_clock():
        await hass.services.async_call(DOMAIN, "press_confirmed", action, blocking=True)
    assert (left, "5a010410309401a5" if split_app else "5a0103103094a5") in traffic
    assert (left, "connect") in traffic
    assert all(address == left for address, _ in traffic)
    assert cached_at_reload.supports_memory_programming
    assert registry.async_get(button).id == row_id

    # The cache can admit the request to reconnect. Only the new receiver table
    # can authorize the save.
    replies[left] = TimeoutError("manufacturer read timed out again")
    traffic.clear()
    with virtual_clock(), pytest.raises(HomeAssistantError):
        await hass.services.async_call(DOMAIN, "press_confirmed", action, blocking=True)
    assert traffic == [(left, frame) for frame in ("connect", "000b", "0204")]
    assert registry.async_get(button).id == row_id


@pytest.mark.parametrize("fixed_right", [False, True], ids=["both-auto", "auto-and-fixed-5a"])
async def test_sequential_split_keeps_head_on_individual_sides_after_auto_recovers(
    hass, setup_adjustable_star_pair, fixed_right,
):
    entry, pair, (left, right), replies, traffic, _ = await setup_adjustable_star_pair(
        sequential=True, fixed_5a_sides=(const.SIDE_RIGHT,) if fixed_right else (),
    )
    registry = er.async_get(hass)
    key = f"{pair.pair_id}_head_up_both"
    button = registry.async_get_entity_id("button", DOMAIN, key)
    assert button is not None
    row_id = registry.async_get(button).id
    for address in (left, right):
        replies[address] = TimeoutError("manufacturer read timed out during reload")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get(button).id == row_id
    assert key not in built_unique_ids(hass, entry)

    pair = entry_runtime(hass, entry.entry_id)
    assert isinstance(pair, PairedBedCoordinator)
    left_coordinator = pair.children[const.SIDE_LEFT]
    traffic.clear()
    replies[left] = b"STAR"
    assert await left_coordinator.async_connect()
    await hass.async_block_till_done()
    assert all(address == left for address, _ in traffic)
    if not fixed_right:
        assert key not in built_unique_ids(hass, entry)
        await left_coordinator.async_disconnect(reason="idle_timeout")
        replies[right] = b"STAR"
        assert await pair.children[const.SIDE_RIGHT].async_connect()
        await hass.async_block_till_done()
    assert key in built_unique_ids(hass, entry)
    assert hass.states.get(button).state == STATE_UNAVAILABLE
    assert registry.async_get(button).id == row_id
    traffic.clear()
    with virtual_clock():
        await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    assert traffic == []

    single = registry.async_get_entity_id("cover", DOMAIN, f"{left}_head")
    assert single is not None
    with virtual_clock():
        await hass.services.async_call("cover", "open_cover", {"entity_id": single}, blocking=True)
    assert (left, "5a010410300001a5") in traffic
    assert (right, "5a010410300001a5") not in traffic


@pytest.mark.parametrize("sequential", [False, True], ids=["concurrent", "sequential"])
async def test_lumbar_save_preflights_recovered_receivers_before_either_write(
    hass, setup_adjustable_star_pair, sequential
):
    entry, _, (left, right), replies, traffic, device_id = await setup_adjustable_star_pair(
        sequential=sequential, bed_type=BED_TYPE_ADJUSTABLE_LUMBAR
    )
    registry = er.async_get(hass)
    for address in (left, right):
        replies[address] = TimeoutError("manufacturer read timed out during reload")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    pair = entry_runtime(hass, entry.entry_id)
    assert isinstance(pair, PairedBedCoordinator)
    assert (
        registry.async_get_entity_id("button", DOMAIN, f"{pair.pair_id}_program_memory_1_both")
        is None
    )

    for child in pair.children.values():
        if child.is_connected:
            await child.async_disconnect(reason="idle_timeout")
        replies[child.address] = b"STAR"
        assert await child.async_connect()
        controller = child.capability_controller
        assert controller.command_capability_session is not None
        child.pause_disconnect_timer()
        await child._async_idle_disconnect()
        assert not child.is_connected
        assert child.capability_controller.supports_memory_programming
        assert controller.command_capability_session is None

    replies[right] = TimeoutError("manufacturer read timed out again")
    traffic.clear()
    save_both = {"device_id": device_id, "preset": 1, "confirmed": True}
    with virtual_clock():
        if sequential:
            with raises_key("live_capabilities_sequential", ServiceValidationError):
                await hass.services.async_call(DOMAIN, "save_preset", save_both, blocking=True)
            assert not traffic
        else:
            with raises_key("memory_programming_not_supported", ServiceValidationError):
                await hass.services.async_call(DOMAIN, "save_preset", save_both, blocking=True)
            assert (left, "5a0b00a5") in traffic and (right, "000b") in traffic
            startup = {"connect", "5a0b00a5", "5ab000a5", "000b", "0204"}
            assert {frame for _, frame in traffic} <= startup

    # Numbered recall remains valid on both Star tables.
    traffic.clear()
    with virtual_clock():
        await hass.services.async_call(
            DOMAIN, "goto_preset", {"device_id": device_id, "preset": 1}, blocking=True,
        )
    assert (left, "5a010310301aa5") in traffic and (right, "08020001000000000000") in traffic

    if not sequential:
        # Keep Left live while Right reconnects. Both links must be proven
        # before the first slot-2 save.
        left_child, right_child = pair.children[const.SIDE_LEFT], pair.children[const.SIDE_RIGHT]
        assert await left_child.async_connect()
        await right_child.async_disconnect(reason="idle_timeout")
        replies[right] = b"STAR"
    traffic.clear()
    save = {**save_both, "preset": 2}
    if sequential:
        save["side"] = "left"
    with virtual_clock():
        await hass.services.async_call(DOMAIN, "save_preset", save, blocking=True)
    slot_2 = "5a0103103095a5"
    assert {address for address, frame in traffic if frame == slot_2} == (
        {left} if sequential else {left, right}
    )
    if not sequential:
        assert traffic.index((right, "5ab000a5")) < next(
            index for index, (_, frame) in enumerate(traffic) if frame == slot_2
        )
    else:
        assert all(address == left for address, _ in traffic)


async def test_stop_during_lumbar_save_preflight_leaves_both_slots_untouched(
    hass, setup_adjustable_star_pair, mock_establish_connection
):
    _, pair, (left, right), _, traffic, device_id = await setup_adjustable_star_pair(
        sequential=False, bed_type=BED_TYPE_ADJUSTABLE_LUMBAR
    )
    for child in pair.children.values():
        await child.async_disconnect(reason="idle_timeout")
    reading = asyncio.Event()
    resume = asyncio.Event()
    connect = mock_establish_connection.side_effect

    def connect_with_delayed_read(cls, device, *args, **kwargs):
        client = connect(cls, device, *args, **kwargs)
        if device.address == right:
            read = client.read_gatt_char

            async def wait_for_stop(*args, **kwargs):
                reading.set()
                await resume.wait()
                return await read(*args, **kwargs)

            client.read_gatt_char = AsyncMock(side_effect=wait_for_stop)
        return client

    mock_establish_connection.side_effect = connect_with_delayed_read
    traffic.clear()
    request = asyncio.create_task(
        hass.services.async_call(
            DOMAIN,
            "save_preset",
            {"device_id": device_id, "preset": 1, "confirmed": True},
            blocking=True,
        )
    )
    try:
        await asyncio.wait_for(reading.wait(), 3)
        await hass.services.async_call(
            DOMAIN, "stop_all", {"device_id": device_id, "side": "left"}, blocking=True
        )
    finally:
        resume.set()
        await request

    assert (left, "5a010310300fa5") in traffic and (left, "5a010310301fa5") in traffic
    assert all(frame not in {"5a0103103094a5", "5a0103103095a5"} for _, frame in traffic)


ADDRESS = "AA:BB:CC:DD:EE:FF"
ACTIVE = bytes.fromhex("a5 0b 00 00 02 58 a3 42 00 00 00 00 00 00 00 20")
WHITE_REQUEST = ACTIVE[:-1] + b"\x10"
STOP_5A = "5A 01 03 10 30 0F A5"
VOICE_STOP_5A = "5A 01 03 10 30 1F A5"


@pytest.mark.parametrize("control", ["head_massage_down", "foot_massage_down"])
async def test_held_decrease_checks_every_live_massage_report_before_writing(hass, control):
    await async_register_services(hass)
    targets = []
    for _ in range(2):
        controller = make_controller("STAR254201123", manufacturer=b"STAR")
        await controller.async_discover_capabilities()
        await controller.start_notify()
        targets.append(_service_target(controller=controller))
    (_, first), (_, second) = targets
    first.client.start_notify.await_args.args[1](None, bytearray(ACTIVE))
    call = {"device_id": ["a", "b"], "control": control, "duration": 1}
    with patch(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        return_value=([(target, SIDE_BOTH) for target, _ in targets], []),
    ):
        with raises_key("option_unavailable", ServiceValidationError):
            await hass.services.async_call(DOMAIN, "hold_control", call, blocking=True)
        first.hold_control.assert_not_awaited()
        second.hold_control.assert_not_awaited()

        second.client.start_notify.await_args.args[1](None, bytearray(ACTIVE))
        await hass.services.async_call(DOMAIN, "hold_control", call, blocking=True)
        for _, controller in targets:
            controller.hold_control.assert_awaited_once_with(control, 1000)


def entity_id(hass, platform, key):
    return er.async_get(hass).async_get_entity_id(platform, DOMAIN, f"{ADDRESS}_{key}")


@pytest.fixture
async def setup_lumbar(
    hass,
    star_client,
    mock_async_ble_device_from_address,
    mock_coordinator_connected,
    enable_custom_integrations,
):
    async def setup(
        name, manufacturer, variant=VARIANT_AUTO, *, enable_light=False, enable_voice=False,
        connection_mode="always",
    ):
        mock_async_ble_device_from_address.return_value.name = name
        star_client.read_gatt_char.return_value = bytearray(manufacturer)
        if variant == "adjustable_lumbar_okin":
            services = okin_services()
            for service in services:
                service.characteristics = [
                    MagicMock(
                        uuid=char.uuid,
                        handle=char.handle,
                        properties=char.properties,
                        descriptors=[],
                    )
                    for char in service.characteristics
                ]
            star_client.services.__iter__ = lambda _: iter(services)
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                **_side(ADDRESS, variant),
                CONF_CONNECTION_MODE: connection_mode,
            },
            unique_id=ADDRESS,
        )
        entry.add_to_hass(hass)
        if enable_light:
            er.async_get(hass).async_get_or_create(
                "light", DOMAIN, f"{ADDRESS}_under_bed_lights_assumed", config_entry=entry
            )
        if enable_voice:
            er.async_get(hass).async_get_or_create(
                "button", DOMAIN, f"{ADDRESS}_adjustable_lumbar_voice_head_up", config_entry=entry
            )
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        return entry, hass.data[DOMAIN][entry.entry_id]

    return setup


def frames(client):
    return [call.args[1].hex(" ").upper() for call in client.write_gatt_char.await_args_list]


async def press(hass, key, *, confirm=False):
    target = entity_id(hass, "button", key)
    assert target is not None, key
    await hass.services.async_call(
        DOMAIN if confirm else "button",
        "press_confirmed" if confirm else "press",
        {"entity_id": target, **({"confirmed": True} if confirm else {})},
        blocking=True,
    )


@pytest.mark.parametrize("rejected", ("5A 0B 00 A5", "5A B0 00 A5"))
async def test_stop_still_reaches_a_reconnected_bed_that_rejects_a_startup_query(
    hass, setup_lumbar, star_client, rejected
):
    entry, coordinator = await setup_lumbar(
        "STAR254201123", b"STAR", connection_mode=CONNECTION_MODE_RELEASE
    )

    async def reject_query(_char, payload, **_kwargs):
        if payload == bytes.fromhex(rejected):
            raise OSError("Query unavailable")

    try:
        await coordinator.async_disconnect()
        star_client.write_gatt_char.reset_mock()
        star_client.write_gatt_char.side_effect = reject_query
        await press(hass, "stop")
        assert frames(star_client) == ["5A 0B 00 A5", "5A B0 00 A5"] + [STOP_5A, VOICE_STOP_5A] * 2
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("stop_service", ("stop_button", "stop_cover"))
@pytest.mark.parametrize(
    ("name", "manufacturer", "variant", "voice", "startup", "stop", "response"),
    (
        ("STAR254201123", b"STAR\x00", VARIANT_AUTO, False, ("00 0B", "02 04"),
         (LONG_ROWS["stop"],) * 2, False),
        ("STAR254201123", b"STAR", VARIANT_AUTO, False, ("5A 0B 00 A5", "5A B0 00 A5"),
         (STOP_5A, VOICE_STOP_5A) * 2, False),
        ("STAR254201123", b"STAR", VARIANT_AUTO, True, ("5A 0B 00 A5", "5A B0 00 A5"),
         (STOP_5A, VOICE_STOP_5A) * 2, False),
        ("OKIN-23834", b"STAR\x00", "adjustable_lumbar_okin", False, ("00", "02 04"),
         (LONG_ROWS["stop"],) * 2, True),
    ),
    ids=("p1", "p2", "p2-voice", "p3"),
)
async def test_fresh_stop_after_movement_loses_its_link(
    hass, setup_lumbar, star_client, mock_establish_connection, stop_service,
    name, manufacturer, variant, voice, startup, stop, response,
):
    entry, coordinator = await setup_lumbar(
        name, manufacturer, variant, enable_voice=voice, connection_mode=CONNECTION_MODE_RELEASE
    )
    head = entity_id(hass, "cover", "head")
    assert head is not None
    move_frame = (
        "5A 01 03 10 40 00 A5" if voice
        else STAR_ROWS["head_up"] if manufacturer == b"STAR"
        else LONG_ROWS["head_up"]
    )

    async def drop_after_move(_char, payload, **_kwargs):
        if payload == bytes.fromhex(move_frame):
            star_client.is_connected = False
            coordinator._on_disconnect(star_client)

    await_count = mock_establish_connection.await_count
    try:
        star_client.write_gatt_char.reset_mock()
        star_client.write_gatt_char.side_effect = drop_after_move
        with pytest.raises((HomeAssistantError, ConnectionError)):
            if voice:
                await press(hass, "adjustable_lumbar_voice_head_up")
            else:
                await hass.services.async_call("cover", "open_cover", {"entity_id": head}, blocking=True)
        assert frames(star_client) == ([VOICE_STOP_5A, move_frame] if voice else [move_frame])
        assert not coordinator.is_connected and not coordinator.position_may_run

        star_client.write_gatt_char.side_effect = None
        star_client.write_gatt_char.reset_mock()
        if stop_service == "stop_button":
            await press(hass, "stop")
        else:
            await hass.services.async_call("cover", "stop_cover", {"entity_id": head}, blocking=True)

        assert mock_establish_connection.await_count == await_count + 1
        assert frames(star_client) == [*startup, *stop]
        assert all(call.kwargs["response"] is response for call in star_client.write_gatt_char.await_args_list)
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("name", "maker", "variant", "startup", "memories", "writes_with_response"),
    [
        ("STAR252201", b"", VARIANT_AUTO, ["00 0B", "02 04"], None, False),
        ("STAR252201", b"STAR", VARIANT_AUTO, ["5A 0B 00 A5", "5A B0 00 A5"], None, False),
        (
            "StaR254201123",
            b"STAR\x00",
            VARIANT_AUTO,
            ["00 0B", "02 04"],
            ("08 02 00 01 00 00 00 00 00 00", "08 02 00 04 00 00 00 00 00 00"),
            False,
        ),
        (
            "STAR254201123",
            b"STAR",
            VARIANT_AUTO,
            ["5A 0B 00 A5", "5A B0 00 A5"],
            ("5A 01 03 10 30 1A A5", "5A 01 03 10 30 1B A5"),
            False,
        ),
        ("STAR254201123", b"STAR", "adjustable_lumbar_okin", ["00", "02 04"], None, True),
    ],
)
async def test_layout_via_setup_startup_and_native_memory(
    hass, setup_lumbar, star_client, name, maker, variant, startup, memories, writes_with_response
):
    _, coordinator = await setup_lumbar(name, maker, variant)
    assert frames(star_client) == startup
    subscribe = star_client.start_notify.await_args.args[1]
    subscribe(None, bytearray(ACTIVE))
    modern_5a = maker == b"STAR" and memories is not None
    assert all(
        call.kwargs["response"] is writes_with_response
        for call in star_client.write_gatt_char.await_args_list
    )
    assert {spec.key for spec in coordinator.controller.motor_control_specs} == {
        "head",
        "feet",
        "lumbar",
    }
    assert bool(entity_id(hass, "select", "massage_timer")) is modern_5a
    light_id = entity_id(hass, "light", "under_bed_lights_assumed")
    assert (
        er.async_get(hass).async_get(light_id).disabled_by is er.RegistryEntryDisabler.INTEGRATION
    )
    if memories is None:
        assert entity_id(hass, "button", "preset_memory_1") is None
    else:
        stop = STOP_5A if modern_5a else "08 02 00 00 00 00 00 00 00 00"
        for slot, expected in enumerate(memories, 1):
            star_client.write_gatt_char.reset_mock()
            await press(hass, f"preset_memory_{slot}")
            assert frames(star_client) == [expected, stop, stop]
            if modern_5a:
                star_client.write_gatt_char.reset_mock()
                with raises_key("button_confirmation_required", ServiceValidationError):
                    await press(hass, f"program_memory_{slot}")
                star_client.write_gatt_char.assert_not_awaited()
                await press(hass, f"program_memory_{slot}", confirm=True)
                assert frames(star_client) == [f"5A 01 03 10 30 {0x93 + slot:02X} A5", stop, stop]
            else:
                assert entity_id(hass, "button", f"program_memory_{slot}") is None
        if not modern_5a:
            star_client.write_gatt_char.reset_mock()
            await press(hass, "adjustable_lumbar_head_massage_up")
            assert frames(star_client) == ["08 02 00", stop, stop, "02 04"]
            assert entity_id(hass, "button", "adjustable_lumbar_head_massage_down") is None
    assert await hass.config_entries.async_unload(coordinator.entry.entry_id)


async def test_modern_feedback_gates_and_updates_the_real_entities(hass, setup_lumbar, star_client):
    entry, coordinator = await setup_lumbar("STAR254201123", b"STAR")
    callback = star_client.start_notify.await_args.args[1]
    timer = entity_id(hass, "select", "massage_timer")
    down = "adjustable_lumbar_head_massage_down"
    mode = "adjustable_lumbar_next_massage_mode"
    assert hass.states.get(timer).state == STATE_UNAVAILABLE
    assert hass.states.get(entity_id(hass, "button", down)).state == STATE_UNAVAILABLE

    star_client.write_gatt_char.reset_mock()
    callback(None, bytearray(WHITE_REQUEST))
    await hass.async_block_till_done()
    assert frames(star_client) == ["5A 01 03 10 30 89 A5", "5A B0 00 A5"]
    assert hass.states.get(timer).state == "10 min"
    assert hass.states.get(entity_id(hass, "sensor", "massage_head_intensity")).state == "2"
    assert hass.states.get(entity_id(hass, "sensor", "massage_foot_intensity")).state == "4"
    assert hass.states.get(entity_id(hass, "sensor", "massage_intensity")).state == "4"
    assert hass.states.get(entity_id(hass, "sensor", "adjustable_lumbar_massage_wave")).state == "3"

    star_client.write_gatt_char.reset_mock()
    await press(hass, down)
    await press(hass, mode)
    for _ in range(2):
        await press(hass, "adjustable_lumbar_next_massage_timer")
    assert frames(star_client) == [
        frame
        for command in (
            "5A 01 03 10 30 61 A5",
            "5A 01 03 10 30 58 A5",
            "5A E0 04 07 02 00 00 A5",
            "5A E0 04 07 02 00 00 A5",
        )
        for frame in (command, STOP_5A, STOP_5A, "5A B0 00 A5")
    ]
    assert hass.states.get(timer).state == "10 min"

    star_client.write_gatt_char.reset_mock()
    for minutes in (10, 20, 30):
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": timer, "option": f"{minutes} min"},
            blocking=True,
        )
    assert frames(star_client) == [f"5A E0 04 07 0{option} 00 00 A5" for option in (1, 2, 3)]

    callback(None, bytearray(b"\xa5\x0b\x00"))
    assert hass.states.get(timer).state == STATE_UNAVAILABLE
    assert hass.states.get(entity_id(hass, "button", down)).state == STATE_UNAVAILABLE
    star_client.write_gatt_char.reset_mock()
    white_written = asyncio.Event()

    async def observe_white(_char, data, **_):
        if data == bytes.fromhex("5A 01 03 10 30 89 A5"):
            white_written.set()

    star_client.write_gatt_char.side_effect = observe_white
    callback(None, bytearray(WHITE_REQUEST))
    await asyncio.wait_for(white_written.wait(), timeout=1)
    await coordinator.async_disconnect()
    assert await coordinator.async_connect()
    await hass.async_block_till_done()
    assert frames(star_client) == ["5A 01 03 10 30 89 A5", "5A 0B 00 A5", "5A B0 00 A5"]
    # The original callback may still be delivered by the old subscription.
    star_client.write_gatt_char.reset_mock()
    callback(None, bytearray(WHITE_REQUEST))
    await hass.async_block_till_done()
    assert hass.states.get(timer).state == STATE_UNAVAILABLE
    star_client.write_gatt_char.assert_not_awaited()
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_modern_discrete_light_and_confirmed_memory_initialization(
    hass, setup_lumbar, star_client
):
    entry, _ = await setup_lumbar("STAR254201123", b"STAR", enable_light=True)
    star_client.write_gatt_char.reset_mock()
    light = entity_id(hass, "light", "under_bed_lights_assumed")
    assert light is not None
    await hass.services.async_call("light", "turn_on", {"entity_id": light}, blocking=True)
    await press(hass, "adjustable_lumbar_light_up")
    await press(hass, "adjustable_lumbar_light_down")
    await hass.services.async_call("light", "turn_off", {"entity_id": light}, blocking=True)
    with raises_key("button_confirmation_required", ServiceValidationError):
        await press(hass, "adjustable_lumbar_reset_memories")
    await press(hass, "adjustable_lumbar_reset_memories", confirm=True)
    assert frames(star_client) == [
        frame
        for command in (
            "5A 01 03 10 30 73 A5",
            "5A 01 03 10 30 80 A5",
            "5A 01 03 10 30 81 A5",
            "5A 01 03 10 30 74 A5",
            "5A 01 03 10 40 37 A5",
        )
        for frame in (VOICE_STOP_5A, command, command)
    ]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_existing_light_toggle_uses_the_native_key_after_reconnect(
    hass, setup_lumbar, star_client
):
    entry, coordinator = await setup_lumbar("STAR254201123", b"STAR", enable_light=True)
    light = entity_id(hass, "light", "under_bed_lights_assumed")
    assert light is not None
    await hass.services.async_call("light", "turn_on", {"entity_id": light}, blocking=True)
    await coordinator.async_disconnect()
    assert await coordinator.async_connect()
    star_client.write_gatt_char.reset_mock()
    await hass.services.async_call("light", "toggle", {"entity_id": light}, blocking=True)
    assert frames(star_client) == ["5A 01 03 10 30 71 A5", STOP_5A, STOP_5A]
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("outcome", ("failed", "new_report", "sent"))
async def test_massage_off_only_retires_the_report_it_stopped(
    hass, setup_lumbar, star_client, outcome
):
    entry, _ = await setup_lumbar("STAR254201123", b"STAR")
    callback = star_client.start_notify.await_args.args[1]
    timer = entity_id(hass, "select", "massage_timer")
    callback(None, bytearray(ACTIVE))
    assert hass.states.get(timer).state == "10 min"

    async def write(_char, data, **_):
        if data == bytes.fromhex(STAR_ROWS["massage_stop"]):
            if outcome == "failed":
                raise BleakError("Off was not delivered")
            if outcome == "new_report":
                callback(None, bytearray(ACTIVE))

    star_client.write_gatt_char.side_effect = write
    if outcome == "failed":
        with pytest.raises(BedCommandFailedError):
            await press(hass, "massage_all_off")
    else:
        await press(hass, "massage_all_off")
    assert hass.states.get(timer).state == (STATE_UNAVAILABLE if outcome == "sent" else "10 min")
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_massage_off_after_handoff_works_before_the_first_report(
    hass, setup_lumbar, star_client
):
    entry, coordinator = await setup_lumbar("STAR254201123", b"STAR")
    callback = star_client.start_notify.await_args.args[1]
    callback(None, bytearray(ACTIVE))
    await coordinator.async_disconnect()
    star_client.write_gatt_char.reset_mock()
    await press(hass, "massage_all_off")
    assert frames(star_client) == [
        "5A 0B 00 A5",
        "5A B0 00 A5",
        VOICE_STOP_5A,
        "5A 01 03 10 30 6F A5",
        "5A 01 03 10 30 6F A5",
    ]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_shipped_named_save_buttons_keep_the_press_api(hass, setup_lumbar, star_client):
    entry, _ = await setup_lumbar("STAR254201123", b"STAR")
    with patch("custom_components.adjustable_bed.beds.adjustable_lumbar.SAVE_HOLD_MS", 100):
        for key, code in (
            ("zero_g", "90"),
            ("lounge", "91"),
            ("incline", "92"),
            ("anti_snore", "93"),
        ):
            button_id = entity_id(hass, "button", f"adjustable_lumbar_save_{key}")
            assert hass.states.get(button_id).attributes["requires_confirmation"] is True
            star_client.write_gatt_char.reset_mock()
            await press(hass, f"adjustable_lumbar_save_{key}")
            assert frames(star_client) == [f"5A 01 03 10 30 {code} A5", STOP_5A, STOP_5A]
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("outcome", ("gatt_error", "cancelled"))
async def test_preliminary_stop_does_not_change_the_light_estimate(
    hass, setup_lumbar, star_client, outcome
):
    entry, coordinator = await setup_lumbar("STAR254201123", b"STAR", enable_light=True)
    light = entity_id(hass, "light", "under_bed_lights_assumed")
    assert light is not None
    assert hass.states.get(light).state == STATE_OFF
    star_client.write_gatt_char.reset_mock()

    async def write(_char, data, **_):
        if data == bytes.fromhex(VOICE_STOP_5A):
            if outcome == "cancelled":
                coordinator.request_command_cancel()
        else:
            raise BleakError("Light write failed")

    star_client.write_gatt_char.side_effect = write
    call = hass.services.async_call("light", "turn_on", {"entity_id": light}, blocking=True)
    if outcome == "gatt_error":
        with pytest.raises(BedCommandFailedError):
            await call
        assert frames(star_client) == [VOICE_STOP_5A, "5A 01 03 10 30 73 A5"]
    else:
        await call
        assert frames(star_client) == [VOICE_STOP_5A]
    assert hass.states.get(light).state == STATE_OFF
    assert await hass.config_entries.async_unload(entry.entry_id)
