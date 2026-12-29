"""DANDY HOME 1.0.50 frozen ordinary vectors and exact receiver admission."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from aioesphomeapi.model import BluetoothProxyFeature
from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
from bleak.backends.bluezdbus.defs import BLUEZ_ERROR_IN_PROGRESS
from bleak.exc import BleakError
from bleak_esphome.backend.client import ESPHomeClient
from dbus_fast import Message, MessageType
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ConfigEntryError, HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import button
from custom_components.adjustable_bed.alarm import ALARM_WRITE_ADMISSION, AlarmRequest
from custom_components.adjustable_bed.beds.dandy_home import DandyHomeController
from custom_components.adjustable_bed.bluetooth_freshness import advertisement_time_marker
from custom_components.adjustable_bed.bluetooth_transport import TransportClass
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import (
    BED_TYPE_DANDY_HOME,
    BED_TYPE_LINAK,
    CONF_BED_TYPE,
    CONF_CONNECTION_MODE,
    CONF_DANDY_HOME_CONFIRMED_ADDRESS,
    DOMAIN,
    NORDIC_UART_READ_CHAR_UUID,
    NORDIC_UART_SERVICE_UUID,
    NORDIC_UART_WRITE_CHAR_UUID,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import (
    BedCommandFailedError,
    BedCommandTimedOutError,
    BedNotConnectedError,
)
from custom_components.adjustable_bed.profile_migration import reconfigure_context
from custom_components.adjustable_bed.profiles import dandy_home as profile
from custom_components.adjustable_bed.services import _async_timed_move, async_register_services
from scripts.wire_snapshot import FakeServices
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _patch_gate, _settings
from tests.test_detection import _make_service_info
from tests.test_setup_routes import _typed

ADDRESS = "AA:BB:CC:DD:EE:FF"
STOP = bytes.fromhex("05 02 00 00 00 00 00")
OK6 = bytes.fromhex("04 ff 4f 4b 36")
ALARM_REPLY = "ed 80 03 06 2d 83 0e 00 00 00 00 00 00 00 00 cb"
MOVEMENT = (
    ("back", "up", "05 02 00 00 00 01 00"),
    ("back", "down", "05 02 00 00 00 02 00"),
    ("legs", "up", "05 02 00 00 00 04 00"),
    ("legs", "down", "05 02 00 00 00 08 00"),
    ("head", "up", "05 02 00 00 00 40 00"),
    ("head", "down", "05 02 00 00 00 80 00"),
)
RECALLS = (
    ("flat", "05 02 08 00 00 00 00"),
    ("zero_g", "05 02 00 00 10 00 00"),
    ("memory_1", "05 02 00 00 20 00 00"),
    ("memory_2", "05 02 00 04 00 00 00"),
    ("memory_3", "05 02 00 01 00 00 00"),
    ("snooze", "05 02 00 00 80 00 00"),
)


def test_the_two_heads_have_the_apps_sides():
    """The app's guide: left head, foot, right head."""
    specs = DandyHomeController(Mock(motor_count=2)).motor_control_specs
    assert {spec.key: spec.translation_key for spec in specs} == {"back": "left_head", "legs": "legs", "head": "right_head"}


