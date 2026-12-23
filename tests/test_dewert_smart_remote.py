"""Frozen DEWERT app vectors and mocked HA transport and control checks."""

from __future__ import annotations

import asyncio
import json
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aioesphomeapi.core import APIConnectionError, BluetoothGATTAPIError
from aioesphomeapi.model import BluetoothGATTError, BluetoothProxyFeature
from bleak.exc import BleakError
from bleak_esphome.backend.client import ESPHomeClient
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr

from custom_components.adjustable_bed import config_flow, const
from custom_components.adjustable_bed.beds.dewert_smart_remote import (
    INFO_SERVICE,
    DewertSmartRemoteController,
    qualify_receiver,
)
from custom_components.adjustable_bed.codec import okin_nframe as codec
from custom_components.adjustable_bed.command_scheduler import CommandOutcome, HoldLease
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.errors import BedCommandFailedError, BedNotConnectedError
from custom_components.adjustable_bed.profiles import dewert_smart_remote as app
from custom_components.adjustable_bed.services import MIN_CAPTURE_DURATION, async_register_services
from scripts import wire_inputs
from scripts.wire_snapshot import FakeServices
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _fresh_gate
from tests.test_jd_jingzao import bluez_transport as bluez_transport
from tests.test_okin_family_flow import ADDRESS, entry_for, finish_check
from tests.test_vibradorm_family_flow import bluetooth_patches

_FIXTURES = Path(__file__).with_name("fixtures")
VECTORS = json.loads((_FIXTURES / "dewert_smart_remote_vectors.json").read_bytes())
TABLES = wire_inputs.layouts()
FULL_LAYOUT = "bed 4mot 10 buttons"
MOTION = ("back", "legs", "combined", "bed_height", "chair")


def peer(variant="P1A", *, malformed=False, unrelated_marker=False):
    layout = TABLES[f"dewert_smart_remote:{variant.lower()}"]
    services = {uuid: list(chars) for uuid, chars in layout["services"].items()}
    if malformed:
        services[codec.SERVICE_UUID].remove(codec.STATUS_UUID)
        services[INFO_SERVICE] = [codec.STATUS_UUID]
    if unrelated_marker:
        services[INFO_SERVICE] = [codec.REVISION_SELECTOR_UUID]
    properties = dict(layout["properties"])
    information = {
        f"0000{row['characteristic']}-0000-1000-8000-00805f9b34fb": bytes.fromhex(row["input_bytes"])
        for row in VECTORS["dis_responses"]
    }
    if variant == "P1B":
        services[INFO_SERVICE] = list(information)
        properties.update(dict.fromkeys(information, ["read"]))
    client = SimpleNamespace(
        address=ADDRESS, is_connected=True,
        services=FakeServices({"services": services, "properties": properties}),
        write_gatt_char=AsyncMock(), start_notify=AsyncMock(), stop_notify=AsyncMock(),
        read_gatt_char=AsyncMock(side_effect=lambda char: information[char.uuid]),
    )

    async def disconnect():
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    return client


def session(coordinator):
    client = coordinator.client
    return SimpleNamespace(
        address=ADDRESS, client=client,
        is_current=lambda: coordinator.client is client and client.is_connected,
        store_device_info=MagicMock(),
    )


def written(client):
    return [(call.args[0].uuid, call.args[1].hex(), call.kwargs["response"])
            for call in client.write_gatt_char.call_args_list]


def vector(value):
    return bytes.fromhex(value).hex()


def test_both_shared_encoders_and_exact_app_direction_words():
    for mask, row in zip(
        (app.PROFILE.keys[f"{motor}_{direction}"] for motor in MOTION for direction in ("up", "down")),
        VECTORS["control_rows"][:10], strict=True,
    ):
        assert mask == row[2]
    for _, _, mask, _, p1a, p1b in VECTORS["control_rows"]:
        assert codec.gateway_frame(mask) == bytes.fromhex(p1a)
        assert codec.frame(mask) == bytes.fromhex(p1b)
    for variant, encode in (("P1A", codec.gateway_frame), ("P1B", codec.frame)):
        assert encode(0) == bytes.fromhex(VECTORS["release"][variant])
        assert encode(0x11) == bytes.fromhex(VECTORS["compose"][variant])
    assert bytes.fromhex(VECTORS["poll"]["P1B"]) == app.FEEDBACK_REQUEST


