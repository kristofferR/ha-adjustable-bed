"""Check the SHUS 1.0.1 app's literals and particular state transitions."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from scripts.wire_beds import Route
from scripts.wire_beds.shus import build
from scripts.wire_contract import read_json, timeline

_WRITE = "00003001-0606-0505-0404-030302020101"
_NOTIFY = "00003002-0606-0505-0404-030302020101"


def test_split_lift_travels_and_rejects_a_changed_release() -> None:
    route = Route("shus", None, "arbitrary-label", {}, {
        "product_type": "shus_one", "shus_lift_layout": "split",
    })
    recipe = build(route)
    assert recipe is not None and recipe.timed_lease
    replies: list[bytes] = []

    def notify(uuid: str, data: bytes) -> None:
        assert uuid == _NOTIFY
        replies.append(data)

    recipe.bed.respond("subscribe", _NOTIFY, b"", 0, notify)
    assert replies[-1] == bytes.fromhex("bb12310503070a0a01072d00000007000000")

    # Frozen C7-split vector: left head 75, right head 30, shared foot 45.
    target = bytes.fromhex("aa08c70f0906091412")
    recipe.bed.respond("write", _WRITE, target, 0, notify)
    assert len(replies) == 2
    recipe.bed.respond("before", "-", b"", 200, notify)
    assert replies[-1][4:8] == bytes((5, 6, 9, 9))

    changed_release = bytes.fromhex("aa08c70f0906091413")
    with pytest.raises(ValueError, match="invalid SHUS write"):
        recipe.bed.respond("write", _WRITE, changed_release, 300, notify)
    recipe.bed.respond("write", _WRITE, target, 300, notify)
    recipe.bed.respond("before", "-", b"", 1200, notify)
    assert replies[-1][4:8] == bytes((15, 6, 9, 9))


@pytest.mark.parametrize("instant", (0, 1))
def test_both_clocks_schedule_readback_gauge_and_lift_cleanup(instant: int) -> None:
    snapshot = read_json(Path(__file__).parent / "fixtures/wire_snapshot/shus.json")
    anchor = snapshot["capture"]["instants"][instant]
    utc_start = datetime.fromisoformat(anchor["utc"]).replace(tzinfo=UTC)
    zone = ZoneInfo(anchor["zone"])

    for case in snapshot["scenarios"].values():
        info = case["info"]
        rows = case["commands"] | (info["second"]["commands"] if instant else {})
        trace = timeline(case, snapshot["chars"], instant)
        writes = [op for op in trace.operations if op.kind is False]
        assert writes and all(op.characteristic == _WRITE for op in writes)
        assert [(op.kind, op.characteristic) for op in trace.operations if op.kind is not False] == [
            ("notify", _NOTIFY), ("unnotify", _NOTIFY),
        ]
        assert trace.operations[-1].command == "session:unsubscribe"
        assert info["time_controls"] == ["clock", "alarm"]

        clock = next(op for op in writes if op.command == "background" and op.payload[2] == 0xC3)
        clock_literal = ("aa10c31a0102030406f101000000013a", "aa10c31a0710021339f1010000000107")
        assert clock.payload == bytes.fromhex(clock_literal[instant])
        assert clock.at_ms == 1000
        heartbeats = [op.at_ms for op in writes if op.payload == bytes.fromhex("aa07c9000000ce")]
        assert len(heartbeats) >= 2 and heartbeats[0] == 10
        assert all((at - 10) % 5000 == 0 for at in heartbeats)
        manual = next(op for op in writes if op.command == "sync_clock")
        local = (utc_start + timedelta(milliseconds=manual.at_ms)).astimezone(zone)
        assert manual.payload[3:9] == bytes((
            local.year - 2000, local.month, local.day, local.hour, local.minute, local.second,
        ))
        for level, wire in ((0, "aa05c400"), (5, "aa05c405")):
            op, = (op for op in writes if op.command == f"number:shus_heat={level}")
            assert op.payload == bytes.fromhex(wire)
            assert [op.at_ms + 7, "state", "shus_heat", level] in [
                [at, kind, key, value] for at, _, kind, key, value in trace.published
            ]

        for name, wire, key, schedule in (
            ("set_alarm:True", "aa08d1061e1f00de", "awakening", (6, 30, 31)),
            ("set_alarm:False", "aa08d1061e0000c1", "awakening", (6, 30, 0)),
            ("inflation:on", "aa08c8080f0100c6", "inflation", (8, 15, 1)),
            ("inflation:off", "aa08c8080f0000c7", "inflation", (8, 15, 0)),
        ):
            op, = (op for op in writes if op.command == name)
            assert op.payload == bytes.fromhex(wire)
            observed, = (
                state[key] for at, _, kind, field, state in trace.published
                if at == op.at_ms + 7 and kind == "diagnostic" and field == "settings"
            )
            assert tuple(observed[field] for field in ("hour", "minute", "days")) == schedule

        entry = info["setup"]["entry_data"]
        if entry["product_type"] == "shus_one":
            for side, target, companion in ((0, 50, 100), (1, 85, 50)):
                name = "gauge:left" if side == 0 else "gauge:right"
                stages = [op for op in writes if op.command == name]
                assert [op.payload[:3].hex() for op in stages] == ["aa06c5"] * 5
                assert [op.payload[3 + side] for op in stages] == [100, 20, 80, 30, target]
                assert [op.payload[4 - side] for op in stages] == [companion] * 5
                assert [op.at_ms - stages[0].at_ms for op in stages[-3:]] == [1000, 2000, 3000]

        if "shus_lift_layout" not in entry:
            assert "lease:expire" not in rows and "lease:stop" not in rows
            assert rows["head_up"]["intended"]
            continue
        for end, deadline in (("expire", 2000), ("stop", 1675)):
            name = f"lease:{end}"
            row = rows[name]
            held = [op for op in writes if op.command == name]
            assert row["ended_ms"] == deadline and row["call"]["renew_after_ms"] == 800
            assert row["before_release"] == len(held) - 1
            assert held[-1].at_ms == held[0].at_ms + deadline
            assert held[-1].payload == held[-2].payload
            assert all(op.payload.startswith(bytes.fromhex("aa08c7")) for op in held)
            assert held[-2].at_ms > held[0].at_ms + row["call"]["duration_ms"]
            assert held[-1].payload[3] < held[0].payload[3]
