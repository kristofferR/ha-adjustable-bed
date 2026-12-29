"""Setup, exact transport and real Home Assistant actions for 智能床遥控器."""

import asyncio
from contextlib import ExitStack, nullcontext
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest
from aioesphomeapi.model import BluetoothProxyFeature
from bleak import BleakClient
from bleak.backends.device import BLEDevice
from bleak_esphome.backend.client import ESPHomeClient
from bleak_retry_connector import establish_connection
from habluetooth import HaBleakClientWrapper
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.richmat_blbm import BlbmController
from custom_components.adjustable_bed.bluetooth_freshness import (
    AdvertisementEvidence,
    FreshnessStatus,
)
from custom_components.adjustable_bed.bluetooth_transport import (
    FreshProxyBleakClient,
    TransportClass,
    client_source,
)
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import (
    RICHMAT_BLBM_APP_CANDIDATE,
    detect_bed_type,
    detect_bed_type_detailed,
    detect_new_bed,
)
from custom_components.adjustable_bed.discovery_hints import manifest_matchers
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.pairing import side_setup
from custom_components.adjustable_bed.profile_recommendations import _watches
from custom_components.adjustable_bed.profiles import richmat_blbm as profile
from custom_components.adjustable_bed.runtime_data import loaded_runtime
from scripts import wire_inputs
from scripts.wire_beds.richmat_blbm import (
    ALARM_OFF,
    ALARM_ON,
    LAYOUT_KEYS,
    MOVEMENT,
    PRESETS,
    STARTUP,
    STOP,
)
from scripts.wire_snapshot import FakeServices
from tests.form_helpers import (
    finish_new_bed,
    form_answers,
    form_fields,
    options_of,
    past_fitting_apps,
    select_options,
    start_new_bed,
    suggested,
)
from tests.hold_lease_wire import virtual_clock
from tests.test_bluetooth_matchers import _gate
from tests.test_config_flow import _fresh_gate, _typed_address
from tests.test_reconfigure_changes import LEFT, RIGHT, combined_bed
from tests.test_sleepys_family_flow import entry_for, finish_check, reconfigure
from tests.test_vibradorm_family_flow import bluetooth_patches

ADDRESS = "AA:BB:CC:DD:EE:AB"
APP = "智能床遥控器 (Richmat) app · Richmat"
WRITE = "6e500012-b5a3-f393-e0a9-e50e24dcca9e"
DEVICE_INFORMATION = "0000180a-0000-1000-8000-00805f9b34fb"
CLASSIC = const.BED_TYPE_RICHMAT_CLASSIC_APPS
BLBM_CHOICE = f"{CLASSIC}:blbm"


def advertisement(
    name, *, local_name=True, device_name="Peripheral", services=(DEVICE_INFORMATION,),
):
    encoded_name = name.encode()
    raw = bytes((len(encoded_name) + 1, 9)) + encoded_name if local_name else b""
    return SimpleNamespace(
        address=ADDRESS, name=name, raw=raw,
        device=SimpleNamespace(name=device_name, address=ADDRESS),
        advertisement=SimpleNamespace(
            local_name=name if local_name else None, service_uuids=list(services),
            service_data={}, manufacturer_data={},
        ),
        service_uuids=list(services),
        service_data={}, manufacturer_data={}, source="local", time=0, connectable=True, rssi=-55,
    )


@pytest.mark.parametrize("name", ["6bRm suffix", "b6Ru", "qrrm42", "zR51"])
def test_discovery_is_an_app_candidate_with_no_layout_inference(name):
    found = detect_bed_type_detailed(advertisement(name))
    assert "name:richmat_blbm_app_candidate" in found.signals
    assert const.BED_TYPE_RICHMAT_CLASSIC_APPS in [found.bed_type, *(found.ambiguous_types or ())]
    assert found.confidence < .7 or found.bed_type != const.BED_TYPE_RICHMAT_CLASSIC_APPS


@pytest.mark.parametrize(
    "advert",
    [
        advertisement("PS100"),
        advertisement("BM2000"),
        advertisement("QQRM"),
        advertisement("ZZZ0 Demo", device_name="6BRM"),
        advertisement("QRRM", local_name=False),
        advertisement("QRRM", device_name=None),
        advertisement("QRRM", services=()),
    ],
)
def test_aliases_require_a_packet_name_system_name_and_service_metadata(advert):
    assert "name:richmat_blbm_app_candidate" not in detect_bed_type_detailed(advert).signals


def test_all_scan_aliases_reach_discovery():
    patterns = [row["local_name"] for row in manifest_matchers() if "local_name" in row]
    assert len(set(profile.SCAN_PREFIXES)) == 254
    for prefix in profile.SCAN_PREFIXES:
        name = (prefix if prefix in {"WARM", "WORM"} else prefix[:2].lower() + prefix[2:]) + "42"
        assert any(fnmatchcase(name, pattern) for pattern in patterns), prefix
        result = detect_bed_type_detailed(advertisement(name))
        assert "name:richmat_blbm_app_candidate" in result.signals, prefix


@pytest.mark.parametrize("service_metadata", [False, True])
@pytest.mark.parametrize("name", ["WarmTouch 12", "WARMUP", "WARMup4ie", "WORMhole", "Wormhole"])
def test_shared_word_prefixes_do_not_admit_unrelated_devices(name, service_metadata):
    info = advertisement(name, device_name=name) if service_metadata else advertisement(
        name, device_name=name, services=(),
    )
    result = detect_new_bed(info)
    assert result.bed_type is None
    assert "name:richmat_blbm_app_candidate" not in detect_bed_type_detailed(info).signals


@pytest.mark.parametrize("name", ["waRM42", "woRM42", "WARMUP", "WARMup4ie", "WORMhole", "Wormhole"])
def test_shared_word_prefixes_accept_a_recognized_bed_service(name):
    result = detect_new_bed(advertisement(name, services=(const.RICHMAT_WILINKE_SERVICE_UUIDS[0],)))
    assert result.bed_type == const.BED_TYPE_RICHMAT
    assert "name:richmat_blbm_app_candidate" in result.signals


@pytest.mark.parametrize("name", ["WARM", "WARM42", "WORM-3"])
def test_shared_word_prefixes_with_a_code_boundary_only_need_service_metadata(name):
    info = advertisement(name)
    assert const.DOMAIN in _gate().match_domains(info)
    assert RICHMAT_BLBM_APP_CANDIDATE in detect_new_bed(info).signals


@pytest.mark.parametrize("name", ["Wormhole", "WARMUP", "WARMup4ie"])
@pytest.mark.parametrize(
    ("service", "bed_type", "alternatives"),
    [
        (DEVICE_INFORMATION, None, ()),
        (const.RICHMAT_NORDIC_SERVICE_UUID, const.BED_TYPE_RICHMAT,
         (const.BED_TYPE_KEESON, const.BED_TYPE_OKIN_NORDIC, CLASSIC)),
        (const.BEDTECH_SERVICE_UUID, const.BED_TYPE_RICHMAT, (const.BED_TYPE_BEDTECH, CLASSIC)),
        (const.JENSEN_SERVICE_UUID, const.BED_TYPE_JENSEN, (CLASSIC,)),
    ],
)
def test_shared_words_keep_existing_receiver_evidence(name, service, bed_type, alternatives):
    info = advertisement(name, device_name=name, services=(service,))
    # The existing uppercase name globs can start discovery even with standard services.
    assert (const.DOMAIN in _gate().match_domains(info)) is (bed_type is not None or name.startswith("WARM"))
    found = detect_new_bed(info)
    assert detect_bed_type(info) == found.bed_type == bed_type
    assert set(alternatives) <= set(found.ambiguous_types or ())
    # Legacy name hints already corroborate Jensen for uppercase names.
    rank = 0 if bed_type is None else 0.5
    if bed_type == const.BED_TYPE_JENSEN and name.startswith("WARM"):
        rank = 1.0
    assert found.confidence == rank
    assert RICHMAT_BLBM_APP_CANDIDATE not in found.signals
    assert RICHMAT_BLBM_APP_CANDIDATE not in detect_bed_type_detailed(info).signals


