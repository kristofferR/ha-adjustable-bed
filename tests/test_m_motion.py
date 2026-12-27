"""M-Motion Bed: four motor layouts over the INNOVA Sleep System frame."""

import asyncio
import itertools
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.config_entries import SOURCE_BLUETOOTH
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds import innova_sleep as module
from custom_components.adjustable_bed.beds.m_motion import MMotionController
from custom_components.adjustable_bed.codec import innova_sleep as codec
from custom_components.adjustable_bed.command_scheduler import CommandKind, HoldLease
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import (
    BED_TYPE_DISPLAY_NAMES,
    detect_bed_type_detailed,
    detect_new_bed,
)
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.fitting_apps import fitting_app_choices
from custom_components.adjustable_bed.profile_recommendations import recommend_profile
from custom_components.adjustable_bed.profiles import m_motion as app
from scripts import wire_inputs, wire_store
from scripts.wire_snapshot import FakeServices
from tests import m_motion_vectors as v
from tests.entity_sends import entity_sends, scenario
from tests.form_helpers import complete
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _PatchGate

BED = const.BED_TYPE_M_MOTION
ADDRESS = "AA:BB:CC:DD:EE:FF"
SUNDAY = datetime(2026, 12, 27, 21, 5, 9)
SATURDAY = datetime(2026, 12, 26, 21, 5, 9)


# Frames


@pytest.mark.parametrize(("opcode", "counter", "frame"), v.KEYS)
def test_key_frames(opcode, counter, frame):
    assert codec.key(opcode, counter).hex() == frame


def test_alarm_and_clock_frames_end_with_the_counter():
    for fields, frame in v.ALARMS:
        assert codec.alarm(*fields).hex() == frame
    assert codec.alarm_query().hex() == v.ALARM_QUERY
    assert codec.clock(SUNDAY, 1).hex() == v.SUNDAY_CLOCK
    assert codec.clock(SATURDAY, 1).hex() == v.SATURDAY_CLOCK
    assert codec.alarm(7, 30, 0x80, 0).hex() == v.SATURDAY_DEFECT


# Setup and detection


@pytest.fixture
def receiver(mock_bluetooth_service_info):
    info = mock_bluetooth_service_info
    info.name = info.device.name = info.advertisement.local_name = "Receiver"
    info.address = info.device.address = ADDRESS
    info.service_uuids = [codec.SERVICE]
    return info


def test_the_app_is_offered_next_to_the_others_on_its_service(hass, receiver):
    assert BED_TYPE_DISPLAY_NAMES[BED] == "M-Motion Bed app"
    found = detect_new_bed(receiver)
    assert found.bed_type == const.BED_TYPE_JIECANG and found.confidence <= 0.5
    assert {BED, const.BED_TYPE_INNOVA_SLEEP} <= set(found.ambiguous_types)
    # A bed that is already set up is not questioned.
    configured = detect_bed_type_detailed(receiver)
    assert BED not in {configured.bed_type, *(configured.ambiguous_types or ())}
    entry = {const.CONF_BED_TYPE: BED, const.CONF_PRODUCT_TYPE: "2"}
    assert recommend_profile(entry, receiver, {}) is None
    with patch("homeassistant.components.bluetooth.async_last_service_info", return_value=receiver):
        assert BED in fitting_app_choices(
            hass, {CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_JIECANG}
        )


def _client():
    """A receiver that answers an alarm query with the last alarm it was sent."""
    client = SimpleNamespace(
        address=ADDRESS, is_connected=True, mtu_size=23, sent=[], notify=None,
        alarm=bytes.fromhex(v.ALARMS[-1][1]),
        services=FakeServices(wire_inputs.layouts()[BED]),
        stop_notify=AsyncMock(), read_gatt_char=AsyncMock(return_value=b""),
    )

    async def disconnect():
        client.is_connected = False

    async def start_notify(char, callback, **_):
        assert char.uuid == codec.NOTIFY
        client.notify = lambda data: callback(char, bytearray(data))

    async def write(char, frame, *, response):
        assert char.uuid == codec.WRITE and response is False
        client.sent.append((asyncio.get_running_loop().time(), bytes(frame)))
        if frame[5:7] == b"\x60\x01":
            client.alarm = bytes(frame)
        elif frame[5:7] == b"\x60\x00" and client.notify:
            client.notify(client.alarm)

    client.disconnect = AsyncMock(side_effect=disconnect)
    client.start_notify = AsyncMock(side_effect=start_notify)
    client.write_gatt_char = AsyncMock(side_effect=write)
    return client