def test_feedback_uses_dewert_parser_and_leaves_range_an_opaque_value():
    for row in VECTORS["feedback"]:
        assert app.decode_feedback(
            bytes.fromhex(row["input_bytes"]), plain=row["variant"] == "P1B",
            mask=row["start_mask"], status=row["start_status"],
        ) == (row["end_mask"], row["end_status"]), row["id"]
    assert app.decode_range(bytes.fromhex(VECTORS["cs_response"]["input_bytes"])) == -8


def test_marker_and_notify_role_are_scoped_to_the_control_service():
    for variant, plain in (("P1A", False), ("P1B", True)):
        client = peer(variant, unrelated_marker=not plain)
        link = qualify_receiver(client, ADDRESS, is_current=lambda: True)
        assert link.plain is plain
    with pytest.raises(BedNotConnectedError):
        qualify_receiver(peer(malformed=True), ADDRESS, is_current=lambda: True)


@pytest.mark.parametrize("valid_receiver", [True, False])
async def test_manual_app_selection_requires_owner_and_fresh_roles(
    hass, enable_custom_integrations, valid_receiver,
):
    client = peer(malformed=not valid_receiver)
    manager = hass.config_entries.flow
    with ExitStack() as stack:
        establish = bluetooth_patches(stack, client)
        stack.enter_context(patch(
            "custom_components.adjustable_bed.config_flow.get_discovered_service_info", return_value=[],
        ))
        stack.enter_context(patch.object(AdjustableBedConfigFlow, "_verification_possible", return_value=False))
        stack.enter_context(patch("custom_components.adjustable_bed.async_setup_entry", new=AsyncMock(return_value=True)))
        result = await manager.async_init(const.DOMAIN, context={"source": SOURCE_USER})
        flow_id = result["flow_id"]
        await manager.async_configure(flow_id, {CONF_ADDRESS: "select_by_app"})
        await manager.async_configure(flow_id, {const.CONF_BED_TYPE: "DEWERT smart remote"})
        result = await manager.async_configure(flow_id, {CONF_ADDRESS: ADDRESS})
        assert result["step_id"] == "profile_questions"
        choices = {
            const.CONF_PROTOCOL_VARIANT: "bed 1mot 2 buttons",
            const.CONF_HAS_LAMP: False,
            const.CONF_HAS_LIGHT: True,
        }
        result = await manager.async_configure(flow_id, {
            **choices, const.CONF_DEWERT_SMART_REMOTE_RECEIVER: "AA:00:00:00:00:01",
        })
        assert result["errors"] == {
            const.CONF_DEWERT_SMART_REMOTE_RECEIVER: "dewert_smart_remote_confirmation_required",
        }
        establish.assert_not_called()
        result = await manager.async_configure(flow_id, {
            **choices, const.CONF_DEWERT_SMART_REMOTE_RECEIVER: ADDRESS,
        })
        assert result["step_id"] == "finish_settings"
        result = await manager.async_configure(flow_id, {CONF_NAME: "Bed"})
        result = await finish_check(hass, result)
        assert result["step_id"] == "verify_connection"
        assert establish.await_args.kwargs["use_services_cache"] is False
        client.write_gatt_char.assert_not_called()
        client.start_notify.assert_not_called()
        if valid_receiver:
            result = await manager.async_configure(flow_id, {})
            assert result["type"] is FlowResultType.CREATE_ENTRY
            assert result["data"][const.CONF_DEWERT_SMART_REMOTE_RECEIVER] == ADDRESS
            assert result["data"][const.CONF_MOTOR_COUNT] == 1
            assert result["data"][const.CONF_HAS_LAMP] is False
            assert result["data"][const.CONF_HAS_LIGHT] is True
        else:
            assert result["data_schema"].schema["action"].config["options"] == ["retry", "change_app"]
            assert not hass.config_entries.async_entries(const.DOMAIN)
            manager.async_abort(flow_id)