@pytest.mark.parametrize("source", ["user", "bluetooth"])
@pytest.mark.parametrize(
    ("service", "leading_choice"),
    [
        (DEVICE_INFORMATION, None),
        (const.RICHMAT_NORDIC_SERVICE_UUID, const.BED_TYPE_RICHMAT),
        (const.BEDTECH_SERVICE_UUID, const.BED_TYPE_RICHMAT),
        (const.JENSEN_SERVICE_UUID, const.BED_TYPE_JENSEN),
    ],
)
async def test_shared_word_picker_shows_existing_choices(
    hass, enable_custom_integrations, source, service, leading_choice,
):
    name = "WARMup4ie" if leading_choice is None else "Wormhole"
    info = advertisement(name, device_name=name, services=(service,))
    assert const.DOMAIN in _gate().match_domains(info)
    manager = hass.config_entries.flow
    if source == "bluetooth":
        result = await manager.async_init(const.DOMAIN, context={"source": source}, data=info)
        if leading_choice is None:
            assert result["reason"] == "not_supported"
            return
    else:
        with patch(
            "custom_components.adjustable_bed.config_flow.get_discovered_service_info",
            return_value=[info],
        ):
            result = await manager.async_init(const.DOMAIN, context={"source": source})
        assert (ADDRESS in select_options(result, CONF_ADDRESS)) is (leading_choice is not None)
        if leading_choice is None:
            return
        result = await manager.async_configure(result["flow_id"], {CONF_ADDRESS: ADDRESS})

    assert result["step_id"] == "bluetooth_disambiguate"
    choices = list(select_options(result, "bed_type_choice"))
    assert choices[0] == leading_choice
    assert CLASSIC in choices
    if service == const.BEDTECH_SERVICE_UUID:
        assert const.BED_TYPE_BEDTECH in choices
    if service == const.RICHMAT_NORDIC_SERVICE_UUID:
        result = await manager.async_configure(result["flow_id"], {"bed_type_choice": leading_choice})
        assert result["step_id"] == "richmat_family"
        apps = form_fields(result["data_schema"])["choice"].config["options"]
        assert "blbm" not in apps
        assert "maxprime" in apps
        result = await manager.async_configure(result["flow_id"], {"choice": "another"})
    else:
        result = await manager.async_configure(result["flow_id"], {"bed_type_choice": CLASSIC})
        assert result["step_id"] == "bluetooth_confirm"
        app_picker = form_fields(result["data_schema"])[const.CONF_BED_TYPE]
        assert BLBM_CHOICE not in app_picker.rows().values()
        assert f"{CLASSIC}:maxprime" in app_picker.rows().values()
        result = await manager.async_configure(
            result["flow_id"], {const.CONF_BED_TYPE: app_picker.shown("another")},
        )
    assert result["step_id"] == "select_app"
    assert BLBM_CHOICE in form_fields(result["data_schema"])[const.CONF_BED_TYPE].rows().values()


@pytest.mark.parametrize("source", ["user", "bluetooth"])
@pytest.mark.parametrize("name", ["vcrm918", "vfrm918"])
async def test_blbm_overlap_keeps_ruf_posh_lavish_and_richmat(hass, enable_custom_integrations, source, name):
    info = advertisement(name, device_name=name)
    manager = hass.config_entries.flow
    with patch(
        "custom_components.adjustable_bed.config_flow.get_discovered_service_info",
        return_value=[info],
    ):
        result = await manager.async_init(
            const.DOMAIN, context={"source": source}, data=info if source == "bluetooth" else None,
        )
    if source == "user":
        result = await manager.async_configure(result["flow_id"], {CONF_ADDRESS: ADDRESS})
    assert result["step_id"] == "bluetooth_disambiguate"
    choices = select_options(result, "bed_type_choice")
    assert {
        const.BED_TYPE_RICHMAT, const.BED_TYPE_POSH_LAVISH, const.BED_TYPE_RUF_BETTEN, CLASSIC,
    } <= choices.keys()
    assert "智能床遥控器" in choices[CLASSIC]


@pytest.mark.parametrize("name", ["zR51", "WARM42", "QRRM2号床"])
async def test_discovery_offers_the_app_without_choosing_it_or_its_layout(hass, name):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {"source": "bluetooth"}
    flow._discovery_info = advertisement(name)
    result = await flow.async_step_bluetooth_confirm()
    if name in {"WARM42", "QRRM2号床"}:
        assert result["step_id"] == "richmat_family"
        assert "blbm" in form_fields(result["data_schema"])["choice"].config["options"]
        form = await flow.async_step_richmat_family({"choice": "blbm"})
    else:
        assert result["step_id"] == "bluetooth_disambiguate"
        confirm = await flow.async_step_bluetooth_disambiguate({"bed_type_choice": CLASSIC})
        assert confirm["step_id"] == "bluetooth_confirm"
        form = await flow.async_step_bluetooth_confirm({const.CONF_BED_TYPE: APP})
    assert form["step_id"] == "profile_questions"
    assert const.CONF_PRODUCT_TYPE not in flow._manual_data
    assert suggested(form, const.CONF_PRODUCT_TYPE) is None
    assert form_fields(form["data_schema"])[const.CONF_PRODUCT_TYPE].container.keys() == {
        "bed_0", "bed_1", "bed_2",
    }


def _layout(layout, *, stack_services=False):
    gatt = wire_inputs.case(f"richmat_classic_apps:blbm:{layout}")[1]
    if stack_services:
        gap = "00002a00-0000-1000-8000-00805f9b34fb"
        changed = "00002a05-0000-1000-8000-00805f9b34fb"
        gatt["services"] = {
            "00001800-0000-1000-8000-00805f9b34fb": [gap],
            "00001801-0000-1000-8000-00805f9b34fb": [changed],
            **gatt["services"],
        }
        gatt["properties"].update({gap: ["read"], changed: ["indicate"]})
    return gatt


async def _probe_result(flow, result):
    task = result["progress_task"]
    assert task is not None
    await task
    assert (await flow.async_step_setup_progress())["step_id"] == "verify_connection"
    return await flow.async_step_verify_connection()


async def _check_blbm_receiver(hass, phase):
    manager = hass.config_entries.flow
    if phase == "setup":
        result = await manager.async_init(const.DOMAIN, context={"source": "user"})
        result = await manager.async_configure(result["flow_id"], {CONF_ADDRESS: "select_by_app"})
        result = await manager.async_configure(result["flow_id"], {const.CONF_BED_TYPE: BLBM_CHOICE})
        with patch.object(AdjustableBedConfigFlow, "_verification_possible", return_value=True):
            result = await _typed_address(
                hass, result, ADDRESS, {CONF_NAME: "Bed"},
                {"profile_questions": {const.CONF_PRODUCT_TYPE: "bed_1"}},
            )
        return await finish_check(hass, result)

    entry = entry_for(hass, {CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_RICHMAT})
    original = dict(entry.data)
    result = await past_fitting_apps(hass, await reconfigure(hass, entry))
    selection = (
        {const.CONF_BED_TYPE: BLBM_CHOICE}
        if result["step_id"] == "reconfigure_bed_type" else {"choice": "blbm"}
    )
    result = await manager.async_configure(result["flow_id"], selection)
    result = await manager.async_configure(result["flow_id"], {const.CONF_PRODUCT_TYPE: "bed_1"})
    result = await finish_check(hass, result)
    assert entry.data == original
    return result


