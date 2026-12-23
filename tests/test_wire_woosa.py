"""Woosa app literals and their effects in the standalone wire capture."""

from __future__ import annotations

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.woosa import Woosa, build
from tests.ff_frame_vectors import FROZEN_FRAMES

_SID = "solace:woosa"
_FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
_BACK_UP = bytes.fromhex("ffffffff05000000039701")
_BACK_DOWN = bytes.fromhex("ffffffff0500000004d6c3")  # V-C09
_STOP = bytes.fromhex("ffffffff0500000000d700")  # V-C07
_ALARM_SET = bytes.fromhex("ffffffff01000213010730000a010101015804")  # V-ALARM1
_ALARM_QUERY = bytes.fromhex("ffffffff01000a0b0f2104")  # V-C01
_ALARM_REPLY = bytes.fromhex("ffffffff010004130f0730000a01010101")  # V-ALARM-RX-87
_LIGHT_QUERY = bytes.fromhex("ffffffff050005ff23c728")  # V-C59


def test_timed_light_resumes_last_nonzero_level() -> None:
    bed = Woosa()
    replies: list[bytes] = []
    level = bytes.fromhex("ffffffff05000005239589")
    off = bytes.fromhex("ffffffff050000002396d9")
    for stop, start in [
        (bytes.fromhex("ffffffff050000004b9737"), bytes.fromhex("ffffffff050000001916ca")),
        (off, bytes.fromhex("ffffffff050000001a56cb")),
        (off, bytes.fromhex("ffffffff050000001b970b")),
    ]:
        for frame in (level, stop, _LIGHT_QUERY, start, _LIGHT_QUERY):
            bed.respond("write", _FFE1, frame, 0, lambda _, reply: replies.append(reply))
    assert replies == [off, level] * 3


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
    assert bed.motion == 4
    with pytest.raises(ValueError, match="fixed trailer"):
        write(_STOP[:-1] + b"\x01", 300)
    assert bed.motion == 4
    with pytest.raises(ValueError, match="missing Woosa release"):
        bed.respond("before", "-", b"", 399, lambda *_: None)
    write(_STOP, 400)
    write(_STOP, 407)
    assert bed.motion is None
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


_QUERIES = (
    "ffffffff03002800039f09",
    "ffffffff03001800039f06",
    "ffffffff03002000031ecb",
    "ffffffff03003800039ecc",
)


class Trace:
    def __init__(self, instant: int) -> None:
        snapshot = wire_store.load(family="woosa")
        case = snapshot["scenarios"][_SID]
        delta = case["info"]["second"]["commands"] if instant else {}
        self.rows = dict(wire_contract.ordered(case["commands"], delta))
        self.run = wire_contract.timeline(case, snapshot["chars"], instant)

    def writes(self, name: str) -> list[tuple[int, bytes]]:
        start = self.rows[name]["at_ms"]
        return [(op.at_ms - start, op.payload) for op in self.run.operations if op.command == name]

    def states(self, name: str, query: bytes, reply: bytes, link: int) -> dict:
        trigger, op = next(
            (index, op)
            for index, op in enumerate(self.run.operations, 1)
            if op.command == name
            and op.payload == query
            and (op.at_ms >= self.rows["reconnect:fault:link_loss"]["at_ms"]) == bool(link)
        )
        event = [op.at_ms + 7, trigger, "notify", _FFE1, reply.hex(), link]
        event_id = self.run.device.index(event) + 1
        return {
            key: value
            for at, ordinal, kind, key, value in self.run.published
            if at == event[0] and ordinal == event_id and kind == "state"
        }


