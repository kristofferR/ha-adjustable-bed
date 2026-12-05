"""Audited Minamoto P2 alarm frames and same-link service admission."""

import asyncio
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from zoneinfo import ZoneInfo

import pytest
from bleak.backends.bluezdbus import manager as bluez
from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
from bleak.exc import BleakError
from dbus_fast import MessageType
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import bluetooth_freshness, const
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds import minamoto
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import minamoto as app
from custom_components.adjustable_bed.services import async_register_services
from tests.alarm_helpers import call_set_alarm
from tests.test_langjue import register_bed_device
from tests.test_minamoto import make_controller
from tests.test_simmons import FFE0, FFE5, NUS, _service

SLOTS = {
    record["slot"]: record for record in json.loads(
        (Path(__file__).parent / "fixtures/minamoto/alarm-vectors.json").read_text()
    )["slots"]
}
QUERIES = [record["query"] for record in SLOTS.values()]
ADDRESS = "AA:BB:CC:DD:EE:FF"
STOP = app.control_frame("p2", "stop").hex()


def _request(slot=1, *, enabled=True):
    row = SLOTS[slot]
    time = datetime.fromisoformat(f"2026-12-03T{row['time']}")
    return AlarmRequest(
        slot=slot, enabled=enabled, hour=time.hour, minute=time.minute,
        weekdays=(0,) if slot == 1 else (5,), wake_action=row["wake_action"],
        confirm_custom_position=True, reference_time=time,
    )


@pytest.fixture(autouse=True)
def fast_queries(monkeypatch):
    monkeypatch.setattr(app, "QUERY_GAP", 0)
    monkeypatch.setattr(app, "ALARM_REQUERY_DELAY", 0)
    monkeypatch.setattr(minamoto, "ALARM_REPLY_TIMEOUT", 0.02)


class Receiver:
    """Replay explicit slot notifications from the active mock subscription."""

    def __init__(self, coordinator, controller):
        self.coordinator = coordinator
        self.controller = controller
        self.client = coordinator.client
        self.sender, self.callback = self.client.start_notify.await_args.args
        self.replies = {row["query"]: row["inactive_reply"] for row in SLOTS.values()}
        self.client.write_gatt_char.side_effect = self.answer_queries

    def notify(self, frame, *, sender=None):
        self.callback(self.sender if sender is None else sender, bytearray.fromhex(frame))

    def answer_queries(self, _char, frame, *, response):
        assert response is False
        if reply := self.replies.get(frame.hex()):
            self.notify(reply)

    def apply_mutations(self, char, frame, *, response):
        self.answer_queries(char, frame, response=response)
        for row in SLOTS.values():
            if frame.hex() == row["set"]:
                self.replies[row["query"]] = row["active_reply"]
            elif frame.hex() == row["disable"]:
                self.replies[row["query"]] = row["inactive_reply"]

    @property
    def writes(self):
        return [call.args[1].hex() for call in self.client.write_gatt_char.await_args_list]


@pytest.fixture
def bluez_names(monkeypatch):
    names = {}
    manager = Mock(get_device_name=Mock(side_effect=names.__getitem__))
    monkeypatch.setattr(bluez, "get_global_bluez_manager", AsyncMock(return_value=manager))
    return names


def _bluez_receiver(client, names, address, name, *, alias="SmartBed 40"):
    path = "/org/bluez/hci0/dev_" + address.replace(":", "_")
    client.address = address
    by_path = {}
    for service in client.services:
        for characteristic in service.characteristics:
            char_path = f"{path}/char{len(by_path):04x}"
            characteristic.obj = (char_path,)
            by_path[char_path] = characteristic

    async def write(message):
        await client.write_gatt_char(
            by_path[message.path], bytes(message.body[0]),
            response=message.body[1]["type"].value == "request",
        )
        return SimpleNamespace(message_type=MessageType.METHOD_RETURN, error_name=None, body=[])

    client._backend = Mock(spec=BleakClientBlueZDBus, _bus=SimpleNamespace(call=write))
    client._backend._device_path = path
    client._backend._device_info = {"Alias": alias, "Name": name, "Address": address}
    names[path] = name