@pytest.mark.parametrize("phase", ["setup", "reconfigure"])
@pytest.mark.parametrize(
    "receiver",
    [
        "stale_rejects", "stale_accepts", "uncached",
        "wrong_peer_before", "wrong_peer_after", "different_proxy", "unclearable",
    ],
)
async def test_blbm_setup_checks_the_refreshed_proxy_receiver(
    hass, enable_custom_integrations, mock_async_ble_device_from_address, phase, receiver,
):
    cached, fresh = MagicMock(spec=BleakClient), MagicMock(spec=BleakClient)
    other_address = "AA:BB:CC:DD:EE:AC"
    for client, has_writer, peer, source in (
        (cached, receiver in ("stale_accepts", "uncached", "unclearable"),
         other_address if receiver == "wrong_peer_before" else ADDRESS, "proxy"),
        (fresh, receiver != "stale_accepts", other_address if receiver == "wrong_peer_after" else ADDRESS,
         "different-proxy" if receiver == "different_proxy" else "proxy"),
    ):
        layout = _layout("bed_1", stack_services=True)
        first_service = next(iter(_layout("bed_1")["services"]))
        if not has_writer:
            layout["services"][first_service] = [layout["services"][first_service][-1]]
        client.address, client.is_connected = peer, True
        client.services = FakeServices(layout)
        client._connected_scanner = SimpleNamespace(source=source)
        client._backend = Mock(spec=ESPHomeClient, _feature_flags=(
            BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING
        ))
        client.clear_cache = AsyncMock(return_value=True)
        client.disconnect.side_effect = lambda client=client: setattr(client, "is_connected", False)
    if receiver == "unclearable":
        cached._backend._feature_flags = BluetoothProxyFeature.REMOTE_CACHING
    elif receiver == "uncached":
        cached._backend._feature_flags = 0

    async def connect(*args, **kwargs):
        # The proxy serves its cached table regardless of the connector flag.
        return fresh if cached.clear_cache.await_count else cached

    evidence, device = _fresh_gate("proxy", -55, TransportClass.PROXY)
    device.name, device.address = "WARM42", ADDRESS
    mock_async_ble_device_from_address.return_value = None
    manager = hass.config_entries.flow
    expect_ready = receiver in ("stale_rejects", "uncached")
    with ExitStack() as stack:
        establish = bluetooth_patches(stack, cached)
        establish.side_effect = connect
        stack.enter_context(patch(
            "custom_components.adjustable_bed.config_flow.async_wait_for_advertisement",
            AsyncMock(return_value=(evidence, device)),
        ))
        stack.enter_context(patch("custom_components.adjustable_bed.config_flow.client_source", client_source))
        stack.enter_context(patch(
            "custom_components.adjustable_bed.config_flow.async_path_for_source", return_value=evidence.path,
        ))
        sighting = SimpleNamespace(scanner=cached._connected_scanner, ble_device=device)
        stack.enter_context(patch(
            "homeassistant.components.bluetooth.async_scanner_devices_by_address", return_value=[sighting],
        ))
        result = await _check_blbm_receiver(hass, phase)
        if phase == "setup":
            assert result["step_id"] == "verify_connection"
            if expect_ready:
                result = await manager.async_configure(result["flow_id"], {})
                assert result["type"] == FlowResultType.CREATE_ENTRY
                assert result["data"][const.CONF_PRODUCT_TYPE] == "bed_1"
            else:
                with pytest.raises(InvalidData):
                    await manager.async_configure(result["flow_id"], {"action": "finish"})
                assert not hass.config_entries.async_entries(const.DOMAIN)
        else:
            assert result["step_id"] == (
                "migration_confirm" if expect_ready else "migration_check_failed"
            )

    if not expect_ready:
        message = (
            "first application service" if receiver in ("stale_accepts", "wrong_peer_before")
            else "service table"
        )
        assert message in str(result["description_placeholders"])
    assert all(conn.kwargs["use_services_cache"] is False for conn in establish.await_args_list)
    expected_clear = receiver not in ("wrong_peer_before", "unclearable", "uncached")
    assert establish.await_count == (2 if expected_clear else 1)
    assert cached.clear_cache.await_count == int(expected_clear)
    cached.disconnect.assert_awaited_once()
    assert fresh.disconnect.await_count == int(expected_clear)
    if expected_clear:
        reconnect = establish.await_args_list[1]
        assert reconnect.args[:2] == (FreshProxyBleakClient, device)
        assert reconnect.kwargs["source"] == "proxy"
    for client in (cached, fresh):
        client.write_gatt_char.assert_not_awaited()
        client.start_notify.assert_not_awaited()


@pytest.mark.parametrize("phase", ["setup", "reconfigure"])
@pytest.mark.parametrize("cleared_proxy", ["available", "full", "missing"])
async def test_blbm_refresh_reconnect_stays_on_the_cleared_scanner(
    hass, enable_custom_integrations, mock_async_ble_device_from_address, monkeypatch, phase, cleared_proxy,
):
    def proxy_backend(*, has_writer):
        layout = _layout("bed_1", stack_services=True)
        first_service = next(iter(_layout("bed_1")["services"]))
        if not has_writer:
            layout["services"][first_service] = [layout["services"][first_service][-1]]
        backend = MagicMock(spec=ESPHomeClient)
        backend.address = ADDRESS
        backend.is_connected = False
        backend.services = FakeServices(layout)
        backend._feature_flags = BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING
        backend.connect.side_effect = lambda *a, **kw: setattr(backend, "is_connected", True)
        backend.disconnect.side_effect = lambda: setattr(backend, "is_connected", False)
        return backend

    def sighting(source, rssi, backend, *, can_connect):
        device = BLEDevice(ADDRESS, "WARM42", {"source": source})
        adv = SimpleNamespace(rssi=rssi)
        scanner = SimpleNamespace(
            source=source, name=source, connectable=True, adapter_idx=None, _clients=set(),
            connector=SimpleNamespace(can_connect=Mock(return_value=can_connect), client=Mock(return_value=backend)),
            get_discovered_device_advertisement_data=Mock(return_value=(device, adv)),
            _add_connecting=Mock(), _finished_connecting=Mock(),
            connection_failures=lambda _address: 0, connections_in_progress=lambda: 0,
            get_allocations=lambda: None,
        )
        return SimpleNamespace(
            scanner=scanner, ble_device=device, advertisement=adv,
            score_connection_path=lambda _gap: rssi,
        )

    cached, fresh, alternative = (
        proxy_backend(has_writer=has_writer) for has_writer in (False, True, True)
    )
    primary = sighting("proxy", -65, cached, can_connect=True)
    secondary = sighting("other-proxy", -35, alternative, can_connect=False)
    sightings = {"proxy": primary, "other-proxy": secondary}
    bluetooth_manager = SimpleNamespace(
        shutdown=False,
        async_scanner_by_source=lambda source: sightings[source].scanner if source in sightings else None,
        async_scanner_devices_by_address=lambda address, connectable: list(sightings.values()),
    )

    def clear_cache():
        primary.scanner.connector.client.return_value = fresh
        secondary.scanner.connector.can_connect.return_value = True
        if cleared_proxy == "full":
            primary.scanner.connector.can_connect.return_value = False
        if cleared_proxy == "missing":
            del sightings["proxy"]
        return True

    cached.clear_cache = AsyncMock(side_effect=clear_cache)
    monkeypatch.setattr("habluetooth.wrappers.get_manager", lambda: bluetooth_manager)
    monkeypatch.setattr(
        "homeassistant.components.bluetooth.async_scanner_devices_by_address",
        lambda _hass, address, connectable: bluetooth_manager.async_scanner_devices_by_address(address, connectable),
    )
    evidence, _ = _fresh_gate("proxy", -65, TransportClass.PROXY)
    mock_async_ble_device_from_address.return_value = None

    async def connect(client_class, device, name, **kwargs):
        # Tests stub HA's global Bleak patch. Use its normal client explicitly
        # when the flow requests the default, so scanner ranking still runs.
        wrapper = HaBleakClientWrapper if client_class is BleakClient else client_class
        return await establish_connection(wrapper, device, name, **kwargs)

    with ExitStack() as stack:
        establish = bluetooth_patches(stack, None)
        establish.side_effect = connect
        stack.enter_context(patch(
            "custom_components.adjustable_bed.config_flow.async_wait_for_advertisement",
            AsyncMock(return_value=(evidence, primary.ble_device)),
        ))
        stack.enter_context(patch("custom_components.adjustable_bed.config_flow.client_source", client_source))
        stack.enter_context(patch(
            "custom_components.adjustable_bed.config_flow.async_path_for_source", return_value=evidence.path,
        ))
        result = await _check_blbm_receiver(hass, phase)
        manager = hass.config_entries.flow
        if phase == "reconfigure":
            assert result["step_id"] == (
                "migration_confirm" if cleared_proxy == "available" else "migration_check_failed"
            )
        elif cleared_proxy == "available":
            result = await manager.async_configure(result["flow_id"], {})
            assert result["type"] == FlowResultType.CREATE_ENTRY
        else:
            with pytest.raises(InvalidData):
                await manager.async_configure(result["flow_id"], {"action": "finish"})

    cached.clear_cache.assert_awaited_once()
    cached.disconnect.assert_awaited_once()
    assert fresh.connect.await_count == int(cleared_proxy == "available")
    assert fresh.disconnect.await_count == fresh.connect.await_count
    secondary.scanner.connector.client.assert_not_called()
    assert all(conn.kwargs["use_services_cache"] is False for conn in establish.await_args_list)
    for backend in (cached, fresh, alternative):
        backend.write_gatt_char.assert_not_awaited()
        backend.start_notify.assert_not_awaited()


