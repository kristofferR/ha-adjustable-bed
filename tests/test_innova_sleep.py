"""INNOVA Sleep System: eight bed types over one frame with a running counter."""

import asyncio
import itertools
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds import innova_sleep as module
from custom_components.adjustable_bed.beds.innova_sleep import InnovaSleepController
from custom_components.adjustable_bed.codec import innova_sleep as codec
from custom_components.adjustable_bed.command_scheduler import CommandKind, HoldLease
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.fitting_apps import fitting_app_choices
from custom_components.adjustable_bed.profile_recommendations import recommend_profile
from custom_components.adjustable_bed.profiles import innova_sleep as app
from custom_components.adjustable_bed.runtime_data import entry_runtime
from scripts import wire_inputs, wire_store
from scripts.wire_snapshot import FakeServices
from tests import innova_sleep_vectors as v
from tests.entity_sends import entity_sends, scenario
from tests.form_helpers import complete, form_fields, marker_default, options_of, start_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _PatchGate

BED = const.BED_TYPE_INNOVA_SLEEP
ADDRESS = "AA:BB:CC:DD:EE:FF"
FE60 = codec.SERVICE
FF12 = const.COMFORT_MOTION_SERVICE_UUID


# Frames


@pytest.mark.parametrize(("opcode", "counter", "frame"), v.KEYS)
def test_key_frames(opcode, counter, frame):
    assert codec.key(opcode, counter).hex() == frame


@pytest.mark.parametrize(("fields", "frame"), v.ALARMS)
def test_alarm_frames_read_back_as_they_were_sent(fields, frame):
    assert codec.alarm(*fields).hex() == frame
    assert codec.parse_alarm(bytes.fromhex(frame)) == codec.AlarmState(*fields)


def test_query_clock_and_foreign_frames():
    assert codec.ALARM_QUERY.hex() == v.ALARM_QUERY
    assert codec.ALARM_OFF.hex() == v.ALARM_OFF
    assert codec.clock(datetime(2026, 12, 23, 0, 28, 31)).hex() == v.CLOCK
    assert not codec.parse_alarm(codec.ALARM_OFF).enabled
    for foreign in (v.ALARM_QUERY, v.CLOCK, "a55a01010860", "f1f1010801071ebe3100"):
        assert codec.parse_alarm(bytes.fromhex(foreign)) is None


# Setup and detection


@pytest.fixture
def sighting(mock_bluetooth_service_info):
    def advertise(name, *uuids):
        info = mock_bluetooth_service_info
        info.name = info.device.name = info.advertisement.local_name = name
        info.address = info.device.address = ADDRESS
        info.service_uuids = list(uuids)
        return info

    return advertise


@pytest.mark.parametrize(
    ("name", "uuids", "offered"),
    [
        ("Receiver", [FE60], True),
        ("Receiver", [FF12], False),
        ("Receiver", [], False),
        (ADDRESS, [FE60], False),  # Nothing but a shared service is not a bed.
        ("My scale", [FE60], False),
        ("QRRM123456", [FE60], False),  # A name rule knows this receiver.
    ],
)
def test_only_a_new_bed_on_the_shared_service_is_offered_the_app(sighting, name, uuids, offered):
    info = sighting(name, *uuids)
    found = detect_new_bed(info)
    assert (BED in (found.ambiguous_types or ())) is offered
    assert found.bed_type != BED
    if offered:
        assert found.bed_type == const.BED_TYPE_JIECANG and found.confidence <= 0.5
    configured = detect_bed_type_detailed(info)
    assert BED not in {configured.bed_type, *(configured.ambiguous_types or ())}


def test_reconfigure_offers_the_app_and_leaves_a_chosen_one_alone(hass, sighting):
    info = sighting("Receiver", FE60)
    with patch("homeassistant.components.bluetooth.async_last_service_info", return_value=info):
        assert BED in fitting_app_choices(
            hass, {CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_JIECANG}
        )
    assert recommend_profile({const.CONF_BED_TYPE: BED, const.CONF_PRODUCT_TYPE: "M9I"}, info, {}) is None


