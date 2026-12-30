"""W.Silver setup, exposed controls and clock negotiation for the 1.1.23 routes."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.device import BLEDevice
from bleak.backends.service import BleakGATTService, BleakGATTServiceCollection
from homeassistant.components.cover import CoverEntityFeature
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.richmat_mh import protocol
from custom_components.adjustable_bed.beds.richmat_mh.controller import (
    ALARM_STATUS_KEY,
    ANGLE_KEYS,
    DETECTION_RESULTS_KEY,
    INTENSITY_KEYS,
    MOTOR_MODE_KEY,
    SMART_LIGHT_LOCK_KEY,
    SNORE_KEY,
    Control,
)
from custom_components.adjustable_bed.beds.ruf_richmat.controller import (
    CALENDAR_ALARM_COUNT,
    CALENDAR_ALARMS,
    CALL_ALARM_RESULTS,
    AppClassifier,
)
from custom_components.adjustable_bed.codec.motomotion import TIMER_PREFIX
from custom_components.adjustable_bed.command_scheduler import current_command_context
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.profile_id import resolve_profile_id
from custom_components.adjustable_bed.runtime_data import entry_runtime
from tests.hold_lease_wire import virtual_clock
from tests.pair_mode import CONF_PAIR_CONNECTION_MODE
from tests.test_paired_setup import LEFT_ADDR, PAIR_ID, RIGHT_ADDR, _paired_entry_data
from tests.test_richmat_family_flow import ADDRESS, answer, setup_flow
from tests.wsilver_vectors import CALL_CLOCK, CONTROLS, END, INIT_V2

BED_TYPE = "wsilver_products"
WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
NOTIFY = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"


def test_corrected_wire_literals():
    for model in CONTROLS.values():
        for frame in model.values():
            assert protocol.control_frame(int(frame[6:8], 16)).hex() == frame
    assert tuple(frame.hex() for frame in protocol.clock_frames(22, 45, 12)) == CALL_CLOCK


@pytest.mark.parametrize("version", [1, 2])
def test_alarm_result_checksum_releases_receiver_state(version):
    classifier = AppClassifier("wsilver2")
    assert classifier.feed(bytes((0x6E, 0x90, 0, version, 0xFF))) == [
        protocol.Event("version", f"000{version}")
    ]
    for slot, enabled, raw in (
        (1, True, "6e07010177"),
        (1, False, "6e07010278"),
        (2, True, "6e07020178"),
        (2, False, "6e07020279"),
        (3, True, "6e07030179"),
        (3, False, "6e0703027a"),
    ):
        classifier.expect_countdown(slot, enabled=enabled)
        assert classifier.feed(bytes.fromhex(raw)) == [protocol.Event("alarm", raw)]
        assert classifier.feed(bytes.fromhex(raw)) == []
    classifier.expect_countdown(1, enabled=True)
    assert classifier.feed(bytes.fromhex("6e07")) == []
    assert len(classifier.buffer) == 4
    assert classifier.feed(bytes.fromhex("010176")) == []
    assert not classifier.buffer
    assert classifier.feed(bytes.fromhex("6e07010177")) == [
        protocol.Event("alarm", "6e07010177"),
    ]
    assert classifier.feed(bytes.fromhex("6e07010177")) == []


@pytest.mark.parametrize(("report", "kind"), [
    ("6e900001ff", "version"),
    ("6e900002ff", "version"),
    ("6e09010179", "init"),
    ("6e200a01030201000aa9", "extended"),
    ("6e90c3410507", "detection_result"),
    ("6e90c421e3", "detection_result"),
    ("5e1a00010102020303020403050106000702080109020b0102071ee9", "mattress_init"),
    ("5e01010262", "mattress"),
    ("5e010b0102071e92", "mattress"),
    ("5e010b010300006e", "mattress"),
    ("5e020b107b", "mattress"),
    ("5e1b00010102020103020403050106020703080109020a030b020203061efb", "waist_init"),
    ("5e03040368", "waist"),
    ("5e030b107c", "waist"),
    ("5e030b010103061e95", "waist"),
    ("6e07010278", "snore"),
])
def test_wsilver_retained_reports_survive_every_split_with_neighboring_records(report, kind):
    packet = bytes.fromhex(report)
    neighbor = bytes.fromhex("6e09010078")
    init = protocol.Event("init", protocol.RX_ALARM)
    expected = [protocol.Event(kind, report)]
    if kind == "version":
        expected = [protocol.Event(kind, report[4:8])]
    if kind == "detection_result":
        expected = [protocol.detection_event(report)]
    if kind == "mattress_init":
        expected.insert(0, protocol.Event("init", protocol.RX_MATTRESS))
    for split in range(1, len(packet)):
        classifier = AppClassifier("wsilver2")
        classifier.diagnostics_enabled = True
        if kind == "snore":
            classifier.expect_result("SNORE")
        assert classifier.feed(neighbor + packet[:split]) == [init]
        assert classifier.feed(packet[split:] + neighbor) == [*expected, init]
        assert not classifier.buffer


@pytest.mark.parametrize("report", ["6e90c101c0", "6e90c421e3", "6e90c3410507"])
def test_wsilver_keeps_a_partial_report_after_diagnostics(report):
    packet = bytes.fromhex("6e09010078")
    for split in range(1, len(packet) + 1):
        classifier = AppClassifier("wsilver2")
        if report == protocol.RX_DETECTION:
            classifier.rx_type = "INIT"
        else:
            classifier.diagnostics_enabled = True
        first = classifier.feed(bytes.fromhex(report) + packet[:split])
        second = classifier.feed(packet[split:]) if split < len(packet) else []
        assert first + second == [
            protocol.detection_event(report),
            protocol.Event("init", protocol.RX_ALARM),
        ]
        assert not classifier.buffer


def test_wsilver_discards_a_mattress_alarm_with_two_checksum_valid_boundaries():
    classifier = AppClassifier("wsilver2")
    # Valid as either a short off report plus a partial music header or one
    # long off report. Neither length can be selected from this notification.
    assert classifier.feed(bytes.fromhex("5e010b006a6e90d2")) == []
    assert not classifier.buffer
    assert classifier.feed(bytes.fromhex("5e010b107a")) == [
        protocol.Event("mattress", "5e010b107a"),
    ]


@pytest.mark.parametrize("snore_first", [False, True])
def test_shared_alarm_and_snore_cancel_receipt_does_not_choose_between_writers(snore_first):
    classifier = AppClassifier("wsilver2")
    if snore_first:
        classifier.expect_result("SNORE")
    classifier.expect_countdown(1, enabled=False)
    if not snore_first:
        classifier.expect_result("SNORE")
    cancel_receipt = bytes.fromhex("6e07010278")
    assert classifier.feed(cancel_receipt) == []

    classifier.expect_countdown(1, enabled=True)
    assert classifier.feed(bytes.fromhex("6e07010177")) == [
        protocol.Event("alarm", "6e07010177"),
    ]
    classifier.expect_countdown(1, enabled=False)
    assert classifier.feed(cancel_receipt) == []
    assert classifier.feed(cancel_receipt) == []


async def _entry_from_app(hass, model, *, address=ADDRESS, connection_mode="always"):
    flow = setup_flow(hass, "QRRM0001", **{CONF_ADDRESS: address})
    form, _ = await answer(flow, "wsilver2")
    assert form["step_id"] == "profile_questions"
    selection = {const.CONF_PROTOCOL_VARIANT: f"model_{model}"}
    assert form["data_schema"](selection) == selection
    with patch.object(AdjustableBedConfigFlow, "_verification_possible", return_value=False):
        result = await flow.async_step_profile_questions(selection)
        if result.get("step_id") == "finish_settings":
            result = await flow.async_step_finish_settings(
                {const.CONF_NAME: "W.Silver bed", const.CONF_CONNECTION_MODE: "always"}
            )
    data = result["data"]
    assert data[const.CONF_BED_TYPE] == BED_TYPE
    assert data[const.CONF_PROTOCOL_VARIANT] == f"model_{model}"
    assert resolve_profile_id(data).endswith(f":model_{model}")
    data[const.CONF_CONNECTION_MODE] = connection_mode
    entry = MockConfigEntry(
        domain=const.DOMAIN, title="W.Silver bed", data=data, version=flow.VERSION
    )
    entry.add_to_hass(hass)
    return entry


def _receiver(client, extras, *, reply_delay=0, write_with_response=False):
    service = BleakGATTService(None, 1, SERVICE)
    properties = ["write"] if write_with_response else ["write-without-response"]
    tx = BleakGATTCharacteristic(None, 2, WRITE, properties, lambda: 20, service)
    rx = BleakGATTCharacteristic(None, 3, NOTIFY, ["notify"], lambda: 20, service)
    collection = BleakGATTServiceCollection()
    collection.add_service(service)
    collection.add_characteristic(tx)
    collection.add_characteristic(rx)
    client.services = collection
    callback = None

    async def start_notify(_, receive):
        nonlocal callback
        callback = receive

    async def write(_, frame, **_kwargs):
        if reply := extras.get(bytes(frame).hex()):
            assert callback is not None
            for packet in (reply,) if isinstance(reply, str) else reply:
                if reply_delay:
                    await asyncio.sleep(reply_delay)
                callback(rx, bytearray.fromhex(packet))

    client.start_notify = AsyncMock(side_effect=start_notify)
    client.write_gatt_char = AsyncMock(side_effect=write)

    def notify(hex_packet):
        assert callback is not None
        callback(rx, bytearray.fromhex(hex_packet))

    return notify


def _frames(client):
    return [bytes(call.args[1]).hex() for call in client.write_gatt_char.await_args_list]


@pytest.fixture
def wsilver_radio(mock_establish_connection, mock_async_ble_device_from_address):
    clients = {}
    names = {}
    mock_async_ble_device_from_address.side_effect = lambda _hass, address, **_: BLEDevice(
        address, names.get(address, "Test Bed"), {"source": "local"}
    )

    async def connect(_client_class, device, *_args, **_kwargs):
        client = clients[device.address]
        client.is_connected = True
        return client

    mock_establish_connection.side_effect = connect

    def radio(address, replies, *, write_with_response=False, name="Test Bed"):
        names[address] = name
        client = clients[address] = MagicMock(spec=BleakClient)
        client.address = address
        client.mtu_size = 23
        client.is_connected = False

        async def disconnect():
            client.is_connected = False

        client.disconnect = AsyncMock(side_effect=disconnect)
        notify = _receiver(
            client, replies, reply_delay=0.01, write_with_response=write_with_response
        )
        return client, notify

    return radio


@pytest.mark.parametrize(
    ("model", "clock_frames"),
    [
        *(
            (model, CALL_CLOCK)
            for model in ("2i", "3i", "4i", "7irm", "amrn", "cerm", "elrm", "kwrm", "lprm")
        ),
        ("czrn", ("6e200c08020169584a780028", "6e200d080301380102162d0c31")),
    ],
)
async def test_clock_reaches_registered_service_on_selected_page(
    hass,
    mock_bleak_client,
    mock_coordinator_connected,
    enable_custom_integrations,
    model,
    clock_frames,
):
    entry = await _entry_from_app(hass, model)
    replies = {"6e9a000008": "6e900002ff", "6e08010178": "6e09010078"}
    _receiver(mock_bleak_client, {} if model == "czrn" else replies)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert await runtime.async_ensure_connected()
    await hass.async_block_till_done()

    controller = runtime.controller
    assert controller.supports_clock_sync
    assert controller.alarm_capability is not None
    entity = next(
        item
        for item in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if item.domain == "cover"
    )
    assert entity.device_id is not None
    mock_bleak_client.write_gatt_char.reset_mock()
    with (
        patch.object(dt_util, "now", return_value=datetime(2026, 1, 2, 22, 45, 12, tzinfo=UTC)),
        virtual_clock(),
    ):
        await hass.services.async_call(
            const.DOMAIN,
            "sync_clock",
            {"device_id": entity.device_id},
            blocking=True,
        )
    assert _frames(mock_bleak_client) == list(clock_frames)


@pytest.mark.parametrize(
    ("model", "version", "slot", "wake", "expected"),
    [
        ("2i", 2, None, "memory_1", ("6e050f0082", "6e06002ea2")),
        ("3i", 2, None, "memory_1", ("6e050f0082", "6e06002ea2")),
        ("4i", 2, None, "memory_1", ("6e050f0082", "6e06002ea2")),
        ("3i_2", 1, None, "memory_1", ("6e050f0082", "6e06002ea2")),
        ("4i_2", 2, None, "memory_1", ("6e050f0082", "6e06002ea2")),
        ("4it", 2, None, "memory_1", ("6e050f0082", "6e06002ea2")),
        ("5i", 2, None, "memory_1", ("6e050f0082", "6e06002ea2")),
        ("6i", 2, None, "memory_1", ("6e050f0082", "6e06002ea2")),
        ("7i", 2, None, "memory_1", ("6e050f0082", "6e06002ea2")),
        ("cerm", 2, None, "tv", ("6e050f0082", "6e060058cc")),
        ("elrm", 2, None, "anti_snore", ("6e050f0082", "6e060046ba")),
        ("kwrm", 2, None, "memory_2", ("6e050f0082", "6e06002fa3")),
        ("lprm", 2, None, "memory_2", ("6e050f0082", "6e06002fa3")),
        ("7irm", 2, 1, None, ("6e050f0183", "6e06002ea2")),
        ("7irm", 1, 2, None, ("6e050f0284", "6e06002fa3")),
        ("7irm", 2, 3, None, ("6e050f0385", "6e060030a4")),
        ("amrn", 2, 3, None, ("6e050f0385", "6e060030a4")),
        ("mqrm", 0, None, "zero_g_2", ("6e050f0082", "6e06006bdf")),
        ("msrm", 0, None, "zero_g_2", ("6e050f0082", "6e06006bdf")),
        ("murm", 0, None, "zero_g_2", ("6e050f0082", "6e06006bdf")),
        ("murm", 0, None, "head_up", ("6e050f0082", "6e06003db1")),
        ("t9rm", 0, None, "head_massage_down", ("6e050f0082", "6e06004dc1")),
    ],
)
async def test_call_alarm_layouts(hass, wsilver_radio, enable_custom_integrations, model, version, slot, wake, expected):
    entry = await _entry_from_app(hass, model)
    replies: dict[str, str | tuple[str, ...]] = {
        "6e08010178": "6e09010179" if version == 1 else "6e09010078",
    }
    if version:
        replies["6e9a000008"] = ("6e90", f"000{version}ff")
    client, _ = wsilver_radio(ADDRESS, replies)
    assert await hass.config_entries.async_setup(entry.entry_id)
    device = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)[0]
    client.write_gatt_char.reset_mock()
    data = {"device_id": device.id, "time": "23:00:00"}
    if slot is not None:
        data["slot"] = slot
    if wake is not None:
        data["wake_action"] = wake
    action = "wsilver_countdown_alarm" if model == "amrn" else "set_alarm"
    if action == "set_alarm":
        data["enabled"] = True
    with patch.object(dt_util, "now", return_value=datetime(2026, 1, 2, 22, 45, 12, tzinfo=UTC)), virtual_clock():
        await hass.services.async_call(const.DOMAIN, action, data, blocking=True)
    assert _frames(client) == list(expected)
    client.write_gatt_char.reset_mock()
    data = {"device_id": device.id, **({"slot": slot} if slot else {})}
    if action == "set_alarm":
        data["enabled"] = False
    with virtual_clock():
        await hass.services.async_call(const.DOMAIN, action, data, blocking=True)
    assert _frames(client) == [
        {None: "6e05000073", 1: "6e05000174", 2: "6e05000275", 3: "6e05000376"}[slot],
        "6e06000074",
    ]


async def test_amrn_countdown_keeps_one_occurrence_across_live_preflight(
    hass, wsilver_radio, enable_custom_integrations,
):
    from custom_components.adjustable_bed.beds.richmat_mh import services

    clients, devices = [], []
    replies = {"6e9a000008": "6e900002ff", "6e08010178": "6e09010078"}
    for address in (ADDRESS, "11:22:33:44:55:77"):
        entry = await _entry_from_app(hass, "amrn", address=address)
        client, _ = wsilver_radio(address, replies)
        assert await hass.config_entries.async_setup(entry.entry_id)
        clients.append(client)
        devices.append(_device_id(hass, entry))
        await entry_runtime(hass, entry.entry_id).async_disconnect()
        client.write_gatt_char.reset_mock()

    now = datetime(2026, 1, 2, 22, 59, 55, tzinfo=UTC)
    preflight = services._preflight_each

    async def after_minute_boundary(*args, **kwargs):
        nonlocal now
        checked = await preflight(*args, **kwargs)
        now = datetime(2026, 1, 2, 23, 0, 1, tzinfo=UTC)
        return checked

    with (
        patch.object(dt_util, "now", side_effect=lambda: now),
        patch.object(services, "_preflight_each", side_effect=after_minute_boundary),
        virtual_clock(),
    ):
        await hass.services.async_call(
            const.DOMAIN, "wsilver_countdown_alarm",
            {"device_id": devices, "slot": 3, "time": "23:00:00"}, blocking=True,
        )
    assert [_frames(client)[-2:] for client in clients] == [
        ["6e05010377", "6e060030a4"], ["6e05010377", "6e060030a4"],
    ]


@pytest.mark.parametrize("together", [False, True])
async def test_countdown_ack_survives_interleaved_memory_arrival(
    hass, wsilver_radio, enable_custom_integrations, together,
):
    entry = await _entry_from_app(hass, "7irm")
    memory, receipt = "6e9040306e", "6e0703027a"
    wsilver_radio(ADDRESS, {
        "6e9a000008": "6e900002ff",
        "6e08010178": "6e09010078",
        "6e06000074": memory + receipt if together else (memory, receipt),
    })
    assert await hass.config_entries.async_setup(entry.entry_id)
    with virtual_clock():
        await hass.services.async_call(
            const.DOMAIN, "set_alarm",
            {"device_id": _device_id(hass, entry), "slot": 3, "enabled": False},
            blocking=True,
        )
    assert entry_runtime(hass, entry.entry_id).controller_state.get(CALL_ALARM_RESULTS) == {
        3: "cancelled",
    }


@pytest.mark.parametrize("stopped_index", [0, 1])
async def test_amrn_countdown_stop_blocks_both_writers_before_first_gatt_submission(
    hass, wsilver_radio, enable_custom_integrations, stopped_index,
):
    replies = {"6e9a000008": "6e900002ff", "6e08010178": "6e09010078"}
    entries, clients = [], []
    for address in (ADDRESS, "11:22:33:44:55:77"):
        entry = await _entry_from_app(hass, "amrn", address=address)
        client, _ = wsilver_radio(address, replies)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        entries.append(entry)
        clients.append(client)
        client.write_gatt_char.reset_mock()

    runtimes = [entry_runtime(hass, entry.entry_id) for entry in entries]
    devices = [_device_id(hass, entry) for entry in entries]
    controller = runtimes[0].controller
    reached_writer = asyncio.Event()
    writer = controller._write_gatt_with_retry

    async def observe_alarm(char, frame, *args, **kwargs):
        if frame.startswith(b"\x6e\x05"):
            reached_writer.set()
        await writer(char, frame, *args, **kwargs)

    target = runtimes[stopped_index]
    mark = target.stop_epoch
    with patch.object(controller, "_write_gatt_with_retry", side_effect=observe_alarm):
        async with controller._ble_lock:
            alarm = asyncio.create_task(hass.services.async_call(
                const.DOMAIN, "wsilver_countdown_alarm",
                {"device_id": devices, "slot": 2, "time": "07:15"}, blocking=True,
            ))
            await asyncio.wait_for(reached_writer.wait(), 3)
            stop = asyncio.create_task(hass.services.async_call(
                const.DOMAIN, "stop_all", {"device_id": devices[stopped_index]}, blocking=True,
            ))
            async with asyncio.timeout(3):
                while target.stop_epoch == mark:
                    await asyncio.sleep(0)
        await asyncio.gather(alarm, stop)
    assert [_frames(client) for client in clients] == [
        [END] if index == stopped_index else [] for index in range(2)
    ]


@pytest.mark.parametrize(("model", "version", "set_slot", "cancel_slot", "cancel_first"), [
    ("esrn", 0, 1, 1, False),
    ("esrn", 1, 1, 1, True),
    ("7irm", 1, 2, 2, False),
    ("7irm", 2, 2, 3, False),
    ("7irm", 2, 2, 3, True),
])
async def test_countdown_receipts_follow_the_latest_request_for_each_slot(
    hass, wsilver_radio, enable_custom_integrations, model, version, set_slot, cancel_slot, cancel_first,
):
    entry = await _entry_from_app(hass, model)
    replies = {"6e08010178": "6e09010078"}
    if version:
        replies["6e9a000008"] = f"6e90000{version}ff"
    client, notify = wsilver_radio(ADDRESS, replies)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    data = {"device_id": _device_id(hass, entry)}
    enable = data | {"enabled": True, "time": "07:15"}
    disable = data | {"enabled": False}
    if model == "esrn":
        enable |= {"wake_action": "alarm_mode", "confirm_custom_position": True}
    else:
        enable["slot"], disable["slot"] = set_slot, cancel_slot
    start = datetime(2026, 1, 2, 7, 0, tzinfo=UTC)
    client.write_gatt_char.reset_mock()
    with patch.object(dt_util, "now", return_value=start), virtual_clock():
        await hass.services.async_call(const.DOMAIN, "set_alarm", enable, blocking=True)
        await hass.services.async_call(const.DOMAIN, "set_alarm", disable, blocking=True)
    assert [frame[:4] for frame in _frames(client)] == ["6e05", "6e06", "6e05", "6e06"]
    order = [(set_slot, 1), (cancel_slot, 2)]
    if cancel_first:
        order.reverse()
    notify(b"".join(bytes((0x6E, 7, slot, result, 0x75 + slot + result)) for slot, result in order).hex())
    if model == "esrn":
        assert runtime.controller_state[ALARM_STATUS_KEY] == "cancelled"
    else:
        expected = {set_slot: "set", cancel_slot: "cancelled"}
        assert runtime.controller_state[CALL_ALARM_RESULTS] == expected


async def test_countdown_receipts_stay_with_each_ordinary_or_versioned_receiver(
    hass, wsilver_radio, enable_custom_integrations,
):
    entries, notifiers = [], []
    for model, address, version in (("esrn", ADDRESS, {}), ("7irm", "11:22:33:44:55:77", {"6e9a000008": "6e900002ff"})):
        entry = await _entry_from_app(hass, model, address=address)
        _, notify = wsilver_radio(address, {"6e08010178": "6e09010078", **version})
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        entries.append(entry)
        notifiers.append(notify)

    legacy, call = (entry_runtime(hass, entry.entry_id) for entry in entries)
    ordinary, structured = (_device_id(hass, entry) for entry in entries)
    start = datetime(2026, 1, 2, 7, 0, tzinfo=UTC)
    with patch.object(dt_util, "now", return_value=start), virtual_clock():
        await hass.services.async_call(const.DOMAIN, "set_alarm", {
            "device_id": ordinary, "enabled": True, "time": "07:15",
            "wake_action": "alarm_mode", "confirm_custom_position": True,
        }, blocking=True)
        await hass.services.async_call(const.DOMAIN, "set_alarm", {
            "device_id": structured, "enabled": True, "time": "07:15", "slot": 2,
        }, blocking=True)
        await hass.services.async_call(const.DOMAIN, "set_alarm", {
            "device_id": ordinary, "enabled": False,
        }, blocking=True)

    notifiers[1]("6e070102786e07020178")
    assert call.controller_state[CALL_ALARM_RESULTS] == {2: "set"}
    assert legacy.controller_state.get(ALARM_STATUS_KEY) is None
    notifiers[0]("6e070101776e07010278")
    assert legacy.controller_state[ALARM_STATUS_KEY] == "cancelled"
    assert call.controller_state[CALL_ALARM_RESULTS] == {2: "set"}


@pytest.mark.parametrize(("model", "version", "slot"), [
    ("ufrm", 0, 1), ("esrn", 1, 1), ("7irm", 2, 2), ("amrn", 1, 3),
])
async def test_countdown_receipts_reassemble_at_every_split(
    hass, wsilver_radio, enable_custom_integrations, model, version, slot,
):
    entry = await _entry_from_app(hass, model)
    replies = {"6e08010178": "6e09010078"}
    if version:
        replies["6e9a000008"] = f"6e90000{version}ff"
    _, notify = wsilver_radio(ADDRESS, replies)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    data = {"device_id": _device_id(hass, entry)}
    enable = data | {"enabled": True, "time": "07:15"}
    disable = data | {"enabled": False}
    if model == "ufrm":
        enable["wake_action"] = "tv"
    elif model == "esrn":
        enable |= {"wake_action": "alarm_mode", "confirm_custom_position": True}
    else:
        enable["slot"] = disable["slot"] = slot
    action = "set_alarm"
    if model == "amrn":
        action = "wsilver_countdown_alarm"
        del enable["enabled"]
        del disable["enabled"]

    start = datetime(2026, 1, 2, 7, 0, tzinfo=UTC)
    with patch.object(dt_util, "now", return_value=start), virtual_clock():
        previous = None
        for split in range(1, 5):
            for request, result, expected in ((enable, 1, "set"), (disable, 2, "cancelled")):
                await hass.services.async_call(const.DOMAIN, action, request, blocking=True)
                packet = bytes((0x6E, 7, slot, result, 0x75 + slot + result))
                # A complete movement report can precede the partial receipt.
                notify("6e9040306e" + packet[:split].hex())
                assert runtime.controller_state.get(ALARM_STATUS_KEY) == previous
                notify(packet[split:].hex())
                assert runtime.controller_state[ALARM_STATUS_KEY] == expected
                previous = expected


@pytest.mark.parametrize(("model", "version"), [("esrn", 0), ("7irm", 2)])
async def test_overlapping_identical_countdown_receipts_stay_unconfirmed_until_a_clean_session(
    hass, wsilver_radio, enable_custom_integrations, model, version,
):
    entry = await _entry_from_app(hass, model)
    replies = {"6e08010178": "6e09010078"}
    if version:
        replies["6e9a000008"] = f"6e90000{version}ff"
    client, old_notify = wsilver_radio(ADDRESS, replies)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    data = {"device_id": _device_id(hass, entry)}
    enable = data | {"enabled": True, "time": "07:15"}
    disable = data | {"enabled": False}
    if model == "esrn":
        enable |= {"wake_action": "alarm_mode", "confirm_custom_position": True}
    else:
        enable["slot"] = disable["slot"] = 1

    async def set_countdown(request):
        with patch.object(dt_util, "now", return_value=datetime(2026, 1, 2, 7, 0, tzinfo=UTC)), virtual_clock():
            await hass.services.async_call(const.DOMAIN, "set_alarm", request, blocking=True)

    client.write_gatt_char.reset_mock()
    await set_countdown(enable)
    await set_countdown(disable)
    old_notify("6e07010278")
    assert runtime.controller_state[ALARM_STATUS_KEY] == "cancelled"
    await set_countdown(enable)
    assert [frame[:4] for frame in _frames(client)] == ["6e05", "6e06"] * 3
    for _ in range(2):
        old_notify("6e07010177")
        assert runtime.controller_state[ALARM_STATUS_KEY] == "cancelled"
    old_notify("6e070101")
    await runtime.async_disconnect()
    _, notify = wsilver_radio(ADDRESS, replies)
    assert await runtime.async_ensure_connected()
    key = ALARM_STATUS_KEY
    previous = runtime.controller_state.get(key)
    await set_countdown(enable)
    old_notify("776e07010177")
    notify("77")
    assert runtime.controller_state.get(key) == previous
    notify("6e070101")
    assert runtime.controller_state.get(key) == previous
    notify("77")
    assert runtime.controller_state[key] == "set"


@pytest.mark.parametrize(("model", "version", "reply"), [
    ("2i", "6e900001ff", "6e09010078"),
    ("cfrm", "6e900001ff", "6e09010078"),
    ("7irm", "6e900002ff", "6e09010179"),
    ("vhrn", "6e900002ff", "6e09010078"),
])
async def test_versioned_alarm_requires_the_matching_map_and_report(
    hass, wsilver_radio, enable_custom_integrations, model, version, reply,
):
    entry = await _entry_from_app(hass, model)
    client, _ = wsilver_radio(ADDRESS, {"6e9a000008": version, "6e08010178": reply})
    assert await hass.config_entries.async_setup(entry.entry_id)
    device = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)[0]
    client.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError), virtual_clock():
        await hass.services.async_call(
            const.DOMAIN, "set_alarm",
            {"device_id": device.id, "enabled": True, "time": "23:00", "wake_action": "memory_1"},
            blocking=True,
        )
    assert not _frames(client)


@pytest.mark.parametrize("version", [0, 1])
@pytest.mark.parametrize("report", ["6e09010078", "6e09010179"])
async def test_esrn_alarm_mode_requires_confirmation_and_uses_the_ordinary_countdown(
    hass, wsilver_radio, enable_custom_integrations, version, report,
):
    entry = await _entry_from_app(hass, "esrn")
    replies = {
        "6e08010178": report,
        "6e0600f569": ("6e0701", "0177"),
        "6e0605f56e": "6e07010177",
        "6e06000074": ("6e07", "010278"),
    }
    if version:
        replies["6e9a000008"] = "6e900001ff"
    client, notify = wsilver_radio(ADDRESS, replies)
    assert await hass.config_entries.async_setup(entry.entry_id)
    runtime = entry_runtime(hass, entry.entry_id)
    device = {"device_id": _device_id(hass, entry)}
    data = {**device, "enabled": True, "time": "07:15", "wake_action": "alarm_mode"}
    client.write_gatt_char.reset_mock()
    reply = client.write_gatt_char.side_effect

    async def before_setting_frame(char, frame, **kwargs):
        if frame.hex() == "6e050f0082":
            notify("6e07010177")
            assert runtime.controller_state.get(ALARM_STATUS_KEY) is None
        await reply(char, frame, **kwargs)

    client.write_gatt_char.side_effect = before_setting_frame

    async def call(request):
        await hass.services.async_call(const.DOMAIN, "set_alarm", request, blocking=True)

    with patch.object(dt_util, "now", return_value=datetime(2026, 1, 2, 7, 0, tzinfo=UTC)), virtual_clock():
        for options, error in (
            ({**data, "confirm_custom_position": False}, "alarm_confirmation_required"),
            ({**data, "wake_action": "memory_5"}, "alarm_wake_action_not_supported"),
            ({**data, "massage": True}, "alarm_option_not_supported"),
            (device | {"enabled": True, "time": "07:15"}, "alarm_wake_action_required"),
        ):
            with pytest.raises(ServiceValidationError) as err:
                await call(options)
            assert err.value.translation_key == error
        assert not _frames(client)
        confirmed = data | {"confirm_custom_position": True}
        await call(confirmed)
        assert _frames(client) == ["6e050f0082", "6e0600f569"]
        assert runtime.controller_state[ALARM_STATUS_KEY] == "set"
        client.write_gatt_char.reset_mock()
        await call(device | {"enabled": False})
        assert _frames(client) == ["6e05000073", "6e06000074"]
        assert runtime.controller_state[ALARM_STATUS_KEY] == "cancelled"
        client.write_gatt_char.reset_mock()
        await call(confirmed | {"time": "07:00"})
        assert _frames(client) == ["6e05a00013", "6e0605f56e"]
        assert runtime.controller_state[ALARM_STATUS_KEY] == "set"
        client.write_gatt_char.reset_mock()
        # The first 02:30 during the autumn clock change still encodes a full day.
        repeated_hour = datetime(2026, 10, 25, 2, 30, tzinfo=ZoneInfo("Europe/Oslo"))
        with patch.object(dt_util, "now", return_value=repeated_hour):
            await call(confirmed | {"time": "02:30"})
        assert _frames(client) == ["6e05a00013", "6e0605f56e"]


@pytest.mark.parametrize(("model", "replies", "error"), [
    ("esrn", {"6e08010178": "6e09010079"}, "alarm_not_supported"),
    ("esrn", {"6e9a000008": "6e900002ff", "6e08010178": "6e09010078"}, "alarm_not_supported"),
    ("egrn", {"6e08010178": "6e09010078"}, "alarm_wake_action_not_supported"),
    ("f2rn", {}, "alarm_wake_action_not_supported"),
])
async def test_esrn_alarm_mode_rejects_other_models_versions_and_invalid_reports(
    hass, wsilver_radio, enable_custom_integrations, model, replies, error,
):
    entry = await _entry_from_app(hass, model)
    client, _ = wsilver_radio(ADDRESS, replies)
    assert await hass.config_entries.async_setup(entry.entry_id)
    client.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError) as err, virtual_clock():
        await hass.services.async_call(const.DOMAIN, "set_alarm", {
            "device_id": _device_id(hass, entry), "enabled": True, "time": "07:15",
            "wake_action": "alarm_mode",
        }, blocking=True)
    assert err.value.translation_key == error
    assert not _frames(client)


async def test_esrn_stop_holds_back_an_alarm_waiting_to_write(
    hass, wsilver_radio, enable_custom_integrations,
):
    entry = await _entry_from_app(hass, "esrn")
    client, _ = wsilver_radio(ADDRESS, {"6e08010178": "6e09010078"})
    assert await hass.config_entries.async_setup(entry.entry_id)
    runtime = entry_runtime(hass, entry.entry_id)
    controller = runtime.controller
    device = {"device_id": _device_id(hass, entry)}
    data = device | {
        "enabled": True, "time": "07:15", "wake_action": "alarm_mode", "confirm_custom_position": True,
    }
    reached_writer = asyncio.Event()
    cancelled = None
    writer = controller._write_gatt_with_retry

    async def observe_alarm(_, frame, *args, **kwargs):
        nonlocal cancelled
        if frame.startswith(b"\x6e\x05"):
            cancelled = current_command_context().cancel_event
            reached_writer.set()
        await writer(_, frame, *args, **kwargs)

    client.write_gatt_char.reset_mock()
    with patch.object(controller, "_write_gatt_with_retry", side_effect=observe_alarm):
        async with controller._ble_lock:
            command = asyncio.create_task(hass.services.async_call(
                const.DOMAIN, "set_alarm", data, blocking=True,
            ))
            await asyncio.wait_for(reached_writer.wait(), 2)
            stop = asyncio.create_task(hass.services.async_call(
                const.DOMAIN, "stop_all", device, blocking=True,
            ))
            assert cancelled is not None
            await asyncio.wait_for(cancelled.wait(), 2)
        await asyncio.gather(command, stop)
    assert _frames(client) == [END]


@pytest.mark.parametrize("model", ["egrn", "f2rn"])
async def test_wsilver_music_lock_tap_is_refused_with_other_music_keys_available(
    hass, wsilver_radio, enable_custom_integrations, model,
):
    entry = await _entry_from_app(hass, model)
    client, _ = wsilver_radio(ADDRESS, {})
    assert await hass.config_entries.async_setup(entry.entry_id)
    runtime = entry_runtime(hass, entry.entry_id)
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert not any(e.unique_id.endswith("richmat_mh_d9") for e in entities)
    assert any(e.unique_id.endswith("richmat_mh_d7") for e in entities)
    # Inject the signed row to exercise the refusal independently of catalog curation.
    controller = runtime.controller
    existing = controller.model
    lock = Control("L", "press", "massage", "MUSIC_LOCK", "Music Lock", 0xD9, 0)
    client.write_gatt_char.reset_mock()
    with (
        patch.object(controller, "_model", replace(existing, controls=(*existing.controls, lock))),
        pytest.raises(ValueError, match="not on the selected app/model"),
    ):
        await runtime.async_execute_controller_command(
            lambda _: controller.tap(0xD9), cancel_running=False, resource="configuration",
        )
    assert not _frames(client)
    with virtual_clock():
        await runtime.async_execute_controller_command(
            lambda _: controller.tap(0xD7), cancel_running=False, resource="configuration",
        )
    assert _frames(client) == ["6e0100d746", END]


@pytest.mark.parametrize(("model", "replies"), [
    ("l4rm", {"6e0a000179": "6e0e00037f"}),
    ("uyrm", {"6e1a000088": "6e1a000189"}),
])
async def test_ver1_models_with_only_legacy_motor_rows_keep_their_covers(
    hass, wsilver_radio, enable_custom_integrations, model, replies,
):
    entry = await _entry_from_app(hass, model)
    client, _ = wsilver_radio(ADDRESS, {"6e9a000008": "6e900001ff", **replies})
    assert await hass.config_entries.async_setup(entry.entry_id)
    registry = er.async_get(hass)
    covers = [e for e in er.async_entries_for_config_entry(registry, entry.entry_id) if e.domain == "cover"]
    assert len(covers) >= 2
    head = next(e for e in covers if e.unique_id.endswith("_head"))
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await hass.services.async_call("cover", "open_cover", {"entity_id": head.entity_id}, blocking=True)
    assert _frames(client)[0] == "6e01002493"
    assert _frames(client)[-1] == END


async def test_version_reply_after_fallback_runs_init_once(hass, wsilver_radio, enable_custom_integrations):
    entry = await _entry_from_app(hass, "4i")
    client, notify = wsilver_radio(ADDRESS, {"6e08010178": "6e09010078"})
    assert await hass.config_entries.async_setup(entry.entry_id)
    runtime = entry_runtime(hass, entry.entry_id)
    assert runtime.controller.route == "L"
    client.write_gatt_char.reset_mock()
    notify("6e90")
    notify("00021234ff")
    notify("6e900002ff")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert runtime.controller.route == "D"
    assert _frames(client) == list(INIT_V2[1:])


@pytest.mark.parametrize("during_stop", [False, True])
async def test_stop_during_late_setup_keeps_the_reported_page(
    hass, wsilver_radio, enable_custom_integrations, during_stop,
):
    entry = await _entry_from_app(hass, "4i")
    client, notify = wsilver_radio(ADDRESS, {})
    assert await hass.config_entries.async_setup(entry.entry_id)
    runtime = entry_runtime(hass, entry.entry_id)
    queried = asyncio.Event()

    async def observe_query(_characteristic, frame, **_kwargs):
        if bytes(frame).hex() == INIT_V2[1]:
            queried.set()

    client.write_gatt_char.side_effect = observe_query
    notify("6e900002ff6e22000090")
    await asyncio.wait_for(queried.wait(), timeout=3)
    stop = runtime.admit_stop_command()
    if during_stop:
        notify("6e900002ff")
    await stop
    await hass.async_block_till_done(wait_background_tasks=True)
    assert runtime.controller.route == "D" and runtime.controller.memory_slot_count == 3
    buttons = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert not any(e.unique_id.endswith("preset_memory_4") for e in buttons)
    step = next(e.entity_id for e in buttons if e.unique_id.endswith("richmat_mh_4c"))
    # The version is known, but STOP interrupted its queries. A second
    # announcement completes initialization without losing the speech keys.
    if not during_stop:
        assert _frames(client)[-1] == END
        notify("6e900002ff")
        await hass.async_block_till_done(wait_background_tasks=True)
    frames = _frames(client)
    assert frames[frames.index(END) + 1:] == list(INIT_V2[1:])
    client.write_gatt_char.reset_mock()
    notify("6e900002ff")
    await hass.async_block_till_done(wait_background_tasks=True)
    await hass.services.async_call("button", "press", {"entity_id": step}, blocking=True)
    assert _frames(client) == ["6e01004cbb", END]


async def test_7i_version_during_gatt_wait_cannot_turn_pillow_into_lumbar(
    hass, wsilver_radio, enable_custom_integrations,
):
    entry = await _entry_from_app(hass, "7i")
    client, notify = wsilver_radio(ADDRESS, {})
    assert await hass.config_entries.async_setup(entry.entry_id)
    controller = entry_runtime(hass, entry.entry_id).controller
    cover = next(
        e.entity_id for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if e.domain == "cover" and e.unique_id.endswith("_pillow")
    )
    waiting = asyncio.Event()
    write = controller._write_gatt_with_retry

    async def reaching_writer(*args, **kwargs):
        waiting.set()
        await write(*args, **kwargs)

    client.write_gatt_char.reset_mock()
    with patch.object(controller, "_write_gatt_with_retry", side_effect=reaching_writer):
        async with controller._ble_lock:
            command = asyncio.create_task(hass.services.async_call(
                "cover", "open_cover", {"entity_id": cover}, blocking=True,
            ))
            await asyncio.wait_for(waiting.wait(), 2)
            notify("6e900001ff6e22000090")
        with pytest.raises(HomeAssistantError):
            await command
    await hass.async_block_till_done(wait_background_tasks=True)
    assert not any(frame.startswith("6e01") for frame in _frames(client))
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await hass.services.async_call("cover", "open_cover", {"entity_id": cover}, blocking=True)
    assert _frames(client)[0] == "6e010041b0" and _frames(client)[-1] == END


async def test_sequential_4i_pair_keeps_shared_controls_across_versions(
    hass, wsilver_radio, enable_custom_integrations,
):
    data = _paired_entry_data()
    data[CONF_PAIR_CONNECTION_MODE] = "sequential"
    for row in (data, *data[const.CONF_PAIR_CHILDREN]):
        row.pop("capabilities", None)
        row.update({
            const.CONF_BED_TYPE: BED_TYPE, const.CONF_PROTOCOL_VARIANT: "model_4i",
            const.CONF_CONNECTION_MODE: "idle",
        })
    entry = MockConfigEntry(
        domain=const.DOMAIN, title="Pair", data=data, unique_id=PAIR_ID, version=AdjustableBedConfigFlow.VERSION,
    )
    entry.add_to_hass(hass)
    left, _ = wsilver_radio(LEFT_ADDR, {})
    right, _ = wsilver_radio(RIGHT_ADDR, {"6e9a000008": "6e900002ff"})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry_runtime(hass, entry.entry_id).connection_mode == "sequential"
    for key, first in (
        ("preset_flat", "6e010031a0"),
        ("preset_memory_1", "6e01002e9d"),
        ("program_memory_2", "6e01002c9b"),
        ("head_up", "6e01002493"),
        ("head_feet_up", "6e01002998"),
        ("toggle_light", "6e01003cab"),
    ):
        button = next(
            e.entity_id for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
            if e.unique_id.endswith(f"_{key}_both")
        )
        left.write_gatt_char.reset_mock()
        right.write_gatt_char.reset_mock()
        with virtual_clock():
            await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
        for client in (left, right):
            presses = [frame for frame in _frames(client) if frame.startswith("6e01")]
            assert presses[0] == first and presses[-1] == END


@pytest.mark.parametrize(("model", "key", "replies", "changed", "press"), [
    ("a2rn", "75", {"6e0a000179": "6e0e00037f"}, {}, "6e010075e4"),
    # An alarm reply opens the VER1 call page without the speech-only massage key.
    ("7i", "4c", {}, {"6e9a000008": "6e900001ff", "6e08010178": "6e09010078"}, "6e01004cbb"),
])
async def test_paired_button_needs_both_receivers_after_reconnect(
    hass, wsilver_radio, enable_custom_integrations, model, key, replies, changed, press,
):
    data = _paired_entry_data()
    for row in (data, *data[const.CONF_PAIR_CHILDREN]):
        row.pop("capabilities", None)
        row.update({
            const.CONF_BED_TYPE: BED_TYPE, const.CONF_PROTOCOL_VARIANT: f"model_{model}",
            const.CONF_CONNECTION_MODE: "idle",
        })
    entry = MockConfigEntry(
        domain=const.DOMAIN, title="Pair", data=data, unique_id=PAIR_ID, version=AdjustableBedConfigFlow.VERSION,
    )
    entry.add_to_hass(hass)
    left, _ = wsilver_radio(LEFT_ADDR, replies)
    right, _ = wsilver_radio(RIGHT_ADDR, replies)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    button = next(
        e.entity_id for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if e.unique_id.endswith(f"richmat_mh_{key}_both")
    )
    left.write_gatt_char.reset_mock()
    right.write_gatt_char.reset_mock()
    await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    assert _frames(left) == _frames(right) == [press, END]
    await entry_runtime(hass, entry.entry_id).children["left"].async_disconnect()
    await hass.async_block_till_done()
    right.write_gatt_char.reset_mock()
    replacement, _ = wsilver_radio(LEFT_ADDR, changed)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    assert not any(f.startswith("6e01") for f in _frames(right) + _frames(replacement))


async def test_memory_1_keeps_its_target_when_reconnecting_to_ver2(
    hass, wsilver_radio, enable_custom_integrations,
):
    entry = await _entry_from_app(hass, "4i", connection_mode="idle")
    wsilver_radio(ADDRESS, {})
    assert await hass.config_entries.async_setup(entry.entry_id)
    button = next(
        e.entity_id for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if e.unique_id.endswith("preset_memory_1")
    )
    await entry_runtime(hass, entry.entry_id).async_disconnect()
    await hass.async_block_till_done()
    replacement, _ = wsilver_radio(ADDRESS, {"6e9a000008": "6e900002ff"})
    with virtual_clock():
        await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    assert _frames(replacement)[-2:] == ["6e01002e9d", END]


async def test_version_during_subscription_uses_same_link_setup(
    hass, wsilver_radio, enable_custom_integrations,
):
    entry = await _entry_from_app(hass, "4i")
    client, notify = wsilver_radio(ADDRESS, {})
    subscribe = client.start_notify

    async def subscribe_and_report(*args):
        await subscribe(*args)
        notify("6e9000")
        notify("02ff")

    client.start_notify = AsyncMock(side_effect=subscribe_and_report)
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert entry_runtime(hass, entry.entry_id).controller.route == "D"
    assert _frames(client) == list(INIT_V2)


@pytest.mark.parametrize(("reported", "mode"), [
    ("startup", "always"), ("absent", "always"),
    ("speech_first", "idle"), ("queued_version", "release"),
    ("late", "always"), ("late", "idle"), ("late", "release"),
])
async def test_4i_additional_speech_mapping_uses_normal_buttons(
    hass, wsilver_radio, enable_custom_integrations, reported, mode,
):
    entry = await _entry_from_app(hass, "4i", connection_mode=mode)
    version, speech = "6e900002ff", "6e22000090"
    reports = {"startup": (version, speech), "speech_first": (speech, version)}
    replies = {} if reported == "queued_version" else {"6e9a000008": reports.get(reported, version)}
    client, notify = wsilver_radio(ADDRESS, replies)
    assert await hass.config_entries.async_setup(entry.entry_id)
    if reported in ("late", "queued_version"):
        runtime = entry_runtime(hass, entry.entry_id)
        assert runtime.is_connected
        if reported == "queued_version":
            async with runtime.async_command_operation_guard():
                notify(version + speech)
        else:
            notify("6e22")
            notify("000090")
        await hass.async_block_till_done(wait_background_tasks=True)
        assert entry_runtime(hass, entry.entry_id) is runtime
        assert runtime.controller.route == "D"
        client.disconnect.assert_not_awaited()
    buttons = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    head_step = next((e for e in buttons if e.unique_id.endswith("richmat_mh_4c")), None)
    if reported == "absent":
        assert head_step is None
        return
    assert head_step is not None
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await hass.services.async_call(
            "button", "press", {"entity_id": head_step.entity_id}, blocking=True,
        )
    assert _frames(client) == ["6e01004cbb", END]


async def test_late_version_renames_the_action_but_keeps_its_customization(
    hass, wsilver_radio, enable_custom_integrations,
):
    entry = await _entry_from_app(hass, "kwrm", connection_mode="idle")
    _, notify = wsilver_radio(ADDRESS, {"6e08010178": "6e09010078"})
    assert await hass.config_entries.async_setup(entry.entry_id)
    registry = er.async_get(hass)
    action = next(
        e for e in er.async_entries_for_config_entry(registry, entry.entry_id)
        if e.unique_id.endswith("richmat_mh_65")
    )
    assert action.original_name == "Save lounge"
    custom = registry.async_update_entity(action.entity_id, name="Save position", new_entity_id="button.my_save")
    await hass.async_block_till_done()
    notify("6e900001ff")
    await hass.async_block_till_done(wait_background_tasks=True)
    updated = registry.async_get(custom.entity_id)
    assert updated.id == action.id and updated.original_name == "Save sleeping"
    assert updated.name == "Save position"
    assert hass.states.get(custom.entity_id).attributes["friendly_name"].endswith("Save position")

    # On a silent replacement the same button code saves Lounge. An explicit
    # confirmation for Sleeping must not carry over to the new action.
    await entry_runtime(hass, entry.entry_id).async_disconnect()
    client, _ = wsilver_radio(ADDRESS, {})
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            const.DOMAIN, "press_confirmed", {"entity_id": custom.entity_id, "confirmed": True}, blocking=True,
        )
    await hass.async_block_till_done()
    assert _frames(client) == ["6e9a000008", "6e02010071", "6e9ac000c8"]
    assert registry.async_get(custom.entity_id).original_name == "Save lounge"
    assert any(
        e.original_name == "Memory 1" and e.unique_id.endswith("preset_memory_1")
        for e in er.async_entries_for_config_entry(registry, entry.entry_id)
    )


async def test_late_4i_side_joins_the_pair_and_updates_shared_directions(
    hass, wsilver_radio, enable_custom_integrations,
):
    data = _paired_entry_data()
    for row in (data, *data[const.CONF_PAIR_CHILDREN]):
        row.pop("capabilities", None)
        row[const.CONF_BED_TYPE] = BED_TYPE
        row[const.CONF_PROTOCOL_VARIANT] = "model_4i"
        row[const.CONF_CONNECTION_MODE] = "idle"
    entry = MockConfigEntry(
        domain=const.DOMAIN, title="Pair", data=data, unique_id=PAIR_ID, version=AdjustableBedConfigFlow.VERSION,
    )
    entry.add_to_hass(hass)
    replies = {"6e08010178": "6e09010078"}
    left, left_notify = wsilver_radio(LEFT_ADDR, replies)
    connect = AdjustableBedCoordinator.async_connect

    async def left_only(child):
        return child.address == LEFT_ADDR and await connect(child)

    with patch.object(AdjustableBedCoordinator, "async_connect", left_only):
        assert await hass.config_entries.async_setup(entry.entry_id)
    pair = entry_runtime(hass, entry.entry_id)
    child = pair.children["right"]
    assert child.capability_controller is None
    right, right_notify = wsilver_radio(RIGHT_ADDR, replies)
    assert await child.async_ensure_connected()
    await hass.async_block_till_done()

    def entity_id(suffix):
        return next(
            e.entity_id for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
            if e.unique_id.endswith(suffix)
        )

    down = entity_id("head_feet_down_both")
    assert hass.states.get(down).state != "unavailable"
    for notify in (right_notify, left_notify):
        notify("6e900002ff6e22000090")
        await hass.async_block_till_done(wait_background_tasks=True)
        assert hass.states.get(down).state == "unavailable"
        for client in (left, right):
            client.write_gatt_char.reset_mock()
        # The public action must reject the same direction before either side moves.
        with pytest.raises(HomeAssistantError):
            await hass.services.async_call(
                const.DOMAIN, "timed_move",
                {"device_id": er.async_get(hass).async_get(down).device_id,
                 "motor": "head_feet", "direction": "down", "duration_ms": 200},
                blocking=True,
            )
        assert not any(f.startswith("6e01") for f in _frames(left) + _frames(right))
        with virtual_clock():
            await hass.services.async_call(
                "button", "press", {"entity_id": entity_id("head_feet_up_both")}, blocking=True,
            )
        for client in (left, right):
            assert _frames(client)[0] == "6e01002998" and _frames(client)[-1] == END
    covers = [e for e in hass.states.async_all("cover") if e.entity_id.endswith("head_feet")]
    assert len(covers) == 2
    assert all(not e.attributes["supported_features"] & CoverEntityFeature.CLOSE for e in covers)
    for client in (left, right):
        client.write_gatt_char.reset_mock()
    with virtual_clock():
        await hass.services.async_call(
            "button", "press", {"entity_id": entity_id("richmat_mh_4c_both")}, blocking=True,
        )
    assert _frames(left) == _frames(right) == ["6e01004cbb", END]

    # The next link on the right has no speech report. Check it before
    # sending the first frame on the left.
    step = entity_id("richmat_mh_4c_both")
    await child.async_disconnect()
    replacement, _ = wsilver_radio(RIGHT_ADDR, {"6e9a000008": "6e900002ff"})
    left.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call("button", "press", {"entity_id": step}, blocking=True)
    assert not _frames(left)
    assert _frames(replacement) == list(INIT_V2)


@pytest.mark.parametrize(("model", "snapshot", "ready"), [
    ("bfrm_mattress", "5e1a00010102020303020403050106000702080109020b0102071ee9", True),
    ("bfrm_mattress", "5e1a00000102020303020403050106000702080109020b0102071ee8", False),
    ("bfrm", "5e1a00010102020303020403050106000702080109020b0102071ee9", False),
])
async def test_mattress_settings_are_gated_and_replied_to_without_echo(
    hass, wsilver_radio, enable_custom_integrations, model, snapshot, ready,
):
    entry = await _entry_from_app(hass, model)
    client, notify = wsilver_radio(ADDRESS, {"5e1a000179": (snapshot[:40], snapshot[40:])})
    assert await hass.config_entries.async_setup(entry.entry_id)
    notify(snapshot)
    await hass.async_block_till_done()
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    mode = next((e for e in entities if e.unique_id.endswith("mattress_left_mode")), None)
    if not ready:
        assert mode is None
        return
    assert mode is not None
    assert hass.states.get(mode.entity_id).state == "sleep"
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await hass.services.async_call(
            "select", "select_option", {"entity_id": mode.entity_id, "option": "lumbar"}, blocking=True,
        )
    assert _frames(client) == ["5e01050569"]
    notify("5e02020163")
    await hass.async_block_till_done()
    assert hass.states.get(mode.entity_id).state == "lumbar"
    assert entry_runtime(hass, entry.entry_id).controller_state["ruf_richmat_mattress_right_heat_level"] == "low"
    notify("5e01050367")
    await hass.async_block_till_done()
    assert hass.states.get(mode.entity_id).state == "decompress"
    assert _frames(client) == ["5e01050569"]
    leg = next(e for e in entities if e.domain == "cover" and e.unique_id.endswith("mattress_left_pillow"))
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await hass.services.async_call("cover", "open_cover", {"entity_id": leg.entity_id}, blocking=True)
    assert _frames(client) == ["5e01060166", "5e01060065"]
    client.write_gatt_char.reset_mock()
    with patch.object(dt_util, "now", return_value=datetime(2026, 1, 2, 22, 45, 12, tzinfo=UTC)), virtual_clock():
        await hass.services.async_call(const.DOMAIN, "set_alarm", {
            "device_id": mode.device_id, "enabled": True, "time": "07:30:00", "mattress_side": "left",
            "weekdays": ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"],
            "massage_intensity": 3,
        }, blocking=True)
    assert _frames(client) == ["5e010b0203071e162dd7"]


@pytest.mark.parametrize("model", ["bfrm_mattress", "durn_mattress", "f2rn_mattress"])
async def test_mattress_alarm_reports_reassemble_at_every_split_after_another_report(
    hass, wsilver_radio, enable_custom_integrations, model,
):
    entry = await _entry_from_app(hass, model)
    client, notify = wsilver_radio(ADDRESS, {
        "5e1a000179": "5e1a00010102020303020403050106000702080109020b0102071ee9",
    })
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    client.write_gatt_char.reset_mock()
    for side, clear, alarm in (
        ("left", "5e010b107a", "5e010b0102071e92"),
        ("right", "5e020b107b", "5e020b0102071e93"),
    ):
        key = f"ruf_richmat_mattress_{side}_alarm"
        for split in range(2, len(alarm), 2):
            notify(clear)
            assert runtime.controller_state[key] == "off"
            notify("5e01010262" + alarm[:split])
            assert runtime.controller_state[key] == "off"
            notify(alarm[split:] + "5e02020365")
            assert runtime.controller_state[key] == "07:30"
    assert not _frames(client)


@pytest.mark.parametrize("model", ["bfrm_mattress", "durn_mattress"])
async def test_late_powered_mattress_adds_entities_on_the_existing_link(
    hass, wsilver_radio, enable_custom_integrations, model,
):
    entry = await _entry_from_app(hass, model)
    client, notify = wsilver_radio(ADDRESS, {})
    assert await hass.config_entries.async_setup(entry.entry_id)
    runtime = entry_runtime(hass, entry.entry_id)
    registry = er.async_get(hass)
    assert not any("mattress_left_mode" in e.unique_id for e in er.async_entries_for_config_entry(
        registry, entry.entry_id,
    ))
    client.write_gatt_char.reset_mock()
    notify("5e1a00010102020303020403050106000702080109020b0102071ee9")
    await hass.async_block_till_done()
    entities = er.async_entries_for_config_entry(registry, entry.entry_id)
    mode = next(e for e in entities if e.unique_id.endswith("mattress_left_mode"))
    assert hass.states.get(mode.entity_id).state == "sleep"
    assert any(e.unique_id.endswith("mattress_left_pillow") for e in entities)
    assert runtime is entry_runtime(hass, entry.entry_id)
    client.start_notify.assert_awaited_once()
    client.disconnect.assert_not_awaited()
    assert not _frames(client)


@pytest.mark.parametrize("mode", ["hold", "stop", "timed"])
async def test_late_version_during_mattress_move_still_releases_on_starting_link(
    hass, wsilver_radio, enable_custom_integrations, mode,
):
    entry = await _entry_from_app(hass, "bfrm_mattress")
    client, notify = wsilver_radio(ADDRESS, {
        "5e1a000179": "5e1a00010102020303020403050106000702080109020b0102071ee9",
    })
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    leg = next(
        e for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if e.domain == "cover" and e.unique_id.endswith("mattress_left_pillow")
    )
    started = asyncio.Event()
    reply = client.write_gatt_char.side_effect

    async def announce_after_down(char, frame, **kwargs):
        await reply(char, frame, **kwargs)
        if bytes(frame).hex() == "5e01060166":
            notify("6e900002ff")
            started.set()

    client.write_gatt_char.reset_mock()
    client.write_gatt_char.side_effect = announce_after_down
    if mode == "stop":
        move = asyncio.create_task(
            hass.services.async_call("cover", "open_cover", {"entity_id": leg.entity_id}, blocking=True)
        )
        await asyncio.wait_for(started.wait(), 2)
        await hass.services.async_call("cover", "stop_cover", {"entity_id": leg.entity_id}, blocking=True)
        await move
    elif mode == "timed":
        with virtual_clock():
            await hass.services.async_call(
                const.DOMAIN, "timed_move",
                {"device_id": leg.device_id, "motor": "ruf_richmat_mattress_left_pillow",
                 "direction": "up", "duration_ms": 200},
                blocking=True,
            )
    else:
        with virtual_clock():
            await hass.services.async_call("cover", "open_cover", {"entity_id": leg.entity_id}, blocking=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert [f for f in _frames(client) if f.startswith("5e")] == ["5e01060166", "5e01060065"]
    assert not runtime.controller._normal_ready
    assert not any(
        e.unique_id.endswith("mattress_left_pillow")
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    )


@pytest.mark.parametrize("timed", [False, True])
async def test_late_version_during_gatt_wait_blocks_mattress_move_without_release(
    hass, wsilver_radio, enable_custom_integrations, timed,
):
    entry = await _entry_from_app(hass, "bfrm_mattress")
    client, notify = wsilver_radio(ADDRESS, {
        "5e1a000179": "5e1a00010102020303020403050106000702080109020b0102071ee9",
    })
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    controller = entry_runtime(hass, entry.entry_id).controller
    leg = next(
        e for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if e.domain == "cover" and e.unique_id.endswith("mattress_left_pillow")
    )
    waiting = asyncio.Event()
    write = controller._write_gatt_with_retry

    async def reaching_writer(*args, **kwargs):
        waiting.set()
        await write(*args, **kwargs)

    client.write_gatt_char.reset_mock()
    with patch.object(controller, "_write_gatt_with_retry", side_effect=reaching_writer):
        async with controller._ble_lock:
            if timed:
                command = asyncio.create_task(hass.services.async_call(
                    const.DOMAIN, "timed_move",
                    {"device_id": leg.device_id, "motor": "ruf_richmat_mattress_left_pillow",
                     "direction": "up", "duration_ms": 200},
                    blocking=True,
                ))
            else:
                command = asyncio.create_task(hass.services.async_call(
                    "cover", "open_cover", {"entity_id": leg.entity_id}, blocking=True,
                ))
            await asyncio.wait_for(waiting.wait(), 2)
            notify("6e900002ff")
        with pytest.raises(ServiceValidationError) as err:
            await command
        assert err.value.translation_key == ("bed_changed" if timed else "option_unavailable")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert not any(f.startswith("5e") for f in _frames(client))


async def test_paired_f2rn_mattress_keeps_combined_buttons_while_one_side_is_offline(
    hass, wsilver_radio, enable_custom_integrations,
):
    data = _paired_entry_data()
    for row in (data, *data[const.CONF_PAIR_CHILDREN]):
        row.pop("capabilities", None)
        row[const.CONF_BED_TYPE] = BED_TYPE
        row[const.CONF_PROTOCOL_VARIANT] = "model_f2rn_mattress"
        row[const.CONF_CONNECTION_MODE] = "idle"
    entry = MockConfigEntry(
        domain=const.DOMAIN, title="Pair", data=data, unique_id=PAIR_ID, version=AdjustableBedConfigFlow.VERSION,
    )
    entry.add_to_hass(hass)
    mattress = {"5e1a000179": "5e1a00010102020303020403050106000702080109020b0102071ee9"}
    wsilver_radio(LEFT_ADDR, mattress)
    _, right_notify = wsilver_radio(RIGHT_ADDR, mattress)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    expected = {
        f"ruf_richmat_mattress_{side}_pillow_{direction}_both"
        for side in ("left", "right")
        for direction in ("up", "down")
    }

    def combined_mattress_buttons() -> set[str]:
        return {
            suffix
            for e in er.async_entries_for_config_entry(registry, entry.entry_id)
            if e.domain == "button"
            for suffix in expected
            if e.unique_id.endswith(f"_{suffix}")
        }

    assert combined_mattress_buttons() == expected
    left_cover = next(
        e.entity_id
        for e in er.async_entries_for_config_entry(registry, entry.entry_id)
        if e.domain == "cover" and e.unique_id == f"{LEFT_ADDR}_ruf_richmat_mattress_left_pillow"
    )

    # Disconnecting one side clears live _normal_ready, but must not let a
    # peer capability report sweep the four combined mattress button rows.
    pair = entry_runtime(hass, entry.entry_id)
    await pair.children["left"].async_disconnect()
    assert not pair.children["left"].capability_controller._normal_ready
    right_notify("6e0e00037f")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert combined_mattress_buttons() == expected
    assert registry.async_get(left_cover) is not None

    # Once the left receiver reconnects without a powered mattress report,
    # the pair authoritatively retires those four combined buttons.
    wsilver_radio(LEFT_ADDR, {})
    assert await pair.children["left"].async_ensure_connected()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert combined_mattress_buttons() == set()
    assert registry.async_get(left_cover) is None


async def test_f2rn_leg_duration_keeps_both_entity_ids_and_writes_the_timer(
    hass, wsilver_radio, enable_custom_integrations,
):
    entry = await _entry_from_app(hass, "f2rn_mattress")
    registry = er.async_get(hass)
    right = registry.async_get_or_create(
        "select", const.DOMAIN, f"{ADDRESS}_controller_select_ruf_richmat_mattress_right_pillow_duration",
        config_entry=entry, disabled_by=None,
    )
    client, _ = wsilver_radio(ADDRESS, {
        "5e1a000179": "5e1a00010102020303020403050106000702080109020b0102071ee9",
    })
    assert await hass.config_entries.async_setup(entry.entry_id)
    timers = [e for e in er.async_entries_for_config_entry(registry, entry.entry_id)
              if e.unique_id.endswith("_pillow_duration")]
    assert {e.original_name for e in timers} == {
        "Left mattress leg support duration", "Right mattress leg support duration",
    }
    client.write_gatt_char.reset_mock()
    await hass.services.async_call(
        "select", "select_option", {"entity_id": right.entity_id, "option": "60_minutes"}, blocking=True,
    )
    assert _frames(client) == ["5e0207036a"]


async def test_amrn_weekly_disable_uses_freshly_reported_slot_settings(
    hass, wsilver_radio, enable_custom_integrations,
):
    entry = await _entry_from_app(hass, "amrn")
    client, notify = wsilver_radio(ADDRESS, {})
    assert await hass.config_entries.async_setup(entry.entry_id)
    notify("6e200d0501020100071e2ea59c")

    async def reply_to_query(_, frame, **_kwargs):
        if frame.hex() == "6e2008050100009c":
            notify("6e200d0501020100080f2f816b")

    client.write_gatt_char.reset_mock(side_effect=True)
    client.write_gatt_char.side_effect = reply_to_query
    with virtual_clock():
        await hass.services.async_call(
            const.DOMAIN, "set_alarm",
            {"device_id": _device_id(hass, entry), "slot": 1, "enabled": False}, blocking=True,
        )
    assert _frames(client)[-2:] == ["6e200d0501010100080f2f8069", "6e2008050100009c"]


async def test_disconnect_keeps_weekly_alarm_display_but_disable_rereads_slot(
    hass, wsilver_radio, enable_custom_integrations,
):
    entry = await _entry_from_app(hass, "czrn")
    _, notify = wsilver_radio(ADDRESS, {})
    assert await hass.config_entries.async_setup(entry.entry_id)
    runtime = entry_runtime(hass, entry.entry_id)
    notify("6e200d0501020100071e2ea59c")
    assert runtime.controller_state[CALENDAR_ALARM_COUNT] == 1
    await runtime.async_disconnect()
    assert runtime.controller_state[CALENDAR_ALARM_COUNT] == 1
    assert runtime.controller_state[CALENDAR_ALARMS][1]["hour"] == 7

    client, _ = wsilver_radio(ADDRESS, {"6e2008050100009c": "6e200d050102010008002ea57f"})
    with virtual_clock():
        await hass.services.async_call(
            const.DOMAIN, "set_alarm",
            {"device_id": _device_id(hass, entry), "slot": 1, "enabled": False},
            blocking=True,
        )
    frames = _frames(client)
    assert frames.index("6e2008050100009c") < frames.index("6e200d050101010008002ea47d")
    assert runtime.controller_state[CALENDAR_ALARMS][1]["hour"] == 8


@pytest.mark.parametrize(
    ("packet", "results"),
    [
        ("6e90c3410507", {"motor_4": "pass"}),
        ("6e90c341026e90c421e3", {"motor_4": "pass", "massager_2": "pass"}),
        ("6e90c34105076e90c421e3", {"motor_4": "pass", "massager_2": "pass"}),
        ("6e90c421e36e90c3410507", {"motor_4": "pass", "massager_2": "pass"}),
        ("6e90c341fe006e90c421e3", {"motor_4": "pass", "massager_2": "pass"}),
        ("6e90c341fe006e90c421e36e90c34102", None),
    ],
)
async def test_diagnostics_receive_complete_and_batched_results(
    hass, wsilver_radio, enable_custom_integrations, packet, results,
):
    entry = await _entry_from_app(hass, "l4rm")
    _, notify = wsilver_radio(ADDRESS, {"6e9ac000c8": "6e90c101c0"})
    assert await hass.config_entries.async_setup(entry.entry_id)
    notify(packet)
    assert entry_runtime(hass, entry.entry_id).controller_state.get(DETECTION_RESULTS_KEY) == results


@pytest.mark.parametrize(("model", "report"), [("uyrm", True), ("vyrm", True), ("vyrm", False), ("vhrn", True)])
async def test_aroma_requires_its_model_and_capability(hass, wsilver_radio, enable_custom_integrations, model, report):
    entry = await _entry_from_app(hass, model)
    client, notify = wsilver_radio(ADDRESS, {"6e1a000088": "6e1a000189"} if report else {})
    assert await hass.config_entries.async_setup(entry.entry_id)
    if report:
        notify("6e1a000189")
    device = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)[0]
    client.write_gatt_char.reset_mock()

    async def program():
        await hass.services.async_call(const.DOMAIN, "richmat_mh_aroma", {
            "device_id": device.id,
            "mode2_startup_minutes": 5, "mode3_startup_minutes": 15, "mode3_pause_hours": 2,
        }, blocking=True)

    with virtual_clock():
        if not report or model == "vhrn":
            with pytest.raises(ServiceValidationError):
                await program()
            assert _frames(client) == []
        else:
            await program()
            assert _frames(client) == ["6e1b05008e", "6e1c0f0099", "6e1d02008d"]


@pytest.mark.parametrize(
    ("model", "report", "option", "frame"),
    [
        ("a5rn", False, "anti_snore", "6e130046c7"),
        ("afrn", False, "anti_snore", "6e130046c7"),
        ("garm", False, "anti_snore", "6e130046c7"),
        ("cfrm", True, "zero_g", "6e130045c6"),
        ("cfrm", False, None, None),
        ("e1rm", True, None, None),
    ],
)
async def test_snore_setting_has_model_and_report_gates(
    hass, wsilver_radio, enable_custom_integrations, model, report, option, frame,
):
    entry = await _entry_from_app(hass, model)
    registry = er.async_get(hass)
    entity = registry.async_get_or_create(
        "select", const.DOMAIN, f"{ADDRESS}_controller_select_{SNORE_KEY}", config_entry=entry,
    )
    client, notify = wsilver_radio(ADDRESS, {"6e2100008f": "6e21010191"} if report else {})
    assert await hass.config_entries.async_setup(entry.entry_id)
    if report:
        notify("6e21010191")
    await hass.async_block_till_done()
    if option is None:
        assert hass.states.get(entity.entity_id) is None
        return
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await hass.services.async_call(
            "select", "select_option",
            {"entity_id": entity.entity_id, "option": option}, blocking=True,
        )
    assert _frames(client) == [frame]
    notify("6e230021b2")
    await hass.async_block_till_done()
    assert hass.states.get(entity.entity_id).state == "off"
    assert _frames(client) == [frame]


@pytest.mark.parametrize(("model", "color", "expected"), [
    ("cfrm", [0xff, 0, 0], "6e0cffff786e0d00007b"),
    ("d1rn", [0x02, 0xd4, 0xfe], "6e0cff00796e0d7ffff9"),
])
async def test_light_page_settings_and_lock_state(hass, wsilver_radio, enable_custom_integrations, model, color, expected):
    entry = await _entry_from_app(hass, model)
    client, notify = wsilver_radio(ADDRESS, {"6e0a000179": "6e0e00037f"})
    assert await hass.config_entries.async_setup(entry.entry_id)
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await hass.services.async_call(const.DOMAIN, "richmat_mh_light_color", {
            "device_id": _device_id(hass, entry), "rgb_color": color,
        }, blocking=True)
    assert _frames(client) == [expected]
    if model == "cfrm":
        entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        lock = next(e for e in entities if e.unique_id.endswith("wsilver_toggle_light_lock"))
        with virtual_clock():
            await hass.services.async_call("button", "press", {"entity_id": lock.entity_id}, blocking=True)
        notify("6e23000a9b")
        await hass.async_block_till_done()
        assert entry_runtime(hass, entry.entry_id).controller_state[SMART_LIGHT_LOCK_KEY] is True
        assert _frames(client) == [expected, "6e0100c02f"]
    else:
        entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        off = next(e for e in entities if e.unique_id.endswith("richmat_mh_75"))
        with virtual_clock():
            await hass.services.async_call("button", "press", {"entity_id": off.entity_id}, blocking=True)
        assert _frames(client) == [expected, "6e010075e4", END]


@pytest.mark.parametrize(("action", "models", "replies", "settings"), [
    ("richmat_mh_aroma", ("uyrm", "vyrm"), {"6e1a000088": "6e1a000189"},
     {"mode2_startup_minutes": 5, "mode3_startup_minutes": 15, "mode3_pause_hours": 2}),
    ("richmat_mh_aroma", ("richmat_revive", "vyrm"), {"6e1a000088": "6e1a000189"},
     {"mode2_startup_minutes": 5, "mode3_startup_minutes": 15, "mode3_pause_hours": 2}),
    ("richmat_mh_light_color", ("cfrm", "d1rn"), {"6e0a000179": "6e0e00037f"},
     {"rgb_color": [2, 212, 254]}),
])
@pytest.mark.parametrize("drop_before_preflight", [False, True])
async def test_setting_requires_every_report_and_link_at_first_write(
    hass, wsilver_radio, enable_custom_integrations, action, models, replies, settings, drop_before_preflight,
):
    if models[0] == const.BED_TYPE_RICHMAT_REVIVE:
        first = MockConfigEntry(
            domain=const.DOMAIN, version=AdjustableBedConfigFlow.VERSION, data={
                CONF_NAME: "Revive bed",
                CONF_ADDRESS: ADDRESS,
                const.CONF_BED_TYPE: const.BED_TYPE_RICHMAT_REVIVE,
                const.CONF_BLE_DEVICE_NAME: "UYRM0001",
                const.CONF_PROTOCOL_VARIANT: const.VARIANT_AUTO,
                const.CONF_CONNECTION_MODE: "always",
            },
        )
        first.add_to_hass(hass)
        client, _ = wsilver_radio(ADDRESS, replies, name="UYRM0001")
    else:
        first = await _entry_from_app(hass, models[0])
        client, _ = wsilver_radio(ADDRESS, replies)
    peer_address = "11:22:33:44:55:77"
    assert await hass.config_entries.async_setup(first.entry_id)
    await hass.async_block_till_done()
    second = await _entry_from_app(hass, models[1], address=peer_address)
    wsilver_radio(peer_address, replies)
    assert await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done()
    controller = entry_runtime(hass, first.entry_id).controller
    peer = entry_runtime(hass, second.entry_id)
    client.write_gatt_char.reset_mock()
    data = {"device_id": [_device_id(hass, first), _device_id(hass, second)], **settings}
    replacement, _ = wsilver_radio(peer_address, {})

    with virtual_clock():
        if drop_before_preflight:
            await peer.async_disconnect()
            with pytest.raises(ServiceValidationError) as err:
                await hass.services.async_call(const.DOMAIN, action, data, blocking=True)
            assert err.value.translation_key == "feature_not_supported"
            assert set(replies).intersection(_frames(replacement))
        else:
            writer = controller._write_gatt_with_retry
            reached_writer = asyncio.Event()

            async def reaching_writer(*args, **kwargs):
                reached_writer.set()
                await writer(*args, **kwargs)

            with patch.object(controller, "_write_gatt_with_retry", side_effect=reaching_writer):
                async with controller._ble_lock:
                    action_task = asyncio.create_task(hass.services.async_call(
                        const.DOMAIN, action, data, blocking=True,
                    ))
                    await asyncio.wait_for(reached_writer.wait(), 2)
                    await peer.async_disconnect()
                with pytest.raises(ServiceValidationError) as err:
                    await action_task
            assert err.value.translation_key == "bed_changed"
            assert not _frames(replacement)
    assert not _frames(client)


@pytest.mark.parametrize("wait_for_gatt", [False, True])
async def test_4i_live_angle_range_updates_the_number_and_guards_the_write(
    hass, wsilver_radio, enable_custom_integrations, wait_for_gatt,
):
    entry = await _entry_from_app(hass, "4i")
    client, notify = wsilver_radio(ADDRESS, {"6e9a000008": "6e900002ff"})
    assert await hass.config_entries.async_setup(entry.entry_id)
    controller = entry_runtime(hass, entry.entry_id).controller
    slider = next(e for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
                  if e.unique_id.endswith("richmat_mh_back_angle"))
    assert hass.states.get(slider.entity_id).attributes["max"] == 35
    notify("6e200a01030201001ebd")
    client.write_gatt_char.reset_mock()

    async def set_angle():
        await hass.services.async_call(
            "number", "set_value", {"entity_id": slider.entity_id, "value": 30}, blocking=True,
        )

    async def report_new_range():
        await asyncio.sleep(0.12 if wait_for_gatt else 0.045)
        notify("6e201101050201000000140200000019d7")

    with virtual_clock():
        if wait_for_gatt:
            async with controller._ble_lock:
                command = asyncio.create_task(set_angle())
                await report_new_range()
        else:
            command = asyncio.create_task(set_angle())
            await report_new_range()
        with pytest.raises(ServiceValidationError) as err:
            await command
    assert err.value.translation_key == "value_out_of_range"
    state = hass.states.get(slider.entity_id)
    assert state.attributes["max"] == 20
    assert float(state.state) == 20
    assert not _frames(client)
    await controller.stop_all()
    assert _frames(client) == [END]


@pytest.mark.parametrize(("model", "reply", "feedback", "expected"), [
    ("4i", "6e900002ff", "6e20090201020105a2", "6e20090201010206a3"),
    ("4i_2", "6e900001ff", "6e90a02dcb", "6e88a035cb"),
])
async def test_massage_slider_waits_and_uses_current_intensity_feedback(
    hass, wsilver_radio, enable_custom_integrations, model, reply, feedback, expected,
):
    entry = await _entry_from_app(hass, model)
    client, notify = wsilver_radio(ADDRESS, {"6e9a000008": reply, "6e08010178": "6e09010078"})
    assert await hass.config_entries.async_setup(entry.entry_id)
    slider = next(e for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
                  if e.unique_id.endswith("richmat_mh_foot_massage_intensity"))
    client.write_gatt_char.reset_mock()
    with virtual_clock() as clock:
        sent_ms = []

        async def stamp(_, _frame, **_kwargs):
            sent_ms.append(round(clock.now * 1000))

        client.write_gatt_char.side_effect = stamp
        command = asyncio.create_task(hass.services.async_call(
            "number", "set_value", {"entity_id": slider.entity_id, "value": 6}, blocking=True,
        ))
        await asyncio.sleep(0.045)
        notify(feedback)
        await command
    assert sent_ms == [100]
    assert _frames(client) == [expected]
    state = entry_runtime(hass, entry.entry_id).controller_state
    assert state[INTENSITY_KEYS["head"]] == 5
    assert state[INTENSITY_KEYS["foot"]] == 6


@pytest.mark.parametrize("model", ["d1rn", "e2rn", "enrn"])
async def test_usb_report_updates_registered_switch_without_echo(
    hass,
    mock_bleak_client,
    mock_coordinator_connected,
    enable_custom_integrations,
    model,
):
    entry = await _entry_from_app(hass, model)
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "switch",
        const.DOMAIN,
        f"{entry.data[CONF_ADDRESS]}_controller_switch_wsilver_usb_music",
        config_entry=entry,
        disabled_by=None,
    )
    notify = _receiver(mock_bleak_client, {"6e15010185": "6e90b0600e"})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert await runtime.async_ensure_connected()
    await hass.async_block_till_done()

    assert "6e15010185" in _frames(mock_bleak_client)
    entity = next(
        item
        for item in er.async_entries_for_config_entry(registry, entry.entry_id)
        if item.unique_id.endswith("controller_switch_wsilver_usb_music")
    )
    mock_bleak_client.write_gatt_char.reset_mock()
    with virtual_clock():
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": entity.entity_id}, blocking=True
        )
    assert _frames(mock_bleak_client) == [CONTROLS[model]["usb"], END]
    notify("6e90b1600f")
    await hass.async_block_till_done()
    assert _frames(mock_bleak_client) == [CONTROLS[model]["usb"], END]
    assert hass.states.get(entity.entity_id).state == "on"


async def test_ufrm_legacy_alarm_combination_and_cancel_use_registered_service(
    hass,
    mock_bleak_client,
    mock_coordinator_connected,
    enable_custom_integrations,
):
    entry = await _entry_from_app(hass, "ufrm")
    _receiver(
        mock_bleak_client,
        {
            "6e08010178": "6e09010078",
            "6e06017aef": "6e07010177",
            "6e06000074": "6e07010278",
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert await runtime.async_ensure_connected()
    sensor_key = "richmat_mh_alarm"
    entity = next(
        item
        for item in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if item.domain == "cover"
    )
    assert entity.device_id is not None
    mock_bleak_client.write_gatt_char.reset_mock()
    with (
        patch.object(dt_util, "now", return_value=datetime(2026, 1, 2, 22, 45, 12, tzinfo=UTC)),
        virtual_clock(),
    ):
        await hass.services.async_call(
            const.DOMAIN,
            "set_alarm",
            {
                "device_id": entity.device_id,
                "enabled": True,
                "time": "03:05",
                "wake_action": "tv",
                "massage": True,
                "massage_zone": "head",
            },
            blocking=True,
        )
    assert _frames(mock_bleak_client) == ["6e05040077", "6e06017aef"]
    assert runtime.controller_state[sensor_key] == "set"
    mock_bleak_client.write_gatt_char.reset_mock()
    with virtual_clock():
        await hass.services.async_call(
            const.DOMAIN,
            "set_alarm",
            {"device_id": entity.device_id, "enabled": False},
            blocking=True,
        )
    assert _frames(mock_bleak_client) == ["6e05000073", "6e06000074"]
    assert runtime.controller_state[sensor_key] == "cancelled"


def test_multi_alarm_reply_does_not_unlock_version_two_call_clock():
    from tests.test_ruf_richmat import make

    controller = make("wsilver2", "2i", "0002")
    controller._apply(protocol.Event("init", protocol.RX_ALARM_MULTI))
    assert not controller.supports_clock_sync
    assert controller.alarm_capability is None
    controller._apply(protocol.Event("init", protocol.RX_ALARM))
    assert controller.supports_clock_sync
    assert controller.alarm_capability.slots == 1


def _device_id(hass, entry):
    device = dr.async_get(hass).async_get_device_by_identifier(
        (const.DOMAIN, entry.data[CONF_ADDRESS]),
        entry.entry_id,
    )
    assert device is not None
    return device.id


async def _clock_service(hass, *devices):
    with patch.object(dt_util, "now", return_value=datetime(2026, 1, 2, 22, 45, 12, tzinfo=UTC)):
        await hass.services.async_call(
            const.DOMAIN, "sync_clock", {"device_id": list(devices)}, blocking=True
        )


@pytest.mark.parametrize("queued_first_frame", [True, False])
async def test_calendar_clock_frames_cannot_move_to_a_replacement_client(
    hass, enable_custom_integrations, wsilver_radio, queued_first_frame
):
    old_client, _ = wsilver_radio(ADDRESS, {})
    entry = await _entry_from_app(hass, "czrn")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert await runtime.async_ensure_connected()
    controller = runtime.controller
    device = _device_id(hass, entry)
    old_client.write_gatt_char.reset_mock()

    entered = asyncio.Event()
    proceed = asyncio.Event()
    method = "_write_gatt_with_retry" if queued_first_frame else "write_command"
    write = getattr(controller, method)

    async def intercept(*args, **kwargs):
        if queued_first_frame or args[0][2] == 0x0D:
            entered.set()
            await proceed.wait()
        await write(*args, **kwargs)

    with patch.object(controller, method, new=intercept):
        task = asyncio.create_task(_clock_service(hass, device))
        try:
            await asyncio.wait_for(entered.wait(), 3)
            assert _frames(old_client) == (
                [] if queued_first_frame else ["6e200c08020169584a780028"]
            )
            old_client.is_connected = False
            runtime._on_disconnect(old_client)
            new_client, _ = wsilver_radio(ADDRESS, {}, write_with_response=True)
            assert await runtime.async_ensure_connected()
            assert runtime.client is new_client and runtime.controller is not controller
            new_client.write_gatt_char.reset_mock()
        finally:
            proceed.set()
        with pytest.raises((HomeAssistantError, ConnectionError)):
            await task
    new_client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("model", ["enrn", "4i"])
async def test_stale_subscription_cannot_publish_after_reconnect(
    hass, enable_custom_integrations, wsilver_radio, model
):
    _, old_notify = wsilver_radio(ADDRESS, {"6e9a000008": "6e900002ff"})
    entry = await _entry_from_app(hass, model)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert await runtime.async_ensure_connected()
    await runtime.async_disconnect()
    new_client, _ = wsilver_radio(
        ADDRESS,
        {
            "6e9a000008": "6e900002ff",
            "6e15010185": "6e90b0600e",
            "6e2008010300009a": "6e200a01030201000aa9",
        },
    )
    assert await runtime.async_ensure_connected()
    await hass.async_block_till_done()
    assert runtime.client is new_client
    assert not runtime.controller.supports_clock_sync
    key, expected, stale = (
        ("wsilver_usb_music", False, "6e90b1600f")
        if model == "enrn"
        else (ANGLE_KEYS["back"], 10, "6e200a010302010019b8")
    )
    assert runtime.controller_state[key] == expected
    snapshot = entry.data["capabilities"]["richmat_mh"]
    old_notify(stale)
    old_notify("6e09010078")
    await hass.async_block_till_done()
    assert runtime.controller_state[key] == expected
    assert entry.data["capabilities"]["richmat_mh"] == snapshot


async def test_old_subscription_version_cannot_reinitialize_replacement(
    hass, enable_custom_integrations, wsilver_radio,
):
    _, old_notify = wsilver_radio(ADDRESS, {})
    entry = await _entry_from_app(hass, "4i")
    assert await hass.config_entries.async_setup(entry.entry_id)
    runtime = entry_runtime(hass, entry.entry_id)
    await runtime.async_disconnect()
    replacement, _ = wsilver_radio(ADDRESS, {})
    assert await runtime.async_ensure_connected()
    assert runtime.controller.route == "L"
    replacement.write_gatt_char.reset_mock()
    old_notify("6e900002ff")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert runtime.controller.route == "L"
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("peer_supports_alarm", [True, False])
@pytest.mark.parametrize("model", ["ufrm", "7irm"])
async def test_countdown_alarm_checks_offline_peer_before_writing(
    hass, enable_custom_integrations, wsilver_radio, model, peer_supports_alarm
):
    second_address = "11:22:33:44:55:77"
    version = {"6e9a000008": "6e900001ff"} if model == "7irm" else {}
    capability = version | {"6e08010178": "6e09010078"}
    first_client, _ = wsilver_radio(ADDRESS, capability)
    wsilver_radio(second_address, version if peer_supports_alarm else capability)
    first = await _entry_from_app(hass, model)
    assert await hass.config_entries.async_setup(first.entry_id)
    await hass.async_block_till_done()
    assert await entry_runtime(hass, first.entry_id).async_ensure_connected()
    second = await _entry_from_app(hass, model, address=second_address)
    assert await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done()
    peer = entry_runtime(hass, second.entry_id)
    assert await peer.async_ensure_connected()
    await peer.async_disconnect()
    assert (peer.capability_controller.alarm_capability is None) == peer_supports_alarm
    peer_client, _ = wsilver_radio(second_address, capability if peer_supports_alarm else version)
    first_client.write_gatt_char.reset_mock()

    async def set_alarm():
        options = (
            {"enabled": False}
            if model == "7irm"
            else {
                "enabled": True,
                "time": "03:05",
                "wake_action": "tv",
                "massage": True,
                "massage_zone": "head",
            }
        )
        with patch.object(
            dt_util, "now", return_value=datetime(2026, 1, 2, 22, 45, 12, tzinfo=UTC)
        ):
            await hass.services.async_call(
                const.DOMAIN,
                "set_alarm",
                {
                    "device_id": [_device_id(hass, first), _device_id(hass, second)],
                    **options,
                },
                blocking=True,
            )

    sent = ["6e05000174", "6e06000074"] if model == "7irm" else ["6e05040077", "6e06017aef"]
    if peer_supports_alarm:
        await set_alarm()
        assert _frames(first_client) == _frames(peer_client)[-2:] == sent
    else:
        with pytest.raises(ServiceValidationError) as err:
            await set_alarm()
        assert not _frames(first_client)
        assert not set(sent).intersection(_frames(peer_client))
        assert err.value.translation_key == "alarm_not_supported"
    assert "6e08010178" in _frames(peer_client)


@pytest.mark.parametrize("peer_disconnects", [True, False])
async def test_ergobed_clock_rechecks_wsilver_after_status_query(
    hass, enable_custom_integrations, wsilver_radio, peer_disconnects
):
    first_client, _ = wsilver_radio(ADDRESS, {})
    service = BleakGATTService(None, 1, "0000ffe0-0000-1000-8000-00805f9b34fb")
    characteristic = BleakGATTCharacteristic(
        None,
        2,
        "0000ffe1-0000-1000-8000-00805f9b34fb",
        ["notify", "write-without-response"],
        lambda: 20,
        service,
    )
    first_client.services = BleakGATTServiceCollection()
    first_client.services.add_service(service)
    first_client.services.add_characteristic(characteristic)
    first = MockConfigEntry(
        domain=const.DOMAIN,
        version=AdjustableBedConfigFlow.VERSION,
        data={
            CONF_ADDRESS: ADDRESS,
            CONF_NAME: "ErgoBed",
            const.CONF_BED_TYPE: const.BED_TYPE_ERGOBED,
            const.CONF_BLE_DEVICE_NAME: "HHC0000001DE0X",
            const.CONF_CONNECTION_MODE: "always",
        },
    )
    first.add_to_hass(hass)
    assert await hass.config_entries.async_setup(first.entry_id)
    ergo = entry_runtime(hass, first.entry_id)
    assert await ergo.async_ensure_connected()
    if (startup := ergo.controller._startup_task) is not None:
        await startup

    peer_address = "11:22:33:44:55:77"
    peer_client, _ = wsilver_radio(
        peer_address, {"6e9a000008": "6e900002ff", "6e08010178": "6e09010078"}
    )
    second = await _entry_from_app(hass, "7irm", address=peer_address)
    assert await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done()
    peer = entry_runtime(hass, second.entry_id)
    assert peer.controller.supports_clock_sync
    first_client.write_gatt_char.reset_mock()
    peer_client.write_gatt_char.reset_mock()

    async def write(_, frame, **_kwargs):
        if frame == TIMER_PREFIX and peer_disconnects:
            assert peer.is_connected
            await peer.async_disconnect()

    first_client.write_gatt_char.side_effect = write
    devices = (_device_id(hass, first), _device_id(hass, second))
    if peer_disconnects:
        with pytest.raises(ServiceValidationError) as err:
            await _clock_service(hass, *devices)
        assert err.value.translation_key == "bed_changed"
        assert _frames(first_client) == [TIMER_PREFIX.hex()]
        assert not _frames(peer_client)
    else:
        await _clock_service(hass, *devices)
        assert _frames(first_client) == [TIMER_PREFIX.hex(), b"$#224512110000002A\r".hex()]
        assert _frames(peer_client) == list(CALL_CLOCK)


async def test_clock_reconnects_a_saved_legacy_receiver_before_checking_support(
    hass,
    mock_bleak_client,
    mock_coordinator_connected,
    enable_custom_integrations,
):
    replies = {}
    _receiver(mock_bleak_client, replies, reply_delay=0.01)
    entry = await _entry_from_app(hass, "7irm")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert not runtime.controller.supports_clock_sync
    await runtime.async_disconnect()
    assert not runtime.is_connected
    assert not runtime.capability_controller.supports_clock_sync

    replies.update({"6e9a000008": "6e900002ff", "6e08010178": "6e09010078"})
    mock_bleak_client.write_gatt_char.reset_mock()
    await _clock_service(hass, _device_id(hass, entry))

    assert _frames(mock_bleak_client)[-2:] == list(CALL_CLOCK)
    assert "6e08010178" in _frames(mock_bleak_client)[:-2]


@pytest.mark.parametrize(
    ("first_bed", "reconnected_state"),
    [
        ("wsilver", "unsupported"),
        ("wsilver", "supported"),
        ("wsilver", "disconnect_during_gatt_wait"),
        ("myside", "disconnect_during_gatt_wait"),
        ("myside", "disconnect_before_gatt_submission"),
        ("bobpowerbase", "disconnect_before_gatt_submission"),
        ("myside", "supported"),
        ("bobpowerbase", "supported"),
    ],
)
async def test_mixed_clock_call_checks_every_reconnected_target_before_writing(
    hass,
    mock_establish_connection,
    mock_async_ble_device_from_address,
    enable_custom_integrations,
    first_bed,
    reconnected_state,
):
    second_address = "11:22:33:44:55:77"
    clients = {address: MagicMock(spec=BleakClient) for address in (ADDRESS, second_address)}
    replies = {"6e9a000008": "6e900002ff", "6e08010178": "6e09010078"}

    def device_from_address(_hass, address, **_kwargs):
        return BLEDevice(address, "Test Bed", {"source": "local"})

    async def connect(_client_class, device, *_args, **_kwargs):
        client = clients[device.address]
        client.is_connected = True
        return client

    mock_async_ble_device_from_address.side_effect = device_from_address
    mock_establish_connection.side_effect = connect
    for address, client in clients.items():
        client.address = address
        client.mtu_size = 23
        client.is_connected = False

        async def disconnect(active=client):
            active.is_connected = False

        client.disconnect = AsyncMock(side_effect=disconnect)
        _receiver(
            client,
            replies if address == second_address else {},
            reply_delay=0.01,
            write_with_response=first_bed != "wsilver" and address == ADDRESS,
        )

    if first_bed == "wsilver":
        first = await _entry_from_app(hass, "czrn")
    else:
        name, variant = {
            "myside": ("My Side", "78"),
            "bobpowerbase": ("Power Bob Base", "ultra_sh"),
        }[first_bed]
        first = MockConfigEntry(
            domain=const.DOMAIN,
            version=AdjustableBedConfigFlow.VERSION,
            data={
                CONF_ADDRESS: ADDRESS,
                CONF_NAME: name,
                const.CONF_BED_TYPE: first_bed,
                const.CONF_PROTOCOL_VARIANT: variant,
                const.CONF_CONNECTION_MODE: "always",
            },
        )
        first.add_to_hass(hass)
    assert await hass.config_entries.async_setup(first.entry_id)
    live = await _entry_from_app(hass, "7irm", address=second_address)
    assert await hass.config_entries.async_setup(live.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, live.entry_id)
    assert runtime.controller.supports_clock_sync
    await runtime.async_disconnect()
    assert not runtime.is_connected
    assert runtime.capability_controller.supports_clock_sync

    if reconnected_state == "unsupported":
        del replies["6e08010178"]
    for client in clients.values():
        client.write_gatt_char.reset_mock()
    first_controller = entry_runtime(hass, first.entry_id).controller
    first_client = clients[first.data[CONF_ADDRESS]]
    live_client = clients[live.data[CONF_ADDRESS]]
    devices = (_device_id(hass, first), _device_id(hass, live))
    if reconnected_state == "supported":
        await _clock_service(hass, *devices)
        expected = ["6e200d080301380102162d0c31"]
        if first_bed == "wsilver":
            expected.insert(0, "6e200c08020169584a780028")
        assert _frames(first_client) == expected
        assert _frames(live_client)[-2:] == list(CALL_CLOCK)
    elif reconnected_state == "unsupported":
        with pytest.raises(ServiceValidationError) as err:
            await _clock_service(hass, *devices)
        assert err.value.translation_key == "clock_sync_not_supported"
    elif reconnected_state == "disconnect_during_gatt_wait":
        writer = "_send" if first_bed == "myside" else "_write_gatt_with_retry"
        write = getattr(first_controller, writer)
        waiting = asyncio.Event()

        async def reaching_writer(*args, **kwargs):
            waiting.set()
            await write(*args, **kwargs)

        with patch.object(first_controller, writer, side_effect=reaching_writer):
            async with first_controller._ble_lock:
                command = asyncio.create_task(_clock_service(hass, *devices))
                await asyncio.wait_for(waiting.wait(), 5)
                assert runtime.is_connected
                await runtime.async_disconnect()
            with pytest.raises(ServiceValidationError) as err:
                await command
        assert err.value.translation_key == "bed_changed"
    else:
        create_task = asyncio.create_task
        reached_submission_task = False

        def intercept_submission_task(coro, **kwargs):
            nonlocal reached_submission_task
            if (
                reached_submission_task
                or current_command_context() is None
                or not first_controller._ble_lock.locked()
            ):
                return create_task(coro, **kwargs)
            reached_submission_task = True

            async def disconnect_before_write():
                try:
                    assert runtime.is_connected
                    await runtime.async_disconnect()
                    return await coro
                finally:
                    coro.close()

            return create_task(disconnect_before_write(), **kwargs)

        with (
            patch.object(asyncio, "create_task", new=intercept_submission_task),
            pytest.raises(ServiceValidationError) as err,
        ):
            await _clock_service(hass, *devices)
        assert reached_submission_task
        assert err.value.translation_key == "bed_changed"
    if reconnected_state != "supported":
        assert _frames(first_client) == []
        assert not set(CALL_CLOCK).intersection(_frames(live_client))
    assert "6e08010178" in _frames(live_client)


async def test_usb_command_rechecks_feedback_while_waiting_for_gatt(
    hass,
    mock_bleak_client,
    mock_coordinator_connected,
    enable_custom_integrations,
):
    entry = await _entry_from_app(hass, "d1rn")
    registry = er.async_get(hass)
    entity = registry.async_get_or_create(
        "switch",
        const.DOMAIN,
        f"{entry.data[CONF_ADDRESS]}_controller_switch_wsilver_usb_music",
        config_entry=entry,
        disabled_by=None,
    )
    notify = _receiver(mock_bleak_client, {"6e15010185": "6e90b0600e"})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    controller = runtime.controller
    write = controller._write_gatt_with_retry
    waiting = asyncio.Event()

    async def reaching_writer(*args, **kwargs):
        waiting.set()
        await write(*args, **kwargs)

    mock_bleak_client.write_gatt_char.reset_mock()
    with patch.object(controller, "_write_gatt_with_retry", side_effect=reaching_writer):
        async with controller._ble_lock:
            command = asyncio.create_task(
                hass.services.async_call(
                    "switch", "turn_on", {"entity_id": entity.entity_id}, blocking=True
                )
            )
            await asyncio.wait_for(waiting.wait(), 2)
            notify("6e90b1600f")
        await command
    assert _frames(mock_bleak_client) == []
    assert hass.states.get(entity.entity_id).state == "on"


async def test_startup_feedback_uses_negotiated_ver2_and_skips_unknown_clock_reply(
    hass,
    mock_bleak_client,
    mock_coordinator_connected,
    enable_custom_integrations,
):
    entry = await _entry_from_app(hass, "4i")
    _receiver(
        mock_bleak_client,
        {
            "6e9a000008": "6e900002ff",
            "6e08010178": ("6e09000077", "6e09010078"),
            "6e2008010300009a": "6e200a01030201001ebd",
            "6e20080b020000a3": "6e20090b02020001a7",
            "6e20080201000099": "6e20090201020204a2",
        },
        reply_delay=0.01,
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert runtime.controller.supports_clock_sync
    assert runtime.controller_state[ANGLE_KEYS["back"]] == 30
    assert runtime.controller_state[MOTOR_MODE_KEY] == "mode2"
    assert runtime.controller_state[INTENSITY_KEYS["foot"]] == 4


@pytest.mark.parametrize(
    "disabled_by",
    [None, er.RegistryEntryDisabler.INTEGRATION, er.RegistryEntryDisabler.USER],
)
async def test_usb_retype_preserves_enablement(
    hass,
    mock_bleak_client,
    mock_coordinator_connected,
    enable_custom_integrations,
    disabled_by,
):
    entry = await _entry_from_app(hass, "d1rn")
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "button",
        const.DOMAIN,
        f"{entry.data[CONF_ADDRESS]}_richmat_mh_c4",
        config_entry=entry,
        disabled_by=disabled_by,
    )
    _receiver(mock_bleak_client, {"6e15010185": "6e90b0600e"})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entity = next(
        item
        for item in er.async_entries_for_config_entry(registry, entry.entry_id)
        if item.unique_id.endswith("controller_switch_wsilver_usb_music")
    )
    assert entity.disabled_by == disabled_by


def test_unknown_clock_reply_does_not_consume_a_following_alarm_in_the_same_notification():
    classifier = AppClassifier("wsilver2")
    assert classifier.feed(bytes.fromhex("6e0900")) == []
    assert classifier.feed(bytes.fromhex("00776e09010078")) == [
        protocol.Event("init", protocol.RX_ALARM)
    ]
    assert not classifier.buffer
