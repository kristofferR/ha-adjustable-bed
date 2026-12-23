"""Wire replay of the Lenart wall bed: every command and the clock that follows it."""

import pytest

from scripts import wire_contract, wire_store
from tests.lenart_wall_bed_vectors import COMMANDS

_SUFFIX = "c48246-774a-8687-ee4b-8ffdba3ada6f"


def _writes(instant: int) -> tuple[dict, list]:
    snapshot = wire_store.load(family="lenart_wall_bed")
    case = snapshot["scenarios"]["lenart_wall_bed"]
    wire_store.require_full(case, snapshot)
    run = wire_contract.timeline(case, snapshot["chars"], instant, write_ms=7)
    return case, [op for op in run.operations if isinstance(op.kind, bool)]


@pytest.mark.parametrize("instant", [0, 1])
def test_every_command_is_followed_by_one_clock(instant: int) -> None:
    _, writes = _writes(instant)
    assert {op.kind for op in writes} == {False}
    commands, clocks = writes[::2], writes[1::2]
    assert {op.characteristic for op in commands} == {f"d7{_SUFFIX}"}
    assert {op.characteristic for op in clocks} == {f"dc{_SUFFIX}"}
    assert {op.payload for op in commands} == set(COMMANDS.values())
    assert all(len(op.payload) == 4 for op in clocks)
    assert [op.command for op in commands] == [op.command for op in clocks]


def test_a_press_sends_no_stop_unless_it_is_pressed() -> None:
    case, writes = _writes(0)
    sent = {
        name: [op.payload for op in writes if op.command == name][::2] for name in case["commands"]
    }
    assert sent["cover:wall_bed_open"] == [COMMANDS["open"]]
    assert sent["lease:expire"] == [COMMANDS["open"]]
    assert sent["lease:stop"] == [COMMANDS["open"], COMMANDS["stop"]]


def test_the_clock_follows_the_wall_clock() -> None:
    first, second = ([op.payload for op in _writes(instant)[1]][1] for instant in (0, 1))
    assert first != second