def _client(properties=("write", "write-without-response")):
    """A receiver that answers an alarm query with the last alarm it was sent."""
    layout = wire_inputs.layouts()["innova_sleep"]
    client = SimpleNamespace(
        address=ADDRESS, is_connected=True, mtu_size=23, sent=[], notify=None,
        alarm=bytes.fromhex(v.ALARM_OFF),
        services=FakeServices({**layout, "properties": {
            codec.WRITE: list(properties), codec.NOTIFY: ["notify"],
        }}),
        stop_notify=AsyncMock(), read_gatt_char=AsyncMock(return_value=b""),
    )

    async def disconnect():
        client.is_connected = False

    async def start_notify(char, callback, **_):
        assert char.uuid == codec.NOTIFY
        client.notify = lambda data: callback(char, bytearray(data))

    async def write(char, frame, *, response):
        assert char.uuid == codec.WRITE
        assert response is ("write-without-response" not in properties)
        client.sent.append((asyncio.get_running_loop().time(), bytes(frame)))
        if frame[5:7] == b"\x60\x01":
            client.alarm = bytes(frame)
        elif frame.hex() == v.ALARM_QUERY and client.notify:
            client.notify(client.alarm)

    client.disconnect = AsyncMock(side_effect=disconnect)
    client.start_notify = AsyncMock(side_effect=start_notify)
    client.write_gatt_char = AsyncMock(side_effect=write)
    return client


@pytest.mark.parametrize("bed", list(v.MOTORS))
async def test_setup_asks_the_bed_type_and_derives_the_rest(
    hass, enable_custom_integrations, sighting, bed
):
    flow = hass.config_entries.flow
    client = _client()
    with (
        _PatchGate("hci0", -55),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)),
        patch.object(hass.config_entries, "async_setup", return_value=True),
    ):
        result = await flow.async_init(
            const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=sighting("Receiver", FE60)
        )
        assert result["step_id"] == "bluetooth_disambiguate"
        result = await flow.async_configure(result["flow_id"], {"bed_type_choice": BED})
        while result["type"] is not FlowResultType.CREATE_ENTRY:
            if result["type"] is FlowResultType.SHOW_PROGRESS:
                await hass.async_block_till_done()
                result = await flow.async_configure(result["flow_id"])
            else:
                result = await complete(hass, result, {"profile_questions": {const.CONF_PRODUCT_TYPE: bed}})
    data = result["data"]
    assert (data[const.CONF_BED_TYPE], data[const.CONF_PRODUCT_TYPE]) == (BED, bed)
    assert data[const.CONF_MOTOR_COUNT] == len(v.MOTORS[bed]) // 2
    assert data[const.CONF_HAS_MASSAGE] is True
    assert client.sent == []


async def test_a_typed_address_must_choose_the_bed_type(hass):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {"source": SOURCE_USER}
    with patch("homeassistant.components.bluetooth.async_last_service_info", return_value=None):
        form = await start_new_bed(flow, "typed", BED, address=ADDRESS)
    assert form["step_id"] == "profile_questions"
    marker, choices = next(
        item for item in form_fields(form["data_schema"]).items() if item[0] == const.CONF_PRODUCT_TYPE
    )
    assert options_of(choices) == list(v.MOTORS)
    # The app starts on M5W, but its keys would move other parts of another bed.
    assert not isinstance(marker_default(marker), str)


# Every key of every bed type


def _opcode(frame):
    return int.from_bytes(frame[5:7], "big")


@pytest.mark.parametrize("bed", list(v.MOTORS))
def test_the_profile_has_the_keys_of_the_apps_screens(bed):
    profile = app.BED_TYPES[bed]
    assert {key: control.opcode for key, control in profile.controls().items()} == {
        **v.MOTORS[bed], "flat": v.FLAT, "light": v.LIGHT, **v.massage(bed),
        **{f"memory_{slot}": v.RECALL[slot] for slot in v.memories(bed)},
    }
    assert [memory.save for memory in profile.memories] == [v.SAVE[slot] for slot in v.memories(bed)]


