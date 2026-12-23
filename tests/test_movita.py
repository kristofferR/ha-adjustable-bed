"""Movita setup and motion through the coordinator."""

import asyncio

import pytest
from homeassistant.const import CONF_ADDRESS

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.keeson.movita import MovitaController
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.profiles import movita as profile_data
from custom_components.adjustable_bed.setup_questions import setup_profile
from tests.test_dynasty_base_a import entry, gatt, written

STOP = bytes.fromhex("e6 fe 16 00 00 00 00 00 05")
FRAMES = {
    "head": ("010000000004", "020000000003"),
    "feet": ("040000000001", "0800000000fd"),
    "back_legs": ("050000000000", "0a00000000fb"),
    "tilt": ("1000000000f5", "2000000000e5"),
    "lumbar": ("4000000000c5", "800000000085"),
}

@pytest.fixture(autouse=True)
def fast_clock_repeat(monkeypatch):
    monkeypatch.setattr(profile_data, "CLOCK_REPEAT_S", 0)


async def ready(target, client):
    assert await target.async_connect()
    client.write_gatt_char.reset_mock()


async def connect(hass, client, layout, *, writable=True, address=None):
    profile = setup_profile(const.BED_TYPE_MOVITA)
    assert profile is not None
    choices = profile.questions[0].choices
    assert callable(choices)
    assert choices({}) == {"2": "2 motors", "3": "3 motors", "4": "4 motors"}
    settings = {const.CONF_PROTOCOL_VARIANT: layout}
    config = entry(hass)
    hass.config_entries.async_update_entry(
        config,
        data={
            **config.data,
            const.CONF_BED_TYPE: const.BED_TYPE_MOVITA,
            **settings,
            **profile.settled(settings),
        },
    )
    if address is not None:
        hass.config_entries.async_update_entry(
            config, unique_id=address, data={**config.data, CONF_ADDRESS: address}
        )
    client.services = gatt("p1")
    char = client.services[0].characteristics[0]
    if writable:
        char.properties = ["write-without-response"]
    target = AdjustableBedCoordinator(hass, config)
    return target, char


@pytest.mark.parametrize(
    ("layout", "axes"),
    [
        ("2", {"head", "feet", "back_legs"}),
        ("3", {"head", "feet", "back_legs", "tilt"}),
        ("4", set(FRAMES)),
    ],
)
async def test_motion(hass, mock_coordinator_connected, mock_bleak_client, layout, axes):
    client = mock_bleak_client
    target, char = await connect(hass, client, layout)
    await ready(target, client)
    controller = target.controller
    assert isinstance(controller, MovitaController)
    specs = {spec.key: spec for spec in controller.motor_control_specs}
    assert specs.keys() == axes
    assert controller.supports_preset_flat
    assert controller.supports_preset_zero_g
    assert controller.supports_memory_presets is (layout == "4")
    assert controller.execution.hold_for("head_up") == "stream"
    assert (controller.execution.hold_for("tilt_up") == "stream") is (layout != "2")
    assert ("tilt_up" in controller.held_control_options) is (layout != "2")
    assert ("memory_1" in controller.held_control_options) is (layout == "4")
    assert ("lumbar_up" in controller.held_control_options) is (layout == "4")
    client.start_notify.assert_awaited_once()
    assert client.start_notify.await_args.args[0] is client.services[1].characteristics[0]
    assert not written(client)

    for key, spec in specs.items():
        for run, vector in zip((spec.open_fn, spec.close_fn), FRAMES[key], strict=True):
            client.write_gatt_char.reset_mock()
            await target.async_execute_controller_command(run)
            assert written(client) == [bytes.fromhex("e6fe16" + vector), STOP]
            assert all(
                call.args[0] is char and call.kwargs == {"response": False}
                for call in client.write_gatt_char.call_args_list
            )


async def test_rejects_response_only_write(hass, mock_coordinator_connected, mock_bleak_client):
    client = mock_bleak_client
    target, _ = await connect(hass, client, "2", writable=False)
    assert not await target.async_connect()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("explicit_stop", [False, True])
async def test_cancelled_movement_releases_once(
    hass, mock_coordinator_connected, mock_bleak_client, explicit_stop
):
    client = mock_bleak_client
    target, _ = await connect(hass, client, "2")
    await ready(target, client)
    entered = asyncio.Event()
    finish = asyncio.Event()

    async def write(_char, frame, *, response):
        if bytes(frame) != STOP:
            entered.set()
            await finish.wait()

    client.write_gatt_char.side_effect = write
    movement = asyncio.create_task(
        target.async_execute_controller_command(lambda ctrl: ctrl.move_head_up())
    )
    await entered.wait()
    stop = target.admit_stop_command() if explicit_stop else None
    if stop is None:
        movement.cancel()
    finish.set()
    if stop is not None:
        await movement
        await stop
    else:
        with pytest.raises(asyncio.CancelledError):
            await movement
    assert written(client) == [bytes.fromhex("e6fe16010000000004"), STOP]