@pytest.fixture
def connected_receiver(bluez_names):
    async def connect(*, route="p2", name="sMaRtBeD143", services=None):
        coordinator = make_controller(services=services)._coordinator
        coordinator.hass.async_add_import_executor_job = AsyncMock(return_value=minamoto)
        coordinator.connection_generation = 1
        _bluez_receiver(coordinator.client, bluez_names, coordinator.address, name)
        for service_handle, service in enumerate(coordinator.client.services):
            for characteristic in service.characteristics:
                characteristic.service_handle = service_handle
        controller = await create_controller(
            coordinator, "minamoto", route, coordinator.client, device_name="SmartBed alias",
        )
        assert isinstance(controller, minamoto.MinamotoController)
        await controller.async_discover_capabilities()
        await controller.start_notify()
        return Receiver(coordinator, controller)

    return connect


@pytest.fixture
async def registered_receivers(hass, bluez_names):
    receivers = []
    await async_register_services(hass)

    async def register(*, address=ADDRESS, name="SmartBed 40", alias="SmartBed 40"):
        entry = MockConfigEntry(
            domain=const.DOMAIN,
            data={
                CONF_ADDRESS: address,
                const.CONF_BED_TYPE: const.BED_TYPE_MINAMOTO,
                const.CONF_PROTOCOL_VARIANT: "p2",
                const.CONF_DISABLE_ANGLE_SENSING: True,
            },
        )
        entry.add_to_hass(hass)
        coordinator = AdjustableBedCoordinator(hass, entry)
        client = make_controller().client
        _bluez_receiver(client, bluez_names, address, name, alias=alias)
        async def disconnect():
            client.is_connected = False

        client.disconnect = AsyncMock(side_effect=disconnect)
        for characteristic in client.services[0].characteristics:
            characteristic.service_handle = 1
        coordinator._client = client
        controller = await create_controller(
            coordinator, const.BED_TYPE_MINAMOTO, "p2", client, device_name=alias
        )
        assert isinstance(controller, minamoto.MinamotoController)
        coordinator._controller = controller
        await controller.async_discover_capabilities()
        await controller.start_notify()
        receiver = Receiver(coordinator, controller)
        receiver.client.write_gatt_char.side_effect = receiver.apply_mutations
        receivers.append(receiver)
        return receiver, register_bed_device(hass, coordinator, address)

    yield register
    for receiver in receivers:
        await receiver.coordinator.async_shutdown()


def _action_fields(device_id):
    row = SLOTS[1]
    return {
        "device_id": device_id,
        "enabled": True,
        "slot": 1,
        "time": row["time"],
        "weekdays": row["weekdays"],
        "wake_action": row["wake_action"],
        "confirm_custom_position": True,
    }


async def test_bluez_alias_cannot_override_wrong_receiver_name(hass, registered_receivers):
    receiver, device_id = await registered_receivers(name="OKIN 40")
    receiver.client._backend._device_info["Name"] = "SmartBed cached name"
    with pytest.raises(ServiceValidationError) as raised:
        await hass.services.async_call(const.DOMAIN, "set_alarm", _action_fields(device_id), blocking=True)
    assert raised.value.translation_key == "minamoto_alarm_receiver"
    assert receiver.writes == []


async def test_live_bluez_receiver_name_qualifies_despite_a_different_alias(
    hass, registered_receivers,
):
    receiver, device_id = await registered_receivers(alias="Bedroom")
    await hass.services.async_call(const.DOMAIN, "set_alarm", _action_fields(device_id), blocking=True)
    assert receiver.writes == [*QUERIES, SLOTS[1]["set"], *QUERIES]