@pytest.mark.parametrize("bed", list(v.MOTORS))
def test_every_key_of_a_bed_type_is_an_entity_and_no_other(bed):
    sid = BED if bed == "M5W" else f"{BED}:{bed.lower()}"
    drive = asyncio.run(entity_sends(scenario(sid)))
    sent, counters = {}, []
    for send in drive.sends:
        assert send.char == codec.WRITE
        if send.payload[5] != 0x60:  # Alarm and clock frames have no counter.
            sent.setdefault(send.source, []).append(_opcode(send.payload))
            counters.append(send.payload[7])
    # One counter runs through every key and STOP frame, whichever entity sent it.
    assert counters == [n & 0xFF for n in range(len(counters))]

    expected = {}
    for key, opcode in v.MOTORS[bed].items():
        axis, _, way = key.rpartition("_")
        expected[f"cover:{axis}:{'open' if way == 'up' else 'close'}"] = [opcode] * 10 + [v.STOP] * 4
        expected[f"cover:{axis}:stop"] = [v.STOP] * 4
    expected["button:preset_flat:press"] = [v.FLAT] * 300 + [v.STOP] * 4
    expected["button:toggle_light:press"] = [v.LIGHT] + [v.STOP] * 4
    for slot in v.memories(bed):
        expected[f"button:preset_memory_{slot}:press"] = [v.RECALL[slot]] * 300 + [v.STOP] * 2
        expected[f"button:program_memory_{slot}:press"] = (
            [v.SETTINGS] * 2 + [v.SAVE[slot]] * 33 + [v.STOP] * 2
        )
    for key, opcode in v.massage(bed).items():
        label = "massage_all_off" if key == "massage_off" else key
        expected[f"button:{label}:press"] = [opcode] + [v.STOP] * 2
    assert {source: frames for source, frames in sent.items() if source in expected} == expected
    # The other sources are Stop and the estimated light, which press the same keys.
    known = {opcode for frames in expected.values() for opcode in frames}
    assert {opcode for frames in sent.values() for opcode in frames} == known
    if bed == "M9RB":
        # Keys the app never explains get no control, held or tapped.
        assert not known & v.M9RB_PANEL


# One live bed


async def _entry(hass, mock_establish_connection, client, bed="M5W", address=ADDRESS):
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = client
    entry = MockConfigEntry(domain=const.DOMAIN, unique_id=address, data={
        CONF_ADDRESS: address, CONF_NAME: "Bed", const.CONF_BED_TYPE: BED,
        const.CONF_PRODUCT_TYPE: bed, const.CONF_MOTOR_COUNT: len(v.MOTORS[bed]) // 2,
        const.CONF_HAS_MASSAGE: True, const.CONF_DISABLE_ANGLE_SENSING: True,
        const.CONF_CONNECTION_MODE: "always",
    })
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


@pytest.fixture
async def live(
    request, hass, enable_custom_integrations, mock_coordinator_connected, mock_establish_connection
):
    client = _client()
    entry = await _entry(hass, mock_establish_connection, client, getattr(request, "param", "M5W"))
    yield client
    assert await hass.config_entries.async_unload(entry.entry_id)


def _entity(hass, domain, key):
    entity_id = er.async_get(hass).async_get_entity_id(domain, const.DOMAIN, f"{ADDRESS}_{key}")
    assert entity_id is not None, (domain, key)
    return entity_id


async def _call(hass, client, domain, service, **data):
    client.sent.clear()
    with virtual_clock() as clock:
        start = clock.time()
        await hass.services.async_call(domain, service, data, blocking=True)
    return [(round((at - start) * 1000), frame.hex()) for at, frame in client.sent]