def _client():
    char = SimpleNamespace(
        uuid=NORDIC_UART_WRITE_CHAR_UUID, handle=7, properties=["write-without-response"],
        descriptors=[],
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


@pytest.mark.parametrize(
    ("name", "raw", "accepted"),
    [
        ("receiver", OK6, True),
        ("smartbedABCDEFGHIJ", OK6, False),
        ("SmartBed12345678🛏", OK6, False),
        ("SmartBed123456789🛏", OK6, True),
        ("receiver", bytes.fromhex("04 ff 4f 4b 35"), False),
        ("receiver", bytes.fromhex("05 ff 59 00 41 42") + OK6, False),
        ("receiver", bytes.fromhex("08 ff 59 00 44 4f 54 00 04") + OK6, False),
        ("receiver", OK6 + bytes.fromhex("04 ff 4f 4b 35"), False),
        ("receiver", OK6 + b"\x03\xff", False),
        ("receiver", b"", False),
    ],
)
def test_alarm_query_requires_unambiguous_version_6_selector(name, raw, accepted):
    assert profile.advertises_version_6(name, raw) is accepted


@pytest.mark.parametrize(
    ("name", "matches"),
    [
        ("Receiver-12345678", True),
        ("Receiver-123456🛏", True),
        ("Receiver-1234567ß", True),
        ("Receiver-12345🛏", False),
        ("Receiver-1234567🛏", False),
    ],
)
def test_dot_alarm_and_clock_hint_count_original_utf16_units(name, matches):
    dot = bytes.fromhex("08ff5900444f540000")
    expected = ((profile.LEGACY, profile.V6, profile.BOX), profile.LEGACY, True)
    assert profile.alarm_candidates(name, dot) == (expected if matches else ((), None, True))
    assert profile.alarm_candidates(name, bytes.fromhex("08ff5900444f540002")) == expected


def test_smartbed_priority_uses_the_local_name_before_case_folding():
    name = "SmartBed12345678🛏"
    local = name.encode()
    advertised = bytes((len(local) + 1, 9)) + local
    assert profile.alarm_candidates("other", advertised + OK6) == (
        (profile.BOX, profile.V6, profile.LEGACY), profile.V6, True,
    )
    assert not profile.advertises_version_6("other", advertised + OK6)
    assert profile.alarm_candidates("SmartBed123456789🛏", OK6)[0][0] == profile.V6
    assert profile.alarm_candidates(name, bytes.fromhex("05ff59004142")) == ((), None, True)


@pytest.mark.parametrize(
    ("packet", "expected"),
    [
        (ALARM_REPLY, profile.Version6AlarmStatus("06:45", 131, 14, False)),
        ("ed 80 03 06 2d 83 0e 01 00 00 00 00 00 00 00 ca",
         profile.Version6AlarmStatus("06:45", 131, 14, True)),
        ("ed 80 03 06 2d 83 63 00 00 00 00 00 00 00 00 76",
         profile.Version6AlarmStatus("06:45", 131, 99, False)),
        ("ed 80 03 00 00 00 00 00 00 00 00 00 00 00 00 8f",
         profile.Version6AlarmStatus(None, 0, None, False)),
        ("ed 80 03 00 00 00 00 01 00 00 00 00 00 00 00 8e",
         profile.Version6AlarmStatus(None, 0, None, True)),
        ("ed 80 03 06 2d 83 0e 00 00 00 00 00 00 00 00 ca", None),
        ("ed 80 03 18 2d 83 0e 00 00 00 00 00 00 00 00 b9", None),
        (ALARM_REPLY[:-3], None),
    ],
)
def test_alarm_status_decodes_frozen_version_6_replies(packet, expected):
    assert profile.parse_version_6_alarm(bytes.fromhex(packet)) == expected


def _enable_alarm_gatt(client, writer):
    async def call(message):
        assert message.body[1]["type"].value == "request"
        await client.write_gatt_char(writer, bytes(message.body[0]), response=True)
        return Message(message_type=MessageType.METHOD_RETURN, reply_serial=1)

    client._backend = Mock(spec=BleakClientBlueZDBus)
    client._backend._bus = SimpleNamespace(call=AsyncMock(side_effect=call))
    writer.obj = ("/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF/service0001/char0007", {})
    writer.properties.append("write")
    reader = SimpleNamespace(
        uuid=NORDIC_UART_READ_CHAR_UUID, handle=8, properties=["indicate"], descriptors=[],
    )
    client.services[0].characteristics.append(reader)
    client.stop_notify = AsyncMock()
    return reader


@pytest.mark.parametrize("case", ["success", "write_refused", "timeout", "replaced", "cancelled"])
async def test_alarm_diagnostic_requires_current_ack_and_reply(receiver, monkeypatch, case):
    coordinator, controller, client, writer = receiver
    reader = _enable_alarm_gatt(client, writer)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.dandy_home.async_freshest_raw_advertisements",
        lambda *_: (("receiver", OK6),),
    )
    monkeypatch.setattr(profile, "ALARM_QUERY_TIMEOUT_S", 0.1)

    async def subscribe(char, callback):
        assert char is reader
        # A known frame before the query must not complete it.
        callback(reader, bytearray.fromhex(ALARM_REPLY))

    async def write(char, value, *, response):
        assert char is writer and value.hex() == "e28003009a" and response
        assert (subscribed := client.start_notify.await_args) is not None
        callback = subscribed.args[1]
        callback(writer, bytearray.fromhex(ALARM_REPLY))
        callback(reader, bytearray.fromhex(ALARM_REPLY[:-3] + " ca"))
        if case in {"success", "write_refused", "cancelled"}:
            callback(reader, bytearray.fromhex(ALARM_REPLY))
        if case == "write_refused":
            raise BleakError("write refused")
        if case == "replaced":
            coordinator._position_connection_generation += 1
            callback(reader, bytearray.fromhex(ALARM_REPLY))
        if case == "cancelled":
            coordinator.cancel_command.set()

    client.start_notify.side_effect = subscribe
    client.write_gatt_char.side_effect = write
    client.write_gatt_char.assert_not_awaited()
    refresh = next(spec for spec in controller.controller_button_specs if spec.diagnostic)
    assert refresh.diagnostic and not refresh.cancel_movement
    assert refresh.requires_live_connection and controller.controller_button_available(refresh.key)
    match case:
        case "write_refused":
            with pytest.raises(BleakError, match="write refused"):
                await refresh.press_fn(controller)
        case "timeout":
            with pytest.raises(HomeAssistantError) as error:
                await refresh.press_fn(controller)
            assert error.value.translation_key == "dandy_home_alarm_unconfirmed"
        case "replaced":
            with pytest.raises(BedNotConnectedError):
                await refresh.press_fn(controller)
        case _:
            await refresh.press_fn(controller)

    # Cancellation leaves the acknowledged reply available as receiver status.
    if case in {"success", "cancelled"}:
        assert controller.protocol_diagnostics == {"alarm_status": {
            "time": "06:45", "day_mask": 131, "position_code": 14,
            "secondary_data_present": False,
        }}
        controller.on_disconnect()
    assert controller.protocol_diagnostics == {}
    assert client.write_gatt_char.await_count == (2 if case == "timeout" else 1)
    if case == "replaced":
        client.stop_notify.assert_not_awaited()
    else:
        assert client.stop_notify.await_count == client.write_gatt_char.await_count
        client.stop_notify.assert_awaited_with(reader)