@pytest.mark.parametrize("layout", list(v.MOTORS))
async def test_setup_asks_for_the_motors(hass, enable_custom_integrations, receiver, layout):
    flow, client = hass.config_entries.flow, _client()
    with (
        _PatchGate("hci0", -55),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)),
        patch.object(hass.config_entries, "async_setup", return_value=True),
    ):
        result = await flow.async_init(
            const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=receiver
        )
        assert result["step_id"] == "bluetooth_disambiguate"
        result = await flow.async_configure(result["flow_id"], {"bed_type_choice": BED})
        while result["type"] is not FlowResultType.CREATE_ENTRY:
            if result["type"] is FlowResultType.SHOW_PROGRESS:
                await hass.async_block_till_done()
                result = await flow.async_configure(result["flow_id"])
            else:
                result = await complete(
                    hass, result, {"profile_questions": {const.CONF_PRODUCT_TYPE: layout}}
                )
    data = result["data"]
    assert (data[const.CONF_BED_TYPE], data[const.CONF_PRODUCT_TYPE]) == (BED, layout)
    assert data[const.CONF_MOTOR_COUNT] == int(layout)
    assert data[const.CONF_HAS_MASSAGE] is True
    assert client.sent == []


# Every key of every layout


def _opcode(frame):
    return int.from_bytes(frame[5:7], "big")


@pytest.mark.parametrize("layout", list(v.MOTORS))
def test_every_key_of_a_layout_is_an_entity_and_no_other(layout):
    drive = asyncio.run(entity_sends(scenario(BED if layout == "4" else f"{BED}:{layout}")))
    sent, counters = {}, []
    for send in drive.sends:
        assert send.char == codec.WRITE
        counters.append(send.payload[-2])
        if send.payload[5] != 0x60:
            sent.setdefault(send.source, []).append(_opcode(send.payload))
    # One counter runs through every frame. A held key repeats its own.
    assert [n for n, _ in itertools.groupby(counters)] == [
        n & 0xFF for n in range(len(list(itertools.groupby(counters))))
    ]

    expected = {}
    for key, opcode in v.MOTORS[layout].items():
        axis, _, way = key.rpartition("_")
        expected[f"cover:{axis}:{'open' if way == 'up' else 'close'}"] = [opcode] * 5 + [v.STOP]
        expected[f"cover:{axis}:stop"] = [v.STOP]
    expected["button:preset_flat:press"] = [v.FLAT] * 150 + [v.STOP]
    expected["button:toggle_light:press"] = [v.LIGHT, v.STOP]
    for name, (recall, save, _) in v.POSITIONS.items():
        expected[f"button:preset_{name}:press"] = [recall] * 150 + [v.STOP]
        expected[f"button:program_{name}:press"] = [v.SET] * 2 + [save] * 17 + [v.STOP]
    names = {"massage_off": "massage_all_off", "massage_mode": "massage_mode_step"}
    for key, opcode in v.MASSAGE.items():
        expected[f"button:{names.get(key, key)}:press"] = [opcode, v.STOP]
    assert {source: frames for source, frames in sent.items() if source in expected} == expected
    # The other sources are Stop and the estimated light, which press the same keys.
    known = {opcode for frames in expected.values() for opcode in frames}
    assert {opcode for frames in sent.values() for opcode in frames} == known


# One live bed


