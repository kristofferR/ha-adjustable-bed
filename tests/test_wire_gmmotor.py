"""GM Control 4.6.6 W5 exchanges and the two existing compatibility probes."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.gmmotor import GMControl, build

_KBRN = "gmmotor:KBRN:right"
_TX = "00000002-3c17-d293-8e48-14fe2e4da212"
_RX = "00000003-3c17-d293-8e48-14fe2e4da212"
_UP = "6e01012494"
_STOP = "6e01016ede"
_ALL_OFF = "6e010147b7"
_QUERY = "6e2008050100009c"
_ALARM = "6e200d0501020500062d580134"
_RECONNECT = "reconnect:fault:link_loss"
_STOPS = ("head_stop", "back_stop", "legs_stop", "feet_stop", "stop_all")


def _capture(sid: str, instant: int) -> tuple[dict, wire_contract.Timeline]:
    snapshot = wire_store.load(family="gmmotor")
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    return case, wire_contract.timeline(case, snapshot["chars"], instant)


def _writes(stream: wire_contract.Timeline, name: str) -> list[str]:
    return [
        op.payload.hex()
        for op in stream.operations
        if op.command == name and isinstance(op.kind, bool)
    ]


def _feedback(stream: wire_contract.Timeline, name: str) -> list[tuple[str, str, dict]]:
    """Join each notification to its triggering write and that event's own publications."""
    result = []
    for ordinal, (at, trigger, kind, uuid, frame, subscription) in enumerate(stream.device, 1):
        if kind != "notify":
            continue
        op = stream.operations[trigger - 1]
        if op.command != name:
            continue
        assert (at, uuid) == (op.at_ms + 7, _RX)
        assert subscription == sum(row[2] == "disconnect" for row in stream.device[:ordinal])
        states = {
            key: value
            for time, count, source, key, value in stream.published
            if (time, count, source) == (at, ordinal, "state")
        }
        assert states["gmmotor_event"] in states["gmmotor_events"]
        result.append((op.payload.hex(), frame, states))
    return result


def test_receiver_checks_setup_side_release_and_alarm_mode() -> None:
    receiver = GMControl(kbrn=True)
    replies: list[tuple[str, str]] = []

    def notify(uuid: str, data: bytes) -> None:
        replies.append((uuid, data.hex()))

    def write(at: int, frame: str) -> None:
        receiver.respond("write", _TX, bytes.fromhex(frame), at, notify)

    with pytest.raises(ValueError, match="GATT operation"):
        write(0, "6e02010071")
    receiver.respond("subscribe", _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="setup or clock order"):
        write(0, "6e08010178")
    write(0, "6e02010071")
    # Timestamp and calendar vectors from the accepted menu trace.
    with pytest.raises(ValueError, match="setup or clock order"):
        write(100, "6e200d080301350b0e0c22385b")
    write(100, "6e200c0802016553f1000553")
    write(200, "6e200d080301350b0e0c22385b")
    write(500, "6e08010178")
    write(800, "6e0a000179")
    assert replies == [(_RX, "6e09010078"), (_RX, "6e0e00037f")]
    with pytest.raises(ValueError, match="checksum"):
        write(900, "6e01012493")
    with pytest.raises(ValueError, match="wrong GM Control side"):
        write(900, "6e01002493")
    write(900, _UP)
    with pytest.raises(ValueError, match="spacing"):
        write(999, _UP)
    with pytest.raises(ValueError, match="changed before release"):
        write(1000, "6e01012595")
    with pytest.raises(ValueError, match="key release"):
        receiver.respond("before", "-", b"", 1000, notify)
    write(1000, _STOP)
    assert replies[-2:] == [(_RX, "6e200a010302010203a4"), (_RX, "6e200a010302010204a5")]
    with pytest.raises(ValueError, match="invalid KBRN"):
        write(1100, "6e200d0501010500062d2401ff")  # Motion key instead of an alarm choice.
    write(1100, "6e200d0501010500062d580133")
    write(1200, _QUERY)
    assert replies[-1] == (_RX, _ALARM)


