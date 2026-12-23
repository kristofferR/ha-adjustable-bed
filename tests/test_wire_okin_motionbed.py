"""OKIN Motion Bed's write-only frames, release order and file-only replay."""

from __future__ import annotations

import asyncio
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_startup, wire_store
from scripts import wire_snapshot as wire
from scripts.wire_beds.okin_motionbed import NOTIFY, WRITE, OkinMotionBed

# Final bytes from the frozen report's exhaustive command table, not the integration.
REPORT = {
    "back_up": "e5fe160000000105",
    "back_down": "e5fe160000000204",
    "middle_up": "e5fe160000000501",
    "middle_down": "e5fe160000000afc",
    "legs_up": "e5fe160000000402",
    "legs_down": "e5fe1600000008fe",
    "release": "e5fe160000000006",
    "flat": "e5fe1621000002e3",
    "zero_g": "e5fe1621000001e4",
    "memory_1": "e5fe1621000004e1",
    "memory_2": "e5fe1621000006df",
    "preset_stop": "e5fe1621000000e5",
    "save_1": "e5fe1620000014d2",
    "save_2": "e5fe1620000016d0",
    "light_0": "e5fe1631000000d5",
    "light_1": "e5fe1631000001d4",
}
SID = "okin_motionbed"


def _send(bed: OkinMotionBed, frame: str, now_ms: int = 0, uuid: str = WRITE) -> None:
    bed.respond(
        "write", uuid, bytes.fromhex(frame), now_ms, Mock(side_effect=AssertionError("notified"))
    )


def test_every_report_frame_decodes_and_tracks_state() -> None:
    bed = OkinMotionBed()
    notify = Mock()
    # E08: a valid manual write does not depend on the subscription callback.
    _send(bed, REPORT["back_up"])
    bed.respond("subscribe", NOTIFY, b"", 0, notify)
    notify.assert_called_once_with(NOTIFY, bytes.fromhex("e2fe16"))
    for index, (action, frame) in enumerate(REPORT.items()):
        assert sum(bytes.fromhex(frame)) % 256 == 255
        _send(bed, frame, index)
        assert bed.log[-1] == (index, action)
    assert (bed.motion, bed.preset, bed.light, bed.saved) == (None, None, 1, {1, 2})
    _send(bed, REPORT["legs_down"])
    _send(bed, REPORT["memory_2"])
    assert (bed.motion, bed.preset) == ("legs_down", "memory_2")
    _send(bed, REPORT["release"])
    assert (bed.motion, bed.preset) == (None, "memory_2")
    _send(bed, REPORT["legs_up"])
    _send(bed, REPORT["preset_stop"])
    assert (bed.motion, bed.preset) == ("legs_up", None)
    with pytest.raises(ValueError, match="unexpected OKIN Motion Bed GATT operation: read"):
        bed.respond("read", NOTIFY, b"", 0, notify)
    bed.respond("disconnect", "-", b"", 0, Mock())
    assert (bed.motion, bed.preset, bed.subscribed) == (None, None, False)