@pytest.fixture
async def live(
    hass, enable_custom_integrations, mock_coordinator_connected, mock_establish_connection
):
    client = _client()
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = client
    entry = MockConfigEntry(domain=const.DOMAIN, unique_id=ADDRESS, data={
        CONF_ADDRESS: ADDRESS, CONF_NAME: "Bed", const.CONF_BED_TYPE: BED,
        const.CONF_PRODUCT_TYPE: "2", const.CONF_MOTOR_COUNT: 2, const.CONF_HAS_MASSAGE: True,
        const.CONF_DISABLE_ANGLE_SENSING: True, const.CONF_CONNECTION_MODE: "always",
    })
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    yield client
    assert await hass.config_entries.async_unload(entry.entry_id)


def _entity(hass, domain, key):
    entity_id = er.async_get(hass).async_get_entity_id(domain, const.DOMAIN, f"{ADDRESS}_{key}")
    assert entity_id is not None, (domain, key)
    return entity_id


def _device(hass):
    entry = hass.config_entries.async_entries(const.DOMAIN)[0]
    return dr.async_get(hass).async_get_device_by_identifier((const.DOMAIN, ADDRESS), entry.entry_id).id


async def _call(hass, client, domain, service, **data):
    client.sent.clear()
    with virtual_clock() as clock:
        start = clock.time()
        await hass.services.async_call(domain, service, data, blocking=True)
    return [(round((at - start) * 1000), frame) for at, frame in client.sent]


def _names(hass, domain, *keys):
    return [
        hass.states.get(_entity(hass, domain, key)).attributes["friendly_name"].removeprefix("Bed ")
        for key in keys
    ]


async def test_names_follow_the_app(hass, live):
    # Connecting only reads the alarm.
    assert [frame.hex() for _, frame in live.sent] == [v.ALARM_QUERY]
    assert _names(hass, "cover", "back", "feet", "back_feet") == ["Back", "Feet", "Back and feet"]
    assert _names(
        hass, "button", "preset_memory_1", "preset_memory_3", "preset_zero_g", "preset_tv",
        "preset_anti_snore", "program_zero_g", "program_tv", "program_anti_snore",
    ) == [
        "Memory 1", "Memory 3 / Lounger", "Zero gravity", "TV", "Anti-snore",
        "Save zero gravity", "Save TV position", "Save anti-snore",
    ]


@pytest.mark.parametrize(
    ("now", "asked", "alarm", "shown"),
    [
        (
            SUNDAY,
            {"weekdays": ["monday", "tuesday", "wednesday", "thursday", "friday"],
             "wake_action": "zero_g", "massage_zone": "head"},
            v.ALARMS[0][0],
            ("zero_g", ("head",), ("monday", "tuesday", "wednesday", "thursday", "friday")),
        ),
        (
            SUNDAY, {"wake_action": "memory_1", "massage": True}, v.ALARMS[1][0],
            ("memory_1", ("head", "feet"), ()),
        ),
        # The app would name no day here. The alarm belongs to Sunday.
        (SATURDAY, {"wake_action": "none"}, (7, 30, 0x01, 0), (None, (), ())),
        (
            SATURDAY, {"weekdays": ["saturday"], "wake_action": "anti_snore"},
            (7, 30, 0xC0, 0x04), ("anti_snore", (), ("saturday",)),
        ),
    ],
)
async def test_an_alarm_is_set_with_the_clock_and_read_back(
    hass, live, monkeypatch, now, asked, alarm, shown
):
    now = now.replace(tzinfo=module.dt_util.DEFAULT_TIME_ZONE)
    monkeypatch.setattr(module.dt_util, "now", lambda *_: now)
    device = {"device_id": [_device(hass)]}
    # Connecting took number 0.
    assert await _call(
        hass, live, const.DOMAIN, "set_alarm", **device, enabled=True, time="07:30:00",
        confirm_custom_position=True, **asked,
    ) == [
        (0, codec.clock(now, 1)), (200, codec.alarm(*alarm, 2)), (300, codec.alarm_query(3)),
    ]
    state = hass.states.get(_entity(hass, "sensor", "innova_sleep_alarm_time"))
    assert state.state == "07:30"
    assert (
        state.attributes["alarm_wake_action"], state.attributes["alarm_massage_zones"],
        state.attributes["alarm_weekdays"],
    ) == shown

    sent = await _call(hass, live, const.DOMAIN, "set_alarm", **device, enabled=False)
    assert sent[1] == (200, codec.alarm(0, 0, 0, 0, 5))
    assert hass.states.get(state.entity_id).state == "unknown"
    # The keys go on with the same counter.
    sent = await _call(hass, live, "button", "press", entity_id=_entity(hass, "button", "toggle_light"))
    assert sent == [(0, codec.key(v.LIGHT, 7)), (250, codec.key(v.STOP, 8))]