async def test_manual_setup_requires_layout(hass, enable_custom_integrations):
    from unittest.mock import AsyncMock

    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
    from custom_components.adjustable_bed.detection import BED_TYPE_DISPLAY_NAMES
    from custom_components.adjustable_bed.profile_id import resolve_profile_id
    from tests.form_helpers import finish_new_bed
    from tests.test_dynasty_base_a import ADDRESS

    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._app_after_device = "manual_entry"
    flow._finish_with_verify = AsyncMock(return_value={"type": "create_entry"})
    await flow.async_step_select_app()
    await flow.async_step_select_app({const.CONF_BED_TYPE: BED_TYPE_DISPLAY_NAMES["movita"]})
    result = await flow.async_step_manual_entry({"address": ADDRESS})
    assert result["step_id"] == "profile_questions"
    result = await flow.async_step_profile_questions({const.CONF_PROTOCOL_VARIANT: "3"})
    final = await finish_new_bed(flow, result)
    assert flow._finish_with_verify.await_count, final
    saved = flow._finish_with_verify.await_args.args[0]
    assert saved[const.CONF_MOTOR_COUNT] == 3
    assert resolve_profile_id(saved) == "movita:3"


async def test_cleanup_cannot_write_on_rebound_link(
    hass, mock_coordinator_connected, mock_bleak_client
):
    client = mock_bleak_client
    target, _ = await connect(hass, client, "2")
    await ready(target, client)
    controller = target.controller
    assert isinstance(controller, MovitaController)

    async def rebind(_char, _frame, *, response):
        client.services = gatt("p1")
        client.services[0].characteristics[0].properties = ["write-without-response"]
        await controller.async_discover_capabilities()

    client.write_gatt_char.side_effect = rebind

    with pytest.raises(ConnectionError, match="Movita BLE session changed"):
        await target.async_execute_controller_command(lambda ctrl: ctrl.move_head_up())
    assert written(client) == [bytes.fromhex("e6fe16010000000004")]


@pytest.mark.parametrize("stall_on_stop", [False, True])
async def test_write_timeout_is_bounded(
    hass, mock_coordinator_connected, mock_bleak_client, monkeypatch, stall_on_stop
):
    from custom_components.adjustable_bed.beds.keeson import movita
    from custom_components.adjustable_bed.errors import BedCommandTimedOutError

    target, _ = await connect(hass, mock_bleak_client, "2")
    await ready(target, mock_bleak_client)
    monkeypatch.setattr(movita, "WRITE_TIMEOUT", 0.01)

    async def write(_char, frame, *, response):
        if (frame == STOP) == stall_on_stop:
            await asyncio.Event().wait()

    mock_bleak_client.write_gatt_char.side_effect = write
    with pytest.raises(BedCommandTimedOutError):
        async with asyncio.timeout(1):
            if stall_on_stop:
                await target.async_stop_command()
            else:
                await target.async_execute_controller_command(lambda ctrl: ctrl.move_head_up())
    assert written(mock_bleak_client) == (
        [STOP] if stall_on_stop else [bytes.fromhex("e6fe16010000000004"), STOP]
    )