@pytest.mark.parametrize(
    ("source", "name", "ad_type", "age", "allowed"),
    (
        ("proxy", b"SmartBed 40", 0x09, 0, True),
        ("proxy", b"OKIN 40", 0x09, 0, False),
        ("proxy", b"SmartBed 40", 0x08, 0, False),
        ("proxy", b"SmartBed 40", 0x09, 91, False),
        ("other", b"SmartBed 40", 0x09, 0, False),
    ),
)
async def test_proxy_name_must_come_from_the_connected_scanner(
    connected_receiver, monkeypatch, source, name, ad_type, age, allowed,
):
    receiver = await connected_receiver()
    receiver.client._backend = None
    receiver.client._connected_scanner = SimpleNamespace(source="proxy")
    raw = bytes((len(name) + 1, ad_type)) + name
    device = SimpleNamespace(address=ADDRESS, name="SmartBed alias")
    snapshot = SimpleNamespace(
        discovered_device_advertisement_datas={ADDRESS: (device, SimpleNamespace(rssi=-55))},
        discovered_device_raw={ADDRESS: raw},
        discovered_device_timestamps={ADDRESS: bluetooth_freshness.advertisement_time_marker() - age},
    )
    scanner = SimpleNamespace(
        connectable=True, source=source, serialize_discovered_devices=lambda: snapshot,
    )
    lookup = Mock(return_value=scanner)
    monkeypatch.setattr(bluetooth_freshness.bluetooth, "async_scanner_by_source", lookup)
    receiver.client.write_gatt_char.side_effect = receiver.apply_mutations
    if allowed:
        await receiver.controller.configure_alarm(_request())
        assert receiver.writes == [*QUERIES, SLOTS[1]["set"], *QUERIES]
    else:
        with pytest.raises(ServiceValidationError) as raised:
            await receiver.controller.configure_alarm(_request())
        assert raised.value.translation_key == "minamoto_alarm_receiver"
        assert receiver.writes == []
    lookup.assert_called_once_with(receiver.coordinator.hass, "proxy")


async def test_delayed_refresh_reply_cannot_clear_a_sibling_conflict(connected_receiver):
    receiver = await connected_receiver()
    del receiver.replies[QUERIES[1]]
    await receiver.controller.refresh_alarms()
    assert receiver.writes == QUERIES

    def write(char, frame, *, response):
        if frame.hex() == QUERIES[1]:
            receiver.notify(SLOTS[2]["inactive_reply"])
        receiver.apply_mutations(char, frame, response=response)

    receiver.client.write_gatt_char.side_effect = write
    with pytest.raises(HomeAssistantError) as raised:
        await receiver.controller.configure_alarm(_request())
    assert raised.value.translation_key == "minamoto_alarm_reconnect"
    assert receiver.writes == QUERIES

    receiver.notify(SLOTS[2]["inactive_reply"])
    receiver.replies[QUERIES[1]] = "a50d0eff8406080aff01"
    receiver.client.write_gatt_char.side_effect = receiver.apply_mutations
    with pytest.raises(ServiceValidationError) as raised:
        await receiver.controller.configure_alarm(_request())
    assert raised.value.translation_key == "minamoto_alarm_duplicate"
    assert receiver.writes == QUERIES * 2


@pytest.mark.parametrize("interruption", ("overlapping_refresh", "resubscribe"))
async def test_ambiguous_refresh_reply_stays_fenced_on_the_same_link(
    connected_receiver, interruption,
):
    receiver = await connected_receiver()
    del receiver.replies[QUERIES[1]]
    await receiver.controller.refresh_alarms()
    if interruption == "overlapping_refresh":
        await receiver.controller.refresh_alarms()
        receiver.notify(SLOTS[2]["inactive_reply"])
    else:
        await receiver.controller.stop_notify()
        await receiver.controller.start_notify()
        receiver.sender, receiver.callback = receiver.client.start_notify.await_args.args
    receiver.notify(SLOTS[2]["inactive_reply"])
    reads = QUERIES * (2 if interruption == "overlapping_refresh" else 1)

    with pytest.raises(HomeAssistantError) as raised:
        await receiver.controller.configure_alarm(_request())
    assert raised.value.translation_key == "minamoto_alarm_reconnect"
    assert receiver.writes == reads

    row = SLOTS[1]
    receiver.replies[QUERIES[0]] = row["active_reply"]
    receiver.client.write_gatt_char.side_effect = receiver.apply_mutations
    await receiver.controller.configure_alarm(_request(enabled=False))
    assert receiver.writes == [*reads, QUERIES[0], row["disable"], QUERIES[0]]