@pytest.mark.parametrize("asked", [
    {},  # An alarm that does nothing must be asked for.
    {"massage": True},
    *({"wake_action": position} for position in v.POSITIONS),  # Each is a saved position.
])
async def test_an_alarm_needs_its_action_and_consent(hass, live, asked):
    live.sent.clear()
    with pytest.raises(ServiceValidationError):
        await _call(
            hass, live, const.DOMAIN, "set_alarm",
            device_id=[_device(hass)], enabled=True, time="07:00:00", **asked,
        )
    assert live.sent == []


def test_only_an_alarm_report_is_read():
    controller = MMotionController.__new__(MMotionController)
    controller.bed, published = app.LAYOUTS["1"], []
    controller.forward_controller_state_updates = lambda *updates: published.append(updates)
    alarm = bytes.fromhex(v.ALARMS[0][1])
    for foreign in (alarm[:12], alarm[:5] + b"\x10" + alarm[6:], b"\0" + alarm[1:]):
        controller._receive_alarm(foreign)
    assert published == []
    controller._receive_alarm(alarm)
    assert len(published) == 1


@pytest.mark.parametrize("position", list(v.POSITIONS))
async def test_a_save_needs_confirmation(hass, live, position):
    button = _entity(hass, "button", f"program_{position}")
    refused = [("button", "press", {"entity_id": button})]
    confirmed = (const.DOMAIN, "press_confirmed", {"entity_id": button, "confirmed": True})
    if position.startswith("memory_"):
        asked = {"device_id": [_device(hass)], "preset": int(position[-1])}
        refused.append((const.DOMAIN, "save_preset", asked))
        confirmed = (const.DOMAIN, "save_preset", {**asked, "confirmed": True})
    for domain, service, data in refused:
        with pytest.raises(ServiceValidationError):
            await _call(hass, live, domain, service, **data)
        assert live.sent == []
    domain, service, data = confirmed
    save = codec.key(v.POSITIONS[position][1], 2)
    assert await _call(hass, live, domain, service, **data) == [
        (0, codec.key(v.SET, 1)), (200, codec.key(v.SET, 1)),
        *((at, save) for at in range(400, 3601, 200)),  # 3.2 s, when the app says it is saved.
        (3800, codec.key(v.STOP, 3)),
    ]


# Holds and releases


@pytest.fixture
async def bed(hass):
    client = _client()
    entry = MockConfigEntry(domain=const.DOMAIN, data={
        CONF_ADDRESS: ADDRESS, CONF_NAME: "Bed", const.CONF_BED_TYPE: BED,
        const.CONF_PRODUCT_TYPE: "4", const.CONF_MOTOR_COUNT: 4,
        const.CONF_HAS_MASSAGE: True, const.CONF_DISABLE_ANGLE_SENSING: True,
    })
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._client = client
    controller = coordinator._controller = await create_controller(coordinator, BED, None, client)
    assert isinstance(controller, MMotionController)
    await controller.async_discover_capabilities()
    await controller.start_notify()
    coordinator._link_ready = True
    try:
        yield coordinator, client
    finally:
        coordinator._cancel_disconnect_timer()
        coordinator._cancel_diagnostic_polling()
        await coordinator._command_scheduler.async_shutdown()


