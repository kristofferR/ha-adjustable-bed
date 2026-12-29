"""Frozen DP41 parser vectors and authenticated schedule reports."""

import asyncio
import json
from dataclasses import asdict
from pathlib import Path

import pytest
from bleak.exc import BleakError

from custom_components.adjustable_bed.beds.ergobq.controller import (
    DEVICE_INFO,
    SCHEDULE_COUNT,
    SCHEDULES,
)
from custom_components.adjustable_bed.codec import ergobq as codec
from custom_components.adjustable_bed.codec import ergobq_schedule as schedules
from custom_components.adjustable_bed.profiles import ergobq as app
from tests.hold_lease_wire import virtual_clock
from tests.test_ergobq import bed, frames

VECTORS = json.loads((Path(__file__).parent / "fixtures/ergobq/schedule_replies.json").read_text())


@pytest.mark.parametrize(
    ("name", "payload", "deleted", "expected"), VECTORS, ids=[row[0] for row in VECTORS]
)
def test_dp41_frozen_schedule_reports(name, payload, deleted, expected):
    report = schedules.parse_schedule(bytes.fromhex(payload))
    assert report.deleted_task == deleted
    rows = []
    for record in report.schedules:
        row = asdict(record)
        actions = row.pop("actions")
        if isinstance(record.actions, schedules.CustomActions):
            for zone in ("head", "legs"):
                on, strength, mode, minutes = actions[zone].values()
                actions[zone] = [on, strength, app.MODES[mode], minutes]
            actions["light"] = list(actions["light"].values())
        else:
            program = actions.pop("program")
            if program is not None:
                actions["raw"] = program.hex()
        rows.append({**row, **actions})
    assert rows == expected


async def test_alarm_reports_merge_pending_writes_and_delete_tasks_on_the_current_link():
    controller, _, _, receive, state = await bed()

    def report(*entries):
        receive(None, bytearray(codec.frame(5, b"".join(dp.encode() for dp in entries))))

    first = codec.custom_schedule(1, 2, 0x12, 21, 30)
    second = codec.diy_schedule(2, 2, 0, 6, 40, 11)
    report(codec.raw(41, first + second))
    assert state[SCHEDULE_COUNT] == 2
    assert state[SCHEDULES] == [
        {"task": 2, "enabled": True, "time": "06:40", "weekdays": []},
        {"task": 1, "enabled": True, "time": "21:30", "weekdays": ["sunday", "wednesday"]},
    ]
    assert controller.protocol_diagnostics["schedules"][0]["actions"] == {
        "mode": 11,
        "program": None,
    }

    update = codec.raw(41, codec.diy_schedule(2, 1, 0, 8, 15, 11))
    await controller.publish((update,))
    report(update)
    assert state[SCHEDULE_COUNT] == 2
    assert state[SCHEDULES][0]["time"] == "08:15"
    report(codec.DP(41, codec.Kind.VALUE, b"\xff\x00\x00\x00\x00\x00"))
    assert state[SCHEDULE_COUNT] == 2
    report(codec.raw(41, first + b"\x01\x00\x00\x00\x00\x00"))
    assert state[SCHEDULE_COUNT] == 1
    assert state[SCHEDULES][0]["task"] == 2
    report(codec.raw(41, b"\xff\x00\x00\x00\x00\x00"))
    assert state[SCHEDULE_COUNT] == 0

    controller.on_disconnect()
    report(codec.raw(41, first))
    assert state[SCHEDULES] is None


