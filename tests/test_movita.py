"""Movita setup and motion through the coordinator."""

import asyncio

import pytest
from homeassistant.const import CONF_ADDRESS

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.keeson.movita import MovitaController
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.setup_questions import setup_profile
from tests.test_dynasty_base_a import entry, gatt, written

STOP = bytes.fromhex("e6 fe 16 00 00 00 00 00 05")
FRAMES = {
    "head": ("010000000004", "020000000003"),
    "feet": ("040000000001", "0800000000fd"),
    "tilt": ("1000000000f5", "2000000000e5"),
    "lumbar": ("4000000000c5", "800000000085"),
}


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
        ("2", {"head", "feet"}),
        ("3", {"head", "feet", "tilt"}),
        ("4", set(FRAMES)),
    ],
)
async def test_motion(hass, mock_coordinator_connected, mock_bleak_client, layout, axes):
    client = mock_bleak_client
    target, char = await connect(hass, client, layout)
    assert await target.async_connect()
    controller = target.controller
    assert isinstance(controller, MovitaController)
    specs = {spec.key: spec for spec in controller.motor_control_specs}
    assert specs.keys() == axes
    assert not controller.supports_preset_flat
    assert not controller.supports_preset_zero_g
    assert not controller.supports_memory_presets
    assert not controller.execution.declared
    assert not controller.held_control_options
    client.start_notify.assert_not_awaited()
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
    assert await target.async_connect()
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
    assert await target.async_connect()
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
    assert await target.async_connect()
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
    assert await target.async_connect()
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
    assert await target.async_connect()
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


@pytest.mark.parametrize("role", ["exact", "response-only", "wrong-service"])
async def test_setup_and_reconfigure_use_exact_write_role(hass, mock_bleak_client, monkeypatch, role):
    from unittest.mock import AsyncMock

    from bleak.exc import BleakError

    from custom_components.adjustable_bed import config_flow
    from tests.test_config_flow import _fresh_gate

    services = gatt("p1")
    services[0].characteristics[0].properties = (
        ["write"] if role == "response-only" else ["write-without-response"]
    )
    if role == "wrong-service":
        services[0].uuid = services[1].uuid
    mock_bleak_client.services = services
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    freshness, device = _fresh_gate("hci0", -55)
    monkeypatch.setattr(config_flow, "async_gate_connection", lambda *a, **kw: (freshness, device))
    monkeypatch.setattr(
        "bleak_retry_connector.establish_connection", AsyncMock(return_value=mock_bleak_client)
    )
    monkeypatch.setattr(config_flow, "discover_services", AsyncMock())
    report = await flow._probe_capabilities(device.address, "auto", const.BED_TYPE_MOVITA, "2")
    assert report.movita_transport_valid is (role == "exact")

    data = {const.CONF_BED_TYPE: const.BED_TYPE_MOVITA}
    if role == "exact":
        flow._migration_endpoint_check(mock_bleak_client, data)
    else:
        with pytest.raises(BleakError, match="FFE5/FFE9"):
            flow._migration_endpoint_check(mock_bleak_client, data)
    mock_bleak_client.write_gatt_char.assert_not_awaited()


async def test_public_timed_move_is_rejected_before_writing(
    hass, mock_coordinator_connected, mock_bleak_client
):
    from homeassistant.exceptions import ServiceValidationError

    from custom_components.adjustable_bed.services import async_register_services
    from tests.test_langjue import register_bed_device

    target, _ = await connect(hass, mock_bleak_client, "2")
    assert await target.async_connect()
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
    assert await left.async_connect()
    right, _ = await connect(hass, mock_bleak_client, "2", address="AA:BB:CC:DD:16:31")
    assert await right.async_connect()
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