@pytest.mark.parametrize("missing", ["selector", "ack", "rx", "subscription"])
async def test_alarm_diagnostic_does_not_write_without_full_admission(receiver, monkeypatch, missing):
    _, controller, client, writer = receiver
    reader = _enable_alarm_gatt(client, writer)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.dandy_home.async_freshest_raw_advertisements",
        lambda *_: () if missing == "selector" else (("receiver", OK6),),
    )
    if missing == "ack":
        writer.properties.remove("write")
    if missing == "rx":
        reader.properties.clear()
    if missing == "subscription":
        client.start_notify.side_effect = BleakError("CCCD refused")

    with pytest.raises(BleakError if missing == "subscription" else ServiceValidationError):
        await controller.refresh_alarm_status()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    ("name", "advertisement", "query", "clock", "table", "clear", "empty", "armed", "repeats"),
    [
        (
            "receiver", OK6, "e28003009a", "e780017e0b03050709f6", "ed8003062d830e0000000000000000cb",
            "ed80030000000000000000000000008f", "ed80030000000000000000000000008f", ALARM_REPLY.replace(" ", ""), 2,
        ),
        (
            "smartbed0123456789", b"", "2a000003810101", "aa00000301071a0c0304050709", "aa000003020701830201062d00",
            "aa000003020701000000000000", "2a000003810001000000000000", "2a000003810001830201062d00", 1,
        ),
        (
            "receiver", bytes.fromhex("08ff5900444f540002"), "00c0", "07041a0c0304050709", "07058302062d000100",
            "070500000000000000", "a50c0000000000000000", "a50c00008302062d0001", 1,
        ),
    ],
)
async def test_alarm_writes_and_verifies_each_app_dialect(
    receiver, monkeypatch, name, advertisement, query, clock, table, clear, empty, armed, repeats,
):
    _, controller, client, writer = receiver
    reader = _enable_alarm_gatt(client, writer)
    now = datetime(2026, 12, 3, 5, 7, 9, tzinfo=UTC)
    monkeypatch.setattr("custom_components.adjustable_bed.beds.dandy_home.dt_util.now", lambda: now)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.dandy_home.async_freshest_raw_advertisements",
        lambda *_: ((name, advertisement),),
    )
    reply = empty

    async def write(char, frame, *, response):
        nonlocal reply
        assert char is writer and response
        if frame.hex() == table:
            reply = armed
        elif frame.hex() == clear:
            reply = empty
        if frame.hex() == query:
            callback = client.start_notify.await_args.args[1]
            callback(reader, bytearray.fromhex(reply))

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await controller.configure_alarm(AlarmRequest(
            enabled=True, hour=6, minute=45, weekdays=(0, 6), wake_action="memory_1",
            confirm_custom_position=True, reference_time=now,
        ))
    actual = [call.args[1].hex() for call in client.write_gatt_char.await_args_list]
    assert actual == [query, clock, *[table] * repeats, query]
    assert controller.protocol_diagnostics["alarm_status"]["time"] == "06:45"

    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await controller.configure_alarm(AlarmRequest(enabled=False, reference_time=now))
    actual = [call.args[1].hex() for call in client.write_gatt_char.await_args_list]
    assert actual == [query, *[clear] * repeats, query]
    assert controller.protocol_diagnostics["alarm_status"]["time"] is None
    assert controller.persisted_app_state["owned_alarm"] is None