async def test_unanswered_postwrite_query_cannot_qualify_the_next_change(connected_receiver):
    receiver = await connected_receiver()
    row = SLOTS[1]

    def write(char, frame, *, response):
        receiver.apply_mutations(char, frame, response=response)
        if frame.hex() == row["set"]:
            del receiver.replies[QUERIES[1]]

    receiver.client.write_gatt_char.side_effect = write
    await receiver.controller.configure_alarm(_request())
    with pytest.raises(HomeAssistantError) as raised:
        await receiver.controller.configure_alarm(_request(slot=2))
    assert raised.value.translation_key == "minamoto_alarm_reconnect"
    assert receiver.writes == [*QUERIES, row["set"], *QUERIES]


@pytest.mark.parametrize("after_submission", (False, True))
async def test_registered_stop_distinguishes_alarm_submission(
    hass, registered_receivers, monkeypatch, after_submission,
):
    receiver, device_id = await registered_receivers()
    row = SLOTS[1]
    if after_submission:
        monkeypatch.setattr(app, "ALARM_REQUERY_DELAY", 60)
    else:
        monkeypatch.setattr(minamoto, "ALARM_REPLY_TIMEOUT", 5)
        del receiver.replies[QUERIES[1]]
    reached = asyncio.Event()

    def write(char, frame, *, response):
        receiver.apply_mutations(char, frame, response=response)
        if frame.hex() == (row["set"] if after_submission else QUERIES[1]):
            reached.set()

    receiver.client.write_gatt_char.side_effect = write
    call = asyncio.create_task(
        hass.services.async_call(const.DOMAIN, "set_alarm", _action_fields(device_id), blocking=True)
    )
    try:
        await asyncio.wait_for(reached.wait(), 2)
        await hass.services.async_call(const.DOMAIN, "stop_all", {"device_id": device_id}, blocking=True)
        if after_submission:
            with pytest.raises(HomeAssistantError) as raised:
                await call
            assert raised.value.translation_key == "minamoto_alarm_unconfirmed"
        else:
            await call
        assert receiver.writes == [*QUERIES, *([row["set"]] if after_submission else []), STOP, STOP]
    finally:
        if not call.done():
            call.cancel()
            await asyncio.gather(call, return_exceptions=True)


@pytest.mark.parametrize("stop_during_write", (False, True))
async def test_native_bluez_alarm_mutation_never_retries_in_progress(
    hass, registered_receivers, stop_during_write,
):
    receiver, device_id = await registered_receivers()
    row = SLOTS[1]
    characteristic = receiver.controller._require_link().write
    characteristic.obj = (receiver.client._backend._device_path + "/char0001",)
    backend = receiver.client._backend
    backend.is_connected = True
    reached = asyncio.Event()
    writes = []

    async def call(message):
        assert message.member == "WriteValue"
        assert message.path == characteristic.obj[0]
        assert message.body[1]["type"].value == "command"
        frame = bytes(message.body[0])
        writes.append(frame.hex())
        if frame.hex() == row["set"] and not reached.is_set():
            reached.set()
            if stop_during_write:
                await asyncio.wait_for(receiver.coordinator.cancel_command.wait(), 2)
            return SimpleNamespace(
                message_type=MessageType.ERROR,
                error_name="org.bluez.Error.InProgress",
                body=["Another write is pending"],
            )
        receiver.apply_mutations(characteristic, frame, response=False)
        return SimpleNamespace(
            message_type=MessageType.METHOD_RETURN, error_name=None, body=[],
        )

    async def bleak_write(char, data, *, response):
        await BleakClientBlueZDBus.write_gatt_char(backend, char, data, response)

    backend._bus = SimpleNamespace(call=call)
    receiver.client.write_gatt_char.side_effect = bleak_write
    alarm = asyncio.create_task(
        hass.services.async_call(const.DOMAIN, "set_alarm", _action_fields(device_id), blocking=True)
    )
    try:
        await asyncio.wait_for(reached.wait(), 2)
        if stop_during_write:
            await hass.services.async_call(
                const.DOMAIN, "stop_all", {"device_id": device_id}, blocking=True,
            )
        with pytest.raises(HomeAssistantError) as raised:
            await alarm
        assert raised.value.translation_key == "minamoto_alarm_unconfirmed"
        release = [STOP, STOP] if stop_during_write else []
        assert writes == [*QUERIES, row["set"], *release]
        assert receiver.replies[QUERIES[0]] == row["inactive_reply"]
    finally:
        if not alarm.done():
            alarm.cancel()
        await asyncio.gather(alarm, return_exceptions=True)


