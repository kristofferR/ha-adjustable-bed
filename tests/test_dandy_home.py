"""DANDY HOME 1.0.50 frozen ordinary vectors and exact receiver admission."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from aioesphomeapi.model import BluetoothProxyFeature
from bleak.exc import BleakError
from bleak_esphome.backend.client import ESPHomeClient
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import button
from custom_components.adjustable_bed.beds.dandy_home import DandyHomeController
from custom_components.adjustable_bed.bluetooth_transport import TransportClass
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import (
    BED_TYPE_DANDY_HOME,
    BED_TYPE_LINAK,
    CONF_BED_TYPE,
    CONF_CONNECTION_MODE,
    CONF_DANDY_HOME_CONFIRMED_ADDRESS,
    DOMAIN,
    NORDIC_UART_SERVICE_UUID,
    NORDIC_UART_WRITE_CHAR_UUID,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedCommandTimedOutError, BedNotConnectedError
from custom_components.adjustable_bed.profile_migration import reconfigure_context
from custom_components.adjustable_bed.services import _async_timed_move, async_register_services
from scripts.wire_snapshot import FakeServices
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _patch_gate, _settings
from tests.test_detection import _make_service_info
from tests.test_setup_routes import _typed

ADDRESS = "AA:BB:CC:DD:EE:FF"
STOP = bytes.fromhex("05 02 00 00 00 00 00")
MOVEMENT = (
    ("back", "up", "05 02 00 00 00 01 00"),
    ("back", "down", "05 02 00 00 00 02 00"),
    ("legs", "up", "05 02 00 00 00 04 00"),
    ("legs", "down", "05 02 00 00 00 08 00"),
)
RECALLS = (
    ("flat", "05 02 08 00 00 00 00"),
    ("zero_g", "05 02 00 00 10 00 00"),
    ("memory_1", "05 02 00 00 20 00 00"),
    ("memory_2", "05 02 00 04 00 00 00"),
    ("memory_3", "05 02 00 01 00 00 00"),
    ("snooze", "05 02 00 00 80 00 00"),
)


def _client():
    char = SimpleNamespace(
        uuid=NORDIC_UART_WRITE_CHAR_UUID, handle=7, properties=["write-without-response"],
    )
    service = SimpleNamespace(uuid=NORDIC_UART_SERVICE_UUID, characteristics=[char])
    client = SimpleNamespace(
        address=ADDRESS.lower(), services=[service], is_connected=True,
        read_gatt_char=AsyncMock(), start_notify=AsyncMock(), write_gatt_char=AsyncMock(),
    )
    return client, char


def _proxy_client(source, *, supports_clear):
    client, _ = _client()
    client.services = FakeServices({
        "services": {NORDIC_UART_SERVICE_UUID: [NORDIC_UART_WRITE_CHAR_UUID]},
        "properties": {NORDIC_UART_WRITE_CHAR_UUID: ["write-without-response"]},
    })
    writer = client.services.get_characteristic(NORDIC_UART_WRITE_CHAR_UUID)
    assert writer is not None
    client._backend = Mock(spec=ESPHomeClient)
    client._backend._feature_flags = BluetoothProxyFeature.REMOTE_CACHING
    if supports_clear:
        client._backend._feature_flags |= BluetoothProxyFeature.CACHE_CLEARING
    client._connected_scanner = SimpleNamespace(source=source)
    client.clear_cache = AsyncMock(return_value=True)

    async def disconnect():
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    return client, writer


@pytest.mark.parametrize("runtime", [False, True], ids=["setup_probe", "runtime"])
@pytest.mark.parametrize("result", ["admitted", "missing_writer", "rerouted", "host_only"])
async def test_proxy_requires_a_fresh_table_on_the_same_source(
    hass, mock_coordinator_connected, mock_establish_connection, runtime, result,
):
    cached, _ = _proxy_client("proxy", supports_clear=result != "host_only")
    fresh, writer = _proxy_client(
        "other_proxy" if result == "rerouted" else "proxy", supports_clear=True,
    )
    if result == "missing_writer":
        writer.properties = ["write"]
    mock_establish_connection.side_effect = [cached, fresh]
    admitted = result == "admitted"

    if runtime:
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_ADDRESS: ADDRESS,
                CONF_BED_TYPE: BED_TYPE_DANDY_HOME,
                CONF_DANDY_HOME_CONFIRMED_ADDRESS: ADDRESS,
            },
        )
        entry.add_to_hass(hass)
        coordinator = AdjustableBedCoordinator(hass, entry)
        coordinator._max_retries = 1
        try:
            assert await coordinator.async_connect() is admitted
            if admitted:
                assert coordinator.client is fresh
        finally:
            await coordinator.async_shutdown()
    else:
        flow = AdjustableBedConfigFlow()
        flow.hass = hass
        with (
            _patch_gate("proxy", -55, TransportClass.PROXY),
            patch("bleak_retry_connector.establish_connection", mock_establish_connection),
            patch("custom_components.adjustable_bed.config_flow.discover_services", AsyncMock()),
        ):
            report = await flow._probe_capabilities(ADDRESS, "auto", BED_TYPE_DANDY_HOME)
        assert (report.dandy_home_writer_valid is True) is admitted

    assert cached.clear_cache.await_count == (0 if result == "host_only" else 1)
    cached.disconnect.assert_awaited_once()
    assert mock_establish_connection.await_count == (1 if result == "host_only" else 2)
    assert all(not call.kwargs["use_services_cache"] for call in mock_establish_connection.await_args_list)
    cached.write_gatt_char.assert_not_awaited()
    fresh.write_gatt_char.assert_not_awaited()


@pytest.fixture
async def receiver(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_ADDRESS: ADDRESS,
            CONF_DANDY_HOME_CONFIRMED_ADDRESS: ADDRESS,
            CONF_BED_TYPE: BED_TYPE_DANDY_HOME,
            CONF_CONNECTION_MODE: "always",
        },
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    client, char = _client()
    coordinator._client = client
    coordinator._link_ready = True
    controller = await create_controller(coordinator, BED_TYPE_DANDY_HOME, None, client)
    assert isinstance(controller, DandyHomeController)
    coordinator._controller = controller
    await controller.async_on_connect(SimpleNamespace())
    return coordinator, controller, client, char


@pytest.mark.parametrize("name", ["DANDY HOME", "Smartbed0123456789", "Unknown"])
def test_shared_advertisements_do_not_offer_dandy_home(name):
    info = _make_service_info(
        name=name,
        service_uuids=[NORDIC_UART_SERVICE_UUID],
        manufacturer_data={0x0059: bytes.fromhex("44 4f 54 02 f4")},
    )
    result = detect_bed_type_detailed(info)
    assert BED_TYPE_DANDY_HOME not in (result.bed_type, *(result.ambiguous_types or ()))


@pytest.mark.parametrize("mismatch", ["address", "hierarchy", "property", "duplicate"])
async def test_runtime_rejects_incompatible_live_table(receiver, mismatch):
    _, controller, client, char = receiver
    if mismatch == "address":
        client.address = "AA:BB:CC:DD:EE:01"
    elif mismatch == "hierarchy":
        client.services[0].uuid = NORDIC_UART_WRITE_CHAR_UUID
    elif mismatch == "property":
        char.properties = ["write"]
    else:
        client.services[0].characteristics.append(char)
    with pytest.raises(BedNotConnectedError):
        await controller.async_on_connect(SimpleNamespace())
    with pytest.raises(BedNotConnectedError):
        await controller.move_back_up()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("confirmed", [None, "AA:BB:CC:DD:EE:01"])
async def test_factory_requires_owner_confirmation_for_current_address(receiver, confirmed):
    coordinator, _, client, _ = receiver
    coordinator.hass.config_entries.async_update_entry(
        coordinator.entry,
        data={**coordinator.entry.data, CONF_DANDY_HOME_CONFIRMED_ADDRESS: confirmed},
    )

    with pytest.raises(ConfigEntryError) as error:
        await create_controller(coordinator, BED_TYPE_DANDY_HOME, None, client)
    assert error.value.translation_key == "dandy_home_confirmation_required"
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(("axis", "action", "literal"), MOVEMENT)
async def test_tap_and_release_use_stock_words(receiver, axis, action, literal):
    _, controller, client, char = receiver
    writes = []

    async def record(target, frame, *, response):
        assert target is char and response is False
        writes.append((asyncio.get_running_loop().time(), frame))

    client.write_gatt_char.side_effect = record
    client.read_gatt_char.assert_not_awaited()
    client.start_notify.assert_not_awaited()
    assert [spec.key for spec in controller.motor_control_specs] == ["back", "legs"]
    with virtual_clock():
        await getattr(controller, f"move_{axis}_{action}")()
    start = writes[0][0]
    assert [round((at - start) * 1000) for at, _ in writes] == [0, 300, 360, 450]
    assert [frame for _, frame in writes] == [bytes.fromhex(literal), STOP, STOP, STOP]


async def test_scheduler_combines_holds_and_immediately_releases_one_axis(receiver):
    coordinator, _, client, _ = receiver
    first = asyncio.Event()
    writes = []

    async def record(_target, frame, *, response):
        writes.append((asyncio.get_running_loop().time(), frame))
        first.set()

    client.write_gatt_char.side_effect = record
    back_word, combined_word, foot_word = map(bytes.fromhex, (
        "05 02 00 00 00 01 00", "05 02 00 00 00 05 00", "05 02 00 00 00 04 00",
    ))
    with virtual_clock():
        back = asyncio.create_task(_async_timed_move([(coordinator, "both")], "back", "up", 2000))
        await first.wait()
        legs = asyncio.create_task(_async_timed_move([(coordinator, "both")], "legs", "up", 2000))
        await asyncio.sleep(0.100)
        assert coordinator.stop_stream_member("motor:back")
        await back
        await asyncio.sleep(0.100)
        await coordinator.async_stop_command()
        await legs
    start = writes[0][0]
    assert [round((at - start) * 1000) for at, _ in writes] == [0, 0, 100, 200, 260, 350]
    assert [frame for _, frame in writes] == [back_word, combined_word, foot_word, STOP, STOP, STOP]


@pytest.mark.parametrize(
    ("final_tick", "released_at", "error"),
    [
        ("immediate", 30, None),
        ("stalled", 30, None),
        ("early_error", 29.890, "Adapter write failed"),
        ("error_at_ceiling", 30, "Adapter write failed"),
        ("late_settlement", 30.005, ""),
    ],
)
async def test_staggered_axes_cannot_extend_the_device_hold_ceiling(
    receiver, final_tick, released_at, error,
):
    coordinator, _, client, _ = receiver
    first = asyncio.Event()
    writes = []

    async def record(_target, frame, *, response):
        writes.append((asyncio.get_running_loop().time(), frame))
        first.set()
        threshold = 29_695 if final_tick == "late_settlement" else 29_790
        if frame != STOP and round((writes[-1][0] - writes[0][0]) * 1000) >= threshold:
            if final_tick == "stalled":
                await asyncio.sleep(0.250)
            elif final_tick == "early_error":
                await asyncio.sleep(0.100)
                raise TimeoutError("Adapter write failed")
            elif final_tick == "error_at_ceiling":
                await asyncio.sleep(writes[0][0] + 30 - asyncio.get_running_loop().time())
                raise TimeoutError("Adapter write failed")
            elif final_tick == "late_settlement":
                try:
                    await asyncio.sleep(1)
                except asyncio.CancelledError:
                    await asyncio.sleep(0.010)
                    raise

    client.write_gatt_char.side_effect = record
    with virtual_clock():
        back = asyncio.create_task(_async_timed_move([(coordinator, "both")], "back", "up", 30_000))
        await first.wait()
        await asyncio.sleep(20)
        legs = asyncio.create_task(_async_timed_move([(coordinator, "both")], "legs", "up", 30_000))
        await asyncio.sleep(0.095 if final_tick == "late_settlement" else 0.190)
        assert coordinator.stop_stream_member("motor:back")
        await back
        if error is not None:
            with pytest.raises(BedCommandTimedOutError) as failure:
                await legs
            assert str(failure.value.__cause__) == error
        else:
            await legs
    assert [frame for _, frame in writes[-3:]] == [STOP, STOP, STOP]
    assert writes[-3][0] - writes[0][0] == pytest.approx(released_at)


@pytest.mark.parametrize(("preset", "literal"), RECALLS)
async def test_short_recall_preserves_inline_and_delayed_stop_order(receiver, preset, literal):
    _, controller, client, char = receiver
    writes = []

    async def record(target, frame, *, response):
        assert target is char and response is False
        writes.append((asyncio.get_running_loop().time(), frame))
        await asyncio.sleep(0.007)

    client.write_gatt_char.side_effect = record
    with virtual_clock():
        await controller.recall(preset)
    start = writes[0][0]
    assert [round((at - start) * 1000) for at, _ in writes] == [0, 7, 60, 150, 300, 600]
    expected = bytes.fromhex(literal)
    assert [frame for _, frame in writes] == [STOP, expected, STOP, STOP, expected, expected]
    assert not controller.supports_memory_programming
    assert controller.alarm_capability is None


@pytest.mark.parametrize("entry_point", ["button", "service"])
async def test_memory_recall_through_home_assistant(hass, receiver, entry_point):
    coordinator, _, client, _ = receiver
    entry = coordinator.entry
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    if entry_point == "button":
        entities = []
        await button.async_setup_entry(hass, entry, entities.extend)
        recalls = {
            entity.entity_description.key: entity
            for entity in entities
            if isinstance(entity, button.AdjustableBedButton)
            and entity.entity_description.memory_slot is not None
        }
        assert set(recalls) == {"preset_memory_1", "preset_memory_2", "preset_memory_3"}

        async def recall(slot):
            entity = recalls[f"preset_memory_{slot}"]
            entity.hass = hass
            await entity.async_press()
    else:
        await async_register_services(hass)
        entry._async_set_state(hass, ConfigEntryState.LOADED, None)
        device = dr.async_get(hass).async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={(DOMAIN, ADDRESS)},
        )

        async def recall(slot):
            await hass.services.async_call(
                DOMAIN, "goto_preset", {"device_id": device.id, "preset": slot}, blocking=True,
            )

    frames = dict(RECALLS)
    with virtual_clock():
        for slot in range(1, 4):
            client.write_gatt_char.reset_mock()
            frame = bytes.fromhex(frames[f"memory_{slot}"])
            await recall(slot)
            assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
                STOP, frame, STOP, STOP, frame, frame,
            ]


@pytest.mark.parametrize("stalled", [False, True])
async def test_recall_refusal_or_late_initial_stop_aborts_without_movement(receiver, stalled):
    _, controller, client, _ = receiver

    async def fail_once(_char, _frame, **_kwargs):
        if client.write_gatt_char.await_count == 1:
            if stalled:
                await asyncio.sleep(0.100)
            else:
                raise BleakError("busy")

    client.write_gatt_char.side_effect = fail_once
    with virtual_clock(), pytest.raises(TimeoutError if stalled else BleakError):
        await controller.preset_flat()
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [STOP] * 4


@pytest.mark.parametrize("reconnect", [False, True])
async def test_same_preset_button_repress_ends_running_recall(receiver, reconnect):
    coordinator, controller, client, _ = receiver
    replacement, _ = _client()
    flat = bytes.fromhex(RECALLS[0][1])
    submitted = asyncio.Event()

    async def record(_target, frame, *, response):
        if frame == flat:
            submitted.set()
        if reconnect and submitted.is_set() and frame == STOP:
            controller.on_disconnect()
            successor = DandyHomeController(coordinator)
            coordinator._position_connection_generation += 1
            coordinator._client = replacement
            coordinator._controller = successor
            await successor.async_on_connect(SimpleNamespace())

    async def press():
        await coordinator.async_execute_controller_command(
            lambda controller: controller.preset_flat(), cancel_running=True,
        )

    client.write_gatt_char.side_effect = record
    with virtual_clock():
        first = asyncio.create_task(press())
        await submitted.wait()
        await press()
        if reconnect:
            with pytest.raises(BedNotConnectedError):
                await first
        else:
            await first
    expected = [STOP, flat, STOP] if reconnect else [STOP, flat, STOP, STOP, STOP]
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == expected
    replacement.write_gatt_char.assert_not_awaited()


async def test_fresh_preset_press_during_explicit_stop_runs_recall(receiver):
    coordinator, _, client, _ = receiver
    flat = bytes.fromhex(RECALLS[0][1])
    submitted = asyncio.Event()
    releasing = asyncio.Event()
    settle = asyncio.Event()

    async def record(_target, frame, *, response):
        if frame == flat:
            submitted.set()
        elif submitted.is_set() and not releasing.is_set():
            releasing.set()
            await settle.wait()

    async def press():
        await coordinator.async_execute_controller_command(
            lambda controller: controller.preset_flat(), cancel_running=True,
        )

    client.write_gatt_char.side_effect = record
    with virtual_clock():
        first = asyncio.create_task(press())
        await submitted.wait()
        stop = asyncio.create_task(coordinator.async_stop_command())
        await releasing.wait()
        fresh_press = asyncio.create_task(press())
        await asyncio.sleep(0)
        settle.set()
        await asyncio.gather(first, stop, fresh_press)
    assert [call.args[1] for call in client.write_gatt_char.await_args_list].count(flat) == 4


@pytest.mark.parametrize("lock_wait", [0, 0.250])
async def test_stalled_hold_runs_bounded_stop_burst(receiver, lock_wait):
    _, controller, client, _ = receiver
    writes = []

    async def record(_target, frame, *, response):
        writes.append((asyncio.get_running_loop().time(), frame))
        if frame != STOP:
            await asyncio.sleep(1)

    client.write_gatt_char.side_effect = record
    with virtual_clock():
        await controller._ble_lock.acquire()
        start = asyncio.get_running_loop().time()
        hold = asyncio.create_task(controller.move_back_up())
        await asyncio.sleep(lock_wait)
        controller._ble_lock.release()
        with pytest.raises(TimeoutError):
            await hold
    assert [round((at - start) * 1000) for at, _ in writes] == [
        round(lock_wait * 1000), 300, 360, 450,
    ]
    assert [frame for _, frame in writes[1:]] == [STOP, STOP, STOP]


async def test_recall_cleanup_never_crosses_to_new_generation(receiver):
    coordinator, controller, client, _ = receiver
    replacement, _ = _client()
    submitted = asyncio.Event()

    async def record(_target, frame, *, response):
        if frame != STOP:
            submitted.set()

    client.write_gatt_char.side_effect = record
    with virtual_clock():
        recall = asyncio.create_task(controller.preset_flat())
        await submitted.wait()
        coordinator._position_connection_generation += 1
        coordinator._client = replacement
        controller.on_disconnect()
        await controller.async_on_connect(SimpleNamespace())
        with pytest.raises(BedNotConnectedError):
            await recall
    assert client.write_gatt_char.await_count == 2
    replacement.write_gatt_char.assert_not_awaited()


async def test_setup_requires_probe_when_no_adapter_can_connect(hass, monkeypatch):
    flow = AdjustableBedConfigFlow()
    flow.hass = hass
    monkeypatch.setattr(flow, "_verification_possible", lambda: False)
    progress = AsyncMock()
    monkeypatch.setattr(flow, "async_step_setup_progress", progress)
    await flow._finish_with_verify(
        {
            CONF_ADDRESS: ADDRESS,
            CONF_DANDY_HOME_CONFIRMED_ADDRESS: ADDRESS,
            CONF_BED_TYPE: BED_TYPE_DANDY_HOME,
        },
        "DANDY HOME",
    )
    progress.assert_awaited_once()


@pytest.mark.parametrize("reconfigure", [False, True])
@pytest.mark.parametrize("gatt_valid", [False, True])
async def test_owner_confirmation_and_live_gatt_gate(
    hass, enable_custom_integrations, mock_bleak_client, reconfigure, gatt_valid,
):
    manager = hass.config_entries.flow
    entry = None
    previous = None
    client = mock_bleak_client
    client.address = ADDRESS if reconfigure else "11:22:33:44:55:66"
    link, char = _client()
    client.services = link.services
    if not gatt_valid:
        char.properties = ["write"]

    with (
        _patch_gate("hci0", -55),
        patch("homeassistant.components.bluetooth.async_scanner_count", return_value=1),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)) as connect,
        patch("custom_components.adjustable_bed.config_flow.discover_services", AsyncMock()),
    ):
        if reconfigure:
            entry = MockConfigEntry(
                domain=DOMAIN, title="Existing bed", unique_id=ADDRESS,
                data={CONF_ADDRESS: ADDRESS, CONF_NAME: "Existing bed", CONF_BED_TYPE: BED_TYPE_LINAK},
            )
            entry.add_to_hass(hass)
            previous = dict(entry.data)
            result = await manager.async_init(DOMAIN, context=reconfigure_context(entry))
            result = await manager.async_configure(result["flow_id"], {CONF_BED_TYPE: BED_TYPE_DANDY_HOME})
        else:
            result = await _typed(hass, BED_TYPE_DANDY_HOME)

        assert result["step_id"] == "profile_questions"
        result = await manager.async_configure(
            result["flow_id"], {CONF_DANDY_HOME_CONFIRMED_ADDRESS: "unconfirmed"},
        )
        assert result["errors"] == {
            CONF_DANDY_HOME_CONFIRMED_ADDRESS: "dandy_home_confirmation_required",
        }
        connect.assert_not_awaited()
        result = await manager.async_configure(
            result["flow_id"], {CONF_DANDY_HOME_CONFIRMED_ADDRESS: client.address},
        )
        if not reconfigure:
            result = await _settings(hass, result, {CONF_NAME: "Bed"})
        result = await _advance_progress(hass, result)
        if gatt_valid and reconfigure:
            assert result["step_id"] == "migration_confirm"
        elif gatt_valid:
            assert result["step_id"] == "verify_connection"
            result = await manager.async_configure(result["flow_id"], {})
            assert result["type"] is FlowResultType.CREATE_ENTRY
            assert result["data"][CONF_DANDY_HOME_CONFIRMED_ADDRESS] == client.address
        else:
            assert result["type"] is FlowResultType.ABORT
            assert result["reason"] == "dandy_home_receiver_mismatch"
        if entry is not None:
            assert entry.data == previous
            if gatt_valid:
                manager.async_abort(result["flow_id"])

    client.write_gatt_char.assert_not_awaited()
    client.read_gatt_char.assert_not_awaited()