@pytest.mark.parametrize(
    ("instant", "initial", "restored"),
    [
        (0, "ffffffff01000111030406052601024a04", "ffffffff01000111030558052601029d04"),
        (1, "ffffffff0100011102195704260716c804", "ffffffff0100011102214904260716c204"),
    ],
)
def test_startup_and_alarm_readback_across_links(instant: int, initial: str, restored: str) -> None:
    trace = Trace(instant)
    ops = trace.run.operations
    assert all(op.characteristic == _FFE1 for op in ops)
    assert [(op.command, op.kind, op.at_ms) for op in ops if op.kind is not True] == [
        ("connect", "notify", 0),
        ("reconnect:fault:link_loss", "notify", 112881),
    ]
    assert trace.rows["reconnect:fault:link_loss"]["handles"] == [[258, _FFE1]]
    assert [(op.at_ms, op.payload.hex()) for op in ops if op.command == "background"] == [
        (start + delay, literal)
        for start, clock in [(0, initial), (112881, restored)]
        for delay, literal in [
            (500, "ffffffff02000e0b001704"),
            (607, _QUERIES[0]),
            (914, _QUERIES[1]),
            (1021, clock),
            (1228, _QUERIES[2]),
            (1535, _ALARM_QUERY.hex()),
            (1542, _QUERIES[3]),
            (1549, _LIGHT_QUERY.hex()),
        ]
    ]
    # Exclude undeclared Solace probes. All 59 fixed requests, two alarm
    # examples and the two date-specific startup clocks remain.
    writes = {
        op.payload.hex()
        for op in ops
        if op.kind is True
        and (op.command == "background" or "expect" in trace.rows[op.command]["call"])
    }
    assert writes - FROZEN_FRAMES["woosa"] == {initial, restored}
    assert len({frame for frame in writes if len(frame) == 22}) == 59
    assert trace.writes("alarm:enabled_0730") == [(0, _ALARM_SET), (7, _ALARM_QUERY)]
    enabled = {
        "solace_alarm_enabled": True,
        "solace_alarm_time": "07:30",
        "solace_alarm_weekdays": "1,3",
        "solace_alarm_mode": "zero_g",
        "solace_alarm_massage": True,
        "solace_alarm_sound": "alarm",
    }
    assert trace.states("alarm:enabled_0730", _ALARM_QUERY, _ALARM_REPLY, 0) == enabled
    assert trace.states("background", _ALARM_QUERY, _ALARM_REPLY, 1) == enabled
    assert trace.states("background", _LIGHT_QUERY, bytes.fromhex("ffffffff0500000a239079"), 1) == {
        "woosa_light_candidate": 10,
    }
    assert trace.writes("alarm:disable") == [
        (0, bytes.fromhex("ffffffff01000213a10000000000030000b604")),
        (7, _ALARM_QUERY),
    ]
    assert trace.states(
        "alarm:disable", _ALARM_QUERY, bytes.fromhex("ffffffff01000413010000000000030000"), 1
    ) == {
        "solace_alarm_enabled": False,
        "solace_alarm_time": "00:00",
        "solace_alarm_weekdays": "",
        "solace_alarm_mode": "no_action",
        "solace_alarm_massage": False,
        "solace_alarm_sound": "none",
    }


@pytest.mark.parametrize("instant", [0, 1])
def test_latched_control_cleanup_and_link_loss(instant: int) -> None:
    trace = Trace(instant)
    assert not any(row[2] == "position" for row in trace.run.published)
    # A01/A02 can only be distinguished by the caller's release behavior.
    shared = bytes.fromhex("ffffffff0500000008d6c6")
    assert trace.writes("preset_flat") == [(0, shared)]
    assert trace.writes("legs_down") == [(0, shared), (5007, _STOP)]
    assert trace.writes("stop:legs_close") == [(0, shared), (300, _STOP), (307, _STOP)]
    for end, elapsed in (("expire", 2000), ("stop", 1375)):
        name = f"lease:{end}"
        lease = trace.rows[name]
        call = lease["call"]
        assert (call["mode"], call["duration_ms"], call["renew_after_ms"]) == ("latched", 1200, 800)
        assert (lease["before_release"], lease["ended_ms"]) == (1, elapsed)
        expected = [(0, _BACK_DOWN), (elapsed, _STOP)]
        if end == "stop":
            expected.append((elapsed + 7, _STOP))
        assert trace.writes(name) == expected
    fault = trace.rows["fault:link_loss"]
    assert trace.writes("fault:link_loss") == [(0, _BACK_UP)]
    assert [
        fault["at_ms"] + 300,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ] in trace.run.device
    assert (fault["status"], fault["error"], fault["elapsed_ms"]) == (
        "error",
        "BedNotConnectedError",
        5007,
    )
    assert trace.writes("after_reconnect:back_up") == [(0, _BACK_UP), (5007, _STOP)]


