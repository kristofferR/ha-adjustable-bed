"""Hush Base 1.0.5 L400 and restored NXZ200 wire evidence."""

from __future__ import annotations

from collections import defaultdict
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.hush_base import HushBase, build
from tests.hush_vectors import FROZEN_FRAMES

_NORDIC_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_NORDIC_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_W1_TX = "d44bc439-abfd-45a2-b575-925416129600"
_W1_RX = "d44bc439-abfd-45a2-b575-925416129601"
_L400_CASES = (("hush_base", False), ("hush_base:props_write", True))
_NXZ200 = "hush_base:restored_nxz200"


def _bed(sid: str) -> HushBase:
    scenario, gatt = wire_inputs.case(sid)
    recipe = build(Route(scenario.bed_type, scenario.protocol_variant, "independent", gatt, {}))
    assert recipe is not None
    assert not recipe.timed_lease
    assert isinstance(recipe.bed, HushBase)
    return recipe.bed


def test_l400_requires_release_and_ordered_alarm_halves() -> None:
    bed, notify = _bed("hush_base"), Mock()

    def write(payload: str, at_ms: int) -> None:
        assert bed.respond("write", _NORDIC_TX, bytes.fromhex(payload), at_ms, notify) == b""

    bed.respond("subscribe", _NORDIC_RX, b"", 0, notify)
    for at, frame in enumerate(("00", "01", "01", "01"), 1):
        write(frame, at * 100)
    assert [call.args for call in notify.call_args_list] == [
        (_NORDIC_RX, bytes.fromhex("6e09010078")),
        (_NORDIC_RX, bytes.fromhex("6e0e00037f")),
    ]

    write("24", 500)
    with pytest.raises(ValueError, match="100 ms tick"):
        write("24", 599)
    with pytest.raises(ValueError, match="changed without STOP"):
        write("25", 600)
    with pytest.raises(ValueError, match="without release"):
        bed.respond("before", "-", b"", 600, notify)
    write("6e", 600)
    assert bed.active_key is None
    bed.respond("before", "-", b"", 600, notify)

    # s06 product 46, 257 minutes and anti-snore mode 46.
    with pytest.raises(ValueError, match="high frame arrived before low"):
        write("6e060146bb", 700)
    write("6e05010074", 700)
    with pytest.raises(ValueError, match="immediately after low"):
        write("6e", 800)
    with pytest.raises(ValueError, match="Invalid Hush countdown"):
        write("6e0601d84d", 800)  # Valid checksum, unavailable alarm mode.
    write("6e060146bb", 800)
    assert bed.countdown == (257, 0x46)
    notify.assert_called_with(_NORDIC_RX, bytes.fromhex("6e07010177"))
    write("6e05000073", 900)
    write("6e06000074", 1000)
    assert bed.countdown is None
    notify.assert_called_with(_NORDIC_RX, bytes.fromhex("6e07010278"))

    # The product-46 colour vector sends both records in one write.
    with pytest.raises(ValueError, match="Invalid Hush frame"):
        write("6e0cff017a", 1100)
    write("6e0cff017a6e0d7ffef8", 1100)
    write("6e0b038400", 1200)
    assert (bed.light_color, bed.light_seconds, bed.light_on) == ((1, 127, 254), 900, True)
    write("75", 1300)
    assert not bed.light_on
    with pytest.raises(ValueError, match="light timer"):
        write("6e0b038501", 1400)  # 901 s with a valid checksum.
    write("6e0bffff77", 1400)
    assert bed.light_seconds == 0


def _capture(sid: str, instant: int) -> tuple[dict, wire_contract.Timeline]:
    data = wire_store.load(wire_store.SNAPSHOT_DIR / "hush_base.json")
    case = data["scenarios"][sid]
    return case, wire_contract.timeline(case, data["chars"], instant)


def _writes(
    stream: wire_contract.Timeline,
    tx: str,
    rx: str,
    response: bool,
) -> dict[str, list[str]]:
    writes: dict[str, list[str]] = defaultdict(list)
    assert [op.characteristic for op in stream.operations if isinstance(op.kind, str)] == [rx, rx]
    assert [(op.command, op.kind) for op in stream.operations if isinstance(op.kind, str)] == [
        ("connect", "notify"),
        ("session:unsubscribe", "unnotify"),
    ]
    for op in stream.operations:
        if not isinstance(op.kind, str):
            assert op.characteristic == tx
            assert op.kind is response
            writes[op.command].append(op.payload.hex())
    return writes


def _verify_lease(commands: dict, writes: dict[str, list[str]], up: str, stop: str) -> None:
    for ending, deadline, offsets in (
        ("expire", 375, (521,)),
        ("stop", 475, (575, 682)),
    ):
        name = f"lease:{ending}"
        row = commands[name]
        pulses = 3 if ending == "expire" else 4
        assert row["call"]["mode"] == "finite_probe"
        assert (row["ended_ms"], row["before_release"]) == (deadline, pulses)
        assert writes[name] == [up] * pulses + [stop] * len(offsets)
        assert row["writes"][-1][0] == offsets[0]
        assert row["writes"][-1][-2] == len(offsets)
        assert row["writes"][-1][-1] == (107 if len(offsets) == 2 else 0)