@pytest.mark.parametrize("variant", ["P1A", "P1B"])
async def test_timed_move_delivers_lift_and_release_on_the_qualified_link(hass, monkeypatch, variant):
    entry = entry_for(hass, {
        const.CONF_BED_TYPE: const.BED_TYPE_DEWERT_SMART_REMOTE,
        const.CONF_PROTOCOL_VARIANT: "bed 2-3mot 4 buttons",
        const.CONF_DEWERT_SMART_REMOTE_RECEIVER: ADDRESS,
    })
    coordinator = AdjustableBedCoordinator(hass, entry)
    client = peer(variant)
    coordinator._client = client
    controller = DewertSmartRemoteController(coordinator, "bed 2-3mot 4 buttons")
    coordinator._controller = controller
    monkeypatch.setattr(coordinator, "async_ensure_connected", AsyncMock(return_value=True))
    monkeypatch.setattr(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        lambda *_: ([(coordinator, "both")], []),
    )
    await async_register_services(hass)
    with virtual_clock():
        try:
            await controller.async_on_connect(session(coordinator))
            client.write_gatt_char.reset_mock()
            assert tuple(spec.key for spec in controller.motor_control_specs) == ("back", "bed_height")
            await hass.services.async_call(const.DOMAIN, "timed_move", {
                "device_id": ["bed"], "motor": "bed_height", "direction": "up", "duration_ms": 100,
            }, blocking=True)
            response = variant == "P1B"
            lift = vector(VECTORS["control_rows"][6][5 if response else 4])
            zero = vector(VECTORS["release"][variant])
            assert written(client) == (
                [(codec.WRITE_UUID, lift, response)] * 3
                + [(codec.WRITE_UUID, zero, response)] * 11
            )
        finally:
            await controller.stop_keepalive()


async def test_reconnect_discards_old_release_and_feedback_schedule(hass):
    entry = entry_for(hass, {const.CONF_BED_TYPE: const.BED_TYPE_DEWERT_SMART_REMOTE})
    coordinator = AdjustableBedCoordinator(hass, entry)
    old, new = peer("P1B"), peer("P1A")
    coordinator._client = old
    controller = DewertSmartRemoteController(coordinator, FULL_LAYOUT)
    with virtual_clock():
        try:
            await controller.async_on_connect(session(coordinator))
            assert written(old) == [
                (codec.SETTINGS_WRITE_UUID, "0102", True),
                (codec.WRITE_UUID, "0004", True),
            ]
            [cs, main] = old.start_notify.call_args_list
            assert [cs.args[0].uuid, main.args[0].uuid] == [codec.SETTINGS_NOTIFY_UUID, codec.STATUS_UUID]
            assert len(old.read_gatt_char.call_args_list) == 6
            cs.args[1](cs.args[0], bytearray.fromhex(VECTORS["cs_response"]["input_bytes"]))
            assert controller.protocol_diagnostics["range_display"] == -8
            assert controller.protocol_diagnostics["device_information"] == {
                "manufacturer": "A01", "model": "A02", "hardware": "A04",
                "firmware": "A05", "software": "A06",
            }
            await asyncio.sleep(1)
            main.args[1](main.args[0], bytearray.fromhex("02060081"))
            await asyncio.sleep(1.01)
            assert len(written(old)) == 2
            await asyncio.sleep(1)
            assert written(old)[-1] == (codec.WRITE_UUID, "0004", True)
            assert controller.protocol_diagnostics["indicator_mask"] == 0x81

            old.write_gatt_char.reset_mock()
            active = asyncio.create_task(controller.hold_control("back_up", 3000))
            await asyncio.sleep(0.01)
            assert written(old) == [(codec.WRITE_UUID, "040200000001", True)] * 2
            old.is_connected = False
            controller.on_disconnect()
            coordinator._client = new
            await controller.async_on_connect(session(coordinator))
            main.args[1](main.args[0], bytearray.fromhex("02060081"))
            with pytest.raises(BedNotConnectedError):
                await active
            await asyncio.sleep(3)
            assert controller.protocol_diagnostics["indicator_mask"] == 0
            new.write_gatt_char.assert_not_called()
        finally:
            await controller.stop_keepalive()


