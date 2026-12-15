"""Hush Base 1.0.5 L400 and restored NXZ200 wire evidence."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.hush_base import HushBase, build
from tests.hush_vectors import FROZEN_FRAMES

_NORDIC_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_NORDIC_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_W1_TX = "d44bc439-abfd-45a2-b575-925416129600"
_W1_RX = "d44bc439-abfd-45a2-b575-925416129601"
_L400_CASES = (("hush_base", False), ("hush_base:props_write", True))
_NXZ200 = "hush_base:restored_nxz200"
_FAULT = "fault:link_loss"
_RECONNECT = "reconnect:fault:link_loss"
_RECOVERED = "after_reconnect:back"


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
    *,
    reconnected: bool = False,
) -> dict[str, list[str]]:
    writes: dict[str, list[str]] = defaultdict(list)
    subscriptions = [("connect", rx, "notify")]
    if reconnected:
        subscriptions.append((_RECONNECT, rx, "notify"))
    subscriptions.append(("session:unsubscribe", rx, "unnotify"))
    assert [
        (op.command, op.characteristic, op.kind)
        for op in stream.operations
        if isinstance(op.kind, str)
    ] == subscriptions
    for op in stream.operations:
        if not isinstance(op.kind, str):
            assert op.characteristic == tx
            assert op.kind is response
            writes[op.command].append(op.payload.hex())
    return writes


def _verify_lease(commands: dict, stream: wire_contract.Timeline, up: str, stop: str) -> None:
    for ending, deadline, movement, release in (
        ("expire", 375, (100, 207, 314), (521,)),
        ("stop", 475, (100, 207, 314, 421), (575, 682)),
    ):
        name = f"lease:{ending}"
        row = commands[name]
        assert row["call"]["mode"] == "finite_probe"
        assert (row["ended_ms"], row["before_release"]) == (deadline, len(movement))
        assert [
            (op.at_ms - row["at_ms"], op.payload.hex())
            for op in stream.operations
            if op.command == name
        ] == [
            *((offset, up) for offset in movement),
            *((offset, stop) for offset in release),
        ]


@pytest.mark.parametrize(("sid", "response"), _L400_CASES)
@pytest.mark.parametrize("instant", [0, 1])
def test_l400_sends_clock_alarm_and_ordinary_light(
    sid: str,
    response: bool,
    instant: int,
) -> None:
    case, stream = _capture(sid, instant)
    info, commands = case["info"], case["commands"]
    assert info["receiver"] == "model"
    assert info["time_controls"] == ["clock", "alarm"]
    assert not wire_contract.missing_time_controls(case)
    assert not info.get("gaps")
    writes = _writes(stream, _NORDIC_TX, _NORDIC_RX, response, reconnected=sid == "hush_base")
    assert writes["connect"] == [
        "00",
        "01",
        "01",
        "01",
        ("6e200d080301380102030405ee", "6e200d08030138071002133843")[instant],
    ]
    assert writes["clock:sync"] == [
        ("6e200d0803013801020304210a", "6e200d08030138071002141824")[instant],
    ]
    assert writes["light:color"] == ["6e0cff017a6e0d7ffef8"]
    assert writes["light:timer"] == ["6e0b038400"]
    assert writes["light:off"] == ["75"]
    for name in ("clock:sync", "light:color", "light:timer", "light:off"):
        row = (info["second"]["commands"].get(name) if instant else None) or commands[name]
        assert row["status"] == "ok"
        assert [op.at_ms - row["at_ms"] for op in stream.operations if op.command == name] == [100]
    assert writes["alarm:set"] == [
        ("6e059c000f", "6e0528009b")[instant],  # 1436 / 40 local minutes until 03:00.
        ("6e060546bf", "6e060046ba")[instant],
    ]
    assert writes["alarm:cancel"] == ["6e05000073", "6e06000074"]
    assert [row[3:5] for row in stream.device if row[2] == "notify" and row[5] == 0] == [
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
    _verify_lease(commands, stream, "24", "6e")
    assert writes["head_up"] == ["41"] * 10 + ["6e"]
    assert writes["head_down"] == ["42"] * 10 + ["6e"]
    assert {frame for group in writes.values() for frame in group if len(frame) == 2} == {
        frame for frame in FROZEN_FRAMES["hushl400"] if len(frame) == 2
    }
    for name in ("alarm:repeat_unavailable", "light:strip_unavailable"):
        assert commands[name]["intended"] and not writes[name]


@pytest.mark.parametrize("instant", [0, 1])
def test_l400_reconnects_after_losing_a_back_tap(instant: int) -> None:
    case, stream = _capture("hush_base", instant)
    delta = case["info"]["second"]["commands"] if instant else {}
    ordered = wire_contract.ordered(case["commands"], delta)
    assert [name for name, _ in ordered][-4:] == [
        _FAULT,
        _RECONNECT,
        _RECOVERED,
        "session:unsubscribe",
    ]
    rows = dict(ordered)
    fault, reconnect = rows[_FAULT], rows[_RECONNECT]
    start = fault["at_ms"]
    assert fault["intended"]
    assert (fault["status"], fault["error"], fault["detail"], fault["elapsed_ms"]) == (
        "error",
        "ConnectionError",
        "Hush operation belongs to a previous connection",
        314,
    )
    assert reconnect["at_ms"] == start + 314
    assert reconnect["call"] == {
        "after": _FAULT,
        "first_handle": 257,
        "reconnect": rows["connect"]["call"]["start"],
    }
    assert reconnect["handles"] == [[258, _NORDIC_TX], [259, _NORDIC_RX]]
    assert reconnect["status"] == rows[_RECOVERED]["status"] == "ok"

    def writes(name: str) -> list[tuple[int, str]]:
        return [
            (op.at_ms - rows[name]["at_ms"], op.payload.hex())
            for op in stream.operations
            if op.command == name and op.kind is False
        ]

    assert writes(_FAULT) == [(100, "24"), (207, "24")]
    assert writes(_RECONNECT) == [
        (100, "00"),
        (207, "01"),
        (314, "01"),
        (421, "01"),
        (528, ("6e200d0803013801020304230c", "6e200d08030138071002141a26")[instant]),
    ]
    assert writes(_RECOVERED) == [
        *((t, "25") for t in range(100, 1170, 107)),
        (1170, "6e"),
    ]
    assert [(event[0] - start, *event[2:]) for event in stream.device if event[0] >= start] == [
        (260, "disconnect", "-", "", "link_loss"),
        (528, "notify", _NORDIC_RX, "6e09010078", 1),
        (635, "notify", _NORDIC_RX, "6e0e00037f", 1),
    ]
    assert [
        (at - start, value)
        for at, _, _, field, value in stream.published
        if at > start and field == "casper_base_events"
    ] == [
        (528, {"clock_available": {}}),
        (635, {"clock_available": {}, "light_available": {}}),
        (849, {"clock_available": {}, "light_available": {}}),
    ]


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
    assert not [row for row in stream.published if row[2] == "position"]
    _verify_lease(case["commands"], stream, "6e01002493", "6e01006edd")


@pytest.mark.parametrize(
    ("sid", "command"), [("hush_base", "alarm:set"), (_NXZ200, "alarm:repeat_set")]
)
@pytest.mark.parametrize("omit", [True, False])
def test_full_requires_an_enabled_local_alarm(sid: str, command: str, omit: bool) -> None:
    case, _ = _capture(sid, 0)
    assert wire_contract.missing_time_controls(case) == set()
    # The first instant still programs the alarm. The second must do so too.
    delta = case["info"]["second"]["commands"]
    second = {**case["commands"][command], **delta.get(command, {})}
    if omit:
        second["writes"] = []
    else:
        old_call = second["call"]
        second["call"] = {**old_call, "data": {**old_call["data"], "enabled": False}}
    delta[command] = second
    assert wire_contract.missing_time_controls(case) == {"alarm"}
    with pytest.raises(ValueError, match=r"missing time control writes: \['alarm'\]"):
        wire_store.require_full(case)


def test_replay_rejects_changed_repeat_alarm_readback() -> None:
    snapshot = wire_store.load(family="hush_base")
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [_NXZ200], require_full=True)) == {}
        events = snapshot["scenarios"][_NXZ200]["info"]["device"]
        readback = next(row for row in events if row[4] == "6e200d0501020100071e46f908")
        # Same valid record and checksum rule, but 07:31 instead of 07:30.
        readback[4] = "6e200d0501020100071f46f909"
        failure = runner.run(wire_snapshot.replay(snapshot, [_NXZ200], require_full=True))
        assert "published" in failure[_NXZ200]
