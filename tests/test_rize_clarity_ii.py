"""Frozen A174 catalog and app-specific admission tests."""

from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from aioesphomeapi.model import BluetoothProxyFeature
from bleak_esphome.backend.client import ESPHomeClient
from homeassistant.components import bluetooth
from homeassistant.config_entries import SOURCE_RECONFIGURE
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const
from custom_components.adjustable_bed.codec.okin_5a import command, request
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.pairing import supports_single_address_pairing
from custom_components.adjustable_bed.profiles.rize_clarity_ii import RIZE_CLARITY_II
from custom_components.adjustable_bed.profiles.rize_contempo_iii import RIZE_CONTEMPO_III, TEARDOWN
from tests.form_helpers import past_fitting_apps
from tests.rize_clarity_ii_vectors import VECTORS
from tests.test_config_flow import _fresh_gate
from tests.test_okin_family_flow import ADDRESS, finish_check
from tests.test_rize_contempo_iii import (
    APP_FRAMES,
    BED,
    CLARITY,
    CLARITY_FRAMES,
    JEROME,
    MFIRM,
    POWER_BOB,
    RIGHT,
    TRANSFORMER,
    packet,
    receiver,
    scanner_device,
    selection,
    written,
)
from tests.test_vibradorm_family_flow import bluetooth_patches


@pytest.mark.parametrize(
    ("vector", "action", "literal", "reachable"), VECTORS, ids=[row[0] for row in VECTORS],
)
def test_frozen_literals(vector, action, literal, reachable):
    expected = bytes.fromhex(literal)
    encoded = request(expected[1]) if len(expected) == 4 else command(expected[5], expected[4])
    assert encoded == expected, vector
    if action == "activate":
        assert RIZE_CLARITY_II.wake == (expected,)
    elif action == "teardown":
        assert expected == TEARDOWN
    elif reachable:
        assert RIZE_CLARITY_II.frame(action) == expected
    else:
        assert action not in RIZE_CLARITY_II.frames


async def test_catalog_and_entity_surface(hass):
    entry = MockConfigEntry(domain=const.DOMAIN, data=selection(bed_type=CLARITY))
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    ctrl = await create_controller(coordinator, CLARITY, None, None)
    assert set(RIZE_CLARITY_II.frames) == set(CLARITY_FRAMES) - {"activate", "teardown"}
    assert len(CLARITY_FRAMES) == 29
    contempo = set(RIZE_CONTEMPO_III.frames.values()) | {*RIZE_CONTEMPO_III.wake, TEARDOWN}
    assert len(contempo.intersection(CLARITY_FRAMES.values())) == 25
    assert [spec.key for spec in ctrl.motor_control_specs] == ["back", "feet"]
    assert not ctrl.has_lumbar_support
    assert not supports_single_address_pairing(CLARITY)
    assert set(ctrl.held_control_options) == {
        "head_up", "head_down", "feet_up", "feet_down", "massage_up_held", "massage_down_held",
    }
    for inactive in ("lumbar_up", "lumbar_down"):
        with pytest.raises(ServiceValidationError):
            ctrl.validate_hold_control(inactive, 200)
    assert {spec.key for spec in ctrl.controller_button_specs} == {
        "release_held_control",
        *(f"{CLARITY}_{key}" for key in (
            "head_up_max", "head_down_max", "feet_up_max", "feet_down_max", "save_zero_g",
            "save_incline", "save_lounge", "massage_wave_1", "massage_wave_2", "massage_wave_3",
            "massage_up_held", "massage_down_held", "light_off",
        )),
    }


@pytest.mark.parametrize("bed_type", (CLARITY, JEROME, MFIRM, TRANSFORMER))
@pytest.mark.parametrize("lookalike", [b"iFlex", b"iflex"])
async def test_reconfigure_requires_new_owner_confirmation_and_live_probe(
    hass, enable_custom_integrations, lookalike, bed_type,
):
    confirmation_key = const.IFLEX_RECEIVER_KEYS[bed_type]
    entry = MockConfigEntry(domain=const.DOMAIN, data=selection(bed_type=BED), unique_id=ADDRESS)
    entry.add_to_hass(hass)
    before = dict(entry.data)
    client = receiver(properties=("write",))
    info = packet(name=lookalike, source="AA:BB:CC:DD:EE:FF")
    sighting = scanner_device(info)
    client._connected_scanner = sighting.scanner
    manager = hass.config_entries.flow
    with ExitStack() as stack:
        connect = bluetooth_patches(stack, client)
        stack.enter_context(
            patch.object(bluetooth, "async_last_service_info", return_value=info)
        )
        stack.enter_context(patch.object(
            bluetooth, "async_scanner_devices_by_address", return_value=[sighting],
        ))
        stack.enter_context(patch.object(
            bluetooth, "async_scanner_by_source", return_value=sighting.scanner,
        ))
        result = await manager.async_init(
            const.DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
        )
        flow_id = result["flow_id"]
        result = await past_fitting_apps(hass, result)
        assert result["step_id"] == "reconfigure_bed_type"
        result = await manager.async_configure(flow_id, {const.CONF_BED_TYPE: bed_type})
        assert result["step_id"] == f"{bed_type}_confirm"
        assert result["description_placeholders"] == {"address": ADDRESS}
        result = await manager.async_configure(flow_id, {"confirm": False})
        assert result["errors"] == {"confirm": f"{bed_type}_confirm"}
        connect.assert_not_awaited()
        result = await manager.async_configure(flow_id, {"confirm": True})
        result = await finish_check(hass, result)
        assert entry.data == before
        if lookalike == b"iFlex":
            connect.assert_awaited_once()
            assert not connect.await_args.kwargs["use_services_cache"]
            assert result["step_id"] == "migration_confirm"
            with patch.object(hass.config_entries, "async_schedule_reload"):
                result = await manager.async_configure(flow_id, {"action": "apply"})
            assert result["reason"] == "migration_applied"
            assert entry.data[confirmation_key] == ADDRESS
            assert entry.data[const.CONF_PROFILE_ID] == bed_type
            assert const.CONF_RIZE_CONTEMPO_III_RECEIVER not in entry.data
        else:
            connect.assert_not_awaited()
            assert result["step_id"] == "migration_check_failed"
            result = await manager.async_configure(flow_id, {"action": "keep"})
            assert result["reason"] == "migration_kept"
            assert entry.data[const.CONF_BED_TYPE] == BED
            assert entry.data[const.CONF_RIZE_CONTEMPO_III_RECEIVER] == ADDRESS
            assert confirmation_key not in entry.data
    client.write_gatt_char.assert_not_awaited()
    client.read_gatt_char.assert_not_awaited()
    client.start_notify.assert_not_awaited()