async def test_cancel_before_first_refresh_sends_the_extra_neutral_tick():
    client = peer()
    cancel = asyncio.Event()
    coordinator = MagicMock(client=client, cancel_command=cancel)
    controller = DewertSmartRemoteController(coordinator, FULL_LAYOUT)
    await controller.async_on_connect(session(coordinator))

    def stop_after_first(_char, _data, **_options):
        cancel.set()

    client.write_gatt_char.side_effect = stop_after_first
    with virtual_clock():
        await controller.hold_control("chair_down", 1000)

    assert written(client) == [
        (codec.WRITE_UUID, vector(VECTORS["control_rows"][9][4]), False),
    ] + [(codec.WRITE_UUID, vector(VECTORS["release"]["P1A"]), False)] * 12


@pytest.fixture
async def public_motion(hass, monkeypatch):
    entry = entry_for(hass, {
        const.CONF_BED_TYPE: const.BED_TYPE_DEWERT_SMART_REMOTE,
        const.CONF_PROTOCOL_VARIANT: FULL_LAYOUT,
        const.CONF_DEWERT_SMART_REMOTE_RECEIVER: ADDRESS,
        const.CONF_CONNECTION_MODE: "always",
    })
    coordinator = AdjustableBedCoordinator(hass, entry)
    client = peer("P1B")
    client._backend = MagicMock(spec=ESPHomeClient)
    controller = DewertSmartRemoteController(coordinator, FULL_LAYOUT)
    coordinator._client = client
    coordinator._controller = controller
    coordinator._link_ready = True
    monkeypatch.setattr(coordinator, "async_ensure_connected", AsyncMock(return_value=True))
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator
    entry._async_set_state(hass, ConfigEntryState.LOADED, None)
    registry = dr.async_get(hass)
    device = registry.async_get_or_create(config_entry_id=entry.entry_id, identifiers={(const.DOMAIN, ADDRESS)})
    await async_register_services(hass)

    async def move():
        await hass.services.async_call(const.DOMAIN, "timed_move", {
            "device_id": device.id, "motor": "back", "direction": "up", "duration_ms": 100,
        }, blocking=True)

    with virtual_clock() as clock:
        await controller.async_on_connect(session(coordinator))
        client.write_gatt_char.reset_mock()
        try:
            yield coordinator, controller, client, move, clock
        finally:
            await coordinator.async_shutdown()


async def test_support_bundle_preserves_live_feedback_and_polling(
    hass, enable_custom_integrations, public_motion, monkeypatch, tmp_path,
):
    coordinator, controller, client, _, _ = public_motion
    device = dr.async_get(hass).async_get_device_by_identifier(
        (const.DOMAIN, ADDRESS), coordinator.entry.entry_id,
    )
    assert device is not None
    assert coordinator.is_connected and coordinator.disable_angle_sensing
    subscriptions = {
        call.args[0].uuid: call.args for call in client.start_notify.call_args_list
    }
    assert set(subscriptions) == {codec.STATUS_UUID, codec.SETTINGS_NOTIFY_UUID}
    saved = MagicMock(return_value=tmp_path / "bundle.json")
    monkeypatch.setattr("custom_components.adjustable_bed.support_bundle.save_support_bundle", saved)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.services.register_download",
        lambda *_: "/api/adjustable_bed/bundle.json",
    )

    def receive(uuid, payload):
        characteristic, receive_notification = subscriptions[uuid]
        receive_notification(characteristic, bytearray.fromhex(payload))

    attach = coordinator.set_raw_notify_callback

    def attach_and_receive(callback):
        attach(callback)
        if callback is not None:
            receive(codec.STATUS_UUID, "02060001")
            receive(codec.SETTINGS_NOTIFY_UUID, "0103f8")

    monkeypatch.setattr(coordinator, "set_raw_notify_callback", attach_and_receive)
    await hass.services.async_call(const.DOMAIN, "generate_support_bundle", {
        "device_id": device.id, "capture_duration": MIN_CAPTURE_DURATION, "include_logs": False,
    }, blocking=True)

    saved.assert_called_once()
    report = saved.call_args.args[1]
    assert {(frame["characteristic"], frame["data_hex"]) for frame in report["notifications"]} == {
        (codec.STATUS_UUID, "02060001"), (codec.SETTINGS_NOTIFY_UUID, "0103f8"),
    }
    assert client.start_notify.await_count == 2
    assert coordinator.client is client and coordinator.is_connected

    receive(codec.STATUS_UUID, "02060080")
    receive(codec.SETTINGS_NOTIFY_UUID, "010307")
    assert controller.protocol_diagnostics["indicator_mask"] == 0x81
    assert controller.protocol_diagnostics["range_display"] == 7
    client.stop_notify.assert_not_awaited()
    assert written(client) and set(written(client)) == {(codec.WRITE_UUID, "0004", True)}
    client.write_gatt_char.reset_mock()
    await asyncio.sleep(app.POLL_SECONDS + 0.01)
    assert written(client) == [(codec.WRITE_UUID, "0004", True)]