async def test_only_the_owners_own_refresh_lets_a_foreign_alarm_be_cleared(receiver, monkeypatch):
    """Neither the connect-time read nor a refused attempt counts as having seen the alarm."""
    _, controller, client, writer = receiver
    reader = _enable_alarm_gatt(client, writer)
    now = datetime(2026, 12, 3, 5, 7, 9, tzinfo=UTC)
    monkeypatch.setattr("custom_components.adjustable_bed.beds.dandy_home.dt_util.now", lambda: now)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.dandy_home.async_freshest_raw_advertisements",
        lambda *_: (("receiver", OK6),),
    )
    foreign = profile.Version6AlarmStatus("06:45", 0x83, 14, False)
    empty = profile.Version6AlarmStatus(None, 0, None, False)
    stored = foreign

    async def write(_char, frame, *, response):
        nonlocal stored
        if frame == profile.alarm_frame(profile.V6, empty):
            stored = empty
        elif frame == profile.ALARM_QUERIES[profile.V6]:
            client.start_notify.await_args.args[1](
                reader, bytearray(profile.alarm_frame(profile.V6, stored))
            )

    client.write_gatt_char.side_effect = write
    clear = AlarmRequest(enabled=False, confirm_custom_position=True, reference_time=now)
    with virtual_clock():
        await controller.async_after_connect(Mock())
        for _ in range(2):
            with pytest.raises(ServiceValidationError) as error:
                await controller.configure_alarm(clear)
            assert error.value.translation_key == "dandy_home_alarm_conflict"
        assert stored == foreign
        await controller.refresh_alarm_status()
        await controller.configure_alarm(clear)
        assert stored == empty
        # The same alarm set again later is a new one the owner has not looked at.
        stored = foreign
        with pytest.raises(ServiceValidationError) as error:
            await controller.configure_alarm(clear)
        assert error.value.translation_key == "dandy_home_alarm_conflict"
        # So is one that replaced another alarm, also when only a refused clock sync saw that.
        await controller.refresh_alarm_status()
        stored = profile.Version6AlarmStatus("06:46", 0x10, 14, False)
        with pytest.raises(ServiceValidationError):
            await controller.sync_clock()
        stored = foreign
        with pytest.raises(ServiceValidationError) as error:
            await controller.configure_alarm(clear)
        assert error.value.translation_key == "dandy_home_alarm_conflict"
    assert stored == foreign


