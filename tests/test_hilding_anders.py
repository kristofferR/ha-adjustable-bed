"""Signed movement frames and fail-closed HILDING ANDERS receiver selection."""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aioesphomeapi.api_pb2 import BluetoothGATTWriteResponse  # ty: ignore[missing-module-member]
from bleak_esphome.backend.client import ESPHomeClient
from habluetooth.client_mgmt import HaMgmtClient
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_USER
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.hilding_anders import (
    HildingAndersController,
    resolve_writer,
)
from custom_components.adjustable_bed.command_scheduler import current_command_context
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedCommandTimedOutError, BedNotConnectedError
from scripts.wire_snapshot import FakeServices
from tests.error_helpers import raises_key
from tests.form_helpers import past_fitting_apps
from tests.hold_lease_wire import virtual_clock
from tests.okin_nframe_vectors import HILDING_ANDERS_FRAMES as FRAMES
from tests.test_dynasty_base_a_esphome import _Proxy
from tests.test_okin_family_flow import ADDRESS, entry_for, finish_check
from tests.test_vibradorm_family_flow import bluetooth_patches

APP = const.BED_TYPE_HILDING_ANDERS
CONFIRMED = const.CONF_HILDING_ANDERS_RECEIVER_ADDRESS
TX = "62741525-52f9-8864-b1ab-3b3a8d65950b"
OTHER_ADDRESS = "AA:BB:CC:DD:EE:00"
RESPONSE_BACKEND_ERROR = "hilding_anders_response_backend"


def make_client(*properties, address=ADDRESS, uuid=TX, duplicate=False):
    # The APK has no service pin. This service list is intentionally arbitrary.
    tx = SimpleNamespace(uuid=uuid, properties=properties, handle=3)
    services = [SimpleNamespace(uuid="1234", characteristics=[tx])]
    if duplicate:
        services.append(SimpleNamespace(
            uuid="5678", characteristics=[SimpleNamespace(uuid=TX, properties=("read",), handle=7)],
        ))
    client = SimpleNamespace(
        address=address, services=services, is_connected=True,
        write_gatt_char=AsyncMock(), read_gatt_char=AsyncMock(), start_notify=AsyncMock(),
    )

    async def disconnect():
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    return client


def session(client):
    return SimpleNamespace(
        address=ADDRESS, client=client, is_current=lambda: client.is_connected,
    )


def controller(client, confirmed=ADDRESS):
    coordinator = MagicMock(
        client=client, cancel_command=asyncio.Event(), motor_count=2,
        entry=SimpleNamespace(data={CONFIRMED: confirmed}),
    )
    return HildingAndersController(coordinator)


def esphome_client(*properties):
    client = make_client(*properties)
    client._backend = MagicMock(spec=ESPHomeClient, _feature_flags=0)
    client._connected_scanner = SimpleNamespace(source="proxy")
    return client


@pytest.mark.parametrize(("properties", "overrides"), [
    (("write",), {"address": OTHER_ADDRESS}),
    (("write",), {"uuid": "62741625-52f9-8864-b1ab-3b3a8d65950b"}),
    (("write",), {"duplicate": True}),
    (("read", "notify", "authenticated-signed-writes"), {}),
    (("write", "write-without-response"), {}),
])
def test_writer_must_be_unique_exact_and_have_one_supported_mode(properties, overrides):
    with pytest.raises(BedNotConnectedError):
        resolve_writer(make_client(*properties, **overrides), ADDRESS)


def test_hci_management_admits_only_the_no_response_writer():
    response = make_client("write")
    response._backend = MagicMock(spec=HaMgmtClient)
    with raises_key(RESPONSE_BACKEND_ERROR, BedNotConnectedError):
        resolve_writer(response, ADDRESS)
    no_response = make_client("write-without-response")
    no_response._backend = response._backend
    assert resolve_writer(no_response, ADDRESS) == (no_response.services[0].characteristics[0], False)


async def test_installed_proxy_cannot_correlate_a_late_write_reply():
    """The proxy's address and handle matcher alone cannot qualify release."""
    proxy = _Proxy()
    char = SimpleNamespace(handle=proxy.handle)
    movement = asyncio.create_task(
        ESPHomeClient.write_gatt_char(proxy.backend, char, bytes.fromhex(FRAMES["back_up"]), True),
    )
    await asyncio.sleep(0)
    assert proxy.transport.requests == 1
    movement.cancel()
    with pytest.raises(asyncio.CancelledError):
        await movement
    release = asyncio.create_task(
        ESPHomeClient.write_gatt_char(proxy.backend, char, bytes.fromhex(FRAMES["release"]), True),
    )
    await asyncio.sleep(0)
    assert proxy.transport.requests == 2
    packet = BluetoothGATTWriteResponse(address=proxy.address, handle=proxy.handle)
    proxy.connection.process_packet(83, packet.SerializeToString())
    await release  # Only the expired movement was answered.


