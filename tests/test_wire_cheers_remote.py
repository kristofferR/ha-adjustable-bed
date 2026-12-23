"""A293 orders and timing on the CHEERS receiver, read from the stored captures."""

from __future__ import annotations

from collections import defaultdict
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds._cheers_remote import CheersBed
from tests.test_cheers_remote import FOOT, HEAD, PRESET_STOP, RESET, STOP, TIMER, WAVE

_TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
_AXES = {
    "back": ("e5fe160000000105", "e5fe160000000204"),
    "feet": ("e5fe160000000402", "e5fe1600000008fe"),
    "both": ("e5fe1600000010f6", "e5fe1600000020e6"),
}
_SINGLES = {
    "preset_zero_g": "e5fe160100000104", "preset_flat": "e5fe160100000203",
    "memory_recall_1": "e5fe1601000008fd", "memory_recall_2": "e5fe1601000009fc",
    "memory_program_1": "e5fe1620000008de", "memory_program_2": "e5fe1620000009dd",
    "button:program_memory_1": "e5fe1620000008de", "button:program_memory_2": "e5fe1620000009dd",
    "lights_on": "e5fe1631000001d4", "lights_off": "e5fe1631000000d5",
    **{f"massage_timer_{minutes}": frame for minutes, frame in TIMER.items()},
}


def _release(at: int) -> list[tuple[int, str]]:
    return [(at, STOP), (at + 7, STOP), (at + 114, STOP)]


def _full_stop(at: int = 0) -> list[tuple[int, str]]:
    return [(at, PRESET_STOP), *_release(at + 7)]


def _spaced(*frames: str) -> list[tuple[int, str]]:
    return [(57 * index, frame) for index, frame in enumerate(frames)]


@pytest.mark.parametrize("instant", (0, 1))
@pytest.mark.parametrize("sid", ("keeson:cheers_remote", "keeson:cheers_remote:props_write"))
def test_every_order_keeps_the_app_timing(sid: str, instant: int) -> None:
    data = wire_store.load(family="keeson")
    case = data["scenarios"][sid]
    wire_store.require_full(case)
    loss = sid.endswith("props_write")
    delta = case["info"]["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], delta.get("commands", {})))
    trace = wire_contract.timeline(case, data["chars"], instant)
    writes = defaultdict(list)
    for op in trace.operations:
        # Write-only: no subscription, read or connect-time order.
        assert op.characteristic == _TX and op.kind is loss and op.command != "connect"
        writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))

    for axis, pair in _AXES.items():
        for move, frame in zip(("open", "close"), pair, strict=True):
            keys = [(7 + 100 * index, frame) for index in range(10)]
            assert writes[f"cover:{axis}_{move}"] == [(0, STOP), *keys, *_release(914)]
            assert writes[f"stop:{axis}_{move}"] == [
                (0, STOP), *keys[:3], *_release(307), *_full_stop(428),
            ]
        assert writes[f"cover:{axis}_stop"] == _full_stop()
    assert writes["stop_all"] == _full_stop()
    assert writes["button:cheers_remote_reset_memory"] == [
        (0, STOP), *((7 + 100 * index, RESET) for index in range(10)), *_release(914),
    ]
    for name, frame in _SINGLES.items():
        assert writes[name] == [(0, frame)]
    for zone, frames in (("wave", WAVE), ("head", HEAD), ("foot", FOOT)):
        for level in (0, 1, 2, 3):
            assert writes[f"number:ore_comfort_massage_{zone}={level}"] == _spaced(
                TIMER[30], frames[level]
            )
    assert writes["massage_off"] == _spaced(HEAD[0], FOOT[0])
    assert writes["massage:stop_then_start"][-4:] == [
        (writes["massage:stop_then_start"][-4][0] + at, frame)
        for at, frame in _spaced(TIMER[20], WAVE[3], HEAD[2], FOOT[1])
    ]
    for end, deadline in (("expire", 2000), ("stop", 1375)):
        held = [(7 + 100 * index, _AXES["back"][1]) for index in range((deadline + 92) // 100)]
        assert writes[f"lease:{end}"][: len(held) + 4] == [(0, STOP), *held, *_release(deadline)]
    if loss:
        assert rows["fault:link_loss"]["elapsed_ms"] == 207
        assert writes["fault:link_loss"] == writes["cover:both_open"][:3]
        assert writes["after_reconnect:both_open"] == writes["cover:both_open"]


def test_the_receiver_rejects_wrong_orders_and_unfinished_releases() -> None:
    bed, notify = CheersBed(), Mock()

    def send(frame: str, at: int) -> None:
        bed.respond("write", _TX, bytes.fromhex(frame), at, notify)

    for bad in ("e5fe160000000104", "e5fe1600000040c6", "e5fe160100000401"):
        with pytest.raises(ValueError):
            send(bad, 0)
    with pytest.raises(ValueError, match="starts with one stop"):
        send(_AXES["back"][0], 0)
    send(STOP, 0)
    send(_AXES["back"][0], 0)
    with pytest.raises(ValueError, match="before 100 ms"):
        send(_AXES["back"][0], 60)
    with pytest.raises(ValueError, match="held key"):
        send(_AXES["feet"][0], 100)
    send(STOP, 100)
    send(STOP, 100)
    with pytest.raises(ValueError, match="unfinished"):
        bed.respond("before", "-", b"", 150, notify)
    send(STOP, 200)
    bed.respond("before", "-", b"", 200, notify)
    send(TIMER[10], 200)
    with pytest.raises(ValueError, match="50 ms"):
        send(WAVE[1], 210)
    notify.assert_not_called()
