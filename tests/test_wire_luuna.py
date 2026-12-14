"""Luuna + 2.0.1 product menus, receive gates and alarm frame order."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.luuna import Luuna, build
from scripts.wire_contract import Timeline

_RISE = "luuna"
_PRO_LIGHT = "luuna:riseprolight:nordic"
_W1_TX = "d44bc439-abfd-45a2-b575-925416129600"
_W1_RX = "d44bc439-abfd-45a2-b575-925416129601"
_N1_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_N1_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_CALENDAR = ("6e200d080301380102030405ee", "6e200d08030138071002133843")
_NAME_QUERY = "6e2008060300009f"
_NAME = "6e200c06030300524d2d41b3"
_CLOCK = "6e09010078"
_LIGHT = "6e0e00037f"


def _capture(sid: str, instant: int) -> tuple[dict, Timeline]:
    snapshot = wire_store.load(family="luuna")
    case = snapshot["scenarios"][sid]
    assert case["info"]["time_controls"] == ["clock", "alarm"]
    delta = case["info"]["second"]["commands"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], delta))
    return rows, wire_contract.timeline(case, snapshot["chars"], instant, write_ms=7)


def _frames(stream: Timeline, name: str) -> list[str]:
    return [op.payload.hex() for op in stream.operations if op.command == name and op.payload]


def _replies(stream: Timeline, name: str) -> list[tuple[str, str, dict]]:
    replies = []
    for index, (at, trigger, kind, _, frame, _) in enumerate(stream.device, 1):
        if kind != "notify":
            continue
        write = stream.operations[trigger - 1]
        if write.command == name:
            assert at == write.at_ms + 7
            state = next(
                value
                for time, count, channel, key, value in stream.published
                if (time, count, channel, key) == (at, index, "state", "luuna_events")
            )
            replies.append((write.payload.hex(), frame, state))
    return replies


def test_rise_receiver_checks_route_query_order_menu_and_alarm_pair() -> None:
    scenario, layout = wire_inputs.case(_RISE)
    route = Route("luuna", scenario.protocol_variant, "different-label", layout, {})
    assert build(replace(route, variant="auto")) is None
    assert build(replace(route, bed_type="other")) is None
    props = {_W1_TX: ["write-without-response"], _W1_RX: ["notify"]}
    assert build(replace(route, layout={**layout, "properties": props})) is None
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, Luuna)
    bed, notify = recipe.bed, Mock()
    reject = bed.intended
    detail = "Action unavailable for this Luuna product"
    assert reject("head_up", "ValueError", detail, declared=False)
    assert not reject("head_up", "ValueError", detail, declared=True)
    assert not reject("back_up", "ValueError", detail, declared=False)
    assert not reject("head_up", "ValueError", "stale capability", declared=False)
    assert not reject("head_up", "TypeError", detail, declared=False)

    def write(ms: int, frame: str) -> None:
        bed.respond("write", _W1_TX, bytes.fromhex(frame), ms, notify)

    with pytest.raises(ValueError, match="GATT"):
        write(100, "6e02010071")
    bed.respond("subscribe", _W1_RX, b"", 0, notify)
    with pytest.raises(ValueError, match="startup order"):
        write(100, "6e08010178")
    for ms, frame in zip(
        (100, 207, 314, 507, 807),
        ("6e02010071", _CALENDAR[0], _NAME_QUERY, "6e08010178", "6e0a000179"),
        strict=True,
    ):
        write(ms, frame)
    with pytest.raises(ValueError, match="tick"):
        write(906, "6e01002493")
    with pytest.raises(ValueError, match="menu"):
        write(907, "6e010041b0")  # Pillow requires a Pro menu.
    with pytest.raises(ValueError, match="checksum"):
        write(907, "6e01002494")
    write(907, "6e01002493")
    with pytest.raises(ValueError, match="during refresh"):
        write(1007, "6e01002594")
    bed.respond("before", "-", b"", 1007, notify)
    with pytest.raises(ValueError, match="frame"):
        write(1007, "6e060045b9")
    write(1007, "6e05010074")
    with pytest.raises(ValueError, match="Incomplete"):
        bed.respond("before", "-", b"", 1107, notify)
    with pytest.raises(ValueError, match="immediately"):
        write(1107, "6e01002493")
    with pytest.raises(ValueError, match="preset"):
        write(1107, "6e060058cc")
    write(1107, "6e060045b9")
    assert bed.alarm == (1, 0x45)
    notify.assert_called_with(_W1_RX, bytes.fromhex("6e07010177"))


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    ("sid", "tx", "rx", "response", "down"),
    [(_RISE, _W1_TX, _W1_RX, False, "6e01002594"), (_PRO_LIGHT, _N1_TX, _N1_RX, True, "25")],
)
def test_renewal_ends_by_ceasing_refresh(
    sid: str, tx: str, rx: str, response: bool, down: str, instant: int
) -> None:
    commands, stream = _capture(sid, instant)
    assert stream.operations[0].kind == "notify"
    assert stream.operations[-1].kind == "unnotify"
    for op in stream.operations:
        if op.kind in ("notify", "unnotify"):
            assert op.characteristic == rx
        else:
            assert op.characteristic == tx and op.kind is response
    assert all(row[3] == rx for row in stream.device if row[2] == "notify")
    assert all(row[2] != "position" for row in stream.published)
    for name, deadline, count in (("lease:expire", 2000, 18), ("lease:stop", 1375, 12)):
        row = commands[name]
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert (row["ended_ms"], row["before_release"]) == (deadline, count)
        assert _frames(stream, name) == [down] * count
        assert [op.at_ms - row["at_ms"] for op in stream.operations if op.command == name] == [
            100 + 107 * i for i in range(count)
        ]
    assert commands["stop_all"]["status"] == "no_writes"


@pytest.mark.parametrize("instant", [0, 1])
def test_rise_ignores_light_announcement_and_sets_zero_gravity_alarm(instant: int) -> None:
    commands, stream = _capture(_RISE, instant)
    assert _frames(stream, "connect") == [
        "6e02010071",
        _CALENDAR[instant],
        _NAME_QUERY,
        "6e08010178",
        "6e0a000179",
    ]
    name = {"sleep_name": {"value": "RM-A"}}
    clock = {**name, "clock_available": {}}
    assert _replies(stream, "connect") == [
        (_NAME_QUERY, _NAME, name),
        ("6e08010178", _CLOCK, clock),
        ("6e0a000179", _LIGHT, clock),
    ]
    rejections = {
        "head_up": "Action unavailable for this Luuna product",
        "head_down": "Action unavailable for this Luuna product",
        "light:warm": (
            "This light operation is not available on this bed. Use the color light operations "
            "if it has a color light"
        ),
        "alarm:tv": "Choose an alarm position this bed offers",
    }
    for key, detail in rejections.items():
        row = commands[key]
        assert (row["error"], row["detail"]) == ("ValueError", detail)
        assert row["intended"] and not row["writes"]
    assert _frames(stream, "sync_clock") == [
        ("6e200d080301380102030412fb", "6e200d08030138071002140915")[instant]
    ]
    # At 03:04 UTC or 02:20 in Kathmandu, 03:05 is one or 45 minutes away.
    assert _frames(stream, "alarm:zero_g") == [("6e05010074", "6e052d00a0")[instant], "6e060045b9"]
    added = {**clock, "clock_status": "set", "clock_add_ok": {}}
    assert _replies(stream, "alarm:zero_g") == [("6e060045b9", "6e07010177", added)]
    assert _frames(stream, "alarm:cancel") == ["6e05000073", "6e06000074"]
    assert _replies(stream, "alarm:cancel") == [
        ("6e06000074", "6e07010278", {**added, "clock_status": "cancelled", "clock_cancel_ok": {}})
    ]


@pytest.mark.parametrize("instant", [0, 1])
def test_nordic_pro_light_gates_and_fresh_subscription_after_loss(instant: int) -> None:
    commands, stream = _capture(_PRO_LIGHT, instant)
    name = {"sleep_name": {"value": "RM-A"}}
    clock = {**name, "clock_available": {}}
    menu = {**clock, "light_available": {}}
    reconnect = "reconnect:fault:link_loss"
    for key, calendar in (
        ("connect", _CALENDAR[instant]),
        (reconnect, ("6e200d0803013801020304230c", "6e200d08030138071002141a26")[instant]),
    ):
        assert _frames(stream, key) == ["00", calendar, _NAME_QUERY, "01", "01"]
        assert [
            op.at_ms - commands[key]["at_ms"] for op in stream.operations if op.command == key
        ] == [0, 100, 207, 314, 507, 807]
        assert _replies(stream, key) == [
            (_NAME_QUERY, _NAME, name),
            ("01", _CLOCK, clock),
            ("01", _LIGHT, menu),
        ]
    assert _frames(stream, "sync_clock") == [
        ("6e200d08030138010203041b04", "6e200d0803013807100214121e")[instant]
    ]
    # 03:04 in the current minute wraps to tomorrow. The high byte is sent last.
    pair = (["6e05a00013", "6e060558d1"], ["6e052c009f", "6e060058cc"])[instant]
    assert _frames(stream, "alarm:tv") == pair
    assert _replies(stream, "alarm:tv") == [
        (pair[1], "6e07010177", {**menu, "clock_add_ok": {}, "clock_status": "set"})
    ]
    assert _frames(stream, "light:warm") == ["6e0cff80f96e0d460acb"]
    assert _frames(stream, "light:timer") == ["6e0b012ca6"]
    assert _frames(stream, "light:always") == ["6e0bffff77"]
    assert _frames(stream, "light:off") == ["75"]
    fault = commands["fault:link_loss"]
    assert fault["detail"] == "Luuna operation lost its physical connection"
    assert fault["error"] == "ConnectionError" and fault["intended"] and fault["elapsed_ms"] == 207
    assert _frames(stream, "fault:link_loss") == ["24"]
    assert stream.device[4] == [
        fault["at_ms"] + 150,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ]
    assert commands[reconnect]["handles"] == [[258, _N1_TX], [259, _N1_RX]]
    assert [row[5] for row in stream.device[5:]] == [1, 1, 1, 1]
    assert _frames(stream, "light:cold") == ["6e0cffff786e0dffff79"]
    assert _replies(stream, "alarm:cancel") == [
        ("6e06000074", "6e07010278", {**menu, "clock_cancel_ok": {}, "clock_status": "cancelled"})
    ]


@pytest.mark.parametrize("sid", [_RISE, _PRO_LIGHT])
def test_each_menu_key_matches_its_frozen_vector(sid: str) -> None:
    vectors = json.loads((Path(__file__).parent / "fixtures/luuna/vectors.json").read_text())
    expected = {row["id"]: row["expected_bytes"] for row in vectors}
    keys = {
        "back_up": "HeadUp",
        "back_down": "HeadDown",
        "legs_up": "FootUp",
        "legs_down": "FootDown",
        "preset_flat": "MotorReset",
        "memory_recall_1": "MemoryPosition1",
        "memory_program_1": "SaveMemoryPosition1",
        "button:luuna_antisnoring": "AntiSnoring",
        "button:luuna_antisnoring_save": "SaveAntiSnoring",
        "button:luuna_zerogravity": "ZeroGravity",
        "button:luuna_zerogravity_save": "SaveZeroGravity",
    }
    if sid == _PRO_LIGHT:
        keys.update(
            {
                "head_up": "PillowUp",
                "head_down": "PillowDown",
                "cover:lumbar_open": "LumberUp",
                "cover:lumbar_close": "LumberDown",
                "button:luuna_tvposition": "TVPosition",
                "button:luuna_tvposition_save": "SaveTVPosition",
                "button:luuna_massageheadinstensitystrengthen": "MassageHeadInstensityStrengthen",
                "button:luuna_massagefootinstensitystrengthen": "MassageFootInstensityStrengthen",
                "button:luuna_massagemodechange": "MassageModeChange",
                "button:luuna_massagemodealloff": "MassageModeAllOff",
                **{f"massage_timer_{m}": f"Massage{m}MinuteTimer" for m in (10, 20, 30)},
            }
        )
    protocol = "P2" if sid == _RISE else "P1"
    for instant in (0, 1):
        _, stream = _capture(sid, instant)
        for key, action in keys.items():
            repeats = 10 if action.endswith(("Up", "Down")) else 1
            assert _frames(stream, key) == [expected[f"{protocol}-{action}"]] * repeats


def test_replay_detects_wrong_alarm_ack_and_lost_light_menu() -> None:
    snapshot = wire_store.load(family="luuna")
    cases = snapshot["scenarios"]
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, require_full=True)) == {}
        # These are all valid notifications, but for other actions.
        cases[_RISE]["info"]["device"][3][4] = "6e07010278"
        cases[_PRO_LIGHT]["info"]["device"][2][4] = _CLOCK
        failures = runner.run(wire_snapshot.replay(snapshot, require_full=True))
    assert "published" in failures[_RISE]
    assert "light:warm" in failures[_PRO_LIGHT]