@pytest.mark.parametrize("reverse", (False, True))
async def test_registered_alarm_rejects_mixed_receivers_before_any_write(
    hass, registered_receivers, reverse,
):
    first, first_id = await registered_receivers()
    second, second_id = await registered_receivers(
        address="AA:BB:CC:DD:EE:01", name="OKIN 40", alias="OKIN 40",
    )
    ids = [second_id, first_id] if reverse else [first_id, second_id]
    with pytest.raises(ServiceValidationError) as raised:
        await hass.services.async_call(const.DOMAIN, "set_alarm", _action_fields(ids), blocking=True)
    assert first.writes == second.writes == []
    assert raised.value.translation_key == "single_command_target_required"


@pytest.mark.parametrize("slot", (1, 2))
@pytest.mark.parametrize("updating", (False, True))
async def test_recurring_alarm_submits_one_slot_and_checks_queried_readback(connected_receiver, slot, updating):
    services = [_service(*FFE5), _service(*FFE0)] if slot == 2 else [_service(*NUS)]
    receiver = await connected_receiver(services=services)
    row = SLOTS[slot]
    other = SLOTS[3 - slot]
    receiver.replies[other["query"]] = other["active_reply"]
    if updating:
        previous = bytearray.fromhex(row["active_reply"])
        previous[4] = 0xFF
        receiver.replies[row["query"]] = previous.hex()

    receiver.client.write_gatt_char.side_effect = receiver.apply_mutations
    await receiver.controller.configure_alarm(_request(slot))

    assert receiver.writes == [*QUERIES, row["set"], *QUERIES]
    reports = {
        report["slot"]: report for report in receiver.controller.protocol_diagnostics["alarm_reports"]
    }
    assert reports[3 - slot]["enabled"] is True
    assert reports[slot]["mode"] == (5 if slot == 1 else 6)


@pytest.mark.parametrize("slot", (1, 2))
@pytest.mark.parametrize("already_disabled", (False, True))
async def test_disable_only_requires_the_selected_slot(connected_receiver, slot, already_disabled):
    receiver = await connected_receiver()
    row = SLOTS[slot]
    receiver.replies = {row["query"]: row["inactive_reply" if already_disabled else "active_reply"]}

    receiver.client.write_gatt_char.side_effect = receiver.apply_mutations
    await receiver.controller.configure_alarm(_request(slot, enabled=False))

    assert receiver.writes == [
        *QUERIES,
        *([] if already_disabled else [row["disable"], row["query"]]),
    ]
    [report] = receiver.controller.protocol_diagnostics["alarm_reports"]
    assert report["slot"] == slot
    assert report["enabled"] is False