@pytest.mark.parametrize("route", ["standalone", "sequential", "cover"])
async def test_public_stop_reports_failed_movement_release(
    hass, mock_coordinator_connected, mock_bleak_client, monkeypatch, route
):
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed.beds.keeson import movita
    from custom_components.adjustable_bed.cover import _cover_entities_for
    from custom_components.adjustable_bed.errors import (
        BedCommandTimedOutError,
        BedNotConnectedError,
    )
    from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
    from custom_components.adjustable_bed.paired_topology import PairedSideError
    from custom_components.adjustable_bed.services import async_register_services
    from tests.test_langjue import register_bed_device
    from tests.test_paired_stop_preemption import _proxy

    sequential = route != "standalone"
    if route == "cover":
        monkeypatch.setattr(movita, "WRITE_TIMEOUT", 0.05)

    target, old_char = await connect(hass, mock_bleak_client, "2")
    await ready(target, mock_bleak_client)
    controller = target.controller
    assert isinstance(controller, MovitaController)
    pair = None
    if sequential:
        right, _ = await connect(hass, mock_bleak_client, "2", address="AA:BB:CC:DD:16:31")
        pair_entry = MockConfigEntry(domain=const.DOMAIN, data={const.CONF_PAIR_ID: "movita-test"})
        pair_entry.add_to_hass(hass)
        pair = PairedBedCoordinator(
            hass, pair_entry, {const.SIDE_LEFT: target, const.SIDE_RIGHT: right},
            connection_mode=const.PAIR_CONNECTION_MODE_SEQUENTIAL,
        )

    await async_register_services(hass)
    if pair is not None:
        device_id = register_bed_device(hass, pair, "movita-test")
        service_data = {"device_id": device_id, "side": const.SIDE_LEFT}
    else:
        device_id = register_bed_device(hass, target, target.address)
        service_data = {"device_id": device_id}
    entered = asyncio.Event()
    releasing = asyncio.Event()
    cover = None
    if route == "cover":
        assert pair is not None
        cover = next(
            cover for cover in _cover_entities_for(hass, _proxy(pair, const.SIDE_LEFT))
            if cover.entity_description.key == "head"
        )
        monkeypatch.setattr(cover, "async_write_ha_state", lambda: None)

    async def write(char, frame, *, response):
        assert char is old_char
        if frame == STOP:
            releasing.set()
            await asyncio.Event().wait()
        if route == "cover":
            entered.set()
            await target.cancel_command.wait()
            return
        entered.set()
        await target.cancel_command.wait()
        mock_bleak_client.services = gatt("p1")
        mock_bleak_client.services[0].characteristics[0].properties = ["write-without-response"]
        await controller.async_discover_capabilities()

    mock_bleak_client.write_gatt_char.side_effect = write

    async def move():
        await target.async_execute_controller_command(lambda ctrl: ctrl.move_head_up())

    async def stop():
        await hass.services.async_call(const.DOMAIN, "stop_all", service_data, blocking=True)

    async with asyncio.timeout(2):
        movement = asyncio.create_task(
            pair.async_execute_controller_command(lambda ctrl: ctrl.move_head_up(), side=const.SIDE_LEFT)
            if pair is not None else move()
        )
        await entered.wait()
        if cover is not None:
            stop_task = asyncio.create_task(cover.async_stop_cover())
            await releasing.wait()
            assert not stop_task.done()
            with pytest.raises(PairedSideError) as error:
                await stop_task
            assert isinstance(error.value.side_errors[const.SIDE_LEFT], BedCommandTimedOutError)
        elif sequential:
            with pytest.raises(PairedSideError) as error:
                await stop()
            assert isinstance(error.value.side_errors[const.SIDE_LEFT], BedNotConnectedError)
        else:
            with pytest.raises(BedNotConnectedError):
                await stop()
        await asyncio.gather(movement, return_exceptions=True)
    assert written(mock_bleak_client) == [
        bytes.fromhex("e6fe16010000000004"), *([STOP] if route == "cover" else [])
    ]


