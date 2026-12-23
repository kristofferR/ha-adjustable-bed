"""라클라우드 파라오 모션케어 1.10: the app's one remote, its clock and its daily alarm."""

from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import pytest
from bleak.exc import BleakError
from homeassistant.config_entries import SOURCE_BLUETOOTH
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds import lacloud_pharaoh as bed
from custom_components.adjustable_bed.codec import keeson as codec
from custom_components.adjustable_bed.command_scheduler import HoldLease
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.profile_recommendations import recommend_profile
from custom_components.adjustable_bed.profiles import lacloud_pharaoh as app
from custom_components.adjustable_bed.services import async_register_services
from custom_components.adjustable_bed.state_keys import ALARM_WAKE_ACTION
from scripts import wire_inputs, wire_store
from scripts.wire_snapshot import FakeServices
from tests.error_helpers import raises_key
from tests.form_helpers import complete, select_options
from tests.hold_lease_wire import virtual_clock
from tests.lacloud_pharaoh_vectors import (
    ALARM_OFF,
    ALARM_READ,
    ALARMS,
    CLOCKS,
    END_REPORT,
    KEYS,
    STOP,
)
from tests.test_config_flow import _PatchGate
from tests.test_langjue import register_bed_device

ADDRESS = "AA:BB:CC:DD:EE:FF"
BED = const.BED_TYPE_LACLOUD_PHARAOH
WRITE = "0000ffe9-0000-1000-8000-00805f9b34fb"
NOTIFY = "0000ffe4-0000-1000-8000-00805f9b34fb"
FFE5 = "0000ffe5-0000-1000-8000-00805f9b34fb"
OKIN = "62741523-52f9-8864-b1ab-3b3a8d65950b"
OTHER = "0000fee9-0000-1000-8000-00805f9b34fb"
WORDS = {
    **{f"{motor}_{way}": word for motor, pair in app.MOTORS.items()
       for way, word in zip(("up", "down"), pair, strict=True)},
    "flat": app.FLAT, "zero_g": app.ZERO_G,
    **{key: word for key, (_, word, _) in app.COMFORT.items()},
    **{f"memory_{slot}": word for slot, word in app.MEMORY.items()},
}


def test_the_keeson_codec_reproduces_every_frozen_frame():
    assert {name: app.key(word).hex() for name, word in WORDS.items()} == KEYS
    assert codec.frame(codec.RELEASE, header=0xE6).hex() == app.STOP.hex() == STOP
    for local, frame in CLOCKS.items():
        assert app.clock(datetime.fromisoformat(local)).hex() == frame
    for (hour, minute, wake), frame in ALARMS.items():
        assert app.alarm(hour, minute, wake).hex() == frame
    assert (app.ALARM_OFF.hex(), app.ALARM_QUERY.hex(), app.END_REPORT.hex()) == (
        ALARM_OFF, ALARM_READ, END_REPORT,
    )


def test_reports_need_a_checksum_and_a_known_head():
    for (hour, minute, wake), frame in ALARMS.items():
        assert app.parse_alarm(bytes.fromhex(frame)) == app.Alarm(hour, minute, True, wake)
    off = app.parse_alarm(bytes.fromhex(ALARM_OFF))
    assert off is not None and not off.enabled
    clock = bytes.fromhex(CLOCKS["2026-12-23T13:41:30"])
    assert app.is_report(clock) and app.parse_alarm(clock) is None
    # The app wraps the hour and takes any other slot byte for memory B. It drops
    # reports with a checksum below 10, which is a fault of its text comparison.
    odd = codec.checked(bytes((0xED, 0x80, 3, 31, 5, 1, 0x7F)))
    assert app.parse_alarm(odd) == app.Alarm(7, 5, True, "memory_2")
    low = codec.checked(bytes((0xED, 0x80, 3, 0, 0, 0x7F, 0x10)))
    assert low[-1] == 0 and app.parse_alarm(low) == app.Alarm(0, 0, True, "memory_1")
    for bad in ("", "e7", ALARM_OFF[:-2] + "8e", END_REPORT, KEYS["flat"]):
        assert not app.is_report(bytes.fromhex(bad)) and app.parse_alarm(bytes.fromhex(bad)) is None


@pytest.fixture
def sighting(mock_bluetooth_service_info):
    def advertise(name, *uuids):
        info = mock_bluetooth_service_info
        info.name = info.device.name = info.advertisement.local_name = name
        info.address = info.device.address = ADDRESS
        info.service_uuids = list(uuids)
        return info

    return advertise