def _device(hass):
    entry = hass.config_entries.async_entries(const.DOMAIN)[0]
    return dr.async_get(hass).async_get_device_by_identifier((const.DOMAIN, ADDRESS), entry.entry_id).id


async def test_connecting_reads_the_alarm_and_sends_no_key(hass, live):
    assert [frame.hex() for _, frame in live.sent] == [v.ALARM_QUERY]


async def test_the_alarm_is_set_with_the_clock_and_read_back(hass, live, monkeypatch):
    now = datetime(2026, 12, 23, 0, 28, 31, tzinfo=module.dt_util.DEFAULT_TIME_ZONE)
    monkeypatch.setattr(module.dt_util, "now", lambda *_: now)
    device = {"device_id": [_device(hass)], "enabled": True}
    alarm = _entity(hass, "sensor", "innova_sleep_alarm_time")
    assert hass.states.get(alarm).state == "unknown"
    weekdays = ["monday", "tuesday", "wednesday", "thursday", "friday"]

    assert await _call(
        hass, live, const.DOMAIN, "set_alarm", **device, time="07:30:00", weekdays=weekdays,
        wake_action="memory_1", massage=True, confirm_custom_position=True,
    ) == [(0, v.CLOCK), (300, v.ALARMS[0][1]), (600, v.ALARM_QUERY)]
    state = hass.states.get(alarm)
    assert state.state == "07:30"
    assert state.attributes["alarm_weekdays"] == tuple(weekdays)
    assert state.attributes["alarm_wake_action"] == "memory_1"
    assert state.attributes["alarm_massage_zones"] == ("head", "feet")

    # Once: only the coming Wednesday, without the weekly bit.
    sent = await _call(
        hass, live, const.DOMAIN, "set_alarm", **device, time="08:00:00",
        wake_action="memory_2", confirm_custom_position=True,
    )
    assert sent[1] == (300, v.ALARMS[1][1])
    state = hass.states.get(alarm)
    assert (state.state, state.attributes["alarm_weekdays"]) == ("08:00", ())

    sent = await _call(
        hass, live, const.DOMAIN, "set_alarm", **device, time="23:59:00", weekdays=["saturday"],
        wake_action="memory_3", massage_zone="feet", confirm_custom_position=True,
    )
    assert sent[1] == (300, v.ALARMS[2][1])
    # A time that has passed today belongs to tomorrow, Thursday.
    sent = await _call(
        hass, live, const.DOMAIN, "set_alarm", **device, time="00:10:00", massage_zone="head",
    )
    assert sent[1] == (300, codec.alarm(0, 10, 0x10, 0x10).hex())

    sent = await _call(
        hass, live, const.DOMAIN, "set_alarm", device_id=[_device(hass)], enabled=False
    )
    assert sent[1] == (300, v.ALARM_OFF)
    assert hass.states.get(alarm).state == "unknown"
    # None of it touched the key counter.
    sent = await _call(hass, live, "button", "press", entity_id=_entity(hass, "button", "toggle_light"))
    assert sent[0][1] == codec.key(v.LIGHT, 0).hex()


@pytest.mark.parametrize("live", ["M7W"], indirect=True)
@pytest.mark.parametrize("asked", [
    {},  # The bed would wake to nothing.
    {"wake_action": "memory_1"},  # It moves to a saved position, so it needs consent.
    {"wake_action": "memory_4", "confirm_custom_position": True},  # Only M5W has four.
])
async def test_an_alarm_the_app_cannot_set_is_refused(hass, live, asked):
    live.sent.clear()
    with pytest.raises(ServiceValidationError):
        await _call(
            hass, live, const.DOMAIN, "set_alarm",
            device_id=[_device(hass)], enabled=True, time="07:00:00", **asked,
        )
    assert live.sent == []


async def test_the_clock_follows_home_assistant(hass, live, monkeypatch):
    now = datetime(2026, 12, 23, 0, 28, 31, tzinfo=module.dt_util.DEFAULT_TIME_ZONE)
    monkeypatch.setattr(module.dt_util, "now", lambda *_: now)
    assert await _call(
        hass, live, const.DOMAIN, "sync_clock", device_id=[_device(hass)]
    ) == [(0, v.CLOCK)]


