"""Replay signed Sherwood control and timer literals through normal HA paths."""

import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from aioesphomeapi.api_pb2 import BluetoothGATTWriteResponse  # ty: ignore[missing-module-member]
from aioesphomeapi.model import BluetoothProxyFeature
from bleak import BleakClient
from bleak.exc import BleakError
from bleak_esphome.backend.client import ESPHomeClient
from homeassistant.config_entries import SOURCE_RECONFIGURE
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const
from custom_components.adjustable_bed.beds.keeson.layout_app import APP_TIMER_STATUS
from custom_components.adjustable_bed.beds.keeson.sherwood import SherwoodController
from custom_components.adjustable_bed.bluetooth_freshness import advertisement_time_marker
from custom_components.adjustable_bed.button import ControllerActionButton, _button_entities_for
from custom_components.adjustable_bed.command_scheduler import current_command_context
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.cover import _cover_entities_for
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import (
    BedCommandTimedOutError,
    BedNotConnectedError,
    SherwoodProxyResponseError,
)
from custom_components.adjustable_bed.profiles.keeson_qualified import RECEIVERS
from custom_components.adjustable_bed.runtime_data import loaded_runtime
from custom_components.adjustable_bed.setup_operation import OperationOutcome, OperationResult
from tests.form_helpers import finish_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _fresh_gate
from tests.test_dynasty_base_a import ADDRESS, Char, written
from tests.test_dynasty_base_a_esphome import _Proxy
from tests.test_smartrest import _use_management_backend
from tests.test_soflier import _advertise, _configure_client

TYPE = const.BED_TYPE_SHERWOOD
CONFIRM = const.CONF_SHERWOOD_CONFIRMED_ADDRESS
OTHER_ADDRESS = "AA:BB:CC:DD:EE:01"
RELEASE = bytes.fromhex("E5 FE 16 00 00 00 00 06")

# K01-K08, K09-K11 and K12-K20 in the sealed A170 report.
MOVES = {
    "back": ("E5 FE 16 01 00 00 00 05", "E5 FE 16 02 00 00 00 04"),
    "legs": ("E5 FE 16 04 00 00 00 02", "E5 FE 16 08 00 00 00 FE"),
    "tilt": ("E5 FE 16 10 00 00 00 F6", "E5 FE 16 20 00 00 00 E6"),
    "lumbar": ("E5 FE 16 40 00 00 00 C6", "E5 FE 16 80 00 00 00 86"),
}
HELD = {
    "preset_lounge": "E5 FE 16 00 20 00 00 E6",
    "preset_tv": "E5 FE 16 00 40 00 00 C6",
    "sherwood_reset": "E5 FE 16 00 10 00 08 EE",
}
SINGLE = {
    "massage_head_up": "E5 FE 16 00 08 00 00 FE",
    "massage_head_down": "E5 FE 16 00 00 80 00 86",
    "massage_foot_up": "E5 FE 16 00 04 00 00 02",
    "massage_foot_down": "E5 FE 16 00 00 00 01 05",
    "massage_wave": "E5 FE 16 00 01 00 00 05",
    "massage_timer_all_off": "E5 FE 16 00 02 00 00 04",
    "preset_zero_g": "E5 FE 16 00 10 00 00 F6",
    "sherwood_light": "E5 FE 16 00 00 02 00 04",
    "preset_flat": "E5 FE 16 00 00 00 08 FE",
}

# F1-F9. The F9 value is valid on the timer handle, but was sent by FFE9.
FEEDBACK = (
    ("0000000000000000000000000000ff00", 0),
    ("00000000000000000000000000000100", 10),
    ("00000000000000000000000000000200", 20),
    ("00000000000000000000000000000300", 30),
    ("00000000000000000000000000000000", 30),
    ("00000000000000000000000000000400", 30),
    ("00000000000000000000000000200200", 30),
    ("000000000000000000000000000002", 30),
)
WRONG_SOURCE = bytearray.fromhex("00000000000000000000000000000300")


def _configure(client, role="write", notification="notify"):
    writer = _configure_client(client, role=role)
    receiver = client.services[1].characteristics[0] if role != "missing" else None
    if receiver is not None:
        receiver.properties = [notification]
    return writer, receiver