@pytest.mark.parametrize(
    ("frame", "uuid", "match"),
    [
        ("e5fe160000000106", WRITE, "checksum"),
        ("e5fe16ffffffff0a", WRITE, "not an OKIN"),  # dead getAM_Data query
        ("e5fe1621000003e2", WRITE, "unknown"),
        ("e5fe1600000105", WRITE, "not an OKIN"),
        (REPORT["back_up"], NOTIFY, "FFE9"),
    ],
)
def test_altered_commands_are_rejected(frame: str, uuid: str, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        _send(OkinMotionBed(), frame, uuid=uuid)


async def test_write_without_response_only_cannot_start() -> None:
    scenario, layout = wire_inputs.case(SID)
    layout["properties"][WRITE] = ["write-without-response"]
    recorder = wire.Recorder(wire.FakeClock())
    scenario, client = wire.capture_client(scenario, recorder, layout)
    controller = await wire._build(scenario, client)
    assert scenario.startup is not None
    with pytest.raises(
        ConnectionError,
        match="^OKIN Motion Bed requires a writable FFE9 characteristic$",
    ):
        await wire_startup.run(controller, scenario.startup, scenario.scanner, None)
    assert recorder.operations == 0


@pytest.mark.parametrize("instant", [0, 1])
def test_snapshot_holds_refresh_and_release_in_report_order(instant: int) -> None:
    snapshot = wire_store.load(family=SID)
    case = snapshot["scenarios"][SID]
    commands = case["commands"]
    stream = wire_contract.timeline(case, snapshot["chars"], instant)
    assert case["info"]["time_controls"] == []
    assert not stream.published
    assert {op.payload.hex() for op in stream.operations if op.kind is True} == set(REPORT.values())
    assert all(
        (op.characteristic, op.kind) in {(WRITE, True), (NOTIFY, "notify")}
        for op in stream.operations
    )

    def writes(name: str) -> list[tuple[int, str]]:
        return [
            (op.at_ms - commands[name]["at_ms"], op.payload.hex())
            for op in stream.operations
            if op.command == name
        ]

    # The app schedules 200 ms between submissions. This controller's
    # captured refresh waits for the synthetic GATT completion, too.
    cadence = 200 + snapshot["capture"]["write_ms"]
    for axis in ("back", "middle", "legs"):
        for way in ("up", "down"):
            action = f"{axis}_{way}"
            assert writes(f"hold_{action}") == [
                *((at, REPORT[action]) for at in range(0, 1000, cadence)),
                (1000, REPORT["release"]),
            ]
    for name, action in (
        ("preset_flat", "flat"),
        ("button:motionbed_preset_stop", "preset_stop"),
        ("memory_program_2", "save_2"),
        ("switch:motionbed_light=on", "light_1"),
    ):
        assert writes(name) == [(0, REPORT[action])]
    for end, deadline in (("expire", 2000), ("stop", 1375)):
        name = f"lease:{end}"
        row = commands[name]
        held = [(at, REPORT["back_up"]) for at in range(0, deadline, cadence)]
        assert row["call"]["duration_ms"] == 1200 and row["call"]["renew_after_ms"] == 800
        assert row["ended_ms"] == deadline and row["before_release"] == len(held)
        # Explicit global STOP also sends both STOP frames after gesture cleanup.
        stop = [(deadline + 7, REPORT["release"]), (deadline + 14, REPORT["preset_stop"])]
        assert writes(name) == [
            *held,
            (deadline, REPORT["release"]),
            *(stop if end == "stop" else []),
        ]

    fault = commands["fault:link_loss"]
    reconnect = commands["reconnect:fault:link_loss"]
    assert fault["elapsed_ms"] == snapshot["capture"]["write_ms"] and fault["intended"]
    assert writes("fault:link_loss") == [(0, REPORT["back_up"])]
    assert reconnect["handles"] == [[258, WRITE], [259, NOTIFY]]
    assert writes("after_reconnect:hold") == [
        *((at, REPORT["back_up"]) for at in range(0, 500, cadence)),
        (500, REPORT["release"]),
    ]
    first_sub, drop, second_sub = stream.device
    assert first_sub == [0, 1, "notify", NOTIFY, "e2fe16", 0]
    assert drop == [
        fault["at_ms"] + 3,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ]
    assert second_sub[0] == reconnect["at_ms"]
    assert second_sub[2:] == ["notify", NOTIFY, "e2fe16", 1]


def test_file_only_replay_detects_a_changed_frame(monkeypatch: pytest.MonkeyPatch) -> None:
    snapshot = wire_store.load(family=SID)
    forbidden = Mock(side_effect=AssertionError("used capture code"))
    for name in ("plan_commands", "capture_client", "load_inputs"):
        monkeypatch.setattr(wire, name, forbidden)
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire.replay(snapshot, require_full=True)) == {}
        release = snapshot["scenarios"][SID]["commands"]["lease:expire"]["writes"][-1]
        release[3] = REPORT["preset_stop"]
        failure = runner.run(wire.replay(snapshot, [SID], require_full=True))[SID]
        assert "lease:expire" in failure
    forbidden.assert_not_called()
