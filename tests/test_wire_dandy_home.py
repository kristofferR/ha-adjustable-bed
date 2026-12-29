"""DANDY HOME motion and corrected RECHECK alarm vectors."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds.dandy_home import DandyHome, Dialect

TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
STOP = "05020000000000"
ALARM_REFUSAL = "Contract Test Bed does not support alarm status for this receiver."
BOX_SLOT_ZERO_CLEAR = "aa000003020700000000000000"


@dataclass(frozen=True)
class AlarmVectors:
    query: str
    clock: str
    sync_at_both_instants: tuple[str, str]
    once_tuesday: tuple[str, str]
    once_at_both_instants: tuple[str, str]
    repeat_mon_wed_fri: tuple[str, str]
    repeat_tue_thu_sat: tuple[str, str]
    clear: tuple[str, str]
    settle_ms: int


VECTORS: dict[Dialect, AlarmVectors] = {
    "version_6": AlarmVectors(
        query="e28003009a",
        clock="e780017e0b03050709f6",
        sync_at_both_instants=("e780017e000203041ff1", "e780017e0610021416d7"),
        once_tuesday=("ed80030625040e000000000000000052", "ed80030625040e000000000000000052"),
        once_at_both_instants=(
            "ed80030625200e000000000000000036",
            "ed80030625100e000000000000000046",
        ),
        repeat_mon_wed_fri=("ed80030625aa110000000000000000a9", "ed80030625aa110000000000000000a9"),
        repeat_tue_thu_sat=("ed80030625d41100000000000000007f", "ed80030625d41100000000000000007f"),
        clear=("ed80030000000000000000000000008f", "ed80030000000000000000000000008f"),
        settle_ms=2700,
    ),
    "box_info": AlarmVectors(
        query="2a000003810101",
        clock="aa00000301071a0c0304050709",
        sync_at_both_instants=("aa00000301071a01020503041f", "aa00000301071a071004021416"),
        once_tuesday=("aa000003020701040201062500", "2a000003810001040201062500"),
        once_at_both_instants=("aa000003020701200201062500", "aa000003020701100201062500"),
        repeat_mon_wed_fri=("aa000003020701aa0501062500", "2a000003810001aa0501062500"),
        repeat_tue_thu_sat=("aa000003020701d40501062500", "2a000003810001d40501062500"),
        clear=("aa000003020701000000000000", "2a000003810001000000000000"),
        settle_ms=1000,
    ),
    "legacy": AlarmVectors(
        query="00c0",
        clock="07041a0c0304050709",
        sync_at_both_instants=("07041a01020503041f", "07041a071004021416"),
        once_tuesday=("070504020625000100", "a50c0000040206250001"),
        once_at_both_instants=("070520020625000100", "070510020625000100"),
        repeat_mon_wed_fri=("0705aa050625000100", "a50c0000aa0506250001"),
        repeat_tue_thu_sat=("0705d4050625000100", "a50c0000d40506250001"),
        clear=("070500000000000000", "a50c0000000000000000"),
        settle_ms=300,
    ),
}


@pytest.fixture
def snapshot() -> wire_store.Snapshot:
    return wire_store.load(family="dandy_home")


def _receiver(dialect: Dialect) -> tuple[DandyHome, Mock, Callable[[str], None]]:
    bed, notify = DandyHome(dialect), Mock()

    def send(packet: str) -> None:
        bed.respond("write", TX, bytes.fromhex(packet), 0, notify)

    return bed, notify, send


@pytest.mark.parametrize("dialect", VECTORS)
def test_receiver_accepts_exact_tuesday_one_shot_and_confirmed_clear(dialect: Dialect) -> None:
    bed, notify, send = _receiver(dialect)
    v = VECTORS[dialect]
    with pytest.raises(ValueError, match="without RX subscription"):
        send(v.query)
    bed.respond("subscribe", RX, b"", 0, notify)
    send(v.query)
    notify.assert_called_once_with(RX, bytes.fromhex(v.clear[1]))
    send(v.clock)
    assert bed.clock == datetime(2026, 12, 3, 5, 7, 9)
    send(v.once_tuesday[0])
    assert notify.call_count == 1
    send(v.query)
    notify.assert_called_with(RX, bytes.fromhex(v.once_tuesday[1]))
    if dialect == "box_info":
        with pytest.raises(ValueError, match="unexpected DANDY HOME box_info packet"):
            send(BOX_SLOT_ZERO_CLEAR)
        send(v.query)
        notify.assert_called_with(RX, bytes.fromhex(v.once_tuesday[1]))
    send(v.clear[0])
    send(v.query)
    notify.assert_called_with(RX, bytes.fromhex(v.clear[1]))


def test_receiver_tracks_partial_release_and_rejects_bad_version_6_writes() -> None:
    bed, notify, send = _receiver("version_6")
    v = VECTORS["version_6"]
    bed.respond("subscribe", RX, b"", 0, notify)
    send("05020000000500")  # Main back plus legs.
    assert bed.motion == 5
    send("05020000000400")  # Partial release leaves only legs moving.
    assert bed.motion == 4
    with pytest.raises(ValueError, match="active movement"):
        send(v.query)
    send(STOP)
    assert bed.motion == 0
    notify.assert_not_called()

    with pytest.raises(ValueError, match="checksum"):
        send("ed80030625aa110000000000000000a8")
    with pytest.raises(ValueError, match="invalid DANDY HOME version_6 schedule"):
        send("ed800306252a11000000000000000029")  # Valid checksum, invalid multi-day one-shot.
    send(v.repeat_mon_wed_fri[0])
    send(v.query)
    notify.assert_called_once_with(RX, bytes.fromhex(v.repeat_mon_wed_fri[1]))


def _traffic(timeline: wire_contract.Timeline, name: str) -> list[wire_contract.Operation]:
    return [op for op in timeline.operations if op.command == name and isinstance(op.kind, bool)]


def _alarm_writes(timeline: wire_contract.Timeline, name: str) -> list[wire_contract.Operation]:
    writes = _traffic(timeline, name)
    assert all((op.characteristic, op.kind) == (TX, True) for op in writes)
    return writes


@pytest.mark.parametrize("dialect", VECTORS)
@pytest.mark.parametrize("instant", [0, 1])
def test_alarm_wire_order_and_published_days(
    snapshot: wire_store.Snapshot, dialect: Dialect, instant: int
) -> None:
    v = VECTORS[dialect]
    sid = "dandy_home" if dialect == "version_6" else f"dandy_home:{dialect}"
    case = snapshot["scenarios"][sid]
    assert case["info"]["time_controls"] == ["clock", "alarm"]
    timeline = wire_contract.timeline(case, snapshot["chars"], instant)
    assert [op.payload.hex() for op in _alarm_writes(timeline, "sync_clock")] == [
        v.query,
        v.sync_at_both_instants[instant],
    ]
    assert [
        op.payload.hex() for op in _alarm_writes(timeline, "button:dandy_home_alarm_status_refresh")
    ] == [
        v.query,
    ]

    replies: dict[str, str] = {}
    repeats = 2 if dialect == "version_6" else 1
    for name, frame, reply in (
        ("alarm:once", v.once_at_both_instants[instant], None),
        ("alarm:repeat", *v.repeat_mon_wed_fri),
        ("alarm:repeat_tue_thu_sat", *v.repeat_tue_thu_sat),
    ):
        query, clock, *table, verify = _alarm_writes(timeline, name)
        assert query.payload.hex() == verify.payload.hex() == v.query
        time_suffix = 8 if dialect == "version_6" else 6
        assert clock.payload.hex()[:-time_suffix] == v.sync_at_both_instants[instant][:-time_suffix]
        assert len(table) == repeats
        assert all(op.payload.hex() == frame for op in table)
        assert [op.at_ms - clock.at_ms for op in table] == [307 * i for i in range(1, repeats + 1)]
        assert verify.at_ms - table[-1].at_ms == v.settle_ms + 7
        if reply is not None:
            replies[name] = reply

    assert [op.payload.hex() for op in _alarm_writes(timeline, "alarm:clear")] == [
        v.query,
        *[v.clear[0]] * repeats,
        v.query,
    ]
    replies["alarm:clear"] = v.clear[1]
    received = {}
    for _, trigger, kind, uuid, payload, *_ in timeline.device:
        if kind == "notify":
            request = timeline.operations[trigger - 1]
            assert (uuid, request.characteristic, request.kind, request.payload.hex()) == (
                RX,
                TX,
                True,
                v.query,
            )
            received[request.command] = payload
    assert {name: received[name] for name in replies} == replies

    once_code, repeat_code = (14, 17) if dialect == "version_6" else (2, 5)
    once_day = 0x20 if instant == 0 else 0x10  # Local Friday in UTC and Thursday in Kathmandu.
    statuses = [
        (0, None),
        (0, None),
        (once_day, once_code),
        (0xAA, repeat_code),
        (0xD4, repeat_code),
        (0, None),
    ]
    assert [(kind, key, state) for _, _, kind, key, state in timeline.published if kind == "diagnostic"] == [
        (
            "diagnostic",
            "alarm_status",
            {
                "day_mask": days,
                "position_code": code,
                "secondary_data_present": False,
                "time": "06:37" if days else None,
            },
        )
        for days, code in statuses
    ]


@pytest.mark.parametrize("instant", [0, 1])
def test_unknown_preset_readback_and_explicit_clear(snapshot: wire_store.Snapshot, instant: int) -> None:
    case = snapshot["scenarios"]["dandy_home:unknown_preset"]
    timeline = wire_contract.timeline(case, snapshot["chars"], instant)
    query, clear = VECTORS["version_6"].query, VECTORS["version_6"].clear[0]
    assert [op.payload.hex() for op in _alarm_writes(timeline, "alarm:clear_observed")] == [
        query, clear, clear, query,
    ]
    notify = [
        payload for _, trigger, kind, _, payload, *_ in timeline.device
        if kind == "notify" and timeline.operations[trigger - 1].command == "alarm:clear_observed"
    ]
    assert notify == ["ed8003061eaa3e000000000000000083", clear]
    assert next(value for _, _, _, key, value in timeline.published if key == "alarm_wake_position") == "unknown"
    readback = [value for _, _, kind, key, value in timeline.published if kind == "diagnostic" and key == "alarm_status"]
    assert [entry["position_code"] for entry in readback[:3]] == [62, 62, None]


def test_writer_only_route_keeps_motion_and_records_exact_time_refusals(
    snapshot: wire_store.Snapshot,
) -> None:
    case = snapshot["scenarios"]["dandy_home:writer_only"]
    assert case["info"]["time_controls"] == []
    for name in ("sync_clock", "alarm:repeat"):
        row = case["commands"][name]
        assert (row["status"], row["error"], row["detail"], row["writes"]) == (
            "error",
            "ServiceValidationError",
            ALARM_REFUSAL,
            [],
        )
        assert row["intended"]
    for instant in (0, 1):
        timeline = wire_contract.timeline(case, snapshot["chars"], instant)
        assert not timeline.device
        move = _traffic(timeline, "back_up")
        assert [(op.at_ms - move[0].at_ms, op.kind, op.payload.hex()) for op in move] == [
            (0, False, "05020000000100"),
            *((offset, False, STOP) for offset in (300, 360, 450)),
        ]


@pytest.mark.parametrize("instant", [0, 1])
def test_leases_keep_moving_until_expiry_and_stop_without_an_extra_burst(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    for sid, case in snapshot["scenarios"].items():
        wire_store.require_full(case)
        timeline = wire_contract.timeline(case, snapshot["chars"], instant)
        for end, elapsed, count in (("expire", 2000, 7), ("stop", 1375, 5)):
            name = f"lease:{end}"
            row = case["commands"][name]
            assert (row["ended_ms"], row["before_release"]) == (elapsed, count)
            held = _traffic(timeline, name)
            assert [
                (op.at_ms - held[0].at_ms, op.characteristic, op.kind, op.payload.hex())
                for op in held
            ] == [
                *((300 * tick, TX, False, "05020000000200") for tick in range(count)),
                *(
                    (elapsed + offset, TX, offset == 150 and sid != "dandy_home:writer_only", STOP)
                    for offset in (0, 60, 150)
                ),
            ]


@pytest.mark.parametrize("instant", [0, 1])
def test_link_loss_ends_old_motion_and_rebinds_alarm_and_motion(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    case = snapshot["scenarios"]["dandy_home"]
    timeline = wire_contract.timeline(case, snapshot["chars"], instant)
    assert [op.payload.hex() for op in _traffic(timeline, "fault:link_loss")] == ["05020000000100"]
    assert [event[-1] for event in timeline.device if event[2] == "disconnect"] == ["link_loss"]
    assert case["commands"]["reconnect:fault:link_loss"]["handles"] == [[258, TX], [259, RX]]
    assert (
        _alarm_writes(timeline, "reconnect:fault:link_loss")[0].payload.hex()
        == VECTORS["version_6"].query
    )
    assert [op.payload.hex() for op in _traffic(timeline, "after_reconnect:back_up")] == [
        "05020000000100",
        STOP,
        STOP,
        STOP,
    ]


async def test_replay_rejects_a_valid_reply_that_loses_the_repeating_bit(
    snapshot: wire_store.Snapshot,
) -> None:
    sid = "dandy_home"
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    recorded = snapshot["scenarios"][sid]["info"]["device"]
    repeat_reply = next(
        row for row in recorded if row[4] == VECTORS["version_6"].repeat_mon_wed_fri[1]
    )
    repeat_reply[4] = "ed800306252a11000000000000000029"
    failures = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert "alarm:repeat" in failures[sid]