@pytest.fixture
def runtime(monkeypatch, hass, mock_coordinator_connected,
            mock_async_ble_device_from_address, mock_bleak_client, mock_bluetooth_service_info):
    info = mock_bluetooth_service_info
    info.address = ADDRESS
    info.name = info.device.name = ""
    info.time = advertisement_time_marker()
    info.raw = None
    info.service_uuids = []
    monkeypatch.setattr(config_flow.bluetooth, "async_last_service_info", lambda *a, **kw: info)
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    entry = MockConfigEntry(
        domain=const.DOMAIN, title="Sherwood", unique_id=ADDRESS,
        data={
            CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: TYPE, CONFIRM: ADDRESS,
            const.CONF_DISABLE_ANGLE_SENSING: True,
        },
    )
    entry.add_to_hass(hass)
    return AdjustableBedCoordinator(hass, entry), mock_bleak_client


def test_advertisements_never_select_sherwood(mock_bluetooth_service_info):
    info = mock_bluetooth_service_info
    info.name = info.device.name = "Sherwood Bedding"
    info.service_uuids = [const.KEESON_BASE_SERVICE_UUID]
    result = detect_bed_type_detailed(info)
    assert result.bed_type != TYPE
    assert TYPE not in (result.ambiguous_types or ())


async def test_manual_setup_requires_an_address_and_the_receiver_check(
    hass, enable_custom_integrations, monkeypatch,
):
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._app_after_device = "manual_entry"
    monkeypatch.setattr(flow, "_verification_possible", lambda: False)
    progress = AsyncMock(return_value={"type": "progress"})
    monkeypatch.setattr(flow, "async_step_setup_progress", progress)

    await flow.async_step_select_app()
    await flow.async_step_select_app({const.CONF_BED_TYPE: "Sherwood Bedding app"})
    result = await flow.async_step_manual_entry({CONF_ADDRESS: ADDRESS})
    assert result["step_id"] == "profile_questions"
    result = await flow.async_step_profile_questions({CONFIRM: ADDRESS.lower()})
    await finish_new_bed(flow, result)
    progress.assert_awaited_once()
    assert RECEIVERS[TYPE].is_confirmed(flow._pending_entry, ADDRESS)

    flow.async_begin_operation()
    flow.operation.result = OperationResult(
        outcome=OperationOutcome.CONNECTION_FAILED,
        payload=config_flow.CapabilityReport(connected=True),
    )
    assert (await flow.async_step_verify_connection())["step_id"] == "retry_sherwood_receiver"
    assert (await flow.async_step_retry_sherwood_receiver({"action": "finish"}))["type"] == "form"


@pytest.mark.parametrize("role", ["write", "duplicate-receiver", "management"])
async def test_reconfigure_checks_confirmed_address_and_live_roles_without_io(
    hass, enable_custom_integrations, monkeypatch, mock_bleak_client, role,
):
    entry = MockConfigEntry(
        domain=const.DOMAIN, version=5, unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_LINAK},
    )
    entry.add_to_hass(hass)
    original = dict(entry.data)
    _advertise(monkeypatch, "", raw_available=False)
    _configure(mock_bleak_client, role="write" if role == "management" else role)
    if role == "management":
        _use_management_backend(mock_bleak_client)
    freshness, device = _fresh_gate("hci0", -55)
    device.address = ADDRESS

    async def disconnect():
        mock_bleak_client.is_connected = False

    mock_bleak_client.disconnect.side_effect = disconnect
    establish = AsyncMock(return_value=mock_bleak_client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", establish)
    monkeypatch.setattr(
        config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(freshness, device)),
    )
    manager = hass.config_entries.flow
    result = await manager.async_init(
        const.DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
    )
    result = await manager.async_configure(result["flow_id"], {const.CONF_BED_TYPE: TYPE})
    assert result["step_id"] == "profile_questions"
    result = await manager.async_configure(result["flow_id"], {CONFIRM: OTHER_ADDRESS})
    assert result["errors"] == {CONFIRM: "sherwood_address_confirmation"}
    establish.assert_not_awaited()
    result = await manager.async_configure(result["flow_id"], {CONFIRM: ADDRESS.lower()})
    result = await _advance_progress(hass, result)
    assert result["step_id"] == ("migration_confirm" if role == "write" else "migration_check_failed")
    if role == "management":
        assert "BlueZ" in result["description_placeholders"]["detail"]
    assert entry.data == original
    manager.async_abort(result["flow_id"])
    assert establish.await_args.kwargs["use_services_cache"] is False
    mock_bleak_client.write_gatt_char.assert_not_awaited()
    mock_bleak_client.start_notify.assert_not_awaited()
    mock_bleak_client.read_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("role", [
    "dual", "read", "missing", "duplicate-writer", "duplicate-receiver", "management", "wrong-peer",
])
async def test_runtime_rejects_unqualified_links(runtime, role):
    target, client = runtime
    _configure(client, role=role)
    if role == "wrong-peer":
        client.address = OTHER_ADDRESS
    if role == "management":
        client.services[0].characteristics[0].properties = ["write"]
        _use_management_backend(client)
        with pytest.raises(BedNotConnectedError) as err:
            RECEIVERS[TYPE].resolve_roles(client, ADDRESS)
        assert err.value.translation_key == "sherwood_management_backend"
    assert not await target.async_connect()
    if role == "management":
        assert target._not_connected_error().translation_key == "sherwood_management_backend"
    client.write_gatt_char.assert_not_awaited()
    client.start_notify.assert_not_awaited()


