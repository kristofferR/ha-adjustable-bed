"""TSI RFP framing, exact receiver admission and finite AB control."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from bleak.backends.bluezdbus import defs
from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
from bleak.exc import BleakError
from dbus_fast import MessageType
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError

from custom_components.adjustable_bed import config_flow
from custom_components.adjustable_bed.beds import tsi_rfp as runtime
from custom_components.adjustable_bed.bluetooth_freshness import (
    AdvertisementEvidence,
    FreshnessStatus,
)
from custom_components.adjustable_bed.codec import tsi_rfp as codec
from custom_components.adjustable_bed.const import (
    BED_TYPE_TSI_RFP,
    CONF_BED_TYPE,
    CONF_TSI_RFP_RECEIVER,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.pairing import standalone_only_app
from custom_components.adjustable_bed.profiles import tsi_rfp as app
from custom_components.adjustable_bed.setup_operation import OperationOutcome, OperationResult
from custom_components.adjustable_bed.setup_questions import FlowContext, setup_profile_for
from tests.hold_lease_wire import virtual_clock
from tests.state_helpers import published
from tests.tsi_rfp_vectors import RX, RX_STATUS_FIELDS, TX

ADDRESS = "AA:BB:CC:DD:EE:FF"
OTHER = "AA:BB:CC:DD:EE:01"
LIGHT_OFF = bytearray.fromhex(RX[1][1])
LIGHT_ON = bytearray.fromhex(RX[0][1])


@pytest.mark.parametrize(
    "name,previous,side,key,parameter,expected", TX, ids=[row[0] for row in TX]
)
def test_frozen_transmissions(name, previous, side, key, parameter, expected):
    assert (
        codec.frame(codec.next_csn(previous), side, bytes.fromhex(key), parameter).hex(" ")
        == expected
    )


@pytest.mark.parametrize("name,packet,light", RX, ids=[row[0] for row in RX])
def test_frozen_status_fields(name, packet, light):
    assert codec.decode_status(bytes.fromhex(packet)) == codec.Status(light, *RX_STATUS_FIELDS[name])


def test_status_parses_the_tag_and_complete_zero_echo_only():
    assert codec.decode_status(LIGHT_ON[:26]) is not None
    assert codec.decode_status(LIGHT_ON[:25]) is None
    assert codec.decode_status(bytes([0x24]) + LIGHT_ON[1:]) is not None
    assert codec.decode_status(bytes([0x22]) + LIGHT_ON[1:]) is None
    assert codec.decode_status(LIGHT_ON[:4] + codec.LIGHT_TOGGLE + LIGHT_ON[8:]) is None


class Table(list):
    """A fake discovered service table with handle-based lookup."""

    @property
    def characteristics(self):
        return {char.handle: char for service in self for char in service.characteristics}

    def get_characteristic(self, handle):
        return self.characteristics.get(handle)


def _client(write=("write",), notify=("notify",)):
    writer = SimpleNamespace(uuid=app.WRITE, properties=write, handle=2, descriptors=[])
    receiver = SimpleNamespace(
        uuid=app.NOTIFY,
        properties=notify,
        handle=4,
        descriptors=[SimpleNamespace(uuid=app.CCCD, characteristic_handle=4)],
    )
    return SimpleNamespace(
        address=ADDRESS,
        is_connected=True,
        services=Table([SimpleNamespace(uuid=app.SERVICE, characteristics=[writer, receiver])]),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        write_gatt_char=AsyncMock(),
        disconnect=AsyncMock(),
    )


def _coordinator(client, address=ADDRESS):
    return Mock(
        spec=AdjustableBedCoordinator,
        client=client,
        address=address,
        connection_generation=1,
        position_sides={},
        position_started_at=None,
        cancel_command=asyncio.Event(),
        record_command_trace=Mock(),
        entry=SimpleNamespace(data={CONF_TSI_RFP_RECEIVER: address}, options={}),
    )


def _notify(client, packet=LIGHT_OFF, sender=None):
    target, callback = client.start_notify.await_args.args
    callback(target if sender is None else sender, packet)


def _writes(client):
    return [call.args[1].hex() for call in client.write_gatt_char.await_args_list]


def _reply_to_status(client, packet=LIGHT_OFF):
    async def write(_char, data, *, response):
        if data[4:] == codec.STATUS:
            _notify(client, packet)

    client.write_gatt_char.side_effect = write


@pytest.mark.parametrize(
    "write,notify",
    [
        ((), ("notify",)),
        (("write",), ("indicate",)),
        (("write",), ("notify", "indicate")),
    ],
)
async def test_rejects_ambiguous_or_missing_roles_before_subscribing(write, notify):
    client = _client(write, notify)
    controller = runtime.TsiRfpController(_coordinator(client))
    with pytest.raises(BedNotConnectedError) as raised:
        await controller.start_notify()
    assert raised.value.translation_key == "tsi_rfp_gatt"
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


def test_dual_property_writer_uses_the_android_default():
    client = _client(("write", "write-without-response"))
    assert not runtime.qualify_receiver(client, ADDRESS).response


@pytest.mark.parametrize(
    ("name", "slots", "massage", "frequency"),
    [
        ("GOOD_BOX", (4,), False, False),
        ("GOOD+_BOX", (2, 4, 5), True, False),
        ("BETTER_BOX", (2, 3, 4, 5), True, False),
        ("BEST_BOX", (2, 3, 4, 5, 6, 7, 8), True, True),
        ("BEST+_BOX", (2, 3, 4, 5, 6, 7, 8), True, True),
    ],
)
def test_named_layout_declares_exact_controls(name, slots, massage, frequency):
    layout = app.selected_layout("auto", name + "_123456")
    controller = runtime.TsiRfpController(_coordinator(_client()), layout=layout)
    assert [spec.key for spec in controller.motor_control_specs] == ["back", "legs", "lumbar"]
    assert tuple(slot for slot in range(1, 9) if controller.is_memory_slot_recallable(slot)) == slots
    assert controller.supports_massage is massage
    assert bool(controller.controller_number_specs) is frequency


@pytest.mark.parametrize(("layout", "second"), [("BETTER_BOX", "White"), ("BEST_BOX", "Green")])
def test_positions_are_named_after_the_apps_pictures(layout, second):
    controller = runtime.TsiRfpController(_coordinator(_client()), layout=app.LAYOUTS[layout])
    names = controller.memory_slot_names
    assert names[:5] == (None, f"{second} dot position", "TV", "Anti-snore", "Star position")
    assert len(names) == controller.memory_slot_count


async def test_held_directions_and_picker_recall_use_the_selected_channel():
    client = _client()
    controller = runtime.TsiRfpController(_coordinator(client), layout=app.LAYOUTS["BEST_BOX"], side=2)
    await controller.start_notify()
    with virtual_clock() as clock:
        await controller.hold_control("lumbar_down", 220)
        assert clock.time() == pytest.approx(0.2)
        await controller.stop_all()
        await controller.preset_memory(7)
    assert _writes(client) == [
        "0801040200000020", "0802040200000020", "0803040200000020", "0804040280000000",
    ]


async def test_routine_checks_counters_and_yoga_waits_for_its_start():
    client = _client()
    controller = runtime.TsiRfpController(_coordinator(client), layout=app.LAYOUTS["BEST+_BOX"], side=1)
    await controller.start_notify()
    reply = bytearray(LIGHT_OFF)
    reply[24:26] = (50).to_bytes(2, "little")
    _reply_to_status(client, reply)
    with virtual_clock() as clock:
        with pytest.raises(ServiceValidationError) as error:
            await controller.start_routine("yoga")
        assert error.value.translation_key == "tsi_rfp_routine_requires_flat"
        assert _writes(client) == ["0801040100000000"]
        reply[24:26] = bytes(2)
        await controller.start_routine("yoga")
        assert clock.time() == pytest.approx(5.4)
        await controller.interrupt_routine()
    assert [data[8:] for data in _writes(client)] == [
        "00000000", "00000000", *(["00400000"] * 3), *(["00000000"] * 3),
        *(["02000003"] * 3), *(["00000000"] * 3),
    ]


@pytest.mark.parametrize("fail_interrupt", (False, True))
async def test_sleep_aid_timer_releases_the_link_requirement_at_expiry(monkeypatch, fail_interrupt):
    monkeypatch.setattr(app, "SLEEP_AID_SECONDS", 1)
    client = _client()
    coordinator = _coordinator(client)
    controller = runtime.TsiRfpController(coordinator, layout=app.LAYOUTS["BEST_BOX"])
    tasks = []
    cleanup_requires_connection = []

    def spawn(coro):
        tasks.append(asyncio.create_task(coro))

    async def execute(command, *, admit_if, **kwargs):
        assert admit_if()
        try:
            await command(controller)
        finally:
            # The coordinator runs its disconnect-timer cleanup before the
            # automatic interrupt's outer task sees a write failure.
            cleanup_requires_connection.append(controller.requires_persistent_connection)

    coordinator.hass = SimpleNamespace(async_create_task=spawn)
    coordinator.async_execute_controller_command.side_effect = execute
    await controller.start_notify()
    ready = bytearray(LIGHT_OFF)
    ready[20:26] = bytes(6)
    _reply_to_status(client, ready)
    with virtual_clock():
        await controller.start_routine("sleep_aid")
        assert controller.requires_persistent_connection
        if fail_interrupt:
            client.write_gatt_char.side_effect = BleakError("interrupt failed on the live link")
        await asyncio.sleep(1)
        await asyncio.gather(*tasks)
    assert len(tasks) == 1
    assert cleanup_requires_connection == [False]
    assert client.is_connected
    if not fail_interrupt:
        assert [data[8:] for data in _writes(client)] == [
            "00000000", *(["00000100"] * 3), *(["00000000"] * 3),
            *(["02000003"] * 3), *(["00000000"] * 3),
        ]
    assert not controller.requires_persistent_connection


async def test_cancelled_routine_query_cannot_admit_the_next_command():
    client = _client()
    coordinator = _coordinator(client)
    controller = runtime.TsiRfpController(coordinator, layout=app.LAYOUTS["BEST_BOX"])
    await controller.start_notify()
    requested = asyncio.Event()
    client.write_gatt_char.side_effect = lambda *args, **kwargs: requested.set()
    ready = bytearray(LIGHT_OFF)
    ready[20:26] = bytes(6)
    with virtual_clock() as clock:
        pending = asyncio.create_task(controller.start_routine("yoga"))
        await requested.wait()
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
        assert controller._link is not None
        assert controller._link.reply_deadline > clock.time()
        _notify(client, ready)
        with pytest.raises(ServiceValidationError) as error:
            await controller.start_routine("yoga")
        assert error.value.translation_key == "tsi_rfp_status_reconnect"
        assert _writes(client) == ["0801040000000000"]

        coordinator.connection_generation += 1
        controller.on_disconnect()
        await controller.start_notify()
        _reply_to_status(client, ready)
        await controller.start_routine("yoga")
    assert [data[8:] for data in _writes(client)[1:]] == [
        "00000000", *(["00400000"] * 3), *(["00000000"] * 3),
    ]


@pytest.mark.parametrize(
    "problem", ["peer", "duplicate-service", "wrong-service", "cccd-owner", "cccd-missing"]
)
def test_qualification_requires_an_exact_table_and_peer(problem):
    client = _client()
    service = client.services[0]
    receiver = service.characteristics[1]
    if problem == "peer":
        client.address = OTHER
    elif problem == "duplicate-service":
        client.services.append(service)
    elif problem == "wrong-service":
        client.services.append(
            SimpleNamespace(uuid="other", characteristics=[service.characteristics.pop()])
        )
    elif problem == "cccd-owner":
        receiver.descriptors[0].characteristic_handle = 2
    else:
        service.characteristics[0].descriptors = receiver.descriptors
        receiver.descriptors = []
    with pytest.raises(BedNotConnectedError):
        runtime.qualify_receiver(client, ADDRESS)


async def test_factory_and_setup_require_explicit_app_and_receiver_confirmation(hass):
    data = {CONF_ADDRESS: ADDRESS, CONF_BED_TYPE: BED_TYPE_TSI_RFP}
    profile = setup_profile_for(data)
    assert profile is not None
    assert profile.errors(data, FlowContext(hass)) == {
        CONF_TSI_RFP_RECEIVER: "tsi_rfp_confirmation_required"
    }
    assert standalone_only_app(BED_TYPE_TSI_RFP) == "TSI RFP"
    advert = SimpleNamespace(
        name="BEST+", address=ADDRESS, service_uuids=[app.SERVICE], manufacturer_data={}
    )
    detection = detect_bed_type_detailed(advert)
    assert detection.bed_type != BED_TYPE_TSI_RFP
    assert BED_TYPE_TSI_RFP not in (detection.ambiguous_types or ())

    coordinator = _coordinator(_client())
    coordinator.hass = hass
    coordinator.entry.data[CONF_TSI_RFP_RECEIVER] = OTHER
    with pytest.raises(BedNotConnectedError) as raised:
        await create_controller(coordinator, BED_TYPE_TSI_RFP, None, None)
    assert raised.value.translation_key == "tsi_rfp_receiver"
    coordinator.entry.data[CONF_TSI_RFP_RECEIVER] = ADDRESS.lower()
    assert isinstance(
        await create_controller(coordinator, BED_TYPE_TSI_RFP, None, None), runtime.TsiRfpController
    )


async def test_setup_probe_stops_after_checking_the_table(hass, monkeypatch):
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    client = _client()
    evidence = AdvertisementEvidence(status=FreshnessStatus.FRESH)
    monkeypatch.setattr(config_flow, "async_gate_connection", lambda *a, **kw: (evidence, client))
    connect = AsyncMock(return_value=client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    read = AsyncMock()
    monkeypatch.setattr(config_flow, "read_ble_device_info", read)
    monkeypatch.setattr(config_flow, "client_source", lambda client: None)
    monkeypatch.setattr(config_flow, "async_prepare_fresh_proxy_gatt", AsyncMock(return_value=None))
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)

    report = await flow._probe_capabilities(ADDRESS, "auto", BED_TYPE_TSI_RFP)
    assert not report.connected
    connect.assert_not_awaited()
    report = await flow._probe_capabilities(
        ADDRESS, "auto", BED_TYPE_TSI_RFP, tsi_rfp_confirmed_address=ADDRESS
    )
    assert report.connected and report.writable_count == 1, report.error
    assert connect.await_args.kwargs["use_services_cache"] is False
    client.disconnect.assert_awaited_once()
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()
    read.assert_not_awaited()


async def test_setup_cannot_finish_before_qualification(hass, monkeypatch):
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    flow._pending_entry = {
        CONF_ADDRESS: ADDRESS,
        CONF_BED_TYPE: BED_TYPE_TSI_RFP,
        CONF_TSI_RFP_RECEIVER: ADDRESS,
    }
    flow.async_begin_operation()
    create = AsyncMock(return_value={"type": FlowResultType.CREATE_ENTRY})
    monkeypatch.setattr(flow, "_async_create_selected_app_entry", create)
    flow.operation.result = OperationResult(
        outcome=OperationOutcome.CONNECTION_FAILED,
        payload=config_flow.CapabilityReport(device_found=True, connected=True),
    )
    assert (await flow.async_step_verify_connection())["type"] == FlowResultType.FORM
    assert (await flow.async_step_verify_connection({"action": "finish"}))[
        "type"
    ] == FlowResultType.FORM
    create.assert_not_awaited()
    flow.operation.result = OperationResult(
        outcome=OperationOutcome.SUCCESS,
        payload=config_flow.CapabilityReport(device_found=True, connected=True, writable_count=1),
    )
    assert (await flow.async_step_verify_connection({}))["type"] == FlowResultType.CREATE_ENTRY


async def test_late_subscription_cannot_qualify_a_replaced_link():
    client = _client()
    coordinator = _coordinator(client)
    controller = runtime.TsiRfpController(coordinator)
    client.start_notify.side_effect = lambda *args: setattr(coordinator, "client", _client())
    with pytest.raises(BedNotConnectedError):
        await controller.start_notify()
    with pytest.raises(BedNotConnectedError):
        await controller.refresh_status()
    client.write_gatt_char.assert_not_awaited()
    coordinator.client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("mode,response", [("write", True), ("write-without-response", False)])
async def test_toggle_consumes_one_explicit_status_and_sends_six_ab_frames(
    mode, response, monkeypatch
):
    monkeypatch.setattr(app, "BURST_INTERVAL_MS", 0)
    client = _client((mode,))
    controller = runtime.TsiRfpController(_coordinator(client))
    await controller.start_notify()
    notifier = client.services[0].characteristics[1]
    assert client.start_notify.await_args.args[0] is notifier
    _notify(client)  # A notification without a query cannot open the gate.
    with pytest.raises(ServiceValidationError) as raised:
        await controller.toggle_light()
    assert raised.value.translation_key == "tsi_rfp_status_required"
    client.write_gatt_char.assert_not_awaited()

    _reply_to_status(client)
    await controller.refresh_status()
    assert controller.protocol_diagnostics == {
        "app_reported_light_bit": False,
        "routine_gate_flag": False,
        "music_massage_flag": False,
        "raw_counter_magnitudes": (49, 0, 50),
        "mode_or_best_frequency_candidate": 3,
        "best_plus_frequency_candidate": 35,
    }
    _reply_to_status(client, LIGHT_ON)
    await controller.toggle_light()
    assert _writes(client) == [
        "0801040000000000",
        "0802040000020000",
        "0803040000020000",
        "0804040000020000",
        "0805040000000000",
        "0806040000000000",
        "0807040000000000",
    ]
    writer = client.services[0].characteristics[0]
    assert all(
        call.args[0] is writer and call.kwargs["response"] is response
        for call in client.write_gatt_char.await_args_list
    )
    assert controller.protocol_diagnostics == {
        "app_reported_light_bit": True,
        "routine_gate_flag": True,
        "music_massage_flag": True,
        "raw_counter_magnitudes": (1, 32768, 4660),
    }
    with pytest.raises(ServiceValidationError) as raised:
        await controller.toggle_light()
    assert raised.value.translation_key == "tsi_rfp_status_required"
    with pytest.raises(ServiceValidationError) as raised:
        await controller.refresh_status()
    assert raised.value.translation_key == "tsi_rfp_refresh_unavailable"
    assert len(_writes(client)) == 7
    assert not controller.supports_lights
    assert not controller.supports_motor_control
    assert not controller.motor_control_specs
    assert not controller.supports_stop_all
    assert not controller.supports_single_address_pairing


async def test_wrong_sender_times_out_and_a_late_reply_cannot_rearm(monkeypatch):
    monkeypatch.setattr(app, "STATUS_REPLY_SECONDS", 0.01)
    client = _client()
    controller = runtime.TsiRfpController(_coordinator(client))
    raw_notify = Mock()
    controller.set_raw_notify_callback(raw_notify)
    await controller.start_notify()
    wrong = SimpleNamespace(**vars(client.services[0].characteristics[1]))
    client.write_gatt_char.side_effect = lambda *a, **kw: _notify(client, sender=wrong)
    with pytest.raises(TimeoutError):
        await controller.refresh_status()
    raw_notify.assert_not_called()
    _notify(client, LIGHT_ON)
    unrecognized = bytearray(b"unrecognized")
    _notify(client, unrecognized)
    assert [record.args for record in raw_notify.call_args_list] == [
        (app.NOTIFY, bytes(LIGHT_ON)),
        (app.NOTIFY, bytes(unrecognized)),
    ]
    with pytest.raises(ServiceValidationError) as raised:
        await controller.toggle_light()
    assert raised.value.translation_key == "tsi_rfp_status_required"
    with pytest.raises(ServiceValidationError) as raised:
        await controller.refresh_status()
    assert raised.value.translation_key == "tsi_rfp_refresh_unavailable"
    await controller.stop_notify()
    await controller.start_notify()
    with pytest.raises(ServiceValidationError) as raised:
        await controller.refresh_status()
    assert raised.value.translation_key == "tsi_rfp_refresh_unavailable"
    assert _writes(client) == ["0801040000000000"]
    assert controller.protocol_diagnostics == {"app_reported_light_bit": None}


async def test_expired_status_cannot_admit_a_toggle(monkeypatch):
    monkeypatch.setattr(app, "STATUS_FRESH_SECONDS", 0)
    client = _client()
    controller = runtime.TsiRfpController(_coordinator(client))
    await controller.start_notify()
    _reply_to_status(client)
    await controller.refresh_status()
    with pytest.raises(ServiceValidationError) as raised:
        await controller.toggle_light()
    assert raised.value.translation_key == "tsi_rfp_status_required"
    assert _writes(client) == ["0801040000000000"]
    assert controller.protocol_diagnostics == {"app_reported_light_bit": None}


@pytest.mark.parametrize("after", [2, 3, 4, 5])
async def test_cancel_fences_later_burst_writes_without_stop(after, monkeypatch):
    monkeypatch.setattr(app, "BURST_INTERVAL_MS", 0)
    client = _client()
    coordinator = _coordinator(client)
    controller = runtime.TsiRfpController(coordinator)
    await controller.start_notify()
    _reply_to_status(client)
    await controller.refresh_status()

    async def cancel_midway(_char, data, *, response):
        if data[1] == after:
            coordinator.cancel_command.set()

    client.write_gatt_char.side_effect = cancel_midway
    await controller.toggle_light()
    assert len(_writes(client)) == after
    with pytest.raises(ServiceValidationError) as raised:
        await controller.stop_all()
    assert raised.value.translation_key == "tsi_rfp_unsupported"
    with pytest.raises(ServiceValidationError) as raised:
        await controller.move_head_up()
    assert raised.value.translation_key == "tsi_rfp_unsupported"
    with pytest.raises(ServiceValidationError) as raised:
        await controller.write_command(codec.frame(1, 0, codec.STATUS))
    assert raised.value.translation_key == "tsi_rfp_unsupported"
    assert len(_writes(client)) == after


@pytest.mark.parametrize("failure", ["replace", "timeout"])
async def test_burst_never_replays_and_reconnect_retains_csn(failure, monkeypatch):
    monkeypatch.setattr(app, "BURST_INTERVAL_MS", 0)
    client = _client()
    coordinator = _coordinator(client)
    controller = runtime.TsiRfpController(coordinator)
    await controller.start_notify()
    _reply_to_status(client)
    await controller.refresh_status()
    replacement = _client()

    async def fail(_char, _data, *, response):
        if failure == "timeout":
            raise TimeoutError
        coordinator.connection_generation += 1
        coordinator.client = replacement

    client.write_gatt_char.side_effect = fail
    with pytest.raises((TimeoutError, ConnectionError)):
        await controller.toggle_light()
    assert _writes(client) == ["0801040000000000", "0802040000020000"]
    replacement.write_gatt_char.assert_not_awaited()
    controller.on_disconnect()
    coordinator.connection_generation += 1
    coordinator.client = replacement
    reconnected = runtime.TsiRfpController(coordinator)
    await reconnected.start_notify()
    _notify(client, LIGHT_ON)
    with pytest.raises(ServiceValidationError) as raised:
        await reconnected.toggle_light()
    assert raised.value.translation_key == "tsi_rfp_status_required"
    _reply_to_status(replacement)
    await reconnected.refresh_status()
    assert _writes(replacement) == ["0803040000000000"]


async def test_bluez_in_progress_is_not_retried():
    client = _client(("write-without-response",))
    writer = client.services[0].characteristics[0]
    writer.obj = ("/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF/service0001/char0002",)
    bus = SimpleNamespace(
        call=AsyncMock(
            return_value=SimpleNamespace(
                error_name=defs.BLUEZ_ERROR_IN_PROGRESS, message_type=MessageType.ERROR, body=[]
            )
        )
    )
    client._backend = Mock(spec=BleakClientBlueZDBus, _bus=bus)
    controller = runtime.TsiRfpController(_coordinator(client))
    await controller.start_notify()
    with pytest.raises(BleakError):
        await controller.refresh_status()
    bus.call.assert_awaited_once()
    assert bus.call.await_args.args[0].body[0] == bytes.fromhex("0801040000000000")
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(("name", "massage"), [("GOOD_BOX", False), ("BEST_BOX", True)])
@pytest.mark.parametrize(("packet", "music"), [(LIGHT_ON, True), (LIGHT_OFF, False)])
async def test_music_massage_shows_the_reported_flag_on_massage_layouts(name, massage, packet, music):
    client = _client()
    coordinator = _coordinator(client)
    controller = runtime.TsiRfpController(coordinator, layout=app.LAYOUTS[name])
    assert [spec.key for spec in controller.controller_state_binary_sensor_specs] == (
        ["tsi_rfp_music_massage"] if massage else []
    )
    await controller.start_notify()
    _reply_to_status(client, packet)
    await controller.refresh_status()
    shown: dict[str, object] = {}
    for call in coordinator.handle_controller_state_updates.call_args_list:
        shown.update(published(*call.args))
    assert shown.get("tsi_rfp_music_massage") == (music if massage else None)
    controller.on_disconnect()
    if (last := coordinator.handle_controller_state_updates.call_args) is not None:
        shown.update(published(*last.args))
    assert shown.get("tsi_rfp_music_massage") is None