@pytest.mark.parametrize("instant", [0, 1])
def test_kbrn_right_startup_clock_and_reconnect(instant: int) -> None:
    case, stream = _capture(_KBRN, instant)
    info = case["info"]
    assert info["setup"]["entry_data"] == {"product_type": "KBRN", "gmmotor_side": "right"}
    assert info["time_controls"] == ["clock", "alarm"]
    assert [(op.command, op.characteristic) for op in stream.operations if op.kind == "notify"] == [
        ("connect", _RX),
        (_RECONNECT, _RX),
    ]
    assert all(
        op.characteristic == _TX and op.kind is True
        for op in stream.operations
        if op.kind != "notify"
    )
    # UTC and Kathmandu, including the app's whole-hour zone byte.
    start, sync, reconnect = (
        (
            ("6e200c080201695735a5003f", "6e200d080301380102030405ee"),
            ("6e200c080201695735d60070", "6e200d0803013801020304361f"),
            ("6e200c080201695735dc0076", "6e200d080301380102030500ea"),
        ),
        (
            ("6e200c0802016a57eef00549", "6e200d08030138071002133843"),
            ("6e200c0802016a57ef21057b", "6e200d08030138071002142d39"),
            ("6e200c0802016a57ef270581", "6e200d0803013807100214333f"),
        ),
    )[instant]
    for name, clock in (("connect", start), (_RECONNECT, reconnect)):
        assert _writes(stream, name) == ["6e02010071", *clock, "6e08010178", "6e0a000179"]
        assert [
            op.at_ms - case["commands"][name]["at_ms"]
            for op in stream.operations
            if op.command == name
        ] == [0, 0, 100, 200, 507, 814]
    assert _writes(stream, "sync_clock") == list(sync)
    for name in ("connect", "menu:refresh"):
        assert [(tx, rx, state["gmmotor_event"]) for tx, rx, state in _feedback(stream, name)] == [
            ("6e08010178", "6e09010078", "clock_capability"),
            ("6e0a000179", "6e0e00037f", "light_capability"),
        ]
    ((tx, rx, state),) = _feedback(stream, _RECONNECT)
    assert (tx, rx, state["gmmotor_events"]) == (
        "6e0a000179",
        "6e0e00037f",
        {"light_capability": None},
    )


@pytest.mark.parametrize("instant", [0, 1])
def test_kbrn_buttons_and_holds_follow_frozen_materials(instant: int) -> None:
    case, stream = _capture(_KBRN, instant)
    vectors = json.loads((Path(__file__).parent / "fixtures/gmmotor_vectors.json").read_text())
    choices = dict(vectors["profile_metadata"]["KBRN"][5])
    assert [0, 0, "state", "gmmotor_profile", "KBRN"] in stream.published
    assert [0, 0, "state", "gmmotor_alarm_choices", choices] in stream.published
    right = {
        (tuple(material), long): frame
        for material, forms in vectors["builder_vectors"]
        for side, single, long, frame in forms
        if side == 1 and not single
    }
    commands = case["commands"]
    for name in _STOPS:
        assert _writes(stream, name) == [_ALL_OFF, _STOP]
    for index, vector in enumerate(vectors["profiles"]["KBRN"]):
        material, _ = vectors["ui_vectors"][vector]
        item, gesture = tuple(material[:-1]), material[-1]
        hold, button = f"hold_gm_{index}", f"button:gm_{index}"
        if item[0] == "deviceFunctionItemPhoneLight":
            assert hold not in commands and button not in commands
            continue
        frame = right[item, False]
        if gesture == 3:
            expected = [frame]
            long = button + "_long"
            assert _writes(stream, long) == [right[item, True]]
            assert [
                op.at_ms - commands[long]["at_ms"] for op in stream.operations if op.command == long
            ] == [3000]
        elif gesture == 1:
            expected = [frame] * 10 + [_STOP]
            assert [
                op.at_ms - commands[hold]["at_ms"] for op in stream.operations if op.command == hold
            ] == [*(100 + 107 * tick for tick in range(10)), 1163]
        else:
            assert gesture == 0
            expected = [frame, _STOP]
        assert _writes(stream, hold) == expected
        if item[0] == "deviceFunctionItemTitleMassage":
            assert button not in commands
        elif index in (19, 20, 21):
            assert _writes(stream, f"massage_timer_{(index - 18) * 10}") == expected
        else:
            assert _writes(stream, button) == expected


