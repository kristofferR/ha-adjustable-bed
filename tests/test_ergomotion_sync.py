"""Ergomotion Sync 1.1 setup, receiver selection, movement and feedback."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, Mock

import pytest
from bleak import BleakClient
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from homeassistant.components import bluetooth
from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_USER
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

import custom_components.adjustable_bed as integration
from custom_components.adjustable_bed import config_flow, const, light
from custom_components.adjustable_bed.beds.builder import BuildContext
from custom_components.adjustable_bed.beds.ergomotion_sync import (
    FIRMWARE,
    SNORE_LEVEL,
    SNORE_ON,
    build_controller,
)
from custom_components.adjustable_bed.bluetooth_freshness import (
    AdvertisementEvidence,
    FreshnessStatus,
)
from custom_components.adjustable_bed.codec import ergomotion_sync as wire
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.controller_state import ControllerState
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.pairing import build_pair_entry_data, effective_child_data
from custom_components.adjustable_bed.profile_id import resolve_profile_id
from custom_components.adjustable_bed.profiles import ergomotion_sync as app
from custom_components.adjustable_bed.runtime_data import entry_runtime
from custom_components.adjustable_bed.state_keys import MASSAGE_TIMER_MINUTES, UNDER_BED_LIGHTS_ON
from scripts import wire_store
from scripts.wire_snapshot import FakeServices
from tests.form_helpers import finish_new_bed, form_fields, options_of
from tests.hold_lease_wire import virtual_clock
from tests.state_helpers import state_writer
from tests.test_detection import _make_service_info

FIXTURES = Path(__file__).parent / "fixtures"
VECTORS = json.loads((FIXTURES / "ergomotion_sync_vectors.json").read_text())
TYPE = const.BED_TYPE_ERGOMOTION_SYNC
ADDRESS = "AA:BB:CC:DD:EE:FF"
UART_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
DOCK_WRITE = "6e400021-b5a3-f393-e0a9-e50e24dcca9e"


@pytest.mark.parametrize("row", VECTORS["discovery"], ids=lambda row: str(row["name"]))
def test_platform_name_discovery(row):
    info = _make_service_info(name="Different displayed name")
    info.device.name = row["name"]
    result = detect_bed_type_detailed(info)
    assert app.receiver_prefix(row["name"]) == row["expected"]
    assert (TYPE in {result.bed_type, *(result.ambiguous_types or ())}) is (row["expected"] is not None)


@pytest.mark.parametrize("route", [key for key in VECTORS["profiles"] if key != "P2-A"])
async def test_selectable_layout_through_setup(hass, route):
    hinted = VECTORS["profiles"][route]
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._discovery_info = _make_service_info(name="Bedroom")
    flow._discovery_info.device.name = hinted["name"] + "Fixture"
    flow._new_bed_origin = "discovered"
    flow._finish_with_verify = AsyncMock(return_value={"type": "create_entry"})

    result = await flow._async_start_new_bed(TYPE, None)
    assert result["step_id"] == "profile_questions"
    options = options_of(form_fields(result["data_schema"])[const.CONF_PROTOCOL_VARIANT])
    assert options == [
        row["variant"] for key, row in VECTORS["profiles"].items()
        if key != "P2-A" and row["name"] == hinted["name"]
    ]
    flow._finish_with_verify.assert_not_awaited()
    result = await flow.async_step_profile_questions({const.CONF_PROTOCOL_VARIANT: hinted["variant"]})
    result = await finish_new_bed(flow, result)
    assert result["type"] == "create_entry"
    saved = flow._finish_with_verify.call_args.args[0]
    assert saved[const.CONF_BLE_DEVICE_NAME] == hinted["name"] + "Fixture"
    assert resolve_profile_id(saved) == f"{TYPE}:{hinted['variant']}"


async def test_manual_address_without_name_requires_a_remote_choice(hass, monkeypatch):
    monkeypatch.setattr(bluetooth, "async_last_service_info", lambda *_args, **_kwargs: None)
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._typed_address = ADDRESS
    flow._finish_with_verify = AsyncMock(return_value={"type": "create_entry"})
    result = await flow._async_start_new_bed(TYPE, None)
    assert result["step_id"] == "profile_questions"
    options = options_of(form_fields(result["data_schema"])[const.CONF_PROTOCOL_VARIANT])
    assert set(options) == {row["variant"] for row in VECTORS["profiles"].values()}
    invalid = await flow.async_step_profile_questions({})
    assert invalid["errors"] == {const.CONF_PROTOCOL_VARIANT: "ergomotion_sync_select_remote"}
    flow._finish_with_verify.assert_not_awaited()


async def test_fresh_dock_setup_refuses_mancini(hass):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._discovery_info = _make_service_info(name="Ergo_dockFixture")
    flow._finish_with_verify = AsyncMock()
    await flow._async_start_new_bed(TYPE, None)

    invalid = await flow.async_step_profile_questions({const.CONF_PROTOCOL_VARIANT: "mancini"})
    assert invalid["errors"] == {const.CONF_PROTOCOL_VARIANT: "ergomotion_sync_select_remote"}
    flow._finish_with_verify.assert_not_awaited()


def test_combined_entry_keeps_each_receivers_name_and_saved_remote():
    left = {
        CONF_ADDRESS: ADDRESS,
        const.CONF_BED_TYPE: TYPE,
        const.CONF_BLE_DEVICE_NAME: "Ergo_dockA",
        const.CONF_PROTOCOL_VARIANT: "rio_2",
        const.CONF_MOTOR_COUNT: 2,
        const.CONF_HAS_LIGHT: False,
    }
    right = {
        **left,
        CONF_ADDRESS: "AA:BB:CC:DD:EE:01",
        const.CONF_BLE_DEVICE_NAME: "KSBT05C15B",
        const.CONF_PROTOCOL_VARIANT: "skin2",
        const.CONF_MOTOR_COUNT: 3,
        const.CONF_HAS_LIGHT: True,
    }
    paired = build_pair_entry_data(left, right, name="Bed")
    for side, expected in (("left", left), ("right", right)):
        effective = effective_child_data(paired, side, options={
            key: left[key] for key in (
                const.CONF_BLE_DEVICE_NAME, const.CONF_PROTOCOL_VARIANT,
                const.CONF_MOTOR_COUNT, const.CONF_HAS_LIGHT,
            )
        })
        assert {key: effective[key] for key in expected} == expected


def make_client(name: str | None, *, write_only: bool = False, address: str = ADDRESS):
    dock = bool(name and name.startswith("Ergo_dock"))
    roles = ("20", "21", "22") if dock else ("01", "02", "03")
    service, writer, notify = (f"6e4000{role}-b5a3-f393-e0a9-e50e24dcca9e" for role in roles)
    return SimpleNamespace(
        address=address,
        is_connected=True,
        _connected_device=BLEDevice(address, name, {}),
        services=FakeServices({
            "services": {service: [writer] if write_only else [writer, notify]},
            "properties": {writer: ["write"], notify: ["notify"]},
        }),
        write_gatt_char=AsyncMock(),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
    )


def mock_receiver_probes(monkeypatch, *clients):
    async def advertisement(_hass, address, **_kwargs):
        return AdvertisementEvidence(FreshnessStatus.FRESH, source="host"), peers[address]

    peers = {client.address: client._connected_device for client in clients}
    for client in clients:
        client.disconnect = AsyncMock(side_effect=lambda client=client: setattr(client, "is_connected", False))
    monkeypatch.setattr(bluetooth, "async_scanner_count", lambda *_args, **_kwargs: 1)
    monkeypatch.setattr(config_flow, "async_wait_for_advertisement", advertisement)
    monkeypatch.setattr(
        bluetooth, "async_last_service_info",
        lambda _hass, address, **_kwargs: (
            _make_service_info(name=peers[address].name, address=address) if address in peers else None
        ),
    )
    establish = AsyncMock(side_effect=clients)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", establish)
    monkeypatch.setattr(integration, "async_setup_entry", AsyncMock(return_value=True))
    return establish


async def finish_registered_probe(hass, progress):
    assert progress["type"] == FlowResultType.SHOW_PROGRESS
    await hass.async_block_till_done()
    return await hass.config_entries.flow.async_configure(progress["flow_id"])


def pick_route_option(form, key, value):
    field = form_fields(form["data_schema"])[key]
    return field.shown(value) if hasattr(field, "shown") else value


async def test_setup_requires_exact_writer_before_finish(hass, enable_custom_integrations, monkeypatch):
    wrong = make_client("Ergo_dockFixture")
    wrong.services = make_client("KSBT05C15").services
    good = make_client("Ergo_dockFixture")
    establish = mock_receiver_probes(monkeypatch, wrong, good)
    flows = hass.config_entries.flow
    result = await flows.async_init(const.DOMAIN, context={"source": SOURCE_USER})
    flow_id = result["flow_id"]
    result = await flows.async_configure(flow_id, {CONF_ADDRESS: "select_by_app"})
    await flows.async_configure(flow_id, {
        const.CONF_BED_TYPE: pick_route_option(result, const.CONF_BED_TYPE, TYPE),
    })
    await flows.async_configure(flow_id, {CONF_ADDRESS: ADDRESS})
    result = await flows.async_configure(flow_id, {const.CONF_PROTOCOL_VARIANT: "rio_2"})
    assert result["step_id"] == "finish_settings"
    progress = await flows.async_configure(flow_id, {"name": "Dock"})
    blocked = await finish_registered_probe(hass, progress)

    assert blocked["step_id"] == "verify_connection"
    establish.assert_awaited_once()
    fields = form_fields(blocked["data_schema"])
    if "action" in fields:
        with pytest.raises(InvalidData):
            await flows.async_configure(flow_id, {"action": "finish"})
    else:
        await flows.async_configure(flow_id, {})
    assert not hass.config_entries.async_entries(const.DOMAIN)
    wrong.write_gatt_char.assert_not_awaited()

    progress = await flows.async_configure(flow_id, {"action": "retry"})
    verified = await finish_registered_probe(hass, progress)
    assert verified["step_id"] == "verify_connection"
    result = await flows.async_configure(flow_id, {})
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"][const.CONF_PROTOCOL_VARIANT] == "rio_2"
    assert establish.await_count == 2


@pytest.mark.parametrize(("name", "selected", "replacement"), [
    ("Ergo_dockFixture", "mancini", "rio_4"),
    ("KSBT05C15Fixture", "rio_2", "skin2"),
    ("Ergo_dockFixture", "rio_2", None),
])
async def test_manual_setup_checks_remote_against_name_first_seen_during_probe(
    hass, enable_custom_integrations, monkeypatch, name, selected, replacement,
):
    initial, retry = make_client(name), make_client(name)
    establish = mock_receiver_probes(monkeypatch, initial, retry)
    monkeypatch.setattr(bluetooth, "async_last_service_info", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(config_flow, "get_discovered_service_info", lambda *_args, **_kwargs: [])
    flows = hass.config_entries.flow
    result = await flows.async_init(const.DOMAIN, context={"source": SOURCE_USER})
    flow_id = result["flow_id"]
    result = await flows.async_configure(flow_id, {CONF_ADDRESS: "select_by_app"})
    result = await flows.async_configure(flow_id, {
        const.CONF_BED_TYPE: pick_route_option(result, const.CONF_BED_TYPE, TYPE),
    })
    assert result["step_id"] == "manual_entry"
    result = await flows.async_configure(flow_id, {CONF_ADDRESS: ADDRESS})
    assert result["step_id"] == "profile_questions"
    assert set(options_of(form_fields(result["data_schema"])[const.CONF_PROTOCOL_VARIANT])) == set(app.REMOTES)
    result = await flows.async_configure(flow_id, {const.CONF_PROTOCOL_VARIANT: selected})
    assert result["step_id"] == "finish_settings"
    progress = await flows.async_configure(flow_id, {"name": "Bedroom"})
    checked = await finish_registered_probe(hass, progress)
    establish.assert_awaited_once()
    assert not hass.config_entries.async_entries(const.DOMAIN)

    if replacement is not None:
        assert checked["step_id"] == "profile_questions"
        assert checked["errors"] == {const.CONF_PROTOCOL_VARIANT: "ergomotion_sync_select_remote"}
        choices = options_of(form_fields(checked["data_schema"])[const.CONF_PROTOCOL_VARIANT])
        assert set(choices) == set(app.route_choices(name))
        with pytest.raises(InvalidData):
            await flows.async_configure(flow_id, {const.CONF_PROTOCOL_VARIANT: selected})
        assert not hass.config_entries.async_entries(const.DOMAIN)
        progress = await flows.async_configure(flow_id, {const.CONF_PROTOCOL_VARIANT: replacement})
        checked = await finish_registered_probe(hass, progress)
        assert establish.await_count == 2

    assert checked["step_id"] == "verify_connection"
    result = await flows.async_configure(flow_id, {})
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["title"] == "Bedroom"
    assert result["data"][const.CONF_BLE_DEVICE_NAME] == name
    remote = replacement or selected
    assert result["data"][const.CONF_PROTOCOL_VARIANT] == remote
    assert result["data"][const.CONF_HAS_MASSAGE] is app.REMOTES[remote].massage
    initial.write_gatt_char.assert_not_awaited()
    retry.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("paired", [False, True])
@pytest.mark.parametrize("advertises_during_probe", [False, True])
async def test_reconfigure_released_dock_mancini_checks_each_receiver(
    hass, enable_custom_integrations, monkeypatch, paired, advertises_during_probe,
):
    left = make_client("Ergo_dockLeft")
    right = make_client("Ergo_dockRight", address="AA:BB:CC:DD:EE:01")
    rejected = make_client(
        right._connected_device.name if paired else left._connected_device.name,
        address=right.address if paired else left.address,
    )
    rejected.services = make_client("KSBT05C15").services
    attempts = (left, rejected, right) if paired else (rejected, left)
    establish = mock_receiver_probes(monkeypatch, *attempts)
    if advertises_during_probe:
        monkeypatch.setattr(bluetooth, "async_last_service_info", lambda *_args, **_kwargs: None)
    legacy = {
        CONF_ADDRESS: left.address,
        const.CONF_BED_TYPE: const.BED_TYPE_KEESON,
        const.CONF_PROTOCOL_VARIANT: const.KEESON_VARIANT_ERGOMOTION_SYNC_MANCINI,
        const.CONF_MOTOR_COUNT: 4,
    }
    saved = (
        build_pair_entry_data(legacy, {**legacy, CONF_ADDRESS: right.address}, name="Bed")
        if paired else legacy
    )
    entry = MockConfigEntry(domain=const.DOMAIN, data=saved, version=5, unique_id=saved.get(const.CONF_PAIR_ID, left.address))
    entry.add_to_hass(hass)
    flows = hass.config_entries.flow
    result = await flows.async_init(const.DOMAIN, context={
        "source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id,
        config_flow.SUGGESTED_CHOICE: TYPE,
    })
    assert result["step_id"] == "reconfigure_bed_type"
    flow_id = result["flow_id"]
    picker = await flows.async_configure(flow_id, {
        const.CONF_BED_TYPE: pick_route_option(result, const.CONF_BED_TYPE, TYPE),
    })
    assert picker["step_id"] == "profile_questions"
    options = options_of(form_fields(picker["data_schema"])[const.CONF_PROTOCOL_VARIANT])
    assert set(options) == (
        set(app.REMOTES) if advertises_during_probe else {*app.route_choices("Ergo_dock"), "mancini"}
    )

    progress = await flows.async_configure(flow_id, {const.CONF_PROTOCOL_VARIANT: "mancini"})
    blocked = await finish_registered_probe(hass, progress)
    if paired:
        blocked = await finish_registered_probe(hass, blocked)
    assert blocked["step_id"] == "migration_check_failed"
    with pytest.raises(InvalidData):
        await flows.async_configure(flow_id, {"action": "apply"})
    assert entry.data == saved
    rejected.write_gatt_char.assert_not_awaited()

    progress = await flows.async_configure(flow_id, {"action": "retry"})
    review = await finish_registered_probe(hass, progress)
    assert review["step_id"] == "migration_confirm"
    assert entry.data == saved
    completed = await flows.async_configure(flow_id, {"action": "apply"})
    assert completed["reason"] == "migration_applied"
    assert [
        call.args[1].address for call in establish.await_args_list
    ] == ([left.address, right.address, right.address] if paired else [left.address, left.address])
    if paired:
        children = [effective_child_data(entry.data, side, entry.options) for side in ("left", "right")]
    else:
        children = [entry.data]
    for child, receiver in zip(children, (left, right) if paired else (left,), strict=True):
        assert child[const.CONF_PROTOCOL_VARIANT] == "mancini"
        assert child[const.CONF_BED_TYPE] == TYPE
        peer = make_client(receiver._connected_device.name, address=receiver.address)
        coordinator = coordinator_for(hass, None, peer)
        coordinator.address = receiver.address
        coordinator.entry.data = child
        active = await connect(coordinator, child[const.CONF_PROTOCOL_VARIANT])
        with virtual_clock():
            await active.preset_zero_g()
        assert writes(peer) == [(DOCK_WRITE, "05010010000000")]
        assert child[const.CONF_BLE_DEVICE_NAME] == receiver._connected_device.name


def coordinator_for(hass, saved_name, client):
    coordinator = Mock(spec=AdjustableBedCoordinator)
    coordinator.hass = hass
    coordinator.address = ADDRESS
    coordinator.client = client
    coordinator.entry = SimpleNamespace(data={const.CONF_BLE_DEVICE_NAME: saved_name})
    coordinator.controller_state = ControllerState()
    coordinator.handle_controller_state_updates = state_writer(coordinator.controller_state)
    coordinator.cancel_command = asyncio.Event()
    coordinator.motor_pulse_count = 2
    coordinator.connection_generation = 1
    return coordinator


async def connect(coordinator, variant):
    client = cast("BleakClient", coordinator.client)
    ctrl = await build_controller(BuildContext(
        coordinator=coordinator, bed_type=TYPE, variant=variant, client=client,
    ))
    await ctrl.async_discover_capabilities()
    await ctrl.start_notify()
    return ctrl


def deliver(client, data: str):
    char, callback = client.start_notify.call_args.args
    callback(char, bytearray.fromhex(data))


async def test_coordinator_starts_feedback_with_position_sensing_disabled(hass):
    name = "KSBT05C14"
    entry = MockConfigEntry(domain=const.DOMAIN, data={
        CONF_ADDRESS: ADDRESS,
        const.CONF_BED_TYPE: TYPE,
        const.CONF_PROTOCOL_VARIANT: "skin",
        const.CONF_BLE_DEVICE_NAME: name,
        const.CONF_DISABLE_ANGLE_SENSING: True,
    })
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    client = make_client(name)
    coordinator._client = cast("BleakClient", client)
    ctrl = await build_controller(BuildContext(
        coordinator=coordinator, bed_type=TYPE, variant="skin", client=coordinator._client,
    ))
    coordinator._controller = ctrl
    try:
        assert coordinator.disable_angle_sensing
        await ctrl.async_discover_capabilities()
        await coordinator.async_start_notify()
        deliver(client, "00 00 04 b0 00 00 00 00 00 00 00 00 00 01")
        assert coordinator.controller_state.get(MASSAGE_TIMER_MINUTES) == 20
        assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is True
    finally:
        await ctrl.stop_notify()
        coordinator._client = None
        coordinator._controller = None
        await coordinator.async_shutdown()


def writes(client):
    return [(call.args[0].uuid, call.args[1].hex()) for call in client.write_gatt_char.await_args_list]


@pytest.mark.parametrize("row", VECTORS["destinations"], ids=lambda row: str(row["live_name"]))
async def test_live_destination_independent_of_saved_key_or_query(hass, row):
    cached_dock = row["command_id"] == "P3-S2-21"
    client = make_client(row["live_name"])
    ctrl = await connect(coordinator_for(hass, "Ergo_dock" if cached_dock else "KSBT05C15", client), "skin2")
    with virtual_clock():
        if cached_dock:
            await ctrl.async_refresh_diagnostics()
        else:
            await ctrl.motor_control_specs[0].open_fn(ctrl)
    expected = row["expected_destination"], bytes.fromhex(row["expected_bytes"]).hex()
    assert expected in writes(client)
    assert all(uuid == expected[0] for uuid, _ in writes(client))


@pytest.mark.parametrize("route", list(VECTORS["profiles"]))
def test_poll_batches_and_leased_release(route):
    config = VECTORS["profiles"][route]
    sid = TYPE if route == "P1-A" else f"{TYPE}:{config['variant']}"
    if route == "P2-A":
        sid += ":cached_dock"
    part = wire_store.load(family=TYPE)
    entry = part["scenarios"][sid]
    saved = entry["commands"]
    frames = dict(VECTORS["frames"][route])
    query = next(frame for name, frame in frames.items() if name.endswith("_query"))
    startup = [
        (when + n * interval, frame)
        for when, _, kind, frame, count, interval in saved["connect"]["writes"]
        if isinstance(kind, bool)
        for n in range(count)
    ]
    assert [event[1] for event in startup] == [frames["bed_type"], *[query] * len(config["polls"])]
    write_latency = startup[1][0] - config["polls"][0]
    assert [event[0] for event in startup] == [
        config["polls"][0],
        *(offset + write_latency * (index + 1) for index, offset in enumerate(config["polls"])),
    ]
    assert all(event[3] == query for event in saved["refresh:status"]["writes"])
    for ending in ("expire", "stop"):
        hold = saved[f"lease:{ending}"]
        assert hold["ended_ms"] == hold["call"]["end_after_ms"]
        clear, *moves, release = hold["writes"]
        assert clear[0] == 10 and clear[3] == release[3] == "0101b0"
        assert len(moves) == 1 and moves[0][3] == frames[
            {"P2-D": "Head up", "P2-E": "Side A up", "P3-S2": "Side A head up"}.get(route, "Head/back up")
        ]
        assert moves[0][4] > 1 and moves[0][5] == 300
    wire_store.require_full(entry, part)


@pytest.mark.parametrize("row", VECTORS["consumers"], ids=lambda row: row["id"])
async def test_notifications_apply_only_the_layouts_consumed_fields(hass, row):
    route, name = {
        "abc_dock": ("dock_rio_6", "Ergo_dock"),
        "dock_log_only": ("asend", "Ergo_dock"),
        "skin": ("skin", "KSBT05C14"),
    }[row["mode"]]
    client = make_client(name)
    coordinator = coordinator_for(hass, name, client)
    await connect(coordinator, route)
    state = coordinator.controller_state
    state[MASSAGE_TIMER_MINUTES] = row["previous"]["timer"]
    state[UNDER_BED_LIGHTS_ON] = bool(row["previous"]["light"])
    deliver(client, row["input"])
    assert state.get(MASSAGE_TIMER_MINUTES) == row["expected"]["timer"]
    assert state.get(UNDER_BED_LIGHTS_ON) is bool(row["expected"]["light"])
    assert not client.write_gatt_char.await_args_list


async def test_settings_and_version_readback_do_not_write(hass):
    client = make_client("Ergo_dock")
    coordinator = coordinator_for(hass, "Ergo_dock", client)
    ctrl = await connect(coordinator, "rio_4")
    state = coordinator.controller_state
    setting, = ctrl.controller_select_specs
    assert setting.available_fn(ctrl)
    reports = {row["id"]: row["input"] for row in VECTORS["notifications"]}
    deliver(client, reports["snore-valid-after-invalid"])
    assert state.get(SNORE_ON) is True and state.get(SNORE_LEVEL) == "high"
    assert setting.available_fn(ctrl)
    deliver(client, reports["snore-no-valid-marker"])
    assert state.get(SNORE_LEVEL) == "high"
    deliver(client, reports["snore-off"])
    assert state.get(SNORE_ON) is False and state.get(SNORE_LEVEL) is None
    assert not setting.available_fn(ctrl)
    with pytest.raises(ServiceValidationError, match="Turn on automatic anti-snore"):
        await setting.select_fn(ctrl, "medium")
    for variant in ("2", "1"):
        deliver(client, reports[f"versions-len-minus-{variant}"])
        assert [state.get(key) for key in FIRMWARE] == ["1.2.3", "4.5.6", "7.8.9"]
    deliver(client, reports["versions-invalid-length"])
    assert [state.get(key) for key in FIRMWARE] == ["1.2.3", "4.5.6", "7.8.9"]
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("route", ["mancini", "dock_rio_5", "rio_6", "skin2", "skin"])
@pytest.mark.parametrize("failed", [True, False])
async def test_flat_clears_local_timer_even_if_its_write_is_skipped_or_fails(hass, route, failed):
    name = app.REMOTES[route].prefix
    client = make_client(name)
    coordinator = coordinator_for(hass, name, client)
    ctrl = await connect(coordinator, route)
    coordinator.controller_state[MASSAGE_TIMER_MINUTES] = 20
    if failed:
        client.write_gatt_char.side_effect = BleakError("write failed")
        with pytest.raises(BleakError, match="write failed"):
            await ctrl.preset_flat()
    else:
        coordinator.cancel_command.set()
        await ctrl.preset_flat()
        client.write_gatt_char.assert_not_awaited()
    assert coordinator.controller_state.get(MASSAGE_TIMER_MINUTES) == (20 if route == "skin" else 0)


async def test_failed_type_flag_attempt_does_not_block_poll_or_replay_on_reconnect(hass):
    first = make_client("KSBT03C", write_only=True)
    coordinator = coordinator_for(hass, "KSBT03C", first)
    ctrl = await connect(coordinator, "rio_5")
    first.start_notify.assert_not_awaited()
    first.write_gatt_char.side_effect = [BleakError("type flag failed"), None, None, None]
    with virtual_clock():
        await ctrl.async_refresh_diagnostics()
    assert writes(first) == [(UART_WRITE, "030610b700"), *[(UART_WRITE, "00b0")] * 3]

    first.is_connected = False
    ctrl.on_disconnect()
    second = coordinator.client = make_client("Ergo_dock")
    ctrl = await connect(coordinator, "rio_5")
    with virtual_clock():
        await ctrl.async_refresh_diagnostics()
    assert writes(second) == [(DOCK_WRITE, "00b0")] * 3
    assert all(call.kwargs["response"] for call in second.write_gatt_char.await_args_list)


async def test_finite_hold_outlasts_the_renewable_lease_ceiling(hass):
    client = make_client("Ergo_dock")
    coordinator = coordinator_for(hass, "Ergo_dock", client)
    ctrl = await connect(coordinator, "asend")
    sent: list[tuple[float, bytes]] = []

    async def record(_char, data, *, response):
        sent.append((clock.time(), data))

    client.write_gatt_char.side_effect = record
    with virtual_clock() as clock:
        await ctrl.hold_control("back_up", 45_000)

    assert sent[0][1] == sent[-1][1] == wire.CLEAR
    assert sent[-1][0] - sent[1][0] == pytest.approx(45)
    assert sent[-2][1] == bytes.fromhex("05014000000000")
    assert sent[-1][0] - sent[-2][0] <= app.REPEAT_MS / 1000 + 1e-6


async def test_movement_never_releases_on_a_replacement_link(hass):
    first = make_client("Ergo_dock")
    coordinator = coordinator_for(hass, "Ergo_dock", first)
    ctrl = await connect(coordinator, "asend")
    second = make_client("Ergo_dock")

    async def replace_after_move(_char, data, *, response):
        if data != wire.CLEAR:
            first.is_connected = False
            coordinator.client = second
            coordinator.cancel_command.set()
            ctrl.on_disconnect()

    first.write_gatt_char.side_effect = replace_after_move
    with virtual_clock(), pytest.raises((asyncio.CancelledError, BedNotConnectedError)):
        await ctrl.move_back_up()
    assert writes(first) == [(DOCK_WRITE, "0101b0"), (DOCK_WRITE, "05014000000000")]
    second.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("row", [
    row for row in VECTORS["notifications"] if row["parser"] == "timer_bucket"
], ids=lambda row: row["id"])
def test_timer_bucket_boundaries(row):
    assert wire.timer_bucket(row["input"]) == row["expected"]


@pytest.mark.parametrize("route", VECTORS["profiles"])
def test_frozen_key_words_and_session_frames(route):
    config = VECTORS["profiles"][route]
    profile = app.REMOTES[config["variant"]]
    dock = config["name"] == "Ergo_dock"
    expected = dict(VECTORS["frames"][route])
    for action, word in VECTORS["key_words"][route].items():
        assert profile.key(word, dock).hex() == expected[action], action
    assert wire.CLEAR.hex() == expected["clear"]
    assert profile.query(dock).hex() == next(
        frame for action, frame in expected.items() if action.endswith("_query")
    )
    if route == "P3-S2":
        assert profile.query(True).hex() == expected["dock_query"]
    if route in VECTORS["previous_frames"]:
        assert set(VECTORS["previous_frames"][route]) == set(expected.values()) - {
            expected["clear"], expected["bed_type"],
        }


@pytest.mark.parametrize("level", range(4))
def test_frozen_snore_setting(level):
    assert wire.snore_setting(level).hex() == dict(VECTORS["frames"]["P2-settings"])[f"snore {level}"]


async def test_gatt_does_not_fall_back_to_a_different_service(hass):
    client = make_client("Ergo_dock")
    client.services = make_client("KSBT05C15").services
    with pytest.raises(BedNotConnectedError) as error:
        await connect(coordinator_for(hass, "KSBT05C15", client), "skin2")
    assert error.value.translation_key == "ergomotion_sync_missing_writer"
    client.write_gatt_char.assert_not_awaited()
    client.start_notify.assert_not_awaited()


async def test_retired_notification_handler_cannot_update_feedback(hass):
    name = "KSBT05C15"
    first = make_client(name)
    coordinator = coordinator_for(hass, name, first)
    ctrl = await connect(coordinator, "skin2")
    with virtual_clock():
        await ctrl.async_refresh_diagnostics()
    deliver(first, "00 00 04 b0 00 00 00 00 00 00 00 00 00 01")
    assert coordinator.controller_state.get(MASSAGE_TIMER_MINUTES) == 20
    ctrl.on_disconnect()
    second = coordinator.client = make_client(name)
    active = await connect(coordinator, "skin2")
    runtime = Mock()
    runtime.controller = runtime.capability_controller = active

    async def execute(command, **_kwargs):
        await command(active)

    runtime.async_execute_controller_command = execute
    entity = next(
        entity for entity in light._light_entities_for(hass, runtime)
        if isinstance(entity, light.AdjustableBedOnOffLight)
    )
    entity.hass = hass

    async def reply(_characteristic, frame, **_kwargs):
        feedback = "00" if frame == bytes.fromhex("01b000") else "01"
        deliver(second, f"00 00 02 58 00 00 00 00 00 00 00 00 00 {feedback}")

    second.write_gatt_char.side_effect = reply
    with virtual_clock():
        await entity.async_turn_on()
    assert writes(second) == [
        (UART_WRITE, "01b000"), (UART_WRITE, "01b000"), (UART_WRITE, "01b000"),
        (UART_WRITE, "05020002000000"),
    ]
    deliver(first, "08 01 ba 00 00 00 00 00 00 80")
    assert coordinator.controller_state.get(MASSAGE_TIMER_MINUTES) == 10
    assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is True


async def _load_feedback_bed(hass, client, variant, name):
    client._connected_device = BLEDevice(ADDRESS, name, {})
    client.services = make_client(name).services
    client.write_gatt_char = AsyncMock()
    client.start_notify = AsyncMock()
    client.stop_notify = AsyncMock()
    entry = MockConfigEntry(domain=const.DOMAIN, data={
        CONF_ADDRESS: ADDRESS,
        const.CONF_BED_TYPE: TYPE,
        const.CONF_PROTOCOL_VARIANT: variant,
        const.CONF_BLE_DEVICE_NAME: name,
    }, version=5, unique_id=ADDRESS)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry_runtime(hass, entry.entry_id)
    assert coordinator.is_connected
    client.write_gatt_char.reset_mock()
    return coordinator


def _skin_light_report(client, on: bool) -> None:
    deliver(client, f"00 00 04 b0 00 00 00 00 00 00 00 00 00 {int(on):02x}")


def _dock_snore_report(client, level: int) -> None:
    deliver(client, f"00 00 ba b8 b8 00 00 00 00 00 00 00 00 00 00 05 {level:02x} 00 00 00")


@pytest.mark.parametrize(("domain", "service", "key"), [
    ("light", "toggle", "under_bed_lights"),
    ("button", "press", "toggle_light"),
])
async def test_skin_native_toggle_requires_readback_before_turn_off(
    hass, enable_custom_integrations, mock_coordinator_connected, mock_bleak_client,
    domain, service, key,
):
    client = mock_bleak_client
    coordinator = await _load_feedback_bed(hass, client, "skin", "KSBT05C14")
    registry = er.async_get(hass)
    toggle_entity_id = registry.async_get_entity_id(domain, const.DOMAIN, f"{ADDRESS}_{key}")
    light_entity_id = registry.async_get_entity_id("light", const.DOMAIN, f"{ADDRESS}_under_bed_lights")
    physical_on = False
    _skin_light_report(client, physical_on)
    assert hass.states.get(light_entity_id).state == "off"

    async def write(_char, frame, **_kwargs):
        nonlocal physical_on
        if frame == bytes.fromhex("05020002000000"):
            physical_on = not physical_on
        elif frame == bytes.fromhex("01b000"):
            _skin_light_report(client, physical_on)

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await hass.services.async_call(domain, service, {"entity_id": toggle_entity_id}, blocking=True)
        assert physical_on
        assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is None
        assert writes(client).count((UART_WRITE, "05020002000000")) == 1
        client.write_gatt_char.reset_mock()
        await hass.services.async_call("light", "turn_off", {"entity_id": light_entity_id}, blocking=True)

    assert not physical_on
    assert hass.states.get(light_entity_id).state == "off"
    assert [frame for _, frame in writes(client) if frame in {"05020002000000", "01b000"}] == [
        "01b000", "05020002000000",
    ]


@pytest.mark.parametrize("disconnect", [False, True], ids=["new-report", "disconnect"])
async def test_skin_turn_on_cannot_publish_over_current_feedback(
    hass, enable_custom_integrations, mock_coordinator_connected, mock_bleak_client,
    mock_establish_connection, disconnect,
):
    client = mock_bleak_client
    coordinator = await _load_feedback_bed(hass, client, "skin2", "KSBT05C15")
    entity_id = er.async_get(hass).async_get_entity_id(
        "light", const.DOMAIN, f"{ADDRESS}_under_bed_lights",
    )
    replacement = make_client("KSBT05C15")
    replacement.disconnect = AsyncMock()
    mock_establish_connection.side_effect = [replacement]
    _skin_light_report(client, False)

    async def write(_char, frame, **_kwargs):
        if frame == bytes.fromhex("05020002000000"):
            if disconnect:
                client.is_connected = False
                coordinator._on_disconnect(client)
            else:
                _skin_light_report(client, False)

    async def report(_char, frame, **_kwargs):
        if frame == bytes.fromhex("01b000"):
            _skin_light_report(replacement, False)

    client.write_gatt_char.side_effect = write
    replacement.write_gatt_char.side_effect = report
    with virtual_clock():
        await hass.services.async_call("light", "turn_on", {"entity_id": entity_id}, blocking=True)
        assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is (None if disconnect else False)
        await hass.services.async_call("light", "turn_off", {"entity_id": entity_id}, blocking=True)

    assert [row for row in writes(client) if row[1] == "05020002000000"] == [(UART_WRITE, "05020002000000")]
    assert hass.states.get(entity_id).state == "off"
    assert writes(replacement) == ([(UART_WRITE, "01b000")] * 3 if disconnect else [])


@pytest.mark.parametrize("enable", [True, False], ids=["enable", "change-sensitivity"])
async def test_dock_snore_write_keeps_intervening_report(
    hass, enable_custom_integrations, mock_coordinator_connected, mock_bleak_client, enable,
):
    client = mock_bleak_client
    await _load_feedback_bed(hass, client, "rio_4", "Ergo_dock")
    registry = er.async_get(hass)
    switch = registry.async_get_entity_id("switch", const.DOMAIN, f"{ADDRESS}_controller_switch_{SNORE_ON}")
    select = registry.async_get_entity_id("select", const.DOMAIN, f"{ADDRESS}_controller_select_{SNORE_LEVEL}")
    _dock_snore_report(client, 0 if enable else 1)
    setting = {"entity_id": select, "option": "medium"}
    expected_frame = "070611b75040010000" if enable else "070611b75040020000"

    async def write(_char, frame, **_kwargs):
        if frame.hex() == expected_frame:
            _dock_snore_report(client, 0 if enable else 3)

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        if enable:
            await hass.services.async_call("switch", "turn_on", {"entity_id": switch}, blocking=True)
            assert hass.states.get(switch).state == "off"
            assert hass.states.get(select).state == "unavailable"
        await hass.services.async_call("select", "select_option", setting, blocking=True)

    assert hass.states.get(select).state == ("unavailable" if enable else "high")
    assert [row for row in writes(client) if row[1].startswith("0706")] == [(DOCK_WRITE, expected_frame)]


@pytest.mark.parametrize("reply", [3, 0, None], ids=["enabled", "off", "no-reply"])
async def test_dock_sensitivity_service_after_idle_disconnect(
    hass, enable_custom_integrations, mock_coordinator_connected, mock_bleak_client, reply,
):
    client = mock_bleak_client
    coordinator = await _load_feedback_bed(hass, client, "rio_4", "Ergo_dock")
    entity_id = er.async_get(hass).async_get_entity_id(
        "select", const.DOMAIN, f"{ADDRESS}_controller_select_{SNORE_LEVEL}",
    )
    assert entity_id is not None
    char, stale_callback = client.start_notify.call_args.args
    enabled = "00 00 ba b8 b8 00 00 00 00 00 00 00 00 00 00 05 03 00 00 00"
    deliver(client, enabled)
    assert coordinator.controller_state.get(SNORE_LEVEL) == "high"
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=45))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert not coordinator.is_connected
    assert coordinator.controller_state.get(SNORE_LEVEL) is None
    client.write_gatt_char.reset_mock()

    async def report(_char, frame, **_kwargs):
        if frame == bytes.fromhex("05010000000000"):
            # A delayed reply from the previous session cannot authorize the setting.
            stale_callback(char, bytearray.fromhex(enabled))
            if reply is not None:
                _dock_snore_report(client, reply)

    client.write_gatt_char.side_effect = report
    setting = {"entity_id": entity_id, "option": "medium"}
    assert hass.states.get(entity_id).state == "unknown"
    with virtual_clock():
        if reply:
            await hass.services.async_call("select", "select_option", setting, blocking=True)
        else:
            message = "Turn on automatic anti-snore" if reply == 0 else "The bed did not report"
            with pytest.raises(ServiceValidationError, match=message):
                await hass.services.async_call("select", "select_option", setting, blocking=True)

    frames = writes(client)
    assert (DOCK_WRITE, "05010000000000") in frames
    if reply:
        assert frames[-1] == (DOCK_WRITE, "070611b75040020000")
        assert hass.states.get(entity_id).state == "medium"
    else:
        assert not any(frame.startswith("0706") for _, frame in frames)
        assert coordinator.controller_state.get(SNORE_ON) is (False if reply == 0 else None)
        if reply == 0:
            assert hass.states.get(entity_id).state == "unavailable"
            await hass.services.async_call("select", "select_option", setting, blocking=True)
            assert writes(client) == frames