@pytest.mark.parametrize("response", [True, False])
async def test_ordinary_entities_replay_all_signed_controls(hass, runtime, response):
    target, client = runtime
    writer, receiver = _configure(client, "write" if response else "write-without-response")
    assert await target.async_connect()
    controller = target.controller
    assert isinstance(controller, SherwoodController)
    client.start_notify.assert_awaited_once()
    assert client.start_notify.await_args.args[0] is receiver
    assert written(client) == []
    client.read_gatt_char.assert_not_awaited()

    covers = {cover.entity_description.key: cover for cover in _cover_entities_for(hass, target)}
    assert set(covers) == set(MOVES)
    buttons = {
        button.unique_id.removeprefix(f"{ADDRESS}_"): button
        for button in _button_entities_for(hass, target)
        if isinstance(button, ControllerActionButton)
    }
    assert set(buttons) == set(HELD) | set(SINGLE)

    with virtual_clock():
        for key, (up, down) in MOVES.items():
            cover = covers[key]
            cover.hass = hass
            cover.async_write_ha_state = Mock()
            await cover.async_open_cover()
            await cover.async_close_cover()
            assert written(client)[-4:] == [bytes.fromhex(up), RELEASE, bytes.fromhex(down), RELEASE]

        for key, frame in HELD.items():
            button = buttons[key]
            button.hass = hass
            if key == "sherwood_reset":
                assert "reset" not in controller.held_control_options
                assert "held_control" not in button.extra_state_attributes
                with pytest.raises(ServiceValidationError):
                    await button.async_press()
                await button.async_press_confirmed(True)
            else:
                assert button.extra_state_attributes["held_control"] == key.removeprefix("preset_")
                await button.async_press()
            assert written(client)[-2:] == [bytes.fromhex(frame), RELEASE]

        client.write_gatt_char.reset_mock()
        for key in SINGLE:
            await buttons[key].async_press()
        assert written(client) == [bytes.fromhex(frame) for frame in SINGLE.values()]
        assert all(
            call.args[0] is writer and call.kwargs == {"response": response}
            for call in client.write_gatt_char.await_args_list
        )
        fixture = bytes.fromhex(HELD["preset_tv"])
        client.write_gatt_char.reset_mock()
        timestamps = []
        loop = asyncio.get_running_loop()

        async def write(_char, frame, *, response):
            timestamps.append((loop.time(), bytes(frame)))

        client.write_gatt_char.side_effect = write
        await target.async_execute_controller_command(lambda c: c.hold_control("tv", 240))
        first = timestamps[0][0]
        assert [(round((t - first) * 1000), frame) for t, frame in timestamps] == [
            (0, fixture), (100, fixture), (200, fixture), (240, RELEASE),
        ]

    assert not controller.supports_under_bed_lights
    assert controller.supports_device_rename
    assert not controller.supports_massage_timer
    assert controller.memory_slot_count == 0
    assert target.controller_state.get(APP_TIMER_STATUS) is None