@pytest.mark.parametrize("uuids", [(), (FFE5,), (OKIN,), (OTHER,)])
@pytest.mark.parametrize(
    ("name", "offered"),
    [("OKIN-123456", True), ("LACLOUD OKIN BED", True), ("okin-123456", False), ("KSBT01C1", False)],
)
def test_only_a_new_bed_is_offered_the_app_beside_the_others(sighting, name, offered, uuids):
    info = sighting(name, *uuids)
    configured = detect_bed_type_detailed(info)
    assert BED not in (configured.bed_type, *(configured.ambiguous_types or ()))
    found = detect_new_bed(info)
    assert found.bed_type == configured.bed_type != BED
    assert (BED in (found.ambiguous_types or ())) is offered
    if offered:
        assert found.confidence < 0.7  # Setup asks which app the bed uses.
        assert recommend_profile({const.CONF_BED_TYPE: BED}, info, {}) is None


@pytest.mark.parametrize("service", [service for service, _ in const.KEESON_FALLBACK_GATT_PAIRS])
def test_a_betterliving_bed_is_still_recognized_without_a_question(sighting, service):
    info = sighting("OKIN-BLE00000", service)
    found, configured = detect_new_bed(info), detect_bed_type_detailed(info)
    assert (found.bed_type, found.confidence) == (configured.bed_type, configured.confidence)
    assert found.bed_type == const.BED_TYPE_KEESON and found.confidence == 0.9
    assert BED not in (found.ambiguous_types or ())


def _client(*, write=("write", "write-without-response"), services=None):
    described = wire_inputs.layouts()[BED]
    described = {
        **described, "properties": {WRITE: list(write), NOTIFY: ["notify"]},
        "services": services if services is not None else described["services"],
    }
    client = SimpleNamespace(
        address=ADDRESS, is_connected=True, services=FakeServices(described),
        start_notify=AsyncMock(), stop_notify=AsyncMock(), disconnect=AsyncMock(),
        write_gatt_char=AsyncMock(), read_gatt_char=AsyncMock(side_effect=BleakError("not offered")),
    )
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    return client


async def test_discovery_offers_the_app_and_asks_nothing_more(
    hass, enable_custom_integrations, sighting
):
    flow = hass.config_entries.flow
    with (
        _PatchGate("hci0", -55),
        patch("bleak_retry_connector.establish_connection", AsyncMock(side_effect=lambda *a, **k: _client())),
        patch.object(hass.config_entries, "async_setup", return_value=True),
    ):
        result = await flow.async_init(
            const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=sighting("MY OKIN BED", FFE5)
        )
        assert result["step_id"] == "bluetooth_disambiguate"
        choices = select_options(result, "bed_type_choice")
        assert next(iter(choices)) == const.BED_TYPE_KEESON
        assert "라클라우드 파라오 모션케어" in choices[BED]
        result = await flow.async_configure(result["flow_id"], {"bed_type_choice": BED})
        while result["type"] is not FlowResultType.CREATE_ENTRY:
            assert result.get("step_id") != "profile_questions"
            if result["type"] is FlowResultType.SHOW_PROGRESS:
                await hass.async_block_till_done()
                result = await flow.async_configure(result["flow_id"])
            else:
                result = await complete(hass, result)
    data = result["data"]
    assert data[const.CONF_BED_TYPE] == BED
    assert data[const.CONF_MOTOR_COUNT] == 3
    assert data[const.CONF_HAS_MASSAGE] is False


@pytest.fixture
async def runtime(hass, mock_coordinator_connected, mock_establish_connection, freezer):
    """Connect through the coordinator, on a link that records every write."""
    freezer.move_to(datetime(2026, 12, 23, 13, 41, 30, tzinfo=ZoneInfo("Europe/Oslo")))
    coordinators = []

    async def connect(client):
        entry = MockConfigEntry(domain=const.DOMAIN, unique_id=ADDRESS, data={
            CONF_ADDRESS: ADDRESS, CONF_NAME: "Bed", const.CONF_BED_TYPE: BED,
            const.CONF_MOTOR_COUNT: 3, const.CONF_DISABLE_ANGLE_SENSING: True,
        })
        entry.add_to_hass(hass)

        async def establish(*_args, **_kwargs):
            client.is_connected = True
            return client

        mock_establish_connection.side_effect = establish
        coordinator = AdjustableBedCoordinator(hass, entry)
        coordinators.append(coordinator)
        assert await coordinator.async_connect()
        return coordinator

    with patch.object(bed.dt_util, "DEFAULT_TIME_ZONE", ZoneInfo("Europe/Oslo")):
        yield connect
        for coordinator in coordinators:
            await coordinator.async_shutdown()


