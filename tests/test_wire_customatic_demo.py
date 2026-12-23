"""Independence 1.1.0 (5) ordinary keys, resume and confirmed demo."""

import asyncio
from collections import defaultdict
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_store
from scripts import wire_snapshot as wire
from scripts.wire_beds.customatic_demo import Independence
from tests.customatic_demo_vectors import FRAMES

TX = "62741525-52f9-8864-b1ab-3b3a8d65950b"
RX = "62741625-52f9-8864-b1ab-3b3a8d65950b"
DIS = "00002a29-0000-1000-8000-00805f9b34fb"
QUERY = "040400000000"
TIMER = "button:customatic_demo_light_timer_cycle"
FAULT = "fault:link_loss"
RECONNECT = "reconnect:fault:link_loss"


def _press(key: str, pulses: int, release: int) -> list[tuple[int, str]]:
    return [
        *((i * 100, FRAMES[key]) for i in range(pulses)),
        (release, FRAMES["stop"]),
        (release + 100, FRAMES["stop"]),
    ]


def _expected() -> dict[str, list[tuple[int, str]]]:
    expected = {
        "connect": [(300, QUERY)],
        RECONNECT: [(300, QUERY)],
        "preset_flat": _press("auto_flat", 1, 107),
        "lights_toggle": _press("light_toggle", 1, 107),
        "button:customatic_demo_auto_sit": _press("auto_sit", 1, 107),
        "button:customatic_demo_light_auto": _press("light_auto", 1, 107),
        TIMER: _press("light_timer", 1, 107),
        "timer:cycle": _press("light_timer", 1, 107),
        "demo:confirmed": [
            *_press("auto_sit", 3, 400),
            *((120000 + at, frame) for at, frame in _press("auto_flat", 3, 400)),
        ],
        "demo:stop": _press("back_up", 1, 207),
        "lease:expire": _press("back_up", 20, 2100),
        "lease:stop": _press("back_up", 14, 1475),
        FAULT: [(0, FRAMES["back_up"])],
        "after_reconnect:seat": _press("seat_up", 10, 1100),
        "stop_all": _press("stop", 0, 100),
    }
    for key in FRAMES.keys() - {"stop"}:
        expected[f"hold_{key}"] = _press(key, 10, 1100)
    for axis in ("back", "legs", "seat", "rotation"):
        expected[f"cover:{axis}_stop"] = expected["stop_all"]
        for action, direction in (("open", "up"), ("close", "down")):
            key = f"{axis}_{direction}"
            expected[f"cover:{axis}_{action}"] = expected[f"hold_{key}"]
            # The legacy, unscheduled interruption invokes an additional explicit STOP.
            expected[f"stop:{axis}_{action}"] = [*_press(key, 3, 400), *_press("stop", 0, 607)]
    for motor, key in (("head", "back"), ("back", "back"), ("legs", "legs"), ("feet", "legs")):
        expected[f"{motor}_stop"] = expected["stop_all"]
        for direction in ("up", "down"):
            expected[f"{motor}_{direction}"] = expected[f"hold_{key}_{direction}"]
    return expected


