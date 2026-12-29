"""Member's Mark Base Remote 1.1.0 literals and Home Assistant routes."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS, CONF_NAME, STATE_UNKNOWN
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.alarm_table import (
    AlarmTableSchedule,
    OneTimeAlarmRecord,
    WeeklyAlarmRecord,
)
from custom_components.adjustable_bed.beds.keeson.layout_app import (
    FFE4,
    FFE9,
    AppController,
    name_frame,
)
from custom_components.adjustable_bed.beds.keeson.members_mark import MembersMarkController
from custom_components.adjustable_bed.codec import keeson
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.profile_id import resolve_profile_id
from custom_components.adjustable_bed.profiles.keeson import app_profile
from custom_components.adjustable_bed.runtime_data import entry_runtime
from tests.form_helpers import finish_new_bed, form_fields
from tests.pair_mode import CONF_PAIR_CONNECTION_MODE
from tests.test_config_flow import _patch_gate
from tests.test_keeson_family_flow import ADDRESS, entry_for, options, setup_flow
from tests.test_keeson_layout_app import coordinator, packets

VECTORS = json.loads((Path(__file__).parent / "fixtures/members_mark_1_1.json").read_text())
NOW = datetime(2026, 12, 29, 5, 6, 7, tzinfo=UTC)
SIDES = {0: "Both", 1: "A", 2: "B"}
HELD = {
    "Head up",
    "Head down",
    "Foot up",
    "Foot down",
    "Tilt up",
    "Tilt down",
    "Lumbar up",
    "Lumbar down",
    "Preset I",
    "Preset II",
    "Preset III",
    "Preset M",
}
MOTORS = {
    "Head up": ("back", "open_cover"),
    "Head down": ("back", "close_cover"),
    "Foot up": ("legs", "open_cover"),
    "Foot down": ("legs", "close_cover"),
}
BUTTONS = {
    "Tilt up": "tilt_up",
    "Tilt down": "tilt_down",
    "Lumbar up": "lumbar_up",
    "Lumbar down": "lumbar_down",
    "Head massage": "head_massage",
    "Head massage, second hitbox": "head_massage",
    "Foot massage": "foot_massage",
    "Foot massage, second hitbox": "foot_massage",
    "Center X massage key": "massage_off",
    "Combined massage icon": "massage_all",
    "Wave icon": "massage_wave",
    "Lumbar massage": "lumbar_massage",
    "Massage pattern 1": "pattern_1",
    "Massage pattern 2": "pattern_2",
    "Massage pattern 3": "pattern_3",
    "Light key": "light",
    "Flat": "preset_flat",
    "Zero G": "zero_g",
    "Preset I": "position_i",
    "Preset II": "position_ii",
    "Preset III": "position_iii",
    "Preset M": "memory",
    "Anti-snore": "anti_snore",
}


@pytest.mark.parametrize("vector", VECTORS, ids=lambda row: row["id"])
def test_frozen_member_frames_and_reports(vector):
    data = vector["inputs"]
    value = bytes.fromhex(vector["expected_bytes"])
    match data["kind"]:
        case "key":
            assert keeson.members_mark_key(data["key"], data["side"]) == value
        case "clock":
            assert keeson.clock(datetime.fromisoformat(data["local_time"])) == value
        case "name":
            assert name_frame(data["name"], max_units=14) == value
        case "alarm_stop":
            assert value == keeson.ALARM_DISMISS
        case "pulse":
            head = keeson.MEMBERS_MARK_HEAD_PULSES[data["head"]] if "head" in data else 0x8000
            foot = keeson.MEMBERS_MARK_FOOT_PULSES[data["foot"]] if "foot" in data else 0x8000
            assert keeson.position_target(head, foot) == value
        case "receive":
            status = keeson.members_mark_status(value, data["side"])
            decoded = vector["expected_decoded"]
            if data["view"] == "remote":
                assert (status.timer if status else None) == (decoded or {}).get("timer_raw")
            elif decoded:
                assert status is not None
                assert status.pulses == (decoded["head_raw"], decoded["foot_raw"])
                assert status.angles == (decoded["head_degrees"], decoded["foot_degrees"])
                assert status.flags == decoded["head_flag"] | (decoded["foot_flag"] << 1)
            else:
                assert status is None or status.pulses is None
        case "alarm":
            spec = app_profile("members_mark").alarm
            assert spec is not None
            posture = {"zg": "zero_g"}.get(data.get("posture"), data.get("posture", "none"))
            weekly, one_time = [], []
            for row in data["rows"]:
                action = posture if row["wake"] else "none"
                if data["group"] == "repeat":
                    weekly.append(
                        WeeklyAlarmRecord(
                            enabled=row["enabled"],
                            hour=row["hour"],
                            minute=row["minute"],
                            weekdays=tuple(day for day in range(7) if row["day_mask"] & (1 << day)),
                            wake_action=action,
                        )
                    )
                elif row["delay_ms"] < 0:
                    # The raw builder can encode a signed component. HA rejects past times.
                    assert keeson.alarm_table(2, b"\x00\x00\xff\x00") == value
                    return
                else:
                    assert row["delay_ms"] == 3723000
                    one_time.append(
                        OneTimeAlarmRecord(enabled=True, hour=7, minute=9, wake_action=action)
                    )
            result = spec.encode(
                AlarmTableSchedule(
                    weekly=tuple(weekly),
                    one_time=tuple(one_time),
                    dispatch="both",
                    reference_time=NOW.replace(hour=6, second=57) if one_time else NOW,
                )
            )
            assert result[0 if data["group"] == "repeat" else 1] == value
        case _:
            pytest.fail(f"Unhandled vector {vector['id']}")


def test_calibration_uses_nearest_lower_tie_and_complement():
    for table in (keeson.MEMBERS_MARK_HEAD_PULSES, keeson.MEMBERS_MARK_FOOT_PULSES):
        for degree, pulse in enumerate(table):
            assert keeson.members_mark_angle(pulse, table) == degree
            assert keeson.members_mark_angle(0xFFFF - pulse, table) == degree
        for degree, (low, high) in enumerate(zip(table, table[1:], strict=False)):
            midpoint = (low + high) // 2
            assert keeson.members_mark_angle(midpoint, table) == degree
            assert keeson.members_mark_angle(midpoint + 1, table) == degree + 1


async def test_keeson_family_offers_current_app_and_keeps_old_choices(hass):
    flow = setup_flow(hass, const.BED_TYPE_KEESON)
    result = await flow.async_step_keeson_family({"choice": "purple_base_json"})
    assert {"members_mark", "keeson:mmkdt", "keeson:base"} <= set(options(result))
    result = await flow.async_step_keeson_app({"choice": "members_mark"})
    assert result["step_id"] == "profile_questions"
    fields = form_fields(result["data_schema"])
    assert const.CONF_PRODUCT_TYPE in fields and const.CONF_CB24_BED_SELECTION in fields


async def _select_remote(hass, layout, side):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._app_after_device = "manual_entry"
    await flow.async_step_select_app()
    await flow.async_step_select_app({const.CONF_BED_TYPE: "Member's Mark Base Remote app"})
    result = await flow.async_step_manual_entry({"address": ADDRESS})
    assert result["step_id"] == "profile_questions"
    result = await flow.async_step_profile_questions(
        {
            const.CONF_PRODUCT_TYPE: layout,
            const.CONF_CB24_BED_SELECTION: side,
        }
    )
    with _patch_gate("hci0", -55):
        result = await finish_new_bed(flow, result)
        assert result["step_id"] == "setup_progress"
        await result["progress_task"]
        result = await flow.async_step_setup_progress()
    assert result["step_id"] == "verify_connection"
    return flow


@pytest.fixture
def mock_probe_connection(monkeypatch, mock_establish_connection):
    monkeypatch.setattr("bleak_retry_connector.establish_connection", mock_establish_connection)


@pytest.mark.parametrize("layout", ("H", "M1", "M2", "M3"))
@pytest.mark.parametrize("side", SIDES)
async def test_configured_remote_entities_send_the_selected_frames(
    hass,
    layout,
    side,
    enable_custom_integrations,
    mock_coordinator_connected,
    mock_probe_connection,
    mock_bleak_client,
    mock_async_ble_device_from_address,
    monkeypatch,
):
    # A generic broadcast name and independent, synthetic service UUIDs.
    mock_async_ble_device_from_address.return_value.name = "Adjustable base"
    tx = MagicMock(uuid=FFE9, handle=13, properties=["write"])
    rx = MagicMock(uuid=FFE4, handle=11, properties=["notify"])
    mock_bleak_client.services.__iter__ = lambda _self: iter(
        [
            MagicMock(uuid="0000fffa-0000-1000-8000-00805f9b34fb", characteristics=[rx]),
            MagicMock(uuid="0000fffb-0000-1000-8000-00805f9b34fb", characteristics=[tx]),
        ]
    )
    monkeypatch.setattr(AppController, "_wait", AsyncMock(return_value=False))
    monkeypatch.setattr(dt_util, "now", lambda *_: NOW)
    flow = await _select_remote(hass, layout, side)
    assert flow.operation.result is not None and flow.operation.result.succeeded
    mock_bleak_client.write_gatt_char.assert_not_called()
    await flow.async_step_verify_connection()
    result = await flow.async_step_verify_connection({})
    assert result["type"] == "create_entry", (result.get("step_id"), result.get("errors"))
    saved = result["data"]
    assert saved[const.CONF_BED_TYPE] == "members_mark"
    assert saved[const.CONF_PRODUCT_TYPE] == layout
    assert saved[const.CONF_CB24_BED_SELECTION] == side
    assert saved[const.CONF_MOTOR_COUNT] == {"H": 4, "M2": 3}.get(layout, 2)
    entry = entry_for(hass, saved)
    assert await hass.config_entries.async_setup(entry.entry_id)
    try:
        await hass.async_block_till_done()
        registry = er.async_get(hass)
        entities = {
            (entity.domain, entity.unique_id.removeprefix(f"{ADDRESS}_")): entity
            for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
        }
        assert ("button", "reset") not in entities
        device_id = next(
            device.id
            for device in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        )

        def frames():
            return [
                (item.args[0], bytes(item.args[1]))
                for item in mock_bleak_client.write_gatt_char.await_args_list
            ]

        notification = next(
            call.args[1]
            for call in mock_bleak_client.start_notify.await_args_list
            if call.args[0] is rx
        )
        frames_before_notify = frames()
        notification(rx, bytearray.fromhex("00000047013a02000000000000030200"))
        await hass.async_block_till_done()
        timer = hass.states.get(entities["sensor", "app_timer_status"].entity_id)
        position_entity = (
            entities["number", "back_position"] if side == 0 else entities["sensor", "back_angle"]
        )
        back = hass.states.get(position_entity.entity_id)
        assert timer is not None and timer.state == "20"
        assert back is not None and float(back.state) == 1
        assert ("number", "head_position") not in entities
        if side:
            assert ("number", "back_position") not in entities
            with pytest.raises(HomeAssistantError):
                await hass.services.async_call(
                    const.DOMAIN,
                    "set_position",
                    {"device_id": device_id, "motor": "back", "position": 10},
                    blocking=True,
                )
        notification(rx, bytearray.fromhex("00000000000000000000000000030003030000"))
        await hass.async_block_till_done()
        assert hass.states.get(timer.entity_id).state == "20"
        assert float(hass.states.get(back.entity_id).state) == 1
        notification(rx, bytearray.fromhex("0000000000000000000000000000ff0000000000"))
        await hass.async_block_till_done()
        assert hass.states.get(timer.entity_id).state == "0"
        assert float(hass.states.get(back.entity_id).state) == 1
        assert frames() == frames_before_notify

        wire_side = SIDES[side]
        release = next(row for row in VECTORS if row["id"] == f"release-{wire_side}")
        selected = [
            row
            for row in VECTORS
            if row["id"].startswith(f"{layout}-")
            and row["id"].endswith(f"-{wire_side}")
            and "-btnReset-" not in row["id"]
        ]
        for row in selected:
            action = row["action"]
            if action in MOTORS:
                domain = "cover"
                key, service = MOTORS[action]
            else:
                domain, service, key = "button", "press", BUTTONS[action]
            entity = entities[domain, key]
            mock_bleak_client.write_gatt_char.reset_mock()
            await hass.services.async_call(
                domain, service, {"entity_id": entity.entity_id}, blocking=True
            )
            await hass.async_block_till_done()
            sent = frames()
            expected = (tx, bytes.fromhex(row["expected_bytes"]))
            if action in HELD:
                assert sent[:-1] and all(frame == expected for frame in sent[:-1]), row["id"]
                assert sent[-1] == (tx, bytes.fromhex(release["expected_bytes"])), row["id"]
            else:
                assert sent == [expected], row["id"]

        if side:
            for motor in ("back", "legs"):
                cover = hass.states.get(entities["cover", motor].entity_id)
                assert cover.state == STATE_UNKNOWN
                assert "current_position" not in cover.attributes
            assert float(hass.states.get(back.entity_id).state) == 1

        for service, data, expected in (
            ("sync_clock", {}, ("e780017e0b1d050607df",)),
            ("rename", {"name": " éA "}, ("ef02c3a900000000000000000000000000a2",)),
            (
                "set_alarm",
                {
                    "time": "07:30",
                    "enabled": True,
                    "weekdays": ["monday", "sunday"],
                    "wake_action": "zero_g",
                    "slot": 1,
                },
                ("ed8003071e0310000000000000000057",),
            ),
            (
                "set_alarm",
                {
                    "time": "06:30",
                    "enabled": True,
                    "weekdays": ["tuesday"],
                    "wake_action": "lounge",
                    "slot": 2,
                },
                ("ed8003061e0420071e0310000000000f",),
            ),
            (
                "set_alarm",
                {"time": "20:30", "enabled": True, "wake_action": "tv", "slot": 1},
                ("ed8003061e0420000000000000000047", "ed80020f173530000000000000000005"),
            ),
            (
                "set_alarm",
                {"enabled": False, "slot": 1},
                ("ed800200000000000000000000000090",),
            ),
        ):
            mock_bleak_client.write_gatt_char.reset_mock()
            await hass.services.async_call(
                const.DOMAIN, service, {"device_id": device_id, **data}, blocking=True
            )
            assert frames() == [(tx, bytes.fromhex(frame)) for frame in expected]
        mock_bleak_client.write_gatt_char.reset_mock()
        with pytest.raises(HomeAssistantError, match="later today"):
            await hass.services.async_call(
                const.DOMAIN,
                "set_alarm",
                {"device_id": device_id, "time": "05:00", "enabled": True, "slot": 3},
                blocking=True,
            )
        assert frames() == []
        mock_bleak_client.write_gatt_char.reset_mock()
        dismiss = entities["button", "dismiss_alarm"]
        await hass.services.async_call(
            "button", "press", {"entity_id": dismiss.entity_id}, blocking=True
        )
        assert frames() == [(tx, b"\xe1\x80\x04\x9a")] * 4
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


@pytest.mark.parametrize("missing", (FFE4, FFE9))
async def test_setup_rejects_a_receiver_missing_either_role(
    hass,
    missing,
    enable_custom_integrations,
    mock_coordinator_connected,
    mock_probe_connection,
    mock_bleak_client,
):
    present = FFE4 if missing == FFE9 else FFE9
    mock_bleak_client.services.__iter__ = lambda _self: iter(
        [
            MagicMock(
                uuid="0000fffa-0000-1000-8000-00805f9b34fb",
                characteristics=[MagicMock(uuid=present, properties=["write", "notify"])],
            ),
        ]
    )
    flow = await _select_remote(hass, "M2", 0)
    assert flow.operation.result is not None and not flow.operation.result.succeeded
    form = await flow.async_step_verify_connection()
    assert options(form, "action") == ["retry", "change_app"]
    mock_bleak_client.write_gatt_char.assert_not_called()


async def test_link_replacement_ends_old_hold_without_sending_it_or_its_release():
    coord = coordinator()
    controller = MembersMarkController(coord, app_profile("members_mark"), side="A")
    controller._wait = AsyncMock(return_value=False)
    await controller.start_notify()
    coord.client.write_gatt_char.reset_mock()

    async def replace_link(milliseconds, *, cleanup=False):
        if milliseconds == 100:
            controller.on_disconnect()
            await controller.start_notify()
        return False

    controller._wait = replace_link
    await controller.hold_control("head_up", 500)
    sent = packets(coord)
    assert sent[0].hex() == "e6fe16010000000103"
    assert len(sent) == 2 and sent[1].startswith(b"\xe7\x80\x01")


async def test_invalid_saved_side_cannot_fall_back_to_both(hass):
    coord = coordinator()
    coord.hass = hass
    coord.entry.data = {"bed_type": "members_mark", "cb24_bed_selection": 0xAA}
    with pytest.raises(HomeAssistantError) as error:
        await create_controller(coord, "members_mark", protocol_variant="auto", client=None)
    assert error.value.translation_key == "members_mark_bed_side"
    coord.client.write_gatt_char.assert_not_awaited()


@pytest.fixture
def motion_gatt(mock_bleak_client, monkeypatch):
    tx = MagicMock(uuid=FFE9, handle=13, properties=["write"])
    rx = MagicMock(uuid=FFE4, handle=11, properties=["notify"])
    mock_bleak_client.services.__iter__ = lambda _self: iter(
        [MagicMock(uuid="0000fffa-0000-1000-8000-00805f9b34fb", characteristics=[rx, tx])]
    )
    original_wait = AppController._wait

    async def wait(self, milliseconds, *, cleanup=False):
        if milliseconds in (500, 2000):
            return False  # Clock startup only.
        return await original_wait(self, milliseconds, cleanup=cleanup)

    monkeypatch.setattr(AppController, "_wait", wait)
    return rx


@pytest.fixture
async def motion_bed(
    hass,
    request,
    enable_custom_integrations,
    mock_coordinator_connected,
    mock_bleak_client,
    motion_gatt,
):
    entry = entry_for(
        hass,
        {
            "name": "Member's Mark",
            const.CONF_BED_TYPE: "members_mark",
            const.CONF_PRODUCT_TYPE: "M2",
            const.CONF_MOTOR_PULSE_COUNT: getattr(request, "param", 10),
            const.CONF_CONNECTION_MODE: "always",
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    try:
        coord = entry_runtime(hass, entry.entry_id)
        assert isinstance(coord, AdjustableBedCoordinator)
        mock_bleak_client.write_gatt_char.reset_mock()
        notify = mock_bleak_client.start_notify.await_args.args[1]
        entities = {
            row.unique_id.removeprefix(f"{ADDRESS}_"): row.entity_id
            for row in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        }

        def report_back(pulses: int) -> None:
            report = bytearray(16)
            report[3:5] = pulses.to_bytes(2, "little")
            notify(motion_gatt, report)

        yield coord, entities, report_back
    finally:
        await hass.config_entries.async_unload(entry.entry_id)


def _written_keys(client):
    return [bytes(call.args[1]).hex() for call in client.write_gatt_char.await_args_list]


async def test_target_report_cannot_complete_seek_without_release(
    hass, motion_bed, mock_bleak_client, mock_establish_connection
):
    coord, _, report_back = motion_bed
    report_back(327)

    async def write(_char, frame, *, response):
        if bytes(frame).hex() == "e5fe160100000005":
            report_back(7611)
            mock_bleak_client.is_connected = False
            assert coord.controller is not None
            coord.controller.on_disconnect()

    mock_bleak_client.write_gatt_char.side_effect = write
    device = next(
        row for row in dr.async_entries_for_config_entry(dr.async_get(hass), coord.entry.entry_id)
    )
    connections = mock_establish_connection.await_count
    with pytest.raises(HomeAssistantError) as error:
        await hass.services.async_call(
            const.DOMAIN,
            "set_positions",
            {
                "device_id": device.id,
                "positions": [{"motor": "back", "position": 21}, {"motor": "legs", "position": 15}],
            },
            blocking=True,
        )
    assert error.value.translation_key == "bed_lost_during_movement"
    assert _written_keys(mock_bleak_client) == ["e5fe160100000005"]
    assert mock_establish_connection.await_count == connections


@pytest.mark.parametrize("motion_bed", [1], indirect=True)
async def test_replacement_seek_retries_its_own_failed_release(
    hass, motion_bed, mock_bleak_client, mock_establish_connection
):
    _, entities, report_back = motion_bed
    report_back(327)
    started = asyncio.Event()
    release = "e5fe160000000006"

    async def write(_char, frame, *, response):
        if bytes(frame).hex() != release:
            started.set()
        elif _written_keys(mock_bleak_client).count(release) == 2:
            raise BleakError("transient release failure")

    mock_bleak_client.write_gatt_char.side_effect = write
    connections = mock_establish_connection.await_count
    movement = asyncio.create_task(
        hass.services.async_call(
            "cover", "close_cover", {"entity_id": entities["back"]}, blocking=True
        )
    )
    await asyncio.wait_for(started.wait(), 1)
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "number",
            "set_value",
            {"entity_id": entities["back_position"], "value": 12},
            blocking=True,
        )
    await movement
    assert _written_keys(mock_bleak_client) == [
        "e5fe160200000004",
        release,
        "e5fe160100000005",
        release,
        release,
    ]
    assert mock_establish_connection.await_count == connections


async def test_both_cover_refreshes_from_reports_after_stop(hass, motion_bed):
    _, entities, report_back = motion_bed
    cover = entities["back"]
    report_back(11245)
    assert hass.states.get(cover).state == "open"
    assert hass.states.get(cover).attributes["current_position"] == 50

    await hass.services.async_call("cover", "stop_cover", {"entity_id": cover}, blocking=True)
    report_back(0)
    assert hass.states.get(cover).state == "closed"
    assert hass.states.get(cover).attributes["current_position"] == 0


@pytest.mark.parametrize("lost_link", [False, True])
async def test_sequential_cover_stop_waits_for_release_on_original_link(
    hass,
    enable_custom_integrations,
    mock_coordinator_connected,
    mock_bleak_client,
    mock_establish_connection,
    mock_async_ble_device_from_address,
    motion_gatt,
    lost_link,
):
    addresses = (ADDRESS, "AA:BB:CC:DD:EE:FE")
    mock_async_ble_device_from_address.side_effect = lambda _hass, address, *args, **kwargs: (
        SimpleNamespace(address=address, name="Adjustable base", details={"source": "local"})
    )

    async def connect(*args, **kwargs):
        mock_bleak_client.is_connected = True
        return mock_bleak_client

    async def disconnect():
        mock_bleak_client.is_connected = False

    mock_establish_connection.side_effect = connect
    mock_bleak_client.disconnect.side_effect = disconnect
    children = []
    for side, address in zip((const.SIDE_LEFT, const.SIDE_RIGHT), addresses, strict=True):
        data = {
            CONF_ADDRESS: address,
            CONF_NAME: f"Member's Mark {side}",
            const.CONF_BED_TYPE: "members_mark",
            const.CONF_PRODUCT_TYPE: "M2",
            const.CONF_MOTOR_COUNT: 3,
            const.CONF_SIDE: side,
        }
        children.append({**data, const.CONF_PROFILE_ID: resolve_profile_id(data)})
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="Member's Mark pair",
        unique_id="members-mark-pair",
        version=5,
        data={
            CONF_NAME: "Member's Mark pair",
            const.CONF_BED_TYPE: "members_mark",
            const.CONF_PAIR_ID: "members-mark-pair",
            const.CONF_PAIR_MODE: const.PAIR_MODE_SEPARATE_ADDRESS,
            const.CONF_PAIR_MEMBER_ADDRESSES: list(addresses),
            const.CONF_PAIR_CHILDREN: children,
            CONF_PAIR_CONNECTION_MODE: const.PAIR_CONNECTION_MODE_SEQUENTIAL,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    try:
        pair = entry_runtime(hass, entry.entry_id)
        assert isinstance(pair, PairedBedCoordinator)
        assert pair.connection_mode == const.PAIR_CONNECTION_MODE_SEQUENTIAL
        cover = er.async_get(hass).async_get_entity_id("cover", const.DOMAIN, f"{ADDRESS}_back")
        assert cover is not None
        started, releasing, finish_release = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def write(_char, frame, *, response):
            if bytes(frame).hex() == "e5fe160100000005":
                started.set()
            if bytes(frame).hex() == "e5fe160000000006":
                releasing.set()
                await finish_release.wait()
                if lost_link:
                    await disconnect()
                    raise BleakError("link dropped while sending release")

        mock_bleak_client.write_gatt_char.side_effect = write
        mock_bleak_client.write_gatt_char.reset_mock()
        move = asyncio.create_task(
            hass.services.async_call("cover", "open_cover", {"entity_id": cover}, blocking=True)
        )
        await asyncio.wait_for(started.wait(), 2)
        connections = mock_establish_connection.await_count
        stop = asyncio.create_task(
            hass.services.async_call("cover", "stop_cover", {"entity_id": cover}, blocking=True)
        )
        try:
            await asyncio.wait_for(releasing.wait(), 1)
            done, _ = await asyncio.wait({stop}, timeout=0.05)
            assert not done
        finally:
            finish_release.set()
            _, outcome = await asyncio.gather(move, stop, return_exceptions=True)
        if lost_link:
            assert isinstance(outcome, HomeAssistantError)
        else:
            assert outcome is None
        keys = [frame for frame in _written_keys(mock_bleak_client) if frame.startswith("e5fe")]
        assert keys == ["e5fe160100000005", "e5fe160000000006"]
        assert mock_establish_connection.await_count == connections
    finally:
        await hass.config_entries.async_unload(entry.entry_id)


async def test_legs_press_replaces_a_held_back_key(hass, motion_bed, mock_bleak_client):
    _, entities, _ = motion_bed
    head_started = asyncio.Event()

    async def write(_char, frame, *, response):
        if bytes(frame).hex() == "e5fe160100000005":
            head_started.set()

    mock_bleak_client.write_gatt_char.side_effect = write
    back = asyncio.create_task(
        hass.services.async_call(
            "cover",
            "open_cover",
            {"entity_id": entities["back"]},
            blocking=True,
        )
    )
    await asyncio.wait_for(head_started.wait(), 1)
    await hass.services.async_call(
        "cover",
        "open_cover",
        {"entity_id": entities["legs"]},
        blocking=True,
    )
    await back
    frames = _written_keys(mock_bleak_client)
    assert frames[:3] == ["e5fe160100000005", "e5fe160000000006", "e5fe160400000002"]
    assert set(frames[2:-1]) == {"e5fe160400000002"}
    assert frames[-1] == "e5fe160000000006"


@pytest.mark.parametrize("lost_link", [False, True])
@pytest.mark.parametrize("global_stop", [False, True])
async def test_stop_uses_one_release_on_the_admitted_link(
    hass,
    motion_bed,
    mock_bleak_client,
    mock_establish_connection,
    lost_link,
    global_stop,
):
    coord, entities, _ = motion_bed
    started = asyncio.Event()

    async def write(_char, frame, *, response):
        if bytes(frame).hex() == "e5fe160100000005":
            started.set()
        elif lost_link:
            mock_bleak_client.is_connected = False
            raise BleakError("link dropped while sending release")

    mock_bleak_client.write_gatt_char.side_effect = write
    movement = asyncio.create_task(
        hass.services.async_call(
            "cover",
            "open_cover",
            {"entity_id": entities["back"]},
            blocking=True,
        )
    )
    await asyncio.wait_for(started.wait(), 1)
    connections = mock_establish_connection.await_count
    if global_stop:
        device = next(
            row
            for row in dr.async_entries_for_config_entry(dr.async_get(hass), coord.entry.entry_id)
        )
        stop = hass.services.async_call(
            const.DOMAIN,
            "stop_all",
            {"device_id": device.id},
            blocking=True,
        )
    else:
        stop = hass.services.async_call(
            "cover",
            "stop_cover",
            {"entity_id": entities["back"]},
            blocking=True,
        )
    if lost_link:
        with pytest.raises(HomeAssistantError):
            await stop
        await asyncio.gather(movement, return_exceptions=True)
    else:
        await stop
        await movement
    assert _written_keys(mock_bleak_client) == ["e5fe160100000005", "e5fe160000000006"]
    assert mock_establish_connection.await_count == connections


@pytest.mark.parametrize("fresh", [True, False])
async def test_both_slider_waits_for_a_fresh_report_after_idle(
    hass,
    motion_bed,
    mock_bleak_client,
    monkeypatch,
    fresh,
):
    coord, entities, report_back = motion_bed
    # The stale report is above the target, while the fresh report is below it.
    report_back(3679)
    coord._position_data_updated_monotonic["back"] = time.monotonic() - 4
    callbacks = len(coord._position_callbacks)
    if not fresh:
        monkeypatch.setattr(
            "custom_components.adjustable_bed.coordinator_positions.POSITION_FEEDBACK_TIMEOUT", 0.1
        )

    async def write(_char, frame, *, response):
        if bytes(frame).hex() == "e5fe160100000005":
            report_back(3020)

    mock_bleak_client.write_gatt_char.side_effect = write
    seek = asyncio.create_task(
        hass.services.async_call(
            "number",
            "set_value",
            {"entity_id": entities["back_position"], "value": 9},
            blocking=True,
        )
    )
    async with asyncio.timeout(1):
        while len(coord._position_callbacks) <= callbacks and not seek.done():
            await asyncio.sleep(0)
    assert not seek.done()
    assert _written_keys(mock_bleak_client) == []
    if not fresh:
        with pytest.raises(HomeAssistantError) as error:
            await asyncio.wait_for(seek, 2)
        assert error.value.translation_key == "position_feedback_missing"
        assert _written_keys(mock_bleak_client) == []
        return
    report_back(577)
    await asyncio.wait_for(seek, 2)
    frames = _written_keys(mock_bleak_client)
    assert frames[:-1] and set(frames[:-1]) == {"e5fe160100000005"}
    assert frames[-1] == "e5fe160000000006"


@pytest.mark.parametrize("motion_bed", [1], indirect=True)
@pytest.mark.parametrize(("final_pulses", "final_angle"), [(4019, 12), (5633, 16)])
async def test_both_slider_uses_one_report_per_movement_step(
    hass, motion_bed, mock_bleak_client, final_pulses, final_angle
):
    _, entities, report_back = motion_bed
    report_back(327)
    # The first fresh report is still 1°, then the receiver reports 3°, 6°,
    # and a reading at or beyond the 12° target.
    reports = iter((327, 855, 2083, final_pulses))

    async def write(_char, frame, *, response):
        if bytes(frame).hex() == "e5fe160000000006":
            report_back(next(reports))

    mock_bleak_client.write_gatt_char.side_effect = write
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": entities["back_position"], "value": 12},
        blocking=True,
    )
    assert _written_keys(mock_bleak_client) == ["e5fe160100000005", "e5fe160000000006"] * 4
    assert float(hass.states.get(entities["back_position"]).state) == final_angle


@pytest.mark.parametrize("motion_bed", [1], indirect=True)
@pytest.mark.parametrize("global_stop", [False, True])
async def test_stop_interrupts_slider_feedback_wait(
    hass, motion_bed, mock_bleak_client, global_stop
):
    coord, entities, report_back = motion_bed
    report_back(327)
    callbacks = len(coord._position_callbacks)
    seek = asyncio.create_task(
        hass.services.async_call(
            "number",
            "set_value",
            {"entity_id": entities["back_position"], "value": 12},
            blocking=True,
        )
    )
    async with asyncio.timeout(1):
        while len(coord._position_callbacks) <= callbacks and not seek.done():
            await asyncio.sleep(0)
    expected = ["e5fe160100000005", "e5fe160000000006"]
    assert not seek.done()
    assert _written_keys(mock_bleak_client) == expected

    async with asyncio.timeout(1):
        if global_stop:
            device = next(
                row
                for row in dr.async_entries_for_config_entry(
                    dr.async_get(hass), coord.entry.entry_id
                )
            )
            await hass.services.async_call(
                const.DOMAIN, "stop_all", {"device_id": device.id}, blocking=True
            )
        else:
            await hass.services.async_call(
                "cover", "stop_cover", {"entity_id": entities["back"]}, blocking=True
            )
        await seek

    assert len(coord._position_callbacks) == callbacks
    report_back(855)
    await hass.async_block_till_done()
    assert _written_keys(mock_bleak_client) == expected