async def test_final_admission_rejects_expired_lease_before_any_frame(public_motion, monkeypatch):
    coordinator, controller, client, _, _ = public_motion
    # Simulate the scheduler callback running late. Public hold actions have a
    # 100 ms minimum, so admit the review's 50 ms lease at the coordinator.
    monkeypatch.setattr(coordinator.command_scheduler, "_arm_lease_timer", lambda _: None)
    async with controller._ble_lock:
        movement = asyncio.create_task(coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.hold_control("back_up", 100),
            lease=HoldLease(owner="card", generation=1, action="back_up", duration_s=0.050),
        ))
        await asyncio.sleep(0.096)
    await movement
    client.write_gatt_char.assert_not_awaited()


async def test_final_admission_enforces_finite_deadline_before_timeout_callback(public_motion, monkeypatch):
    _, controller, client, move, clock = public_motion
    write = controller._write_gatt_with_retry

    async def delayed_submit(*args, **kwargs):
        submit = kwargs["on_submit"]

        def late():
            # A running dispatch reaches its submit callback before the
            # event loop has a chance to run the already-due timeout.
            clock.advance_to(clock.now + 0.101)
            submit()

        await write(*args, **{**kwargs, "on_submit": late})

    monkeypatch.setattr(controller, "_write_gatt_with_retry", delayed_submit)
    await move()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("failure", ["transient", "proxy_rejection", "timeout", "proxy_transport"])
async def test_release_goes_on_after_one_failed_neutral(public_motion, failure):
    _, _, client, move, _ = public_motion
    neutral_attempts = 0
    ambiguous = failure in {"timeout", "proxy_transport"}

    async def write(char, frame, *, response):
        nonlocal neutral_attempts
        assert response
        if frame == bytes.fromhex(VECTORS["release"]["P1B"]):
            neutral_attempts += 1
            if neutral_attempts == (2 if ambiguous else 1):
                match failure:
                    case "transient":
                        raise BleakError("temporary failure")
                    case "proxy_rejection":
                        rejection = BluetoothGATTError.from_dict({
                            "address": int(ADDRESS.replace(":", ""), 16),
                            "handle": char.handle,
                            "error": 0x0E,
                        })
                        raise BleakError("ATT rejection") from BluetoothGATTAPIError(rejection)
                    case "timeout":
                        await asyncio.Event().wait()
                    case "proxy_transport":
                        raise BleakError("transport failure") from APIConnectionError()

    client.write_gatt_char.side_effect = write
    await move()
    assert neutral_attempts == 11


async def test_a_silent_bed_ends_release_and_stop_in_time_as_unconfirmed(public_motion):
    coordinator, _, client, move, clock = public_motion

    async def write(_char, frame, **_kwargs):
        if frame == bytes.fromhex(VECTORS["release"]["P1B"]):
            await asyncio.Event().wait()

    client.write_gatt_char.side_effect = write
    for command, seconds in ((coordinator.async_stop_command, 1.0), (coordinator.async_stop_command, 2.0)):
        start = clock.now
        with pytest.raises(BedNotConnectedError) as error:
            await command()
        assert error.value.translation_key == "bed_stop_unconfirmed"
        assert clock.now - start == pytest.approx(seconds, abs=0.02)


async def test_gesture_release_reports_unconfirmed_neutral(public_motion):
    coordinator, _, client, _, _ = public_motion
    motion_started = asyncio.Event()

    async def write(_char, frame, *, response):
        assert response
        if frame == bytes.fromhex(VECTORS["release"]["P1B"]):
            await asyncio.Event().wait()
        motion_started.set()

    client.write_gatt_char.side_effect = write
    movement = asyncio.create_task(coordinator.async_execute_controller_command(
        lambda ctrl: ctrl.hold_control("back_up", 500),
        lease=HoldLease(owner="card", generation=1, action="back_up", duration_s=0.500),
    ))
    await motion_started.wait()
    with pytest.raises(BedNotConnectedError) as stop_error:
        await coordinator.async_release_hold("card", 1)
    assert stop_error.value.translation_key == "bed_stop_unconfirmed"
    with pytest.raises(BedNotConnectedError):
        await movement


