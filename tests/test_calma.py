"""Calma's frozen vectors, discovery and session-local write timing."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.calma import CalmaController
from custom_components.adjustable_bed.codec.okin_nframe import frame40
from custom_components.adjustable_bed.command_scheduler import CommandIntent, DeviceCommandScheduler
from custom_components.adjustable_bed.config_flow import (
    AdjustableBedConfigFlow,
    _confident_auto_detect,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.errors import BedCommandTimedOutError, BedNotConnectedError
from custom_components.adjustable_bed.paired_coordinator import (
    PairedBedCoordinator,
    PairedSideError,
)
from custom_components.adjustable_bed.profile_migration import reconfigure_context
from custom_components.adjustable_bed.profiles import calma
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _patch_gate
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_detection import _make_service_info
from tests.test_sleeptime import _client
from tests.test_vmatbasic_public import close, invoke

FROZEN = (
    "05 02 00 00 00 01 00",
    "05 02 00 00 00 02 00",
    "05 02 00 00 00 04 00",
    "05 02 00 00 00 08 00",
    "05 02 00 00 00 00 00",
)


def test_frozen_frames():
    assert tuple(frame40(key) for key in (*calma.MOVEMENT.values(), calma.STOP)) == tuple(
        bytes.fromhex(frame) for frame in FROZEN
    )


@pytest.mark.parametrize("suffix", [b"\0\0", b"\0\1", b"\0\x31", b"\0\2", b"\0\4"])
def test_discovery_offers_explicit_app_choice(suffix):
    info = _make_service_info(manufacturer_data={31: b"DOT\x01\x05", 65534: b"DOT" + suffix + b"x"})
    result = detect_bed_type_detailed(info)
    assert "calma" in (result.bed_type, *(result.ambiguous_types or ()))
    assert _confident_auto_detect(result) != "calma"


@pytest.mark.parametrize("payload", [b"DOT\0", b"DOT\0\x03", b"DOT\x01\x05", b"DOX\0\0"])
def test_unknown_discovery_payload(payload):
    assert not calma.matches_advertisement({65534: payload})


@pytest.mark.parametrize("wrong_service", [False, True])
async def test_rejects_wrong_gatt_role(wrong_service):
    coordinator = _FactoryCoordinator()
    coordinator.client = (
        _client(service_uuid="180a") if wrong_service else _client(write_property="write")
    )
    controller = CalmaController(coordinator)
    with pytest.raises(BedNotConnectedError):
        await controller.async_discover_capabilities()
    coordinator.client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("reconnect", [False, True])
async def test_release_waits_for_busy_write_and_uses_original_link(reconnect):
    coordinator = _FactoryCoordinator()
    client = coordinator.client = _client()
    coordinator.record_command_trace = MagicMock()
    controller = CalmaController(coordinator)
    submitted = []

    async def write(characteristic, data, *, response):
        assert not response
        submitted.append((round(asyncio.get_running_loop().time() * 1000), data))
        if len(submitted) == 1:
            await asyncio.sleep(0.16)

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await controller.async_discover_capabilities()
        await asyncio.sleep(0.035)
        movement = asyncio.create_task(controller.hold_control("motor_1_out", 1000))
        await asyncio.sleep(0.09)
        if reconnect:
            coordinator.client = _client()
            await controller.async_discover_capabilities()
        movement.cancel()
        with pytest.raises(asyncio.CancelledError):
            await movement

    assert submitted == (
        [(100, bytes.fromhex(FROZEN[0]))]
        if reconnect
        else [(100, bytes.fromhex(FROZEN[0])), (300, bytes.fromhex(FROZEN[-1]))]
    )
    if reconnect:
        coordinator.client.write_gatt_char.assert_not_awaited()


async def test_stop_discards_replacement_and_reuses_the_active_holds_release():
    coordinator = _FactoryCoordinator()
    client = coordinator.client = _client()
    coordinator.record_command_trace = MagicMock()
    controller = CalmaController(coordinator)
    scheduler = DeviceCommandScheduler("Calma")
    lane = asyncio.Lock()
    wrote = asyncio.Event()
    sent = []

    async def write(_characteristic, data, *, response):
        assert not response
        sent.append(data)
        wrote.set()
        if len(sent) == 1:
            await asyncio.sleep(0.16)

    async def move(context, control):
        async with lane:
            coordinator.cancel_command = context.cancel_event
            await controller.hold_control(control, 1000)

    async def stop(context):
        async with lane:
            coordinator.cancel_command = context.cancel_event
            await controller.stop_all()

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await controller.async_discover_capabilities()
        active = asyncio.create_task(
            scheduler.execute(CommandIntent(lambda ctx: move(ctx, "motor_1_out")))
        )
        await wrote.wait()
        replacement = asyncio.create_task(
            scheduler.execute(CommandIntent(lambda ctx: move(ctx, "motor_2_in")))
        )
        await asyncio.sleep(0)
        await scheduler.admit_stop(stop)
        await asyncio.gather(active, replacement)

    assert sent == [bytes.fromhex(FROZEN[0]), bytes.fromhex(FROZEN[-1])]


def test_public_discovery_keeps_unnamed_dot_and_confident_routes():
    manufacturer = {65534: b"DOT\0\1"}
    unnamed = _make_service_info(
        name="AA:BB:CC:DD:EE:FF",
        service_uuids=[const.NORDIC_UART_SERVICE_UUID],
        manufacturer_data=manufacturer,
    )
    result = detect_new_bed(unnamed)
    assert result.bed_type == "calma"
    assert _confident_auto_detect(result) is None

    named = _make_service_info(name="Jiecang", service_uuids=[const.NORDIC_UART_SERVICE_UUID])
    baseline = detect_new_bed(named)
    assert _confident_auto_detect(baseline) is not None
    named.manufacturer_data = manufacturer
    result = detect_new_bed(named)
    assert "calma" in (result.ambiguous_types or ())
    assert _confident_auto_detect(result) == _confident_auto_detect(baseline)


@pytest.mark.parametrize("stalled", [0, -1], ids=["movement", "stop"])
async def test_stalled_write_is_bounded_and_cleanup_runs(stalled):
    coordinator = _FactoryCoordinator()
    client = coordinator.client = _client()
    coordinator.record_command_trace = MagicMock()
    controller = CalmaController(coordinator)
    frames = []

    async def write(_char, data, *, response):
        frames.append(data)
        if data == bytes.fromhex(FROZEN[stalled]):
            await asyncio.Event().wait()

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await controller.async_discover_capabilities()
        start = asyncio.get_running_loop().time()
        with pytest.raises(TimeoutError):
            await controller.hold_control("motor_1_out", 110)
        assert asyncio.get_running_loop().time() - start < 1.4

    assert frames == [bytes.fromhex(FROZEN[0]), bytes.fromhex(FROZEN[-1])]


async def test_timed_move_at_tick_boundary_reports_missed_movement(hass):
    coordinator = _receiver(hass, "AA:BB:CC:DD:EE:01")
    client = coordinator.client
    try:
        with virtual_clock():
            await coordinator.controller.async_discover_capabilities()
            with pytest.raises(BedCommandTimedOutError):
                await invoke(
                    hass, [(coordinator, const.SIDE_BOTH)], "timed_move",
                    motor="motor_1", direction="up", duration_ms=100,
                )
        client.write_gatt_char.assert_awaited_once()
        assert client.write_gatt_char.await_args.args[1] == bytes.fromhex(FROZEN[-1])
    finally:
        await close(coordinator)


@pytest.mark.parametrize("reset_frame", [FROZEN[0], FROZEN[-1]], ids=["movement", "stop"])
async def test_timed_move_reports_submitted_reset_after_session_changes(hass, reset_frame):
    coordinator = _receiver(hass, "AA:BB:CC:DD:EE:01")
    original = coordinator.client
    successor = _client()

    async def reset(_char, data, *, response):
        if data != bytes.fromhex(reset_frame):
            return
        coordinator._client = successor
        await coordinator.controller.async_discover_capabilities()
        raise ConnectionResetError("original backend write reset")

    original.write_gatt_char.side_effect = reset
    try:
        with virtual_clock():
            await coordinator.controller.async_discover_capabilities()
            with pytest.raises(ConnectionResetError, match="original backend write reset"):
                await invoke(
                    hass, [(coordinator, const.SIDE_BOTH)], "timed_move",
                    motor="motor_1", direction="up", duration_ms=150,
                )
        expected = [FROZEN[0]] if reset_frame == FROZEN[0] else [FROZEN[0], FROZEN[-1]]
        assert [call.args[1] for call in original.write_gatt_char.await_args_list] == [
            bytes.fromhex(frame) for frame in expected
        ]
        successor.write_gatt_char.assert_not_awaited()
    finally:
        await close(coordinator)


@pytest.mark.parametrize("successor", [False, True])
async def test_release_handles_client_change_while_waiting_for_write_lock(successor):
    coordinator = _FactoryCoordinator()
    client = coordinator.client = _client()
    coordinator.record_command_trace = MagicMock()
    controller = CalmaController(coordinator)

    async def write(_char, data, *, response):
        if data == bytes.fromhex(FROZEN[-1]):
            raise ConnectionError("captured link write failed")

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await controller.async_discover_capabilities()
        movement = asyncio.create_task(controller.hold_control("motor_1_out", 110))
        await asyncio.sleep(0.15)
        async with controller._ble_lock:
            await asyncio.sleep(0.08)
            if successor:
                coordinator.client = _client()

        if successor:
            await movement
            coordinator.client.write_gatt_char.assert_not_awaited()
            client.write_gatt_char.assert_awaited_once()
        else:
            with pytest.raises(ConnectionError, match="captured link write failed"):
                await movement


def _receiver(hass, address):
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        data={
            CONF_ADDRESS: address,
            CONF_NAME: "Calma",
            const.CONF_BED_TYPE: const.BED_TYPE_CALMA,
            const.CONF_DISABLE_ANGLE_SENSING: True,
            const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_IDLE,
        },
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._client = _client()
    coordinator._controller = CalmaController(coordinator)
    return coordinator


@pytest.mark.parametrize("successor, stop_times_out", [(False, False), (True, False), (False, True)])
async def test_paired_abort_releases_original_once_and_never_writes_to_successor(
    hass, successor, stop_times_out
):
    left = _receiver(hass, "AA:BB:CC:DD:EE:01")
    right = _receiver(hass, "AA:BB:CC:DD:EE:02")
    entry = MockConfigEntry(domain=const.DOMAIN, data={const.CONF_PAIR_ID: "calma-pair"})
    entry.add_to_hass(hass)
    pair = PairedBedCoordinator(
        hass, entry, {const.SIDE_LEFT: left, const.SIDE_RIGHT: right},
        connection_mode=const.PAIR_CONNECTION_MODE_CONCURRENT,
    )
    original = left.client
    wrote = asyncio.Event()

    async def write_left(_char, data, *, response):
        if data == bytes.fromhex(FROZEN[0]):
            if successor:
                left._client = _client()
                await left.controller.async_discover_capabilities()
            wrote.set()

    async def write_right(_char, data, *, response):
        if data == bytes.fromhex(FROZEN[0]):
            await wrote.wait()
            raise BleakError("right motor write failed")
        if stop_times_out:
            await asyncio.sleep(2)

    original.write_gatt_char.side_effect = write_left
    right.client.write_gatt_char.side_effect = write_right
    try:
        with virtual_clock():
            for child in (left, right):
                await child.controller.async_discover_capabilities()
            with pytest.raises(PairedSideError, match="right motor write failed"):
                await pair.async_execute_controller_command(
                    lambda ctrl: ctrl.hold_control("motor_1_out", 1000)
                )
        frames = [call.args[1] for call in original.write_gatt_char.await_args_list]
        move, stop = bytes.fromhex(FROZEN[0]), bytes.fromhex(FROZEN[-1])
        if stop_times_out:
            # The other side can refresh while the failing side settles its STOP.
            assert frames[-1] == stop
            assert frames.count(stop) == 1
            assert all(frame == move for frame in frames[:-1])
        else:
            assert frames == ([move] if successor else [move, stop])
        assert [call.args[1] for call in right.client.write_gatt_char.await_args_list] == [
            bytes.fromhex(FROZEN[0]), bytes.fromhex(FROZEN[-1])
        ]
        if successor:
            left.client.write_gatt_char.assert_not_awaited()
    finally:
        await close(left)
        await close(right)


@pytest.mark.parametrize(
    ("failure", "error_type"),
    [
        ("movement reset", ConnectionResetError),
        ("stop reset", ConnectionResetError),
        ("stop timeout", TimeoutError),
        ("clean stop", None),
    ],
)
async def test_paired_timed_move_reports_sibling_failure_during_abort(hass, failure, error_type):
    left = _receiver(hass, "AA:BB:CC:DD:EE:01")
    right = _receiver(hass, "AA:BB:CC:DD:EE:02")
    entry = MockConfigEntry(domain=const.DOMAIN, data={const.CONF_PAIR_ID: "calma-pair"})
    entry.add_to_hass(hass)
    pair = PairedBedCoordinator(
        hass, entry, {const.SIDE_LEFT: left, const.SIDE_RIGHT: right},
        connection_mode=const.PAIR_CONNECTION_MODE_CONCURRENT,
    )
    original = left.client
    successor = _client()
    started = asyncio.Event()
    move, stop = bytes.fromhex(FROZEN[0]), bytes.fromhex(FROZEN[-1])

    async def reset():
        left._client = successor
        await left.controller.async_discover_capabilities()
        raise ConnectionResetError(failure)

    async def write_left(_char, data, *, response):
        if data == move:
            started.set()
            if failure == "movement reset":
                await left.cancel_command.wait()
                await reset()
        elif failure == "stop reset":
            await reset()
        elif failure == "stop timeout":
            await asyncio.Event().wait()

    async def write_right(_char, data, *, response):
        if data == move:
            await started.wait()
            raise BleakError("right motor write failed")

    original.write_gatt_char.side_effect = write_left
    right.client.write_gatt_char.side_effect = write_right
    try:
        with virtual_clock():
            for child in (left, right):
                await child.controller.async_discover_capabilities()
            with pytest.raises(PairedSideError, match="right motor write failed") as raised:
                await invoke(
                    hass, [(pair, const.SIDE_BOTH)], "timed_move",
                    motor="motor_1", direction="up", duration_ms=1000,
                )
        errors = raised.value.side_errors
        assert set(errors) == ({const.SIDE_RIGHT, const.SIDE_LEFT} if error_type else {
            const.SIDE_RIGHT
        })
        if error_type:
            assert isinstance(errors[const.SIDE_LEFT], error_type)
        assert [call.args[1] for call in original.write_gatt_char.await_args_list] == (
            [move] if failure == "movement reset" else [move, stop]
        )
        assert [call.args[1] for call in right.client.write_gatt_char.await_args_list] == [
            move, stop
        ]
        successor.write_gatt_char.assert_not_awaited()
    finally:
        await close(left)
        await close(right)


@pytest.mark.parametrize("write_property", ["write", "write-without-response"])
async def test_setup_checks_exact_uart_roles_without_writes(hass, write_property):
    flow = AdjustableBedConfigFlow()
    flow.hass = hass
    client = _client(write_property=write_property, indicate=True)
    with (
        _patch_gate("hci0", -55),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)),
        patch("custom_components.adjustable_bed.config_flow.discover_services", AsyncMock()),
    ):
        report = await flow._probe_capabilities("AA:BB:CC:DD:EE:FF", "auto", const.BED_TYPE_CALMA)

    assert report.calma_uart_valid is (write_property == "write-without-response")
    client.write_gatt_char.assert_not_awaited()
    client.start_notify.assert_not_awaited()


async def test_reconfigure_does_not_save_confirmed_uart_mismatch(hass, enable_custom_integrations):
    address = "AA:BB:CC:DD:EE:FF"
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="Existing bed",
        data={CONF_ADDRESS: address, CONF_NAME: "Existing bed", const.CONF_BED_TYPE: "linak"},
        unique_id=address,
    )
    entry.add_to_hass(hass)
    previous = dict(entry.data)
    manager = hass.config_entries.flow
    result = await manager.async_init(const.DOMAIN, context=reconfigure_context(entry))

    client = _client(write_property="write")
    with (
        _patch_gate("hci0", -55),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)),
        patch("custom_components.adjustable_bed.config_flow.discover_services", AsyncMock()),
    ):
        result = await manager.async_configure(
            result["flow_id"], {const.CONF_BED_TYPE: const.BED_TYPE_CALMA}
        )
        result = await _advance_progress(hass, result)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "calma_receiver_mismatch"
    assert dict(entry.data) == previous
    client.write_gatt_char.assert_not_awaited()


async def test_discovered_setup_does_not_save_confirmed_uart_mismatch(
    hass, enable_custom_integrations
):
    info = _make_service_info(
        name="AA:BB:CC:DD:EE:FF",
        service_uuids=[const.NORDIC_UART_SERVICE_UUID],
        manufacturer_data={65534: b"DOT\0\1"},
    )
    manager = hass.config_entries.flow
    result = await manager.async_init(const.DOMAIN, context={"source": "bluetooth"}, data=info)
    assert result["step_id"] == "bluetooth_disambiguate"
    result = await manager.async_configure(
        result["flow_id"], {"bed_type_choice": const.BED_TYPE_CALMA}
    )
    assert result["step_id"] == "bluetooth_confirm"
    result = await manager.async_configure(
        result["flow_id"], {const.CONF_BED_TYPE: const.BED_TYPE_CALMA}
    )
    assert result["step_id"] == "finish_settings"

    client = _client(write_property="write")
    with (
        _patch_gate("hci0", -55),
        patch("homeassistant.components.bluetooth.async_scanner_count", return_value=1),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)),
        patch("custom_components.adjustable_bed.config_flow.discover_services", AsyncMock()),
    ):
        result = await manager.async_configure(result["flow_id"], {})
        result = await _advance_progress(hass, result)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "calma_receiver_mismatch"
    assert not hass.config_entries.async_entries(const.DOMAIN)
    client.write_gatt_char.assert_not_awaited()


async def test_sequential_pair_cancellation_does_not_stop_a_new_session(hass):
    left = _receiver(hass, "AA:BB:CC:DD:EE:01")
    right = _receiver(hass, "AA:BB:CC:DD:EE:02")
    right.client.is_connected = False
    entry = MockConfigEntry(domain=const.DOMAIN, data={const.CONF_PAIR_ID: "calma-sequential"})
    entry.add_to_hass(hass)
    pair = PairedBedCoordinator(
        hass, entry, {const.SIDE_LEFT: left, const.SIDE_RIGHT: right},
        connection_mode=const.PAIR_CONNECTION_MODE_SEQUENTIAL,
    )
    original = left.client
    wrote = asyncio.Event()

    async def write(_char, data, *, response):
        if data == bytes.fromhex(FROZEN[0]):
            wrote.set()

    original.write_gatt_char.side_effect = write
    with (
        patch.object(left, "async_connect", AsyncMock(return_value=True)),
        patch.object(right, "async_connect", AsyncMock()) as connect_right,
        virtual_clock(),
    ):
        try:
            await left.controller.async_discover_capabilities()
            active = asyncio.create_task(pair.async_execute_controller_command(
                lambda ctrl: ctrl.hold_control("motor_1_out", 1000)
            ))
            await wrote.wait()
            right._client = successor = _client()
            await right.controller.async_discover_capabilities()
            active.cancel()
            with pytest.raises(asyncio.CancelledError):
                await active

            assert [call.args[1] for call in original.write_gatt_char.await_args_list] == [
                bytes.fromhex(FROZEN[0]), bytes.fromhex(FROZEN[-1])
            ]
            successor.write_gatt_char.assert_not_awaited()
            connect_right.assert_not_awaited()
        finally:
            await close(left)
            await close(right)
