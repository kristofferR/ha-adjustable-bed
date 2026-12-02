"""Beyosa A55 admission and local controls on both isolated receiver routes."""

from __future__ import annotations

import asyncio
from dataclasses import astuple
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from aioesphomeapi.model import BluetoothProxyFeature
from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
from bleak.backends.bluezdbus.defs import BLUEZ_ERROR_IN_PROGRESS
from bleak.exc import BleakError
from bleak_esphome.backend.client import ESPHomeClient
from dbus_fast.constants import MessageType
from dbus_fast.message import Message
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.jiecang.beyosa import BeyosaController, select_link
from custom_components.adjustable_bed.codec.jiecang import TRANSPORTS
from custom_components.adjustable_bed.command_scheduler import (
    _CURRENT_COMMAND_CONTEXT,
    CommandContext,
    CommandKind,
    CommandOutcome,
    HoldLease,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.pairing import (
    build_pair_entry_data,
    supports_single_address_pairing,
)
from custom_components.adjustable_bed.profile_id import profile_route, resolve_profile_id
from custom_components.adjustable_bed.services import _async_timed_move
from scripts.wire_snapshot import FakeServices
from tests.hold_lease_wire import leased_hold, virtual_clock
from tests.test_config_flow import _advance_progress, _patch_gate, _settings
from tests.test_detection import _make_service_info
from tests.test_jiecang_family_flow import ADDRESS, entry_for, reconfigure
from tests.test_setup_routes import _typed
from tests.test_vibradorm_family_flow import bluetooth_patches

RELEASE = bytes.fromhex("f1 f1 4e 02 00 00 50 7e")
BACK_UP = bytes.fromhex("f1 f1 01 01 01 03 7e")
FLAT = bytes.fromhex("f1 f1 08 01 01 0a 7e")
ANSWERS = {const.CONF_BEYOSA_CONFIRMED_ADDRESS: ADDRESS, const.CONF_BEYOSA_RECEIVER: "g1"}
DATA = {CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_BEYOSA, **ANSWERS}


def receiver(*keys: str):
    services, properties = {}, {}
    for key in keys:
        service, out, notify, name = astuple(TRANSPORTS[key])
        services[service] = list(dict.fromkeys(uuid for uuid in (out, notify, name) if uuid))
        properties[out] = ["write", "write-without-response"]
        if out != notify:
            properties[notify] = ["notify"]
    client = SimpleNamespace(
        address=ADDRESS,
        is_connected=True,
        services=FakeServices({"services": services, "properties": properties}),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        write_gatt_char=AsyncMock(),
    )

    async def disconnect():
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    return client


@pytest.mark.parametrize("key", ["g1", "g3"])
def test_admits_exact_roles_and_uses_fixed_response_policy(key):
    client = receiver(key)
    data = {**DATA, const.CONF_BEYOSA_RECEIVER: key}
    route = TRANSPORTS[key]
    link = select_link(client, data)
    assert link.out is client.services.get_characteristic(route.write_uuid)
    assert link.notify is client.services.get_characteristic(route.notify_uuid)
    assert link.response
    link.out.properties[:] = ["write-without-response"]
    assert not select_link(client, data).response


@pytest.mark.parametrize(
    "defect",
    [
        "absent confirmation",
        "wrong address",
        "auto",
        "wrong receiver",
        "Peilin only",
        "mixed R1/R2",
        "mixed R1/R3",
        "duplicate service",
        "duplicate role",
        "foreign role",
        "missing OUT",
        "missing notify",
        "missing name",
        "read-only OUT",
        "indicate only",
    ],
)
def test_fails_closed_on_address_or_role_mismatch(defect):
    client = receiver(
        *{
            "mixed R1/R2": ("g1", "g3"),
            "mixed R1/R3": ("g1", "g2"),
            "Peilin only": ("g2",),
            "wrong receiver": ("g3",),
        }.get(defect, ("g1",))
    )
    data = dict(DATA)
    service = next(iter(client.services))
    if defect == "absent confirmation":
        del data[const.CONF_BEYOSA_CONFIRMED_ADDRESS]
    elif defect == "wrong address":
        client.address = "00:22:33:44:55:66"
    elif defect == "auto":
        data[const.CONF_BEYOSA_RECEIVER] = "auto"
    elif defect == "duplicate service":
        client.services._services.append(service)
    elif defect == "duplicate role":
        service.characteristics.append(service.characteristics[0])
    elif defect == "foreign role":
        service.characteristics.append(SimpleNamespace(uuid=TRANSPORTS["g2"].write_uuid))
    elif defect == "read-only OUT":
        service.characteristics[0].properties[:] = ["read"]
    elif defect == "indicate only":
        service.characteristics[1].properties[:] = ["indicate"]
    elif defect.startswith("missing"):
        service.characteristics.pop(
            {"missing OUT": 0, "missing notify": 1, "missing name": 2}[defect]
        )

    with pytest.raises(BedNotConnectedError):
        select_link(client, data)
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


def test_profile_id_and_standalone_boundary_without_discovery_inference():
    assert resolve_profile_id(DATA) == "beyosa"
    assert profile_route("beyosa").bed_type == const.BED_TYPE_BEYOSA
    for key in ("g1", "g3"):
        result = detect_bed_type_detailed(
            _make_service_info(
                name="Beyosa",
                service_uuids=[TRANSPORTS[key].service_uuid],
            )
        )
        assert const.BED_TYPE_BEYOSA not in (result.bed_type, *(result.ambiguous_types or ()))
    assert not supports_single_address_pairing(const.BED_TYPE_BEYOSA)
    with pytest.raises(ValueError, match="Beyosa supports standalone"):
        build_pair_entry_data(DATA, {**DATA, CONF_ADDRESS: "22:33:44:55:66:77"}, name="Dual bed")


@pytest.mark.parametrize("complete", [True, False])
async def test_first_setup_requires_affirmative_address_and_fresh_endpoint(
    hass,
    enable_custom_integrations,
    complete,
):
    client = receiver("g1") if complete else receiver("g1", "g3")
    connect = AsyncMock(return_value=client)
    manager = hass.config_entries.flow
    with (
        _patch_gate("hci0", -55),
        patch("homeassistant.components.bluetooth.async_scanner_count", return_value=0),
        patch("bleak_retry_connector.establish_connection", connect),
        patch("custom_components.adjustable_bed.config_flow.discover_services", AsyncMock()),
    ):
        result = await _typed(hass, const.BED_TYPE_JIECANG_APP)
        assert result["step_id"] == "jiecang_family"
        flow_id = result["flow_id"]
        result = await manager.async_configure(flow_id, {"choice": "beyosa"})
        assert result["step_id"] == "profile_questions"
        wrong = {**ANSWERS, const.CONF_BEYOSA_CONFIRMED_ADDRESS: "22:33:44:55:66:77"}
        result = await manager.async_configure(flow_id, wrong)
        assert result["errors"] == {
            const.CONF_BEYOSA_CONFIRMED_ADDRESS: "beyosa_address_confirmation"
        }
        connect.assert_not_awaited()
        result = await manager.async_configure(flow_id, ANSWERS)
        result = await _settings(hass, result, {CONF_NAME: "Beyosa bed"})
        result = await _advance_progress(hass, result)
        if complete:
            assert result["step_id"] == "verify_connection"
            result = await manager.async_configure(flow_id, {})
            assert result["type"] is FlowResultType.CREATE_ENTRY
            assert result["data"][const.CONF_BEYOSA_CONFIRMED_ADDRESS] == ADDRESS
            assert result["data"][const.CONF_BEYOSA_RECEIVER] == "g1"
        else:
            assert result["step_id"] == "retry_beyosa_receiver"
            assert not hass.config_entries.async_entries(const.DOMAIN)
            manager.async_abort(flow_id)
    assert connect.await_args.kwargs["use_services_cache"] is False
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("key", ["g1", "g3"])
async def test_reconfigure_only_saves_the_selected_receiver(hass, enable_custom_integrations, key):
    from contextlib import ExitStack

    entry = entry_for(hass, {const.CONF_BED_TYPE: const.BED_TYPE_JIECANG})
    before = dict(entry.data)
    client = receiver(key)
    manager = hass.config_entries.flow
    with ExitStack() as stack:
        connect = bluetooth_patches(stack, client)
        result = await reconfigure(hass, entry)
        flow_id = result["flow_id"]
        result = await manager.async_configure(flow_id, {"choice": "beyosa"})
        assert result["step_id"] == "profile_questions"
        result = await manager.async_configure(flow_id, ANSWERS)
        result = await _advance_progress(hass, result)
        assert entry.data == before
        if key == "g1":
            assert result["step_id"] == "migration_confirm"
            result = await manager.async_configure(flow_id, {"action": "apply"})
            assert result["reason"] == "migration_applied"
            assert entry.data[const.CONF_PROFILE_ID] == "beyosa"
        else:
            assert result["step_id"] == "migration_check_failed"
            manager.async_abort(flow_id)
    assert connect.await_args.kwargs["use_services_cache"] is False
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("mode", ["setup", "runtime"])
@pytest.mark.parametrize(
    "result", ["fresh", "host-only", "clear-failed", "rerouted", "wrong-roles"]
)
async def test_affected_proxy_requires_device_cache_clear_and_same_source_reconnect(
    hass,
    monkeypatch,
    mock_coordinator_connected,
    mock_establish_connection,
    mode,
    result,
):
    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow

    def proxy(client, source="proxy"):
        client._connected_scanner = SimpleNamespace(source=source)
        backend = client._backend = Mock(spec=ESPHomeClient)
        backend._feature_flags = BluetoothProxyFeature.REMOTE_CACHING
        if result != "host-only":
            backend._feature_flags |= BluetoothProxyFeature.CACHE_CLEARING
        client.clear_cache = AsyncMock(return_value=result != "clear-failed")
        return client

    cached = proxy(receiver("g1"))
    fresh = proxy(
        receiver("g3" if result == "wrong-roles" else "g1"),
        "another-proxy" if result == "rerouted" else "proxy",
    )
    mock_establish_connection.side_effect = [cached, fresh]
    if mode == "runtime":
        coordinator = AdjustableBedCoordinator(hass, entry_for(hass, DATA))
        coordinator._max_retries = 1
        try:
            assert await coordinator.async_connect() is (result == "fresh")
        finally:
            await coordinator.async_shutdown()
        assert fresh.start_notify.await_count == (1 if result == "fresh" else 0)
    else:
        flow = AdjustableBedConfigFlow()
        flow.hass = hass
        flow._pending_entry = DATA
        monkeypatch.setattr("bleak_retry_connector.establish_connection", mock_establish_connection)
        with _patch_gate("proxy", -45):
            report = await flow._probe_capabilities(
                ADDRESS,
                "auto",
                const.BED_TYPE_BEYOSA,
                None,
                migration_check=flow._migration_probe_check(),
            )
        assert report.connected is (result == "fresh")
        fresh.start_notify.assert_not_awaited()

    assert all(
        not call.kwargs["use_services_cache"] for call in mock_establish_connection.await_args_list
    )
    assert mock_establish_connection.await_count == (
        1 if result in {"host-only", "clear-failed"} else 2
    )
    assert cached.clear_cache.await_count == (0 if result == "host-only" else 1)
    cached.start_notify.assert_not_awaited()
    cached.write_gatt_char.assert_not_awaited()
    fresh.write_gatt_char.assert_not_awaited()


def controller_for(client):
    coordinator = SimpleNamespace(
        address=ADDRESS,
        name="Beyosa",
        client=client,
        connection_generation=1,
        cancel_command=asyncio.Event(),
        record_command_trace=Mock(),
        motor_count=4,
    )
    return BeyosaController(coordinator, DATA), coordinator


async def test_writes_require_successful_subscription_on_the_current_generation():
    client = receiver("g1")
    controller, coordinator = controller_for(client)
    await controller.async_discover_capabilities()
    assert [spec.key for spec in controller.motor_control_specs] == ["back", "legs"]
    assert not controller.supports_preset_hold
    assert not controller.supports_lights
    assert not controller.supports_massage
    assert not controller.supports_position_feedback
    with pytest.raises(BedNotConnectedError):
        await controller.move_back_up()
    client.start_notify.side_effect = BleakError("subscription rejected")
    with pytest.raises(BleakError):
        await controller.start_notify()
    with pytest.raises(BedNotConnectedError):
        await controller.preset_flat()
    client.start_notify.side_effect = None
    await controller.start_notify()
    coordinator.connection_generation += 1
    with pytest.raises(BedNotConnectedError):
        await controller.move_back_up()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("end", ["expire", "stop"])
async def test_leased_direction_refreshes_then_releases_without_late_motion(end):
    wire = await leased_hold("beyosa", BeyosaController.move_back_up, end_after_s=0.35, end=end)
    assert [(write.at_ms, write.data) for write in wire.held] == [
        (offset, BACK_UP) for offset in (0, 100, 200, 300)
    ]
    assert [(write.at_ms - wire.ended_ms, write.data) for write in wire.after[:2]] == [
        (50, RELEASE),
        (150, RELEASE),
    ]
    assert all(write.data == RELEASE for write in wire.after)


async def test_runtime_stop_settles_one_release_pair_and_does_not_reconnect(
    hass,
    mock_coordinator_connected,
    mock_establish_connection,
):
    client = receiver("g1")
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = client
    coordinator = AdjustableBedCoordinator(
        hass,
        entry_for(
            hass,
            {
                **DATA,
                const.CONF_CONNECTION_MODE: "always",
            },
        ),
    )
    try:
        assert await coordinator.async_connect()
        with virtual_clock() as clock:
            writes = []
            client.write_gatt_char.side_effect = lambda _char, data, **_: writes.append(
                (round(clock.elapsed * 1000), data)
            )
            hold = asyncio.create_task(
                _async_timed_move(
                    [(coordinator, "both")],
                    "back",
                    "up",
                    1000,
                    lease=HoldLease("test", 1, "up", 1.0),
                )
            )
            await asyncio.sleep(0.125)
            await coordinator.async_stop_motor(
                lambda controller: controller.move_legs_stop(),
                "motor:legs",
                stream_member=False,
            )
            await hold
            assert writes == [(0, BACK_UP), (100, BACK_UP), (175, RELEASE), (275, RELEASE)]
        await coordinator.async_disconnect()
        await coordinator.async_stop_command()
        mock_establish_connection.assert_awaited_once()
    finally:
        await coordinator.async_shutdown()


async def test_queued_refresh_cannot_cross_deadline_even_before_the_expiry_callback():
    client = receiver("g1")
    controller, coordinator = controller_for(client)
    await controller.async_discover_capabilities()
    await controller.start_notify()
    writes = []
    with virtual_clock() as clock:
        loop = asyncio.get_running_loop()
        context = CommandContext(
            scheduler_token=object(),
            cancel_event=coordinator.cancel_command,
            admitted_stop_epoch=0,
            intent_id="hold",
            kind=CommandKind.HOLD,
            group_id=None,
            resources=frozenset({"motor:back"}),
            lease=HoldLease("test", 1, "up", 0.125),
            hold_deadline=loop.time() + 0.125,
        )
        client.write_gatt_char.side_effect = lambda _char, data, **_: writes.append(
            (round(clock.elapsed * 1000), data)
        )
        token = _CURRENT_COMMAND_CONTEXT.set(context)
        try:
            move = asyncio.create_task(controller.move_back_up())
        finally:
            _CURRENT_COMMAND_CONTEXT.reset(token)
        await asyncio.sleep(0.050)
        async with controller._ble_lock:
            await asyncio.sleep(0.090)
        with pytest.raises(asyncio.CancelledError):
            await move

    assert writes == [(0, BACK_UP), (175, RELEASE), (275, RELEASE)]


@pytest.mark.parametrize(
    ("end", "reply_delay", "first_release_ms"),
    [("stop", 0.030, 175), ("expire", 0.030, 175), ("stop", 0.110, 210), ("retry", 0.030, 275)],
)
async def test_bluez_only_retries_in_progress_while_movement_is_admitted(
    end,
    reply_delay,
    first_release_ms,
):
    client = receiver("g1")
    write = client.services.get_characteristic(TRANSPORTS["g1"].write_uuid)
    assert write is not None
    write.obj = ("/org/bluez/hci0/dev_11_22_33_44_55_66/service0001/char0002", {})
    backend = client._backend = Mock(spec=BleakClientBlueZDBus, is_connected=True)

    async def bleak_write(characteristic, data, *, response):
        # The real Bleak retry loop is available on this mock wrapper as a fallback.
        await BleakClientBlueZDBus.write_gatt_char(backend, characteristic, data, response)

    client.write_gatt_char.side_effect = bleak_write
    controller, coordinator = controller_for(client)
    await controller.async_discover_capabilities()
    await controller.start_notify()

    attempts = []
    with virtual_clock() as clock:
        pending = False

        async def write_value(message):
            nonlocal pending
            assert not pending
            assert message.path == write.obj[0]
            assert message.member == "WriteValue"
            frame, options = message.body
            assert options["type"].value == "request"
            elapsed = round(clock.elapsed * 1000)
            attempts.append((elapsed, frame))
            if (elapsed, frame) == (100, BACK_UP):
                pending = True
                await asyncio.sleep(reply_delay)
                pending = False
                return Message(
                    message_type=MessageType.ERROR,
                    reply_serial=1,
                    error_name=BLUEZ_ERROR_IN_PROGRESS,
                )
            return Message(message_type=MessageType.METHOD_RETURN, reply_serial=1)

        backend._bus = SimpleNamespace(call=AsyncMock(side_effect=write_value))
        loop = asyncio.get_running_loop()
        context = CommandContext(
            scheduler_token=object(),
            cancel_event=coordinator.cancel_command,
            admitted_stop_epoch=0,
            intent_id="hold",
            kind=CommandKind.HOLD,
            group_id=None,
            resources=frozenset({"motor:back"}),
            lease=HoldLease("test", 1, "up", 1.0),
            hold_deadline=loop.time() + {"expire": 0.125, "retry": 0.225, "stop": 1.0}[end],
        )
        token = _CURRENT_COMMAND_CONTEXT.set(context)
        try:
            movement = asyncio.create_task(controller.move_back_up())
        finally:
            _CURRENT_COMMAND_CONTEXT.reset(token)
        if end == "stop":
            await asyncio.sleep(0.125)
            context.request_cancel(CommandOutcome.STOPPED)
            movement.cancel()
        # The expiry cases leave the timer callback undelivered to exercise
        # the synchronous lease deadline check at the retry boundary.
        with pytest.raises(asyncio.CancelledError):
            await movement

    assert attempts == [
        (0, BACK_UP),
        (100, BACK_UP),
        *([(140, BACK_UP)] if end == "retry" else []),
        (first_release_ms, RELEASE),
        (375 if end == "retry" else 275, RELEASE),
    ]
    client.write_gatt_char.assert_not_awaited()


async def test_delayed_dispatch_reanchors_refresh_without_extending_the_hold():
    client = receiver("g1")
    controller, _ = controller_for(client)
    await controller.async_discover_capabilities()
    await controller.start_notify()
    writes = []
    with virtual_clock() as clock:
        client.write_gatt_char.side_effect = lambda _char, data, **_: writes.append(
            (round(clock.elapsed * 1000), data)
        )
        movement = asyncio.create_task(controller.hold_control("back_up", 400))
        await asyncio.sleep(0.050)
        async with controller._ble_lock:
            await asyncio.sleep(0.140)
        await movement

    assert writes == [
        *((offset, BACK_UP) for offset in (0, 190, 290, 390)),
        (450, RELEASE),
        (550, RELEASE),
    ]


async def test_flat_cleanup_does_not_follow_replacement_handles():
    old = receiver("g1")
    new = receiver("g1")
    controller, coordinator = controller_for(old)
    await controller.async_discover_capabilities()
    await controller.start_notify()

    with virtual_clock():
        tap = asyncio.create_task(controller.preset_flat())
        await asyncio.sleep(0.100)
        old.is_connected = False
        controller.on_disconnect()
        coordinator.client = new
        coordinator.connection_generation += 1
        await controller.async_discover_capabilities()
        await controller.start_notify()
        with pytest.raises(BedNotConnectedError):
            await tap

    assert [call.args[1] for call in old.write_gatt_char.await_args_list] == [FLAT]
    new.write_gatt_char.assert_not_awaited()
