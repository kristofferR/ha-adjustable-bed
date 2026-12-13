"""Intellibed Sleep Genius 2.1.67 source literals, feedback and release."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.intellibed import Intellibed, build

_OLD_WRITE = "0000ffe9-0000-1000-8000-00805f9b34fb"
_OLD_NOTIFY = "0000ffe4-0000-1000-8000-00805f9b34fb"
_HHC = "0000ffe1-0000-1000-8000-00805f9b34fb"
# E07 movement literals and the separate setup Identify caller.
_ROUTES = (
    pytest.param(
        "intellibed",
        "old",
        _OLD_WRITE,
        _OLD_NOTIFY,
        "e5fe160100000005",
        "e5fe160200000004",
        21,
        id="old",
    ),
    pytest.param(
        "intellibed:hhc",
        "hhc",
        _HHC,
        _HHC,
        "24230002000002410d",
        "24230001000001410d",
        20,
        id="hhc",
    ),
)


@pytest.mark.parametrize("sid,variant,tx,rx,head_up,_head_down,_count", _ROUTES)
def test_identify_literal_and_refresh_cadence(
    sid: str,
    variant: str,
    tx: str,
    rx: str,
    head_up: str,
    _head_down: str,
    _count: int,
) -> None:
    scenario, layout = wire_inputs.case(sid)
    recipe = build(Route(scenario.bed_type, variant, "unrelated-case-name", layout, {}))
    assert recipe is not None and recipe.timed_lease
    bed = recipe.bed
    assert isinstance(bed, Intellibed)
    notify = Mock()
    bed.respond("subscribe", rx, b"", 0, notify)
    frame = bytes.fromhex(head_up)
    assert bed.respond("write", tx, frame, 7, notify) == b""
    assert bed.active_movement(206) == "head up"
    assert bed.active_movement(207) is None  # Identify submits a single refresh.
    bed.respond("before", "-", b"", 300, notify)
    bed.respond("write", tx, frame, 307, notify)
    with pytest.raises(ValueError, match="100 ms apart"):
        bed.respond("write", tx, frame, 357, notify)
    bed.respond("write", tx, frame, 407, notify)
    assert bed.active_movement(606) == "head up"
    assert bed.active_movement(607) is None
    with pytest.raises(ValueError, match="invalid Intellibed .* frame"):
        bed.respond("write", tx, frame[:-3] + bytes([frame[-3] ^ 1]) + frame[-2:], 507, notify)
    with pytest.raises(ValueError, match="unexpected Intellibed GATT operation"):
        bed.respond("read", rx, b"", 507, notify)


def test_legacy_notification_updates_only_the_changed_state() -> None:
    bed, notify = Intellibed("old"), Mock()
    bed.respond("subscribe", _OLD_NOTIFY, b"", 0, notify)
    notify.assert_called_once_with(_OLD_NOTIFY, bytes.fromhex("000000000000000106000000000102"))
    notify.reset_mock()
    bed.respond("write", _OLD_WRITE, bytes.fromhex("e5fe160000800086"), 7, notify)
    notify.assert_not_called()
    bed.respond("before", "-", b"", 20, notify)
    notify.assert_called_once_with(_OLD_NOTIFY, bytes.fromhex("000000000000000006000000000102"))
    bed.respond("before", "-", b"", 30, notify)
    assert notify.call_count == 1


def test_hhc_raw_timer_and_color_sequence() -> None:
    bed, notify = Intellibed("hhc"), Mock()
    bed.respond("subscribe", _HHC, b"", 0, notify)
    bed.respond("write", _HHC, bytes.fromhex("00020000"), 7, notify)
    assert bed.timer == 3 and bed.active_movement(7) is None
    bed.respond("write", _HHC, bytes.fromhex("24230002000002410d"), 14, notify)
    assert bed.timer == 3 and bed.active_movement(14) == "head up"
    bed.respond("write", _HHC, bytes.fromhex("242380f1000071410d"), 307, notify)
    bed.respond("write", _HHC, bytes.fromhex("242380e800026a410d"), 407, notify)
    with pytest.raises(ValueError, match="invalid Intellibed HHC color sequence"):
        bed.respond("write", _HHC, bytes.fromhex("242380ea00771d410d"), 507, notify)
    bed.respond("write", _HHC, bytes.fromhex("242380e900523b410d"), 507, notify)
    bed.respond("write", _HHC, bytes.fromhex("242380ea00771d410d"), 607, notify)
    assert bed.color == (2, 82, 119)
    notify.assert_not_called()


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid,variant,tx,rx,_head_up,head_down,expiry_count", _ROUTES)
def test_capture_matches_reached_literals_and_releases(
    instant: int,
    sid: str,
    variant: str,
    tx: str,
    rx: str,
    _head_up: str,
    head_down: str,
    expiry_count: int,
) -> None:
    data = wire_store.load(wire_store.SNAPSHOT_DIR / "intellibed.json")
    case = data["scenarios"][sid]
    info, commands = case["info"], case["commands"]
    stream = wire_contract.timeline(case, data["chars"], instant)
    assert info["receiver"] == "model"
    assert info["time_controls"] == []
    assert not info.get("gaps")

    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for op in stream.operations:
        if op.kind is True:
            assert op.characteristic == tx
            writes[op.command].append(
                (op.at_ms - commands[op.command].get("at_ms", 0), op.payload.hex())
            )
        else:
            assert (op.characteristic, op.kind, op.command) in {
                (rx, "notify", "connect"),
                (rx, "unnotify", "session:unsubscribe"),
            }
    frozen = wire_contract.read_json(Path(__file__).parent / "fixtures/intellibed/vectors.json")
    expected = {
        bytes.fromhex(row["expected_bytes"]).hex()
        for row in frozen
        if row["protocol"] == ("P1" if variant == "old" else "P2") and row["action"] != "anti-snore"
    }
    assert {frame for group in writes.values() for _, frame in group} == expected

    for end, deadline, count in (("expire", 2000, expiry_count), ("stop", 1375, 14)):
        name = f"lease:{end}"
        row = commands[name]
        call = row["call"]
        assert (call["duration_ms"], call["renew_after_ms"]) == (1200, 800)
        assert call["move"]["action"] == "timed_move"
        if end == "stop":
            assert call["stop"] == {"entity": "cover", "key": call["move"]["key"], "action": "stop"}
        else:
            assert "stop" not in call
        assert (row["ended_ms"], row["before_release"]) == (deadline, count)
        assert writes[name] == [(i * 100, head_down) for i in range(count)]
        assert writes[name][-1][0] <= deadline  # OLD can submit a tick at the expiry boundary.

    unavailable = {
        "stop_all",
        "stop:back_open",
        "stop:back_close",
        "stop:legs_open",
        "stop:legs_close",
    }
    if variant == "old":
        unavailable.update(("lights_on", "lights_off"))
    assert {name for name, row in commands.items() if "intended" in row} == unavailable
    assert all(commands[name]["error"] == "ServiceValidationError" for name in unavailable)
    assert writes["stop_all"] == []
    assert writes["stop:back_close"] == [(i * 100, head_down) for i in range(4)]

    if variant == "old":
        fields = [row[-1] for row in stream.published if row[2:4] == ["diagnostic", "raw_fields"]]
        assert fields[0] == {"head": 1, "feet": 6, "light": 1, "timer": 2}
        assert fields[-2] == {"head": 0, "feet": 0, "light": 0, "timer": 1}
        assert fields[-1] is None
        assert all(row[3] == _OLD_NOTIFY and row[2] == "notify" for row in stream.device)
    else:
        assert not stream.device
        assert writes["button:intellibed_hhc_timer_cycle"] == [(0, "00020000")]
        assert writes["select:intellibed_hhc_light_color=blue"] == [
            (300, "242380f1000071410d"),
            (400, "242380e800026a410d"),
            (500, "242380e900523b410d"),
            (600, "242380ea00771d410d"),
        ]
        timer = commands["massage:expire"]["at_ms"]
        assert writes["massage:expire"] == [(100, "2423827b0000f9410d")]
        assert writes["background"] == [
            (timer + 600_207, "242382790000fb410d"),
            (timer + 600_214, "2423827a0000f8410d"),
        ]
        assert [row[3:] for row in stream.published if row[0] == timer + 600_221] == [
            ["massage_foot_intensity", 0],
            ["massage_timer", None],
        ]