@pytest.mark.parametrize("instant", [0, 1])
def test_finite_expiry_and_stop_publish_travel_until_release(instant: int) -> None:
    case, stream = _capture(_KBRN, instant)
    assert case["commands"]["head:sub_tick"]["status"] == "no_writes"
    for name, end, ticks, stops, first_angle in (
        ("lease:expire", 585, 5, ((628, _STOP),), 3),
        ("lease:stop", 350, 3, ((414, _STOP), (514, _ALL_OFF), (621, _STOP)), 8),
    ):
        row = case["commands"][name]
        call = row["call"]
        assert (call["mode"], call["end_after_ms"], call["move"]["args"]) == (
            "finite_probe",
            end,
            ["gm_3", 1000],
        )
        assert [
            (op.at_ms - row["at_ms"], op.payload.hex())
            for op in stream.operations
            if op.command == name
        ] == [
            *((100 + tick * 107, _UP) for tick in range(ticks)),
            *stops,
        ]
        # The first STOP releases the key. An explicit scheduler STOP adds no travel.
        assert [
            (tx, state["gmmotor_events"]["motor_angle"]) for tx, _, state in _feedback(stream, name)
        ] == [
            (_UP if step < ticks else _STOP, {"position": 1, "angle": first_angle + step})
            for step in range(ticks + 1)
        ]


@pytest.mark.parametrize("instant", [0, 1])
def test_enabled_alarm_survives_loss_but_requires_fresh_menu_reply(instant: int) -> None:
    case, stream = _capture(_KBRN, instant)
    commands = case["commands"]
    ((tx, rx, state),) = _feedback(stream, "light:timeout")
    assert (tx, rx, state["gmmotor_events"]["rgb_timer"]) == (
        "6e0b003eb7",
        "6e200a040202000102a3",
        62,
    )
    assert _writes(stream, "alarm:set") == ["6e200d0501010500062d580133"]
    request = commands["alarm:set"]["call"]["data"]
    assert request["enabled"] is True and request["status"] == 1
    assert request["mode"] == "deviceFunctionItemTVPosition"
    fault = commands["fault:link_loss"]
    assert fault["intended"] and fault["error"] == "ConnectionError" and fault["elapsed_ms"] == 207
    assert _writes(stream, "fault:link_loss") == [_UP]
    assert [row for row in stream.device if row[2] == "disconnect"] == [
        [fault["at_ms"] + 150, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    denied = commands["alarm:missing_reply"]
    assert denied["intended"] and denied["error"] == "ValueError" and not denied["writes"]
    assert commands["menu:refresh"]["at_ms"] - denied["at_ms"] == 5000
    assert _writes(stream, "fault:after_reconnect") == [_UP, _STOP]
    ((tx, rx, state),) = _feedback(stream, "alarm:query")
    assert (tx, rx) == (_QUERY, _ALARM)
    assert state["gmmotor_alarms"] == [
        {"id": 5, "repeat": 0, "hour": 6, "minute": 45, "mode": 88, "status": 1}
    ]
    assert _writes(stream, "alarm:delete") == ["6e200805020105a3"]
    assert _writes(stream, "alarm:empty") == [_QUERY] and not _feedback(stream, "alarm:empty")
    assert stream.published[-1][3:] == ["gmmotor_alarms", []]


@pytest.mark.parametrize("mutation", ["disabled_status", "missing_second_write"])
def test_full_requires_an_enabled_repeat_alarm_at_both_instants(mutation: str) -> None:
    case, _ = _capture(_KBRN, 0)
    alarm = case["commands"]["alarm:set"]
    if mutation == "disabled_status":
        alarm["call"]["data"]["status"] = 0
    else:
        case["info"]["second"]["commands"]["alarm:set"] = {
            **alarm,
            "status": "no_writes",
            "writes": [],
        }
    assert wire_contract.missing_time_controls(case) == {"alarm"}
    with pytest.raises(ValueError, match="missing time control writes"):
        wire_store.require_full(case)


def test_replay_detects_another_valid_alarm_time() -> None:
    snapshot = wire_store.load(family="gmmotor")
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [_KBRN], require_full=True)) == {}
        replies = snapshot["scenarios"][_KBRN]["info"]["device"]
        alarm = next(row for row in replies if row[4] == _ALARM)
        alarm[4] = "6e200d0501020500062e580135"  # 06:46 with a valid checksum.
        failures = runner.run(wire_snapshot.replay(snapshot, [_KBRN], require_full=True))
        assert "published" in failures[_KBRN]