async def test_a_press_matches_the_app(bed):
    coordinator, client = bed
    with virtual_clock() as clock:
        start = clock.time()
        await coordinator.controller.hold_control("back_up", 500)
        await coordinator.controller.stop_all()
    assert [(round((at - start) * 1000), frame.hex()) for at, frame in client.sent] == [
        *((at, "a55a010104100100e9") for at in (0, 200, 400)),
        (700, "a55a010104000001f9"),
        # An explicit Stop does not wait for a release.
        (700, codec.key(v.STOP, 2).hex()),
    ]


@pytest.mark.parametrize("control", ["waist_up", "tv", "flat"])
@pytest.mark.parametrize("end", ["release", "expire", "stop", "cancel", "disconnect"])
async def test_a_hold_always_ends_with_stop(bed, control, end):
    coordinator, client = bed
    lease = HoldLease(owner="card", generation=1, action=control, duration_s=0.95)
    with virtual_clock():
        coordinator.claim_hold_lease(lease)
        task = asyncio.create_task(coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.hold_control(control, 1000), kind=CommandKind.HOLD, lease=lease,
        ))
        await asyncio.sleep(0.45)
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
    frames = [frame for _, frame in client.sent]
    refreshes = 5 if end == "expire" else 3
    key = {"waist_up": 0x1007, "tv": 0x1022, "flat": 0x1026}[control]
    assert frames[:refreshes] == [codec.key(key, 0)] * refreshes
    # An explicit Stop may repeat the release, never the key.
    assert {_opcode(frame) for frame in frames[refreshes:]} == {v.STOP}


@pytest.mark.parametrize("after", [0.1, 0.3, 0.5, 1.5, 3.7])
@pytest.mark.parametrize("end", ["stop", "cancel"])
async def test_an_interrupted_save_never_recalls(bed, after, end):
    coordinator, client = bed
    with virtual_clock():
        task = asyncio.create_task(coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.save_position_confirmed("tv")
        ))
        await asyncio.sleep(after)
        if end == "stop":
            await coordinator.async_stop_command()
        else:
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.sleep(1)
    keys = [opcode for opcode, _ in itertools.groupby(_opcode(frame) for _, frame in client.sent)]
    assert keys == ([v.SET, v.STOP] if after < 0.4 else [v.SET, 0x9022, v.STOP])


async def test_a_lost_stop_is_sent_before_the_next_key(bed):
    coordinator, client = bed
    write = client.write_gatt_char.side_effect

    async def lose_stop(char, frame, *, response):
        if _opcode(frame) == v.STOP:
            raise BleakError("busy")
        await write(char, frame, response=response)

    client.write_gatt_char.side_effect = lose_stop
    with virtual_clock():
        with pytest.raises(BleakError):
            await coordinator.controller.hold_control("back_up", 50)
        client.write_gatt_char.side_effect = write
        client.sent.clear()
        await coordinator.controller.hold_control("feet_up", 50)
    assert [_opcode(frame) for _, frame in client.sent] == [v.STOP, 0x1003, v.STOP]


async def test_the_wrong_receiver_or_layout_is_refused(hass, bed):
    coordinator, client = bed
    client.services = FakeServices(wire_inputs.layouts()["cheers_z_series"])
    with pytest.raises(BedNotConnectedError) as error:
        await coordinator.controller.async_discover_capabilities()
    assert error.value.translation_key == "m_motion_receiver"
    entry = MockConfigEntry(domain=const.DOMAIN, data={
        **coordinator.entry.data, const.CONF_PRODUCT_TYPE: "5",
    })
    with pytest.raises(BedNotConnectedError) as error:
        await create_controller(AdjustableBedCoordinator(hass, entry), BED, None, client)
    assert error.value.translation_key == "m_motion_layout"


def test_the_snapshot_is_complete():
    for case in wire_store.load(family=BED)["scenarios"].values():
        wire_store.require_full(case)