async def test_schedule_write_reports_keep_other_tasks_when_multiple_writes_are_pending():
    controller, _, _, receive, state = await bed()

    def report(payload: bytes) -> None:
        receive(None, bytearray(codec.frame(5, codec.raw(41, payload).encode())))

    report(codec.custom_schedule(3, 2, 0, 12, 0))
    first = codec.custom_schedule(1, 2, 0, 10, 0)
    second = codec.custom_schedule(2, 2, 0, 8, 0)
    third = codec.custom_schedule(1, 2, 0, 9, 0)
    for record in (first, second, third):
        await controller.publish((codec.raw(41, record),))

    report(first)
    assert state[SCHEDULE_COUNT] == 2
    report(second)
    report(third)
    assert state[SCHEDULES] == [
        {"task": 2, "enabled": True, "time": "08:00", "weekdays": []},
        {"task": 1, "enabled": True, "time": "09:00", "weekdays": []},
        {"task": 3, "enabled": True, "time": "12:00", "weekdays": []},
    ]


async def test_unreported_schedule_refresh_waits_one_second_after_latest_write():
    controller, coordinator, client, _, _ = await bed()
    first = codec.raw(41, codec.custom_schedule(2, 2, 0, 10, 0))
    second = codec.raw(41, codec.custom_schedule(2, 1, 0, 10, 0))
    with virtual_clock():
        await controller.publish((first,))
        await asyncio.sleep(0.5)
        await controller.publish((second,))
        await asyncio.sleep(0.75)
        assert frames(client) == [codec.publish((dp,)).hex() for dp in (first, second)]
        await asyncio.sleep(0.5)
        await asyncio.gather(*coordinator.background)
    assert frames(client)[2:] == ["55aa00020000c6b5"]


@pytest.mark.parametrize("outcome", ["reported", "disconnected", "delete"])
async def test_schedule_refresh_only_runs_for_pending_non_delete_on_the_same_link(outcome):
    controller, coordinator, client, receive, state = await bed()
    record = codec.raw(41, codec.custom_schedule(2, 0 if outcome == "delete" else 2, 0, 10, 0))
    with virtual_clock():
        await controller.publish((record,))
        if outcome == "reported":
            receive(None, bytearray(codec.frame(5, record.encode())))
            assert state[SCHEDULE_COUNT] == 1
        elif outcome == "disconnected":
            controller.on_disconnect()
        await asyncio.sleep(1.5)
        await asyncio.gather(*coordinator.background)
    assert frames(client) == [codec.publish((record,)).hex()]
    coordinator.async_execute_controller_query.assert_not_awaited()


@pytest.mark.parametrize("confirmed", [False, True])
async def test_delete_report_cancels_the_tasks_refresh_with_older_writes_pending(confirmed):
    controller, coordinator, client, receive, _ = await bed()
    records = tuple(codec.raw(41, codec.custom_schedule(2, status, 0, 10, 0)) for status in (2, 1, 0))
    with virtual_clock():
        for record in records:
            await controller.publish((record,))
        if confirmed:
            receive(None, bytearray(codec.frame(5, bytes.fromhex("29000006020000000000"))))
        await asyncio.sleep(1.5)
        await asyncio.gather(*coordinator.background)

    assert frames(client) == [codec.publish((record,)).hex() for record in records] + (
        [] if confirmed else ["55aa00020000c6b5"]
    )


async def test_metadata_labels_only_publish_after_channel_authentication():
    controller, _, _, receive, state = await bed(authorized=False)
    data = b"\x01\x01\x03bed\x02\x02H2\x03\x05V1.20"
    packet = bytearray(codec.frame(1, data))
    receive(None, packet)
    assert all(state.get(key) is None for key in DEVICE_INFO)

    controller._authorized = True
    receive(None, packet)
    assert tuple(state[key] for key in DEVICE_INFO) == ("bed", "H2", "1.20")
    controller.on_disconnect()
    assert all(state.get(key) is None for key in DEVICE_INFO)


