"""Check the modeled receiver and wire snapshots against the sealed A71 literals."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import Mock, call

import pytest

from scripts import wire_store
from scripts.wire_beds.secret_motionbed import SecretMotionBed

FAMILY = "secret_motionbed"
RX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
TX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_VECTORS = Path(__file__).with_name("fixtures") / "secret_motionbed_vectors.json"
FRAMES = {key: bytes.fromhex(value) for key, value in json.loads(_VECTORS.read_text())["tx"].items()}


def test_receiver_gates_commands_and_applies_only_reachable_frames() -> None:
    bed = SecretMotionBed()
    notify = Mock()
    bed.respond("subscribe", TX, b"", 0, notify)
    with pytest.raises(ValueError, match="before INIT"):
        bed.respond("write", RX, FRAMES["head_up"], 249, notify)
    with pytest.raises(ValueError, match="startup window"):
        bed.respond("write", RX, FRAMES["init"], 249, notify)
    bed.respond("write", RX, FRAMES["init"], 250, notify)
    for direction, axis in (("head_up", "back_up"), ("head_down", "back_down"),
                            ("foot_up", "legs_up"), ("foot_down", "legs_down")):
        bed.respond("write", RX, FRAMES[direction], 300, notify)
        assert bed.motion == axis
    with pytest.raises(ValueError, match="Unknown .* frame"):
        # The app never sends a direction mask combining head and foot.
        bed.respond("write", RX, bytes.fromhex("2a000001010405000000"), 301, notify)
    assert bed.motion == "legs_down"
    for preset in ("flat", "zero_g", "anti_snore"):
        bed.respond("write", RX, FRAMES[preset], 600, notify)
        assert (bed.preset, bed.motion) == (preset, None)
    with pytest.raises(ValueError, match="Unknown .* frame"):
        # The corrected MEM ledger leaves this receiver M1 enum unreachable.
        bed.respond("write", RX, bytes.fromhex("2a000001030101"), 601, notify)
    assert bed.preset == "anti_snore"
    bed.respond("write", RX, FRAMES["stop"], 602, notify)
    assert (bed.motion, bed.preset) == (None, None)
    assert notify.call_args_list == [call(TX, bytes.fromhex("2a00000581")), call(TX, FRAMES["stop"])]


@pytest.mark.parametrize(
    ("route", "init_count", "stop_count"),
    [(FAMILY, 1, 1), (f"{FAMILY}:retry", 2, 2), (f"{FAMILY}:secondary", 1, 2)],
)
def test_session_and_renewed_leases_follow_the_sealed_wire(route, init_count, stop_count) -> None:
    snapshot = wire_store.load(family=FAMILY)
    chars = snapshot["chars"]
    case = snapshot["scenarios"][route]
    commands, info = case["commands"], case["info"]
    assert info["receiver"] == "model"
    assert info["setup"]["entry_data"] == {"secret_motionbed_receiver": "AA:BB:CC:DD:EE:FF"}
    assert info["published"] == info["time_controls"] == []
    assert info["second"] == {"instant": 1, "commands": {}}
    assert not info.get("gaps")
    for command in commands.values():
        for _, char, operation, *_ in command.get("writes", ()):
            if operation == "notify":
                assert chars[char] == TX
            else:
                assert chars[char] == RX and operation is False
    assert commands["connect"]["writes"][1][3:] == [
        FRAMES["init"].hex(), init_count, 1500 if init_count == 2 else 0,
    ]
    assert commands["stop_all"]["writes"][0][3:] == [
        FRAMES["stop"].hex(), stop_count, 500 if stop_count == 2 else 0,
    ]
    for name, deadline, refreshes in (("expire", 2000, 7), ("stop", 1375, 5)):
        lease = commands[f"lease:{name}"]
        assert lease["call"]["move"]["action"] == "timed_move"
        assert lease["call"]["renew_after_ms"] == 800
        assert (lease["ended_ms"], lease["before_release"]) == (deadline, refreshes)
        first, release, *remaining = lease["writes"]
        assert first[0] == 0 and first[3:] == [FRAMES["head_down"].hex(), refreshes, 300]
        assert release[0] == deadline
        assert all(row[3] == FRAMES["stop"].hex() for row in [release, *remaining])
    assert "recalls phone-local M1" in commands["memory_recall_1"]["intended"]
    assert "stores movement durations" in commands["memory_program_1"]["intended"]
    if route.endswith(":secondary"):
        # The secondary receives STOP echoes and still runs the retry.
        assert any(row[3:5] == [TX, FRAMES["stop"].hex()] for row in info["device"])


def test_busy_feedback_and_link_loss_fence_the_original_preset() -> None:
    case = wire_store.load(family=FAMILY)["scenarios"][f"{FAMILY}:retry"]
    commands = case["commands"]
    device = case["info"]["device"]
    assert [event[4] for event in device[:3]] == ["2a00000580", "2a00000581", "2a40880103aa77"]
    flat = commands["preset_flat"]
    assert flat["writes"][0][3:] == [FRAMES["flat"].hex(), 2, 707]
    assert flat["at_ms"] + 7 == device[2][0]
    lost = commands["fault:link_loss"]
    assert lost["error"] == "BedNotConnectedError" and lost["intended"]
    assert lost["writes"][0][3:] == [FRAMES["flat"].hex(), 1, 0]
    assert any(event[0:3] == [lost["at_ms"] + 100, "before:fault:link_loss", "disconnect"]
               for event in device)
    reconnect = commands["reconnect:fault:link_loss"]
    assert reconnect["status"] == "ok" and reconnect["call"]["first_handle"] == 257
    assert reconnect["writes"][1][3:] == [FRAMES["init"].hex(), 2, 1500]
    assert commands["after_reconnect:preset"]["writes"][0][3:] == [FRAMES["zero_g"].hex(), 1, 0]
