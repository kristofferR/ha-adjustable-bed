"""Independently check the two BANVILLE receivers, readback and leased STOP."""

from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.banville import Banville, build

SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
P1_QUERY = "00c0"
P2_QUERY = "2a000003810101"
P1_ENABLE = "0705ff05062a00010100"
P2_ENABLE = "aa000003020801ff060116110001"
P2_MASSAGE = "aa000003020801ff080105230000"
P1_DISABLE = "07050000000000000000"
P2_DISABLE = "aa00000302080100000000000000"
P1_ALARM_REPORT = "a50c0000ff062a05000100"
P2_ALARM_REPORT = "2a000003810001ff0616110101"
MFP_QUERY = "2a000005810901ffff00002225124b"
MFP_REPORTS = ("2a000005810e00010000000002", "2a000005810e01010000000002")
LIGHT_QUERY = "2a0000048100"


def _writes(timeline: wire_contract.Timeline, name: str) -> list[wire_contract.Operation]:
    ops = [op for op in timeline.operations if op.command == name and not isinstance(op.kind, str)]
    assert all(op.characteristic == TX and op.kind is False for op in ops)
    return ops


@pytest.mark.parametrize(("driver", "clock", "offset", "write", "query", "report"), [
    ("p1", "07047e0b0202132531", 0, P1_ENABLE, P1_QUERY, P1_ALARM_REPORT),
    ("p2", "aa00000301081a0c0203132531fd", -3, P2_ENABLE, P2_QUERY, P2_ALARM_REPORT),
])
def test_frozen_clock_alarm_and_altered_fields(
    driver: str, clock: str, offset: int, write: str, query: str, report: str,
) -> None:
    bed, notify = Banville(driver, "4"), Mock()

    def send(packet: str) -> None:
        bed.respond("write", TX, bytes.fromhex(packet), 0, notify)

    bed.respond("subscribe", RX, b"", 0, notify)
    send(clock)
    assert bed.clock == (datetime(2026, 12, 2, 19, 37, 49), offset)
    weekday = 5 if driver == "p1" else 9
    bad_clock = bytearray.fromhex(clock)
    bad_clock[weekday] += 1
    with pytest.raises(ValueError, match="weekday"):
        send(bad_clock.hex())
    send(write)
    notify.assert_not_called()
    with pytest.raises(ValueError, match="invalid BANVILLE alarm fields"):
        send(write.replace("ff", "7f", 1))
    send(query)
    notify.assert_called_once_with(RX, bytes.fromhex(report))


def test_product_masks_and_wake_modes_follow_explicit_layout() -> None:
    gatt = {"services": {SERVICE: [TX, RX]},
            "properties": {TX: ["write-without-response"], RX: ["notify"]}}
    # Intentionally misleading scenario label. The fifth-motor feet and
    # combined-tilt masks both differ from the four-motor fallback's masks.
    split = build(Route("banville", "p2_5", "banville:p1_unknown", gatt, {}))
    fallback = build(Route("banville", "p2_unknown", "banville:p2_5", gatt, {}))
    assert split and fallback
    assert isinstance(split.bed, Banville) and isinstance(fallback.bed, Banville)
    notify = Mock()
    split.bed.respond("subscribe", RX, b"", 0, notify)
    fallback.bed.respond("subscribe", RX, b"", 0, notify)

    for vector, mask in (("aa000001010450000000", 0x50), ("aa000001010400010000", 0x100)):
        packet = bytes.fromhex(vector)
        split.bed.respond("write", TX, packet, 0, notify)
        assert split.bed.active_motion == mask
        with pytest.raises(ValueError, match="unexpected BANVILLE frame"):
            fallback.bed.respond("write", TX, packet, 0, notify)
        assert fallback.bed.active_motion == 0
    with pytest.raises(ValueError, match="invalid BANVILLE alarm fields"):
        split.bed.respond("write", TX, bytes.fromhex(P2_MASSAGE), 0, notify)
    split.bed.respond("write", TX, bytes.fromhex("aa000001010400000000"), 100, notify)
    assert split.bed.active_motion == 0
    notify.assert_not_called()