@pytest.mark.parametrize(("size", "available"), [(6, 0), (9, 0), (10, 1), (13, 1), (14, 2), (18, 3), (24, 4)])
def test_current_custom_schedule_retains_complete_blocks_and_defaults_missing_ones(size, available):
    custom = bytes.fromhex("0202020a1e00017f01020103020f010502140164ff00100a")
    row, = schedules.parse_schedule(custom[:size], current=True).schedules
    assert (row.task, row.enabled, row.repeat, row.hour, row.minute) == (
        (2, True, 2, 10, 30) if available else (1, False, 0, 0, 0)
    )
    assert row.actions == schedules.CustomActions(
        position=available >= 1,
        massage=available >= 1,
        head=codec.Massage(True, 3, 2, 15) if available >= 2 else codec.Massage(),
        legs=codec.Massage(True, 5, 2, 20) if available >= 3 else codec.Massage(),
        light=(codec.Light(True, 100, 255, 0, 16, 10) if available >= 4
               else codec.Light(False, 100, 255, 255, 255)),
    )


@pytest.mark.parametrize(("program", "mode", "raw", "next_task"), [
    ("0b", 11, None, False),
    ("0b", 11, None, True),
    ("2101000101000000000000000000", 33, "2101000101000000000000000000", True),
    ("210100018101a10201ff", 33, "210100018101a10201ff", True),
    ("ffff", 255, "ffff", True),
    ("63", 99, "63", False),
    ("63ff", 99, "63ff", False),
    ("0bff", 11, "0bff", False),
])
async def test_current_dp41_boundaries_reach_schedule_state_over_cmd05(program, mode, raw, next_task):
    controller, _, _, receive, state = await bed(current=True)
    record = "0102000a1e01" + program
    if next_task:
        record += "0202000b1e00" + "00" * 18
    packet = codec.frame(5, bytes.fromhex(f"2900{len(record) // 2:04x}{record}"))
    receive(None, bytearray(packet))
    assert [row["task"] for row in state[SCHEDULES]] == ([1, 2] if next_task else [1])
    assert controller.protocol_diagnostics["schedules"][0]["actions"] == {"mode": mode, "program": raw}

    receive(None, bytearray(codec.frame(5, codec.number(41, 255).encode())))
    assert state[SCHEDULE_COUNT] == (2 if next_task else 1)
    receive(None, bytearray(codec.frame(5, codec.number(41, 1).encode())))
    assert state[SCHEDULE_COUNT] == int(next_task)
    receive(None, bytearray(codec.frame(5, bytes.fromhex("29000006ff0000000000"))))
    assert state[SCHEDULE_COUNT] == 0


@pytest.mark.parametrize("outcome", ["reply", "cache", "full_without_task", "empty", "disconnect", "failure", "edit"])
async def test_current_delete_fallback_only_queries_unconfirmed_success_on_original_link(outcome):
    controller, coordinator, client, receive, state = await bed(current=True)
    record = codec.custom_schedule(2, 2, 0, 10, 0)
    if outcome == "full_without_task":
        async def query(_characteristic, packet, **_kwargs):
            if packet == codec.frame(2):
                fields = [codec.enumeration(9, 0), codec.boolean(30, False),
                          *(codec.number(dp, 20) for dp in controller.axes)]
                receive(None, bytearray(codec.frame(5, b"".join(field.encode() for field in fields))))

        client.write_gatt_char.side_effect = query
    if outcome in ("cache", "reply", "full_without_task"):
        receive(None, bytearray(codec.frame(5, codec.raw(41, record).encode())))
    edit = outcome == "edit"
    sent = codec.raw(41, record if edit else codec.custom_schedule(2, 0, 0, 10, 0))
    with virtual_clock():
        if outcome == "failure":
            client.write_gatt_char.side_effect = BleakError("Write failed")
            with pytest.raises(BleakError):
                await controller.publish((sent,))
        else:
            await controller.publish((sent,))
            if outcome == "reply":
                receive(None, bytearray(codec.frame(5, bytes.fromhex("29000006020000000000"))))
            elif outcome == "disconnect":
                controller.on_disconnect()
                await controller.start_notify()
                controller._authorized = True
        await asyncio.sleep(0.999)
        coordinator.async_execute_controller_query.assert_not_awaited()
        await asyncio.sleep(0.002)
        await asyncio.gather(*coordinator.background)

    expected = [codec.publish((sent,)).hex()] * (3 if outcome == "failure" else 1)
    if outcome in ("cache", "empty", "full_without_task"):
        expected.append("55aa00020000c6b5")
    assert frames(client) == expected
    if outcome == "cache":
        assert state[SCHEDULE_COUNT] == 1  # The latest cached report still contains the task.
        receive(None, bytearray(codec.frame(5, codec.raw(41, bytes(0)).encode())))
        assert state[SCHEDULE_COUNT] == 0
    elif outcome in ("empty", "reply", "full_without_task"):
        assert state[SCHEDULE_COUNT] == 0


