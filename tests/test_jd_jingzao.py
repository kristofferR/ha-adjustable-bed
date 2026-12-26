"""JD Jingzao A87 stock receiver qualification, controls and Plus feedback."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
from bleak.exc import BleakDBusError, BleakError
from homeassistant.config_entries import SOURCE_BLUETOOTH
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import _async_setup_paired_entry, config_flow, const
from custom_components.adjustable_bed.app_profiles import per_side_profile, profile_settings
from custom_components.adjustable_bed.beds.keeson.jd_jingzao import JingzaoController, select_link
from custom_components.adjustable_bed.bluetooth_freshness import (
    FreshnessStatus,
    advertisement_time_marker,
)
from custom_components.adjustable_bed.command_scheduler import (
    _CURRENT_COMMAND_CONTEXT,
    CommandContext,
    CommandKind,
    HoldLease,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.pairing import (
    standalone_only_app,
    supports_single_address_pairing,
)
from custom_components.adjustable_bed.profile_migration import reconfigure_context
from custom_components.adjustable_bed.setup_questions import setup_profile_for
from custom_components.adjustable_bed.state_keys import MASSAGE_TIMER_MINUTES, massage_intensity
from tests.form_helpers import answer_app, suggested
from tests.hold_lease_wire import leased_hold, virtual_clock
from tests.test_config_flow import _advance_progress, _fresh_gate, _settings
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_setup_routes import ADDRESS, _typed

BED = const.BED_TYPE_JD_JINGZAO
CONFIRM = const.CONF_JD_JINGZAO_RECEIVER
OTHER_ADDRESS = "11:22:33:44:55:77"
SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
# Frozen A87 E07–E09, in app action order. These literals do not use the codec.
MOVES = {
    "move_head_up": "04020000000100",
    "move_head_down": "04020000000200",
    "move_feet_up": "04020000000400",
    "move_feet_down": "04020000000800",
}
STOP = "04020000000000"
PRESETS = {
    "preset_flat": "04020800000000",
    "preset_zero_g": "04020000100000",
    "preset_anti_snore": "04020000800000",
    "preset_tv": "04020000400000",
    "preset_stretch": "04020004000000",
}
PLUS_MASSAGE = {
    "jd_jingzao_massage_head_cycle": "04020000080000",
    "jd_jingzao_massage_foot_cycle": "04020000040000",
    "jd_jingzao_massage_timer_cycle": "04020000020000",
}
STATUS_QUERY = b"\x00\xb0"


def selection(layout="103"):
    return {
        "address": ADDRESS,
        "bed_type": BED,
        CONFIRM: ADDRESS,
        "product_type": layout,
    }


def receiver(*, address=ADDRESS, write=("write",), notify=("notify",), fault=None):
    tx = SimpleNamespace(uuid=TX, handle=2, properties=write, descriptors=[])
    rx = SimpleNamespace(uuid=RX, handle=3, properties=notify, descriptors=[])
    service = SimpleNamespace(uuid=SERVICE, characteristics=[tx, rx])
    services = [service]
    if fault == "missing":
        services.clear()
    elif fault == "duplicate_service":
        services.append(service)
    elif fault == "duplicate_tx":
        service.characteristics.append(SimpleNamespace(uuid=TX, handle=4, properties=write))
    elif fault == "aliased_handles":
        rx.handle = tx.handle
    elif fault == "rx_in_wrong_service":
        service.characteristics.remove(rx)
        services.append(SimpleNamespace(uuid="0000ffe0-0000-1000-8000-00805f9b34fb",
                                        characteristics=[rx]))
    table = MagicMock()
    table.__iter__.side_effect = lambda: iter(services)
    table.get_characteristic.side_effect = {tx.handle: tx, rx.handle: rx}.get
    client = MagicMock(
        address=address, is_connected=True, services=table,
        start_notify=AsyncMock(), stop_notify=AsyncMock(), write_gatt_char=AsyncMock(),
    )

    async def disconnect():
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    return client, tx, rx


def controller_for(client, layout="103"):
    coordinator = _FactoryCoordinator()
    coordinator.address = ADDRESS
    coordinator.connection_generation = 0
    coordinator.client = client
    coordinator.entry.data.update(selection(layout))
    coordinator.record_command_trace = Mock()
    return coordinator, JingzaoController(coordinator)


async def subscribe(coordinator, controller):
    await controller.async_discover_capabilities()
    coordinator.connection_generation += 1
    await controller.async_on_connect(SimpleNamespace(async_start_notify=controller.start_notify))


@pytest.mark.parametrize("layout", ["103", "104"])
@pytest.mark.parametrize("response", [False, True])
async def test_common_controls_send_only_frozen_frames_on_the_subscribed_link(layout, response):
    client, tx, rx = receiver(write=("write",) if response else ("write-without-response",))
    coordinator, controller = controller_for(client, layout)
    with virtual_clock():
        await subscribe(coordinator, controller)
        for method, frame in MOVES.items():
            client.write_gatt_char.reset_mock()
            await getattr(controller, method)()
            assert [call.args for call in client.write_gatt_char.await_args_list] == [
                (tx, bytes.fromhex(frame)), (tx, bytes.fromhex(STOP)),
            ]
            assert all(call.kwargs == {"response": response} for call in client.write_gatt_char.await_args_list)
        for method, frame in PRESETS.items():
            client.write_gatt_char.reset_mock()
            await getattr(controller, method)()
            client.write_gatt_char.assert_awaited_once_with(tx, bytes.fromhex(frame), response=response)
        client.write_gatt_char.reset_mock()
        await asyncio.sleep(601)  # Stretch, the last preset, runs for ten minutes.
        await controller.stop_all()
        client.write_gatt_char.assert_awaited_once_with(tx, bytes.fromhex(STOP), response=response)

    assert client.start_notify.await_args.args[0] is rx
    assert [spec.key for spec in controller.motor_control_specs] == ["head", "feet"]
    plus = layout == "104"
    assert {spec.key for spec in controller.controller_button_specs} == (
        {"jd_jingzao_stretch", *PLUS_MASSAGE} if plus else {"jd_jingzao_stretch"}
    )
    assert controller.supports_massage is plus
    assert not controller.supports_memory_presets
    assert not controller.supports_lights
    assert controller.diagnostic_poll_interval == (1 if plus else None)


@pytest.mark.parametrize("response", [False, True])
async def test_plus_massage_presses_require_the_current_link_and_send_no_release(response):
    client, tx, _ = receiver(write=("write",) if response else ("write-without-response",))
    coordinator, controller = controller_for(client, "104")
    buttons = {
        spec.key: spec for spec in controller.controller_button_specs if spec.key in PLUS_MASSAGE
    }
    assert buttons.keys() == PLUS_MASSAGE.keys()

    for spec in buttons.values():
        assert spec.hold is None
        with pytest.raises(BedNotConnectedError):
            await spec.press_fn(controller)
    client.write_gatt_char.assert_not_awaited()

    await subscribe(coordinator, controller)
    for key, frame in PLUS_MASSAGE.items():
        client.write_gatt_char.reset_mock()
        await buttons[key].press_fn(controller)
        client.write_gatt_char.assert_awaited_once_with(tx, bytes.fromhex(frame), response=response)

    coordinator.connection_generation += 1
    for spec in buttons.values():
        with pytest.raises(BedNotConnectedError):
            await spec.press_fn(controller)
    assert client.write_gatt_char.await_count == 1


async def test_normal_rejects_plus_massage_and_ignores_plus_feedback():
    client, _, rx = receiver()
    coordinator, controller = controller_for(client)
    _, plus_controller = controller_for(client, "104")
    coordinator.handle_controller_state_updates = Mock()
    await subscribe(coordinator, controller)
    for button in plus_controller.controller_button_specs:
        if button.key in PLUS_MASSAGE:
            with pytest.raises(ServiceValidationError):
                await button.press_fn(controller)
    for frame in PLUS_MASSAGE.values():
        with pytest.raises(ServiceValidationError):
            await controller.write_command(bytes.fromhex(frame))
    assert not controller.controller_state_sensor_specs
    receive = client.start_notify.await_args.args[1]
    receive(rx, bytearray.fromhex("a5 0b 00 02 5a 00 03 06"))
    coordinator.handle_controller_state_updates.assert_not_called()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(("payload", "expected"), [
    ("a50b000000000103", (1, 2, 0)),
    ("a50b00025a000306", (2, 3, 10)),
    ("a50b00025b000600", (3, 0, 20)),
    ("a50b0004b4000001", (0, 1, 20)),
    ("a50b0005b5000306", (2, 3, 20)),
    ("a50b0005b6000306", (2, 3, 30)),
    ("a50b0000ff0002ff", (0, 0, 0)),
    ("a50b000000", None),
    ("a50c000000000101", None),
    ("a50b00000000", None),
    ("a50b0000000001", None),
])
async def test_plus_feedback_replays_the_frozen_fixtures_on_the_subscribed_channel(payload, expected):
    client, tx, rx = receiver()
    coordinator, controller = controller_for(client, "104")
    coordinator.handle_controller_state_updates = Mock()
    await subscribe(coordinator, controller)
    receive = client.start_notify.await_args.args[1]
    payload = bytearray.fromhex(payload)
    receive(tx, payload)
    coordinator.handle_controller_state_updates.assert_not_called()
    receive(rx, payload)

    keys = (massage_intensity("head"), massage_intensity("foot"), MASSAGE_TIMER_MINUTES)
    assert tuple(spec.state_key for spec in controller.controller_state_sensor_specs) == keys
    if expected is None:
        coordinator.handle_controller_state_updates.assert_not_called()
    else:
        expected_updates = tuple(key(value) for key, value in zip(keys, expected, strict=True))
        coordinator.handle_controller_state_updates.assert_called_once_with(*expected_updates)

    await controller.stop_notify()
    await controller.start_notify()
    coordinator.handle_controller_state_updates.reset_mock()
    receive(rx, payload)
    coordinator.handle_controller_state_updates.assert_not_called()
    controller.invalidate_diagnostics()
    coordinator.handle_controller_state_updates.assert_called_once_with(
        massage_intensity("head")(None), massage_intensity("foot")(None), MASSAGE_TIMER_MINUTES(None),
    )


@pytest.mark.parametrize("layout", ["103", "104"])
async def test_status_poll_only_uses_an_idle_plus_subscription(layout):
    client, tx, _ = receiver()
    coordinator, controller = controller_for(client, layout)
    with virtual_clock():
        await controller.async_refresh_diagnostics()
        await subscribe(coordinator, controller)
        await asyncio.sleep(0.999)
        await controller.async_refresh_diagnostics()
        client.write_gatt_char.assert_not_awaited()

        await asyncio.sleep(0.001)
        async with controller._ble_lock:
            await controller.async_refresh_diagnostics()
        client.write_gatt_char.assert_not_awaited()
        await asyncio.sleep(1)
        await controller.async_refresh_diagnostics()
        if layout == "104":
            client.write_gatt_char.assert_awaited_once_with(tx, STATUS_QUERY, response=True)
        else:
            client.write_gatt_char.assert_not_awaited()

        client.write_gatt_char.reset_mock()
        await controller.stop_notify()
        await asyncio.sleep(1)
        await controller.async_refresh_diagnostics()
        client.write_gatt_char.assert_not_awaited()


async def test_slow_status_poll_can_be_preempted_before_stop():
    client, tx, _ = receiver()
    coordinator, controller = controller_for(client, "104")
    query_submitted = asyncio.Event()

    async def write(char, frame, *, response):
        if frame == STATUS_QUERY:
            query_submitted.set()
            await asyncio.sleep(5)

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await subscribe(coordinator, controller)
        await asyncio.sleep(1)
        query = asyncio.create_task(controller.async_refresh_diagnostics())
        await query_submitted.wait()
        query.cancel()
        async with asyncio.timeout(0.1):
            with pytest.raises(asyncio.CancelledError):
                await asyncio.shield(query)
        await controller.stop_all()
    assert [call.args for call in client.write_gatt_char.await_args_list] == [
        (tx, STATUS_QUERY), (tx, bytes.fromhex(STOP)),
    ]


@pytest.mark.parametrize("action", [
    "idle", "disconnect", "stop", "idle_with_stop", "idle_with_late_stop",
    "disconnect_with_stop", "massage",
])
async def test_coordinator_does_not_wait_for_a_stalled_plus_poll(
    hass, mock_coordinator_connected, mock_establish_connection, action,
):
    entry = MockConfigEntry(domain=const.DOMAIN, data={
        **selection("104"),
        const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_RELEASE,
    })
    entry.add_to_hass(hass)
    client, tx, rx = receiver()
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = client
    coordinator = AdjustableBedCoordinator(hass, entry)
    submitted = asyncio.Event()
    poll_cancelled = asyncio.Event()
    disconnected = asyncio.Event()

    async def write(_char, frame, *, response):
        if frame == STATUS_QUERY:
            submitted.set()
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                poll_cancelled.set()
                raise

    async def disconnect():
        client.is_connected = False
        disconnected.set()

    client.write_gatt_char.side_effect = write
    client.disconnect.side_effect = disconnect
    with virtual_clock() as clock:
        try:
            assert await coordinator.async_connect()
            async with asyncio.timeout(2):
                await submitted.wait()
            assert coordinator._command_lock.locked()

            clock.begin_phase()
            async with asyncio.timeout(0.1):
                if action.startswith("idle"):
                    # Fire the real idle callback at the handoff boundary.
                    assert coordinator._idle_disconnect_delay() == 1
                    assert coordinator._disconnect_timer is not None
                    coordinator._disconnect_timer.cancel()
                    if action == "idle_with_late_stop":
                        async with coordinator._lock:
                            coordinator._schedule_idle_disconnect()
                            await poll_cancelled.wait()
                            await asyncio.sleep(0.01)
                            assert coordinator._command_lock.locked()
                            stop = coordinator.admit_stop_command(current_link_only=True)
                        await stop
                    else:
                        coordinator._schedule_idle_disconnect()
                if action == "disconnect":
                    assert await coordinator.async_disconnect(serialize_with_commands=True)
                elif action == "disconnect_with_stop":
                    stop = coordinator.admit_stop_command(current_link_only=True)
                    assert await coordinator.async_disconnect(serialize_with_commands=True)
                    await stop
                elif action in ("stop", "idle_with_stop"):
                    await coordinator.async_stop_command(current_link_only=True)
                elif action == "idle":
                    await disconnected.wait()
                elif action == "massage":
                    controller = coordinator.controller
                    assert isinstance(controller, JingzaoController)
                    button = next(
                        spec for spec in controller.controller_button_specs
                        if spec.key == "jd_jingzao_massage_head_cycle"
                    )
                    await coordinator.async_execute_controller_command(button.press_fn)

            assert poll_cancelled.is_set()
            frames = [(tx, STATUS_QUERY)]
            if action in ("stop", "idle_with_stop", "idle_with_late_stop", "disconnect_with_stop"):
                frames.append((tx, bytes.fromhex(STOP)))
            elif action == "massage":
                frames.append((tx, bytes.fromhex(PLUS_MASSAGE["jd_jingzao_massage_head_cycle"])))
            if action in ("idle", "disconnect", "disconnect_with_stop"):
                assert not coordinator.is_connected
                client.stop_notify.assert_awaited_once_with(rx)
                client.disconnect.assert_awaited_once()
            else:
                assert coordinator.is_connected
                assert coordinator._diagnostic_poll_task is not None
                assert coordinator._disconnect_timer is not None
                client.disconnect.assert_not_awaited()
            assert [call.args for call in client.write_gatt_char.await_args_list] == frames
        finally:
            await coordinator.async_shutdown()


@pytest.mark.parametrize("fault", ["missing", "duplicate_service", "duplicate_tx", "aliased_handles", "rx_in_wrong_service"])
def test_fixed_roles_reject_incomplete_or_ambiguous_tables(fault):
    client, _, _ = receiver(fault=fault)
    with pytest.raises(BedNotConnectedError) as err:
        select_link(client, ADDRESS, selection())
    assert err.value.translation_key == "jd_jingzao_gatt"


@pytest.mark.parametrize(("write", "notify"), [
    (("write", "write-without-response"), ("notify",)),
    (("read",), ("notify",)),
    (("write",), ("indicate",)),
])
def test_roles_require_one_write_mode_and_notify(write, notify):
    client, _, _ = receiver(write=write, notify=notify)
    with pytest.raises(BedNotConnectedError) as err:
        select_link(client, ADDRESS, selection())
    assert err.value.translation_key == "jd_jingzao_gatt"


@pytest.mark.parametrize(("field", "value"), [(CONFIRM, None), (CONFIRM, OTHER_ADDRESS),
                                               ("product_type", "101"), ("product_type", None)])
async def test_runtime_does_not_infer_confirmation_or_layout(field, value):
    client, _, _ = receiver()
    coordinator, controller = controller_for(client)
    coordinator.entry.data[field] = value
    with pytest.raises(BedNotConnectedError) as err:
        await subscribe(coordinator, controller)
    assert err.value.translation_key == "jd_jingzao_selection"
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


async def test_runtime_requires_current_successful_subscription():
    client, _, rx = receiver()
    coordinator, controller = controller_for(client)
    client.start_notify.side_effect = BleakError("Subscription failed")
    with pytest.raises(BleakError, match="Subscription failed"):
        await subscribe(coordinator, controller)
    with pytest.raises(BedNotConnectedError):
        await controller.preset_flat()
    client.start_notify.side_effect = None
    await controller.start_notify()
    await controller.stop_notify()
    client.stop_notify.assert_awaited_once_with(rx)
    with pytest.raises(BedNotConnectedError):
        await controller.stop_all()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("phase", ["before_first_write", "after_first_write"])
async def test_hold_deadline_fences_a_refresh_waiting_for_gatt(phase):
    client, tx, _ = receiver()
    _, controller = controller_for(client)
    await subscribe(controller._coordinator, controller)
    queued = asyncio.Event()
    locked = asyncio.Event()

    async def occupy_wire():
        if phase == "after_first_write":
            await queued.wait()
        async with controller._ble_lock:
            locked.set()
            await asyncio.sleep(0.4)

    async def send(*args, **kwargs):
        queued.set()

    client.write_gatt_char.side_effect = send
    with virtual_clock():
        blocker = asyncio.create_task(occupy_wire())
        if phase == "before_first_write":
            await locked.wait()
        await controller.hold_control("head_up", 200)
        await blocker
    expected = [MOVES["move_head_up"], STOP] if phase == "after_first_write" else []
    assert [call.args for call in client.write_gatt_char.await_args_list] == [
        (tx, bytes.fromhex(frame)) for frame in expected
    ]


async def test_interrupted_hold_does_not_replay_release_to_a_replacement():
    client, tx, _ = receiver()
    replacement, _, _ = receiver()
    coordinator, controller = controller_for(client)
    await subscribe(coordinator, controller)

    async def replace_link(*args, **kwargs):
        coordinator.client = replacement
        coordinator.connection_generation += 1
        coordinator.cancel_command.set()

    client.write_gatt_char.side_effect = replace_link
    with pytest.raises(BedNotConnectedError):
        await controller.hold_control("head_up", 200)
    client.write_gatt_char.assert_awaited_once_with(tx, bytes.fromhex(MOVES["move_head_up"]), response=True)
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("end", ["expire", "stop"])
async def test_release_and_lease_expiry_send_zero_on_the_original_session(end):
    async def hold(controller):
        await controller.move_head_up()

    wire = await leased_hold("jd_jingzao", hold, end_after_s=0.65, end=end)
    assert [(item.at_ms, item.data.hex()) for item in wire.held] == [
        (tick, MOVES["move_head_up"]) for tick in range(0, 650, 100)
    ]
    # The helper's explicit STOP is outside the scheduler preemption context.
    after = [item.data.hex() for item in wire.after]
    assert after and set(after) == {STOP}
    assert wire.ended_ms < 750


async def test_stop_settles_the_in_flight_write_and_fences_queued_motion(
    hass, mock_coordinator_connected, mock_establish_connection,
):
    entry = MockConfigEntry(domain=const.DOMAIN, data=selection())
    entry.add_to_hass(hass)
    client, tx, _ = receiver()
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = client
    coordinator = AdjustableBedCoordinator(hass, entry)
    first_write = asyncio.Event()
    finish_write = asyncio.Event()

    async def settle(_char, frame, *, response):
        if frame.hex() == MOVES["move_head_up"]:
            first_write.set()
            await finish_write.wait()

    client.write_gatt_char.side_effect = settle
    try:
        assert await coordinator.async_connect()
        active = asyncio.create_task(coordinator.async_execute_controller_command(
            lambda controller: controller.hold_control("head_up", 1000), resource="motor:back",
        ))
        await first_write.wait()
        waiting = asyncio.create_task(coordinator.async_execute_controller_command(
            lambda controller: controller.move_feet_up(), resource="motor:legs",
            cancel_running=False,
        ))
        while not coordinator.command_scheduler.has_pending:
            await asyncio.sleep(0)
        stop = coordinator.admit_stop_command(current_link_only=True)
        assert not stop.done()
        assert client.write_gatt_char.await_count == 1
        finish_write.set()
        await asyncio.gather(active, waiting, stop, return_exceptions=True)
        assert stop.exception() is None
        assert [call.args for call in client.write_gatt_char.await_args_list] == [
            (tx, bytes.fromhex(MOVES["move_head_up"])), (tx, bytes.fromhex(STOP)),
        ]
        mock_establish_connection.assert_awaited_once()
    finally:
        finish_write.set()
        await coordinator.async_shutdown()


async def test_paired_entry_refuses_the_standalone_receiver(hass):
    from homeassistant.exceptions import ConfigEntryError

    entry = MockConfigEntry(domain=const.DOMAIN, data={
        const.CONF_PAIR_MODE: const.PAIR_MODE_SEPARATE_ADDRESS,
        const.CONF_PAIR_CHILDREN: [selection()],
    })
    with pytest.raises(ConfigEntryError) as err:
        await _async_setup_paired_entry(hass, entry)
    assert err.value.translation_key == "paired_member_requires_standalone"


@pytest.mark.parametrize("name", ["KSBT01C000015046", "KSBT03CA0000001"])
def test_shared_names_leave_the_app_unselected(mock_bluetooth_service_info, name):
    info = mock_bluetooth_service_info
    info.name = info.device.name = name
    info.service_uuids = [SERVICE]
    match = detect_bed_type_detailed(info)
    assert BED not in (match.bed_type, *(match.ambiguous_types or ()))
    assert standalone_only_app(BED) == "JD Jingzao"
    assert not supports_single_address_pairing(BED)
    assert per_side_profile(BED, None) is None
    assert {CONFIRM, "product_type"} <= profile_settings(BED)


def test_stale_discovery_falls_back_to_current_name(hass, monkeypatch, mock_bluetooth_service_info):
    discovery = mock_bluetooth_service_info
    discovery.address = discovery.device.address = ADDRESS
    discovery.device.name = "KSBT01C000015046"
    discovery.time = advertisement_time_marker() - 120
    current = Mock(
        address=ADDRESS, connectable=True, time=advertisement_time_marker(), rssi=-55,
        device=SimpleNamespace(address=ADDRESS, name="KSBT03CA0000001"),
    )
    lookup = Mock(return_value=current)
    monkeypatch.setattr(config_flow.bluetooth, "async_last_service_info", lookup)
    data = {"address": ADDRESS, "bed_type": BED}
    profile = setup_profile_for(data)
    assert profile is not None and profile.seed is not None

    seeded = profile.seed(hass, data, discovery)

    lookup.assert_called_once_with(hass, ADDRESS, connectable=True)
    assert seeded[const.CONF_BLE_DEVICE_NAME] == "KSBT03CA0000001"
    assert seeded[const.CONF_PRODUCT_TYPE] == "104"


@pytest.mark.parametrize("route", ["manual", "discovery", "reconfigure"])
@pytest.mark.parametrize("status", [
    "qualified", "address", "gatt", "stale", "proxy_cache", "proxy_reconnect",
])
async def test_setup_and_reconfigure_require_the_selected_fresh_receiver(
    hass, enable_custom_integrations, monkeypatch, mock_bluetooth_service_info, route, status,
):
    manager = hass.config_entries.flow
    client, _, _ = receiver(
        address=OTHER_ADDRESS if status == "address" else ADDRESS,
        fault="missing" if status == "gatt" else None,
    )
    evidence, device = _fresh_gate("hci0", -55)
    device.address = ADDRESS
    expected_layout = ("104" if route == "discovery" else "103") if status == "qualified" else None
    device.name = {"103": "KSBT01C000015046", "104": "ksbt03ca0000001"}.get(expected_layout, "KSBT receiver")
    if expected_layout is not None:
        info = mock_bluetooth_service_info
        info.address = info.device.address = ADDRESS
        info.name = info.device.name = device.name
        info.connectable = True
        info.time = advertisement_time_marker()
        monkeypatch.setattr(config_flow.bluetooth, "async_last_service_info", lambda *a, **kw: info)
    if status == "stale":
        evidence = replace(evidence, status=FreshnessStatus.MISSING)
    monkeypatch.setattr(config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(evidence, device)))
    connect = AsyncMock(return_value=client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    fresh_client = None
    if status.startswith("proxy_"):
        client._connected_scanner = SimpleNamespace(source="proxy")
        monkeypatch.setattr(config_flow, "client_uses_esphome_proxy", lambda item: item is client)
        clear = AsyncMock(return_value=status == "proxy_reconnect")
        monkeypatch.setattr(config_flow, "async_clear_proxy_gatt_cache", clear)
        if status == "proxy_reconnect":
            fresh_client, _, _ = receiver()
            connect.side_effect = [client, fresh_client]

    entry = None
    before = {}
    if route == "reconfigure":
        entry = MockConfigEntry(
            domain=const.DOMAIN, title="Existing bed", unique_id=ADDRESS,
            data={"address": ADDRESS, "name": "Existing bed", "bed_type": const.BED_TYPE_LINAK,
                  "product_type": "104"},
        )
        entry.add_to_hass(hass)
        before = dict(entry.data)
        result = await manager.async_init(const.DOMAIN, context=reconfigure_context(entry))
        result = await manager.async_configure(result["flow_id"], {"bed_type": BED})
    elif route == "discovery":
        info = mock_bluetooth_service_info
        info.address = info.device.address = ADDRESS
        info.name = info.device.name = device.name
        info.service_uuids = [SERVICE]
        result = await manager.async_init(const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info)
        assert result["step_id"] == "keeson_family"
        result = await manager.async_configure(result["flow_id"], {"choice": "another"})
        result = await answer_app(hass, result, BED)
    else:
        result = await _typed(hass, BED)
    assert result["step_id"] == "profile_questions"
    assert suggested(result, CONFIRM) is None
    fields = {field.schema for field in result["data_schema"].schema}
    assert ("product_type" in fields) is (expected_layout is None)
    flow_id = result["flow_id"]

    answers = {CONFIRM: ADDRESS}
    if expected_layout is None:
        answers["product_type"] = "104"
    result = await manager.async_configure(flow_id, answers)
    if entry is None:
        result = await _settings(hass, result, {"name": "Bed"})
    result = await _advance_progress(hass, result)

    if status != "qualified":
        placeholder = "detail" if entry is not None else "capabilities"
        reason = result["description_placeholders"][placeholder]
        expected_reason = (
            "hasn't advertised recently" if status == "stale"
            else str(BedNotConnectedError(f"jd_jingzao_{status}"))
        )
        assert expected_reason in reason

    if entry is not None:
        expected = "migration_confirm" if status == "qualified" else "migration_check_failed"
        assert result["step_id"] == expected
        assert dict(entry.data) == before
        manager.async_abort(flow_id)
    else:
        assert result["step_id"] == (
            "verify_connection" if status == "qualified" else "retry_jd_jingzao_receiver"
        )
        if status == "qualified":
            result = await manager.async_configure(flow_id, {})
            assert result["type"] is FlowResultType.CREATE_ENTRY
            assert result["data"][CONFIRM] == ADDRESS
            assert result["data"]["product_type"] == expected_layout
            assert result["data"][const.CONF_BLE_DEVICE_NAME] == device.name
        else:
            with pytest.raises(InvalidData):
                await manager.async_configure(flow_id, {"action": "finish"})
            assert not hass.config_entries.async_entries(const.DOMAIN)
            if status == "address":
                result = await manager.async_configure(flow_id, {"action": "change_app"})
                assert result["step_id"] == "select_app"
            manager.async_abort(flow_id)
    if status == "stale":
        connect.assert_not_awaited()
    else:
        assert connect.await_args.kwargs["use_services_cache"] is False
        client.disconnect.assert_awaited_once()
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()
    if fresh_client is not None:
        fresh_client.disconnect.assert_awaited_once()
        fresh_client.start_notify.assert_not_awaited()
        fresh_client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("runtime", [False, True])
@pytest.mark.parametrize("cache_support", [False, True])
async def test_stale_esphome_roles_do_not_admit_setup_or_runtime(
    hass, monkeypatch, mock_coordinator_connected, mock_establish_connection, runtime, cache_support,
):
    from aioesphomeapi.model import BluetoothProxyFeature
    from bleak_esphome.backend.client import ESPHomeClient

    cached, _, _ = receiver()
    fresh, _, _ = receiver(fault="missing")
    for client in (cached, fresh):
        client._backend = Mock(spec=ESPHomeClient)
        client._backend._feature_flags = int(BluetoothProxyFeature.REMOTE_CACHING)
        if cache_support:
            client._backend._feature_flags |= int(BluetoothProxyFeature.CACHE_CLEARING)
        client._connected_scanner = SimpleNamespace(source="proxy")
        client.clear_cache = AsyncMock(return_value=True)
    mock_establish_connection.side_effect = [cached, fresh]
    if runtime:
        entry = MockConfigEntry(domain=const.DOMAIN, data=selection())
        entry.add_to_hass(hass)
        coordinator = AdjustableBedCoordinator(hass, entry)
        coordinator._max_retries = 1
        try:
            assert not await coordinator.async_connect()
        finally:
            await coordinator.async_shutdown()
    else:
        flow = config_flow.AdjustableBedConfigFlow()
        flow.hass = hass
        evidence, device = _fresh_gate("proxy", -55)
        monkeypatch.setattr(config_flow, "async_gate_connection", lambda *a, **kw: (evidence, device))
        monkeypatch.setattr("bleak_retry_connector.establish_connection", mock_establish_connection)
        report = await flow._probe_capabilities(ADDRESS, "auto", BED, jd_jingzao_selection=selection())
        assert not report.jd_jingzao_receiver_valid

    if cache_support:
        cached.clear_cache.assert_awaited_once()
        assert mock_establish_connection.await_count == 2
    else:
        cached.clear_cache.assert_not_awaited()
        mock_establish_connection.assert_awaited_once()
    cached.disconnect.assert_awaited_once()
    assert all(not attempt.kwargs["use_services_cache"] for attempt in mock_establish_connection.await_args_list)
    for client in (cached, fresh):
        client.start_notify.assert_not_awaited()
        client.write_gatt_char.assert_not_awaited()


@pytest.fixture
def bluez_transport():
    backend_type = pytest.importorskip("bleak.backends.bluezdbus.client").BleakClientBlueZDBus
    message_type = pytest.importorskip("dbus_fast").MessageType
    ok = SimpleNamespace(error_name=None, message_type=message_type.METHOD_RETURN, body=[])
    busy = SimpleNamespace(error_name="org.bluez.Error.InProgress")
    rejected = SimpleNamespace(
        error_name="org.bluez.Error.Failed", message_type=message_type.ERROR,
        body=["mock GATT rejection"],
    )

    def attach(client, tx, call):
        tx.obj = ("/org/bluez/hci0/dev_11_22_33_44_55_66/service0001/char0002",)
        backend = Mock(spec=backend_type, is_connected=True, _bus=SimpleNamespace(call=call))
        client._backend = backend

        async def unguarded_write(char, data, *, response):
            # The installed Bleak path reproduces the unguarded retry.
            await backend_type.write_gatt_char(backend, char, data, response)

        client.write_gatt_char.side_effect = unguarded_write

    return SimpleNamespace(attach=attach, ok=ok, busy=busy, rejected=rejected)


@pytest.mark.parametrize("response", [False, True])
@pytest.mark.parametrize("end", [
    "stop_before_reply", "stop_during_retry_wait", "duration", "lease", "replacement",
])
async def test_bluez_does_not_submit_a_late_busy_retry(
    hass, mock_coordinator_connected, mock_establish_connection, bluez_transport, response, end,
):
    entry = MockConfigEntry(domain=const.DOMAIN, data=selection())
    entry.add_to_hass(hass)
    client, tx, _ = receiver(write=("write",) if response else ("write-without-response",))
    replacement, _, _ = receiver()
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = client
    coordinator = AdjustableBedCoordinator(hass, entry)
    first_submitted = asyncio.Event()
    respond = asyncio.Event()
    busy_replied = asyncio.Event()
    frames = []
    mode = "request" if response else "command"

    async def call(message):
        assert message.member == "WriteValue"
        assert message.path == tx.obj[0]
        data, options = message.body
        assert options["type"].value == mode
        frames.append(data.hex())
        if len(frames) == 1:
            first_submitted.set()
            await respond.wait()
            busy_replied.set()
            return bluez_transport.busy
        return bluez_transport.ok

    bluez_transport.attach(client, tx, call)
    try:
        assert await coordinator.async_connect()
        duration = 60 if end == "duration" else 1000
        lease = HoldLease("card", 1, "head_up", 0.06) if end == "lease" else None
        with virtual_clock():
            active = asyncio.create_task(coordinator.async_execute_controller_command(
                lambda controller: controller.hold_control("head_up", duration),
                resource="motor:back", lease=lease,
            ))
            await first_submitted.wait()
            if end in {"duration", "lease"}:
                await asyncio.sleep(0.08)
            elif end == "stop_during_retry_wait":
                respond.set()
                await busy_replied.wait()
            if end in {"stop_before_reply", "stop_during_retry_wait", "replacement"}:
                stop = coordinator.admit_stop_command(current_link_only=True)
                assert not stop.done()
            else:
                stop = None
            if end == "replacement":
                coordinator._client = replacement
                coordinator._position_connection_generation += 1
            respond.set()
            outcome, *stop_outcome = await asyncio.gather(
                *((active, stop) if stop is not None else (active,)), return_exceptions=True
            )
        expected = [MOVES["move_head_up"]]
        if end == "replacement":
            assert stop_outcome and isinstance(stop_outcome[0], BedNotConnectedError)
        else:
            expected.append(STOP)
            assert outcome is None
            assert all(result is None for result in stop_outcome)
        assert frames == expected
        client.write_gatt_char.assert_not_awaited()
        replacement.write_gatt_char.assert_not_awaited()
    finally:
        respond.set()
        await coordinator.async_shutdown()


@pytest.mark.parametrize("fail_release", [False, True])
async def test_bluez_preserves_genuine_errors_on_the_original_link(bluez_transport, fail_release):
    client, tx, _ = receiver()
    coordinator, controller = controller_for(client)
    frames = []

    async def call(message):
        frame = message.body[0].hex()
        frames.append(frame)
        return bluez_transport.rejected if (frame == STOP) == fail_release else bluez_transport.ok

    bluez_transport.attach(client, tx, call)
    await subscribe(coordinator, controller)
    with virtual_clock(), pytest.raises(BleakDBusError, match="mock GATT rejection"):
        await controller.hold_control("head_up", 25)
    assert frames == [MOVES["move_head_up"], STOP]


async def test_bluez_bus_loss_keeps_jingzao_notification_error(bluez_transport):
    client, tx, _ = receiver()
    coordinator, controller = controller_for(client)
    call = AsyncMock(return_value=bluez_transport.ok)
    bluez_transport.attach(client, tx, call)
    await subscribe(coordinator, controller)
    client._backend._bus = None

    with virtual_clock(), pytest.raises(BedNotConnectedError) as error:
        await controller.hold_control("head_up", 50)

    assert error.value.translation_key == "jd_jingzao_notify"
    call.assert_not_awaited()


async def test_bluez_bus_loss_keeps_jingzao_error_and_skipped_frame(bluez_transport):
    client, tx, _ = receiver()
    coordinator, controller = controller_for(client)
    frame = bytes.fromhex(PRESETS["preset_flat"])

    async def call(message):
        assert bytes(message.body[0]) == frame
        client._backend._bus = None
        return bluez_transport.busy

    write = AsyncMock(side_effect=call)
    bluez_transport.attach(client, tx, write)
    await subscribe(coordinator, controller)
    context = CommandContext(
        scheduler_token=object(), cancel_event=coordinator.cancel_command,
        admitted_stop_epoch=0, intent_id="preset", kind=CommandKind.COMMAND,
        group_id=None, resources=frozenset({"*"}),
    )
    token = _CURRENT_COMMAND_CONTEXT.set(context)
    try:
        with virtual_clock(), pytest.raises(BedNotConnectedError) as error:
            await controller.write_command(frame)
        assert error.value.translation_key == "jd_jingzao_notify"
        assert (context.frames_written, context.frames_skipped) == (0, 1)
        write.assert_awaited_once()
        client.write_gatt_char.assert_not_awaited()
    finally:
        _CURRENT_COMMAND_CONTEXT.reset(token)


async def test_bluez_retries_an_eligible_busy_write_and_its_release(bluez_transport):
    client, tx, _ = receiver()
    coordinator, controller = controller_for(client)
    frames = []

    async def call(message):
        frame = message.body[0].hex()
        frames.append((round(clock.elapsed * 1000), frame))
        return bluez_transport.busy if len(frames) in {1, 3} else bluez_transport.ok

    bluez_transport.attach(client, tx, call)
    await subscribe(coordinator, controller)
    with virtual_clock() as clock:
        clock.begin_phase()
        await controller.hold_control("head_up", 50)
    assert frames == [
        (0, MOVES["move_head_up"]), (10, MOVES["move_head_up"]), (50, STOP), (60, STOP),
    ]


async def test_bluez_disconnected_writer_keeps_jingzao_error_and_counts_one_skip(bluez_transport):
    client, tx, _ = receiver()
    coordinator, controller = controller_for(client)
    call = AsyncMock()
    bluez_transport.attach(client, tx, call)
    await subscribe(coordinator, controller)
    client._backend._bus = None
    context = CommandContext(
        object(), coordinator.cancel_command, 0, "preset", CommandKind.COMMAND, None,
        frozenset({"*"}),
    )
    token = _CURRENT_COMMAND_CONTEXT.set(context)
    try:
        with pytest.raises(BedNotConnectedError) as exc:
            await controller.preset_flat()
    finally:
        _CURRENT_COMMAND_CONTEXT.reset(token)
    assert exc.value.translation_key == "jd_jingzao_notify"
    assert context.frames_skipped == 1
    assert context.frames_written == 0
    call.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(("latency", "expected", "release_at"), [
    (0.007, [0, 100, 200, 300, 400], 450),
    (0.14, [0, 200, 400], 540),
])
async def test_hold_skips_busy_ticks_and_waits_for_the_final_write(latency, expected, release_at):
    client, tx, _ = receiver()
    coordinator, controller = controller_for(client)
    frames = []

    async def write(char, data, *, response):
        frame = data.hex()
        assert char is tx
        frames.append((round(clock.elapsed * 1000), frame))
        if frame != STOP:
            await asyncio.sleep(latency)

    client.write_gatt_char.side_effect = write
    await subscribe(coordinator, controller)
    with virtual_clock() as clock:
        clock.begin_phase()
        await controller.hold_control("head_up", 450)
    assert frames == [(at, MOVES["move_head_up"]) for at in expected] + [(release_at, STOP)]