@pytest.mark.parametrize("phase", ["setup_retry", "setup_change_app", "setup_link_lost", "reconfigure"])
async def test_live_receiver_rejection_blocks_submission(
    hass, enable_custom_integrations, mock_bleak_client, phase,
):
    client = mock_bleak_client
    client.address = ADDRESS
    gatt = _layout("bed_0", stack_services=True)
    first = next(iter(_layout("bed_0")["services"]))
    # A later service with a writer cannot rescue a wrong first application service.
    gatt["services"][first] = [gatt["services"][first][-1]]
    client.services = FakeServices(gatt)
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)

    async def connect(*args, **kwargs):
        client.is_connected = phase != "setup_link_lost"
        return client

    evidence, device = _fresh_gate("local", -55)
    device.name, device.address = "WARM42", ADDRESS
    wait_for_advertisement = AsyncMock(return_value=(evidence, device))
    with ExitStack() as stack:
        establish = bluetooth_patches(stack, client)
        establish.side_effect = connect
        stack.enter_context(patch(
            "custom_components.adjustable_bed.config_flow.async_wait_for_advertisement",
            wait_for_advertisement,
        ))
        if phase == "reconfigure":
            entry = entry_for(hass, {CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_RICHMAT})
            original = dict(entry.data)
            result = await past_fitting_apps(hass, await reconfigure(hass, entry))
            manager = hass.config_entries.flow
            if result["step_id"] == "reconfigure_bed_type":
                selection = {const.CONF_BED_TYPE: "richmat_classic_apps:blbm"}
            else:
                selection = {"choice": "blbm"}
            result = await manager.async_configure(result["flow_id"], selection)
            assert result["step_id"] == "profile_questions"
            result = await manager.async_configure(result["flow_id"], {const.CONF_PRODUCT_TYPE: "bed_0"})
            result = await finish_check(hass, result)
            assert result["step_id"] == "migration_check_failed"
            assert "first application service" in str(result["description_placeholders"])
            assert entry.data == original
        else:
            flow = AdjustableBedConfigFlow()
            flow.hass, flow.context = hass, {"source": "user"}
            result = await start_new_bed(flow, "typed", "richmat_classic_apps:blbm", ADDRESS)
            assert result["step_id"] == "profile_questions"
            result = await flow.async_step_profile_questions({const.CONF_PRODUCT_TYPE: "bed_0"})
            with patch.object(flow, "_verification_possible", return_value=True):
                result = await finish_new_bed(flow, result)
            assert (await _probe_result(flow, result))["type"] == FlowResultType.FORM
            result = await flow.async_step_verify_connection({"action": "finish"})
            if phase == "setup_link_lost":
                assert result["type"] == FlowResultType.CREATE_ENTRY
            else:
                assert result["step_id"] == "verify_connection"
                assert form_fields(result["data_schema"])["action"].config["options"] == ["retry", "change_app"]
                assert "first application service" in str(result["description_placeholders"])

            wait_for_advertisement.return_value = (AdvertisementEvidence(FreshnessStatus.MISSING), None)
            if phase == "setup_change_app":
                result = await flow.async_step_verify_connection({"action": "change_app"})
                assert result["step_id"] == "select_app"
                result = await flow.async_step_select_app({const.CONF_BED_TYPE: APP})
                if result["step_id"] == "manual_entry":
                    result = await flow.async_step_manual_entry({CONF_ADDRESS: ADDRESS.lower()})
                assert result["step_id"] == "profile_questions"
                result = await flow.async_step_profile_questions({const.CONF_PRODUCT_TYPE: "bed_1"})
                with patch.object(flow, "_verification_possible", return_value=False):
                    result = await finish_new_bed(flow, result)
                assert (await _probe_result(flow, result))["type"] == FlowResultType.FORM
                result = await flow.async_step_verify_connection({"action": "finish"})
                assert result["step_id"] == "verify_connection"
            elif phase == "setup_retry":
                result = await flow.async_step_verify_connection({"action": "retry"})
                await _probe_result(flow, result)
                result = await flow.async_step_verify_connection({"action": "finish"})
                assert form_fields(result["data_schema"])["action"].config["options"] == ["retry", "change_app"]

                client.services = FakeServices(_layout("bed_0", stack_services=True))
                wait_for_advertisement.return_value = (evidence, device)
                result = await flow.async_step_verify_connection({"action": "retry"})
                result = await _probe_result(flow, result)
                if result["type"] == FlowResultType.FORM:
                    result = await flow.async_step_verify_connection({})
                assert result["type"] == FlowResultType.CREATE_ENTRY
                assert result["data"][const.CONF_PRODUCT_TYPE] == "bed_0"

    assert establish.await_args.kwargs["use_services_cache"] is False
    client.disconnect.assert_awaited()
    client.write_gatt_char.assert_not_awaited()


async def _pick(hass, layout, mode):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {"source": "user"}
    flow._app_after_device = "manual_entry"
    result = await flow.async_step_select_app()
    marker = next(key for key in result["data_schema"].schema if key == const.CONF_BED_TYPE)
    rows = result["data_schema"].schema[marker].rows()
    assert rows[APP] == "richmat_classic_apps:blbm"
    result = await flow.async_step_select_app({const.CONF_BED_TYPE: APP})
    assert result["step_id"] == "manual_entry"
    result = await flow.async_step_manual_entry({CONF_ADDRESS: ADDRESS})
    assert result["step_id"] == "profile_questions"
    assert form_fields(result["data_schema"])[const.CONF_PRODUCT_TYPE].container == {
        "bed_0": "Bed 0 (0号床)",
        "bed_1": "Bed 1 (1号床)",
        "bed_2": "Bed 2 (2号床, restored app layout)",
    }
    assert suggested(result, const.CONF_PRODUCT_TYPE) is None
    for invalid_layout in ({}, {const.CONF_PRODUCT_TYPE: "2号床"}, {const.CONF_PRODUCT_TYPE: "Soothing"}):
        wrong = await flow.async_step_profile_questions(invalid_layout)
        assert wrong["errors"] == {const.CONF_PRODUCT_TYPE: "richmat_classic_layout"}
    with patch.object(flow, "_verification_possible", return_value=False):
        result = await flow.async_step_profile_questions({const.CONF_PRODUCT_TYPE: layout})
        assert result["step_id"] == "finish_settings"
        result = await flow.async_step_finish_settings({CONF_NAME: "Richmat bed", "connection_mode": mode})
    assert result["type"] == FlowResultType.CREATE_ENTRY
    data = result["data"]
    assert data[const.CONF_PRODUCT_TYPE] == layout
    assert data[const.CONF_PROTOCOL_VARIANT] == "blbm"
    assert data[const.CONF_CONNECTION_MODE] == mode
    return flow, data


