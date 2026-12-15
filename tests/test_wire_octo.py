"""Octo Smart Control authentication and movement after link loss."""

from __future__ import annotations

import pytest

from scripts import wire_contract, wire_store

_P1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
_LOSS = "fault:link_loss"
_RECONNECT = "reconnect:fault:link_loss"
_RECOVERED = "fault:recovered"


@pytest.mark.parametrize("instant", (0, 1))
def test_authenticated_hold_reconnects_and_unlocks_before_moving_again(instant: int) -> None:
    snapshot = wire_store.load(family="octo")
    case = snapshot["scenarios"]["octo"]
    ordered = wire_contract.ordered(
        case["commands"], case["info"]["second"]["commands"] if instant else {}
    )
    rows = dict(ordered)
    assert rows["lease:expire"]["step"] < rows["lease:stop"]["step"] < rows[_LOSS]["step"]
    assert [name for name, _ in ordered][-4:] == [_LOSS, _RECONNECT, _RECOVERED, "background"]
    fault, reconnect, recovered = (rows[name] for name in (_LOSS, _RECONNECT, _RECOVERED))
    assert (fault["status"], fault["error"], fault["elapsed_ms"]) == (
        "error",
        "BedNotConnectedError",
        700,
    )
    assert fault["intended"]
    assert reconnect["call"]["reconnect"] == rows["connect"]["call"]["start"]
    assert reconnect["handles"] == [[258, _P1]]
    assert reconnect["status"] == recovered["status"] == "ok"

    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    start = fault["at_ms"]
    lost = start + 425
    assert [lost, f"before:{_LOSS}", "disconnect", "-", "", "link_loss"] in trace.device
    assert [op for op in trace.operations if op.command == _LOSS] == [
        (start + offset, _LOSS, _P1, False, bytes.fromhex("40027000010b0240"))
        for offset in (0, 350)
    ]
    assert not [op for op in trace.operations if lost <= op.at_ms < reconnect["at_ms"]]
    assert [op for op in trace.operations if op.command == _RECONNECT] == [
        (reconnect["at_ms"] + offset, _RECONNECT, _P1, mode, bytes.fromhex(frame))
        for offset, mode, frame in (
            (0, "notify", ""),
            (0, False, "40207f0000e140"),
            (7, False, "4020700000f040"),
            (14, False, "4020710000ef40"),
            (21, False, "40204300040f0102030440"),
        )
    ]
    original, fresh = (
        [
            event
            for event in trace.device
            if event[2] == "notify" and (event[0] >= lost) == after_loss
        ]
        for after_loss in (False, True)
    )
    assert {event[-1] for event in original} == {0}
    assert {event[-1] for event in fresh} == {1}
    assert all(
        event[3] == _P1 and trace.operations[event[1] - 1].command == _RECONNECT for event in fresh
    )
    replies = [event[4] for event in fresh]
    assert replies[0] == "40217f0000e040"
    # The receiver advertises a set, locked PIN again and acknowledges a fresh unlock.
    assert "4021710009de00000300010101010040" in replies
    assert replies[-2:] == ["4021710006ebffffff00000040", "40214300011a0140"]
    assert fresh[-1][0] == recovered["at_ms"]
    assert any(
        (at, kind, key, value) == (fresh[-1][0], "state", "octo_pin_locked", False)
        for at, _, kind, key, value in trace.published
    )
    assert [op for op in trace.operations if op.command == _RECOVERED] == [
        (recovered["at_ms"] + offset, _RECOVERED, _P1, False, bytes.fromhex(frame))
        for offset, frame in (
            (0, "40027100010a0240"),
            (350, "40027100010a0240"),
            (600, "40027300000b40"),
        )
    ]