async def test_a_save_needs_confirmation_everywhere(hass, live):
    device = [_device(hass)]
    button = _entity(hass, "button", "program_memory_2")
    for domain, service, data in (
        (const.DOMAIN, "save_preset", {"device_id": device, "preset": 2}),
        ("button", "press", {"entity_id": button}),
    ):
        with pytest.raises(ServiceValidationError):
            await _call(hass, live, domain, service, **data)
        assert live.sent == []
    sent = await _call(
        hass, live, const.DOMAIN, "save_preset", device_id=device, preset=2, confirmed=True
    )
    opcodes = [0x8000] * 2 + [0x9024] * 33 + [0] * 2
    assert sent == [
        (at, codec.key(opcode, n).hex())
        for n, (at, opcode) in enumerate(
            zip([*range(0, 3500, 100), 3500, 3600], opcodes, strict=True)
        )
    ]


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("sent", [[], [v.CLOCK]], ids=["before the clock", "during the wait"])
async def test_a_stop_on_another_bed_of_the_call_keeps_the_alarm(
    hass, enable_custom_integrations, mock_coordinator_connected, mock_establish_connection,
    monkeypatch, enabled, sent,
):
    now = datetime(2026, 12, 23, 0, 28, 31, tzinfo=module.dt_util.DEFAULT_TIME_ZONE)
    monkeypatch.setattr(module.dt_util, "now", lambda *_: now)
    clients, entries = [_client(), _client()], []
    for client, address in zip(clients, (ADDRESS, "AA:BB:CC:DD:EE:00"), strict=True):
        client.address = address
        entries.append(await _entry(hass, mock_establish_connection, client, address=address))
    first, other = (entry_runtime(hass, entry.entry_id) for entry in entries)
    ids = [
        dr.async_get(hass).async_get_device_by_identifier((const.DOMAIN, address), entry.entry_id).id
        for entry, address in zip(entries, (ADDRESS, "AA:BB:CC:DD:EE:00"), strict=True)
    ]
    for client in clients:
        client.sent.clear()
    write = first.controller._write
    stops = []

    async def stop_other(delay):
        await asyncio.sleep(delay)
        await other.async_stop_command()

    async def watched(link, frame, cancel, **options):
        # The first bed's own cancel event never hears of this Stop.
        if not stops:
            stops.append(asyncio.create_task(stop_other(0.15 if sent else 0)))
            await asyncio.sleep(0 if sent else 0.01)
        return await write(link, frame, cancel, **options)

    asked = {"wake_action": "memory_1", "confirm_custom_position": True} if enabled else {}
    with virtual_clock(), patch.object(first.controller, "_write", watched):
        await hass.services.async_call(const.DOMAIN, "set_alarm", {
            "device_id": ids, "enabled": enabled, "time": "07:30:00", **asked,
        }, blocking=True)
        await asyncio.gather(*stops)
    assert [data.hex() for _, data in clients[0].sent] == sent
    # The stopped bed only gets its Stop.
    assert {_opcode(data) for _, data in clients[1].sent} <= {v.STOP}
    for entry in entries:
        assert await hass.config_entries.async_unload(entry.entry_id)


# Holds and releases


def _coordinator(hass, client, bed="M5W"):
    entry = MockConfigEntry(domain=const.DOMAIN, data={
        CONF_ADDRESS: ADDRESS, CONF_NAME: "Bed", const.CONF_BED_TYPE: BED,
        const.CONF_PRODUCT_TYPE: bed, const.CONF_MOTOR_COUNT: 2,
        const.CONF_HAS_MASSAGE: True, const.CONF_DISABLE_ANGLE_SENSING: True,
    })
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._client = client
    return coordinator