@pytest.mark.parametrize("end", ["stop", "caller", "replace"])
async def test_cleanup_settles_on_the_original_qualified_link(runtime, end):
    target, client = runtime
    writer, _ = _configure(client)
    assert await target.async_connect()
    submitted, settle = asyncio.Event(), asyncio.Event()
    start = bytes.fromhex(HELD["preset_tv"])

    async def write(char, data, *, response):
        assert char is writer
        if data == start:
            submitted.set()
            await settle.wait()

    client.write_gatt_char.side_effect = write
    replacement = SimpleNamespace(is_connected=True, write_gatt_char=AsyncMock())
    async with asyncio.timeout(2):
        motion = asyncio.create_task(target.async_execute_controller_command(
            lambda c: c.hold_control("tv", 500),
        ))
        await submitted.wait()
        if end == "caller":
            motion.cancel()
            stopped = motion
        else:
            stopped = target.admit_stop_command()
            if end == "replace":
                target._client = replacement
        await asyncio.sleep(0)
        assert not stopped.done()
        assert written(client) == [start]
        settle.set()
        if end == "caller":
            with pytest.raises(asyncio.CancelledError):
                await stopped
        else:
            await asyncio.gather(stopped, motion, return_exceptions=end == "replace")
    assert written(client) == ([start] if end == "replace" else [start, RELEASE])
    replacement.write_gatt_char.assert_not_awaited()


async def test_feedback_uses_only_the_current_subscription_and_exact_frames(runtime):
    target, client = runtime
    writer, receiver = _configure(client, notification="indicate")
    assert await target.async_connect()
    assert target.controller is not None
    sender, receive = client.start_notify.await_args.args
    assert sender is receiver
    receive(receiver, bytearray.fromhex(FEEDBACK[0][0]))
    receive(writer, WRONG_SOURCE)
    receive(Char(receiver.uuid, receiver.handle, ["notify"]), WRONG_SOURCE)
    assert target.controller_state.get(APP_TIMER_STATUS) == 0
    for literal, expected in FEEDBACK[1:]:
        receive(receiver, bytearray.fromhex(literal))
        assert target.controller_state.get(APP_TIMER_STATUS) == expected
    valid_ten = bytearray.fromhex(FEEDBACK[1][0])
    for size in (17, 19, 20):
        receive(receiver, valid_ten.ljust(size, b"\0"))
    assert target.controller_state.get(APP_TIMER_STATUS) == 30

    await target.controller.stop_notify()
    client.stop_notify.assert_awaited_once_with(receiver)
    await target.controller.start_notify()
    _, current_receive = client.start_notify.await_args.args
    receive(receiver, valid_ten)
    assert target.controller_state.get(APP_TIMER_STATUS) == 30
    current_receive(receiver, valid_ten)
    assert target.controller_state.get(APP_TIMER_STATUS) == 10

    target._position_connection_generation += 1
    current_receive(receiver, WRONG_SOURCE)
    assert target.controller_state.get(APP_TIMER_STATUS) == 10
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("mode", ["read", "notify", "timeout"])
async def test_no_subscription_leaves_controls_available(runtime, mode):
    target, client = runtime
    _configure(client, notification="read" if mode == "read" else "notify")

    async def never_subscribes(*_args):
        await asyncio.Event().wait()

    client.start_notify.side_effect = (
        never_subscribes if mode == "timeout" else BleakError("Notifications unavailable")
    )
    with virtual_clock():
        assert await target.async_connect()
    assert client.start_notify.await_count == (mode != "read")
    await target.async_execute_controller_command(lambda c: c.preset_flat())
    assert written(client) == [bytes.fromhex(SINGLE["preset_flat"])]
    assert target.controller_state.get(APP_TIMER_STATUS) is None