@pytest.mark.parametrize("instant", [0, 1])
def test_full_capture_clock_alarm_and_both_lease_endings(instant: int) -> None:
    data = wire_store.load(family="banville")
    assert len(data["scenarios"]) == 6
    for case in data["scenarios"].values():
        wire_store.require_full(case)
        variant = case["info"]["setup"]["protocol_variant"]
        p2 = variant.startswith("p2_")
        timeline = wire_contract.timeline(case, data["chars"], instant)

        start_clock = (
            ("aa00000301081a01020503040500", "aa00000301081a07100402133805") if p2
            else ("07047e000204030405", "07047e061003021338")
        )[instant]
        connect = _writes(timeline, "connect")
        clock_write = connect[2 if p2 else 0]
        assert (clock_write.at_ms, clock_write.payload.hex()) == (300, start_clock)
        assert timeline.operations[0] == (0, "connect", RX, "notify", b"")
        if p2:
            assert [(op.at_ms, op.payload.hex()) for op in connect[:2]] == [(0, MFP_QUERY), (7, MFP_QUERY)]
            assert [tuple(row[2:5]) for row in timeline.device[:2]] == [
                ("notify", RX, packet) for packet in MFP_REPORTS
            ]
        [sync] = _writes(timeline, "sync_clock")
        local_start = (datetime(2026, 1, 2, 3, 4, 5), datetime(2026, 7, 16, 2, 19, 56))[instant]
        wall = local_start + timedelta(milliseconds=sync.at_ms)
        expected_clock = bytearray.fromhex(start_clock)
        hour_index = 10 if p2 else 6
        expected_clock[hour_index:hour_index + 3] = bytes((wall.hour, wall.minute, wall.second))
        assert sync.payload == expected_clock

        query = P2_QUERY if p2 else P1_QUERY
        alarm_transactions = [
            ("enable", P2_ENABLE if p2 else P1_ENABLE, P2_ALARM_REPORT if p2 else P1_ALARM_REPORT,
             "22:17" if p2 else "06:42", 6 if p2 else 5, int(p2)),
        ]
        if variant.endswith(("_3", "_4", "_unknown")):
            alarm_transactions.append((
                "massage", P2_MASSAGE if p2 else "0705ff08052300010100",
                "2a000003810001ff0805230100" if p2 else "a50c0000ff052308000100", "05:35", 8, 0,
            ))
        alarm_transactions.append((
            "disable", P2_DISABLE if p2 else P1_DISABLE,
            "2a000003810001000000000000" if p2 else "a50c000000000000000000", None, 0, 0,
        ))
        for name, packet, reply, wall_time, wake, soft in alarm_transactions:
            program, read = _writes(timeline, f"alarm:{name}")
            assert (program.payload.hex(), read.payload.hex(), read.at_ms - program.at_ms) == (
                packet, query, 307,
            )
            [(event_index, event)] = [
                (i, wire) for i, wire in enumerate(timeline.device, 1)
                if timeline.operations[wire[1] - 1] == read
            ]
            assert event[2:5] == ["notify", RX, reply]
            published = [row[2:] for row in timeline.published if row[1] == event_index]
            enabled = wall_time is not None
            assert published[:2] == [
                ["state", "banville_alarm_enabled", enabled],
                ["state", "banville_alarm_time", wall_time],
            ]
            [[_, _, alarm]] = published[2:]
            assert (alarm["wake"], alarm["soft"], alarm["week"]) == (wake, soft, 0xFF if enabled else 0)

        movement = "aa000001010402000000" if p2 else "05020000000200"
        stop = "aa000001010400000000" if p2 else "05020000000000"
        for name, end, stop_offsets in (
            ("lease:expire", 2000, [2000, 2100]),
            ("lease:stop", 1375, [1375, 1475, 1482, 1582]),
        ):
            held = _writes(timeline, name)
            assert [(op.at_ms - held[0].at_ms, op.payload.hex()) for op in held] == [
                *((offset, movement) for offset in range(0, end, 200)),
                *((offset, stop) for offset in stop_offsets),
            ]
            outcome = case["commands"][name]
            assert outcome["ended_ms"] == end
            assert outcome["call"]["renew_after_ms"] == 900


def test_status_and_light_publications_follow_the_receiver() -> None:
    data = wire_store.load(family="banville")
    cases = data["scenarios"]
    p1 = wire_contract.timeline(cases["banville:p1_3"], data["chars"], 0)
    p2 = wire_contract.timeline(cases["banville:p2_4"], data["chars"], 0)

    def state(timeline: wire_contract.Timeline, command: str, key: str) -> list:
        events = {
            i for i, event in enumerate(timeline.device, 1)
            if timeline.operations[event[1] - 1].command == command
        }
        return [value for _, event, _, name, value in timeline.published if event in events and name == key]

    assert state(p1, "button:banville_refresh", "status") == [{
        "raw_pair_4_5": 600, "massage_timer_index": 2, "mapped_16": 2, "status_14": 14, "status_15": 15,
    }]
    assert state(p1, "button:banville_massage_timer", "massage_timer") == [30]
    assert state(p2, "button:banville_refresh", "status") == [{"status_6": 6, "status_8": 8, "status_11": 11}]
    assert state(p2, "lights_toggle", "under_bed_lights_on") == [True, False, False]
    assert state(p2, "lights_on", "under_bed_lights_on") == [False, True, True]
    assert [op.payload.hex() for op in p2.operations if op.command == "lights_toggle"] == [
        LIGHT_QUERY, "aa0000040106020004030201", LIGHT_QUERY,
    ]
    for action, index in (("timer", "03"), ("pattern", "01"), ("foot", "03"), ("head", "00")):
        assert [op.payload.hex() for op in p2.operations if op.command == f"button:banville_massage_{action}"] == [
            "2a000002810103", f"aa0000020101{index}", "2a000002810103",
        ]