@pytest.mark.parametrize("old_layout", ["bed_0", "bed_1"])
async def test_reconfigure_applies_the_restored_layout_after_live_check(
    hass, enable_custom_integrations, mock_async_ble_device_from_address,
    mock_bleak_client, old_layout,
):
    entry = entry_for(hass, {
        CONF_ADDRESS: ADDRESS,
        const.CONF_BED_TYPE: CLASSIC,
        const.CONF_PROTOCOL_VARIANT: profile.APP,
        const.CONF_PRODUCT_TYPE: old_layout,
    })
    shadow = "bed_0" if old_layout == "bed_1" else "bed_1"
    connection_options = {const.CONF_IDLE_DISCONNECT_SECONDS: 75}
    hass.config_entries.async_update_entry(
        entry, options={**connection_options, const.CONF_PRODUCT_TYPE: shadow},
    )
    original = dict(entry.data)
    manager = hass.config_entries.flow
    mock_bleak_client.address = ADDRESS
    mock_bleak_client.services = FakeServices(_layout("bed_2"))
    evidence, device = _fresh_gate("local", -55)
    device.name, device.address = "QRRM2号床", ADDRESS
    mock_async_ble_device_from_address.return_value = device
    with ExitStack() as stack:
        establish = bluetooth_patches(stack, mock_bleak_client)
        stack.enter_context(patch(
            "custom_components.adjustable_bed.config_flow.async_wait_for_advertisement",
            new=AsyncMock(return_value=(evidence, device)),
        ))
        stack.enter_context(patch(
            "custom_components.adjustable_bed.config_flow.client_source", return_value=evidence.source,
        ))
        stack.enter_context(patch(
            "custom_components.adjustable_bed.config_flow.async_path_for_source", return_value=evidence.path,
        ))
        result = await past_fitting_apps(hass, await reconfigure(hass, entry))
        selection = (
            {const.CONF_BED_TYPE: BLBM_CHOICE}
            if result["step_id"] == "reconfigure_bed_type" else {"choice": profile.APP}
        )
        result = await manager.async_configure(result["flow_id"], selection)
        assert result["step_id"] == "profile_questions"
        assert suggested(result, const.CONF_PRODUCT_TYPE) == old_layout
        result = await manager.async_configure(result["flow_id"], {const.CONF_PRODUCT_TYPE: "bed_2"})
        result = await finish_check(hass, result)
        assert result["step_id"] == "migration_confirm"
        labels = result["description_placeholders"]
        assert labels["current"].endswith(profile.LAYOUTS[old_layout].label)
        assert labels["selection"].endswith("Bed 2 (2号床, restored app layout)")
        assert entry.data == original
        establish.assert_awaited_once()
        mock_bleak_client.write_gatt_char.assert_not_awaited()
        result = await manager.async_configure(result["flow_id"], {"action": "apply"})
        assert result["reason"] == "migration_applied"
        assert result["description_placeholders"]["selection"] == labels["selection"]
        assert entry.data[const.CONF_PRODUCT_TYPE] == "bed_2"
        assert entry.options == connection_options

        result = await reconfigure(hass, entry)
        assert result["step_id"] == "reconfigure"
        assert result["description_placeholders"]["previous"] == labels["current"]
        mock_bleak_client.is_connected = True
        result = await manager.async_configure(result["flow_id"], {"next_step_id": "reconfigure_switch_back"})
        result = await finish_check(hass, result)
        assert result["step_id"] == "migration_confirm"
        assert result["description_placeholders"]["selection"] == labels["current"]
        result = await manager.async_configure(result["flow_id"], {"action": "apply"})
        assert result["reason"] == "migration_applied"
        assert entry.data[const.CONF_PRODUCT_TYPE] == old_layout
        assert entry.options == connection_options
        assert establish.await_count == 2
    assert entry.data[const.CONF_PROFILE_ID] == original[const.CONF_PROFILE_ID]


@pytest.mark.parametrize("step", ["settings", "right_settings"])
@pytest.mark.parametrize("saved_layout", ["bed_1", "bed_2"])
async def test_configure_changes_involving_restored_layout_require_reconfigure(
    hass, enable_custom_integrations, step, saved_layout,
):
    receiver = {const.CONF_PROTOCOL_VARIANT: profile.APP, const.CONF_PRODUCT_TYPE: saved_layout}
    paired = step == "right_settings"
    entry = (
        combined_bed(hass, CLASSIC, left={**receiver, const.CONF_PRODUCT_TYPE: "bed_0"}, right=receiver)
        if paired else entry_for(hass, {**receiver, const.CONF_BED_TYPE: CLASSIC})
    )
    original = dict(entry.data)
    manager = hass.config_entries.options
    result = await manager.async_init(entry.entry_id)
    result = await manager.async_configure(result["flow_id"], {"next_step_id": step})
    assert result["step_id"] == step
    answers = form_answers(result)
    unauthorized = "bed_2" if saved_layout == "bed_1" else "bed_0"
    with pytest.raises(InvalidData) as err:
        await manager.async_configure(result["flow_id"], {**answers, const.CONF_PRODUCT_TYPE: unauthorized})
    assert err.value.path == [const.CONF_PRODUCT_TYPE]
    assert entry.data == original

    if saved_layout == "bed_1":
        assert set(options_of(form_fields(result["data_schema"])[const.CONF_PRODUCT_TYPE])) == {
            "bed_0", "bed_1",
        }
        answers[const.CONF_PRODUCT_TYPE] = "bed_0"
    else:
        assert const.CONF_PRODUCT_TYPE not in form_fields(result["data_schema"])
    answers[const.CONF_CONNECTION_MODE] = "always"
    result = await manager.async_configure(result["flow_id"], answers)
    assert result["type"] == FlowResultType.CREATE_ENTRY
    updated = side_setup(entry.data, const.SIDE_RIGHT, entry.options) if paired else entry.data
    assert updated[const.CONF_PRODUCT_TYPE] == ("bed_0" if saved_layout == "bed_1" else "bed_2")
    assert updated[const.CONF_CONNECTION_MODE] == "always"
    if paired:
        assert side_setup(entry.data, const.SIDE_LEFT, entry.options) == side_setup(original, const.SIDE_LEFT)