@pytest.mark.parametrize("bed_type", (CLARITY, JEROME, TRANSFORMER))
@pytest.mark.parametrize("confirmation", (None, RIGHT))
async def test_runtime_cannot_borrow_contempo_confirmation(
    hass, monkeypatch, mock_coordinator_connected, mock_establish_connection,
    mock_async_ble_device_from_address, confirmation, bed_type,
):
    confirmation_key = const.IFLEX_RECEIVER_KEYS[bed_type]
    data = {**selection(), const.CONF_BED_TYPE: bed_type, confirmation_key: confirmation}
    entry = MockConfigEntry(domain=const.DOMAIN, data=data)
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._max_retries = 1
    monkeypatch.setattr(bluetooth, "async_last_service_info", lambda *_a, **_kw: packet())
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    with pytest.raises(BedNotConnectedError):
        await create_controller(coordinator, bed_type, None, None)
    assert not await coordinator.async_connect()
    mock_establish_connection.assert_not_awaited()
    await coordinator.async_shutdown()


@pytest.mark.parametrize("bed_type", (CLARITY, JEROME, MFIRM, POWER_BOB, TRANSFORMER))
@pytest.mark.parametrize("runtime", (False, True), ids=("setup", "runtime"))
@pytest.mark.parametrize("outcome", ("fresh", "wrong_source", "wrong_role", "host_cache_only"))
async def test_admission_uses_only_fresh_proxy_table(
    hass, monkeypatch, mock_coordinator_connected, mock_establish_connection,
    mock_async_ble_device_from_address, runtime, outcome, bed_type,
):
    old = receiver(properties=("write",))
    fresh = receiver(properties=("read",) if outcome == "wrong_role" else ("write",))
    info = packet(source="proxy")
    sighting = scanner_device(info)
    for client in (old, fresh):
        client._backend = Mock(spec=ESPHomeClient)
        client._backend._client = Mock()
        client._backend._address_as_int = int(ADDRESS.replace(":", ""), 16)
        client._backend._source = "proxy"
        client._backend._feature_flags = BluetoothProxyFeature.REMOTE_CACHING
        if outcome != "host_cache_only":
            client._backend._feature_flags |= BluetoothProxyFeature.CACHE_CLEARING
        client._connected_scanner = sighting.scanner
        client.clear_cache = AsyncMock(return_value=True)
    if outcome == "wrong_source":
        fresh._connected_scanner = SimpleNamespace(source="other-proxy")
    mock_establish_connection.side_effect = [old, fresh]
    monkeypatch.setattr(bluetooth, "async_last_service_info", lambda *_a, **_kw: info)
    monkeypatch.setattr(
        bluetooth, "async_scanner_by_source",
        lambda _hass, source: sighting.scanner if source == info.source else None,
    )
    monkeypatch.setattr(bluetooth, "async_scanner_devices_by_address",
                        lambda *_a, **_kw: [sighting])
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    mock_async_ble_device_from_address.return_value.details = {"source": info.source}
    expected = outcome == "fresh"
    if runtime:
        entry = MockConfigEntry(domain=const.DOMAIN, data=selection(bed_type=bed_type))
        entry.add_to_hass(hass)
        coordinator = AdjustableBedCoordinator(hass, entry)
        coordinator._max_retries = 1
        try:
            assert await coordinator.async_connect() is expected
            assert written(fresh) == ([APP_FRAMES[bed_type]["activate"]] if expected else [])
        finally:
            await coordinator.async_shutdown()
        assert written(fresh) == (
            [APP_FRAMES[bed_type]["activate"], APP_FRAMES[bed_type]["teardown"]] if expected else []
        )
    else:
        flow = config_flow.AdjustableBedConfigFlow()
        flow.hass = hass
        evidence, device = _fresh_gate("proxy", -55)
        device.address = ADDRESS
        monkeypatch.setattr(config_flow, "async_gate_connection", lambda *_a, **_kw: (evidence, device))
        monkeypatch.setattr("bleak_retry_connector.establish_connection", mock_establish_connection)
        report = await flow._probe_capabilities(ADDRESS, "auto", bed_type)
        assert report.iflex_verified_bed_type == (bed_type if expected else None)
        fresh.write_gatt_char.assert_not_awaited()
    assert old.clear_cache.await_count == (0 if outcome == "host_cache_only" else 1)
    assert mock_establish_connection.await_count == (1 if outcome == "host_cache_only" else 2)
    assert all(not call.kwargs["use_services_cache"] for call in mock_establish_connection.await_args_list)
    old.write_gatt_char.assert_not_awaited()
    for client in (old, fresh):
        client.read_gatt_char.assert_not_awaited()
        client.start_notify.assert_not_awaited()