async def _attach(coordinator, client):
    controller = coordinator._controller = await create_controller(coordinator, BED, None, client)
    assert isinstance(controller, InnovaSleepController)
    await controller.async_discover_capabilities()
    await controller.start_notify()
    coordinator._link_ready = True
    return controller


@pytest.fixture
async def bed(hass):
    client = _client()
    coordinator = _coordinator(hass, client)
    await _attach(coordinator, client)
    try:
        yield coordinator, client
    finally:
        coordinator._cancel_disconnect_timer()
        coordinator._cancel_diagnostic_polling()
        await coordinator._command_scheduler.async_shutdown()


def _opcodes(client):
    return [_opcode(frame) for _, frame in client.sent]


@pytest.mark.parametrize(
    ("control", "held", "expected"),
    [
        # TV50, TV51 and TV53.
        ("back_up", 250, [(0, 0x1001), (100, 0x1001), (200, 0x1001), (350, 0), (350, 0), (450, 0), (450, 0)]),
        ("memory_1", 50, [(0, 0x1020), (150, 0), (250, 0)]),
        ("massage_wave", 50, [(0, 0x101C), (150, 0), (250, 0)]),
    ],
)
async def test_a_hold_and_its_release_match_the_app(bed, control, held, expected):
    coordinator, client = bed
    with virtual_clock() as clock:
        start = clock.time()
        await coordinator.controller.hold_control(control, held)
    assert [(round((at - start) * 1000), frame) for at, frame in client.sent] == [
        (at, codec.key(opcode, n)) for n, (at, opcode) in enumerate(expected)
    ]


@pytest.mark.parametrize("control", ["back_up", "memory_1", "flat"])
@pytest.mark.parametrize("end", ["release", "expire", "stop", "cancel", "disconnect"])
async def test_a_hold_always_ends_with_its_stop_frames(bed, control, end):
    coordinator, client = bed
    lease = HoldLease(owner="card", generation=1, action=control, duration_s=0.95)
    with virtual_clock():
        coordinator.claim_hold_lease(lease)
        task = asyncio.create_task(coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.hold_control(control, 1000), kind=CommandKind.HOLD, lease=lease,
        ))
        await asyncio.sleep(0.25)
        if end == "release":
            await coordinator.async_release_hold(lease.owner, lease.generation)
        elif end == "stop":
            await coordinator.async_stop_command()
        elif end == "cancel":
            task.cancel()
        elif end == "disconnect":
            await coordinator.async_disconnect(serialize_with_commands=True)
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.sleep(1)
    opcodes = _opcodes(client)
    refreshes = 10 if end == "expire" else 3
    stops = 2 if control == "memory_1" else 4
    key = {"back_up": 0x1001, "memory_1": 0x1020, "flat": 0x1026}[control]
    assert opcodes[: refreshes + stops] == [key] * refreshes + [0] * stops
    # An explicit Stop may repeat the release, never the key.
    assert set(opcodes[refreshes + stops :]) <= {0}


async def test_a_slow_link_still_holds_a_save_long_enough(bed):
    coordinator, client = bed
    write = client.write_gatt_char.side_effect

    async def slow(char, frame, *, response):
        await write(char, frame, response=response)
        await asyncio.sleep(0.25)

    client.write_gatt_char.side_effect = slow
    with virtual_clock():
        await coordinator.controller.program_memory_confirmed(1)
    at = {opcode: [when for when, frame in client.sent if _opcode(frame) == opcode] for opcode in (0x9020, 0)}
    # The app reports the save 3.2 s after both keys are down.
    assert at[0][0] - at[0x9020][0] >= 3.2


@pytest.mark.parametrize("after", [0.05, 0.15, 0.25, 1.5, 3.45])
@pytest.mark.parametrize("end", ["stop", "cancel"])
async def test_an_interrupted_save_never_recalls(bed, after, end):
    coordinator, client = bed
    with virtual_clock():
        task = asyncio.create_task(coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.program_memory_confirmed(1)
        ))
        await asyncio.sleep(after)
        if end == "stop":
            await coordinator.async_stop_command()
        else:
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.sleep(1)
    keys = [opcode for opcode, _ in itertools.groupby(_opcodes(client))]
    assert keys == ([0x8000, 0] if after < 0.2 else [0x8000, 0x9020, 0])


