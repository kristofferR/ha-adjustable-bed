"""Frozen iFit 1.1 P1 vectors and write-only session replay."""

import asyncio
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_store
from scripts import wire_snapshot as wire
from scripts.wire_beds.ifit import Ifit

_WRITER = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_SNAPSHOT = wire_store.SNAPSHOT_DIR / "ifit.json"


def test_startup_and_literal_controls_on_each_link() -> None:
    # vectors.json: startup, V-headUp and V-legDownMax.
    bed, notify = Ifit(), Mock()

    def send(frame: str) -> bytes:
        return bed.respond("write", _WRITER, bytes.fromhex(frame), 0, notify)

    for _ in range(2):
        with pytest.raises(ValueError, match="before initialization"):
            send("5a0103103000a5")
        assert send("5a0b00a5") == b""
        assert send("5a0103103000a5") == b""
        assert send("5a0103104005a5") == b""
        with pytest.raises(ValueError, match="unknown iFit control"):
            send("5a0103104006a5")
        with pytest.raises(ValueError, match="unexpected iFit GATT operation"):
            bed.respond("subscribe", "6e400003-b5a3-f393-e0a9-e50e24dcca9e", b"", 0, notify)
        bed.respond("disconnect", "-", b"", 0, notify)
    notify.assert_not_called()


@pytest.mark.parametrize("instant", [0, 1])
def test_lease_timing_voice_stop_and_screen_hold_thresholds(instant: int) -> None:
    data = wire_store.load(_SNAPSHOT)
    case = data["scenarios"]["ifit"]
    commands = case["commands"]
    stream = wire_contract.timeline(case, data["chars"], instant)
    assert not stream.device
    assert stream.operations[0] == (0, "connect", _WRITER, False, bytes.fromhex("5a0b00a5"))
    assert all(op.characteristic == _WRITER and op.kind is True for op in stream.operations[1:])

    def writes(name: str) -> list[tuple[int, str]]:
        start = commands[name]["at_ms"]
        return [(op.at_ms - start, op.payload.hex()) for op in stream.operations if op.command == name]

    for end, deadline in (("expire", 2000), ("stop", 1375)):
        name = f"lease:{end}"
        movement = [(at, "5a0103103000a5") for at in range(0, deadline, 220)]
        # V-stopCommand is the explicit voice STOP. A screen release is silence.
        stop = [(deadline + offset, "5a010310300fa5") for offset in (250, 500, 750)]
        assert commands[name]["ended_ms"] == deadline
        assert commands[name]["before_release"] == len(movement)
        assert writes(name) == movement + (stop if end == "stop" else [])
    assert writes("button:ifit_release") == []
    assert writes("probe:long_flat") == [(at, "5a0103103010a5") for at in range(0, 3000, 250)]

    for page, threshold in (("massage", 1000), ("position", 3000)):
        assert writes(f"probe:long_light_{page}") == [
            *((at, "5a0103103070a5") for at in range(0, threshold, 250)),
            (threshold, "5a0103103074a5"), (threshold + 250, "5a0103103074a5"),
        ]
    # The programming trace requires Flat and the chosen preset for three seconds.
    program = writes("button:ifit_save_zero_g")
    assert program[0] == (0, "5a0103103010a5")
    assert program[-1] == (3000, "5a0103103023a5")
    assert {frame for _, frame in program[:-1]} == {"5a0103103010a5", "5a0103103013a5"}

    # The OFF publication follows the local write completion, with no input ordinal.
    off_ms = commands["probe:long_light_position"]["at_ms"] + 3000 + data["capture"]["write_ms"]
    assert [off_ms, 0, "state", "under_bed_lights_on", False] in stream.published
    assert all(kind == "state" and key == "under_bed_lights_on" for _, _, kind, key, _ in stream.published)


def test_file_only_replay_rejects_a_changed_light_observation(monkeypatch: pytest.MonkeyPatch) -> None:
    data = wire_store.load(_SNAPSHOT)
    forbidden = Mock(side_effect=AssertionError("used capture inputs during replay"))
    for name in ("plan_commands", "capture_client", "load_inputs"):
        monkeypatch.setattr(wire, name, forbidden)

    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire.replay(data, require_full=True)) == {}
        data["scenarios"]["ifit"]["info"]["published"][-1][-1] = True
        assert "published" in runner.run(wire.replay(data, require_full=True))["ifit"]
    forbidden.assert_not_called()