async def test_late_schedule_edit_reply_cannot_consume_pending_delete():
    controller, coordinator, client, receive, state = await bed(current=True)
    first = codec.custom_schedule(1, 2, 0, 8, 0)
    second = codec.custom_schedule(2, 2, 0, 9, 0)
    edit = codec.raw(41, codec.custom_schedule(2, 1, 0, 10, 0))
    edit_first = codec.raw(41, codec.custom_schedule(1, 1, 0, 11, 0))
    delete = codec.raw(41, codec.custom_schedule(2, 0, 0, 10, 0))

    def report(*entries):
        receive(None, bytearray(codec.frame(5, b"".join(entry.encode() for entry in entries))))

    async def reply_to_query(_characteristic, packet, **_kwargs):
        if packet == bytes.fromhex("55aa00020000c6b5"):
            # A second partial edit can arrive even while the query is in flight.
            report(edit)
            assert [row["task"] for row in state[SCHEDULES]] == [1, 2]
            asyncio.get_running_loop().call_later(
                0.05, report, codec.raw(41, first), codec.enumeration(9, 0),
                codec.boolean(30, False), *(codec.number(dp, 20) for dp in controller.axes),
            )

    client.write_gatt_char.side_effect = reply_to_query
    with virtual_clock():
        report(codec.raw(41, first + second))
        await controller.publish((edit,))
        await controller.publish((edit_first,))
        await controller.publish((delete,))
        await asyncio.sleep(0.5)
        report(edit)
        assert [row["task"] for row in state[SCHEDULES]] == [1, 2]
        coordinator.async_execute_controller_query.assert_not_awaited()
        await asyncio.sleep(0.51)
        await asyncio.gather(*coordinator.background)

    assert frames(client) == [codec.publish((dp,)).hex() for dp in (edit, edit_first, delete)] + ["55aa00020000c6b5"]
    assert [row["task"] for row in state[SCHEDULES]] == [1]

    third = codec.raw(41, codec.custom_schedule(3, 2, 0, 12, 0))
    await controller.publish((third,))
    report(third)
    report(edit_first)
    assert [row["task"] for row in state[SCHEDULES]] == [1, 3]


@pytest.mark.parametrize("fresh_snapshot", [False, True], ids=["expiry", "full-state"])
async def test_confirmed_delete_does_not_indefinitely_hide_a_new_report(fresh_snapshot):
    controller, _, client, receive, state = await bed(current=True)
    save = codec.raw(41, codec.custom_schedule(2, 2, 0, 10, 0))

    def report(*entries):
        receive(None, bytearray(codec.frame(5, b"".join(entry.encode() for entry in entries))))

    async def query(_characteristic, packet, **_kwargs):
        if packet == codec.frame(2):
            report(save, codec.enumeration(9, 0), codec.boolean(30, False),
                   *(codec.number(dp, 25) for dp in controller.axes))

    with virtual_clock():
        report(save)
        report(codec.number(41, 2))
        report(save)
        assert state[SCHEDULE_COUNT] == 0
        if fresh_snapshot:
            client.write_gatt_char.side_effect = query
            await controller.refresh_state()
        else:
            await asyncio.sleep(5.01)
            report(save)
        assert [row["task"] for row in state[SCHEDULES]] == [2]