def _writes(client):
    return [call.args[1].hex() for call in client.write_gatt_char.await_args_list]


async def test_each_connection_subscribes_sets_the_clock_and_answers_its_report(runtime, hass):
    client = _client()
    order: list[str] = []
    client.start_notify.side_effect = lambda *_: order.append("subscribe")

    async def write(_char, data, **_kwargs):
        order.append(data.hex())
        if data[:1] == b"\xe7":
            char, receive = client.start_notify.await_args.args
            receive(char, bytearray(data))

    client.write_gatt_char.side_effect = write
    coordinator = await runtime(client)
    await hass.async_block_till_done()
    assert order == ["subscribe", CLOCKS["2026-12-23T13:41:30"], END_REPORT]
    # The app sets no write type, and Android then prefers no response.
    assert {call.kwargs["response"] for call in client.write_gatt_char.await_args_list} == {False}
    order.clear()
    await coordinator.async_execute_controller_command(lambda ctrl: ctrl.sync_clock())
    await hass.async_block_till_done()
    assert order == [CLOCKS["2026-12-23T13:41:30"], END_REPORT]


@pytest.mark.parametrize("error", [BleakError("busy"), TimeoutError()])
async def test_controls_work_without_the_clock_or_reports(runtime, error):
    client = _client(write=("write",))
    client.write_gatt_char.side_effect = [error, None]
    client.start_notify.side_effect = error
    coordinator = await runtime(client)
    await coordinator.async_execute_controller_command(lambda ctrl: ctrl.preset_flat())
    assert _writes(client)[1:] == [KEYS["flat"]]
    assert client.write_gatt_char.await_args.kwargs["response"] is True


async def test_refreshing_the_alarm_subscribes_again_or_says_why_not(runtime):
    client = _client()
    client.start_notify.side_effect = BleakError("busy")
    coordinator = await runtime(client)
    refresh = next(
        spec for spec in coordinator.controller.controller_button_specs if spec.key == bed.REFRESH_ALARM
    ).press_fn
    client.write_gatt_char.reset_mock()
    with raises_key("zseries_alarm_unknown"):
        await coordinator.async_execute_controller_command(refresh)
    assert _writes(client) == []
    client.start_notify.side_effect = None
    await coordinator.async_execute_controller_command(refresh)
    await coordinator.async_execute_controller_command(refresh)
    assert _writes(client) == [ALARM_READ] * 2
    assert client.start_notify.await_count == 3


async def test_a_bed_without_the_key_service_is_refused(
    hass, mock_coordinator_connected, mock_establish_connection
):
    client = _client(services={FFE5: [NOTIFY]})
    mock_establish_connection.return_value = client
    mock_establish_connection.side_effect = None
    entry = MockConfigEntry(domain=const.DOMAIN, unique_id=ADDRESS, data={
        CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: BED, const.CONF_MOTOR_COUNT: 3,
    })
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    assert not await coordinator.async_connect()
    client.write_gatt_char.assert_not_awaited()


async def test_a_report_shows_the_alarm_and_is_acknowledged(runtime, hass):
    client = _client()
    coordinator = await runtime(client)
    char, receive = client.start_notify.await_args.args
    assert char.uuid == NOTIFY
    client.write_gatt_char.reset_mock()
    state = coordinator.controller_state

    async def report(frame):
        receive(char, bytearray.fromhex(frame))
        await hass.async_block_till_done()
        return tuple(state.get(key) for key in (bed.ALARM_ENABLED, bed.ALARM_TIME, ALARM_WAKE_ACTION))

    assert await report(CLOCKS["2026-12-23T13:41:30"]) == (None, None, None)
    assert await report(ALARMS[7, 30, "memory_1"]) == (True, "07:30", "memory_1")
    assert await report(ALARMS[22, 5, "memory_2"]) == (True, "22:05", "memory_2")
    assert await report(ALARM_OFF) == (False, None, None)
    assert _writes(client) == [END_REPORT] * 4
    assert await report(ALARM_OFF[:-2] + "00") == (False, None, None)
    assert _writes(client) == [END_REPORT] * 4

    # A report of a link that is gone is neither shown nor answered.
    await coordinator.async_disconnect()
    assert await report(ALARMS[7, 30, "memory_1"]) == (False, None, None)
    assert _writes(client) == [END_REPORT] * 4


def _timed(client):
    """Record each write with the time since this call."""
    frames: list[tuple[int, str]] = []
    start = asyncio.get_running_loop().time()

    async def write(_char, data, **_kwargs):
        frames.append((round((asyncio.get_running_loop().time() - start) * 1000), data.hex()))

    client.write_gatt_char.side_effect = write
    return frames