async def test_finite_move_keeps_its_wire_window_after_a_submitted_poll(public_motion):
    _, _, client, move, clock = public_motion
    poll_started = asyncio.Event()
    events = []

    async def write(_char, frame, *, response):
        assert response
        events.append((clock.now, frame.hex()))
        if frame == b"\x00\x04":
            poll_started.set()
            await asyncio.sleep(0.130)

    client.write_gatt_char.side_effect = write
    await poll_started.wait()
    await move()
    poll_at, query = events[0]
    start, direction = events[1]
    release = next(at for at, frame in events if frame == "040200000000")
    assert query == "0004"
    assert direction == "040200000001"
    assert start - poll_at == pytest.approx(0.130)
    assert release - start == pytest.approx(0.100)
    assert [frame for _, frame in events] == (
        ["0004"] + ["040200000001"] * 3 + ["040200000000"] * 11
    )


async def test_an_unanswered_poll_does_not_hold_back_stop(public_motion):
    coordinator, controller, client, _, _ = public_motion
    poll_started = asyncio.Event()

    async def write(_char, frame, *, response):
        assert response
        if frame == b"\x00\x04":
            poll_started.set()
            await asyncio.Event().wait()

    client.write_gatt_char.side_effect = write
    await poll_started.wait()
    # The first answer may be the poll's, so one alone would not confirm Stop.
    await coordinator.async_stop_command()
    neutral = (codec.WRITE_UUID, "040200000000", True)
    assert written(client) == [(codec.WRITE_UUID, "0004", True)] + [neutral] * 11
    # A movement waits for a new link, where every answer is the right one.
    assert controller.requires_connection_reset
    coordinator.cancel_command.clear()
    with pytest.raises(BedNotConnectedError):
        await controller.hold_control("back_up", 100)
    assert {frame for _, frame, _ in written(client)} == {"0004", "040200000000"}


@pytest.mark.parametrize("runtime", [False, True], ids=["setup", "runtime"])
@pytest.mark.parametrize("proxy", ["uncached", "cached", "wrong_roles", "wrong_peer"])
async def test_proxy_freshness_and_receiver_qualification(
    hass, monkeypatch, mock_coordinator_connected, mock_establish_connection, runtime, proxy,
):
    cached = peer("P1B" if proxy == "uncached" else "P1A")
    final = cached if proxy == "uncached" else peer("P1B", malformed=proxy == "wrong_roles")
    if proxy == "wrong_peer":
        final.address = "AA:BB:CC:DD:EE:FF"
    flags = 0 if proxy == "uncached" else (
        BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING
    )
    clients = [cached] if final is cached else [cached, final]
    for client in clients:
        client._backend = MagicMock(spec=ESPHomeClient, _feature_flags=flags)
        client._connected_scanner = SimpleNamespace(source="proxy")
        client.clear_cache = AsyncMock(return_value=True)
    mock_establish_connection.side_effect = clients
    valid = proxy in {"cached", "uncached"}
    bed_type = const.BED_TYPE_DEWERT_SMART_REMOTE
    if runtime:
        entry = entry_for(hass, {
            const.CONF_BED_TYPE: bed_type,
            const.CONF_PROTOCOL_VARIANT: FULL_LAYOUT,
            const.CONF_DEWERT_SMART_REMOTE_RECEIVER: ADDRESS,
        })
        coordinator = AdjustableBedCoordinator(hass, entry)
        coordinator._max_retries = 1
        registry = dr.async_get(hass)
        device = registry.async_get_or_create_from_info(
            config_entry_id=entry.entry_id, device_info=coordinator.device_info,
        )
        try:
            assert await coordinator.async_connect() is valid
            if valid:
                assert coordinator.client is final
                device = registry.async_get(device.id)
                assert (device.manufacturer, device.model) == ("A01", "A02")
                assert (device.serial_number, device.hw_version, device.sw_version) == (None, None, None)
            else:
                final.write_gatt_char.assert_not_awaited()
        finally:
            await coordinator.async_shutdown()
    else:
        evidence, device = _fresh_gate("proxy", -55)
        device.address = ADDRESS
        monkeypatch.setattr(config_flow, "async_gate_connection", lambda *_a, **_kw: (evidence, device))
        monkeypatch.setattr("bleak_retry_connector.establish_connection", mock_establish_connection)
        flow = AdjustableBedConfigFlow()
        flow.hass = hass
        report = await flow._probe_capabilities(ADDRESS, "auto", bed_type, FULL_LAYOUT)
        assert report.dewert_smart_remote_receiver_valid is valid
        final.write_gatt_char.assert_not_awaited()
    assert mock_establish_connection.await_count == len(clients)
    assert cached.clear_cache.await_count == len(clients) - 1
    assert all(not call.kwargs["use_services_cache"] for call in mock_establish_connection.await_args_list)
    if final is not cached:
        cached.start_notify.assert_not_awaited()
        cached.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(("lamp", "under", "expected"), [
    (True, True, {"toggle_lamp": "04020000000c", "toggle_under_bed_light": "040200000003"}),
    (True, False, {"toggle_lamp": "04020000000c"}),
    (False, True, {"toggle_under_bed_light": "040200000003"}),
    (False, False, {}),
])
async def test_light_key_visibility_is_independent(public_motion, lamp, under, expected):
    coordinator, _, client, _, _ = public_motion
    controller = DewertSmartRemoteController(
        coordinator, FULL_LAYOUT, lamp=lamp, under_bed_light=under,
    )
    await coordinator.controller.stop_keepalive()
    await controller.async_on_connect(session(coordinator))
    try:
        buttons = {button.key: button for button in controller.controller_button_specs}
        assert buttons.keys() == expected.keys()
        for key, literal in expected.items():
            client.write_gatt_char.reset_mock()
            await buttons[key].press_fn(controller)
            frames = [frame for _, frame, _ in written(client)]
            assert frames[0] == literal
            assert frames[-11:] == ["040200000000"] * 11
    finally:
        await controller.stop_keepalive()


