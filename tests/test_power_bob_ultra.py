"""Power Bob Ultra's signed frames, distinct setup and linked controls."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from homeassistant.components import bluetooth
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import _build_paired_children, config_flow, const
from custom_components.adjustable_bed.beds.rize_contempo_iii import (
    PowerBobUltraController,
    require_receiver,
)
from custom_components.adjustable_bed.button import (
    ControllerActionButton,
    PairedBedCombinedButton,
    PairedBedGestureReleaseButton,
    _button_entities_for,
    _combined_button_entities_for,
)
from custom_components.adjustable_bed.codec.okin_5a import command, request
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.light import AdjustableBedOnOffLight, _light_entities_for
from custom_components.adjustable_bed.paired_coordinator import (
    PairedBedCoordinator,
    PairedSideError,
)
from custom_components.adjustable_bed.paired_topology import ConcurrentTwoLinkTopology
from custom_components.adjustable_bed.pairing import (
    build_pair_entry_data,
    supports_single_address_pairing,
)
from custom_components.adjustable_bed.profiles.power_bob_ultra import POWER_BOB_ULTRA
from custom_components.adjustable_bed.profiles.rize_contempo_iii import TEARDOWN
from custom_components.adjustable_bed.state_keys import MASSAGE_ACTIVE, UNDER_BED_LIGHTS_ON
from custom_components.adjustable_bed.switch import _switch_entities_for
from tests.hold_lease_wire import leased_hold
from tests.power_bob_ultra_vectors import VECTORS
from tests.test_rize_contempo_iii import (
    ADDRESS,
    CLARITY,
    POWER_BOB,
    RIGHT,
    packet,
    receiver,
    scanner_view,
    selection,
    written,
)

FRAMES = {action: bytes.fromhex(literal) for _, action, literal in VECTORS}
HOLDS = {
    "head_up", "head_down", "feet_up", "feet_down",
    "massage_head_up_held", "massage_head_down_held",
    "massage_foot_up_held", "massage_foot_down_held",
}


@pytest.mark.parametrize(("vector", "action", "literal"), VECTORS, ids=[row[0] for row in VECTORS])
def test_signed_frames(vector, action, literal):
    expected = bytes.fromhex(literal)
    encoded = request(expected[1]) if len(expected) == 4 else command(expected[5], expected[4])
    assert encoded == expected, vector
    if action == "activate":
        assert POWER_BOB_ULTRA.wake == (expected,)
    elif action == "teardown":
        assert expected == TEARDOWN
    else:
        assert POWER_BOB_ULTRA.frame(action.removeprefix("join_")) == expected


def test_detection_keeps_an_explicit_choice():
    result = detect_bed_type_detailed(packet())
    assert result.bed_type == const.BED_TYPE_OKIN_NORDIC
    assert result.confidence == 0.5
    assert POWER_BOB in result.ambiguous_types
    assert POWER_BOB not in (detect_bed_type_detailed(packet(name=b"iflex")).ambiguous_types or ())


@pytest.mark.parametrize("source", (None, "proxy-b", "hci0"))
def test_raw_name_must_qualify_the_selected_source(hass, monkeypatch, source):
    info = packet()
    scanner = scanner_view(info)
    monkeypatch.setattr(
        bluetooth, "async_scanner_by_source",
        lambda _hass, selected: scanner if selected == scanner.source else None,
    )
    if source == info.source:
        require_receiver(hass, ADDRESS, bed_type=POWER_BOB, source=source)
        info.raw = packet(name=b"Other bed", age=0.25).raw
    with pytest.raises(BedNotConnectedError):
        require_receiver(hass, ADDRESS, bed_type=POWER_BOB, source=source)


@pytest.mark.parametrize("qualifying", (True, False))
async def test_source_uses_its_own_raw_packet(hass, monkeypatch, qualifying):
    from habluetooth import BaseHaRemoteScanner, central_manager
    from habluetooth.manager import BluetoothManager
    from homeassistant.components.bluetooth import api
    from homeassistant.components.bluetooth.const import DATA_MANAGER

    manager = BluetoothManager()
    monkeypatch.setattr(central_manager.CentralBluetoothManager, "manager", manager)
    monkeypatch.setitem(hass.data, DATA_MANAGER, manager)
    monkeypatch.setattr(bluetooth, "async_last_service_info", api.async_last_service_info)
    monkeypatch.setattr(bluetooth, "async_scanner_by_source", api.async_scanner_by_source)
    stronger = BaseHaRemoteScanner("stronger", "stronger", connectable=True)
    selected = BaseHaRemoteScanner("selected", "selected", connectable=True)
    remove_stronger = manager.async_register_scanner(stronger)
    remove_selected = manager.async_register_scanner(selected)
    info = packet()
    try:
        stronger._async_on_raw_advertisement(ADDRESS, -35, info.raw, {}, info.time)
        raw = info.raw if qualifying else packet(name=b"Other bed").raw
        selected._async_on_raw_advertisement(ADDRESS, -70, raw, {}, info.time)
        observed = api.async_last_service_info(hass, ADDRESS, connectable=True)
        assert observed is not None and observed.source == "stronger"
        if qualifying:
            require_receiver(hass, ADDRESS, bed_type=POWER_BOB, source="selected")
        else:
            with pytest.raises(BedNotConnectedError):
                require_receiver(hass, ADDRESS, bed_type=POWER_BOB, source="selected")
    finally:
        remove_selected()
        remove_stronger()


@pytest.mark.parametrize(
    "qualifying,initial",
    [
        (True, "cached"),
        (False, "cached"),
        (True, "empty"),
        (True, "passive"),
        (True, "stale"),
        (True, "preferred"),
    ],
)
async def test_auto_setup_uses_connectable_scanner(
    hass, monkeypatch, mock_establish_connection, qualifying, initial,
):
    from habluetooth import BaseHaRemoteScanner, central_manager
    from habluetooth.manager import BluetoothManager
    from homeassistant.components.bluetooth import api
    from homeassistant.components.bluetooth.const import DATA_MANAGER

    manager = BluetoothManager()
    monkeypatch.setattr(central_manager.CentralBluetoothManager, "manager", manager)
    monkeypatch.setitem(hass.data, DATA_MANAGER, manager)
    for name in (
        "async_last_service_info", "async_scanner_by_source",
        "async_scanner_devices_by_address", "async_ble_device_from_address",
    ):
        monkeypatch.setattr(bluetooth, name, getattr(api, name))
    selected = BaseHaRemoteScanner("selected", "selected", connectable=True)
    passive = BaseHaRemoteScanner("passive", "passive", connectable=False)
    stale = BaseHaRemoteScanner("stale", "stale", connectable=True)
    remove_stale = manager.async_register_scanner(stale)
    remove_selected = manager.async_register_scanner(selected)
    remove_passive = manager.async_register_scanner(passive)
    client = receiver()
    client._connected_scanner = selected
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = client
    monkeypatch.setattr("bleak_retry_connector.establish_connection", mock_establish_connection)
    info = packet(name=b"Bed iFlex" if qualifying else b"Other bed")
    passive_info = packet(name=b"iFlex passive" if not qualifying else b"Other bed", age=0.25)

    def publish_packets():
        if initial != "passive":
            passive._async_on_raw_advertisement(ADDRESS, -35, passive_info.raw, {}, passive_info.time)
        selected._async_on_raw_advertisement(ADDRESS, -70, info.raw, {}, info.time)

    def register_callback(hass, callback, address):
        unsubscribe = api.async_register_advertisement_callback(hass, callback, address)
        asyncio.get_running_loop().call_soon(publish_packets)
        return unsubscribe

    try:
        if initial == "cached":
            publish_packets()
            merged = api.async_last_service_info(hass, ADDRESS, connectable=False)
            assert merged is not None and merged.source == "passive"
        else:
            if initial == "passive":
                passive._async_on_raw_advertisement(
                    ADDRESS, -35, passive_info.raw, {}, passive_info.time,
                )
            monkeypatch.setattr(config_flow, "_PROBE_ADVERTISEMENT_WAIT_SECONDS", 0.05)
            if initial in ("stale", "preferred"):
                old_info = packet(name=b"Bed iFlex", age=100)
                stale._async_on_raw_advertisement(ADDRESS, -30, old_info.raw, {}, old_info.time)
                prediction = config_flow.async_predict_path(hass, ADDRESS, "auto")
                assert prediction.chosen is not None and prediction.chosen.source == "stale"
            monkeypatch.setattr(bluetooth, "async_register_advertisement_callback", register_callback)
        flow = config_flow.AdjustableBedConfigFlow()
        flow.hass = hass
        preferred = "stale" if initial == "preferred" else "auto"
        report = await flow._probe_capabilities(
            ADDRESS, preferred, POWER_BOB, wait_progress=Mock() if initial != "cached" else None,
        )
        if initial in ("stale", "preferred"):
            merged = api.async_last_service_info(hass, ADDRESS, connectable=True)
            assert merged is not None and merged.source == "stale"
        if initial == "preferred":
            assert report.error == "not_advertising"
            mock_establish_connection.assert_not_awaited()
            return
        if initial == "cached":
            assert report.predicted_path is not None and report.predicted_path.source == "selected"
        assert report.source == ("selected" if qualifying else None)
        assert report.iflex_verified_bed_type == (POWER_BOB if qualifying else None), report.error
        assert mock_establish_connection.await_count == int(qualifying)
        assert client.disconnect.await_count == int(qualifying)
        client.write_gatt_char.assert_not_awaited()
    finally:
        remove_passive()
        remove_selected()
        remove_stale()


def _wire_receivers(monkeypatch, mock_establish_connection, clients):
    monkeypatch.setattr(
        bluetooth, "async_last_service_info", lambda _hass, address, **_kw: packet(address),
    )
    scanner = scanner_view(*(packet(address) for address in clients))
    monkeypatch.setattr(
        bluetooth, "async_scanner_by_source",
        lambda _hass, source: scanner if source == scanner.source else None,
    )
    monkeypatch.setattr(
        bluetooth, "async_scanner_devices_by_address",
        lambda _hass, address, **_kw: [SimpleNamespace(scanner=scanner)] if address in clients else [],
    )
    for client in clients.values():
        client._connected_scanner = scanner
    mock_establish_connection.side_effect = lambda _cls, device, *_a, **_kw: clients[device.address]


@pytest.mark.parametrize("confirmation", (None, RIGHT))
async def test_runtime_rejects_another_apps_or_addresses_confirmation(
    hass, monkeypatch, mock_establish_connection, confirmation,
):
    client = receiver()
    _wire_receivers(monkeypatch, mock_establish_connection, {ADDRESS: client})
    data = selection(bed_type=POWER_BOB)
    data[const.CONF_POWER_BOB_ULTRA_RECEIVER] = confirmation
    data[const.IFLEX_RECEIVER_KEYS[CLARITY]] = ADDRESS
    entry = MockConfigEntry(domain=const.DOMAIN, data=data)
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._max_retries = 1
    try:
        assert not await coordinator.async_connect()
        mock_establish_connection.assert_not_called()
        assert written(client) == []
    finally:
        await coordinator.async_shutdown()


async def test_unexpected_link_loss_clears_assumed_accessories(hass, monkeypatch, mock_establish_connection):
    original, replacement = receiver(), receiver()
    peers = {ADDRESS: original}
    _wire_receivers(monkeypatch, mock_establish_connection, peers)
    entry = MockConfigEntry(domain=const.DOMAIN, data=selection(bed_type=POWER_BOB))
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._max_retries = 1
    try:
        assert await coordinator.async_connect()
        await coordinator.async_execute_controller_command(lambda c: c.lights_on())
        await coordinator.async_execute_controller_command(lambda c: c.massage_on())
        assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is True
        assert coordinator.controller_state.get(MASSAGE_ACTIVE) is True

        original.is_connected = False
        coordinator._on_disconnect(original)
        replacement._connected_scanner = original._connected_scanner
        peers[ADDRESS] = replacement
        assert await coordinator.async_connect()
        assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is None
        assert coordinator.controller_state.get(MASSAGE_ACTIVE) is None
        assert written(replacement) == [FRAMES["activate"]]
    finally:
        await coordinator.async_shutdown()


async def test_control_surface_and_discrete_writes(hass, monkeypatch, mock_establish_connection):
    client = receiver(properties=("write", "write-without-response"))
    _wire_receivers(monkeypatch, mock_establish_connection, {ADDRESS: client})
    entry = MockConfigEntry(domain=const.DOMAIN, data=selection(bed_type=POWER_BOB))
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._max_retries = 1
    try:
        assert await coordinator.async_connect()
        ctrl = coordinator.controller
        assert isinstance(ctrl, PowerBobUltraController)
        assert len(set(FRAMES.values())) == 33
        assert set(ctrl.profile.frames) == {
            name for name in FRAMES if not name.startswith("join_") and name not in {"activate", "teardown"}
        }
        assert not supports_single_address_pairing(POWER_BOB)
        assert not ctrl.memory_slot_count
        assert [spec.key for spec in ctrl.motor_control_specs] == ["head", "feet"]
        assert all(
            spec.hold is not None and spec.hold.start_delay_ms == 500
            for spec in ctrl.motor_control_specs
        )
        assert set(ctrl.held_control_options) == HOLDS

        buttons = {}
        for button in _button_entities_for(hass, coordinator):
            button.hass = hass
            key = (
                button._spec.key if isinstance(button, ControllerActionButton)
                else button.entity_description.key
            )
            buttons[key] = button
        assert set(buttons) == {
            "connect", "disconnect", "stop", "release_held_control", "light_cycle",
            "preset_flat", "preset_anti_snore", "preset_lounge", "preset_zero_g",
            "massage_head_up", "massage_head_down", "massage_foot_up", "massage_foot_down",
            *(f"{POWER_BOB}_{action}" for action in (
                "head_up_max", "head_down_max", "feet_up_max", "feet_down_max", "save_zero_g",
                "save_lounge", "massage_wave_1", "massage_wave_2", "massage_wave_3",
                "massage_head_up_held", "massage_head_down_held",
                "massage_foot_up_held", "massage_foot_down_held",
            )),
        }
        assert written(client) == [FRAMES["activate"]]
        for action in ("flat", "zero_g", "anti_snore", "lounge"):
            await buttons[f"preset_{action}"].async_press()
            assert written(client)[-1] == FRAMES[action]
        for action in ("save_zero_g", "save_lounge"):
            save = buttons[f"{POWER_BOB}_{action}"]
            assert isinstance(save, ControllerActionButton)
            before = written(client)
            with pytest.raises(ServiceValidationError):
                await save.async_press()
            with pytest.raises(ServiceValidationError):
                await save.async_press_confirmed(False)
            assert written(client) == before
            await save.async_press_confirmed(True)
            assert written(client) == [*before, FRAMES[action]]
        for action in ("massage_head_up", "massage_head_down", "massage_foot_up", "massage_foot_down"):
            before = written(client)
            await buttons[action].async_press()
            assert written(client) == [*before, FRAMES[action]]
        for action in (
            "head_up_max", "head_down_max", "feet_up_max", "feet_down_max",
            "massage_wave_1", "massage_wave_2", "massage_wave_3",
        ):
            before = written(client)
            await buttons[f"{POWER_BOB}_{action}"].async_press()
            assert written(client) == [*before, FRAMES[action]]

        (light,) = _light_entities_for(hass, coordinator)
        (massage,) = _switch_entities_for(hass, coordinator)
        assert isinstance(light, AdjustableBedOnOffLight)
        for entity in (light, massage):
            entity.hass = hass
            monkeypatch.setattr(entity, "async_write_ha_state", Mock())
            assert entity.assumed_state
        start = len(written(client))
        await light.async_turn_on()
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is True
        await buttons["light_cycle"].async_press()
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is True
        await light.async_turn_off()
        assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is False
        await massage.async_turn_on()
        assert coordinator.controller_state[MASSAGE_ACTIVE] is True
        hold_frame = FRAMES["massage_head_down_held"]
        hold_started = asyncio.Event()

        async def record_hold(_char, frame, **_):
            if frame == hold_frame:
                hold_started.set()

        client.write_gatt_char.side_effect = record_hold
        for end_hold in (buttons["release_held_control"].async_press, massage.async_turn_off):
            hold_started.clear()
            async with asyncio.timeout(1), asyncio.TaskGroup() as tasks:
                tasks.create_task(coordinator.async_execute_controller_command(
                    lambda c: c.hold_control("massage_head_down_held", 10_000),
                ))
                await hold_started.wait()
                await end_hold()
        assert coordinator.controller_state[MASSAGE_ACTIVE] is False
        await buttons["stop"].async_press()
        assert await coordinator.async_disconnect()
        assert written(client)[start:] == [
            FRAMES[action] for action in (
                "light_on", "light_color", "light_off", "massage_on",
                "massage_head_down_held", "massage_head_down_held",
                "massage_off", "head_up", "stop", "teardown",
            )
        ]
        assert all(call.kwargs["response"] for call in client.write_gatt_char.await_args_list)
        client.read_gatt_char.assert_not_awaited()
        client.start_notify.assert_not_awaited()
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("control", sorted(HOLDS))
async def test_lease_ends_without_a_release_packet(control):
    wire = await leased_hold(
        POWER_BOB, lambda c: c.hold_control(control, 350), end_after_s=0.65, end="expire",
    )
    assert [item.at_ms for item in wire.held] == [0, 200, 400, 600]
    assert {item.data for item in wire.held} == {FRAMES[control]}
    assert not wire.after


@pytest.mark.parametrize("wrong_source", (True, False))
async def test_both_requires_two_qualified_links_and_cancels_asymmetric_holds(
    hass, monkeypatch, mock_establish_connection, wrong_source,
):
    left, right = receiver(), receiver(RIGHT)
    _wire_receivers(monkeypatch, mock_establish_connection, {ADDRESS: left, RIGHT: right})
    if wrong_source:
        right._connected_scanner = SimpleNamespace(source="proxy-b")
    data = build_pair_entry_data(
        selection(bed_type=POWER_BOB), selection(RIGHT, bed_type=POWER_BOB), name="Pair",
    )
    entry = MockConfigEntry(domain=const.DOMAIN, data=data)
    entry.add_to_hass(hass)
    children = _build_paired_children(hass, entry)
    pair = PairedBedCoordinator(hass, entry, children)
    assert isinstance(pair._topology, ConcurrentTwoLinkTopology)
    for child in children.values():
        child._max_retries = 1
        await child.async_prime_offline_controller()
    try:
        buttons = {
            button.entity_description.key: button
            for button in _combined_button_entities_for(pair, list(children.values()))
            if isinstance(button, PairedBedCombinedButton)
        }
        assert f"{POWER_BOB}_save_zero_g" not in buttons
        assert f"{POWER_BOB}_save_lounge" not in buttons
        await PairedBedGestureReleaseButton(pair).async_press()
        assert written(left) == written(right) == []
        light_on = buttons[f"{POWER_BOB}_light_on"]
        if wrong_source:
            with pytest.raises(PairedSideError):
                await light_on.async_press()
            assert set(written(left)) <= {FRAMES["activate"], FRAMES["teardown"]}
            assert written(right) == []
            return
        await light_on.async_press()
        await buttons["light_cycle"].async_press()
        await buttons[f"{POWER_BOB}_light_off"].async_press()
        await buttons[f"{POWER_BOB}_massage_on"].async_press()
        await buttons[f"{POWER_BOB}_massage_off"].async_press()
        await pair.async_stop_command(side=const.SIDE_BOTH)
        expected = [
            FRAMES[action] for action in (
                "activate", "light_on", "light_color", "light_off", "massage_on", "massage_off", "stop",
            )
        ]
        assert written(left) == written(right) == expected

        hold = FRAMES["massage_foot_up_held"]
        left_started = asyncio.Event()

        async def left_write(_char, frame, **_):
            if frame == hold:
                left_started.set()

        async def right_write(_char, frame, **_):
            if frame == hold:
                await left_started.wait()
                right.is_connected = False
                raise BedNotConnectedError()

        left.write_gatt_char.side_effect = left_write
        right.write_gatt_char.side_effect = right_write
        with pytest.raises(PairedSideError):
            await pair.async_execute_controller_command(
                lambda c: c.hold_control("massage_foot_up_held", 10_000), side=const.SIDE_BOTH,
            )
        assert written(left) == written(right) == [*expected, hold]
        await pair.async_shutdown()
        assert written(left) == [*expected, hold, FRAMES["teardown"]]
        assert written(right) == [*expected, hold]
    finally:
        await pair.async_shutdown()
