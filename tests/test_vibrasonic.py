"""vibrasonic discovery, real entities, gestures and connection-owned feedback."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.components import bluetooth
from homeassistant.config_entries import SOURCE_BLUETOOTH
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.vibrasonic import select_receiver
from custom_components.adjustable_bed.bluetooth_freshness import advertisement_time_marker
from custom_components.adjustable_bed.codec import vibra_sonic as codec
from custom_components.adjustable_bed.command_scheduler import CommandKind, HoldLease
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_new_bed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profile_recommendations import recommend_profile
from custom_components.adjustable_bed.profiles import vibrasonic as app
from custom_components.adjustable_bed.sensor import _sensor_entities_for
from scripts import wire_inputs, wire_store
from scripts.wire_snapshot import FakeServices
from tests.entity_sends import entity_sends, scenario
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _PatchGate, _settings
from tests.test_vmatbasic_public import close
from tests.vibrasonic_vectors import KEYS, QUERY

ADDRESS = "AA:BB:CC:DD:EE:FF"
BED = const.BED_TYPE_VIBRASONIC
SERVICE = "0000ab00-0000-1000-8000-00805f9b34fb"
TX = "0000ab01-0000-1000-8000-00805f9b34fb"
RX = "0000ab02-0000-1000-8000-00805f9b34fb"


def test_both_encoders_match_frozen_frames():
    assert {name: codec.command(key.word).hex() for name, key in app.KEYS.items()} == KEYS
    assert codec.VERSION_QUERY.hex() == QUERY


@pytest.fixture
def sighting(mock_bluetooth_service_info, monkeypatch):
    info = mock_bluetooth_service_info
    info.address = info.device.address = ADDRESS
    info.name = info.device.name = "VibraSonic"
    info.raw = bytes.fromhex("030300ab")
    info.service_uuids = [SERVICE]
    info.time = advertisement_time_marker()
    monkeypatch.setattr(bluetooth, "async_last_service_info", lambda *a, **kw: info)
    return info


def test_scan_record_precedes_device_name_and_requires_the_advertised_service(sighting):
    assert detect_new_bed(sighting).bed_type == BED
    for name in (b"vibrasonic", b" VibraSonic", b"Okin", b"VibraSonic 2"):
        packet = bytes([len(name) + 1, 9]) + name
        sighting.raw = bytes.fromhex("030300ab") + packet
        assert (detect_new_bed(sighting).bed_type == BED) == (name == b"VibraSonic 2")
    sighting.raw = packet  # Even if the merged service list retained an older AB00.
    assert detect_new_bed(sighting).bed_type != BED
    sighting.raw = bytes.fromhex("030300ab")
    sighting.device.name = None
    assert detect_new_bed(sighting).bed_type != BED


def test_matching_receiver_does_not_displace_the_selected_beyond_sleep_app(sighting):
    data = {const.CONF_BED_TYPE: const.BED_TYPE_VIBRA_SONIC, const.CONF_BEYOND_SLEEP_RECEIVER: ADDRESS}
    assert recommend_profile(data, sighting, {}) is None


def _client():
    client = SimpleNamespace(
        address=ADDRESS, is_connected=True,
        services=FakeServices(wire_inputs.layouts()[BED]),
        start_notify=AsyncMock(), stop_notify=AsyncMock(), disconnect=AsyncMock(),
        write_gatt_char=AsyncMock(),
    )
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    return client


@pytest.mark.parametrize("disconnects", [True, False])
async def test_discovery_to_verified_entry(hass, enable_custom_integrations, sighting, disconnects):
    manager = hass.config_entries.flow
    client = _client()
    if not disconnects:
        client.disconnect.side_effect = None
    with (
        _PatchGate("hci0", -55),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)) as connect,
        patch.object(hass.config_entries, "async_setup", return_value=True),
    ):
        result = await manager.async_init(
            const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=sighting,
        )
        assert result["step_id"] == "bluetooth_confirm"
        result = await _settings(hass, result, {CONF_NAME: "Mattress"})
        result = await _advance_progress(hass, result)
        assert result["step_id"] == "verify_connection"
        assert connect.await_args.kwargs["use_services_cache"] is False
        client.disconnect.assert_awaited()
        if not disconnects:
            options = result["data_schema"].schema["action"].config["options"]
            assert options == ["retry", "change_app"]
            client.is_connected = False
            manager.async_abort(result["flow_id"])
            return
        assert "action" not in result["data_schema"].schema, result["description_placeholders"]
        result = await manager.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    assert result["data"][const.CONF_BED_TYPE] == BED
    assert result["data"][CONF_ADDRESS] == ADDRESS
    assert result["data"][const.CONF_HAS_MASSAGE] is True
    client.write_gatt_char.assert_not_awaited()


def test_unqualified_target_cannot_be_selected_by_hand(hass, sighting):
    client = _client()
    assert select_receiver(hass, client, ADDRESS).writer.uuid == TX
    sighting.device.name = "Okin"
    with pytest.raises(BedNotConnectedError):
        select_receiver(hass, client, ADDRESS)
    sighting.device.name = "VibraSonic"
    with pytest.raises(BedNotConnectedError):
        select_receiver(hass, client, "AA:BB:CC:DD:EE:11")
    client.services.get_characteristic(TX).properties[:] = ["write"]
    with pytest.raises(BedNotConnectedError):
        select_receiver(hass, client, ADDRESS)


async def test_every_button_and_short_and_long_action_reaches_one_key():
    drive = await entity_sends(scenario(BED))
    assert not drive.failures
    assert not drive.controller.motor_control_specs
    assert not drive.controller.controller_media_player_specs
    expected = {
        f"button:vibrasonic_{name}:press": frame
        for name, frame in {**KEYS, "query_version": QUERY}.items()
    }
    expected["connect"] = QUERY
    for key in ("play_pause", "massage", "power_off", "volume_up", "volume_down",
                "vibration_up", "vibration_down"):
        expected[f"action:hold_control={key}:1000ms"] = KEYS[key]
        if key != "power_off":
            long = {"play_pause": "disconnect_audio", "massage": "massage_long"}.get(key, key)
            expected[f"action:hold_control={key}:10000ms"] = KEYS[long]
    assert sorted((s.source, s.char, s.payload.hex()) for s in drive.sends) == sorted(
        (label, TX, payload) for label, payload in expected.items()
    )


@pytest.fixture
async def runtime(hass, sighting):
    entry = MockConfigEntry(domain=const.DOMAIN, data={
        CONF_ADDRESS: ADDRESS, CONF_NAME: "Mattress", const.CONF_BED_TYPE: BED,
        const.CONF_DISABLE_ANGLE_SENSING: True, const.CONF_HAS_MASSAGE: True,
    })
    coordinator = AdjustableBedCoordinator(hass, entry)
    client = coordinator._client = _client()
    coordinator._controller = await create_controller(coordinator, BED, None, client)
    try:
        yield coordinator
    finally:
        await close(coordinator)


async def _open(coordinator):
    client = coordinator.client
    await coordinator.controller.async_on_connect(SimpleNamespace(
        client=client, hass=coordinator.hass, async_start_notify=coordinator.async_start_notify,
        is_current=lambda: client.is_connected and coordinator.client is client,
    ))


async def test_version_sensor_uses_one_bounded_callback_on_the_current_link(hass, runtime):
    client = runtime.client
    client.services.get_characteristic(RX).properties[:] = ["indicate"]
    await _open(runtime)
    sensor = next(s for s in _sensor_entities_for(hass, runtime)
                  if s.translation_key == "vibrasonic_firmware_version")
    notifier, receive = client.start_notify.await_args.args
    assert notifier is client.services.get_characteristic(RX)
    assert sensor.native_value is None
    receive(notifier, bytearray.fromhex("0000041341"))
    assert sensor.native_value == "A"
    for malformed in ("00000413", "0000021341", "0000051341", "0000041041", "0000041141"):
        receive(notifier, bytearray.fromhex(malformed))
    assert sensor.native_value == "A"
    receive(notifier, bytearray.fromhex("ffff051341e900"))
    assert sensor.native_value == "Aé"
    await runtime.controller.stop_notify()
    client.stop_notify.assert_awaited_once_with(notifier)
    runtime.controller.on_disconnect()
    runtime._client = _client()
    await _open(runtime)
    receive(notifier, bytearray.fromhex("0000041342"))
    assert sensor.native_value is None


@pytest.mark.parametrize("end", ["release", "cancel", "stop", "expire"])
async def test_failed_subscription_does_not_gate_keys_and_only_release_sends_short(runtime, end):
    client = runtime.client
    client.start_notify.side_effect = BleakError("no status channel")
    await _open(runtime)
    client.write_gatt_char.reset_mock()
    lease = HoldLease(owner="test", generation=1, action="play_pause", duration_s=1)
    with virtual_clock():
        runtime.claim_hold_lease(lease)
        task = asyncio.create_task(runtime.async_execute_controller_command(
            lambda ctrl: ctrl.hold_control("play_pause", 30000), kind=CommandKind.HOLD, lease=lease,
        ))
        await asyncio.sleep(0.4)
        assert not client.write_gatt_char.await_count
        if end == "stop":
            await runtime.async_stop_command()
        elif end != "expire":
            await runtime.async_release_hold(lease.owner, lease.generation, cancelled=end == "cancel")
        await task
    if end == "release":
        client.write_gatt_char.assert_awaited_once_with(
            client.services.get_characteristic(TX), bytes.fromhex(KEYS["play_pause"]), response=False,
        )
    else:
        client.write_gatt_char.assert_not_awaited()


async def test_cancel_caller_as_the_write_lane_opens(runtime):
    await _open(runtime)
    runtime.client.write_gatt_char.reset_mock()
    with virtual_clock():
        async with runtime.controller.ble_lock:
            task = asyncio.create_task(runtime.async_execute_controller_command(
                lambda ctrl: ctrl.hold_control("play_pause", 100),
            ))
            await asyncio.sleep(0.2)
        # Wake the writer before the scheduler has seen its caller's cancellation.
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    runtime.client.write_gatt_char.assert_not_awaited()


async def test_bluez_busy_never_retries_a_key(runtime):
    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
    from bleak.backends.bluezdbus.defs import BLUEZ_ERROR_IN_PROGRESS
    from dbus_fast import Message, MessageType

    await _open(runtime)
    client = runtime.client
    client.services.get_characteristic(TX).obj = ("/org/bluez/hci0/service01/char02", {})
    client._backend = Mock(spec=BleakClientBlueZDBus)
    request = AsyncMock(side_effect=[
        Message(message_type=MessageType.ERROR, reply_serial=1, error_name=BLUEZ_ERROR_IN_PROGRESS),
        Message(message_type=MessageType.METHOD_RETURN, reply_serial=1),
    ])
    client._backend._bus = SimpleNamespace(call=request)
    with pytest.raises(BleakError):
        await runtime.controller.write_command(bytes.fromhex(KEYS["play_pause"]))
    request.assert_awaited_once()
    assert request.await_args.args[0].body[0].hex() == KEYS["play_pause"]


def test_two_way_snapshot_covers_both_lease_endings_and_version_reply():
    case = wire_store.load(family=BED)["scenarios"][BED]
    wire_store.require_full(case)
    assert case["info"]["second"] == {"instant": 1, "commands": {}}
    assert case["info"]["published"][1][2:] == ["state", "vibrasonic_firmware_version", "A"]
    for ending in ("stop", "expire"):
        row = case["commands"][f"lease:{ending}"]
        assert row["writes"] == [[2000, "0000ab01", False, KEYS["massage_long"], 1, 0]]
        assert row["before_release"] == 1