@pytest.mark.parametrize("instant", [0, 1])
def test_empty_fallback_has_stop_but_no_clock_sync(instant: int) -> None:
    case, stream = _capture("gmmotor", instant)
    assert stream.operations[0].kind == "notify" and stream.operations[0].characteristic == _RX
    assert all(op.kind is False and op.characteristic == _TX for op in stream.operations[1:])
    assert _writes(stream, "connect") == ["6e02010071", "6e08010178", "6e0a000179"]
    assert all(_writes(stream, name) == ["6e010047b6", "6e01006edd"] for name in _STOPS)
    assert case["commands"]["sync_clock"]["intended"] and not case["info"]["time_controls"]


@pytest.mark.parametrize("instant", [0, 1])
def test_existing_mm_refusal_and_sxb_traffic(instant: int) -> None:
    mm, refused = _capture("gmmotor_sleep_mm", instant)
    assert not refused.operations and not refused.device
    assert {name for name, row in mm["commands"].items() if row.get("intended")} == {
        "connect",
        "sync_clock",
        "switch:gmmotor_sleep_live=on",
    }
    sxb, compat = _capture("gmmotor_sleep_sxb", instant)
    assert sxb["info"]["time_controls"] == ["clock"]
    assert compat.operations[0].kind == "notify" and compat.operations[0].characteristic == _RX
    assert not compat.device
    assert all(op.kind is True and op.characteristic == _TX for op in compat.operations[1:])
    time = (b'{"ts":1767323045,"utc":0}', b'{"ts":1784147696,"utc":5}')[instant]
    assert [(op.command, op.payload) for op in compat.operations[1:]] == [
        (
            "connect",
            bytes.fromhex("0001010027000011034355442000") + b'{"id":1,"cmd":"s_part","val":12}',
        ),
        (
            "connect",
            bytes.fromhex("000201003e000011034355443700")
            + b'{"id":2,"cmd":"s_time","val":'
            + time
            + b"}",
        ),
        (
            "sync_clock",
            bytes.fromhex("000301003e000011034355443700")
            + b'{"id":3,"cmd":"s_time","val":'
            + time
            + b"}",
        ),
        (
            "switch:gmmotor_sleep_live=on",
            bytes.fromhex("000401003c000011034355443500")
            + b'{"id":4,"cmd":"q_realtime","val":{"type":0,"time":1}}',
        ),
    ]


def test_refusals_require_the_exact_layout_and_failure() -> None:
    _, layout = wire_inputs.case("gmmotor_sleep_mm")
    route = Route("gmmotor_sleep_mm", None, "arbitrary", layout, {})
    recipe = build(route)
    assert recipe
    detail = "GM Control sleep module lacks its selected write/notify pair"
    assert recipe.bed.intended("connect", "ValueError", detail, declared=False)
    assert not recipe.bed.intended("connect", "ValueError", "unexpected", declared=False)
    layout["properties"][_RX] = ["notify"]
    assert build(route) is None
    fallback = GMControl(kbrn=False)
    kbrn = GMControl(kbrn=True)
    assert fallback.intended(
        "sync_clock", "ValueError", "This bed model has no alarms", declared=False
    )
    assert not kbrn.intended(
        "sync_clock", "ValueError", "This bed model has no alarms", declared=False
    )
    assert not kbrn.intended(
        "fault:link_loss", "ConnectionError", "GM Control session is not ready", declared=True
    )
