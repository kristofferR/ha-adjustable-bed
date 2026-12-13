"""Independent app vectors and timing for the ORE comfort-bed variants."""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from scripts import wire_inputs, wire_store
from scripts import wire_snapshot as wire
from scripts.wire_beds.ore_comfort_bed import OreComfortBed

FAMILY = "ore_comfort_bed"
TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
RX = "0000ffe4-0000-1000-8000-00805f9b34fb"

# Literal frames from the exhaustive tables in the six reports.
RELEASE = "e5fe160000000006"
BACK_DOWN = "e5fe160000000204"
THIRD_UP = "e5fe1600000010f6"
LUMBAR_DOWN = "e5fe160000008086"
SAVE_A = "e5fe1620000008de"
RECALL_A = "e5fe1601000008fd"
LIGHT_ON = "e5fe1631000001d4"
LIGHT_OFF = "e5fe1631000000d5"
TIMERS = ("e5fe1610000030c6", "e5fe1610000031c5", "e5fe1610000032c4")
STOP_RESTART = (
    "e5fe1610000012e4",
    "e5fe1611000011e4",  # Set head 2 and foot 1.
    "e5fe1610000010e6",
    "e5fe1611000010e5",  # Stop both zones.
    "e5fe1610000023d3",
    "e5fe1610000012e4",
    "e5fe1611000011e4",  # Restore wave/head/foot.
)


def _no_reply(uuid: str, frame: bytes) -> None:
    pytest.fail(f"Unexpected incoming ORE frame on {uuid}: {frame.hex()}")


def _write(bed: OreComfortBed, frame: str, at: int, *, uuid: str = TX) -> None:
    assert bed.respond("write", uuid, bytes.fromhex(frame), at, _no_reply) == b""


def test_valid_frames_update_independent_controls() -> None:
    bed = OreComfortBed(2)
    _write(bed, THIRD_UP, 0)
    _write(bed, THIRD_UP, 100)
    assert bed.motion == ("combined", "up")
    _write(bed, RELEASE, 200)
    assert bed.motion is None

    _write(bed, SAVE_A, 300)
    _write(bed, RECALL_A, 400)
    assert bed.saved == {"a"}
    assert bed.preset == "a"
    _write(bed, RELEASE, 500)
    assert bed.preset is None

    _write(bed, LIGHT_ON, 600)
    assert bed.light is True
    _write(bed, LIGHT_OFF, 700)
    assert bed.light is False
    _write(bed, TIMERS[-1], 800)
    for at, frame in enumerate(STOP_RESTART, start=9):
        _write(bed, frame, at * 100)
        if at == 12:
            assert bed.levels == {"head": 0, "foot": 0}
    assert bed.levels == {"wave": 3, "head": 2, "foot": 1}
    assert bed.timer_minutes == 30  # The last duration word survives the two zone-off writes.


@pytest.mark.parametrize(
    ("frame", "uuid", "message"),
    [
        ("e5fe160000000205", TX, "checksum"),
        ("e6fe160000000203", TX, "eight-byte E5 FE 16"),
        (BACK_DOWN, RX, "FFE9"),
        (LUMBAR_DOWN, TX, "selected screen"),
        ("e5fe1610000014e2", TX, "unrecognized command"),  # Valid checksum, head level 4.
    ],
)
def test_altered_frames_are_rejected(frame: str, uuid: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        _write(OreComfortBed(2), frame, 100, uuid=uuid)


def test_movement_requires_paced_refresh_and_release() -> None:
    bed = OreComfortBed(2)
    _write(bed, BACK_DOWN, 0)
    with pytest.raises(ValueError, match="before 100 ms"):
        _write(bed, BACK_DOWN, 99)
    with pytest.raises(ValueError, match="left running"):
        bed.respond("before", "-", b"", 200, _no_reply)
    _write(bed, RELEASE, 200)
    assert bed.respond("before", "-", b"", 200, _no_reply) == b""


@pytest.mark.parametrize(("motors", "axis"), [(3, "head"), (4, "waist")])
def test_selected_motor_screen_remaps_the_third_axis(motors: int, axis: str) -> None:
    inputs = wire_inputs.load_inputs(FAMILY)
    scenario = replace(
        inputs.scenarios["keeson:okin_comfort_bed"],
        entry_data={"motor_count": motors},
        environment={"motor_count": motors},
    )
    result = asyncio.run(wire.capture_scenario(scenario, inputs.layouts[FAMILY]))
    commands = result["commands"]
    assert "gaps" not in result
    assert "cover:both_open" not in commands
    move = commands.get(f"cover:{axis}_open", {})
    if move.get("status") == "same":
        move = commands[move["as"]]
    assert [row[3] for row in move["writes"]] == [THIRD_UP, RELEASE]
    if motors == 4:
        assert [row[3] for row in commands["lumbar_down"]["writes"]] == [LUMBAR_DOWN, RELEASE]

    bed = OreComfortBed(motors)
    _write(bed, THIRD_UP, 0)
    assert bed.motion == (axis, "up")


def test_all_eight_captures_pin_write_modes_and_both_lease_endings() -> None:
    snapshot = wire_store.load(family=FAMILY)
    assert len(snapshot["scenarios"]) == 8
    interval = 100 + snapshot["capture"]["write_ms"]
    for sid, scenario in snapshot["scenarios"].items():
        info, commands = scenario["info"], scenario["commands"]
        assert info["receiver"] == "model"
        assert info["device"] == info["time_controls"] == []
        assert info["second"] == {"commands": {}, "instant": 1}
        response = sid == "keeson:americanstar:props_write"
        for command in commands.values():
            for _, uuid, mode, *_ in command.get("writes", []):
                assert (uuid, mode) == ("0000ffe9", response)

        expire, stop = commands["lease:expire"], commands["lease:stop"]
        assert expire["ended_ms"] == 2000 and expire["before_release"] == 19
        assert stop["ended_ms"] == 1375 and stop["before_release"] == 13
        assert expire["writes"] == [
            [0, "0000ffe9", response, BACK_DOWN, 19, interval],
            [19 * interval + 100, "0000ffe9", response, RELEASE, 1, 0],
        ]
        assert stop["writes"] == [
            [0, "0000ffe9", response, BACK_DOWN, 13, interval],
            [stop["ended_ms"] + 100, "0000ffe9", response, RELEASE, 2, interval],
        ]
        assert [
            commands[f"massage_timer_{minutes}"]["writes"][0][3] for minutes in (10, 20, 30)
        ] == list(TIMERS)
        assert commands["massage:stop_then_start"]["writes"] == [
            [100 + i * interval, "0000ffe9", response, frame, 1, 0]
            for i, frame in enumerate(STOP_RESTART)
        ]
