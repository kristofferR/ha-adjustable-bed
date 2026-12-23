"""Pin the two-way Leisi replay to the frozen frames of 蕾丝智慧睡眠V8 1.0."""

from collections import defaultdict
from datetime import datetime, timedelta

import pytest

from scripts import wire_contract, wire_store
from tests.leisi_vectors import CONTROLS, FRAMES

SNAPSHOT = wire_store.load(family="leisi")
SCENARIOS = {"leisi": "standard", "leisi:lumbar": "lumbar", "leisi:sides": "sides"}
STOP = FRAMES["stop"]
# The local clock when each capture starts: UTC, then Kathmandu.
CLOCK = (datetime(2026, 1, 2, 3, 4, 5), datetime(2026, 7, 16, 2, 19, 56))


def xor(frame: str) -> int:
    check = 0
    for value in bytes.fromhex(frame):
        check ^= value
    return check


@pytest.mark.parametrize("sid", SNAPSHOT["scenarios"])
@pytest.mark.parametrize("instant", [0, 1])
def test_every_layout(sid: str, instant: int) -> None:
    case, layout = SNAPSHOT["scenarios"][sid], SCENARIOS[sid]
    wire_store.require_full(case)
    commands = case["commands"]
    if instant:
        commands = {**commands, **case["info"]["second"]["commands"]}
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for op in wire_contract.timeline(case, SNAPSHOT["chars"], instant).operations:
        # Nothing but writes with response, to the first characteristic that takes one.
        assert op.kind is True and op.characteristic.startswith("0000fff3-")
        writes[op.command].append((op.at_ms - commands[op.command]["at_ms"], op.payload.hex()))
    assert "connect" not in writes

    def sent(*frames: str, side: str = "both") -> list[tuple[int, str]]:
        """A virtual write takes 7 ms, and the side goes first where the bed has sides."""
        first = [FRAMES[f"select_{side}"]] if layout == "sides" else []
        return [(7 * index, frame) for index, frame in enumerate([*first, *frames])]

    started = 7 if layout == "sides" else 0  # A press lasts from its own frame.
    for action, frame, layouts in CONTROLS:
        if layout not in layouts or action.startswith("select_"):
            continue
        if action.endswith(("_up", "_down")):
            assert writes[f"hold_{action}"] == [*sent(frame), (started + 1000, STOP)]
        elif action == "stop":
            assert writes["stop_all"] == sent(STOP)
        elif action.startswith("light_"):
            assert writes[f"lights_{action.removeprefix('light_')}"] == sent(frame)
        elif "_massage_" in action:
            key, _, level = action.rpartition("_")
            if level in "03":  # The snapshot tries the ends of each slider.
                assert writes[f"number:leisi_{key}={level}"] == sent(frame)
        else:
            row = action if action.startswith("preset_") else f"button:{action}"
            assert writes[row] == sent(frame)

    # A renewed hold still writes once. A lost link gets its STOP from the next one.
    assert writes["lease:expire"] == [*sent(FRAMES["back_up"]), (2000, STOP)]
    # Stop ends the hold with its own STOP, then sends one itself.
    assert writes["lease:stop"] == [
        *sent(FRAMES["back_up"]), (1375, STOP), *((1382 + at, frame) for at, frame in sent(STOP)),
    ]
    assert writes["fault:link_loss"] == sent(FRAMES["back_up"])
    assert writes["reconnect:fault:link_loss"] == sent(STOP)
    assert writes["after_reconnect:light"] == sent(FRAMES["light_on"])

    snore = {
        "low": "052e22000630000100003e0d", "medium": "052e22000630000101003f0d",
        "high": "052e22000630000102003c0d", "off": "052e22000630000001003e0d",
    }
    for side in ("both", "left", "right") if layout == "sides" else ("both",):
        prefix = "" if side == "both" else f"{side}:"
        for name, head, tail in (
            ("wake", "050e", "07300100"), ("wake_off", "050e", "07300000"),
            ("sleep", "051e", "22150100"), ("sleep_off", "051e", "22150000"),
        ):
            row = f"{prefix}timer:{name}"
            now = CLOCK[instant] + timedelta(milliseconds=commands[row]["at_ms"])
            body = f"{head}{now:%H%M%S}{tail}"
            assert writes[row] == sent(f"{body}{xor(body):02x}0d", side=side)
        for name, frame in snore.items():
            assert writes[f"{prefix}snore:{name}"] == sent(frame, side=side)
        if side != "both":
            assert writes[f"{side}:flat"] == sent(FRAMES["preset_flat"], side=side)
            assert writes[f"{side}:back_up"] == [*sent(FRAMES["back_up"], side=side), (507, STOP)]
            assert writes[f"{side}:stop"] == sent(STOP, side=side)
