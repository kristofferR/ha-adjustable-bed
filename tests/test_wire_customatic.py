"""Clarity, Jerome's and Remedy 1.0.1 motor and memory pages and DIS reads."""

import asyncio
from collections import defaultdict
from itertools import combinations, product
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_store
from scripts import wire_snapshot as wire
from scripts.wire_beds.customatic import Customatic
from tests.okin_nframe_vectors import FROZEN_FRAMES

TX = "62741525-52f9-8864-b1ab-3b3a8d65950b"
ZERO = "040200000000"
BACK = "040200000001"
BOTH = "040200000005"
LEGS = "040200000004"
REFRESH = "button:customatic_refresh_device_info"
FAULT = "fault:link_loss"
RECONNECT = "reconnect:fault:link_loss"
INFO = (
    ("2a29", "manufacturer", "Test Bedding"),
    ("2a27", "hardware_revision", "HW-1"),
    ("2a28", "software_revision", "SW-2"),
    ("2a26", "firmware_revision", "FW-3"),
    ("2a24", "model", "Demo Base"),
)
UNSUPPORTED_AXIS = "Unsupported axis or opposing directions on the same motor"


def _pulses(frame: str, count: int) -> list[tuple[int, str]]:
    return [(i * 120, frame) for i in range(count)]


def _expected(app: str) -> dict[str, list[tuple[int, str]]]:
    expected = {
        "stop_all": [(0, ZERO)],
        "release_stream": [(100, ZERO)],
        "move_back_legs_up": [*_pulses(BOTH, 8), (947, ZERO)],
        "overlap:back_and_legs": [
            (0, BACK),
            (80, BOTH),
            (200, BOTH),
            (300, LEGS),
            (307, LEGS),
            (427, LEGS),
            (580, ZERO),
        ],
        "lease:expire": [*_pulses(BACK, 17), (2100, ZERO)],
        "lease:stop": [*_pulses(BACK, 12), (1475, ZERO), (1482, ZERO)],
        # Flat runs on by itself, so Stop presses a motor key first.
        "stop:running_flat": [
            *((at, "040210000000") for at in (0, 7, 14)), (21, BACK), (141, BACK), (148, ZERO),
        ] if app == "jeromes" else [
            (0, "040208000000"), (7, BACK), (127, BACK), (134, ZERO),
        ],
    }
    motors = {"back": (1, 2), "legs": (4, 8)}
    if app == "remedy":
        motors["lumbar"] = (16, 32)
        expected[FAULT] = [(0, BACK)]
        expected["after_reconnect:lumbar"] = [*_pulses("040200000010", 8), (947, ZERO)]
    options = []
    for motor, (up, down) in motors.items():
        options.append({"": 0, f"{motor}_up": up, f"{motor}_down": down})
        expected[f"{motor}_stop"] = expected[f"cover:{motor}_stop"] = [(0, ZERO)]
        for direction, action, mask in (("up", "open", up), ("down", "close", down)):
            frame = f"0402{mask:08x}"
            ordinary = [*_pulses(frame, 8), (947, ZERO)]
            expected[f"{motor}_{direction}"] = expected[f"cover:{motor}_{action}"] = ordinary
            expected[f"stop:{motor}_{action}"] = [*_pulses(frame, 3), (460, ZERO), (467, ZERO)]
    for alias, motor in (("head", "back"), ("feet", "legs")):
        for action in ("up", "down", "stop"):
            expected[f"{alias}_{action}"] = expected[f"{motor}_{action}"]

    # One direction at most per motor. Remedy adds a third independent pair.
    for selected in product(*options):
        if any(selected):
            name = "+".join(filter(None, selected))
            mask = sum(axis[key] for axis, key in zip(options, selected, strict=True))
            expected[f"hold_{name}"] = [*_pulses(f"0402{mask:08x}", 9), (1100, ZERO)]
    if app == "jeromes":
        expected["preset_flat"] = [(at, "040210000000") for at in (0, 7, 14)]
        expected["button:customatic_restored_flat"] = [(0, "040208000000")]
    else:
        expected["lights_toggle"] = [(0, "040200020000")]
        expected["preset_flat"] = [(0, "040208000000")]
        # All nonempty memory chords end silently, even when Flat is held.
        memory = {
            "flat": 0x08000000,
            "zg": 0x1000,
            "anti": 0x8000,
            "program": 0x80000000,
            "incline": 0x4000,
        }
        for size in range(1, 6):
            for keys in combinations(memory, size):
                mask = sum(memory[key] for key in keys)
                expected[f"hold_{'+'.join(keys)}"] = _pulses(f"0402{mask:08x}", 9)
        for key, frame in {
            "zg": "040200001000",
            "anti": "040200008000",
            "incline": "040200004000",
            "program": "040280000000",
            "save_zg": "040280001000",
            "save_incline": "040280004000",
            "reset": "040288000000",
        }.items():
            expected[f"button:customatic_{key}"] = _pulses(frame, 23)
    return expected


