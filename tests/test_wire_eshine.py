"""E6000 T0 checks against the frozen com.richmat.eshinesleep 1.0.1 vectors."""

from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.eshine import EshineBed, build
from scripts.wire_inputs import case

_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_NOTIFY = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_WWR = "eshine:props_wwr"
_WRITE_ERROR = "Eshine write endpoint is not resolved"


def test_receiver_requires_subscription_exit_limit_and_stop() -> None:
    bed, notify = EshineBed(missing_write=False), Mock()

    def write(frame: str, now_ms: int) -> None:
        assert bed.respond("write", _WRITE, bytes.fromhex(frame), now_ms, notify) == b""

    with pytest.raises(ValueError, match="GATT operation"):
        write("00", 0)
    bed.respond("subscribe", _NOTIFY, b"", 0, notify)
    with pytest.raises(ValueError, match="ExitLimit before controls"):
        write("24", 0)
    write("00", 0)
    write("24", 100)
    with pytest.raises(ValueError, match="100 ms refreshes"):
        write("24", 199)
    write("24", 200)
    with pytest.raises(ValueError, match="STOP before another control"):
        write("31", 300)  # Flat is a valid preset, but cannot release the motor.
    with pytest.raises(ValueError, match="boundary without STOP"):
        bed.respond("before", "-", b"", 300, notify)
    write("6e", 300)
    bed.respond("before", "-", b"", 307, notify)

    write("3c", 400)
    assert bed.light_on
    write("3c", 500)
    assert not bed.light_on
    write("5f", 600)
    assert bed.massage_deadline_ms == 600_600
    bed.respond("before", "-", b"", 600_600, notify)
    assert bed.massage_deadline_ms is None
    write("63", 600_700)
    write("5e", 600_800)
    assert bed.massage_deadline_ms is None
    notify.assert_not_called()


@pytest.mark.parametrize(("sid", "response"), [("eshine", False), ("eshine:props_write", True)])
@pytest.mark.parametrize("instant", [0, 1])
def test_capture_uses_t0_opcodes_and_both_lease_endings(
    sid: str, response: bool, instant: int
) -> None:
    data = wire_store.load(family="eshine")
    scenario = data["scenarios"][sid]
    info, commands = scenario["info"], scenario["commands"]
    timeline = wire_contract.timeline(scenario, data["chars"], instant)

    assert timeline.operations[0] == (0, "connect", _NOTIFY, "notify", b"")
    traffic = timeline.operations[1:]
    assert all(op.characteristic == _WRITE and op.kind is response for op in traffic)
    assert traffic[0] == (0, "connect", _WRITE, response, b"\x00")
    assert {op.payload for op in traffic} == {
        bytes([code])
        for code in bytes.fromhex(
            "00 24 25 26 27 3f 40 41 42 31 3c 4c 4e 48 5e 5f 63 61 46 45 69 66 6e"
        )
    }
    assert timeline.device == []
    assert info["time_controls"] == []
    assert all(kind == "state" for _, _, kind, _, _ in timeline.published)
    assert [value for _, _, _, key, value in timeline.published if key == "massage_timer"] == [
        0,
        10,
        20,
        30,
    ]

    for end, deadline, stops in (("expire", 2000, (2000,)), ("stop", 1375, (1375, 1382))):
        name = f"lease:{end}"
        row = commands[name]
        assert row["call"]["renew_after_ms"] == 800
        assert row["call"]["duration_ms"] == 1200
        assert row["ended_ms"] == deadline
        moves = [(at, b"\x24") for at in range(0, deadline, 100)]
        assert row["before_release"] == len(moves)
        assert [(op.at_ms - row["at_ms"], op.payload) for op in traffic if op.command == name] == (
            moves + [(at, b"\x6e") for at in stops]
        )


@pytest.mark.parametrize("instant", [0, 1])
def test_wwr_only_refuses_without_traffic_and_keeps_cover_failures(instant: int) -> None:
    data = wire_store.load(family="eshine")
    scenario = data["scenarios"][_WWR]
    info, commands = scenario["info"], scenario["commands"]
    delta = info["second"]["commands"] if instant else {}
    timeline = wire_contract.timeline(scenario, data["chars"], instant)
    assert timeline == ([], [], [])
    connect = delta.get("connect", commands["connect"])
    assert connect["status"] == "error"
    assert (connect["error"], connect["detail"]) == (
        "ValueError",
        "Eshine requires exactly one complete supported write/notify endpoint",
    )
    assert len(commands) == 61
    for key, row in wire_contract.ordered(commands, delta):
        if key == "connect":
            continue
        assert (row["status"], row["error"], row["detail"]) == (
            "error",
            "ConnectionError",
            _WRITE_ERROR,
        )
        assert row["intended"] and row["writes"] == []


async def test_wwr_only_requires_the_exact_cover_failure_detail() -> None:
    scenario, layout = case(_WWR)
    recipe = build(
        Route(scenario.bed_type, scenario.protocol_variant, "independent-label", layout, {})
    )
    assert recipe is not None
    name = "cover:head_open"
    altered = "Eshine write endpoint lost"
    assert recipe.bed.intended(name, "ConnectionError", _WRITE_ERROR, declared=True)
    assert recipe.bed.intended(name, "ConnectionError", altered, declared=True) is None
    data = wire_store.load(family="eshine")
    data["scenarios"][_WWR]["commands"][name]["detail"] = altered
    failures = await wire_snapshot.replay(data, [_WWR], require_full=True)
    assert f"command {name} detail" in failures[_WWR]