@pytest.mark.parametrize(("packet", "mode", "expected"), [
    (
        "55aa0005000d3c00000931020096035503cbff5300", 49,
        (codec.Segment(150, None, codec.ProgramVibration(3, 12, 11), None, 3),),
    ),
    (
        "55aa000500113c00000d0301000a04002b010203040501ed02", 3,
        (codec.Segment(10, None, None, None, 4),),
    ),
    (
        "55aa000500123c00000e3201003c8002210502aabb9900006d98", 50,
        (codec.Segment(60, None, None, None, 128),),
    ),
    (
        "55aa0005001a3c0000160301000905ea077f3c112233aabb240125010203012d1708", 3,
        (codec.Segment(9, codec.ProgramMotor(7, 0, 60, (17, 34, 51)), None,
                       codec.ProgramLight(False, True, 1, 37, (1, 2, 3), 301), 5),),
    ),
    ("55aa000500053c00000131a060", 0, ()),
    ("55aa000500093c000005310106e407a634", 49, ()),
])
async def test_current_dp60_fixed_children_and_short_records_reach_diagnostics(packet, mode, expected):
    controller, _, _, receive, _ = await bed(current=True)
    receive(None, bytearray.fromhex(packet))
    assert controller.protocol_diagnostics["program"] == {
        "mode": mode, "segments": [asdict(segment) for segment in expected],
    }
    controller.on_disconnect()
    receive(None, bytearray.fromhex(packet))
    assert "program" not in controller.protocol_diagnostics


@pytest.mark.parametrize(("packet", "decoded"), [
    ("55aa000500043d0000009d4c", codec.PlaybackReport(0, 0, 0)),
    ("55aa000500053d0000010b73dd", codec.PlaybackReport(11, 0, 0)),
    ("55aa000500063d0000020b0298f1", codec.PlaybackReport(11, 2, 0)),
    ("55aa000500073d0000030b027f54d8", codec.PlaybackReport(11, 2, 0)),
    ("55aa000500083d0000040b0201020b00", codec.PlaybackReport(11, 2, 258)),
])
def test_current_dp61_feedback_fields_default_independently(packet, decoded):
    frame = codec.parse_frame(bytes.fromhex(packet))
    assert frame is not None
    value = codec.parse_dps(frame.payload)[61]
    assert isinstance(value, bytes)
    assert codec.parse_playback(value) == decoded


def test_current_diy_schedule_records_keep_fixed_and_tlv_program_bytes():
    fixed = "3102003c0700030218251309aabb02a4122d5a112233012c00050000"
    tlv = "3201003c8002210502aabb990000"
    for args, data, expected in (
        ((2, 2, 170, 7, 48), fixed, "55aa00040026290000220202aa073001" + fixed + "20a5"),
        ((4, 2, 84, 20, 21), tlv, "55aa0004001829000014040254141501" + tlv + "566c"),
    ):
        record = schedules.DiyMetadata(None, 0, data).encode(*args)
        assert codec.publish((codec.raw(41, record),)).hex() == expected
        parsed, = schedules.parse_schedule(record, current=True).schedules
        assert parsed.actions == schedules.DiyAction(bytes.fromhex(data)[0], bytes.fromhex(data))


async def test_current_dp41_noncanonical_custom_feedback_keeps_unsigned_fields():
    controller, _, _, receive, state = await bed(current=True)
    receive(None, bytearray.fromhex(
        "55aa0005001c290000180403ff1b490002fe800101c7fffe02090202024d2564f1c54e9c",
    ))
    assert state[SCHEDULES] == [{
        "task": 4, "enabled": False, "time": "27:73", "weekdays": [
            "sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday",
        ], "kind": "custom",
        "position": False, "scene": "none", "massage": False, "sync_massage": True,
        "head": {"on": True, "intensity": 199, "mode": "wave", "minutes": 254},
        "legs": {"on": False, "intensity": 9, "mode": "continuous", "minutes": 2},
        "light": {"on": False, "brightness": 77, "red": 37, "green": 100, "blue": 241, "minutes": 197},
    }]
    assert controller.reported_schedule(4).repeat == 255
