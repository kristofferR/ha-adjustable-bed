"""Frozen iFit 1.1 P1 vectors and write-only session replay."""

import asyncio
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_store
from scripts import wire_snapshot as wire
from scripts.wire_beds.ifit import Ifit

_WRITER = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_SNAPSHOT = wire_store.SNAPSHOT_DIR / "ifit.json"
_INIT = "5a0b00a5"
_UP = "5a0103103000a5"
_STOP = "5a010310300fa5"
# All 35 control keys in the frozen iFit vectors.json.
_KEYS = [
    "3000",
    "3001",
    "3002",
    "3003",
    "3004",
    "3005",
    "300f",
    "3010",
    "3013",
    "3014",
    "3016",
    "3017",
    "3018",
    "3019",
    "3023",
    "3026",
    "3027",
    "3028",
    "3052",
    "3053",
    "3054",
    "3060",
    "3061",
    "3062",
    "3063",
    "306f",
    "3070",
    "3073",
    "3074",
    "4000",
    "4001",
    "4002",
    "4003",
    "4004",
    "4005",
]


def test_startup_and_literal_controls_on_each_link() -> None:
    # vectors.json: startup, V-headUp and V-legDownMax.
    bed, notify = Ifit(), Mock()

    def send(frame: str, at: int = 0) -> bytes:
        return bed.respond("write", _WRITER, bytes.fromhex(frame), at, notify)

    for _ in range(2):
        with pytest.raises(ValueError, match="before initialization"):
            send(_UP)
        assert send(_INIT) == b""
        assert send(_UP) == b""
        assert send(_UP, 220) == b""
        assert send("5a0103104005a5") == b""
        bed.respond("before", "-", b"", 440, notify)
        assert bed.refresh is None and bed.maximum == 5
        assert send(_STOP, 440) == b""
        assert bed.maximum is None
        with pytest.raises(ValueError, match="unknown iFit control"):
            send("5a0103104006a5")
        with pytest.raises(ValueError, match="unknown iFit control"):
            send("5a0103103024a5")  # The unused setMemoryInverse literal has no live getter.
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
    assert case["info"]["time_controls"] == []
    assert {op.payload.hex() for op in stream.operations} == {
        _INIT,
        *(f"5a010310{key}a5" for key in _KEYS),
    }
    assert stream.operations[0] == (0, "connect", _WRITER, False, bytes.fromhex(_INIT))
    assert all(
        op.characteristic == _WRITER and op.kind is (op.payload.hex() != _INIT)
        for op in stream.operations
    )

    def writes(name: str) -> list[tuple[int, str]]:
        start = commands[name]["at_ms"]
        return [
            (op.at_ms - start, op.payload.hex()) for op in stream.operations if op.command == name
        ]

    for end, deadline in (("expire", 2000), ("stop", 1375)):
        name = f"lease:{end}"
        movement = [(at, _UP) for at in range(0, deadline, 220)]
        # V-stopCommand is the explicit voice STOP. A screen release is silence.
        stop = [(deadline + offset, _STOP) for offset in (250, 500, 750)]
        assert commands[name]["call"]["duration_ms"] == 1200
        assert commands[name]["call"]["renew_after_ms"] == 800
        assert commands[name]["ended_ms"] == deadline
        assert commands[name]["before_release"] == len(movement)
        assert writes(name) == movement + (stop if end == "stop" else [])
    assert writes("button:ifit_release") == []
    assert writes("probe:long_flat") == [(at, "5a0103103010a5") for at in range(0, 3000, 250)]

    for page, threshold in (("massage", 1000), ("position", 3000)):
        assert writes(f"probe:long_light_{page}") == [
            *((at, "5a0103103070a5") for at in range(0, threshold, 250)),
            (threshold, "5a0103103074a5"),
            (threshold + 250, "5a0103103074a5"),
        ]
    # At coincident ticks the preset waits for the simulated Flat write to finish.
    flat = [(at, "5a0103103010a5") for at in range(0, 3000, 250)]
    write_ms = data["capture"]["write_ms"]
    for preset, recall, save in (
        ("zero_g", "13", "23"),
        ("anti_snore", "16", "26"),
        ("lounge", "17", "27"),
        ("incline", "18", "28"),
    ):
        held = [
            (at + (write_ms if at % 250 == 0 else 0), f"5a01031030{recall}a5")
            for at in range(0, 3000, 100)
        ]
        assert writes(f"button:ifit_save_{preset}") == [
            *sorted(flat + held),
            (3000, f"5a01031030{save}a5"),
        ]

    fault = commands["fault:link_loss"]
    assert stream.device == [
        [fault["at_ms"] + 3, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    assert fault["elapsed_ms"] == data["capture"]["write_ms"] and fault["intended"]
    assert writes("fault:link_loss") == [(0, _UP)]
    reconnect = "reconnect:fault:link_loss"
    assert commands[reconnect]["handles"] == [[258, _WRITER]]
    assert writes(reconnect) == [(0, _INIT)]
    assert writes("after_reconnect:hold") == [(0, _UP), (220, _UP), (440, _UP)]

    # The OFF publication follows the local write completion, with no input ordinal.
    off_ms = commands["probe:long_light_position"]["at_ms"] + 3000 + data["capture"]["write_ms"]
    assert [off_ms, 0, "state", "under_bed_lights_on", False] in stream.published
    assert all(
        source == 0 and kind == "state" and key == "under_bed_lights_on"
        for _, source, kind, key, _ in stream.published
    )


def test_file_only_replay_rejects_a_changed_light_observation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = wire_store.load(_SNAPSHOT)
    forbidden = Mock(side_effect=AssertionError("used capture inputs during replay"))
    for name in ("plan_commands", "capture_client", "load_inputs"):
        monkeypatch.setattr(wire, name, forbidden)

    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire.replay(data, require_full=True)) == {}
        data["scenarios"]["ifit"]["info"]["published"][-1][-1] = True
        assert "published" in runner.run(wire.replay(data, require_full=True))["ifit"]
    forbidden.assert_not_called()
