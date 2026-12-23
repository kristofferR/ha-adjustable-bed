"""ZLEEP AI and SLEEPONE AI two-way replay: handshake, spacing, release, lost link and clock."""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

import pytest

from scripts import wire_contract, wire_store


def replay(sid: str, instant: int, *, reports: bool = False) -> dict[str, list[tuple[int, Any]]]:
    """Each command's writes: binary frames as hex, property writes as tuples, reads as None."""
    snapshot = wire_store.load(family="zleep")
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    writes = defaultdict(list)
    for op in wire_contract.timeline(case, snapshot["chars"], instant).operations:
        if not isinstance(op.kind, bool):
            continue
        entry: Any = op.payload.hex()
        if op.payload[:1] == b"{":
            message = json.loads(op.payload)
            entry = None
            if message["method"] == "control":
                (item,) = message["params"]
                entry = item["siid"], item["piid"], item["value"]
                if isinstance(item["value"], str) and item["value"].startswith('{"cmd"'):
                    entry = None if not reports else (json.loads(item["value"])["cmd"],)
        writes[op.command].append((op.at_ms, entry))
    return writes


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize("sid", ("zleep", "zleep:a12", "zleep:a8", "zleep:a6", "zleep:p1", "zleep:p2"))
def test_every_link_opens_with_the_handshake_and_keeps_its_spacing(sid, instant) -> None:
    writes = replay(sid, instant)
    hello, answer, *rest = writes["connect"]
    assert (hello[1], answer[1]) == ("80a1b2c3d4e5f6", "82a6b7c2d3e4f5")
    clock = [row for row in rest if row[1] is not None]
    assert [value[1] == 4 for _, value in clock] == [True, False]
    times = sorted(at for rows in writes.values() for at, _ in rows)
    # Clock messages follow each other after 0.2 s, everything else after 0.5 s.
    gaps = [later - earlier for earlier, later in zip(times, times[1:], strict=False)]
    assert min(gap for gap in gaps if gap > 10) >= 200


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize("sid", [f"{app}:{m}" for app in ("zleep", "sleepone") for m in ("a12", "a8", "a6", "p1", "p2")])
def test_stored_nights_are_read_and_never_deleted(sid, instant) -> None:
    writes = replay(sid, instant, reports=True)
    commands = [value[0] for rows in writes.values() for _, value in rows if value and len(value) == 1]
    sides = 2 if sid.endswith(("a12", "a8")) else 1
    # Each side's latest night once in full, then only what tells that it is known.
    assert set(commands) == {"count", "size", "data"}
    # A side that ran out of time before the next live reading asks again.
    assert commands.count("count") >= 2 * sides
    button = [value[0] for _, value in writes["button:zleep_read_sleep_report"]]
    assert button == ["count", "size", "data", "size", "data"] * sides


@pytest.mark.parametrize("instant", (0, 1))
def test_a_hold_starts_once_and_always_gets_its_stop(instant) -> None:
    writes = replay("zleep", instant)
    values = {name: [value for _, value in rows if value] for name, rows in writes.items()}
    start, stop = (11, 1, 1), (11, 1, 0)
    assert values["lease:expire"] == [start, stop]
    assert values["lease:stop"][:2] == [start, stop]
    assert {(11, 1, 0), (11, 2, 0), (11, 3, 0)} == set(values["lease:stop"][1:])
    # The link drops while the back rises. The next one stops it before anything else.
    assert values["fault:link_loss"] == [start]
    assert values["reconnect:fault:link_loss"][2] == stop
    assert writes["reconnect:fault:link_loss"][2][1] == stop


def test_the_clock_and_a_one_time_alarm_follow_the_time() -> None:
    clocks, alarms = [], []
    for instant in (0, 1):
        writes = replay("zleep", instant)
        clocks.append(next(v[2] for _, v in writes["sync_clock"] if v and v[1] == 3))
        alarms.append(next(v[2] for _, v in writes["alarm:once"] if v))
    assert clocks[0] != clocks[1]
    for alarm in alarms:
        record = bytes.fromhex(alarm)
        assert record[0] == 2 and record[1].bit_count() == 1 and not record[1] & 0x80
        assert record[2:] == bytes((7, 30, 18))


# --- SLEEPONE AI ---------------------------------------------------------------


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize("model", ("", ":a12", ":a8", ":a6", ":p1", ":p2"))
def test_sleepone_opens_without_a_handshake_and_tells_the_time_twice(model, instant) -> None:
    writes = replay("sleepone" + model, instant, reports=True)
    assert all(not isinstance(value, str) for rows in writes.values() for _, value in rows)
    clock = [value for _, value in writes["connect"] if value and len(value) == 3]
    # An A12's page takes over ten seconds to read, so its second pass falls within it.
    passes = 2 if model == ":a12" else 1
    assert [value[1] == 4 for value in clock] == [True, False] * 2 * passes
    # Half a second follows every write, except before a stop.
    rows = sorted(((at, value) for rows in writes.values() for at, value in rows), key=lambda r: r[0])
    for (earlier, last), (later, value) in zip(rows, rows[1:], strict=False):
        is_stop = value is not None and value[0] == 11 and value[2] == 0
        # The app leaves less time after a sleep report's request.
        least = 200 if last is not None and len(last) == 1 else 500
        assert later - earlier >= least or is_stop or later - earlier <= 10


@pytest.mark.parametrize("instant", (0, 1))
def test_a_sleepone_hold_starts_once_and_always_gets_its_stop(instant) -> None:
    writes = replay("sleepone", instant)
    values = {name: [value for _, value in rows if value] for name, rows in writes.items()}
    start, stop = (11, 1, 1), (11, 1, 0)
    assert values["lease:expire"] == [start, stop]
    assert values["lease:stop"][:2] == [start, stop]
    assert values["fault:link_loss"] == [start]
    # The next link sends the owed stop before anything else.
    assert writes["reconnect:fault:link_loss"][0][1] == stop


def test_the_sleepone_clock_and_one_time_alarm_follow_the_time() -> None:
    clocks, alarms = [], []
    for instant in (0, 1):
        writes = replay("sleepone", instant)
        clocks.append(next(v[2] for _, v in writes["sync_clock"] if v and v[1] == 3))
        alarms.append(next(v[2] for _, v in writes["alarm:once"] if v))
    assert clocks[0] != clocks[1]
    assert all(bytes.fromhex(alarm)[1].bit_count() == 1 for alarm in alarms)