@pytest.mark.parametrize("case", ["legacy", "owned_near", "foreign_matching", "invalid_batch"])
async def test_alarm_admission_checks_receiver_and_batch_before_setting_writes(receiver, monkeypatch, case):
    _, controller, client, writer = receiver
    reader = _enable_alarm_gatt(client, writer)
    now = datetime(2026, 12, 3, 5, 7, 40, tzinfo=UTC)
    dialect = profile.LEGACY if case == "legacy" else profile.V6
    advertisement = bytes.fromhex("08ff5900444f540002") if case == "legacy" else OK6
    monkeypatch.setattr("custom_components.adjustable_bed.beds.dandy_home.dt_util.now", lambda: now)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.dandy_home.async_freshest_raw_advertisements",
        lambda *_: (("receiver", advertisement),),
    )
    alarm = AlarmRequest(
        enabled=True, hour=6, minute=45, wake_action="memory_1",
        confirm_custom_position=True, reference_time=now,
    )
    if case == "owned_near":
        current = profile.Version6AlarmStatus("05:08", 0x10, 0x0E, False)
        controller.restore_persisted_app_state({
            "alarm_dialect": "version_6",
            "owned_alarm": {"time": "05:08", "day_mask": 0x10, "position_code": 0x0E,
                            "secondary_data_present": False},
            "once_at": "2026-12-03T05:08:00+00:00",
        })
    elif case == "invalid_batch":
        current = profile.Version6AlarmStatus(None, 0, None, False)
    else:
        current = profile.alarm_target(dialect, alarm)

    query = profile.ALARM_QUERIES[dialect]
    queried = False

    async def write(char, frame, *, response):
        nonlocal queried
        assert response and char is writer and frame == query
        queried = True
        callback = client.start_notify.await_args.args[1]
        reply = (
            bytes.fromhex("a50c00001002062d0001") if case == "legacy"
            else profile.alarm_frame(dialect, current)
        )
        callback(reader, bytearray(reply))

    def rejected_batch():
        assert queried
        raise ServiceValidationError("Another selected receiver disconnected")

    client.write_gatt_char.side_effect = write
    match case:
        case "legacy":
            with pytest.raises(ServiceValidationError) as error:
                await controller.sync_clock()
            assert error.value.translation_key == "dandy_home_alarm_too_near"
        case "owned_near":
            with pytest.raises(ServiceValidationError) as error:
                await controller.configure_alarm(alarm)
            assert error.value.translation_key == "dandy_home_alarm_too_near"
        case "foreign_matching":
            await controller.configure_alarm(alarm)
            assert controller.persisted_app_state["owned_alarm"] is None
            assert controller.persisted_app_state["once_at"] is None
        case "invalid_batch":
            with (
                ALARM_WRITE_ADMISSION.set(rejected_batch),
                pytest.raises(ServiceValidationError, match="Another selected receiver disconnected"),
            ):
                await controller.configure_alarm(alarm)
    client.write_gatt_char.assert_awaited_once()


async def test_save_holds_the_preset_for_the_app_stream_without_a_final_stop(receiver):
    _, controller, client, _ = receiver
    with virtual_clock():
        await controller.program_memory(1)
    frames = [call.args[1] for call in client.write_gatt_char.await_args_list]
    memory = bytes.fromhex("05020000200000")
    assert frames == [STOP, memory, STOP, STOP, *[memory] * 18]


@pytest.mark.parametrize("recognized", [True, False])
async def test_automatic_clock_sync_requires_a_recognized_receiver(receiver, monkeypatch, recognized):
    _, controller, client, writer = receiver
    reader = _enable_alarm_gatt(client, writer)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.dandy_home.async_freshest_raw_advertisements",
        lambda *_: (("receiver", OK6 if recognized else b""),),
    )
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.dandy_home.dt_util.now",
        lambda: datetime(2026, 12, 3, 5, 7, 9, tzinfo=UTC),
    )

    async def write(char, frame, *, response):
        assert char is writer and response
        if frame.hex() == "e28003009a":
            callback = client.start_notify.await_args.args[1]
            callback(reader, bytearray.fromhex("ed80030000000000000000000000008f"))

    client.write_gatt_char.side_effect = write
    await controller.async_after_connect(Mock())
    assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == (
        ["e28003009a", "e780017e0b03050709f6"] if recognized else []
    )


