"""Plus app setup, confirmed commands, and notification-backed alarm operations."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.config_entries import SOURCE_BLUETOOTH
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import _async_ensure_paired_device_registry, const
from custom_components.adjustable_bed.bed_traits import reads_positions
from custom_components.adjustable_bed.beds.richmat import avocado_plus, avocado_services, fixed
from custom_components.adjustable_bed.beds.richmat.avocado_plus import AvocadoPlusController
from custom_components.adjustable_bed.ble_diagnostics import REDACTED, BLEDiagnosticRunner
from custom_components.adjustable_bed.button import _button_entities_for
from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.paired_coordinator import (
    PairedBedCoordinator,
    entity_runtimes,
)
from custom_components.adjustable_bed.pairing import build_pair_entry_data
from custom_components.adjustable_bed.profile_id import resolve_profile_id
from custom_components.adjustable_bed.profiles import avocado_2
from custom_components.adjustable_bed.profiles import avocado_plus as app
from custom_components.adjustable_bed.select import _select_entities_for
from custom_components.adjustable_bed.sensor import _sensor_entities_for
from custom_components.adjustable_bed.services import async_register_services
from tests.error_helpers import raises_key
from tests.form_helpers import options_of, select_options
from tests.hold_lease_wire import virtual_clock
from tests.test_atlas_lift import ADDRESS, client_on, frames, packet_info, session_for
from tests.test_config_flow import _advance_only_progress, _patch_gate

FROZEN = json.loads((Path(__file__).parent / "fixtures/avocado_plus.json").read_text())
PLUS = const.BED_TYPE_AVOCADO_PLUS
CLOCK = bytes.fromhex("6e09010078")
RECORD = bytes.fromhex("6e200d0501020300071e5883a6")


def service(key, *properties):
    uuid, tx, rx = FROZEN["routes"][key]
    return SimpleNamespace(
        uuid=uuid,
        characteristics=[
            SimpleNamespace(uuid=tx, properties=["write", *properties], handle=2, descriptors=[]),
            SimpleNamespace(uuid=rx, properties=["notify"], handle=3, descriptors=[]),
        ],
    )


def emit(client, data):
    sender, notify = client.start_notify.await_args.args
    notify(sender, bytearray(data))


@pytest.mark.parametrize("term", ["QRRM", "COOL", "MPE_", "209A", "BED-"])
def test_packet_only_ambiguous_candidates(term):
    for name, expected in ((f"x{term}78", True), (term.lower(), False), (None, False)):
        result = detect_bed_type_detailed(packet_info(term, name))
        assert (PLUS in {result.bed_type, *(result.ambiguous_types or ())}) is expected
        if result.bed_type == PLUS:
            assert result.confidence < 0.7


@pytest.mark.parametrize("valid", (True, False))
async def test_plus_setup_uses_live_properties_and_owns_the_layout(
    hass, enable_custom_integrations, valid
):
    info = packet_info("Receiver", "xQRRM123")
    manager = hass.config_entries.flow
    chooser = await manager.async_init(
        const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info
    )
    assert PLUS in select_options(chooser, "bed_type_choice")
    confirm = await manager.async_configure(chooser["flow_id"], {"bed_type_choice": PLUS})
    settings = await manager.async_configure(confirm["flow_id"], {const.CONF_BED_TYPE: PLUS})
    assert settings["step_id"] == "finish_settings"
    gatt = service("w2")
    if not valid:
        gatt.characteristics[1].properties = ["indicate"]
    client = client_on(gatt)
    client.disconnect = AsyncMock()
    connect = AsyncMock(return_value=client)
    with (
        patch.object(AdjustableBedConfigFlow, "_verification_possible", return_value=True),
        _patch_gate("hci0", -53),
        patch("bleak_retry_connector.establish_connection", connect),
    ):
        result = await _advance_only_progress(
            hass, await manager.async_configure(settings["flow_id"], {})
        )
    assert connect.await_args.kwargs["use_services_cache"] is False
    client.write_gatt_char.assert_not_awaited()
    client.start_notify.assert_not_awaited()
    if not valid:
        (selector,) = result["data_schema"].schema.values()
        assert options_of(selector) == ["retry", "change_app"]
        assert "Avocado Plus" in result["description_placeholders"]["capabilities"]
        return
    entry = await manager.async_configure(result["flow_id"], {})
    assert entry["type"] is FlowResultType.CREATE_ENTRY
    data = entry["data"]
    assert resolve_profile_id(data) == PLUS
    assert data[const.CONF_MOTOR_COUNT] == 3 and data[const.CONF_HAS_MASSAGE]
    assert not reads_positions(data)


@pytest.mark.parametrize("route", FROZEN["routes"])
async def test_transports_and_startup(route):
    gatt = service(route, "write-without-response")
    client = client_on(gatt)
    ctrl = AvocadoPlusController(MagicMock(client=client, cancel_command=asyncio.Event()))
    with (
        virtual_clock(),
        patch.object(avocado_plus.dt_util, "now", return_value=datetime(2026, 12, 15, 6, 7, 8)),
    ):
        await ctrl.async_on_connect(session_for(ctrl, client))
    assert client.start_notify.await_args.args[0] is gatt.characteristics[1]
    assert all(
        call.args[0] is gatt.characteristics[0] and not call.kwargs["response"]
        for call in client.write_gatt_char.await_args_list
    )
    commands = FROZEN["commands"]
    assert [f.hex() for f in frames(client)] == [
        row[2 if route == "n1" else 3] for row in (*commands[:4], commands[37])
    ]


async def test_mixed_role_selection_and_early_release():
    first, last = service("n1"), service("w5")
    first.characteristics[1].properties = ["indicate"]
    last.characteristics[1].uuid = "non-nominal"
    client = client_on(first, last)
    cancel = asyncio.Event()
    ctrl = AvocadoPlusController(
        MagicMock(client=client, cancel_command=cancel, motor_pulse_count=2)
    )
    with virtual_clock():
        await ctrl.async_on_connect(session_for(ctrl, client))
        assert client.start_notify.await_args.args[0] is last.characteristics[1]
        client.write_gatt_char.reset_mock()
        holding = asyncio.create_task(ctrl.move_back_up())
        await asyncio.sleep(0.05)
        cancel.set()
        with pytest.raises(asyncio.CancelledError):
            await holding
    client.write_gatt_char.assert_awaited_once_with(
        first.characteristics[0], bytes.fromhex("6e01006edd"), response=True
    )
    first.characteristics[0].properties = last.characteristics[0].properties = [
        "write-without-response"
    ]
    with raises_key("avocado_gatt"):
        avocado_plus.select_link(client)


@pytest.fixture
async def runtime(hass, mock_coordinator_connected, mock_bleak_client, monkeypatch):
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="Plus",
        data={
            CONF_ADDRESS: ADDRESS,
            CONF_NAME: "Plus",
            const.CONF_BED_TYPE: PLUS,
            const.CONF_MOTOR_COUNT: 3,
            const.CONF_HAS_MASSAGE: True,
            const.CONF_MOTOR_PULSE_COUNT: 2,
            const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_IDLE,
        },
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator
    client = mock_bleak_client
    client.services = [service("w1")]
    client.write_gatt_char = AsyncMock()
    client.start_notify = AsyncMock()
    client.stop_notify = AsyncMock()
    monkeypatch.setattr(app, "MENU_DELAY_S", 0)

    async def fast_wait(operation, cancel):
        operation.close()
        await asyncio.sleep(0)
        if cancel.is_set():
            raise asyncio.CancelledError

    monkeypatch.setattr(app, "LONG_PRESS_S", 0)
    monkeypatch.setattr(app, "ALARM_REFRESH_S", 0)
    monkeypatch.setattr(fixed, "cancellable", fast_wait)
    await coordinator.async_prime_offline_controller()
    await async_register_services(hass)

    async def call(action, **fields):
        await hass.services.async_call(
            const.DOMAIN, action, {"device_id": ["bed"], **fields}, blocking=True
        )

    try:
        with patch(
            "custom_components.adjustable_bed.services._resolve_sided_targets",
            return_value=([(coordinator, "both")], []),
        ):
            assert isinstance(coordinator.capability_controller, AvocadoPlusController)
            assert await coordinator.async_connect()
            client.write_gatt_char.reset_mock()
            yield coordinator, client, call
    finally:
        await coordinator.async_shutdown()


async def test_ha_controls_confirm_saves_and_long_gestures(hass, runtime):
    coordinator, client, call = runtime
    ctrl = coordinator.controller
    assert [spec.key for spec in ctrl.motor_control_specs] == ["back", "legs", "lumbar"]
    assert not ctrl.position_number_specs and not ctrl.supports_single_address_pairing
    buttons = _button_entities_for(hass, coordinator)
    assert not any("music" in entity.unique_id for entity in buttons)
    for key, expected in {
        "program_memory_1": "6e01002b9a",
        "program_memory_2": "6e01002c9b",
        "avocado_save_anti_snore": "6e010069d8",
        "avocado_save_tv": "6e010064d3",
        "avocado_save_zero_g": "6e010066d5",
        "avocado_save_lounge": "6e010065d4",
        **{f"avocado_long_{key}": "6e0100006f" for key in ("flat", "10", "20", "30")},
    }.items():
        client.write_gatt_char.reset_mock()
        entity = next(b for b in buttons if b.unique_id.endswith(key))
        with raises_key("button_confirmation_required"):
            await entity.async_press()
        client.write_gatt_char.assert_not_awaited()
        await entity.async_press_confirmed(True)
        assert frames(client) == [bytes.fromhex(expected)]
    with raises_key("button_confirmation_required"):
        await call("save_preset", preset=2)
    await call("save_preset", preset=2, confirmed=True)
    assert frames(client)[-1].hex() == "6e01002c9b"
    timer = next(
        s for s in _select_entities_for(hass, coordinator) if s.unique_id.endswith("massage_timer")
    )
    assert timer.options == ["10 min", "20 min", "30 min"]
    timer.async_write_ha_state = MagicMock()
    await timer.async_select_option("20 min")
    assert frames(client)[-1].hex() == "6e010063d2"
    assert timer.current_option == "20 min"


async def test_only_consumed_events_survive_malformed_input_and_reconnect(hass, runtime):
    coordinator, client, call = runtime
    ctrl = coordinator.controller
    emit(client, bytes.fromhex("6e0e00037f6e160101866e90d13c00"))
    with patch.object(avocado_plus, "_REPLY_TIMEOUT", 0), raises_key("avocado_clock_missing"):
        await call("avocado_alarm", operation="list")
    emit(client, bytes.fromhex("6e2000"))
    with virtual_clock():
        emit(client, bytes.fromhex("6e4000"))
        await asyncio.sleep(0.501)
    emit(client, CLOCK + RECORD[:-1] + b"\x00")
    with raises_key("avocado_alarm_record"):
        ctrl.record_identity(3)
    emit(client, RECORD[:5])
    emit(
        client,
        RECORD[5:]
        + codec.record_20_len(6, 1, 2, (0, 1))
        + codec.record_20_len(6, 3, 3, (0, *b"Private")),
    )
    assert ctrl.protocol_diagnostics == {
        "clock_available": True,
        "music_available": True,
        "light_available": True,
        "anti_snore": True,
        "sleep_name_present": True,
    }
    clock = next(
        s for s in _sensor_entities_for(hass, coordinator) if s.unique_id.endswith("avocado_clock")
    )
    assert clock.native_value == "available"
    assert clock.extra_state_attributes["avocado_alarms"] == [
        {
            "slot": 3,
            "enabled": True,
            "hour": 7,
            "minute": 30,
            "wake_action": "tv",
            "weekdays": ["monday", "sunday"],
        }
    ]
    await ctrl.stop_notify()
    stale = client.start_notify.await_args.args
    await ctrl.start_notify()
    stale[1](stale[0], bytearray(CLOCK + RECORD))
    assert not ctrl.protocol_diagnostics and not coordinator.controller_state.get(
        avocado_plus.ALARMS
    )


async def _show_plus_probe(flow, progress):
    await progress["progress_task"]
    await flow.async_step_setup_progress()
    return await flow.async_step_verify_connection()


async def test_plus_wrong_transport_survives_inconclusive_retry(hass, monkeypatch):
    stale = service("w2")
    stale.characteristics[1].properties = ["indicate"]
    bad, good = client_on(stale), client_on(service("w1"))
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    monkeypatch.setattr(flow, "_verification_possible", lambda: True)
    connect = AsyncMock(side_effect=[bad, TimeoutError(), good])
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)

    with _patch_gate("hci0", -53):
        data = {CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: PLUS}
        result = await _show_plus_probe(flow, await flow._finish_with_verify(data, "Plus"))
        for _ in range(2):
            (selector,) = result["data_schema"].schema.values()
            assert options_of(selector) == ["retry", "change_app"]
            retry = await flow.async_step_verify_connection({"action": "retry"})
            result = await _show_plus_probe(flow, retry)
        accepted = await flow.async_step_verify_connection({"action": "finish"})
    assert accepted["type"] is FlowResultType.CREATE_ENTRY
    assert connect.await_count == 3


def _proxy_clients(monkeypatch, *clients):
    from aioesphomeapi.model import BluetoothProxyFeature

    for client in clients:
        client.address = ADDRESS
        client._connected_scanner.source = "proxy"
        client._backend._feature_flags = (
            BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING
        )
        client.clear_cache = AsyncMock(return_value=True)
        client.disconnect = AsyncMock(side_effect=lambda c=client: setattr(c, "is_connected", False))
    monkeypatch.setattr(
        "custom_components.adjustable_bed.bluetooth_transport.client_uses_esphome_proxy",
        lambda client: client in clients,
    )


@pytest.mark.parametrize("cleared", [False, True], ids=["cannot-clear", "reconnect-timeout"])
async def test_plus_failed_proxy_refresh_never_confirms_stale_link(hass, monkeypatch, cleared):
    stale = client_on(service("w1"))
    _proxy_clients(monkeypatch, stale)
    stale.clear_cache.return_value = cleared
    connect = AsyncMock(side_effect=[stale, TimeoutError()])
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    monkeypatch.setattr(flow, "_verification_possible", lambda: True)
    data = {CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: PLUS}
    with _patch_gate("hci0", -53):
        result = await _show_plus_probe(flow, await flow._finish_with_verify(data, "Plus"))
    report = flow.operation.result.payload
    assert not report.connected and report.avocado_transport_valid is None
    assert "could not refresh" in result["description_placeholders"]["capabilities"]
    (selector,) = result["data_schema"].schema.values()
    assert options_of(selector) == ["retry", "change_app"]
    assert connect.await_count == (2 if cleared else 1)
    stale.write_gatt_char.assert_not_awaited()
    stale.start_notify.assert_not_awaited()


@pytest.mark.parametrize("setup", [True, False])
@pytest.mark.parametrize("bed_type", [PLUS, const.BED_TYPE_AVOCADO_2])
async def test_plus_only_uses_refreshed_proxy_handles(
    hass, mock_coordinator_connected, mock_establish_connection, monkeypatch, setup, bed_type
):
    stale, fresh = client_on(), client_on(service("w1"))
    _proxy_clients(monkeypatch, stale, fresh)
    data = {CONF_ADDRESS: ADDRESS, CONF_NAME: "Plus", const.CONF_BED_TYPE: bed_type}
    if bed_type == const.BED_TYPE_AVOCADO_2:
        data[const.CONF_PROTOCOL_VARIANT] = "P4RN"
        monkeypatch.setattr(avocado_2, "PROBE_INTERVAL", 0)
    if setup:
        flow = AdjustableBedConfigFlow()
        flow.hass, flow.context = hass, {}
        monkeypatch.setattr(flow, "_verification_possible", lambda: True)
        connect = AsyncMock(side_effect=[stale, fresh])
        monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
        with _patch_gate("hci0", -53):
            await _show_plus_probe(flow, await flow._finish_with_verify(data, "Plus"))
            accepted = await flow.async_step_verify_connection({"action": "finish"})
        assert accepted["type"] is FlowResultType.CREATE_ENTRY
        fresh.write_gatt_char.assert_not_awaited()
    else:
        entry = MockConfigEntry(domain=const.DOMAIN, data=data)
        entry.add_to_hass(hass)
        coordinator = AdjustableBedCoordinator(hass, entry)
        monkeypatch.setattr(app, "MENU_DELAY_S", 0)
        connect = mock_establish_connection
        connect.side_effect = [stale, fresh]
        try:
            assert await coordinator.async_connect()
            fresh.start_notify.assert_awaited_once()
            assert fresh.write_gatt_char.await_count > 0
        finally:
            await coordinator.async_shutdown()
    assert [c.kwargs["use_services_cache"] for c in connect.await_args_list] == [False, False]
    stale.clear_cache.assert_awaited_once()
    stale.write_gatt_char.assert_not_awaited()
    stale.start_notify.assert_not_awaited()


async def test_plus_capture_attaching_mid_record_hides_the_tail(hass, runtime):
    coordinator, client, _ = runtime
    record = codec.record_20_len(6, 3, 2, (0, *b"Private"))
    for split in range(1, len(record)):
        emit(client, record[:split])
        capture = BLEDiagnosticRunner(hass, ADDRESS, coordinator=coordinator)
        capture._client = client
        capture._using_coordinator_connection = True
        await capture._subscribe_to_notifications([])
        try:
            emit(client, record[split:])
            emit(client, CLOCK)
            await asyncio.gather(*capture._background_tasks)
        finally:
            await capture._unsubscribe_from_notifications([])
        tail, clock = capture._notifications
        assert tail.data_hex == REDACTED
        assert clock.data_hex == CLOCK.hex()
        (saved,) = capture._notification_payloads.values()
        assert list(saved) == [bytes(len(record) - split), CLOCK]


async def test_raw_capture_hides_private_record_fragments(hass):
    for message in (
        codec.record_20_len(6, 3, 2, (0, *b"Private")),
        bytes.fromhex("6e200f0501030301071e0083010457"),
    ):
        for split in range(1, len(message)):
            capture = BLEDiagnosticRunner(hass, ADDRESS)
            for data in (CLOCK + message[:split], message[split:], CLOCK):
                await capture._handle_notification("any-notifier", data)
            first, second, third = capture._notifications
            if split >= 5:
                assert first.data_hex == REDACTED
            assert second.data_hex == REDACTED
            assert third.data_hex == CLOCK.hex()


@pytest.fixture
async def sequential_pair(hass, runtime):
    left, client, call = runtime
    data = {**left.entry.data, CONF_ADDRESS: "AA:BB:CC:DD:EE:31", CONF_NAME: "Right"}
    entry = MockConfigEntry(domain=const.DOMAIN, title="Right", data=data)
    entry.add_to_hass(hass)
    right = AdjustableBedCoordinator(hass, entry)
    await right.async_prime_offline_controller()
    parent = MockConfigEntry(
        domain=const.DOMAIN, data=build_pair_entry_data(left.entry.data, data, name="Plus")
    )
    parent.add_to_hass(hass)
    pair = PairedBedCoordinator(
        hass,
        parent,
        {"left": left, "right": right},
        connection_mode=const.PAIR_CONNECTION_MODE_SEQUENTIAL,
    )
    try:
        yield left, client, call, pair
    finally:
        await pair.async_shutdown()


@pytest.mark.parametrize("via", ["service", "fallback", "button", "button_during_write"])
async def test_listing_collects_each_sequential_side_without_reusing_it_for_edits(
    hass, sequential_pair, monkeypatch, via
):
    left, client, call, pair = sequential_pair
    right = pair.children["right"]
    if via == "fallback":
        pair._connection_mode = const.PAIR_CONNECTION_MODE_AUTO
        original = avocado_services._preflight_each

        async def fallback_after_check(*args, **kwargs):
            result = await original(*args, **kwargs)
            pair._adopt_connection_mode(const.PAIR_CONNECTION_MODE_SEQUENTIAL)
            return result

        monkeypatch.setattr(avocado_services, "_preflight_each", fallback_after_check)
    query = bytes.fromhex("6e2008050100009c")
    emit(client, CLOCK)
    slots = iter([3, 6])

    async def reply(_tx, frame, **_kwargs):
        if frame.startswith(bytes.fromhex("6e200d080301")):
            emit(client, CLOCK)
        if frame == query:
            slot = next(slots)
            record = codec.record_20_len(5, 1, 2, (slot, 0, 7, 30, 88, 1))
            if via == "button_during_write":
                emit(client, record)
            else:
                asyncio.get_running_loop().call_later(0.1, emit, client, record)

    client.write_gatt_char.side_effect = reply
    with (
        patch(
            "custom_components.adjustable_bed.services._resolve_sided_targets",
            return_value=([(pair, "both")], []),
        ),
        virtual_clock(),
    ):
        if via.startswith("button"):
            _async_ensure_paired_device_registry(hass, pair.entry, pair)
            for runtime in entity_runtimes(pair):
                refresh = next(
                    button
                    for button in _button_entities_for(hass, runtime)
                    if button.unique_id.endswith("avocado_refresh_alarms")
                )
                await refresh.async_press()
        else:
            await call("avocado_alarm", operation="list")
        await call("goto_preset", preset=1)
    assert frames(client).count(query) == 2
    for child, slot in ((left, 3), (right, 6)):
        assert child.last_disconnect_reason == "sequential_switch"
        sensor = next(
            s for s in _sensor_entities_for(hass, child) if s.unique_id.endswith("avocado_clock")
        )
        assert [r["slot"] for r in sensor.extra_state_attributes["avocado_alarms"]] == [slot]
    client.write_gatt_char.side_effect = None
    await left.async_connect()
    emit(client, CLOCK)
    with raises_key("avocado_alarm_record"):
        left.controller.record_identity(3)


@pytest.mark.parametrize("during_write", [True, False])
async def test_sequential_delete_collects_the_refreshed_list(sequential_pair, during_write):
    left, client, call, pair = sequential_pair
    stale = codec.record_20_len(5, 1, 2, (4, 0, 7, 30, 88, 1))
    remaining = codec.record_20_len(5, 1, 2, (6, 0, 7, 30, 88, 1))
    emit(client, CLOCK + RECORD + stale + remaining)

    async def reply(_tx, frame, **_kwargs):
        if frame == bytes.fromhex("6e2008050100009c"):
            if during_write:
                emit(client, remaining)
            else:
                asyncio.get_running_loop().call_later(0.1, emit, client, remaining)

    client.write_gatt_char.side_effect = reply
    with (
        patch(
            "custom_components.adjustable_bed.services._resolve_sided_targets",
            return_value=([(pair, "left")], []),
        ),
        virtual_clock(),
    ):
        await call("avocado_alarm", operation="delete_and_refresh", slot=3, confirmed=True)
    assert [f.hex() for f in frames(client)] == ["6e200805020103a1", "6e2008050100009c"]
    assert left.last_disconnect_reason == "sequential_switch"
    assert [r["slot"] for r in left.controller_state[avocado_plus.ALARMS]] == [6]


@pytest.mark.parametrize(
    ("action", "fields", "expected"),
    [
        ("avocado_alarm", {"operation": "delete", "confirmed": True}, "6e200805020103a1"),
        (
            "avocado_alarm",
            {"operation": "disable", "confirmed": True},
            "6e200d0501010300071e5882a4",
        ),
        ("set_alarm", {"enabled": False}, "6e200d0501010300071e5882a4"),
    ],
)
async def test_sequential_alarm_uses_one_checked_receiver_session(
    sequential_pair, action, fields, expected
):
    left, client, call, pair = sequential_pair
    emit(client, CLOCK)

    async def reply(_tx, frame, **_kwargs):
        if frame == bytes.fromhex("6e2008050100009c"):
            asyncio.get_running_loop().call_soon(emit, client, RECORD)

    client.write_gatt_char.side_effect = reply
    with (
        patch("custom_components.adjustable_bed.services._resolve_sided_targets") as resolve,
        patch.object(left, "async_connect", AsyncMock(return_value=True)) as connect,
        patch.object(left, "async_ensure_connected", AsyncMock(return_value=True)),
    ):
        resolve.return_value = ([(pair, "both")], [])
        with raises_key("single_command_target_required"):
            await call(action, slot=3, **fields)
        client.write_gatt_char.assert_not_awaited()
        resolve.return_value = ([(pair, "left")], [])
        await call(action, side="left", slot=3, **fields)
        connect.assert_awaited_once()
        assert [frame.hex() for frame in frames(client)] == ["6e2008050100009c", expected]
        assert left.last_disconnect_reason == "sequential_switch"


async def test_edit_all_six_wake_actions_and_disable_preserves_schedule(runtime):
    _, client, call = runtime
    emit(client, CLOCK)
    for i, wake in enumerate(("tv", "anti_snore", "zero_g", "lounge", "memory_1", "memory_2")):
        emit(client, RECORD)
        fields = {
            "enabled": True,
            "time": "07:30",
            "slot": 3,
            "wake_action": wake,
            "weekdays": ["monday", "wednesday", "friday"],
        }
        if wake.startswith("memory"):
            with raises_key("alarm_confirmation_required"):
                await call("set_alarm", **fields)
            fields["confirm_custom_position"] = True
        client.write_gatt_char.reset_mock()
        await call("set_alarm", **fields)
        assert [f.hex() for f in frames(client)] == [
            FROZEN["commands"][40 + i][3],
            "6e2008050100009c",
        ]
    emit(client, RECORD)
    await call("set_alarm", enabled=False, slot=3)
    assert frames(client)[-1] == codec.record_20_len(5, 1, 1, (3, 0, 7, 30, 88, 0x82))


async def test_add_first_free_until_full_and_delete_from_both_pages(runtime):
    _, client, call = runtime
    emit(client, CLOCK)

    def report(slot):
        emit(client, codec.record_20_len(5, 1, 2, (slot, 0, 7, 30, 88, 1)))

    for slot in range(1, 8):
        report(slot)
    await call("avocado_alarm", operation="delete", slot=3, confirmed=True)
    await call("set_alarm", enabled=True, time="07:30", wake_action="tv")
    assert frames(client)[1] == codec.record_20_len(5, 1, 1, (3, 0, 7, 30, 88, 1))
    with raises_key("richmat_repeat_alarm_full"):
        await call("set_alarm", enabled=True, time="07:30", wake_action="tv")
    for operation in ("delete", "delete_and_refresh"):
        report(3)
        client.write_gatt_char.reset_mock()
        with raises_key("button_confirmation_required"):
            await call("avocado_alarm", operation=operation, slot=3)
        await call("avocado_alarm", operation=operation, slot=3, confirmed=True)
        expected = ["6e200805020103a1"]
        if operation == "delete_and_refresh":
            expected.append("6e2008050100009c")
        assert [f.hex() for f in frames(client)] == expected


async def test_switches_preserve_type_and_omit_private_tails(runtime):
    _, client, call = runtime
    emit(client, CLOCK)
    for action, row, _, literal in FROZEN["commands"][46:]:
        kind, mode = row["type"], row["mode"]
        tail = (1, 4) if kind or mode == 255 else ()
        emit(
            client,
            codec.record_20_len(
                5, 1, 3, (7, kind, 23, 59, 99 if kind else mode, int(not row["enabled"]), *tail)
            ),
        )
        await call("avocado_alarm", operation=action.split()[0].lower(), slot=7, confirmed=True)
        assert frames(client)[-1].hex() == literal


async def test_refresh_invalidates_an_earlier_selection(runtime):
    coordinator, client, call = runtime
    ctrl = coordinator.controller
    emit(client, CLOCK + RECORD)
    first = ctrl.record_identity(3)
    await call("avocado_alarm", operation="list")
    assert not coordinator.controller_state.get(avocado_plus.ALARMS)
    emit(client, bytes.fromhex("6e200f0501030301071e0083010457"))
    with raises_key("avocado_alarm_record"):
        await ctrl.change_alarm("delete", first)
    assert frames(client) == [bytes.fromhex("6e2008050100009c")]


async def test_unreported_slots_require_an_explicit_confirmed_target(runtime):
    _, client, call = runtime
    emit(client, CLOCK)
    request = {"enabled": True, "time": "07:30", "wake_action": "tv"}
    with raises_key("avocado_confirm_slot"):
        await call("set_alarm", **request)
    with raises_key("avocado_confirm_slot"):
        await call("set_alarm", **request, confirm_slot_overwrite=True)
    with patch.object(avocado_plus, "_REPLY_TIMEOUT", 0), raises_key("avocado_confirm_slot"):
        await call("set_alarm", slot=1, **request)
    assert frames(client) == [bytes.fromhex("6e2008050100009c")]
    emit(client, codec.record_20_len(5, 1, 2, (1, 0, 8, 30, 88, 1)))
    await call("set_alarm", slot=2, confirm_slot_overwrite=True, **request)
    assert frames(client)[-2] == codec.record_20_len(5, 1, 1, (2, 0, 7, 30, 88, 1))


async def test_idle_reconnect_waits_for_clock_and_selected_slot(runtime, monkeypatch):
    coordinator, client, call = runtime
    await coordinator.async_disconnect("idle")
    client.write_gatt_char.reset_mock()

    async def reply(_tx, frame, **_kwargs):
        if frame.startswith(bytes.fromhex("6e200d080301")):
            asyncio.get_running_loop().call_soon(emit, client, CLOCK)
        if frame == bytes.fromhex("6e2008050100009c"):
            asyncio.get_running_loop().call_soon(emit, client, RECORD)

    prepare = AvocadoPlusController.prepare_record

    async def prepare_with_later_report(controller, slot):
        selected = await prepare(controller, slot)
        # Another answer to the same list query arrives before dispatch.
        emit(client, codec.record_20_len(5, 1, 2, (4, 0, 9, 30, 88, 1)))
        return selected

    monkeypatch.setattr(AvocadoPlusController, "prepare_record", prepare_with_later_report)
    client.write_gatt_char.side_effect = reply
    await call("avocado_alarm", operation="disable", slot=3, confirmed=True)
    assert frames(client)[-2:] == [
        bytes.fromhex("6e2008050100009c"),
        codec.record_20_len(5, 1, 1, (3, 0, 7, 30, 88, 0x82)),
    ]


async def test_failed_mutation_keeps_record_and_success_preserves_inflight_report():
    client = client_on(service("w2"))
    ctrl = AvocadoPlusController(MagicMock(client=client, cancel_command=asyncio.Event()))
    with virtual_clock():
        await ctrl.async_on_connect(session_for(ctrl, client))
    emit(client, CLOCK + RECORD)
    identity = ctrl.record_identity(3)
    client.write_gatt_char.side_effect = BleakError("rejected")
    with pytest.raises(BleakError):
        await ctrl.change_alarm("disable", identity)
    assert ctrl.record_identity(3) == identity
    updated = codec.record_20_len(5, 1, 3, (3, 0, 7, 30, 88, 0x82))
    client.write_gatt_char.side_effect = lambda *_args, **_kwargs: emit(client, updated)
    await ctrl.change_alarm("disable", identity)
    with raises_key("avocado_alarm_record"):
        await ctrl.change_alarm("delete", identity)
    await ctrl.change_alarm("enable", ctrl.record_identity(3))
    assert frames(client)[-1] == codec.record_20_len(5, 1, 1, (3, 0, 7, 30, 88, 0x83))


async def test_raw_capture_scopes_filter_to_matching_services(hass):
    capture = BLEDiagnosticRunner(hass, ADDRESS)
    gatt = service("w1")
    gatt.characteristics[1].uuid = "unexpected-notifier"
    unrelated = service("w2")
    unrelated.uuid = "unrelated-service"
    capture._client = client_on(gatt, unrelated)
    message = codec.record_20_len(6, 3, 2, (0, *b"Private"))
    await capture._handle_notification("unexpected-notifier", message)
    await capture._handle_notification(unrelated.characteristics[1].uuid, message)
    assert [event.data_hex for event in capture._notifications] == [REDACTED, message.hex()]
    assert capture._notification_payloads["unexpected-notifier"][-1] == bytes(len(message))
    assert capture._notification_payloads[unrelated.characteristics[1].uuid][-1] == message


async def test_late_clock_and_record_are_awaited_on_the_starting_session():
    client = client_on(service("w2"))
    ctrl = AvocadoPlusController(MagicMock(client=client, cancel_command=asyncio.Event()))
    with virtual_clock():
        await ctrl.async_on_connect(session_for(ctrl, client))
        loop = asyncio.get_running_loop()
        loop.call_later(0.04, emit, client, CLOCK)
        loop.call_later(0.6, emit, client, RECORD)
        assert await ctrl.prepare_record(3) == ctrl.record_identity(3)
        assert frames(client)[-1] == bytes.fromhex("6e2008050100009c")