async def test_merged_movements_remove_only_the_released_keys(public_motion):
    coordinator, _, client, _, _ = public_motion
    started = asyncio.Event()

    async def write(_char, frame, *, response):
        assert response
        if frame == bytes.fromhex("040200000001"):
            started.set()

    client.write_gatt_char.side_effect = write
    head = asyncio.create_task(coordinator.async_execute_stream_member(
        motor="back", resource="motor:back", action="up", duration_s=0.35,
    ))
    await started.wait()
    lift = asyncio.create_task(coordinator.async_execute_stream_member(
        motor="bed_height", resource="motor:bed_height", action="up", duration_s=0.14,
    ))
    await asyncio.gather(head, lift)

    frames = [frame for _, frame, _ in written(client)]
    overlap = frames.index("040200000011")
    neutral = frames.index("040200000000")
    assert "040200000001" in frames[overlap + 1:neutral]
    assert frames[neutral:] == ["040200000000"] * 11


async def test_dashboard_holds_merge_and_release_their_own_motor(hass, public_motion):
    coordinator, _, client, _, _ = public_motion
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=coordinator.entry.entry_id, identifiers={(const.DOMAIN, ADDRESS)},
    )
    head_written = asyncio.Event()
    combined_written = asyncio.Event()

    async def write(_char, frame, *, response):
        assert response
        if frame == bytes.fromhex("040200000001"):
            head_written.set()
        if frame == bytes.fromhex("040200000011"):
            combined_written.set()

    async def hold(motor):
        await hass.services.async_call(const.DOMAIN, "hold_control", {
            "device_id": [device.id], "control": f"{motor}_up", "duration": 0.7,
            "hold_owner": motor, "hold_generation": 1,
        }, blocking=True)

    async def release(motor):
        await hass.services.async_call(const.DOMAIN, "stop_all", {
            "device_id": [device.id], "hold_owner": motor, "hold_generation": 1,
        }, blocking=True)

    client.write_gatt_char.side_effect = write
    head = asyncio.create_task(hold("back"))
    async with asyncio.timeout(0.5):
        await head_written.wait()
        lift = asyncio.create_task(hold("bed_height"))
        await combined_written.wait()
    await release("bed_height")
    await lift
    assert not head.done()
    await release("back")
    await head

    frames = [frame for _, frame, _ in written(client)]
    combined = frames.index("040200000011")
    neutral = frames.index("040200000000")
    assert "040200000001" in frames[combined + 1:neutral]
    assert frames[neutral:] == ["040200000000"] * 11