@pytest.mark.parametrize("stop_fails", [False, True])
async def test_alarm_button_waits_for_the_active_hold_and_its_stop_burst(
    hass, receiver, monkeypatch, stop_fails,
):
    coordinator, controller, client, writer = receiver
    reader = _enable_alarm_gatt(client, writer)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.dandy_home.async_freshest_raw_advertisements",
        lambda *_: (("receiver", OK6),),
    )
    first = asyncio.Event()
    frames = []

    async def write(_, frame, *, response):
        frames.append(frame.hex())
        if frame == STOP and stop_fails:
            raise BleakError("STOP refused")
        if frame == bytes.fromhex("e28003009a"):
            assert response
            assert (subscribed := client.start_notify.await_args) is not None
            subscribed.args[1](reader, bytearray.fromhex(ALARM_REPLY))
        first.set()

    client.write_gatt_char.side_effect = write
    refresh = next(spec for spec in controller.controller_button_specs if spec.diagnostic)
    entity = button.ControllerActionButton(coordinator, refresh)
    entity.hass = hass

    with virtual_clock():
        move = asyncio.create_task(_async_timed_move([(coordinator, "both")], "back", "up", 500))
        await first.wait()
        if stop_fails:
            with pytest.raises(BedNotConnectedError) as error:
                await entity.async_press()
            assert error.value.translation_key == "bed_stop_unconfirmed"
            assert isinstance((await asyncio.gather(move, return_exceptions=True))[0], Exception)
            client.start_notify.assert_not_awaited()
        else:
            await entity.async_press()
            await move

        hold_and_stop = ["05020000000100"] * 2 + [STOP.hex()] * 3
        assert frames == hold_and_stop + ([] if stop_fails else ["e28003009a"])
        if stop_fails:
            stop_fails = False
            await coordinator.async_stop_command()
            await entity.async_press()
            assert frames == hold_and_stop + [STOP.hex()] * 3 + ["e28003009a"]
        assert [
            call.kwargs["response"]
            for call in client.write_gatt_char.await_args_list
            if call.args[1] == STOP
        ] == [False, False, True] * (frames.count(STOP.hex()) // 3)


async def test_alarm_query_does_not_retry_after_bluez_busy(receiver, monkeypatch):
    _, controller, client, writer = receiver
    reader = _enable_alarm_gatt(client, writer)
    packets = [("receiver", OK6)]
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.dandy_home.async_freshest_raw_advertisements",
        lambda *_: tuple(packets),
    )

    async def busy(message):
        assert bytes(message.body[0]).hex() == "e28003009a"
        packets[:] = [("receiver", bytes.fromhex("04 ff 4f 4b 35"))]
        return Message(
            message_type=MessageType.ERROR, reply_serial=1, error_name=BLUEZ_ERROR_IN_PROGRESS,
        )

    native = client._backend._bus.call
    native.side_effect = busy
    with pytest.raises(BleakError, match="InProgress"):
        await controller.refresh_alarm_status()

    native.assert_awaited_once()
    client.stop_notify.assert_awaited_once_with(reader)
    assert controller.protocol_diagnostics == {}


async def test_bluez_alarm_read_uses_a_separate_raw_advertisement(receiver, monkeypatch):
    _, controller, client, writer = receiver
    reader = _enable_alarm_gatt(client, writer)
    seen = advertisement_time_marker()
    proxy = SimpleNamespace(
        advertisement=SimpleNamespace(rssi=-60), ble_device=SimpleNamespace(name="Receiver"),
        scanner=SimpleNamespace(
            source="proxy",
            serialize_discovered_devices=lambda: SimpleNamespace(
                discovered_device_timestamps={ADDRESS: seen},
                discovered_device_raw={ADDRESS: OK6},
            ),
        ),
    )
    bluez = SimpleNamespace(
        advertisement=SimpleNamespace(rssi=-50), ble_device=SimpleNamespace(name="Receiver"),
        scanner=SimpleNamespace(
            source="hci0",
            serialize_discovered_devices=lambda: SimpleNamespace(
                discovered_device_timestamps={}, discovered_device_raw={},
            ),
        ),
    )
    sightings = [proxy]
    monkeypatch.setattr(
        "homeassistant.components.bluetooth.async_scanner_devices_by_address",
        lambda *_args, **_kwargs: sightings,
    )

    async def write(_, frame, *, response):
        if frame != STOP:
            assert response and frame.hex() == "e28003009a"
            notify = client.start_notify.await_args.args[1]
            notify(reader, bytearray.fromhex(ALARM_REPLY))

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await controller.stop_all()
        await controller.refresh_alarm_status()
    assert len(client._backend._bus.call.await_args_list) == 2
    assert "alarm_status" in controller.protocol_diagnostics

    sightings.append(bluez)
    with pytest.raises(ServiceValidationError):
        await controller.refresh_alarm_status()
    sightings[:] = [bluez]
    with pytest.raises(ServiceValidationError):
        await controller.refresh_alarm_status()
    assert len(client._backend._bus.call.await_args_list) == 2


