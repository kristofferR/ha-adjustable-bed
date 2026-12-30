"""Power Bob Base: service reconnect and admission, and retained light entity identities."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak import BleakClient
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS, CONF_NAME, Platform
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.goodvibe import services as configuration
from custom_components.adjustable_bed.beds.goodvibe.controller import (
    STATUS,
    GoodVibeController,
    Link,
)
from custom_components.adjustable_bed.button import ControllerActionButton
from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.const import (
    CONF_BED_TYPE,
    CONF_CONNECTION_MODE,
    CONF_PRODUCT_TYPE,
    CONF_PROFILE_ID,
    CONF_PROTOCOL_VARIANT,
    CONNECTION_MODE_IDLE,
    DOMAIN,
)
from custom_components.adjustable_bed.controller_state import ControllerState
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.paired_coordinator import (
    PairedBedCoordinator,
    SingleAddressPairedCoordinator,
    entity_runtimes,
)
from custom_components.adjustable_bed.paired_devices import async_register_children
from custom_components.adjustable_bed.pairing import build_pair_entry_data
from custom_components.adjustable_bed.profiles.bobpowerbase import CATALOG
from custom_components.adjustable_bed.select import (
    LIGHT_TIMER_DESCRIPTION,
    AdjustableBedControllerStateSelect,
)
from tests.error_helpers import raises_key
from tests.test_bobpowerbase import fake_time as fake_time
from tests.test_bobpowerbase import runtime as base_runtime
from tests.test_entity_sweep import async_setup_platforms_and_sweep

LIGHT_REPLY = bytes.fromhex("6e0e00037f")


def bob_services(*layouts: str) -> list[MagicMock]:
    return [
        MagicMock(uuid=route.service_uuid, characteristics=[
            MagicMock(uuid=route.write_uuid, properties=["write"], handle=2 * i + 1, descriptors=[]),
            MagicMock(uuid=route.notify_uuid, properties=["notify"], handle=2 * i + 2, descriptors=[]),
        ])
        for i, layout in enumerate(layouts)
        for route in (codec.TRANSPORTS[layout],)
    ]


@pytest.fixture(autouse=True)
async def domain_bootstrap(hass, enable_custom_integrations):
    del enable_custom_integrations
    await async_setup_component(hass, "homeassistant", {})


def runtime(hass, **kwargs):
    coordinator = base_runtime(hass, **kwargs)
    client = coordinator.client

    async def disconnect():
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    return coordinator


def light_timer(view):
    """The shared light timer select, built as the select platform builds it."""
    controller = view.capability_controller
    return AdjustableBedControllerStateSelect(
        view,
        replace(LIGHT_TIMER_DESCRIPTION, available_fn=controller.light_timer_available_fn),
        controller.light_timer_options,
    )


def register(hass, coordinator):
    entry = coordinator.entry
    entry._async_set_state(hass, ConfigEntryState.LOADED, None)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    device = dr.async_get(hass).async_get_or_create_from_info(
        config_entry_id=entry.entry_id, device_info=coordinator.device_info,
    )
    if isinstance(coordinator, PairedBedCoordinator):
        async_register_children(hass, coordinator)
    return device.id


@pytest.fixture
async def disconnected_service(hass, mock_coordinator_connected, mock_bleak_client, mock_establish_connection, fake_time):
    del mock_coordinator_connected, fake_time
    entry = MockConfigEntry(domain=DOMAIN, data={
        CONF_ADDRESS: "AA:BB:CC:DD:EE:FF", CONF_NAME: "Bob", CONF_BED_TYPE: "bobpowerbase",
        CONF_PROTOCOL_VARIANT: "ultra_sh", CONF_PROFILE_ID: "bobpowerbase:ultra_sh",
        CONF_PRODUCT_TYPE: "standard", CONF_CONNECTION_MODE: CONNECTION_MODE_IDLE,
    })
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._post_connect_delay = 0
    coordinator._auto_reconnect_enabled = MagicMock(return_value=False)
    await coordinator.async_prime_offline_controller()
    device = register(hass, coordinator)
    client = mock_bleak_client
    client.services = bob_services("w1")
    rx = client.services[0].characteristics[1]
    callbacks = []
    reply = [True]

    async def notify(_characteristic, callback):
        callbacks.append(callback)

    async def write(_characteristic, packet, **_kwargs):
        if reply[0] and packet == codec.function(1, action="deviceFunctionItemCheckLight"):
            callbacks[-1](rx, bytearray(LIGHT_REPLY))

    async def disconnect():
        client.is_connected = False

    async def establish(*_args, **_kwargs):
        client.is_connected = True
        return client

    client.start_notify.side_effect = notify
    client.write_gatt_char.side_effect = write
    client.disconnect.side_effect = disconnect
    # The shared fixture already has a side_effect: replacing return_value would
    # not change the simulated connection or restore its connected flag.
    mock_establish_connection.side_effect = establish
    configuration.async_register_goodvibe_services(hass)
    try:
        yield coordinator, device, client, reply
    finally:
        await coordinator.async_shutdown()
        await entry._async_process_on_unload(hass)


@pytest.mark.parametrize("operation", ("alarms", "delete", "repeat", "light_color", "light_duration", "light_off"))
async def test_registered_service_from_offline_restore_uses_actual_connection(hass, disconnected_service, operation):
    coordinator, device, client, _reply = disconnected_service
    assert coordinator.controller is None and coordinator.capability_controller is not None
    fields = {
        "delete": {"alarm_id": 3, "confirmed": True},
        "repeat": {"alarm_id": 3, "action": "anti_snore", "datetime": "2026-11-17T07:30:00+00:00"},
        "light_color": {"rgb_color": [1, 2, 3]},
        "light_duration": {"seconds": 0},
    }.get(operation, {})
    await hass.services.async_call(DOMAIN, "bobpowerbase", {
        "device_id": device, "operation": operation, **fields,
    }, blocking=True)
    assert isinstance(coordinator.controller, GoodVibeController)
    frames = [call.args[1] for call in client.write_gatt_char.await_args_list]
    assert len(frames) == 6  # Four startup writes, calendar sync, then this action.
    if operation == "light_duration":
        assert frames[-1].hex() == "6e0bffff77"
    elif operation == "light_color":
        assert frames[-1] == codec.rgb(1, 2, 3)


async def test_registered_light_action_reconnects_after_ordinary_idle(hass, disconnected_service):
    coordinator, device, client, _reply = disconnected_service
    await hass.services.async_call(DOMAIN, "bobpowerbase", {"device_id": device, "operation": "light_off"}, blocking=True)
    original = coordinator.controller
    await coordinator.async_disconnect("idle")
    assert not coordinator.is_connected
    client.write_gatt_char.reset_mock()
    await hass.services.async_call(DOMAIN, "bobpowerbase", {"device_id": device, "operation": "light_duration", "seconds": 300}, blocking=True)
    assert coordinator.controller is not original
    assert client.write_gatt_char.call_args.args[1].hex() == "6e0b012ca6"


async def test_native_settings_reconnect_without_a_cached_controller_and_write_once(
    hass, mock_coordinator_connected, mock_bleak_client, mock_establish_connection, fake_time
):
    del mock_coordinator_connected, fake_time
    entry = MockConfigEntry(domain=DOMAIN, data={
        CONF_ADDRESS: "AA:BB:CC:DD:EE:FF", CONF_NAME: "Bob", CONF_BED_TYPE: "bobpowerbase",
        CONF_PROTOCOL_VARIANT: "ultra_sh", CONF_PROFILE_ID: "bobpowerbase:ultra_sh",
        CONF_PRODUCT_TYPE: "split_head", CONF_CONNECTION_MODE: CONNECTION_MODE_IDLE,
        "pair_id": "bob-native", "pair_mode": "single_address",
    })
    entry.add_to_hass(hass)
    client = mock_bleak_client
    client.services = bob_services("w1")

    async def write(_characteristic, packet, **_kwargs):
        rx, callback = client.start_notify.await_args.args
        if packet.hex() == "6e0a000179":
            callback(rx, bytearray(LIGHT_REPLY))
        if packet.hex() == "6e200d0501010100062d45a9c4":
            callback(rx, bytearray.fromhex("6e200d0501020100062d45a9c5"))

    async def disconnect():
        client.is_connected = False

    client.write_gatt_char.side_effect = write
    client.disconnect.side_effect = disconnect
    assert await hass.config_entries.async_setup(entry.entry_id)
    try:
        await hass.async_block_till_done()
        pair = hass.data[DOMAIN][entry.entry_id]
        device = dr.async_get(hass).async_get_device_by_identifier(
            next(iter(pair.device_info.identifiers)), entry.entry_id
        )
        await pair.inner.async_disconnect("idle")
        assert pair.inner.capability_controller is None
        client.write_gatt_char.reset_mock()
        for op, fields, frame in (
            ("repeat", {
                "action": "zero_gravity", "datetime": "2026-11-17T06:45:00+00:00", "weekdays": [0, 2, 4],
            }, "6e200d0501010100062d45a9c4"),
            ("alarms", {}, "6e2008050100009c"),
            ("delete", {"alarm_id": 1, "confirmed": True}, "6e2008050201019f"),
            ("light_color", {"rgb_color": [16, 32, 48]}, "6e0cff10896e0d2030cb"),
            ("light_duration", {"seconds": 300}, "6e0b012ca6"),
            ("light_off", {}, "6e010075e4"),
        ):
            await hass.services.async_call(DOMAIN, "bobpowerbase", {
                "device_id": device.id, "operation": op, **fields,
            }, blocking=True)
            writes = [item.args[1].hex() for item in client.write_gatt_char.await_args_list]
            assert (writes[5:] if op == "repeat" else writes) == [frame]
            if op == "repeat":
                assert list(pair.inner.controller.choices.events["repeat_alarms"]) == ["1"]
            client.write_gatt_char.reset_mock()
        assert mock_establish_connection.await_count == 2
    finally:
        await hass.config_entries.async_unload(entry.entry_id)


@pytest.fixture
async def two_bobs(
    hass, request, mock_coordinator_connected, mock_async_ble_device_from_address,
    mock_establish_connection, fake_time,
):
    del mock_coordinator_connected, fake_time
    second_layouts = getattr(request, "param", ("w1",))
    clients = {}
    entries = []
    devices = []
    coordinators = []

    async def establish(_cls, device, *_args, **_kwargs):
        client = clients[device.address]
        client.is_connected = True
        return client

    mock_establish_connection.side_effect = establish
    mock_async_ble_device_from_address.side_effect = (
        lambda _hass, address, **_kwargs: MagicMock(address=address, details={"source": "local"})
    )
    try:
        for index, layouts in enumerate((("w1",), second_layouts), 1):
            address = f"AA:BB:CC:DD:EE:0{index}"
            entry = MockConfigEntry(domain=DOMAIN, data={
                CONF_ADDRESS: address, CONF_NAME: f"Bob {index}", CONF_BED_TYPE: "bobpowerbase",
                CONF_PROTOCOL_VARIANT: "ultra_sh", CONF_PROFILE_ID: "bobpowerbase:ultra_sh",
                CONF_PRODUCT_TYPE: "split_head", CONF_CONNECTION_MODE: CONNECTION_MODE_IDLE,
            }, unique_id=address)
            entry.add_to_hass(hass)
            client = clients[address] = MagicMock(
                spec=BleakClient, address=address, is_connected=False, services=bob_services(*layouts),
            )

            async def disconnect(wire=client):
                wire.is_connected = False

            client.disconnect = AsyncMock(side_effect=disconnect)
            assert await hass.config_entries.async_setup(entry.entry_id)
            entries.append(entry)
            await hass.async_block_till_done()
            coordinator = hass.data[DOMAIN][entry.entry_id]
            coordinators.append(coordinator)
            device = dr.async_get(hass).async_get_device_by_identifier(
                next(iter(coordinator.device_info.identifiers)), entry.entry_id
            )
            devices.append(device.id)
            if index == 2:
                recorder = er.async_get(hass)
                selector = recorder.async_get_entity_id(
                    "select", DOMAIN, coordinator.entity_unique_id("controller_select_goodvibe_side")
                )
                await hass.services.async_call(
                    "select", "select_option", {"entity_id": selector, "option": "1"}, blocking=True,
                )
            client.write_gatt_char.reset_mock()

        yield coordinators, devices
    finally:
        for entry in entries:
            await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("two_bobs", (("n1",), ("w1", "n1")), indirect=True)
@pytest.mark.parametrize(("control", "duration"), (("head_up", 0.1), ("memory_1", 3)))
async def test_multi_bed_hold_rejects_unsupported_right_before_either_bed_moves_or_saves(
    hass, two_bobs, mock_establish_connection, control, duration,
):
    coordinators, devices = two_bobs
    clients = [coordinator.client for coordinator in coordinators]
    for coordinator in coordinators:
        await coordinator.async_disconnect("idle")
    with pytest.raises(ServiceValidationError, match="Nordic command does not address a bed side"):
        await hass.services.async_call(DOMAIN, "hold_control", {
            "device_id": devices, "control": f"goodvibe_{control}", "duration": duration,
            "confirmed": True,
        }, blocking=True)
    assert mock_establish_connection.await_count == 4
    for client in clients:
        frames = [item.args[1] for item in client.write_gatt_char.await_args_list]
        assert len(frames) == 5  # Only startup queries and the local calendar.
        assert frames[-1][:6] == bytes.fromhex("6e200d080301")


@pytest.mark.parametrize("interruption", ("stop", "replacement", "recall", "clock", "side_selector"))
async def test_multi_bed_preset_hold_rechecks_peers_at_the_save_threshold(
    hass, two_bobs, monkeypatch, interruption,
):
    (first, second), devices = two_bobs
    entered, release = asyncio.Event(), asyncio.Event()
    second_client = second.client

    async def wait_for_threshold(milliseconds):
        assert milliseconds == 3000
        entered.set()
        await release.wait()
        return True

    monkeypatch.setattr(first.controller, "_delay", wait_for_threshold)
    batch = asyncio.create_task(hass.services.async_call(DOMAIN, "hold_control", {
        "device_id": devices, "control": "goodvibe_memory_1", "duration": 3,
        "confirmed": True,
    }, blocking=True))
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        if interruption == "replacement":
            await second.async_disconnect("idle")
            second_client.services = bob_services("w1", "n1")
            assert await second.async_connect()
            assert second.controller._link.legacy
        elif interruption == "recall":
            await hass.services.async_call(DOMAIN, "hold_control", {
                "device_id": devices[1], "control": "goodvibe_memory_1", "duration": 0.1,
            }, blocking=True)
            assert second_client.write_gatt_char.await_args.args[1].hex() == "6e01012e9e"
        elif interruption == "side_selector":
            selector = er.async_get(hass).async_get_entity_id(
                "select", DOMAIN, second.entity_unique_id("controller_select_goodvibe_side")
            )
            await hass.services.async_call(
                "select", "select_option", {"entity_id": selector, "option": "0"}, blocking=True,
            )
        else:
            action = "stop_all" if interruption == "stop" else "sync_clock"
            await hass.services.async_call(DOMAIN, action, {"device_id": devices[1]}, blocking=True)
        release.set()
        if interruption in ("clock", "side_selector"):
            await batch
            assert first.client.write_gatt_char.await_args.args[1].hex() == "6e01002b9a"
            assert second_client.write_gatt_char.await_args.args[1].hex() == "6e01012b9b"
        else:
            key = "bed_changed" if interruption == "replacement" else "action_stopped"
            with raises_key(key, ServiceValidationError):
                await batch
            first.client.write_gatt_char.assert_not_awaited()
            assert all(
                item.args[1].hex() not in {"2b", "6e01012b9b"}
                for item in second_client.write_gatt_char.await_args_list
            )
    finally:
        release.set()
        await asyncio.gather(batch, return_exceptions=True)


async def test_multi_bed_motion_stops_on_its_own_link_when_the_other_bed_stops(
    hass, two_bobs, monkeypatch,
):
    (first, second), devices = two_bobs
    entered, release = asyncio.Event(), asyncio.Event()
    original_delay = first.controller._delay
    first_client, second_client = first.client, second.client

    async def delay(milliseconds):
        if first_client.write_gatt_char.await_count:
            entered.set()
            await release.wait()
        return await original_delay(milliseconds)

    monkeypatch.setattr(first.controller, "_delay", delay)
    batch = asyncio.create_task(hass.services.async_call(DOMAIN, "hold_control", {
        "device_id": devices, "control": "goodvibe_head_up", "duration": 0.25,
    }, blocking=True))
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        await hass.services.async_call(DOMAIN, "stop_all", {"device_id": devices[1]}, blocking=True)
        release.set()
        with raises_key("action_stopped", ServiceValidationError):
            await batch
        assert [item.args[1].hex() for item in first_client.write_gatt_char.await_args_list] == [
            "6e01002493", "6e01006edd",
        ]
        assert all(item.args[1].hex() != "6e01012494" for item in second_client.write_gatt_char.await_args_list)
    finally:
        release.set()
        await asyncio.gather(batch, return_exceptions=True)


@pytest.mark.parametrize("product", CATALOG.products)
async def test_public_light_paths_respect_the_product_and_report(hass, fake_time, product):
    coordinator = runtime(hass, product=product)
    controller = coordinator.controller
    device = register(hass, coordinator)
    coordinator.async_ensure_connected = AsyncMock(return_value=True)
    coordinator._async_refresh_controller_auth = AsyncMock()
    configuration.async_register_goodvibe_services(hass)
    is_ultra = product.startswith("ultra")
    side = int(product.endswith("_sh"))
    controller._select_side(str(side))

    async def call(operation, **fields):
        await hass.services.async_call(DOMAIN, "bobpowerbase", {
            "device_id": device, "operation": operation, **fields,
        }, blocking=True)

    try:
        assert not controller.supports_light_timer
        link = controller._link
        controller._notification(link, link.rx, bytearray(LIGHT_REPLY))
        assert controller.supports_light_timer == is_ultra
        specs = {spec.key: spec for spec in controller.controller_button_specs}
        if is_ultra:
            assert "goodvibe_light" not in specs
            await ControllerActionButton(coordinator, specs["goodvibe_light_off"]).async_press()
            await call("light_off")
            await call("light_color", rgb_color=[16, 32, 48])
            await call("light_duration", seconds=300)
            assert [item.args[1].hex() for item in coordinator.client.write_gatt_char.await_args_list] == [
                "6e010075e4", "6e010075e4", "6e0cff10896e0d2030cb", "6e0b012ca6",
            ]
            if side:
                coordinator.client.write_gatt_char.reset_mock()
                controller._link = replace(link, legacy=True)
                await call("light_off")
                assert coordinator.client.write_gatt_char.await_args.args[1] == b"\x75"
        else:
            assert "goodvibe_light_off" not in specs
            for operation, fields in (
                ("light_off", {}),
                ("light_color", {"rgb_color": [16, 32, 48]}),
                ("light_duration", {"seconds": 300}),
            ):
                with pytest.raises(ServiceValidationError, match="no light settings"):
                    await call(operation, **fields)
            coordinator.client.write_gatt_char.assert_not_awaited()
            await ControllerActionButton(coordinator, specs["goodvibe_light"]).async_press()
            assert coordinator.client.write_gatt_char.await_args.args[1].hex() == (
                "6e01013cac" if side else "6e01003cab"
            )
    finally:
        await coordinator.async_shutdown()
        await coordinator.entry._async_process_on_unload(hass)


async def test_alarm_delete_confirmation_is_required_before_reconnection(hass, disconnected_service):
    _coordinator, device, client, _reply = disconnected_service
    with raises_key("confirmation_required", ServiceValidationError):
        await hass.services.async_call(DOMAIN, "bobpowerbase", {
            "device_id": device, "operation": "delete", "alarm_id": 3,
        }, blocking=True)
    client.write_gatt_char.assert_not_awaited()
    await hass.services.async_call(DOMAIN, "bobpowerbase", {
        "device_id": device, "operation": "delete", "alarm_id": 3, "confirmed": True,
    }, blocking=True)
    assert client.write_gatt_char.await_args.args[1].hex() == "6e200805020103a1"


async def test_restored_light_preferences_do_not_grant_a_missing_fresh_reply(hass, disconnected_service, monkeypatch):
    monkeypatch.setattr("custom_components.adjustable_bed.beds.goodvibe.controller.MENU_REPLY_TIMEOUT_S", 0)
    coordinator, device, client, reply = disconnected_service
    coordinator.capability_controller.restore_persisted_app_state({"light_duration": 300, "light_color": [1, 2, 3]})
    reply[0] = False
    with pytest.raises(ServiceValidationError, match="light menu"):
        await hass.services.async_call(DOMAIN, "bobpowerbase", {"device_id": device, "operation": "light_color", "rgb_color": [1, 2, 3]}, blocking=True)
    assert len(client.write_gatt_char.await_args_list) == 5  # Startup only.
    assert not coordinator.controller.menu_available("light")


async def test_invalid_second_app_is_rejected_before_first_target_can_reconnect(hass, disconnected_service):
    _coordinator, first_device, client, _reply = disconnected_service
    second = runtime(hass, address="AA:BB:CC:DD:EE:97")
    second._controller = GoodVibeController(second, profile="selector-0001")
    second_device = register(hass, second)
    try:
        with pytest.raises(ServiceValidationError, match="Power Bob Base"):
            await hass.services.async_call(DOMAIN, "bobpowerbase", {
                "device_id": [first_device, second_device], "operation": "alarms",
            }, blocking=True)
        client.write_gatt_char.assert_not_awaited()
        second.client.write_gatt_char.assert_not_awaited()
    finally:
        await second.async_shutdown()


@pytest.mark.parametrize("change", ("stop", "product", "session", "capability"))
async def test_all_targets_are_rechecked_after_pacing_before_actual_gatt(hass, fake_time, change):
    del fake_time
    first, second = runtime(hass), runtime(hass, address="AA:BB:CC:DD:EE:97")
    devices = [register(hass, c) for c in (first, second)]
    for child in (first, second):
        child.controller._normal.feed(LIGHT_REPLY)
    configuration.async_register_goodvibe_services(hass)

    async def pace(_cleanup):
        if change == "stop":
            second._command_scheduler._stop_epoch += 1
        elif change == "product":
            hass.config_entries.async_update_entry(second.entry, data={**second.entry.data, CONF_PROTOCOL_VARIANT: "elite"})
        elif change == "session":
            first._position_connection_generation += 1
        else:
            second.controller.choices.events.pop("deviceCharacteristicsSubscriptionLightEvent")
        return True

    with (
        patch.object(first, "async_ensure_connected", AsyncMock(return_value=True)),
        patch.object(second, "async_ensure_connected", AsyncMock(return_value=True)),
        patch.object(first, "_async_refresh_controller_auth", AsyncMock()),
        patch.object(second, "_async_refresh_controller_auth", AsyncMock()),
        patch.object(first.controller, "_pace", pace),
        pytest.raises(ServiceValidationError),
    ):
        await hass.services.async_call(DOMAIN, "bobpowerbase", {"device_id": devices, "operation": "light_color", "rgb_color": [1, 2, 3]}, blocking=True)
    first.client.write_gatt_char.assert_not_awaited()
    second.client.write_gatt_char.assert_not_awaited()
    for child in (first, second):
        await child.async_shutdown()


def pair_for(hass, topology):
    left = runtime(hass)
    if topology == "native":
        entry = MockConfigEntry(domain=DOMAIN, data={**left.entry.data, "pair_id": "bob-native", "pair_mode": "single_address"})
        entry.add_to_hass(hass)
        return SingleAddressPairedCoordinator(hass, entry, left), [left]
    right = runtime(hass, address="AA:BB:CC:DD:EE:97")
    entry = MockConfigEntry(domain=DOMAIN, data={**build_pair_entry_data(left.entry.data, right.entry.data, name="Bob pair"), "pair_connection_mode": topology})
    entry.add_to_hass(hass)
    return PairedBedCoordinator(hass, entry, {"left": left, "right": right}, connection_mode=topology), [left, right]


@pytest.mark.parametrize("topology", ("standalone", "native", "concurrent"))
async def test_public_preset_save_buttons_require_confirmation_and_keep_existing_targets(
    hass, fake_time, topology
):
    if topology == "standalone":
        owner = runtime(hass)
        physical = [owner]
    else:
        owner, physical = pair_for(hass, topology)
    register(hass, owner)
    for child in physical:
        child.async_ensure_connected = AsyncMock(return_value=True)
        child._async_refresh_controller_auth = AsyncMock()
    hass.config.components.add(DOMAIN)
    await hass.config_entries.async_forward_entry_setups(owner.entry, [Platform.BUTTON])
    await hass.async_block_till_done()
    registry = er.async_get(hass)

    async def call(domain, service, target, key, **data):
        entity_id = registry.async_get_entity_id("button", DOMAIN, target.entity_unique_id(key))
        assert entity_id is not None
        await hass.services.async_call(
            domain, service, {"entity_id": entity_id, **data}, blocking=True,
        )

    try:
        for index, (target, child) in enumerate(
            zip(entity_runtimes(owner), physical * (2 if topology == "native" else 1), strict=True)
        ):
            side = index if topology == "native" else 0
            for name, recall, save in (
                ("anti_snore", 0x46, 0x69), ("zero_gravity", 0x45, 0x66),
                ("tv", 0x58, 0x64), ("memory_1", 0x2E, 0x2B), ("memory_2", 0x2F, 0x2C),
            ):
                key = f"goodvibe_{name}"
                child.client.write_gatt_char.reset_mock()
                with raises_key("button_confirmation_required", ServiceValidationError):
                    await call("button", "press", target, f"{key}_long")
                child.client.write_gatt_char.assert_not_awaited()
                await call("button", "press", target, key)
                await call(DOMAIN, "press_confirmed", target, f"{key}_long", confirmed=True)
                assert [tuple(item.args[1][2:4]) for item in child.client.write_gatt_char.await_args_list] == [
                    (side, recall), (side, save),
                ]

        if topology == "concurrent":
            for child in physical:
                child.client.write_gatt_char.reset_mock()
            with raises_key("button_confirmation_required", ServiceValidationError):
                await call("button", "press", owner, "goodvibe_memory_1_long_both")
            # A connected client can still be setting up its notifications.
            physical[0]._link_ready = True
            physical[1]._link_ready = False
            with raises_key("bed_changed", ServiceValidationError):
                await call(DOMAIN, "press_confirmed", owner, "goodvibe_memory_1_long_both", confirmed=True)
            for child in physical:
                child.client.write_gatt_char.assert_not_awaited()
            physical[1]._link_ready = True
            await call(DOMAIN, "press_confirmed", owner, "goodvibe_memory_1_long_both", confirmed=True)
            for child in physical:
                assert [item.args[1].hex() for item in child.client.write_gatt_char.await_args_list] == [
                    "6e01002b9a",
                ]
    finally:
        await hass.config_entries.async_unload_platforms(owner.entry, [Platform.BUTTON])
        await owner.async_shutdown()
        await owner.entry._async_process_on_unload(hass)


@pytest.mark.parametrize("topology", ("concurrent", "sequential", "native"))
async def test_registered_paired_action_admits_live_sides_and_legitimate_reconnect(hass, fake_time, topology):
    del fake_time
    pair, physical = pair_for(hass, topology)
    device = register(hass, pair)
    writes = []

    def drop(child):
        if child.controller is not None:
            child.controller.on_disconnect()
        if child.client is not None:
            child.client.is_connected = False
        child._controller = child._client = None
        child._position_connection_generation += 1

    for child in physical:
        drop(child)

        async def connect(*_args, owner=child, **_kwargs):
            if owner.controller is None:
                owner._position_connection_generation += 1
                owner._client = MagicMock(is_connected=True)
                owner._client.write_gatt_char = AsyncMock(side_effect=lambda _char, packet, **_kw: writes.append((owner.address, packet)))
                owner._client.stop_notify = AsyncMock()
                owner._controller = GoodVibeController(owner, profile="ultra_sh", catalog=CATALOG)
                owner.controller._link = Link(owner.client, MagicMock(uuid="tx", properties=["write"], handle=1), MagicMock(uuid="rx"), False)
                owner.controller._normal.feed(LIGHT_REPLY)
            return True

        async def disconnect(*_args, owner=child, **_kwargs):
            drop(owner)
            return True

        child.async_ensure_connected = AsyncMock(side_effect=connect)
        child.async_connect = AsyncMock(side_effect=connect)
        child.async_disconnect = AsyncMock(side_effect=disconnect)
        child._async_refresh_controller_auth = AsyncMock()
    configuration.async_register_goodvibe_services(hass)
    try:
        await hass.services.async_call(DOMAIN, "bobpowerbase", {"device_id": device, "operation": "light_off"}, blocking=True)
        assert sorted(packet.hex() for _address, packet in writes) == (
            ["6e010075e4"] * len(physical)
        )
    finally:
        await pair.async_shutdown()
        await pair.entry._async_process_on_unload(hass)


@pytest.mark.parametrize("topology", ("standalone", "sequential", "native"))
async def test_real_registry_keeps_custom_light_identity_across_unknown_sessions_and_retires_withdrawn_product(hass, fake_time, topology):
    del fake_time
    if topology == "standalone":
        owner = runtime(hass)
        physical = [owner]
    else:
        owner, physical = pair_for(hass, topology)
    register(hass, owner)
    registry = er.async_get(hass)
    rows = []
    for index, view in enumerate(entity_runtimes(owner)):
        for domain, key in (("button", "goodvibe_light_off"), ("select", "light_timer")):
            row = registry.async_get_or_create(domain, DOMAIN, view.entity_unique_id(key), config_entry=owner.entry)
            row = registry.async_update_entity(row.entity_id, name=f"Custom Bob {domain} {index}", new_entity_id=f"{domain}.custom_bob_{index}")
            row = registry.async_update_entity_options(row.entity_id, "conversation", {"should_expose": False})
            rows.append(row)
    try:
        for phase in ("restore_unknown", "fresh_reply", "disconnected", "replacement_unknown"):
            for child in physical:
                if phase == "fresh_reply":
                    child.controller._normal.feed(LIGHT_REPLY)
                elif phase == "disconnected":
                    child.controller.on_disconnect()
                elif phase == "replacement_unknown":
                    child._controller = GoodVibeController(child, profile="ultra_sh", catalog=CATALOG)
            built = await async_setup_platforms_and_sweep(hass, owner.entry, owner, (Platform.BUTTON, Platform.SELECT))
            offered = {entity.unique_id for entity in built}
            assert all((row.unique_id in offered) == (phase == "fresh_reply") for row in rows)
            assert all(registry.async_get(row.entity_id) == row for row in rows)
            assert all(child.controller.menu_available("light") == (phase == "fresh_reply") for child in physical)
            await owner.entry._async_process_on_unload(hass)
        for child in physical:
            child.controller.product = replace(child.controller.product, light=False)
        await async_setup_platforms_and_sweep(hass, owner.entry, owner, (Platform.BUTTON, Platform.SELECT))
        assert all(registry.async_get(row.entity_id) is None for row in rows)
    finally:
        await owner.entry._async_process_on_unload(hass)
        await owner.async_shutdown()


@pytest.mark.parametrize("product", ("elite", "elite_sh"))
async def test_elite_keeps_registered_light_settings_without_offering_ultra_commands(hass, product):
    """Earlier releases offered Ultra light controls to Elite receivers after a reply."""
    owner = runtime(hass, product=product)
    register(hass, owner)
    registry = er.async_get(hass)
    saved = []
    for domain, key in (("button", "goodvibe_light_off"), ("select", "light_timer")):
        row = registry.async_get_or_create(
            domain, DOMAIN, owner.entity_unique_id(key), config_entry=owner.entry,
        )
        saved.append(registry.async_update_entity(row.entity_id, name=f"Custom {key}"))
    try:
        owner.controller._normal.feed(LIGHT_REPLY)
        built = await async_setup_platforms_and_sweep(
            hass, owner.entry, owner, (Platform.BUTTON, Platform.SELECT),
        )
        offered = {entity.unique_id for entity in built}
        assert owner.entity_unique_id("goodvibe_light") in offered
        assert all(row.unique_id not in offered for row in saved)
        assert all(registry.async_get(row.entity_id) == row for row in saved)
    finally:
        await owner.async_shutdown()


async def test_mlily_late_light_reply_keeps_existing_specs_and_default_select_behavior(hass, fake_time):
    del fake_time
    from tests.test_mlily import runtime as mlily_runtime

    coordinator = mlily_runtime(hass, "l3rm")
    controller = coordinator.controller
    assert not controller.has_dynamic_controller_entities and not controller.has_dynamic_buttons
    assert not controller.menu_available("light")
    button = next(spec for spec in controller.controller_button_specs if spec.key == "goodvibe_light_off")
    assert controller.supports_light_timer and controller.light_timer_available_fn is None
    options = controller.light_timer_options
    entity = light_timer(coordinator)
    assert entity.available
    controller._normal.feed(LIGHT_REPLY)
    assert controller.menu_available("light")
    assert button.key in {s.key for s in controller.controller_button_specs}
    assert options == controller.light_timer_options
    coordinator._controller = coordinator._offline_controller = None
    assert entity.available  # Prior specs retain their default, including absent controller.
    await coordinator.async_shutdown()


async def test_bob_select_availability_reacts_to_capability_state_in_correct_native_side_scope(hass, fake_time):
    del fake_time
    pair, physical = pair_for(hass, "native")
    register(hass, pair)
    controller = physical[0].controller
    controller._normal.feed(LIGHT_REPLY)
    entities = [light_timer(view) for view in entity_runtimes(pair)]
    light_spec = next(s for s in controller.controller_button_specs if s.key == "goodvibe_light_off")
    buttons = [ControllerActionButton(view, light_spec) for view in entity_runtimes(pair)]
    sides = []
    original = controller.menu_available
    def menu(name):
        sides.append(controller.command_side)
        return original(name)
    try:
        with patch.object(controller, "menu_available", menu):
            assert all(entity.available for entity in entities)
        assert sides == ["left", "right"]
        controller.on_disconnect()
        assert all(not entity.available for entity in entities)
        assert all(not button.available for button in buttons)
        for entity in entities:
            with patch.object(entity, "async_write_ha_state") as refresh:
                entity._handle_controller_state_update(ControllerState({STATUS: "capability_changed"}))
            refresh.assert_called_once()
        controller._normal.feed(LIGHT_REPLY)
        assert all(entity.available for entity in entities)
        physical[0]._controller = physical[0]._offline_controller = None
        assert all(not entity.available for entity in entities)
    finally:
        await pair.async_shutdown()