@pytest.mark.parametrize("response", [False, True])
async def test_registered_runtime_only_admits_correlation_safe_proxy_mode(
    hass, enable_custom_integrations, mock_coordinator_connected, mock_establish_connection, response,
):
    mode = "write" if response else "write-without-response"
    client = esphome_client(mode)
    client.services = FakeServices({
        "services": {"00000000-0000-0000-0000-000000000000": [TX]},
        "properties": {TX: [mode]},
    })
    proxy = _Proxy()
    proxy.address = proxy.backend._address_as_int = int(ADDRESS.replace(":", ""), 16)

    async def connect(*_args, **_kwargs):
        client.is_connected = True
        return client

    async def write(char, data, *, response):
        await ESPHomeClient.write_gatt_char(proxy.backend, char, data, response)

    mock_establish_connection.side_effect = connect
    client.write_gatt_char.side_effect = write
    entry = entry_for(hass, {
        const.CONF_BED_TYPE: APP, CONFIRMED: ADDRESS, const.CONF_CONNECTION_MODE: "always",
    })
    assert await hass.config_entries.async_setup(entry.entry_id) is (not response)
    if response:
        assert "Choose a direct Bluetooth adapter using BlueZ" in entry.reason
        assert proxy.transport.requests == 0
        client.write_gatt_char.assert_not_awaited()
        return

    try:
        device = dr.async_get(hass).async_get_device_by_identifier(
            (const.DOMAIN, ADDRESS), entry.entry_id,
        )
        assert device is not None
        with virtual_clock():
            await hass.services.async_call(
                const.DOMAIN, "hold_control",
                {"device_id": device.id, "control": "back_up", "duration": 0.1},
                blocking=True,
            )
        assert proxy.transport.requests == 13
        assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
            *([FRAMES["back_up"]] * 2), *([FRAMES["release"]] * 11),
        ]
        assert all(call.kwargs["response"] is False for call in client.write_gatt_char.await_args_list)
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)


def test_name_and_shared_undiscriminating_services_do_not_select_the_app():
    info = MagicMock(spec=BluetoothServiceInfoBleak)
    info.name = "HILDING ANDERS"
    info.address = ADDRESS
    info.device = None
    info.service_uuids = [const.OKIMAT_SERVICE_UUID]
    info.manufacturer_data = info.service_data = {}
    detected = detect_bed_type_detailed(info)
    assert detected.bed_type != APP
    assert APP not in (detected.ambiguous_types or ())


async def test_runtime_requires_owner_confirmation_and_has_no_startup_gatt_io():
    client = make_client("write-without-response")
    with pytest.raises(BedNotConnectedError):
        await controller(client, confirmed=OTHER_ADDRESS).async_on_connect(session(client))
    ctrl = controller(client)
    await ctrl.async_on_connect(session(client))
    assert tuple(spec.key for spec in ctrl.motor_control_specs) == ("back", "legs")
    assert ctrl.controller_button_specs[0].hold.control == "combined_down"
    assert not ctrl.supports_preset_flat
    assert not ctrl.memory_slot_count
    await ctrl.stop_all()
    client.read_gatt_char.assert_not_called()
    client.write_gatt_char.assert_not_called()
    client.start_notify.assert_not_called()


@pytest.mark.parametrize(("control", "response"), [
    ("back_up", True), ("back_down", False), ("legs_up", False),
    ("legs_down", True), ("combined_down", False),
])
async def test_frozen_motion_and_coalesced_release_cadence(control, response):
    client = make_client("write" if response else "write-without-response")
    ctrl = controller(client)
    await ctrl.async_on_connect(session(client))
    calls = []
    with virtual_clock() as clock:
        def record(characteristic, frame, *, response):
            calls.append((round(clock.now * 1000), characteristic, frame.hex(), response))

        client.write_gatt_char.side_effect = record
        await ctrl.hold_control(control, 185)
    writer = client.services[0].characteristics[0]
    assert calls == [
        *((ms, writer, FRAMES[control], response) for ms in (0, 90, 180)),
        *((185 + ms, writer, FRAMES["release"], response) for ms in range(0, 901, 90)),
    ]