@pytest.mark.parametrize(
    ("sibling", "error"),
    (
        ("a50d0eff8406080aff01", "minamoto_alarm_duplicate"),  # same time, different days and position
        ("a50d0eff8405080bff01", "minamoto_alarm_duplicate"),  # same raw position, different time
        ("a50d0eff8400080bff01", "minamoto_alarm_sibling_mode"),  # raw 0 cannot establish a canonical mode
        ("a50d0eff8406080aff02", "minamoto_alarm_duplicate"),  # a positive enable flag is active
        ("a50d0eff8205080aff00", None),  # inactive sibling with both fields equal
    ),
)
async def test_active_sibling_gates_the_write_independent_of_days(connected_receiver, sibling, error):
    receiver = await connected_receiver()
    receiver.replies[QUERIES[1]] = sibling

    receiver.client.write_gatt_char.side_effect = receiver.apply_mutations
    if error:
        with pytest.raises(HomeAssistantError) as raised:
            await receiver.controller.configure_alarm(_request())
        assert raised.value.translation_key == error
        assert receiver.writes == QUERIES
    else:
        await receiver.controller.configure_alarm(_request())
        assert receiver.writes == [*QUERIES, SLOTS[1]["set"], *QUERIES]


@pytest.mark.parametrize("name", (None, "OKIN 40", " SmartBed 40"))
async def test_no_backend_setup_name_or_heuristic_can_authorize_alarm_writes(connected_receiver, name):
    receiver = await connected_receiver(name=name)
    receiver.coordinator.ble_device_name = "SmartBed"
    receiver.coordinator.observed_ble_device_name = "SmartBed"
    with pytest.raises(ServiceValidationError) as raised:
        await receiver.controller.configure_alarm(_request())
    assert raised.value.translation_key == "minamoto_alarm_receiver"
    assert receiver.writes == []


@pytest.mark.parametrize(
    "services",
    (
        (NUS, FFE5, FFE0),  # two complete paths
        (NUS, FFE0),  # last-match roles from different paths
        (NUS, NUS[:2]),  # duplicate write candidate
        (NUS[:2], (NUS[0], NUS[2])),  # same UUID, different NUS service instances
    ),
)
async def test_ambiguous_roles_remain_available_for_refresh_only(connected_receiver, services):
    receiver = await connected_receiver(services=[_service(*service) for service in services])
    with pytest.raises(ServiceValidationError) as raised:
        await receiver.controller.configure_alarm(_request())
    assert raised.value.translation_key == "minamoto_alarm_gatt"
    assert receiver.writes == []
    await receiver.controller.refresh_alarms()
    assert receiver.writes == QUERIES


@pytest.mark.parametrize(
    "reply",
    (
        None, "a50d0eff00000000ff", "a50d00ff00000000ff00", "a50d0eff82051a00ff01",
        "a50d0eff8205083cff01", "a50d0eff00000000ff02", "ed8003080a82111505c113",
    ),
)
async def test_missing_or_invalid_sibling_does_not_use_old_diagnostic_state(connected_receiver, reply):
    receiver = await connected_receiver()
    receiver.notify(SLOTS[2]["inactive_reply"])
    receiver.replies[QUERIES[1]] = reply
    with pytest.raises(HomeAssistantError) as raised:
        await receiver.controller.configure_alarm(_request())
    assert raised.value.translation_key == "minamoto_alarm_no_reply"
    assert receiver.writes == QUERIES


@pytest.mark.parametrize("source", ("other_slot_query", "other_characteristic"))
async def test_reply_must_follow_its_slot_query_on_the_subscribed_characteristic(connected_receiver, source):
    receiver = await connected_receiver()
    del receiver.replies[QUERIES[1]]

    def write(char, frame, *, response):
        receiver.answer_queries(char, frame, response=response)
        if source == "other_slot_query" and frame.hex() == QUERIES[0]:
            receiver.notify(SLOTS[2]["inactive_reply"])
        if source == "other_characteristic" and frame.hex() == QUERIES[1]:
            receiver.notify(SLOTS[2]["inactive_reply"], sender=char)

    receiver.client.write_gatt_char.side_effect = write
    with pytest.raises(HomeAssistantError) as raised:
        await receiver.controller.configure_alarm(_request())
    assert raised.value.translation_key == "minamoto_alarm_no_reply"
    assert receiver.writes == QUERIES