async def test_merged_proxy_write_settles_after_movement_deadline(public_motion):
    _, _, client, move, clock = public_motion
    frames = []
    response_at = None

    async def write(_char, frame, *, response):
        nonlocal response_at
        assert response
        frames.append(frame.hex())
        if frames.count("040200000001") == 3 and frame == bytes.fromhex("040200000001"):
            await asyncio.sleep(0.035)
            response_at = clock.now
        if frame == bytes.fromhex("040200000000"):
            assert response_at is not None

    client.write_gatt_char.side_effect = write
    started_at = clock.now
    await move()
    assert response_at is not None and response_at - started_at > 0.1
    assert frames == ["040200000001"] * 3 + ["040200000000"] * 11


async def test_merged_bluez_retry_drops_a_released_member(public_motion, bluez_transport):
    coordinator, controller, client, _, _ = public_motion
    head_written = asyncio.Event()
    combined_submitted = asyncio.Event()
    reply = asyncio.Event()
    frames = []

    async def write(message):
        frame = bytes(message.body[0]).hex()
        frames.append(frame)
        if frame == "040200000001":
            head_written.set()
        if frame == "040200000011" and not combined_submitted.is_set():
            combined_submitted.set()
            await reply.wait()
            return bluez_transport.busy
        return bluez_transport.ok

    writer = client.services.get_characteristic(codec.WRITE_UUID)
    bluez_transport.attach(client, writer, write)
    settings = client.services.get_characteristic(codec.SETTINGS_WRITE_UUID)
    settings.obj = ("/org/bluez/hci0/dev_11_22_33_44_55_66/service0003/char0004",)
    await controller.async_on_connect(session(coordinator))
    head = asyncio.create_task(coordinator.async_execute_stream_member(
        motor="back", resource="motor:back", action="up", duration_s=0.35,
    ))
    await head_written.wait()
    lift = asyncio.create_task(coordinator.async_execute_stream_member(
        motor="bed_height", resource="motor:bed_height", action="up", duration_s=0.35,
    ))
    await combined_submitted.wait()
    assert coordinator.stop_stream_member("motor:bed_height")
    reply.set()
    assert await lift is CommandOutcome.STOPPED
    assert await head is CommandOutcome.EXPIRED
    combined = frames.index("040200000011")
    assert frames.count("040200000011") == 1
    assert frames[combined + 1] == "040200000001"


@pytest.mark.parametrize("reject_survivor", [False, True])
async def test_merged_release_waits_for_the_surviving_mask(public_motion, reject_survivor):
    coordinator, _, client, _, _ = public_motion
    head_written = asyncio.Event()
    combined_written = asyncio.Event()
    survivor_submitted = asyncio.Event()
    reply = asyncio.Event()

    async def write(_char, frame, *, response):
        assert response
        if frame == bytes.fromhex("040200000001"):
            if combined_written.is_set():
                survivor_submitted.set()
                await reply.wait()
                if reject_survivor:
                    raise BleakError("survivor mask rejected")
            head_written.set()
        if frame == bytes.fromhex("040200000011"):
            combined_written.set()

    client.write_gatt_char.side_effect = write
    head = asyncio.create_task(coordinator.async_execute_stream_member(
        motor="back", resource="motor:back", action="up", duration_s=0.35,
    ))
    await head_written.wait()
    lift = asyncio.create_task(coordinator.async_execute_stream_member(
        motor="bed_height", resource="motor:bed_height", action="up", duration_s=0.35,
    ))
    await combined_written.wait()
    assert coordinator.stop_stream_member("motor:bed_height")
    await survivor_submitted.wait()
    completed_before_reply = lift.done()
    reply.set()
    outcomes = await asyncio.gather(head, lift, return_exceptions=True)
    assert not completed_before_reply
    if reject_survivor:
        assert all(isinstance(outcome, BedCommandFailedError) for outcome in outcomes)
    else:
        assert outcomes == [CommandOutcome.EXPIRED, CommandOutcome.STOPPED]