@pytest.mark.parametrize("replaced", [False, True])
async def test_cancellation_settles_the_submitted_write_before_same_link_release(replaced):
    client = make_client("write")
    ctrl = controller(client)
    await ctrl.async_on_connect(session(client))
    started = asyncio.Event()
    finish = asyncio.Event()
    frames = []

    async def write(_char, frame, **_kwargs):
        frames.append(frame.hex())
        if frame.hex() != FRAMES["release"]:
            started.set()
            await finish.wait()

    client.write_gatt_char.side_effect = write
    replacement = make_client("write") if replaced else None
    with virtual_clock():
        task = asyncio.create_task(ctrl.hold_control("combined_down", 2000))
        await started.wait()
        task.cancel()
        await asyncio.sleep(0)
        assert frames == [FRAMES["combined_down"]]
        if replacement is not None:
            ctrl._coordinator.client = replacement
            await ctrl.async_on_connect(session(replacement))
        finish.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert frames == [FRAMES["combined_down"]] + [FRAMES["release"]] * (0 if replaced else 11)
    if replacement is not None:
        replacement.write_gatt_char.assert_not_called()


async def test_hold_expired_while_waiting_for_write_lane_never_writes():
    client = make_client("write")
    ctrl = controller(client)
    await ctrl.async_on_connect(session(client))
    with virtual_clock():
        async with ctrl._ble_lock:
            await ctrl.hold_control("back_up", 10)
    client.write_gatt_char.assert_not_called()


async def test_slow_release_stays_bounded_and_a_timed_out_motion_is_reported():
    client = make_client("write")
    ctrl = controller(client)
    await ctrl.async_on_connect(session(client))
    calls = []
    with virtual_clock() as clock:
        async def write(_char, frame, **_kwargs):
            calls.append((round(clock.now * 1000), frame.hex()))
            if frame.hex() == FRAMES["back_up"]:
                await asyncio.Event().wait()
            await asyncio.sleep(0.5)

        client.write_gatt_char.side_effect = write
        with pytest.raises(TimeoutError):
            await ctrl.hold_control("back_up", 100)
        assert clock.now == pytest.approx(1.99)
    assert calls == [
        (0, FRAMES["back_up"]),
        (1000, FRAMES["release"]),
        (1500, FRAMES["release"]),
    ]


async def test_late_backend_timeout_never_dispatches_another_release():
    client = make_client("write")
    ctrl = controller(client)
    await ctrl.async_on_connect(session(client))
    release_times = []
    with virtual_clock() as clock:
        async def write(_char, frame, **_kwargs):
            if frame.hex() == FRAMES["release"]:
                release_times.append(clock.now)
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    # Settle the write with its own error after release's deadline.
                    await asyncio.sleep(0.02)
                    raise TimeoutError("late backend timeout") from None

        client.write_gatt_char.side_effect = write
        with pytest.raises(TimeoutError, match="late backend timeout"):
            await ctrl.hold_control("back_up", 10)
        assert clock.now == pytest.approx(1.02)
    assert release_times == [pytest.approx(0.01)]