@pytest.mark.parametrize(
    "failure", ("missing", "mismatch", "wrong_schedule", "stale_at_mutation", "bleak", "timeout")
)
async def test_uncertain_write_is_never_retried(connected_receiver, failure):
    receiver = await connected_receiver()
    row = SLOTS[1]

    def write(char, frame, *, response):
        receiver.answer_queries(char, frame, response=response)
        if frame.hex() != row["set"]:
            return
        if failure == "bleak":
            raise BleakError("Write status lost")
        if failure == "timeout":
            raise TimeoutError
        if failure == "wrong_schedule":
            receiver.replies[QUERIES[0]] = "a50c0eff8405080aff01"
        elif failure != "mismatch":
            del receiver.replies[QUERIES[0]]
        if failure == "stale_at_mutation":
            receiver.notify(row["active_reply"])

    receiver.client.write_gatt_char.side_effect = write
    with pytest.raises(HomeAssistantError) as raised:
        await receiver.controller.configure_alarm(_request())
    assert raised.value.translation_key == "minamoto_alarm_unconfirmed"
    after = [] if failure in ("bleak", "timeout") else QUERIES
    assert receiver.writes == [*QUERIES, row["set"], *after]


@pytest.mark.parametrize("changed", ("client", "generation", "bluez_path"))
@pytest.mark.parametrize("after_mutation", (False, True))
async def test_transaction_is_fenced_by_link_and_connection_generation(
    connected_receiver, changed, after_mutation,
):
    receiver = await connected_receiver()
    replacement = make_controller().client
    row = SLOTS[1]
    trigger = row["set"] if after_mutation else QUERIES[1]

    def write(char, frame, *, response):
        receiver.answer_queries(char, frame, response=response)
        if frame.hex() == trigger:
            if changed == "client":
                receiver.coordinator.client = replacement
            elif changed == "generation":
                receiver.coordinator.connection_generation += 1
            else:
                receiver.client._backend._device_path = "/org/bluez/hci1/dev_11_22_33_44_55_66"
            receiver.notify(row["active_reply"])

    receiver.client.write_gatt_char.side_effect = write
    with pytest.raises(HomeAssistantError if after_mutation else BedNotConnectedError) as raised:
        await receiver.controller.configure_alarm(_request())
    if after_mutation:
        assert raised.value.translation_key == "minamoto_alarm_unconfirmed"
    assert receiver.writes == [*QUERIES, *([row["set"]] if after_mutation else [])]
    replacement.write_gatt_char.assert_not_awaited()


async def test_refresh_cannot_interleave_with_the_alarm_transaction(connected_receiver):
    receiver = await connected_receiver()
    row = SLOTS[1]
    mutation = asyncio.Event()
    release = asyncio.Event()

    async def write(char, frame, *, response):
        receiver.answer_queries(char, frame, response=response)
        if frame.hex() == row["set"]:
            mutation.set()
            await release.wait()
            receiver.replies[QUERIES[0]] = row["active_reply"]

    receiver.client.write_gatt_char.side_effect = write
    async with asyncio.TaskGroup() as group:
        group.create_task(receiver.controller.configure_alarm(_request()))
        async with asyncio.timeout(1):
            await mutation.wait()
        group.create_task(receiver.controller.refresh_alarms())
        await asyncio.sleep(0)
        assert receiver.writes == [*QUERIES, row["set"]]
        release.set()
    assert receiver.writes == [*QUERIES, row["set"], *QUERIES, *QUERIES]