@pytest.mark.parametrize(
    "sid",
    [
        "customatic_clarity",
        "customatic_clarity:props_write",
        "customatic_clarity:props_wwr",
        "customatic_jeromes",
        "customatic_remedy",
    ],
)
@pytest.mark.parametrize("instant", [0, 1])
def test_customatic_wire(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family="customatic")
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    info = case["info"]
    app = sid.split(":")[0].removeprefix("customatic_")
    expected_modes = {"props_write": ["write"], "props_wwr": ["write-without-response"]}.get(
        sid.partition(":")[2], ["write", "write-without-response"]
    )
    assert info["setup"]["gatt"]["properties"][TX] == expected_modes
    response = "write" in expected_modes
    assert info["time_controls"] == [] and info["setup"]["pair_primary"] is None
    commands = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    actual = defaultdict(list)
    reads = defaultdict(list)
    device = []
    published = []
    for index, op in enumerate(trace.operations, 1):
        offset = op.at_ms - commands[op.command]["at_ms"]
        if op.kind == "read":
            if op.command == RECONNECT and not reads[RECONNECT]:
                device.append(
                    [
                        commands[FAULT]["at_ms"] + 50,
                        "before:fault:link_loss",
                        "disconnect",
                        "-",
                        "",
                        "link_loss",
                    ]
                )
            short, field, value = INFO[len(reads[op.command])]
            uuid = f"0000{short}-0000-1000-8000-00805f9b34fb"
            assert op.characteristic == uuid
            reads[op.command].append(offset)
            if not response and op.command == "connect" and short == "2a26":
                device.append(
                    [
                        op.at_ms,
                        index,
                        "read_error",
                        uuid,
                        "",
                        "Firmware revision temporarily unavailable",
                    ]
                )
            else:
                device.append([op.at_ms, index, "value", uuid, value.encode().hex()])
                published.append([op.at_ms, len(device), "state", f"customatic_{field}", value])
        else:
            assert op.characteristic == TX and op.kind is response
            actual[op.command].append((offset, op.payload.hex()))
    batches = ["connect", REFRESH]
    if app == "remedy":
        batches.append(RECONNECT)
        assert commands[RECONNECT]["at_ms"] - commands[FAULT]["at_ms"] == 220
        assert commands[RECONNECT]["handles"][0] == [258, TX]
        assert commands[FAULT]["error"] == "ConnectionError"
        assert commands[FAULT]["detail"] == "Customatic requires discovered GATT services"
        assert commands[FAULT]["intended"]
    assert reads == {name: [0, 120, 240, 360, 480] for name in batches}
    assert commands["device_info:cached"]["status"] == "no_writes"
    assert trace.device == device and trace.published == published
    expected = _expected(app)
    assert actual == expected
    sent = {frame for writes in actual.values() for _, frame in writes}
    # Remedy has a dormant alternate Flat builder. Only Jerome's calls it.
    assert FROZEN_FRAMES[app] - sent == ({"040210000000"} if app == "remedy" else set())
    assert "040210000000" not in sent or app == "jeromes"
    errors = {
        "memory_recall_1": "This bed has no numbered memory positions. Use its preset buttons instead",
        "memory_program_1": "Use the bed's save buttons to save a position",
    }
    if app != "remedy":
        errors.update(
            lumbar_up=UNSUPPORTED_AXIS,
            lumbar_down=UNSUPPORTED_AXIS,
            lumbar_stop="This bed has no lumbar control",
        )
    if app == "jeromes":
        errors["lights_toggle"] = "Jerome's profile has no light control"
    assert set(commands) == {*expected, *batches, "device_info:cached", *errors}
    for name, detail in errors.items():
        row = commands[name]
        assert row["error"] == "ValueError" and row["detail"] == detail and row["intended"]
        assert "expect" not in row["call"] and not row["writes"]


def test_motor_release_cannot_be_supplied_by_the_next_action() -> None:
    bed = Customatic("customatic_clarity")
    notify = Mock()
    for mask in ("00000010", "00000003", "80000001", "10000000"):
        with pytest.raises(ValueError, match="control mask"):
            bed.respond("write", TX, bytes.fromhex("0402" + mask), 0, notify)
    bed.respond("write", TX, bytes.fromhex(BOTH), 0, notify)
    with pytest.raises(ValueError, match="without zero"):
        bed.respond("before", "-", b"", 120, notify)
    with pytest.raises(ValueError, match="release missing"):
        bed.respond("write", TX, bytes.fromhex("040208000000"), 120, notify)
    notify.assert_not_called()


def test_replay_detects_a_stuck_motor_and_stale_firmware() -> None:
    snapshot = wire_store.load(family="customatic")
    ids = ["customatic_remedy", "customatic_clarity:props_wwr"]
    remedy, clarity = (snapshot["scenarios"][sid] for sid in ids)
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire.replay(snapshot, ids, require_full=True)) == {}
        remedy["commands"]["overlap:back_and_legs"]["writes"][-1][3] = LEGS
        clarity["info"]["device"][8][4] = b"FW-2".hex()
        failures = runner.run(wire.replay(snapshot, ids, require_full=True))
    assert "command overlap:back_and_legs write" in failures[ids[0]]
    assert "published" in failures[ids[1]]
