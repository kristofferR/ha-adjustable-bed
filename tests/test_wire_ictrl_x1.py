"""Pin the two-way iCtrl X1 replay to the app's writes and callback roles."""

import pytest

from scripts import wire_contract, wire_store
from tests.ictrl_x1_vectors import DIRECTIONS, LAYOUTS, QUERY, STOP

_WRITE = "0000fff3-0000-1000-8000-00805f9b34fb"
_NOTIFY = "0000fff6-0000-1000-8000-00805f9b34fb"


def burst(frame: str, count: int, start: int = 0) -> list[tuple[int, str]]:
    # The virtual GATT write takes 7 ms. The worker then sleeps another 50.
    return [(start + i * 57, frame) for i in range(count)]


@pytest.mark.parametrize("number", LAYOUTS)
@pytest.mark.parametrize("instant", [0, 1])
def test_two_way_layout(number: int, instant: int) -> None:
    entry, motors, home = LAYOUTS[number]
    snapshot = wire_store.load(family="ictrl_x1")
    case = snapshot["scenarios"][f"ictrl_x1:{number}" if number else "ictrl_x1"]
    wire_store.require_full(case)
    timeline = wire_contract.timeline(case, snapshot["chars"], instant)
    commands = case["commands"]
    if instant:
        commands = {**commands, **case["info"]["second"]["commands"]}

    def writes(name: str) -> list[tuple[int, str]]:
        return [
            (op.at_ms - commands[name]["at_ms"], op.payload.hex())
            for op in timeline.operations if op.command == name and isinstance(op.kind, bool)
        ]

    response = number != 20
    assert timeline.operations[:2] == [
        (0, "connect", _WRITE, response, bytes.fromhex(QUERY)),
        (7, "connect", _NOTIFY, "notify", b""),
    ]
    assert all(op.characteristic == _WRITE and op.kind is response for op in timeline.operations[2:])
    assert all(row[2:4] == ["notify", _NOTIFY] for row in timeline.device)
    assert [row[4] for row in timeline.device if row[1] == 2] == (
        [entry, "0001"] if number == 30 else [entry]
    )
    assert {row[4] for row in timeline.published if row[3] == "layout"} == {number}

    assert {key for key in commands if key.startswith("cover:")} == {
        f"cover:{motor}_{action}" for motor in motors for action in ("open", "close", "stop")
    }
    for motor in motors:
        for action, direction in (("open", "up"), ("close", "down")):
            key = f"{motor}_{direction}"
            frame = DIRECTIONS[key]
            assert writes(f"cover:{motor}_{action}") == burst(frame, 20) + burst(STOP, 5, 1140)
            assert writes(f"hold_{key}") == burst(frame, 18) + burst(STOP, 5, 1000)
        assert writes(f"cover:{motor}_stop") == burst(STOP, 5)
    assert writes("button:ictrl_home") == ([(0, home)] if home else [])
    capture = [*burst(STOP, 5), (285, QUERY)]
    assert writes("button:ictrl_snapshot") == writes("after_hold:position") == capture

    # Expiry interrupts a refresh, explicit Stop additionally sends its own burst.
    up = DIRECTIONS["back_up"]
    assert writes("lease:expire") == burst(up, 36) + burst(STOP, 5, 2002)
    assert writes("lease:stop") == burst(up, 25) + burst(STOP, 10, 1375)
    moved = bytearray.fromhex(home[10:22] if home else "123456789abc")
    moved[0] = (moved[0] + 36 + 25) % 256
    reports = [row[4] for row in timeline.device if row[4].startswith("000e")]
    assert reports[-1] == "000e00" + moved.hex()
    assert any(row[3] == "ictrl_position_received" for row in timeline.published)
    if number >= 10:
        assert not any("memory" in key for key in commands)
        return
    assert writes("memory_recall_1") == [(0, QUERY)]
    for slot in range(1, 5):
        assert writes(f"memory_program_{slot}") == writes(f"button:program_memory_{slot}") == capture
    assert writes("after_hold:save") == capture
    body = bytes.fromhex("81aafa") + moved
    assert writes("after_hold:recall") == [(0, f"ff0a{body.hex()}{sum(body) % 256:02x}")]
    assert timeline.device[-1][4] == "ff0501aafaee93"
    assert [row[4] for row in timeline.published if row[3] == "ictrl_preset_pending"][-1] is False