async def test_stop_recovery_rechecks_advertisement_after_bluez_busy(receiver, monkeypatch):
    _, controller, client, writer = receiver
    _enable_alarm_gatt(client, writer)
    packets = [("receiver", OK6)]
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.dandy_home.async_freshest_raw_advertisements",
        lambda *_: tuple(packets),
    )

    async def busy(message):
        assert bytes(message.body[0]) == STOP
        packets.clear()
        return Message(
            message_type=MessageType.ERROR, reply_serial=1, error_name=BLUEZ_ERROR_IN_PROGRESS,
        )

    native = client._backend._bus.call
    recovered_write = native.side_effect
    native.side_effect = busy
    with virtual_clock():
        await controller.stop_all()
    native.assert_awaited_once()
    assert [(c.args[1], c.kwargs["response"]) for c in client.write_gatt_char.await_args_list] == [
        (STOP, False), (STOP, False),
    ]

    packets.append(("receiver", OK6))
    with pytest.raises(BedNotConnectedError) as error:
        await controller.refresh_alarm_status()
    assert error.value.translation_key == "bed_stop_unconfirmed"
    client.start_notify.assert_not_awaited()

    native.side_effect = recovered_write
    with virtual_clock():
        await controller.stop_all()
    assert client.write_gatt_char.await_args.kwargs["response"] is True


@pytest.mark.parametrize("failure", [None, "last", "refused", "dropped"])
async def test_a_stop_sent_through_a_proxy_allows_alarms_again(receiver, monkeypatch, failure):
    """A proxy can't confirm STOP, so sending it without an error has to do."""
    coordinator, controller, client, writer = receiver
    reader = _enable_alarm_gatt(client, writer)
    client._backend = Mock(spec=ESPHomeClient)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.dandy_home.async_freshest_raw_advertisements",
        lambda *_: (("receiver", OK6),),
    )
    broken = failure in ("refused", "dropped")
    stops = 0

    async def write(_, frame, *, response):
        nonlocal stops
        if frame.hex() == "e28003009a":
            client.start_notify.await_args.args[1](reader, bytearray.fromhex(ALARM_REPLY))
        elif frame != STOP:
            if failure == "dropped":
                client.is_connected = False
        else:
            stops += 1
            if broken or (failure == "last" and stops == 3):
                raise BleakError("STOP refused")

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        if not broken:
            await controller.move("back", True, 0.5)
        else:
            with pytest.raises((BleakError, ConnectionError)):
                await controller.move("back", True, 0.5)
            client.is_connected = True
            with pytest.raises(BedNotConnectedError) as error:
                await controller.refresh_alarm_status()
            assert error.value.translation_key == "bed_stop_unconfirmed"
            client.start_notify.assert_not_awaited()
            broken = False
            await controller.stop_all()
        writes = client.write_gatt_char.await_args_list
        assert not any(call.kwargs["response"] for call in writes if call.args[1] == STOP)
        await controller.refresh_alarm_status()
    assert "alarm_status" in controller.protocol_diagnostics


async def test_alarm_button_rechecks_the_latest_route_after_subscribing(hass, receiver, monkeypatch):
    coordinator, controller, client, writer = receiver
    reader = _enable_alarm_gatt(client, writer)
    packets = [("receiver", OK6)]

    async def subscribe(char, callback):
        assert char is reader
        packets.append(("receiver", bytes.fromhex("04 ff 4f 4b 35")))

    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.dandy_home.async_freshest_raw_advertisements",
        lambda *_: tuple(packets),
    )
    client.start_notify.side_effect = subscribe
    refresh = next(spec for spec in controller.controller_button_specs if spec.diagnostic)
    entity = button.ControllerActionButton(coordinator, refresh)
    entity.hass = hass

    with pytest.raises(ServiceValidationError) as error:
        await entity.async_press()

    assert error.value.translation_key == "feature_not_supported"
    client.write_gatt_char.assert_not_awaited()
    client.stop_notify.assert_awaited_once_with(reader)