@pytest.mark.parametrize(("left_layout", "right_layout", "left_error"), [
    ("bed_2", "bed_1", None), ("bed_0", "bed_2", None), ("bed_0", "bed_1", None),
    ("bed_2", "bed_1", "wrong_peer"), ("bed_2", "bed_1", "no_writer"),
])
async def test_pair_reconfigure_reviews_each_blbm_layout_independently(
    hass, enable_custom_integrations, mock_async_ble_device_from_address, left_layout, right_layout, left_error,
):
    route = {
        const.CONF_PROTOCOL_VARIANT: profile.APP,
        const.CONF_HAS_MASSAGE: False,
        const.CONF_DISABLE_ANGLE_SENSING: True,
        const.CONF_MOTOR_PULSE_DELAY_MS: 100,
        const.CONF_MOTOR_PULSE_COUNT: 3,
        const.CONF_CONNECTION_MODE: "idle",
    }
    entry = combined_bed(
        hass, CLASSIC,
        left={**route, const.CONF_PRODUCT_TYPE: "bed_0"},
        right={**route, const.CONF_PRODUCT_TYPE: "bed_1"},
    )
    original = dict(entry.data)
    manager = hass.config_entries.flow
    evidence, _ = _fresh_gate("local", -55)
    clients = {
        address: MagicMock(
            spec=BleakClient,
            address=address, is_connected=True, services=FakeServices(_layout("bed_2")),
        )
        for address in (LEFT, RIGHT)
    }
    if left_error == "wrong_peer":
        clients[LEFT].address = RIGHT
    if left_error == "no_writer":
        layout = _layout("bed_2")
        first = next(iter(layout["services"]))
        layout["services"][first] = [layout["services"][first][-1]]
        clients[LEFT].services = FakeServices(layout)
    for client in clients.values():
        client.disconnect.side_effect = lambda client=client: setattr(client, "is_connected", False)
    mock_async_ble_device_from_address.side_effect = lambda _hass, address, **_kwargs: BLEDevice(address, "Bed", {})

    async def wait_for_advertisement(_hass, address, **_kwargs):
        return evidence, BLEDevice(address, "Bed", {})

    with ExitStack() as stack:
        establish = bluetooth_patches(stack, clients[LEFT])
        establish.side_effect = lambda _cls, device, *_args, **_kwargs: clients[device.address]
        stack.enter_context(patch(
            "custom_components.adjustable_bed.config_flow.async_wait_for_advertisement",
            side_effect=wait_for_advertisement,
        ))
        stack.enter_context(patch(
            "custom_components.adjustable_bed.config_flow.client_source", return_value=evidence.source,
        ))
        stack.enter_context(patch(
            "custom_components.adjustable_bed.config_flow.async_path_for_source", return_value=evidence.path,
        ))
        result = await past_fitting_apps(hass, await reconfigure(hass, entry))
        if result["step_id"] != "profile_questions":
            assert result["step_id"] in {"reconfigure_bed_type", "richmat_family"}, result
            selection = (
                {const.CONF_BED_TYPE: BLBM_CHOICE}
                if result["step_id"] == "reconfigure_bed_type" else {"choice": profile.APP}
            )
            result = await manager.async_configure(result["flow_id"], selection)
        headings = []
        for side, address, default, chosen in (
            ("Left", LEFT, "bed_0", left_layout), ("Right", RIGHT, "bed_1", right_layout),
        ):
            assert result["step_id"] == "profile_questions", result.get("description_placeholders")
            headings.append((f"{side}, {address}", result["description_placeholders"]["profile"]))
            assert suggested(result, const.CONF_PRODUCT_TYPE) == default
            result = await manager.async_configure(result["flow_id"], {const.CONF_PRODUCT_TYPE: chosen})
            assert entry.data == original
            if side == "Left":
                establish.assert_not_awaited()
        assert all(receiver in heading for receiver, heading in headings)
        if (left_layout, right_layout) == ("bed_0", "bed_1"):
            assert result["reason"] == "migration_unchanged"
            establish.assert_not_awaited()
            return
        result = await finish_check(hass, result)
        if left_error is not None:
            assert result["step_id"] == "migration_check_failed"
            assert [call.args[1].address for call in establish.await_args_list] == [LEFT]
            assert entry.data == original
            assert clients[LEFT].write_gatt_char.await_count == 0
            manager.async_abort(result["flow_id"])
            return
        result = await finish_check(hass, result)
        assert result["step_id"] == "migration_confirm"
        assert entry.data == original
        preview = result["description_placeholders"]
        for side, saved, chosen in (("Left", "bed_0", left_layout), ("Right", "bed_1", right_layout)):
            assert f"{side} ({profile.NAME} · {profile.LAYOUTS[saved].label})" in preview["current"]
            assert f"{side} ({profile.NAME} · {profile.LAYOUTS[chosen].label})" in preview["selection"]
        for removed in ("- Memory 3\n", "- Save to memory 3\n"):
            assert (removed in preview["summary"]) == (right_layout == "bed_2")
        assert [call.args[1].address for call in establish.await_args_list] == [LEFT, RIGHT]
        for client in clients.values():
            client.write_gatt_char.assert_not_awaited()
        result = await manager.async_configure(result["flow_id"], {"action": "apply"})
    assert result["reason"] == "migration_applied"
    for side, chosen in ((const.SIDE_LEFT, left_layout), (const.SIDE_RIGHT, right_layout)):
        assert side_setup(entry.data, side, entry.options)[const.CONF_PRODUCT_TYPE] == chosen
    result = await reconfigure(hass, entry)
    assert result["step_id"] == "reconfigure"
    assert result["description_placeholders"]["current"] == preview["selection"]
    assert result["description_placeholders"]["previous"] == preview["current"]
    manager.async_abort(result["flow_id"])