@pytest.mark.parametrize("error", [BleakError("busy"), TimeoutError()])
async def test_a_lost_stop_frame_does_not_cost_the_others(bed, error):
    coordinator, client = bed
    write = client.write_gatt_char.side_effect
    stops = itertools.count()

    def flaky(failing):
        async def send(char, frame, *, response):
            await write(char, frame, response=response)
            if _opcode(frame) == 0 and next(stops) in failing:
                raise error

        return send

    client.write_gatt_char.side_effect = flaky({0, 1, 3})
    with virtual_clock():
        await coordinator.controller.hold_control("back_up", 50)
        assert _opcodes(client) == [0x1001, 0, 0, 0, 0]
        client.write_gatt_char.side_effect = flaky(range(100))
        with pytest.raises((BleakError, TimeoutError)):
            await coordinator.controller.hold_control("back_up", 50)
        # The bed may still be moving, so the next key clears it first.
        client.write_gatt_char.side_effect = write
        client.sent.clear()
        await coordinator.controller.hold_control("feet_up", 50)
    assert _opcodes(client) == [0, 0, 0, 0, 0x1003, 0, 0, 0, 0]


async def test_a_release_never_moves_to_a_new_link(bed):
    coordinator, client = bed
    other = _client()
    with virtual_clock():
        task = asyncio.create_task(coordinator.controller.hold_control("back_up", 1000))
        await asyncio.sleep(0.15)
        coordinator._client = other
        with pytest.raises(ConnectionError):
            await task
    assert other.sent == []


async def test_the_counter_outlives_the_connection_and_a_lost_frame(hass, bed):
    coordinator, client = bed
    write = client.write_gatt_char.side_effect
    with virtual_clock():
        await coordinator.controller.lights_toggle()
        client.write_gatt_char.side_effect = BleakError("gone")
        with pytest.raises(BleakError):
            await coordinator.controller.lights_toggle()
        assert [frame[7] for _, frame in client.sent] == [0, 1, 2, 3, 4]

        client.write_gatt_char.side_effect = write
        client.sent.clear()
        coordinator.controller.on_disconnect()
        controller = await _attach(coordinator, client)
        await controller.sync_clock()
        await controller.lights_toggle()
    # The lost press took a number for itself and for each of its STOP frames that was tried.
    assert client.sent[1][1] == codec.key(v.LIGHT, 6 + 4)


@pytest.mark.parametrize("missing", ["service", "write", "notify"])
async def test_another_receiver_is_refused(hass, missing):
    client = _client(properties=() if missing == "write" else ("write",))
    if missing == "service":
        client.services = FakeServices(wire_inputs.layouts()["cheers_z_series"])
    elif missing == "notify":
        client.services = FakeServices({
            "services": {codec.SERVICE: [codec.WRITE]}, "properties": {"*": ["write"]},
        })
    coordinator = _coordinator(hass, client)
    controller = await create_controller(coordinator, BED, None, client)
    with pytest.raises(BedNotConnectedError) as error:
        await controller.async_discover_capabilities()
    assert error.value.translation_key == "innova_sleep_receiver"


async def test_an_entry_without_a_known_bed_type_is_refused(hass):
    client = _client()
    with pytest.raises(BedNotConnectedError) as error:
        await create_controller(_coordinator(hass, client, "M2T"), BED, None, client)
    assert error.value.translation_key == "innova_sleep_bed_type"


def test_the_profile_lists_every_bed_type_of_the_app():
    assert list(app.BED_TYPES) == list(v.MOTORS)


def test_the_snapshot_is_complete():
    for case in wire_store.load(family=BED)["scenarios"].values():
        wire_store.require_full(case)