@pytest.mark.parametrize("drop_during_hold", [False, True])
async def test_unresolved_stop_blocks_alarm_after_coordinator_reconnect(
    hass, mock_coordinator_connected, mock_establish_connection, monkeypatch, drop_during_hold,
):
    entry = MockConfigEntry(domain=DOMAIN, data={
        CONF_ADDRESS: ADDRESS, CONF_DANDY_HOME_CONFIRMED_ADDRESS: ADDRESS,
        CONF_BED_TYPE: BED_TYPE_DANDY_HOME, CONF_CONNECTION_MODE: "always",
    })
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    original, original_writer = _client()
    successor, successor_writer = _client()
    _enable_alarm_gatt(original, original_writer)
    successor_reader = _enable_alarm_gatt(successor, successor_writer)

    async def disconnect_original():
        original.is_connected = False

    async def disconnect_successor():
        successor.is_connected = False

    original.disconnect = AsyncMock(side_effect=disconnect_original)
    successor.disconnect = AsyncMock(side_effect=disconnect_successor)
    mock_establish_connection.side_effect = [original, successor]
    packets = []
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.dandy_home.async_freshest_raw_advertisements",
        lambda *_: tuple(packets),
    )

    async def original_write(_, frame, *, response):
        if frame == STOP:
            raise BleakError("STOP refused")
        if drop_during_hold:
            original.is_connected = False
            assert (connection := mock_establish_connection.await_args) is not None
            connection.kwargs["disconnected_callback"](original)

    async def reply_to_query(_, frame, *, response):
        if frame != STOP:
            assert response and frame.hex() == "e28003009a"
            assert (subscribed := successor.start_notify.await_args) is not None
            subscribed.args[1](successor_reader, bytearray.fromhex(ALARM_REPLY))

    original.write_gatt_char.side_effect = original_write
    successor.write_gatt_char.side_effect = reply_to_query
    try:
        with virtual_clock():
            assert await coordinator.async_connect()
            packets.append(("receiver", OK6))
            controller = coordinator.controller
            assert isinstance(controller, DandyHomeController)
            refresh = next(spec for spec in controller.controller_button_specs if spec.diagnostic)
            entity = button.ControllerActionButton(coordinator, refresh)
            entity.hass = hass
            move = _async_timed_move([(coordinator, "both")], "back", "up", 500)
            movement = bytes.fromhex("05020000000100")
            if drop_during_hold:
                await asyncio.gather(move, return_exceptions=True)
                expected = [movement]
            else:
                with pytest.raises(BedCommandFailedError, match="STOP refused"):
                    await move
                expected = [movement, movement, STOP, STOP, STOP]
                await coordinator.async_disconnect()
            assert [call.args[1] for call in original.write_gatt_char.await_args_list] == expected
            assert coordinator.controller is None
            assert await coordinator.async_connect()
            assert coordinator.client is successor and coordinator.controller is not controller

            with pytest.raises(BedNotConnectedError) as error:
                await entity.async_press()
            assert error.value.translation_key == "bed_stop_unconfirmed"
            successor.start_notify.assert_not_awaited()
            successor.write_gatt_char.assert_not_awaited()

            # The first STOP succeeds before the selector arrives. The two
            # subsequent attempts see it but fail, so the read must stay blocked.
            packets.clear()
            seen_during_stop = []

            async def mixed_stop(_, frame, *, response):
                assert frame == STOP
                saw_ok6 = bool(packets)
                seen_during_stop.append((saw_ok6, response))
                if saw_ok6:
                    raise BleakError("STOP refused on qualified attempt")
                packets.append(("receiver", OK6))

            successor.write_gatt_char.side_effect = mixed_stop
            await coordinator.async_stop_command()
            assert seen_during_stop == [(False, False), (True, False), (True, True)]
            successor.write_gatt_char.side_effect = reply_to_query
            with pytest.raises(BedNotConnectedError) as error:
                await entity.async_press()
            assert error.value.translation_key == "bed_stop_unconfirmed"
            successor.start_notify.assert_not_awaited()

            async def no_stop_ack(_, frame, *, response):
                assert frame == STOP
                if response:
                    raise BleakError("Receiver did not acknowledge STOP")

            successor.write_gatt_char.side_effect = no_stop_ack
            await coordinator.async_stop_command()
            with pytest.raises(BedNotConnectedError) as error:
                await entity.async_press()
            assert error.value.translation_key == "bed_stop_unconfirmed"
            successor.start_notify.assert_not_awaited()

            # A link whose alarm dialect is uncertain can't confirm STOP either, so
            # sending it without an error is enough there.
            successor.write_gatt_char.side_effect = reply_to_query
            packets.clear()
            await coordinator.async_stop_command()
            packets.append(("receiver", OK6))
            await entity.async_press()
            writes = successor.write_gatt_char.await_args_list
            assert [call.args[1] for call in writes] == [
                *([STOP] * 9), bytes.fromhex("e28003009a"),
            ]
            assert [call.kwargs["response"] for call in writes] == [
                *([False, False, True] * 2), False, False, False, True,
            ]
    finally:
        await coordinator.async_shutdown()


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
    assert [spec.key for spec in controller.motor_control_specs] == ["back", "legs", "head"]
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
            and not entity.entity_description.is_program_button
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