async def test_a_held_motor_repeats_every_120_ms_and_stops_when_let_go(runtime):
    client = _client()
    coordinator = await runtime(client)
    lease = HoldLease(owner="card", generation=1, action="up", duration_s=5)
    with virtual_clock():
        frames = _timed(client)
        coordinator.claim_hold_lease(lease)
        held = asyncio.create_task(coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.move_head_up(), lease=lease,
        ))
        await asyncio.sleep(0.4)
        await coordinator.async_release_hold(lease.owner, lease.generation)
        await asyncio.gather(held, return_exceptions=True)
    assert frames == [*((at, KEYS["head_up"]) for at in (0, 120, 240, 360)), (400, STOP)]


async def test_a_lost_key_still_sends_stop_and_a_lost_stop_is_reported(runtime):
    client = _client()
    coordinator = await runtime(client)
    client.write_gatt_char.reset_mock()
    client.write_gatt_char.side_effect = [None, BleakError("lost"), None]
    with virtual_clock(), pytest.raises(BleakError):
        await coordinator.async_execute_controller_command(lambda ctrl: ctrl.move_back_down())
    assert _writes(client) == [KEYS["back_down"]] * 2 + [STOP]

    client.write_gatt_char.reset_mock()
    client.write_gatt_char.side_effect = (
        lambda _char, data, **_: (_ for _ in ()).throw(BleakError("lost")) if data.hex() == STOP else None
    )
    with virtual_clock(), pytest.raises(BleakError):
        await coordinator.async_execute_controller_command(lambda ctrl: ctrl.move_legs_up())
    assert STOP in _writes(client)


async def test_positions_send_no_release(runtime):
    client = _client()
    coordinator = await runtime(client)

    async def sent(action):
        client.write_gatt_char.reset_mock()
        frames = _timed(client)
        await coordinator.async_execute_controller_command(action)
        return frames

    with virtual_clock():
        assert await sent(lambda c: c.preset_zero_g()) == [(0, KEYS["zero_g"])]
        assert await sent(lambda c: c.preset_memory(1)) == [(0, KEYS["memory_1"])]
        breathing = KEYS["breathing_comfort"]
        assert await sent(lambda c: c.comfort("breathing_comfort")) == [(0, breathing), (50, breathing)]
        for key in ("stomach_comfort", "waist_comfort", "leg_comfort"):
            assert await sent(lambda c, key=key: c.comfort(key)) == [(0, KEYS[key])]
    controller = coordinator.controller
    assert controller.memory_slot_names == ("Memory A", "Memory B")
    # The app cannot save a memory, so nothing offers it.
    assert not controller.supports_memory_programming
    client.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError):
        await controller.program_memory(1)
    assert _writes(client) == []


async def test_the_daily_alarm_needs_every_day_a_memory_and_a_checked_position(runtime, hass):
    client = _client()
    coordinator = await runtime(client)
    device_id = register_bed_device(hass, coordinator, ADDRESS)
    await async_register_services(hass)
    daily = {
        "enabled": True, "time": "07:30", "wake_action": "memory_1",
        "weekdays": ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"],
        "confirm_custom_position": True,
    }

    async def set_alarm(**data):
        client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            const.DOMAIN, "set_alarm", {"device_id": device_id, **data}, blocking=True
        )
        return _writes(client)

    for change, key in (
        ({"weekdays": ["monday"]}, "dauphin_daily_alarm"),
        ({"weekdays": []}, "dauphin_daily_alarm"),
        ({"confirm_custom_position": False}, "alarm_confirmation_required"),
    ):
        with raises_key(key):
            await set_alarm(**{**daily, **change})
        assert _writes(client) == []
    with raises_key("alarm_wake_action_required"):
        await set_alarm(**{key: value for key, value in daily.items() if key != "wake_action"})

    state = coordinator.controller_state
    assert await set_alarm(**daily) == [ALARMS[7, 30, "memory_1"]]
    assert (state[bed.ALARM_ENABLED], state[bed.ALARM_TIME]) == (True, "07:30")
    assert await set_alarm(**{**daily, "time": "22:05", "wake_action": "memory_2"}) == [
        ALARMS[22, 5, "memory_2"]
    ]
    assert await set_alarm(enabled=False) == [ALARM_OFF]
    assert (state[bed.ALARM_ENABLED], state[bed.ALARM_TIME]) == (False, None)


def test_the_snapshot_is_complete():
    snapshot = wire_store.load(family=BED)
    for case in snapshot["scenarios"].values():
        wire_store.require_full(case)