@pytest.mark.parametrize(("sid", "response"), _L400_CASES)
@pytest.mark.parametrize("instant", [0, 1])
def test_l400_captures_real_writes_and_keeps_missing_clock_visible(
    sid: str,
    response: bool,
    instant: int,
) -> None:
    case, stream = _capture(sid, instant)
    info, commands = case["info"], case["commands"]
    assert info["receiver"] == "model"
    assert info["time_controls"] == ["alarm"]
    assert not wire_contract.missing_time_controls(case)
    writes = _writes(stream, _NORDIC_TX, _NORDIC_RX, response)
    assert writes["connect"] == ["00", "01", "01", "01"]
    assert writes["alarm:set"] == [
        ("6e059c000f", "6e0528009b")[instant],  # 1436 / 40 local minutes until 03:00.
        ("6e060546bf", "6e060046ba")[instant],
    ]
    assert writes["alarm:cancel"] == ["6e05000073", "6e06000074"]
    assert [row[3:5] for row in stream.device] == [
        [_NORDIC_RX, "6e09010078"],
        [_NORDIC_RX, "6e0e00037f"],
        [_NORDIC_RX, "6e07010177"],
        [_NORDIC_RX, "6e07010278"],
    ]
    events = [row[4] for row in stream.published if row[3] == "casper_base_events"]
    assert {event["clock_status"] for event in events if "clock_status" in event} == {
        "set",
        "cancelled",
    }
    assert not [row for row in stream.published if row[2] == "position"]
    _verify_lease(commands, writes, "24", "6e")
    assert writes["head_up"] == ["41"] * 10 + ["6e"]
    assert writes["head_down"] == ["42"] * 10 + ["6e"]
    assert {frame for group in writes.values() for frame in group if len(frame) == 2} == {
        frame for frame in FROZEN_FRAMES["hushl400"] if len(frame) == 2 and frame != "75"
    }
    assert (
        commands["alarm:repeat_unavailable"]["intended"] and not writes["alarm:repeat_unavailable"]
    )
    assert info["gaps"] == ["clock:sync", "light:color", "light:timer", "light:off"]
    for name in info["gaps"]:
        assert not writes[name]
        assert commands[name]["error"] == "ValueError"
        assert commands[name]["detail"] == (
            "This bed has no repeating alarm"
            if name == "clock:sync"
            else "This bed's light does not offer that operation"
        )


@pytest.mark.parametrize("instant", [0, 1])
def test_wwr_only_refuses_before_subscription_and_keeps_every_probe(instant: int) -> None:
    case, stream = _capture("hush_base:props_wwr", instant)
    assert not stream.operations and not stream.device
    commands = case["commands"]
    assert len(commands) == 51
    assert all(row["status"] == "error" and row["intended"] for row in commands.values())
    assert commands["connect"]["call"]["refusal"] == {
        "error": "ValueError",
        "detail": "No supported writable Casper Base service",
    }
    assert not case["info"].get("gaps")
    assert _bed("hush_base:props_wwr").refusal


@pytest.mark.parametrize("instant", [0, 1])
def test_restored_nxz200_clock_and_repeating_alarm_readback(instant: int) -> None:
    case, stream = _capture(_NXZ200, instant)
    assert case["info"]["time_controls"] == ["clock", "alarm"]
    assert not wire_contract.missing_time_controls(case)
    assert not case["info"].get("gaps")
    writes = _writes(stream, _W1_TX, _W1_RX, True)
    # s01 calendar record: local date and time with year relative to 1970.
    assert writes["connect"] == [
        "6e02010071",
        "6e08010178",
        "6e0a000179",
        "6e15010185",
        ("6e200d080301380102030405ee", "6e200d08030138071002133843")[instant],
    ]
    assert writes["clock:sync"] == [
        ("6e200d08030138010203041a03", "6e200d0803013807100214111d")[instant],
    ]
    assert writes["alarm:repeat_set"] == ["6e200d0501010100071e46f907"]  # s03 aux-07.
    assert writes["alarm:repeat_query"] == writes["alarm:repeat_empty"] == ["6e2008050100009c"]
    assert writes["alarm:repeat_delete"] == ["6e2008050201019f"]
    assert [row[3:5] for row in stream.device] == [
        [_W1_RX, "6e09010078"],
        [_W1_RX, "6e200d0501020100071e46f908"],
    ]
    alarm_rows = [row for row in stream.published if row[3] == "casper_base_alarms"]
    read_at = stream.device[-1][0]
    record = {"id": 1, "reserved": 0, "hour": 7, "minute": 30, "mode": 70, "mask": 249}
    assert [read_at, 2, "state", "casper_base_alarms", [record]] in alarm_rows
    assert alarm_rows[-1][4] == []
    assert case["commands"]["alarm:invalid_mode"]["intended"] and not writes["alarm:invalid_mode"]
    for command in ("head_up", "head_down"):
        assert case["commands"][command]["intended"] and not writes[command]
    _verify_lease(case["commands"], writes, "6e01002493", "6e01006edd")