@pytest.mark.parametrize("instant", [0, 1])
def test_saved_presets_and_massage_reports(instant: int) -> None:
    trace = Trace(instant)
    assert {key for key, row in trace.rows.items() if row.get("intended")} == {
        "memory_recall_1",
        "fault:link_loss",
    }
    empty = trace.rows["memory_recall_1"]
    assert (empty["status"], empty["error"]) == ("error", "ValueError")
    assert empty["detail"] == "The bed has no saved Favourite position yet. Save one first"
    assert trace.writes("memory_recall_1") == []
    assert trace.writes("memory_program_1") == [
        (0, bytes.fromhex("ffffffff050000a00a2f07")),
        *((307 * i, bytes.fromhex(query)) for i, query in enumerate(_QUERIES, 1)),
    ]
    for name, link in (("memory_program_1", 0), ("background", 1)):
        state = trace.states(
            name, bytes.fromhex(_QUERIES[0]), bytes.fromhex("ffffffff0306000a"), link
        )
        assert state["solace_memory_1_selected"] is True
    for name, recall in [
        ("memory_recall_after_save", "a10a2e97"),
        ("after_reconnect:favourite", "a10a2e97"),
        ("button:woosa_love", "000f9704"),
        ("saved:love", "f10fd294"),
        ("preset_tv", "00051703"),
        ("saved:tv", "51052a93"),
        ("preset_zero_g", "00091706"),
        ("saved:zero_g", "91097a96"),
    ]:
        assert trace.writes(name) == [(0, _STOP), (207, bytes.fromhex("ffffffff050000" + recall))]
    assert trace.writes("massage_toggle") == [
        (407 * i, bytes.fromhex("ffffffff05000000" + literal))
        for i, literal in enumerate(("1cd6c9", "1656ce", "5116fc", "55173f", "58d6fa"))
    ]
    # The earlier probes cannot lower a zone already reporting zero.
    for zone in ("head", "foot"):
        name = f"massage_{zone}_down"
        assert trace.rows[name]["status"] == "no_writes"
        assert trace.writes(name) == []
    command = "massage:decrement_active_zones"
    payloads = [data for _, data in trace.writes(command)]
    assert [data.hex() for data in payloads] == [
        "ffffffff050000005116fc",
        "ffffffff0500000055173f",
        "ffffffff0500000011170c",
        "ffffffff050000001396cd",
    ]
    for request, reply, key in zip(
        payloads[-2:],
        ("ffffffff050000011e5698", "ffffffff05000002211678"),
        ("massage_head_intensity", "massage_foot_intensity"),
        strict=True,
    ):
        assert trace.states(command, request, bytes.fromhex(reply), 0)[key] == 1


async def test_replay_rejects_a_different_slot_on_reconnect() -> None:
    snapshot = wire_store.load(family="woosa")
    events = snapshot["scenarios"][_SID]["info"]["device"]
    presence = next(event for event in events if event[4:] == ["ffffffff0306000a", 1])
    presence[4] = "ffffffff0306000f"  # Valid Love slot instead of Favourite.
    failures = await wire_snapshot.replay(snapshot, [_SID], require_full=True)
    assert "after_reconnect:favourite" in failures[_SID]