@pytest.mark.parametrize(
    ("route", "missing", "error"),
    (
        ("p2", "slot", "alarm_slot_required"),
        ("p2", "time", "alarm_time_required"),
        ("p2", "wake_action", "alarm_wake_action_required"),
        ("p2", "confirm_custom_position", "alarm_confirmation_required"),
        ("p2", None, None),
    ),
)
async def test_set_alarm_shared_action_requires_explicit_slot_time_and_wake_action(connected_receiver, hass, route, missing, error):
    receiver = await connected_receiver(route=route)
    row = SLOTS[2]
    data = {
        "enabled": True, "slot": 2, "time": row["time"], "weekdays": row["weekdays"],
        "wake_action": row["wake_action"], "confirm_custom_position": True,
    }
    if missing:
        del data[missing]
    if error:
        with pytest.raises(ServiceValidationError) as raised:
            await call_set_alarm(hass, receiver.controller, data, bed_type="minamoto")
        assert raised.value.translation_key == error
        receiver.client.write_gatt_char.assert_not_awaited()
    else:
        receiver.client.write_gatt_char.side_effect = receiver.apply_mutations
        await call_set_alarm(hass, receiver.controller, data, bed_type="minamoto")
        assert receiver.writes == [*QUERIES, row["set"], *QUERIES]


async def test_set_alarm_shared_action_disables_with_slot_alone(connected_receiver, hass):
    receiver = await connected_receiver()
    row = SLOTS[2]
    receiver.replies[row["query"]] = row["active_reply"]
    receiver.client.write_gatt_char.side_effect = receiver.apply_mutations
    await call_set_alarm(hass, receiver.controller, {"enabled": False, "slot": 2}, bed_type="minamoto")
    assert receiver.writes == [*QUERIES, row["disable"], *QUERIES]


async def test_p1_alarm_queries_both_slots_and_preserves_the_enabled_sibling(connected_receiver):
    receiver = await connected_receiver(route="p1", name="oKiN143")
    query = "e180039b"
    enabled = "ed8003062dbe111505c113000000009f"
    disabled = "ed8003062d00001505c113000000006e"
    reply = bytes.fromhex(disabled)[:11].hex()

    def respond(_char, frame, *, response):
        nonlocal reply
        assert response is True
        if frame.hex() == query:
            receiver.notify(reply)
        elif frame.hex() in (enabled, disabled):
            reply = frame[:11].hex()

    receiver.client.write_gatt_char.side_effect = respond
    await receiver.controller.configure_alarm(AlarmRequest(
        enabled=True, slot=1, hour=6, minute=45, weekdays=(0, 1, 2, 3, 4),
        wake_action="memory_1", confirm_custom_position=True,
        reference_time=datetime(2026, 12, 6),
    ))
    await receiver.controller.configure_alarm(_request(enabled=False))

    stored = receiver.controller.persisted_app_state
    receiver.controller.restore_persisted_app_state(stored)
    save = next(spec for spec in receiver.controller.controller_button_specs if spec.key == "minamoto_enable_alarm_1")
    assert save.enforce_confirmation
    await save.press_fn(receiver.controller)
    assert receiver.writes == [
        query, enabled, query, query, disabled, query, query, enabled, query,
    ]


@pytest.mark.parametrize(("when", "weekdays"), [
    ("2026-12-06T00:00:00", 1),
    ("2026-12-06T00:00:00.000999", 1),
    ("2026-12-06T00:00:00.001000", 2),
])
def test_one_shot_uses_the_app_local_day_boundary(when, weekdays):
    alarm = AlarmRequest(
        enabled=True, hour=0, minute=0, wake_action="memory_1",
        reference_time=datetime.fromisoformat(when),
    )
    assert app.alarm_target("p1", alarm).weekdays == weekdays
    assert app.p2_alarm_frame(app.alarm_target("p2", alarm)) == bytes((7, 5, weekdays, 5, 0, 0, 0, 1, 1))


@pytest.mark.parametrize(("now", "hour", "minute"), [
    (datetime(2026, 10, 25, 12), 0, 0),
    (datetime(2026, 3, 29, 1), 2, 30),
])
def test_one_shot_advances_to_monday_across_dst(now, hour, minute):
    alarm = AlarmRequest(
        enabled=True, hour=hour, minute=minute, wake_action="memory_1",
        reference_time=now.replace(tzinfo=ZoneInfo("Europe/Oslo")),
    )
    assert app.alarm_target("p1", alarm).weekdays == 0x02
    assert app.alarm_target("p2", alarm).weekdays == 0x02
