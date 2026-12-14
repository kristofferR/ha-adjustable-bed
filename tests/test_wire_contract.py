"""Exercise the exchange format independently from recapture and controller replay."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import wire_contract as contract
from scripts import wire_snapshot as wire
from scripts import wire_store

UUID = "12345678-1234-1234-1234-123456789abc"


@pytest.fixture
def case() -> dict:
    # Sorted keys put an alias before its source. Background and read traffic
    # share a timestamp, so only the recorded operation order resolves the read.
    movement = {
        "step": 1, "status": "ok", "at_ms": 10,
        "call": {"method": "move", "args": [], "kwargs": {}},
        "writes": [[0, "12345678", False, "01", 2, 5]],
    }
    return {
        "commands": {
            "again": {
                "step": 2, "at_ms": 20, "status": "same", "as": "move", "ok": "ok",
                "call": {"method": "repeat_move", "args": [], "kwargs": {}},
            },
            "background": {
                "step": 3, "status": "background", "operation_ids": [2], "call": {"background": True},
                "writes": [[0, "12345678", True, "02", 1, 0]],
            },
            "connect": {
                "step": 0, "status": "ok", "at_ms": 0, "call": {"start": ["start_notify"]},
                "writes": [[0, "12345678", "notify", "", 1, 0], [0, "12345678", "read", "", 1, 0]],
            },
            "move": movement,
        },
        "info": {
            "plan_end_ms": 25,  # The notification at 30 arrives during the drain window.
            "device": [[0, 3, "value", UUID, ""], [30, 7, "notify", UUID, "ff", 0]],
            "published": [[30, 2, "state", "running", True]],
            "second": {
                "instant": 1,
                "commands": {"move": {**movement, "writes": [[0, UUID, False, "03", 2, 5]]}},
                "device_changes": [[1, [30, 7, "notify", UUID, "00", 0]]],
                "published": [[30, 2, "state", "running", False]],
            },
        },
    }


@pytest.mark.parametrize("override", [
    {"mode": "stream"}, {"lease": "expire"}, {"stop": {"method": "stop_all"}},
    {"renew_after_ms": 800}, {"ceiling_ms": 30000},
])
def test_only_finite_taps_can_cancel_without_a_stop_action(case, override) -> None:
    call = {
        "lease": "stop", "mode": "finite_probe", "move": {"method": "preset_flat"},
        "cancel_only": True, "duration_ms": 5, "end_after_ms": 2, "ceiling_ms": None,
    }
    case["commands"]["move"]["call"] = call
    contract.ordered(case["commands"], {})
    call.update(override)
    with pytest.raises(ValueError, match="only a finite STOP"):
        contract.ordered(case["commands"], {})


def test_notification_cannot_reach_a_retired_subscription(case) -> None:
    case["commands"]["background"]["writes"] = [[0, "12345678", "unnotify", "", 1, 0]]
    with pytest.raises(ValueError, match="retired subscription"):
        contract.timeline(case, {"12345678": UUID}, 0)


def test_expand_ties_aliases_and_overlays_without_mutating_base(case) -> None:
    for instant in (1, 0):
        stream = contract.timeline(case, {"12345678": UUID}, instant)
        assert [op.at_ms for op in stream.operations] == [0, 0, 0, 10, 15, 20, 25]
        assert stream.operations[2].kind == "read"
        assert stream.operations[5].command == "again"
        assert all(op.characteristic == UUID for op in stream.operations)
        assert stream.operations[6].payload == (b"\x03" if instant else b"\x01")
        assert stream.device[1][4] == ("00" if instant else "ff")
        assert stream.published[0][-1] is (not instant)


@pytest.mark.parametrize(("path", "value", "error"), [
    (("commands", "background", "operation_ids"), [3], "unsolicited read"),
    (("commands", "again", "as"), "again", "invalid alias"),
    (("commands", "connect", "call", "start"), None, "missing startup plan"),
    (("commands", "background", "call"), {"method": "poll"}, "background marker"),
    (("info", "second", "commands", "move", "call"), {"method": "other"}, "changed plan"),
    (("commands", "move", "writes", 0, 2), 0, "GATT kind"),
    (("info", "plan_end_ms"), 19, "command after plan end"),
    (("info", "second", "plan_end_ms"), 24, "operation after plan end"),
    (("info", "device", 1, 5), 1, "subscription"),
    (("info", "device", 1, 0), 24, "input before trigger"),
    (("info", "published", 0, 0), 29, "published before input"),
    (("info", "second", "device_changes", 0, 0), 2, "device patch"),
    (("info", "interrupted_writes"), [[3, 0]], "invalid interrupted write"),
    (("info", "interrupted_writes"), [[5, 14]], "invalid interrupted write"),
    (("info", "interrupted_writes"), [[5, 15], [5, 15]], "repeated interruption"),
    (("info", "second", "interrupted_writes"), [[7, 26]], "reply to an interrupted write"),
])
def test_reject_ambiguous_or_impossible_timelines(case, path, value, error) -> None:
    obj = case
    for part in path[:-1]:
        obj = obj[part]
    obj[path[-1]] = value
    with pytest.raises(ValueError, match=error):
        contract.timeline(case, {"12345678": UUID}, int("second" in path))


def test_interruption_must_fall_within_the_recorded_write_latency(case) -> None:
    # The second write in the compressed burst starts at 15 ms.
    chars = {"12345678": UUID}
    case["info"]["interrupted_writes"] = [[5, 22]]
    contract.timeline(case, chars, 0, write_ms=7)
    case["info"]["second"]["interrupted_writes"] = [[5, 23]]
    with pytest.raises(ValueError, match="interruption after write completion"):
        contract.timeline(case, chars, 1, write_ms=7)


def test_unplanned_export_is_not_silently_accepted(tmp_path, case) -> None:
    bundle = {
        "schema": 4, "chars": {"12345678": UUID}, "capture": {"instants": [{}, {}], "write_ms": 7},
        "scenarios": {"complete": case, "unplanned": {"info": {}, "commands": {}}},
    }
    file = tmp_path / "example.json"
    file.write_text(json.dumps(bundle, sort_keys=True))
    command = [sys.executable, "-I", "-S", str(Path(contract.__file__)), str(file)]
    strict = subprocess.run(command, capture_output=True, text=True, check=False)
    assert strict.returncode == 1 and "1 without plans" in strict.stdout
    result = subprocess.run([*command, "--planned-only"], capture_output=True, text=True, check=True)
    assert "14 operations, 4 device events, 2 publications" in result.stdout


def test_boolean_publication_cannot_be_replaced_by_number() -> None:
    expected = {"info": {"published": [[10, 0, "state", "lights", False]], "device": []}, "commands": {}}
    actual = {"commands": {}, "published": [[10, 0, "state", "lights", 0]], "device": []}
    assert "published at 0" in (wire._compare_replay(expected, actual, {}) or "")


def test_opaque_command_ids_preserve_aliases_but_never_skip_the_call() -> None:
    data = wire_store.load(family="linak")
    case = data["scenarios"]["linak"]
    data["scenarios"] = {"scenario-1": case}
    commands = case["commands"]
    commands["action-5"] = commands.pop("back_up")
    alias = commands["action-25"] = commands.pop("cover:back_open")
    assert alias["as"] == "back_up"
    alias["as"] = "action-5"
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire.replay(data, require_full=True)) == {}
        # Changing only the aliased call must still change its observed writes.
        alias["call"]["action"] = "close"
        assert "command action-25" in runner.run(wire.replay(data, require_full=True))["scenario-1"]

def test_invalid_selection_must_be_silent_and_rejected_at_both_instants() -> None:
    data = wire_store.load(family="goodvibe")
    case = data["scenarios"]["goodvibe"]
    data["scenarios"] = {"rejected": case}
    assert "build_error" in case["info"]
    for instant in (0, 1):
        assert contract.timeline(case, data["chars"], instant) == ([], [], [])
    case["info"]["second"]["commands"]["extra"] = {}
    with pytest.raises(ValueError, match="rejected selection"):
        contract.timeline(case, data["chars"], 1)


async def test_declared_factory_refusal_must_match_the_actual_error(monkeypatch) -> None:
    data = wire_store.load(family="goodvibe")
    case = data["scenarios"]["goodvibe"]
    data["scenarios"] = {"rejected": case}
    info = case["info"]
    info["setup"]["rejected_selection"] = {
        "detail": info["build_error"].removeprefix("ValueError: "),
        "reason": "Synthetic negative probe",
    }
    assert await wire.replay(data, require_full=True) == {}

    async def unexpected_success(*args, **kwargs):
        return object()

    monkeypatch.setattr(wire, "_build", unexpected_success)
    failure = await wire.replay(data, require_full=True)
    assert "controller was created" in failure["rejected"]

    async def noisy_refusal(scenario, client, **kwargs):
        await client.write_gatt_char(UUID, b"test")
        raise ValueError(scenario.rejected_selection["detail"])

    monkeypatch.setattr(wire, "_build", noisy_refusal)
    failure = await wire.replay(data, require_full=True)
    assert "construction failed after activity" in failure["rejected"]


def test_rejected_control_with_a_timed_boundary_cannot_be_dropped() -> None:
    data = wire_store.load(family="langjue")
    sid = "langjue:rest_assist"
    case = data["scenarios"][sid]
    data["scenarios"] = {sid: case}
    rows = case["commands"]
    probe = next(
        row for row in rows.values()
        if row["status"] == "unsupported" and row["call"]["before"].get("wait_ms")
    )
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire.replay(data)) == {}
        probe["call"]["before"]["wait_ms"] += 1
        assert sid in runner.run(wire.replay(data))


def test_scoped_characteristics_need_a_service_for_every_expanded_operation(case) -> None:
    chars = {"12345678": UUID}
    info = case["info"]
    info["setup"] = {"gatt": {"service_scoped": True, "services": [["one", [UUID]], ["two", [UUID]]]}}
    info["gatt_services"] = {str(i): "one" for i in range(1, 8)}
    info["second"]["gatt_services"] = {**info["gatt_services"], "4": "two"}
    contract.timeline(case, chars, 1)
    del info["gatt_services"]["2"]
    with pytest.raises(ValueError, match="missing or extra GATT scope"):
        contract.timeline(case, chars, 0)
    info["second"]["gatt_services"]["4"] = "three"
    with pytest.raises(ValueError, match="wrong GATT service"):
        contract.timeline(case, chars, 1)