@pytest.mark.parametrize(("release_stalls", "releases"), [(False, 11), (True, 12)])
async def test_scheduler_stop_releases_active_motion_without_reconnecting(
    hass, monkeypatch, release_stalls, releases,
):
    entry = entry_for(hass, {const.CONF_BED_TYPE: APP, CONFIRMED: ADDRESS})
    coordinator = AdjustableBedCoordinator(hass, entry)
    client = make_client("write")
    ctrl = HildingAndersController(coordinator)
    coordinator._client = client
    coordinator._controller = ctrl
    await ctrl.async_on_connect(session(client))
    ensure = AsyncMock(return_value=True)
    monkeypatch.setattr(coordinator, "async_ensure_connected", ensure)
    started = asyncio.Event()
    finish = asyncio.Event()
    context = None

    async def write(_char, frame, **_kwargs):
        if frame.hex() == FRAMES["back_up"]:
            started.set()
            await finish.wait()
        elif release_stalls:
            await asyncio.Event().wait()

    async def move(live):
        nonlocal context
        context = current_command_context()
        await live.hold_control("back_up", 500)

    client.write_gatt_char.side_effect = write
    try:
        with virtual_clock():
            movement = asyncio.create_task(coordinator.async_execute_controller_command(move))
            await started.wait()
            stop = coordinator.admit_stop_command()
            assert not stop.done()
            finish.set()
            _, stop_result = await asyncio.gather(movement, stop, return_exceptions=True)
            if release_stalls:
                assert isinstance(stop_result, BedCommandTimedOutError)
                # The release never went out, so the next STOP sends it.
                release_stalls = False
            else:
                assert stop_result is None
            await coordinator.async_stop_command()
        assert context is not None
        assert context.cleanup_stop_sent is (releases == 11)
        assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
            FRAMES["back_up"], *([FRAMES["release"]] * releases),
        ]
        ensure.assert_awaited_once()
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("route", ["incompatible", "direct", "proxy_response"])
@pytest.mark.parametrize("reconfigure", [False, True])
async def test_setup_and_reconfigure_require_confirmation_and_live_writer(
    hass, enable_custom_integrations, route, reconfigure,
):
    compatible = route == "direct"
    client = (
        esphome_client("write") if route == "proxy_response"
        else make_client("write" if compatible else "read")
    )
    manager = hass.config_entries.flow
    entry = entry_for(hass, {const.CONF_BED_TYPE: const.BED_TYPE_OKIN_HANDLE}) if reconfigure else None
    before = dict(entry.data) if entry is not None else None
    context = {"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id} if entry else {"source": SOURCE_USER}
    with ExitStack() as stack:
        establish = bluetooth_patches(stack, client)
        stack.enter_context(patch(
            "custom_components.adjustable_bed.config_flow.get_discovered_service_info", return_value=[],
        ))
        stack.enter_context(patch.object(AdjustableBedConfigFlow, "_verification_possible", return_value=False))
        stack.enter_context(patch("custom_components.adjustable_bed.async_setup_entry", new=AsyncMock(return_value=True)))
        result = await manager.async_init(const.DOMAIN, context=context)
        flow_id = result["flow_id"]
        if not reconfigure:
            result = await manager.async_configure(flow_id, {CONF_ADDRESS: "select_by_app"})
        result = await past_fitting_apps(hass, result)
        result = await manager.async_configure(flow_id, {const.CONF_BED_TYPE: APP})
        if not reconfigure:
            assert result["step_id"] == "manual_entry"
            result = await manager.async_configure(flow_id, {CONF_ADDRESS: ADDRESS})
        assert result["step_id"] == "profile_questions"
        result = await manager.async_configure(flow_id, {CONFIRMED: OTHER_ADDRESS})
        assert result["errors"] == {CONFIRMED: "hilding_anders_address_confirmation"}
        establish.assert_not_called()
        result = await manager.async_configure(flow_id, {CONFIRMED: ADDRESS.lower()})
        if not reconfigure:
            assert result["step_id"] == "finish_settings"
            result = await manager.async_configure(flow_id, {CONF_NAME: "Bed"})
        result = await finish_check(hass, result)
        establish.assert_awaited_once()
        assert establish.await_args.kwargs["use_services_cache"] is False
        client.disconnect.assert_awaited_once()
        client.read_gatt_char.assert_not_called()
        client.write_gatt_char.assert_not_called()
        client.start_notify.assert_not_called()
        if route == "proxy_response":
            assert "Choose a direct Bluetooth adapter using BlueZ" in str(result["description_placeholders"])
        if entry is not None:
            assert entry.data == before
        if compatible and reconfigure:
            assert result["step_id"] == "migration_confirm"
            with patch.object(hass.config_entries, "async_schedule_reload"):
                result = await manager.async_configure(flow_id, {"action": "apply"})
            assert result["reason"] == "migration_applied"
            assert entry.data[CONFIRMED].upper() == ADDRESS
        elif compatible:
            assert result["step_id"] == "verify_connection"
            result = await manager.async_configure(flow_id, {})
            assert result["type"] is FlowResultType.CREATE_ENTRY
            assert result["data"][CONFIRMED].upper() == ADDRESS
        elif reconfigure:
            assert result["step_id"] == "migration_check_failed"
            manager.async_abort(flow_id)
        else:
            assert result["step_id"] == "verify_connection"
            assert set(result["data_schema"].schema["action"].config["options"]) == {"retry", "change_app"}
            assert not hass.config_entries.async_entries(const.DOMAIN)
            manager.async_abort(flow_id)