@pytest.mark.parametrize("sequential", [False, True])
async def test_public_idle_stop_is_bound_to_admitted_session(
    hass, mock_coordinator_connected, mock_bleak_client, monkeypatch, sequential
):
    from pytest_homeassistant.common import MockConfigEntry

    from custom_components.adjustable_bed.errors import BedNotConnectedError
    from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
    from custom_components.adjustable_bed.paired_topology import PairedSideError
    from custom_components.adjustable_bed.services import async_register_services
    from tests.test_langjue import register_bed_device

    target, _ = await connect(hass, mock_bleak_client, "2")
    await ready(target, mock_bleak_client)
    controller = target.controller
    assert isinstance(controller, MovitaController)
    fence = target._async_fence_refresh_stop

    async def rebind_before_write(stop):
        controller.on_disconnect()
        mock_bleak_client.services = gatt("p1")
        mock_bleak_client.services[0].characteristics[0].properties = ["write-without-response"]
        await controller.async_discover_capabilities()
        await fence(stop)

    monkeypatch.setattr(target, "_async_fence_refresh_stop", rebind_before_write)
    if sequential:
        right, _ = await connect(hass, mock_bleak_client, "2", address="AA:BB:CC:DD:16:31")
        pair_entry = MockConfigEntry(domain=const.DOMAIN, data={const.CONF_PAIR_ID: "movita-test"})
        pair_entry.add_to_hass(hass)
        pair = PairedBedCoordinator(
            hass, pair_entry, {const.SIDE_LEFT: target, const.SIDE_RIGHT: right},
            connection_mode=const.PAIR_CONNECTION_MODE_SEQUENTIAL,
        )
        device_id = register_bed_device(hass, pair, "movita-test")
        service_data = {"device_id": device_id, "side": const.SIDE_LEFT}
    else:
        service_data = {"device_id": register_bed_device(hass, target, target.address)}

    await async_register_services(hass)
    with pytest.raises(PairedSideError if sequential else BedNotConnectedError) as error:
        await hass.services.async_call(const.DOMAIN, "stop_all", service_data, blocking=True)
    if sequential:
        assert isinstance(error.value.side_errors[const.SIDE_LEFT], BedNotConnectedError)
    mock_bleak_client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    "role",
    ["exact", "indicate", "response-only", "wrong-write-service", "wrong-notify-service", "read-only", "disconnected"],
)
async def test_setup_and_reconfigure_use_exact_roles(hass, mock_bleak_client, monkeypatch, role):
    from unittest.mock import AsyncMock

    from bleak.exc import BleakError

    from custom_components.adjustable_bed import config_flow
    from tests.test_config_flow import _fresh_gate

    services = gatt("p1")
    services[0].characteristics[0].properties = (
        ["write"] if role == "response-only" else ["write-without-response"]
    )
    if role == "wrong-write-service":
        services[0].uuid = services[1].uuid
    if role == "wrong-notify-service":
        services[1].uuid = services[0].uuid
    if role in ("read-only", "indicate"):
        services[1].characteristics[0].properties = [role if role == "indicate" else "read"]
    mock_bleak_client.services = services
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    freshness, device = _fresh_gate("hci0", -55)
    monkeypatch.setattr(config_flow, "async_gate_connection", lambda *a, **kw: (freshness, device))
    establish = AsyncMock(return_value=mock_bleak_client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", establish)

    async def discover_services(*_):
        if role == "disconnected":
            mock_bleak_client.is_connected = False

    monkeypatch.setattr(config_flow, "discover_services", discover_services)
    report = await flow._probe_capabilities(device.address, "auto", const.BED_TYPE_MOVITA, "2")
    assert establish.await_args.kwargs["use_services_cache"] is False
    assert report.movita_transport_valid is (
        None if role == "disconnected" else role in ("exact", "indicate")
    )
    if role == "disconnected":
        assert not report.connected
    else:
        mock_bleak_client.is_connected = True

    data = {const.CONF_BED_TYPE: const.BED_TYPE_MOVITA}
    if role in ("exact", "indicate"):
        flow._migration_endpoint_check(mock_bleak_client, data)
    else:
        with pytest.raises(BleakError, match="FFE5/FFE9|FFE0/FFE4|disconnected"):
            flow._migration_endpoint_check(mock_bleak_client, data)
    mock_bleak_client.write_gatt_char.assert_not_awaited()


async def test_movita_setup_requires_positive_roles_even_after_an_unreachable_retry(hass, monkeypatch):
    from unittest.mock import AsyncMock

    from custom_components.adjustable_bed.bluetooth_freshness import FreshnessStatus
    from custom_components.adjustable_bed.config_flow import (
        AdjustableBedConfigFlow,
        CapabilityReport,
    )
    from custom_components.adjustable_bed.setup_operation import OperationOutcome, OperationResult

    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    data = {CONF_ADDRESS: "AA:BB:CC:DD:EE:01", const.CONF_BED_TYPE: const.BED_TYPE_MOVITA}
    create = AsyncMock(return_value={"type": "create_entry"})
    monkeypatch.setattr(flow, "_verification_possible", lambda: False)
    monkeypatch.setattr(flow, "_async_create_selected_app_entry", create)
    with monkeypatch.context() as setup:
        probe = AsyncMock()
        setup.setattr(flow, "async_step_setup_progress", probe)
        await flow._finish_with_verify(data, "Movita")
        probe.assert_awaited_once()
    flow.async_begin_operation()

    for report in (
        CapabilityReport(device_found=True, connected=True, movita_transport_valid=False),
        CapabilityReport(device_found=True, connected=False, movita_transport_valid=True),
        CapabilityReport(freshness=FreshnessStatus.MISSING),
    ):
        flow.operation.result = OperationResult(
            outcome=OperationOutcome.CONNECTION_FAILED, payload=report
        )
        form = await flow.async_step_verify_connection()
        assert form["step_id"] == "retry_movita_receiver"
        result = await flow.async_step_retry_movita_receiver({"action": "finish"})
        assert result["type"] == "form"
    create.assert_not_awaited()

    flow.operation.result = OperationResult(
        outcome=OperationOutcome.SUCCESS,
        payload=CapabilityReport(
            device_found=True, connected=True, writable_count=1, movita_transport_valid=True
        ),
    )
    assert (await flow.async_step_verify_connection())["step_id"] == "verify_connection"
    assert (await flow.async_step_verify_connection({}))["type"] == "create_entry"


@pytest.mark.parametrize("registered", [True, False], ids=["registered", "unregistered"])
@pytest.mark.parametrize(
    "fresh_result", ["admitted", "missing_roles", "rerouted", "clear_failed", "host_only"],
)
async def test_movita_proxy_validation_reconnects_before_reading_roles(
    hass, monkeypatch, fresh_result, registered
):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from aioesphomeapi.model import BluetoothProxyFeature
    from bleak_esphome.backend.client import ESPHomeClient

    from custom_components.adjustable_bed import config_flow
    from custom_components.adjustable_bed.bluetooth_transport import ConnectionPath, TransportClass
    from tests.test_config_flow import _fresh_gate

    path = ConnectionPath(
        "proxy", TransportClass.PROXY, source_domain="esphome" if registered else None,
    )

    def client_with_services(services, source="proxy"):
        backend = Mock(spec=ESPHomeClient)
        backend._feature_flags = (
            0 if fresh_result == "host_only" else BluetoothProxyFeature.CACHE_CLEARING
        )
        client = SimpleNamespace(
            is_connected=True,
            services=services,
            _connected_scanner=SimpleNamespace(source=source),
            _backend=backend,
            clear_cache=AsyncMock(return_value=fresh_result != "clear_failed"),
        )

        async def disconnect():
            client.is_connected = False

        client.disconnect = AsyncMock(side_effect=disconnect)
        return client

    roles = gatt("p1")
    roles[0].characteristics[0].properties = ["write-without-response"]
    cached = client_with_services(roles)
    fresh_roles = gatt("p1")
    fresh_roles[0].characteristics[0].properties = [
        "read" if fresh_result == "missing_roles" else "write-without-response"
    ]
    fresh = client_with_services(
        fresh_roles,
        source="other_proxy" if fresh_result == "rerouted" else "proxy",
    )
    establish = AsyncMock(side_effect=[cached, fresh])
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    freshness, device = _fresh_gate("proxy", -55)
    monkeypatch.setattr(config_flow, "async_gate_connection", lambda *a, **kw: (freshness, device))
    monkeypatch.setattr(config_flow, "async_path_for_source", lambda *a, **kw: path)
    monkeypatch.setattr(config_flow, "discover_services", AsyncMock())
    monkeypatch.setattr("bleak_retry_connector.establish_connection", establish)

    report = await flow._probe_capabilities(device.address, "auto", const.BED_TYPE_MOVITA, "2")
    assert cached.clear_cache.await_count == (0 if fresh_result == "host_only" else 1)
    cached.disconnect.assert_awaited_once()
    assert establish.await_count == (1 if fresh_result in ("clear_failed", "host_only") else 2)
    assert all(not call.kwargs["use_services_cache"] for call in establish.await_args_list)
    assert report.movita_transport_valid is {
        "admitted": True, "missing_roles": False, "rerouted": None, "clear_failed": None,
        "host_only": None,
    }[fresh_result]


async def test_public_timed_move_is_rejected_before_writing(
    hass, mock_coordinator_connected, mock_bleak_client
):
    from homeassistant.exceptions import ServiceValidationError

    from custom_components.adjustable_bed.services import async_register_services
    from tests.test_langjue import register_bed_device

    target, _ = await connect(hass, mock_bleak_client, "2")
    await ready(target, mock_bleak_client)
    device_id = register_bed_device(hass, target, target.address)
    await async_register_services(hass)
    with pytest.raises(ServiceValidationError, match="timed movement"):
        await hass.services.async_call(
            const.DOMAIN,
            "timed_move",
            {"device_id": device_id, "motor": "head", "direction": "up", "duration_ms": 100},
            blocking=True,
        )
    mock_bleak_client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("release", ["success", "predispatch_loss", "timeout", "timeout_after_rebind"])
async def test_paired_abort_reuses_movement_release(
    hass, mock_coordinator_connected, mock_bleak_client, monkeypatch, release
):
    from custom_components.adjustable_bed.beds.keeson import movita
    from custom_components.adjustable_bed.errors import (
        BedCommandTimedOutError,
        BedNotConnectedError,
    )
    from custom_components.adjustable_bed.paired_topology import PairedSideError
    from tests.test_langjue import make_pair

    left, left_char = await connect(hass, mock_bleak_client, "2")
    await ready(left, mock_bleak_client)
    right, _ = await connect(hass, mock_bleak_client, "2", address="AA:BB:CC:DD:16:31")
    await ready(right, mock_bleak_client)
    left_controller = left.controller
    assert isinstance(left_controller, MovitaController)
    pair, _ = make_pair(hass, left, right)
    released = asyncio.Event()
    monkeypatch.setattr(movita, "WRITE_TIMEOUT", 0.01)

    async def write(char, frame, *, response):
        assert char is left_char
        if frame == STOP:
            released.set()
            if release == "timeout_after_rebind":
                await left_controller.async_discover_capabilities()
            if release.startswith("timeout"):
                await asyncio.Event().wait()
        elif release == "predispatch_loss":
            await left_controller.async_discover_capabilities()
            released.set()

    async def move(controller):
        if controller is left_controller:
            await controller.move_head_up()
        else:
            await released.wait()
            raise ValueError("peer failed")

    mock_bleak_client.write_gatt_char.side_effect = write
    async with asyncio.timeout(2):
        with pytest.raises(PairedSideError) as error:
            await pair.async_execute_controller_command(move)
    if release == "predispatch_loss":
        assert isinstance(error.value.side_errors["left (stop)"], BedNotConnectedError)
    elif release.startswith("timeout"):
        assert isinstance(error.value.side_errors["left (stop)"], BedCommandTimedOutError)
    assert written(mock_bleak_client) == (
        [bytes.fromhex("e6fe16010000000004")]
        if release == "predispatch_loss" else [bytes.fromhex("e6fe16010000000004"), STOP]
    )


async def test_startup_subscribes_then_calibrates_clock(
    hass, mock_coordinator_connected, mock_bleak_client, monkeypatch
):
    from datetime import datetime

    from homeassistant.util import dt as dt_util

    from tests.test_movita_vectors import WIRE

    client = mock_bleak_client
    target, char = await connect(hass, client, "2")
    now = datetime(2026, 12, 1, 7, 8, 9)
    monkeypatch.setattr(dt_util, "now", lambda: now)

    async def write(writer, frame, *, response):
        nonlocal now
        client.start_notify.assert_awaited_once()
        assert writer is char and not response
        now = now.replace(second=10)

    client.write_gatt_char.side_effect = write
    assert await target.async_connect()
    assert written(client) == [bytes.fromhex(WIRE["W41"])] * 2
    client.pair.assert_not_awaited()


async def test_notify_retry_uses_same_characteristic(
    hass, mock_coordinator_connected, mock_bleak_client, monkeypatch
):
    from bleak.exc import BleakError

    client = mock_bleak_client
    target, _ = await connect(hass, client, "2")
    monkeypatch.setattr(profile_data, "NOTIFY_RETRY_S", 0)
    client.start_notify.side_effect = [BleakError("Subscription rejected"), None]
    assert await target.async_connect()
    receiver = client.services[1].characteristics[0]
    first, second = client.start_notify.await_args_list
    assert first.args[0] is second.args[0] is receiver
    assert first.args[1] is second.args[1]


@pytest.mark.parametrize("name", ["SmArTbEd 001", "OkIn 001"])
def test_shared_name_offers_movita_as_a_choice(name):
    from custom_components.adjustable_bed.detection import detect_new_bed
    from tests.test_detection import _make_service_info

    detected = detect_new_bed(_make_service_info(name))
    assert const.BED_TYPE_MOVITA in {detected.bed_type, *(detected.ambiguous_types or ())}
    assert detected.confidence < 0.7


def test_movita_candidate_uses_bluetooth_names_and_shared_ffe5():
    from custom_components.adjustable_bed.detection import detect_new_bed
    from tests.test_detection import _make_service_info

    info = _make_service_info("Bedroom bed")
    info.device.name = "SMARTBED 001"
    result = detect_new_bed(info)
    assert const.BED_TYPE_MOVITA in {result.bed_type, *(result.ambiguous_types or ())}

    info = _make_service_info("OkIn 001", service_uuids=[const.KEESON_BASE_SERVICE_UUID])
    result = detect_new_bed(info)
    assert (result.bed_type, result.variant) == (const.BED_TYPE_KEESON, const.KEESON_VARIANT_OKIN)
    assert const.BED_TYPE_MOVITA in result.ambiguous_types
    assert result.confidence < 0.7


@pytest.mark.parametrize("with_ffe5", [False, True])
async def test_movita_packet_name_reaches_bluetooth_setup(
    hass, enable_custom_integrations, mock_bluetooth_service_info, with_ffe5
):
    from homeassistant.config_entries import SOURCE_BLUETOOTH

    from tests.form_helpers import select_options
    from tests.test_bluetooth_matchers import _gate

    info = mock_bluetooth_service_info
    info.name = info.device.name = info.address if with_ffe5 else "Bedroom bed"
    info.service_uuids = [const.KEESON_BASE_SERVICE_UUID] if with_ffe5 else []
    packet_name = b"OKIN 001" if with_ffe5 else b"SMARTBED 001"
    info.raw = bytes((len(packet_name) + 1, 0x09)) + packet_name
    # HA matches its normalized scan record before it starts the integration flow.
    assert const.DOMAIN in _gate().match_domains(info)
    result = await hass.config_entries.flow.async_init(
        const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info
    )
    assert result["type"] == "form"
    assert result["step_id"] == "bluetooth_disambiguate"
    choices = select_options(result, "bed_type_choice")
    assert const.BED_TYPE_MOVITA in choices
    if with_ffe5:
        # The Keeson question then offers its OKIN 13 or 15 series route.
        assert const.BED_TYPE_KEESON in choices
    hass.config_entries.flow.async_abort(result["flow_id"])


def test_movita_setup_hint_is_not_a_repair_choice():
    from custom_components.adjustable_bed.profile_recommendations import recommend_profile
    from tests.test_profile_recommendations import advertisement

    result = recommend_profile(
        {const.CONF_BED_TYPE: const.BED_TYPE_KEESON},
        advertisement("OKIN-ABC123", [const.LEGGETT_OKIN_SERVICE_UUID]),
        {},
    )
    assert result is None or const.BED_TYPE_MOVITA not in result.choices
    shared_ffe = recommend_profile(
        {const.CONF_BED_TYPE: const.BED_TYPE_KEESON},
        advertisement("OKIN-ABC123", [const.KEESON_BASE_SERVICE_UUID]),
        {},
    )
    assert shared_ffe is not None
    assert shared_ffe.choices == ("keeson:okin",)


async def test_held_refresh_stops_on_original_connection(
    hass, mock_coordinator_connected, mock_bleak_client, monkeypatch
):
    client = mock_bleak_client
    target, char = await connect(hass, client, "3")
    await ready(target, client)
    monkeypatch.setattr(profile_data, "REFRESH_MS", 2)
    repeated = asyncio.Event()
    tilt_up = bytes.fromhex("e6fe161000000000f5")

    async def write(writer, frame, *, response):
        assert writer is char and not response
        if written(client).count(tilt_up) == 2:
            repeated.set()

    client.write_gatt_char.side_effect = write
    async with asyncio.timeout(2):
        hold = asyncio.create_task(target.async_execute_controller_command(
            lambda ctrl: ctrl.hold_control("tilt_up", 30_000)
        ))
        await repeated.wait()
        await target.async_stop_command()
        await hold
    assert written(client)[:-1] == [tilt_up] * (len(written(client)) - 1)
    assert written(client)[-1] == STOP


async def test_reset_requires_confirmation_and_releases(
    hass, mock_coordinator_connected, mock_bleak_client, monkeypatch
):
    from homeassistant.exceptions import ServiceValidationError

    from custom_components.adjustable_bed.button import ControllerActionButton
    from tests.test_movita_vectors import WIRE

    target, _ = await connect(hass, mock_bleak_client, "2")
    await ready(target, mock_bleak_client)
    monkeypatch.setattr(profile_data, "SAVE_HOLD_MS", 0)
    spec = next(spec for spec in target.controller.controller_button_specs
                if spec.key == "movita_reset_presets")
    assert spec.hold is None
    button = ControllerActionButton(target, spec)
    button.hass = hass
    with pytest.raises(ServiceValidationError, match="Confirm"):
        await button.async_press()
    assert not written(mock_bleak_client)
    await button.async_press_confirmed(True)
    assert written(mock_bleak_client) == [bytes.fromhex(WIRE["W14"]), STOP]


@pytest.mark.parametrize("enable", [True, False])
async def test_shared_alarm_action_checks_post_write_reply(
    hass, mock_coordinator_connected, mock_bleak_client, monkeypatch, enable
):
    from custom_components.adjustable_bed.beds.keeson.movita import ALARM_ENABLED, ALARM_TIME
    from custom_components.adjustable_bed.services import async_register_services
    from tests.test_langjue import register_bed_device
    from tests.test_movita_vectors import WIRE

    client = mock_bleak_client
    target, _ = await connect(hass, client, "2")
    await ready(target, client)
    device_id = register_bed_device(hass, target, target.address)
    await async_register_services(hass)
    monkeypatch.setattr(profile_data, "ALARM_SETTLE_S", 0)
    monkeypatch.setattr(profile_data, "ALARM_REPLY_S", 0.01)
    frame = bytes.fromhex(WIRE["W33"] if enable else WIRE["W34"])
    query = bytes.fromhex(WIRE["W32"])
    sender, notify = client.start_notify.await_args.args

    async def write(_writer, payload, *, response):
        if payload == frame:
            # Matching readback before the query is not its reply.
            notify(sender, bytearray(frame[:7]))
        if payload == query and written(client).count(query) == 1:
            notify(sender, bytearray.fromhex("edfe16000000000006000000000032"))
            notify(sender, bytearray.fromhex("ed8003061e040d"))
        if payload == query and written(client).count(query) == 2:
            answer = b"\xa5\x0c\x0e" + frame[3:7] if enable else bytes.fromhex("ed8003ffff0000")
            notify(sender, bytearray(answer))

    client.write_gatt_char.side_effect = write
    fields = {
        "time": "06:30",
        "wake_action": "zero_g",
        "weekdays": ["monday", "tuesday", "wednesday", "thursday", "friday"],
    } if enable else {"time": "22:05", "wake_action": "anti_snore"}
    await hass.services.async_call(
        const.DOMAIN, "set_alarm", {"device_id": device_id, "enabled": enable, **fields},
        blocking=True,
    )
    assert written(client) == [frame, query, query]
    assert target.controller_state.get(ALARM_ENABLED) is enable
    assert target.controller_state.get(ALARM_TIME) == ("06:30" if enable else None)


async def test_massaging_controls_and_fragmented_feedback(
    hass, mock_coordinator_connected, mock_bleak_client, monkeypatch
):
    from custom_components.adjustable_bed.beds.keeson.movita import MASSAGE_LEVEL, MASSAGE_MODE
    from custom_components.adjustable_bed.state_keys import MASSAGE_ACTIVE, MASSAGE_TIMER_MINUTES
    from tests.test_movita_vectors import WIRE

    client = mock_bleak_client
    target, _ = await connect(hass, client, "2")
    await ready(target, client)
    assert isinstance(target.controller, MovitaController)
    assert len(target.controller.controller_select_specs) == 1
    monkeypatch.setattr(profile_data, "REFRESH_MS", 0)

    async def massage(ctrl):
        await ctrl.massage_toggle()
        await ctrl.set_massage_intensity("all", 3)
        await ctrl.set_massage_timer(20)
        await ctrl.controller_select_specs[0].select_fn(ctrl, "4")
        await ctrl.refresh_massage()

    await target.async_execute_controller_command(massage)
    assert written(client) == [bytes.fromhex(WIRE[key])
                               for key in ("W20", "W26", "W22", "W30", "W31", "W31", "W31")]
    sender, notify = client.start_notify.await_args.args
    frame = bytes.fromhex("f4fe16000000000000000000030061ea00000000000200")
    notify(sender, bytearray(frame[:20]))
    notify(sender, bytearray(frame[20:]))
    assert target.controller_state.get(MASSAGE_ACTIVE) is True
    assert target.controller_state.get(MASSAGE_TIMER_MINUTES) == 20
    assert target.controller_state.get(MASSAGE_LEVEL) == 2
    assert target.controller_state.get(MASSAGE_MODE) == "2"
    # What the CB24 report says is not known, so it must not read as massage off.
    notify(sender, bytearray.fromhex("a50b0e000258000202"))
    assert target.controller_state.get(MASSAGE_ACTIVE) is True
    assert target.controller_state.get(MASSAGE_TIMER_MINUTES) == 20

    async def report_during_write(_writer, _frame, **_kwargs):
        notify(sender, bytearray(frame[:20]))
        notify(sender, bytearray(frame[20:]))

    client.write_gatt_char.side_effect = report_during_write
    await target.async_execute_controller_command(lambda ctrl: ctrl.set_massage_intensity("all", 3))
    assert target.controller_state.get(MASSAGE_LEVEL) == 2

    await target.controller.stop_notify()
    await target.controller.start_notify()
    notify(sender, bytearray.fromhex("a50b0e"))
    assert target.controller_state.get(MASSAGE_ACTIVE) is True
