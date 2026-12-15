"""HILDING ANDERS 1.0 (1), A105 movement and release on the two HA transports."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_snapshot
from scripts.wire_beds import Route
from scripts.wire_beds.hilding_anders import build
from scripts.wire_contract import ordered, read_json, timeline
from scripts.wire_inputs import case
from tests.okin_nframe_vectors import HILDING_ANDERS_FRAMES

_SNAPSHOT = Path(__file__).parent / "fixtures/wire_snapshot/hilding_anders.json"
_TX = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_KEYS = {key: bytes.fromhex(frame) for key, frame in HILDING_ANDERS_FRAMES.items()}


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    ("sid", "response"), [("hilding_anders", True), ("hilding_anders:proxy", False)]
)
def test_hilding_anders_held_controls_and_release(sid: str, response: bool, instant: int) -> None:
    snapshot = read_json(_SNAPSHOT)
    captured = snapshot["scenarios"][sid]
    info = captured["info"]
    assert info["receiver"] == "model" and info["time_controls"] == []
    overlay = info["second"] if instant else {}
    rows = dict(ordered(captured["commands"], overlay.get("commands", {})))
    run = timeline(captured, snapshot["chars"], instant)
    assert not run.published and not overlay.get(
        "interrupted_writes", info.get("interrupted_writes")
    )
    assert all(op.characteristic == _TX and op.kind is response for op in run.operations)

    def writes(name: str) -> list[tuple[int, bytes]]:
        return [
            (op.at_ms - rows[name]["at_ms"], op.payload)
            for op in run.operations
            if op.command == name
        ]

    def press(key: str, end: int) -> list[tuple[int, bytes]]:
        return [
            *((t, _KEYS[key]) for t in range(0, end, 90)),
            *((end + t * 90, _KEYS["release"]) for t in range(11)),
        ]

    # No subscription, status parser, or idle release on these sessions.
    for name in ("connect", "back_stop", "legs_stop", "stop_all"):
        assert rows[name]["status"] == "no_writes" and not writes(name)
    for motor in ("back", "legs"):
        for action, direction in (("open", "up"), ("close", "down")):
            key = f"{motor}_{direction}"
            assert writes(key) == writes(f"hold_{key}") == press(key, 1000)
            assert writes(f"stop:{motor}_{action}") == press(key, 300)
    assert (
        writes("button:hilding_anders_lower_both")
        == writes("hold_combined_down")
        == press("combined_down", 1000)
    )
    for name, end in (("lease:expire", 2000), ("lease:stop", 1375)):
        row = rows[name]
        assert row["status"] == "ok" and row["ended_ms"] == end
        assert (row["call"]["mode"], row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (
            "stream",
            1200,
            800,
        )
        assert row["before_release"] == len(range(0, end, 90))
        assert writes(name) == press("back_up" if response else "combined_down", end)

    probes = {"preset_flat", "memory_recall_1", "memory_program_1"}
    assert {n for n, row in rows.items() if row["status"] == "error"} == (
        probes | {"fault:link_loss"} if response else probes
    )
    for name in probes:
        assert rows[name]["error"] == "ServiceValidationError" and rows[name]["intended"]
        assert not writes(name)
    if response:
        assert info["setup"]["environment"]["bluez_writers"] == {_TX: True}
        fault = rows["fault:link_loss"]
        assert (
            fault["intended"]
            and fault["error"] == "BedNotConnectedError"
            and fault["elapsed_ms"] == 180
        )
        assert writes("fault:link_loss") == [
            (0, _KEYS["combined_down"]),
            (90, _KEYS["combined_down"]),
        ]
        assert run.device == [
            [fault["at_ms"] + 150, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
        ]
        assert rows["reconnect:fault:link_loss"]["status"] == "no_writes"
        assert rows["reconnect:fault:link_loss"]["call"]["first_handle"] == 257
        assert writes("after_reconnect:lower_both") == press("combined_down", 1000)
    else:
        assert rows["connect"]["call"]["scanner"]["backend"] == "esphome_client"
        assert run.device == []


async def test_response_only_proxy_refuses_startup_and_stop_is_silent() -> None:
    scenario, layout = case("hilding_anders:proxy")
    layout["properties"][_TX] = ["write"]
    clock = wire_snapshot.FakeClock()
    recorder = wire_snapshot.Recorder(clock)
    with wire_snapshot.deterministic_process_state(), wire_snapshot.virtual_time(clock):
        configured, client = wire_snapshot.capture_client(
            scenario, recorder, layout, family="hilding_anders"
        )
        controller = await wire_snapshot._build(configured, client)
        assert await wire_snapshot._connect(controller, recorder, clock) == {
            "status": "error",
            "error": "HildingAndersResponseBackendError",
            "detail": "This HILDING ANDERS receiver requires a write mode that the selected "
            "Bluetooth route cannot use to verify release. Choose a direct Bluetooth "
            "adapter using BlueZ in Bluetooth settings.",
            "writes": [],
        }
        with pytest.raises(ConnectionError, match="The bed is not connected"):
            await controller.move_back_up()
        await controller.stop_all()
        stopped = wire_snapshot._stopped(lambda ctrl: ctrl.move_back_up())
        assert await wire_snapshot._run_command(controller, recorder, clock, stopped) == {
            "status": "no_writes"
        }
    assert recorder.operations == 0 and not recorder.device and not recorder.published


def test_receiver_requires_unique_writer_and_full_release() -> None:
    scenario, layout = case("hilding_anders")
    route = Route(scenario.bed_type, None, "example", layout, scenario.entry_data)
    layout["properties"] = {"*": ["write-without-response"]}
    recipe = build(route)
    assert recipe
    bed, notify = recipe.bed, Mock()
    assert build(Route(scenario.bed_type, None, "example", layout, {})) is None
    assert (
        bed.intended(
            "fault:link_loss",
            "BedNotConnectedError",
            "The bed is not connected. Check that it is powered on and in range, then try again.",
            declared=True,
        )
        is None
    )
    layout["properties"][_TX] = []
    assert build(route) is None
    layout["properties"][_TX] = ["write", "write-without-response"]
    assert build(route) is None
    layout["properties"][_TX] = ["write"]
    layout["services"]["another"] = [_TX]
    assert build(route) is None
    for bad in ("e5fe1600000001ff", "e5fe160000000303", "040200000001"):
        with pytest.raises(ValueError, match="HILDING ANDERS"):
            bed.respond("write", _TX, bytes.fromhex(bad), 7, notify)
    bed.respond("write", _TX, _KEYS["back_up"], 7, notify)
    with pytest.raises(ValueError, match="same key"):
        bed.respond("write", _TX, _KEYS["back_down"], 97, notify)
    for i in range(10):
        bed.respond("write", _TX, _KEYS["release"], 97 + 90 * i, notify)
    with pytest.raises(ValueError, match="incomplete"):
        bed.respond("before", "-", b"", 950, notify)
    bed.respond("write", _TX, _KEYS["release"], 997, notify)
    bed.respond("before", "-", b"", 1000, notify)
    notify.assert_not_called()


def test_replay_detects_another_key_in_place_of_stop() -> None:
    snapshot = read_json(_SNAPSHOT)
    sid = "hilding_anders:proxy"
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [sid])) == {}
        snapshot["scenarios"][sid]["commands"]["lease:stop"]["writes"][-1][3] = _KEYS[
            "combined_down"
        ].hex()
        assert runner.run(wire_snapshot.replay(snapshot, [sid]))[sid].startswith(
            "command lease:stop write"
        )