@pytest.mark.parametrize("instant", [0, 1])
def test_independence(instant: int) -> None:
    snapshot = wire_store.load(family="customatic_demo")
    case = snapshot["scenarios"]["customatic_demo"]
    wire_store.require_full(case)
    info = case["info"]
    assert info["time_controls"] == [] and info["setup"]["pair_primary"] is None
    commands = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    writes = defaultdict(list)
    other = []
    triggers = {}
    for index, op in enumerate(trace.operations, 1):
        offset = op.at_ms - commands[op.command]["at_ms"]
        if op.kind is True:
            assert op.characteristic == TX
            writes[op.command].append((offset, op.payload.hex()))
            triggers.setdefault(op.command, index)
        else:
            other.append((op.command, offset, op.kind, op.characteristic))
    assert other == [
        (name, offset, kind, uuid)
        for name in ("connect", RECONNECT)
        for offset, kind, uuid in ((0, "notify", RX), (1000, "read", DIS))
    ]
    assert writes == _expected()
    fault = commands[FAULT]
    assert fault["intended"] and fault["error"] == "BedNotConnectedError"
    assert (
        fault["detail"]
        == "The bed is not connected. Check that it is powered on and in range, then try again."
    )
    assert commands[RECONNECT]["at_ms"] == fault["at_ms"] + 300
    assert commands[RECONNECT]["handles"] == [[258, TX], [259, RX], [261, DIS]]
    errors = {
        "memory_recall_1": "Contract Test Bed does not support memory.",
        "memory_program_1": "Contract Test Bed does not support memory programming.",
        "demo:problem": "The bed reports a problem. Clear it before running the demo.",
    }
    assert set(commands) == {*writes, *errors}
    for name, detail in errors.items():
        row = commands[name]
        assert not row["writes"] and row["intended"] and row["error"] == "ServiceValidationError"
        assert row["detail"] == detail
        assert ("expect" in row["call"]) == (name == "demo:problem")

    device = []
    published = []
    # Status bytes 10 and 13 select timer and demo. Byte 15 also blocks
    # the demo. A ten-pulse timer hold advances just once.
    for name, suffix, minutes, problem, demo in (
        ("connect", "010000030000", 2, False, True),
        ("hold_light_timer", "020000000000", 3, False, False),
        (TIMER, "030000000001", 5, True, False),
        ("timer:cycle", "010000000000", 2, False, False),
        (FAULT, "", None, None, None),
        (RECONNECT, "010000000000", 2, False, False),
    ):
        start = commands[name]["at_ms"]
        if name == FAULT:
            at = start + 50
            device.append([at, "before:fault:link_loss", "disconnect", "-", "", "link_loss"])
        else:
            at = start + (307 if name in {"connect", RECONNECT} else 7)
            device.append(
                [at, triggers[name], "notify", RX, "00" * 10 + suffix, int(name == RECONNECT)]
            )
        for field, value in (("light_timer", minutes), ("problem", problem), ("mode", demo)):
            published.append([at, len(device), "state", f"customatic_demo_{field}", value])
        if name in {"connect", RECONNECT}:
            device.append([start + 1000, triggers[name] + 1, "value", DIS, b"Test Bedding".hex()])
    assert trace.device == device
    assert wire_contract.same_json(trace.published, published)


def test_independence_requires_subscription_and_complete_neutral_pair() -> None:
    bed = Independence()
    notify = Mock()
    with pytest.raises(ValueError, match="Unexpected"):
        bed.respond("write", TX, bytes.fromhex(QUERY), 0, notify)
    bed.respond("subscribe", RX, b"", 0, notify)
    bed.respond("write", TX, bytes.fromhex(QUERY), 300, notify)
    with pytest.raises(ValueError, match="Invalid Independence"):
        bed.respond("write", TX, bytes.fromhex("0c02000000000000004000000000"), 1000, notify)
    bed.respond("write", TX, bytes.fromhex(FRAMES["rotation_up"]), 1100, notify)
    for at in (1200, 1300):
        with pytest.raises(ValueError, match="neutral pair"):
            bed.respond("before", "-", b"", at, notify)
        bed.respond("write", TX, bytes.fromhex(FRAMES["stop"]), at, notify)
    bed.respond("before", "-", b"", 1400, notify)
    notify.assert_called_once()


def test_replay_detects_changed_protection_status() -> None:
    snapshot = wire_store.load(family="customatic_demo")
    ids = ["customatic_demo"]
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire.replay(snapshot, ids, require_full=True)) == {}
        # A different error source preserves the demo refusal but changes the timer.
        replies = snapshot["scenarios"][ids[0]]["info"]["device"]
        replies[3][4] = "00" * 10 + "020100000000"
        failures = runner.run(wire.replay(snapshot, ids, require_full=True))
    assert "published" in failures[ids[0]]
