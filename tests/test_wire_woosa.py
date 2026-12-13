"""Woosa app literals and their effects in the standalone wire capture."""

from __future__ import annotations

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.woosa import Woosa, artifact_write, build

_FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
_BACK_DOWN = bytes.fromhex("ffffffff0500000004d6c3")  # V-C09
_STOP = bytes.fromhex("ffffffff0500000000d700")  # V-C07
_ALARM_SET = bytes.fromhex("ffffffff01000213010730000a010101015804")  # V-ALARM1
_ALARM_QUERY = bytes.fromhex("ffffffff01000a0b0f2104")  # V-C01
_ALARM_REPLY = bytes.fromhex("ffffffff010004130f0730000a01010101")  # V-ALARM-RX-87


def test_receiver_motion_and_alarm_vectors() -> None:
    recipe = build(Route("solace", "woosa", "irrelevant-label", {}, {}))
    assert recipe is not None
    bed = recipe.bed
    assert isinstance(bed, Woosa)
    assert build(Route("solace", "motion_flex", "solace:woosa", {}, {})) is None
    replies: list[tuple[str, bytes]] = []

    def write(frame: bytes, at: int = 0) -> None:
        bed.respond("write", _FFE1, frame, at, lambda uuid, data: replies.append((uuid, data)))

    with pytest.raises(ValueError, match="unknown Woosa frame"):
        write(bytes.fromhex("ffffffff05000000ffd700"))
    write(_BACK_DOWN, 7)
    assert bed.motion == (4, 7)
    with pytest.raises(ValueError, match="fixed trailer"):
        write(_STOP[:-1] + b"\x01", 300)
    assert bed.motion == (4, 7)
    write(_STOP, 400)
    write(_STOP, 407)
    assert bed.motion is None
    assert bed.last_stroke == (4, 393)
    assert replies == []

    write(_ALARM_QUERY)
    assert replies.pop() == (_FFE1, bytes.fromhex("ffffffff0100030b00"))
    write(_ALARM_SET)
    assert replies == []  # The subsequent query supplies readback.
    with pytest.raises(ValueError, match="additive checksum"):
        write(_ALARM_SET[:9] + b"\x08" + _ALARM_SET[10:])
    write(_ALARM_QUERY)
    assert replies.pop() == (_FFE1, _ALARM_REPLY)

    write(bytes.fromhex("ffffffff01000213a123590000010200013305"))  # V-ALARM3
    write(_ALARM_QUERY)
    assert replies == [(_FFE1, bytes.fromhex("ffffffff01000413012359000001020001"))]


@pytest.mark.parametrize(
    ("instant", "clock_hex"),
    [
        (0, "ffffffff01000111030406052601024a04"),  # Friday 03:04:06 UTC.
        (1, "ffffffff0100011102195704260716c804"),  # Thursday 02:19:57 Kathmandu.
    ],
)
def test_capture_clock_alarm_and_publications(instant: int, clock_hex: str) -> None:
    snapshot = wire_store.load(family="woosa")
    case = snapshot["scenarios"]["solace:woosa"]
    run = wire_contract.timeline(case, snapshot["chars"], instant)

    # The app owns both local-time writes. Startup sends the clock once.
    clock = [
        op for op in run.operations if op.payload.startswith(bytes.fromhex("ffffffff01000111"))
    ]
    assert [(op.at_ms, op.characteristic, op.kind, op.payload.hex()) for op in clock] == [
        (1021, _FFE1, True, clock_hex),
    ]
    alarm = [
        (i, op) for i, op in enumerate(run.operations, 1) if op.command == "alarm:enabled_0730"
    ]
    assert [(op.characteristic, op.kind, op.payload) for _, op in alarm] == [
        (_FFE1, True, _ALARM_SET),
        (_FFE1, True, _ALARM_QUERY),
    ]
    trigger, query = alarm[-1]
    event = [query.at_ms + 7, trigger, "notify", _FFE1, _ALARM_REPLY.hex(), 0]
    event_id = run.device.index(event) + 1
    assert {
        key: value
        for at, count, kind, key, value in run.published
        if at == event[0] and count == event_id and kind == "state"
    } == {
        "solace_alarm_enabled": True,
        "solace_alarm_time": "07:30",
        "solace_alarm_weekdays": "1,3",
        "solace_alarm_mode": "zero_g",
        "solace_alarm_massage": True,
        "solace_alarm_sound": "alarm",
    }

    assert not any(kind == "position" for _, _, kind, _, _ in run.published)
    for op in run.operations:
        if (op.kind is None or type(op.kind) is bool) and "expect" in case["commands"][op.command][
            "call"
        ]:
            assert artifact_write(op.payload), op

    massage = [op for op in run.operations if op.command == "massage:decrement_active_zones"]
    assert [op.payload.hex() for op in massage] == [
        "ffffffff050000005116fc",
        "ffffffff0500000055173f",  # V-C30, V-C34
        "ffffffff0500000011170c",
        "ffffffff050000001396cd",  # V-C16, V-C18
    ]
    for op, reply, key in zip(
        massage[-2:],
        ("ffffffff050000011e5698", "ffffffff05000002211678"),
        ("massage_head_intensity", "massage_foot_intensity"),
        strict=True,
    ):
        event = [op.at_ms + 7, run.operations.index(op) + 1, "notify", _FFE1, reply, 0]
        event_id = run.device.index(event) + 1
        assert [event[0], event_id, "state", key, 1] in run.published


@pytest.mark.parametrize("instant", [0, 1])
def test_capture_favourite_rejection_save_and_lease_release(instant: int) -> None:
    snapshot = wire_store.load(family="woosa")
    case = snapshot["scenarios"]["solace:woosa"]
    run = wire_contract.timeline(case, snapshot["chars"], instant)
    delta = case["info"]["second"]["commands"] if instant else {}
    commands = {**case["commands"], **delta}

    empty = commands["memory_recall_1"]
    assert empty["status"] == "error"
    assert empty["error"] == "ValueError"
    assert empty["detail"] == "The bed has no saved Favourite position yet. Save one first"
    assert "intended" in empty and not empty["writes"]
    assert {name for name, row in commands.items() if row.get("intended")} == {"memory_recall_1"}

    presence = next(event for event in run.device if event[4] == "ffffffff0306000a")
    reply_ms, trigger, _, _, _, _ = presence
    query = run.operations[trigger - 1]
    assert query.command == "memory_program_1"
    assert query.payload == bytes.fromhex("ffffffff03002800039f09")  # V-C05
    assert empty["at_ms"] < reply_ms < commands["memory_recall_after_save"]["at_ms"]
    assert [
        reply_ms,
        run.device.index(presence) + 1,
        "state",
        "solace_memory_1_selected",
        True,
    ] in (run.published)
    assert [op.payload for op in run.operations if op.command == "memory_recall_after_save"] == [
        _STOP,
        bytes.fromhex("ffffffff050000a10a2e97"),  # V-C55
    ]

    for end, elapsed in (("expire", 2000), ("stop", 1375)):
        name = f"lease:{end}"
        lease = commands[name]
        assert lease["call"]["mode"] == "latched"
        assert (lease["before_release"], lease["ended_ms"]) == (1, elapsed)
        expected = [(0, _BACK_DOWN), (elapsed, _STOP)]
        if end == "stop":
            expected.append((elapsed + 7, _STOP))
        writes = [op for op in run.operations if op.command == name]
        assert all(op.characteristic == _FFE1 and op.kind is True for op in writes)
        assert [(op.at_ms - lease["at_ms"], op.payload) for op in writes] == expected