async def _setup_registered_hold(hass, entry):
    registry = er.async_get(hass)
    reset = registry.async_get_or_create(
        "button", const.DOMAIN, f"{ADDRESS}_sherwood_reset", config_entry=entry, disabled_by=None,
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    target = loaded_runtime(hass, entry.entry_id)
    assert isinstance(target, AdjustableBedCoordinator)
    assert await target.async_connect()
    assert hass.states.get(reset.entity_id) is not None
    back = registry.async_get_entity_id("cover", const.DOMAIN, target.entity_unique_id("back"))
    assert back is not None
    return reset.entity_id, back


async def _press_registered_hold(hass, action, entities):
    reset, back = entities
    if action == "reset":
        await hass.services.async_call(
            const.DOMAIN, "press_confirmed", {"entity_id": reset, "confirmed": True}, blocking=True,
        )
    else:
        await hass.services.async_call("cover", "open_cover", {"entity_id": back}, blocking=True)


@pytest.mark.parametrize("action", ["reset", "back"])
@pytest.mark.parametrize("timed_out", ["start", "release"])
async def test_registered_hold_reports_the_write_timeout_after_same_link_cleanup(
    hass, runtime, enable_custom_integrations, action, timed_out,
):
    original, client = runtime
    writer, _ = _configure(client)
    entities = await _setup_registered_hold(hass, original.entry)
    start = bytes.fromhex(HELD["sherwood_reset"] if action == "reset" else MOVES["back"][0])
    stalled = start if timed_out == "start" else RELEASE
    writes = []

    async def write(char, data, *, response):
        assert char is writer and response
        writes.append((asyncio.get_running_loop().time(), data, current_command_context()))
        if data == stalled:
            await asyncio.sleep(4)

    client.write_gatt_char.side_effect = write
    with virtual_clock(), pytest.raises(BedCommandTimedOutError) as err:
        await _press_registered_hold(hass, action, entities)
    assert type(err.value.__cause__) is TimeoutError
    assert [data for _, data, _ in writes] == [start, RELEASE]
    assert writes[1][0] - writes[0][0] == pytest.approx(3 if timed_out == "start" else 0.1)
    context = writes[0][2]
    assert context is not None and writes[1][2] is context
    assert context.cleanup_stop_sent == (timed_out == "start")
    assert (context.hold_cleanup_error is not None) == (timed_out == "release")


class _WriteProxy(_Proxy):
    """Use the installed BLE writer and API matcher with no network socket."""

    def __init__(self):
        super().__init__()
        self.backend = Mock(
            spec=ESPHomeClient, **vars(self.backend), _feature_flags=BluetoothProxyFeature.CACHE_CLEARING,
        )

    async def write(self, char, data, *, response):
        await ESPHomeClient.write_gatt_char(self.backend, char, data, response)

    def ack(self, handle):
        reply = BluetoothGATTWriteResponse(address=self.address, handle=handle)
        self.connection.process_packet(83, reply.SerializeToString())


async def test_installed_esphome_matcher_cannot_distinguish_a_late_write_ack():
    proxy = _WriteProxy()
    char = SimpleNamespace(handle=proxy.handle)

    with virtual_clock():
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(3):
                await proxy.write(char, bytes.fromhex(HELD["sherwood_reset"]), response=True)
        release = asyncio.create_task(proxy.write(char, RELEASE, response=True))
        await asyncio.sleep(0)
        assert proxy.transport.requests == 2 and not release.done()
        proxy.ack(char.handle)  # Start's ACK arrives while the driver awaits release.
        await release


def _proxy_links(initial, response):
    proxy = _WriteProxy()
    replacement = Mock(spec=BleakClient, is_connected=True)
    for client, role in (
        (initial, "write-without-response"),
        (replacement, "write" if response else "write-without-response"),
    ):
        _configure(client, role=role)
        client._backend = proxy.backend
        client._connected_scanner = SimpleNamespace(source="proxy")
        client.clear_cache = AsyncMock(return_value=True)
        client.write_gatt_char.side_effect = proxy.write

        async def disconnect(client=client):
            client.is_connected = False

        client.disconnect.side_effect = disconnect
    return proxy, replacement, AsyncMock(side_effect=(initial, replacement))


@pytest.mark.parametrize("response", [True, False])
async def test_probe_fences_esphome_write_responses_using_the_rediscovered_roles(
    hass, monkeypatch, mock_bleak_client, response,
):
    _advertise(monkeypatch, "", raw_available=False)
    initial = mock_bleak_client
    proxy, _, establish = _proxy_links(initial, response)
    freshness, device = _fresh_gate("proxy", -55)
    device.address = ADDRESS
    monkeypatch.setattr(config_flow, "async_gate_connection", lambda *a, **kw: (freshness, device))
    monkeypatch.setattr(
        "bleak_retry_connector.establish_connection", establish,
    )
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    report = await flow._probe_capabilities(
        ADDRESS, "auto", TYPE, qualified_keeson_confirmed=True,
    )
    assert report.qualified_keeson_receiver_valid is (not response), report.error
    if response:
        assert "native BlueZ adapter" in report.error
    initial.clear_cache.assert_awaited_once()
    assert proxy.transport.requests == 0


@pytest.mark.parametrize("response", [True, False])
async def test_runtime_esphome_only_sends_unacknowledged_start_and_release(
    hass, runtime, enable_custom_integrations, monkeypatch, mock_async_ble_device_from_address,
    response,
):
    original, initial = runtime
    proxy, replacement, establish = _proxy_links(initial, response)
    mock_async_ble_device_from_address.return_value.details = {"source": "proxy"}
    monkeypatch.setattr(
        "custom_components.adjustable_bed.coordinator_connection.establish_connection",
        establish,
    )
    if response:
        monkeypatch.setattr(original, "_max_retries", 1)
        with pytest.raises(SherwoodProxyResponseError, match="native BlueZ adapter"):
            await original.async_execute_controller_command(lambda c: c.move_back_up())
        assert establish.await_count == 2
        assert proxy.transport.requests == 0
        replacement.write_gatt_char.assert_not_awaited()
        return

    entities = await _setup_registered_hold(hass, original.entry)
    with virtual_clock():
        await _press_registered_hold(hass, "reset", entities)
        await _press_registered_hold(hass, "back", entities)
    assert written(replacement) == [
        bytes.fromhex(HELD["sherwood_reset"]), RELEASE, bytes.fromhex(MOVES["back"][0]), RELEASE,
    ]
    assert proxy.transport.requests == 4
    assert all(call.kwargs == {"response": False} for call in replacement.write_gatt_char.await_args_list)


@pytest.mark.parametrize(
    ("name", "frame"),
    [
        # The app's frozen rename vectors: UTF-8 bytes cut at the UTF-16 length.
        ("A", "EF 02 41 00 00 00 00 00 00 00 00 00 00 00 00 00 00 CD"),
        (" Bed\t", "EF 02 42 65 64 00 00 00 00 00 00 00 00 00 00 00 00 03"),
        ("éX", "EF 02 C3 A9 00 00 00 00 00 00 00 00 00 00 00 00 00 A2"),
        ("A😀Z", "EF 02 41 F0 9F 98 00 00 00 00 00 00 00 00 00 00 00 A6"),
        ("ABCDEFGHIJKLMN", "EF 02 41 42 43 44 45 46 47 48 49 4A 4B 4C 4D 4E 00 25"),
    ],
)
async def test_rename_action_writes_the_app_name_frame(runtime, caplog, name, frame):
    target, client = runtime
    _configure(client)
    assert await target.async_connect()
    controller = target.controller
    assert isinstance(controller, SherwoodController)
    assert controller.supports_device_rename
    controller.validate_device_rename(name)
    with caplog.at_level(logging.DEBUG, logger="custom_components.adjustable_bed"):
        await target.async_execute_controller_command(lambda c: c.rename_device(name))
    assert written(client)[-1] == bytes.fromhex(frame)
    # The typed name stays out of logs and support bundles.
    assert bytes.fromhex(frame).hex() not in caplog.text
    assert target.command_trace[-1]["payload"] == {"redacted": True, "length": 18, "command": "rename"}


@pytest.mark.parametrize("name", [" \t ", "ABCDEFGHIJKLMNO", "ABCDEFGHIJKLM😀"])
async def test_rename_rejects_names_the_app_editor_refuses(runtime, name):
    target, client = runtime
    _configure(client)
    assert await target.async_connect()
    with pytest.raises(ServiceValidationError):
        target.controller.validate_device_rename(name)
    assert written(client) == []