@pytest.mark.parametrize("change", ["later_writer", "moved_table", "removed_writers", "proxy_later_writer"])
async def test_reconnect_uses_live_writer_before_startup(
    hass, enable_custom_integrations, mock_async_ble_device_from_address, mock_establish_connection,
    monkeypatch, change,
):
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    proxy_device = BLEDevice(ADDRESS, "WARM42", {"source": "cached-proxy"})
    if change == "proxy_later_writer":
        sighting = SimpleNamespace(
            scanner=SimpleNamespace(source="cached-proxy"),
            ble_device=proxy_device,
        )
        monkeypatch.setattr(
            "homeassistant.components.bluetooth.async_scanner_devices_by_address", Mock(return_value=[sighting]),
        )
    cached_layout = _layout("bed_0", stack_services=True)
    updated_layout = _layout("bed_0", stack_services=True)
    expected_handle, startups = 10, 3
    if change == "moved_table":
        updated_layout["first_handle"] = 21
        expected_handle, startups = 28, 2
    else:
        first_service = next(iter(_layout("bed_0")["services"]))
        chars = updated_layout["services"][first_service]
        if change == "removed_writers":
            for uuid in chars:
                updated_layout["properties"][uuid] = [
                    prop for prop in updated_layout["properties"][uuid] if prop != "write"
                ]
        else:
            updated_layout["properties"][chars[-1]].append("write")

    clients = []
    proxy_cache_cleared = False

    async def clear_proxy_cache():
        nonlocal proxy_cache_cleared
        proxy_cache_cleared = True
        return True

    async def connect(*args, use_services_cache, **kwargs):
        client = MagicMock(spec=BleakClient)
        client.address, client.is_connected = ADDRESS, True
        client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
        use_cache = use_services_cache or not clients
        if clients and change == "proxy_later_writer":
            client._connected_scanner = SimpleNamespace(source="cached-proxy")
            client._backend = Mock(spec=ESPHomeClient)
            client._backend._feature_flags = (
                BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING
            )
            client.clear_cache = AsyncMock(side_effect=clear_proxy_cache)
            use_cache = not proxy_cache_cleared
        client.services = FakeServices(cached_layout if use_cache else updated_layout)
        clients.append(client)
        return client

    def writes(client):
        return [
            (args[0].handle, bytes(args[1]).hex(), kwargs["response"])
            for args, kwargs in client.write_gatt_char.await_args_list
        ]

    mock_establish_connection.side_effect = connect
    _, data = await _pick(hass, "bed_0", "idle")
    entry = MockConfigEntry(
        domain=const.DOMAIN, unique_id=ADDRESS, data={**data, const.CONF_MOTOR_PULSE_COUNT: 3},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    runtime = loaded_runtime(hass, entry.entry_id)
    assert await runtime.async_connect()
    await hass.async_block_till_done()
    assert writes(clients[0]) == [(8, STARTUP, True)] * 2
    await runtime.async_disconnect()

    with virtual_clock():
        if change == "removed_writers":
            assert not await runtime.async_connect()
            assert all(not writes(client) for client in clients[1:])
        else:
            rows = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
            back = next(row for row in rows if row.unique_id == f"{ADDRESS}_back")
            await hass.services.async_call(
                "cover", "open_cover", {"entity_id": back.entity_id}, blocking=True,
            )
            assert writes(clients[-1]) == [
                (expected_handle, frame, True)
                for frame in [STARTUP] * startups + [MOVEMENT["back_up"]] * 3 + [STOP]
            ]
            if change == "proxy_later_writer":
                assert proxy_cache_cleared
                clients[1].start_notify.assert_not_awaited()
                clients[1].write_gatt_char.assert_not_awaited()
                assert mock_establish_connection.await_args.args[:2] == (
                    FreshProxyBleakClient, proxy_device,
                )
                assert mock_establish_connection.await_args.kwargs["source"] == "cached-proxy"
    assert all(
        not attempt.kwargs["use_services_cache"]
        for attempt in mock_establish_connection.await_args_list
    )


async def test_blbm_hint_does_not_open_a_repair_for_saved_wilinke(
    hass, enable_custom_integrations, mock_async_ble_device_from_address, mock_establish_connection,
    mock_bleak_client,
):
    scenario, layout = wire_inputs.case("richmat:wilinke")
    service = const.RICHMAT_WILINKE_SERVICE_UUIDS[0]
    layout["services"] = {service: next(iter(layout["services"].values()))}
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    mock_bleak_client.address = ADDRESS
    mock_bleak_client.services = FakeServices(layout)
    entry = MockConfigEntry(
        domain=const.DOMAIN, unique_id=ADDRESS, version=5, minor_version=14,
        data={
            **scenario.entry_data, CONF_ADDRESS: ADDRESS, CONF_NAME: "Richmat bed",
            const.CONF_BED_TYPE: const.BED_TYPE_RICHMAT, const.CONF_PROTOCOL_VARIANT: "wilinke",
            const.CONF_PROFILE_ID: "richmat:wilinke", const.CONF_CONNECTION_MODE: "idle",
            const.CONF_MOTOR_PULSE_COUNT: 3, const.CONF_DISABLE_ANGLE_SENSING: True,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    rows = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    head = next(row for row in rows if row.unique_id == f"{ADDRESS}_head")
    with virtual_clock():
        await hass.services.async_call(
            "cover", "open_cover", {"entity_id": head.entity_id}, blocking=True,
        )
    assert [bytes(write.args[1]).hex() for write in mock_bleak_client.write_gatt_char.await_args_list] == [
        MOVEMENT["back_up"], MOVEMENT["back_up"], MOVEMENT["back_up"], STOP,
    ]
    observed = advertisement("FC20", device_name="FC20", services=(service,))
    assert RICHMAT_BLBM_APP_CANDIDATE in detect_bed_type_detailed(observed).signals
    watch = next(watch for watch in _watches(hass).values() if watch.entry.entry_id == entry.entry_id)
    watch.refresh(observed)
    assert ir.async_get(hass).async_get_issue(const.DOMAIN, watch.issue_id) is None


@pytest.mark.parametrize(("layout", "mode", "stack_services"), [
    ("bed_0", "idle", True), ("bed_1", "always", True), ("bed_1", "release", False),
    ("bed_2", "idle", True),
])
async def test_saved_layout_reaches_motors_presets_alarm_and_confirmed_memory(
    hass, layout, mode, stack_services, enable_custom_integrations, mock_coordinator_connected,
    mock_async_ble_device_from_address, mock_bleak_client,
):
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    mock_bleak_client.address = ADDRESS
    mock_bleak_client.services = FakeServices(_layout(layout, stack_services=stack_services))
    flow, data = await _pick(hass, layout, mode)

    # A setup/reconfigure check uses the same live GATT roles and never writes.
    flow._pending_entry = data
    check = flow._migration_probe_check()
    assert check is not None
    check(mock_bleak_client)
    wrong = SimpleNamespace(
        is_connected=True, address="AA:BB:CC:DD:EE:AC", services=mock_bleak_client.services,
    )
    with pytest.raises(BedNotConnectedError, match="first application service"):
        check(wrong)
    malformed = _layout(layout, stack_services=stack_services)
    # Put just a write-without-response endpoint first, leaving acknowledged writers later.
    first = next(iter(_layout(layout)["services"]))
    malformed["services"][first] = [malformed["services"][first][-1]]
    with pytest.raises(BedNotConnectedError, match="first application service"):
        check(SimpleNamespace(is_connected=True, address=ADDRESS, services=FakeServices(malformed)))
    mock_bleak_client.write_gatt_char.assert_not_called()
    mock_bleak_client.start_notify.assert_not_called()

    entry = MockConfigEntry(domain=const.DOMAIN, unique_id=ADDRESS, data=data)
    entry.add_to_hass(hass)
    samples = []
    callbacks = {}

    async def write(char, payload, *, response):
        assert char.uuid == WRITE and response is True
        samples.append((asyncio.get_running_loop().time(), payload.hex()))

    async def subscribe(char, callback):
        callbacks[char.uuid] = (char, callback)

    mock_bleak_client.write_gatt_char.side_effect = write
    mock_bleak_client.start_notify.side_effect = subscribe
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = loaded_runtime(hass, entry.entry_id)
    try:
        if not samples:
            assert await runtime.async_connect()
        await hass.async_block_till_done()
        assert isinstance(runtime.controller, BlbmController)
        assert [wire for _, wire in samples] == [STARTUP, STARTUP]
        assert {uuid[6:8] for uuid in callbacks} == {"11", "13"}

        registry = er.async_get(hass)
        rows = er.async_entries_for_config_entry(registry, entry.entry_id)
        by_key = {row.unique_id.removeprefix(ADDRESS + "_"): row for row in rows}
        device_id = next(row.device_id for row in rows if row.device_id)
        if layout == "bed_2":
            assert {
                key for key, row in by_key.items()
                if row.domain in {"button", "cover", "light", "lock", "number", "select", "switch"}
            } == {
                "back", "legs", "connect", "disconnect", "stop",
                "preset_flat", "preset_zero_g", "preset_anti_snore",
                "preset_memory_1", "preset_memory_2", "program_memory_1", "program_memory_2",
            }

        async def call(domain, service, key=None, **payload):
            if key:
                payload["entity_id"] = by_key[key].entity_id
            else:
                payload["device_id"] = device_id
            await hass.services.async_call(domain, service, payload, blocking=True)

        def frames():
            return [frame for _, frame in samples]

        samples.clear()
        with virtual_clock():
            for key, frame in MOVEMENT.items():
                axis, direction = key.rsplit("_", 1)
                samples.clear()
                await call("cover", "open_cover" if direction == "up" else "close_cover", axis)
                assert frames() == [frame] * runtime.motor_pulse_count + [STOP]
                assert samples[0][0] < samples[-1][0]
                assert [at - samples[0][0] for at, _ in samples[:-1]] == pytest.approx(
                    [n / 10 for n in range(runtime.motor_pulse_count)]
                )

            for name in ("flat", "zero_g", "anti_snore"):
                samples.clear()
                await call("button", "press", f"preset_{name}")
                assert frames() == [PRESETS[name], STOP]
                assert samples[1][0] - samples[0][0] == pytest.approx(.1)

            count = 3 if layout == "bed_1" else 2
            keys = PRESETS | LAYOUT_KEYS[layout]
            assert ("preset_memory_3" in by_key) == (count == 3)
            assert ("program_memory_3" in by_key) == (count == 3)
            for slot in range(1, count + 1):
                samples.clear()
                await call("button", "press", f"preset_memory_{slot}")
                assert frames() == [keys[f"recall_{slot}"], STOP]
                assert samples[1][0] - samples[0][0] == pytest.approx(.1)
                samples.clear()
                with pytest.raises(ServiceValidationError):
                    await call("button", "press", f"program_memory_{slot}")
                assert frames() == []
                began = asyncio.get_running_loop().time()
                await call(const.DOMAIN, "press_confirmed", f"program_memory_{slot}", confirmed=True)
                assert frames() == [keys[f"save_{slot}"], STOP]
                assert [at - began for at, _ in samples] == pytest.approx([3, 3.1])

            for name in ("zero_g", "anti_snore"):
                key = f"richmat_blbm_long_{name}"
                assert (key in by_key) == (layout == "bed_0")
                if key not in by_key:
                    continue
                samples.clear()
                with pytest.raises(ServiceValidationError):
                    await call("button", "press", key)
                assert frames() == []
                await call(const.DOMAIN, "press_confirmed", key, confirmed=True)
                assert frames() == [keys[f"long_{name}"], STOP]

            samples.clear()
            with pytest.raises(ServiceValidationError):
                await call(const.DOMAIN, "save_preset", preset=1)
            assert frames() == []
            await call(const.DOMAIN, "save_preset", preset=count, confirmed=True)
            assert frames() == [keys[f"save_{count}"], STOP]
            if count == 2:
                samples.clear()
                with pytest.raises(ServiceValidationError):
                    await call(const.DOMAIN, "save_preset", preset=3, confirmed=True)
                assert frames() == []

            samples.clear()
            alarm_sensor = by_key["richmat_blbm_alarm_enabled"].entity_id
            assert hass.states.get(alarm_sensor).state == "unknown"
            assert len(callbacks) == 2
            first, second = callbacks.values()

            def reply(subscription, wire):
                char, receive = subscription
                receive(char, bytearray.fromhex(wire))

            reply(first, "6e07010176")
            reply(second, ALARM_ON + "00")
            assert hass.states.get(alarm_sensor).state == "unknown"
            reply(first, ALARM_ON)
            assert hass.states.get(alarm_sensor).state == "on"

            # An earlier ON reply does not turn a request to enable into a disable.
            for now, when, expected in (
                ((7, 0, 0), "07:01", ["6e05010074", "6e060085f9"]),
                ((7, 0, 0), "11:15", ["6e05ff0072", "6e060085f9"]),
                ((7, 0, 0), "11:16", ["6e05000073", "6e060185fa"]),
                ((7, 0, 1), "07:01", ["6e05a00013", "6e060585fe"]),
                ((7, 0, 15), "07:00", ["6e059f0012", "6e060585fe"]),
            ):
                samples.clear()
                with patch("custom_components.adjustable_bed.beds.richmat_blbm.dt_util.now",
                           return_value=datetime(2026, 1, 2, *now, tzinfo=UTC)):
                    await call(const.DOMAIN, "set_alarm", time=when, enabled=True)
                assert frames() == expected
                assert samples[1][0] - samples[0][0] == pytest.approx(.05)
            samples.clear()
            with pytest.raises(ServiceValidationError):
                await call(const.DOMAIN, "set_alarm", time="07:30", enabled=True, wake_action="massage")
            assert frames() == []
            await call(const.DOMAIN, "set_alarm", enabled=False)
            assert frames() == ["6e05000073", "6e06000074"]
            assert hass.states.get(alarm_sensor).state == "on"
            reply(second, ALARM_OFF)
            assert hass.states.get(alarm_sensor).state == "off"

            # STOP holds back an alarm that is waiting for its first write.
            samples.clear()
            async with runtime.controller.ble_lock:
                alarm = asyncio.create_task(call(const.DOMAIN, "set_alarm", enabled=False))
                await asyncio.sleep(.02)
                epoch = runtime.stop_epoch
                stop = asyncio.create_task(call(const.DOMAIN, "stop_all"))
                async with asyncio.timeout(.2):
                    while runtime.stop_epoch == epoch:
                        await asyncio.sleep(.001)
                assert frames() == []
            await asyncio.gather(alarm, stop)
            assert frames() == [STOP]

            # Once the low byte has crossed admission, the high byte completes
            # the same request before the STOP is permitted to take its lane.
            samples.clear()
            alarm = asyncio.create_task(call(const.DOMAIN, "set_alarm", enabled=False))
            await asyncio.sleep(.02)
            assert frames() == ["6e05000073"]
            await call(const.DOMAIN, "stop_all")
            await alarm
            assert frames() == ["6e05000073", "6e06000074", STOP]

            samples.clear()
            hold = {
                "motor": "back", "direction": "up", "duration_ms": 300,
                "hold_owner": "card", "hold_generation": 1,
            }
            task = asyncio.create_task(call(const.DOMAIN, "timed_move", **hold))
            await asyncio.sleep(.15)
            await call(const.DOMAIN, "timed_move", **hold)
            await asyncio.sleep(.11)
            await call("cover", "stop_cover", "back")
            await task
            assert frames() == [MOVEMENT["back_up"]] * 3 + [STOP]
            with pytest.raises(ServiceValidationError):
                await call(const.DOMAIN, "timed_move", **hold)
            assert frames()[-1] == STOP
            assert frames().count(STOP) == 1
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("operation", ["startup", "move", "alarm", "stop"])
async def test_pending_frames_never_follow_a_replacement_ble_link(hass, operation):
    entry = MockConfigEntry(domain=const.DOMAIN, data={
        CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_RICHMAT_CLASSIC_APPS,
        const.CONF_PROTOCOL_VARIANT: "blbm", const.CONF_PRODUCT_TYPE: "bed_0",
    })
    coordinator = AdjustableBedCoordinator(hass, entry)
    original, replacement = (
        SimpleNamespace(
            address=ADDRESS, is_connected=True, services=FakeServices(_layout("bed_0")),
            write_gatt_char=AsyncMock(), start_notify=AsyncMock(), stop_notify=AsyncMock(),
            disconnect=AsyncMock(),
        )
        for _ in range(2)
    )
    coordinator._client = original
    controller = await create_controller(
        coordinator, const.BED_TYPE_RICHMAT_CLASSIC_APPS, "blbm", original,
    )
    coordinator._controller = controller

    async def connect(client):
        await controller.async_on_connect(SimpleNamespace(
            client=client, address=ADDRESS, is_current=lambda: coordinator._client is client,
            async_start_notify=controller.start_notify,
        ))

    try:
        with virtual_clock():
            async with coordinator._command_lock if operation == "stop" else nullcontext():
                if operation != "startup":
                    await connect(original)
                    original.write_gatt_char.reset_mock()
                if operation == "startup":
                    task = asyncio.create_task(connect(original))
                elif operation == "move":
                    task = asyncio.create_task(controller.move_back_up())
                elif operation == "alarm":
                    task = asyncio.create_task(
                        controller.configure_alarm(
                            AlarmRequest(enabled=False, reference_time=datetime(2026, 1, 2, tzinfo=UTC))
                        )
                    )
                else:
                    task = coordinator.admit_stop_command()
                await asyncio.sleep(.01)
                assert not task.done()
                original.is_connected = False
                coordinator._client = replacement
                coordinator._position_connection_generation += 1
                controller.on_disconnect()
                await connect(replacement)
            with pytest.raises(ConnectionError):
                await task
            expected = {
                "startup": [], "move": [MOVEMENT["back_up"]], "alarm": ["6e05000073"], "stop": [],
            }
            assert [call.args[1].hex() for call in original.write_gatt_char.await_args_list] == expected[operation]
            assert [call.args[1].hex() for call in replacement.write_gatt_char.await_args_list] == [
                STARTUP, STARTUP,
            ]
            if operation == "stop":
                await coordinator.async_stop_command()
                assert replacement.write_gatt_char.await_args.args[1].hex() == STOP
    finally:
        await coordinator.async_shutdown()
