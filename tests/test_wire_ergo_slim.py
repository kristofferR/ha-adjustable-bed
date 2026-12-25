"""Ergo Slim 1.3 layout vectors, repaired dismissal, timer and GATT cases."""

import json
from collections import defaultdict
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.ergo_slim import ErgoSlim, build

_APP = "ergo_slim"
_SIDS = {"A": _APP, "B": "ergo_slim:B", "C": "ergo_slim:C"}
_TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
_RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
_FIRST = "0000fff3-0000-1000-8000-00805f9b34fb"
_LAST_TX = "0000fff1-0000-1000-8000-00805f9b34fb"
_LAST_RX = "0000fff2-0000-1000-8000-00805f9b34fb"
_LIMIT = "Each alarm table supports at most 3 enabled records"
_RECONNECT = "reconnect:fault:link_loss"
_PATH = Path(__file__).parent / "fixtures/keeson_layout_app/vectors.json"
_VECTORS = {item["id"]: item for item in json.loads(_PATH.read_text())["com-sfd-slim"]["vectors"]}


def _frame(name: str) -> str:
    return bytes.fromhex(_VECTORS[name]["expected_bytes"].split(";")[0]).hex()


_ZERO = _frame("control_zero_frame")
_DISMISS = "e180049a"


@pytest.mark.parametrize("role", [_TX, _RX])
async def test_missing_role_blocks_the_remote(role: str) -> None:
    scenario, _ = wire_inputs.case(_APP)
    layout = {"services": {_FIRST: [role]}}
    assert build(Route(_APP, None, _APP, layout, scenario.entry_data)) is None
    case = await wire_snapshot.capture_scenario(scenario, layout, family=_APP)
    connect = case["commands"]["connect"]
    assert (connect["error"], connect["detail"], connect["writes"]) == (
        "ConnectionError",
        "The selected app requires both write and notification characteristics",
        [],
    )
    assert case["commands"]["head_up"]["writes"] == []


def test_independent_last_roles_and_remote_guards() -> None:
    scenario, layout = wire_inputs.case(_SIDS["C"])
    route = Route(_APP, None, "arbitrary", layout, scenario.entry_data)
    assert build(replace(route, entry_data={"product_type": "D"})) is None
    assert build(replace(route, variant="other")) is None
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, ErgoSlim)
    bed, notify = recipe.bed, Mock()

    def write(frame: str) -> None:
        bed.respond_gatt("write", _LAST_TX, _TX, bytes.fromhex(frame), 0, notify)

    with pytest.raises(ValueError, match="subscription"):
        write(_frame("rtc_local_fields"))
    with pytest.raises(ValueError, match="last match"):
        bed.respond_gatt("subscribe", _FIRST, _RX, b"", 0, notify)
    bed.respond_gatt("subscribe", _LAST_RX, _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="last match"):
        bed.respond_gatt("write", _FIRST, _TX, bytes.fromhex(_frame("rtc_local_fields")), 0, notify)
    with pytest.raises(ValueError, match="clock initialization"):
        write(_frame("C.memory_2"))
    write(_frame("rtc_local_fields"))
    assert bed.clock == datetime(2026, 10, 26, 18, 6, 32)
    with pytest.raises(ValueError, match="checksum"):
        write("e5fe160100000004")
    with pytest.raises(ValueError, match="Unknown key"):
        write(_frame("B.music"))
    write(_frame("C.memory_2"))
    with pytest.raises(ValueError, match="before release"):
        write(_frame("C.m3_out"))
    with pytest.raises(ValueError, match="key release"):
        bed.respond("before", "-", b"", 0, notify)
    write(_ZERO)
    write(_frame("C.flat"))
    with pytest.raises(ValueError, match="pulse repeated"):
        write(_frame("C.flat"))
    write(_ZERO)
    write(_DISMISS)
    with pytest.raises(ValueError, match="Incomplete"):
        bed.respond("before", "-", b"", 0, notify)
    with pytest.raises(ValueError, match="four consecutive"):
        write(_ZERO)
    for _ in range(3):
        write(_DISMISS)
    bed.respond("before", "-", b"", 0, notify)
    notify.reset_mock()
    with pytest.raises(ValueError, match="alarm record"):
        write("ed800307050b03000000000000000075")  # Missing weekly marker.
    # The app narrows a negative 90-second delay to 00 FF E2.
    write("ed800200ffe2030000000000000000ac")
    with pytest.raises(ValueError, match="alarm record"):
        write("ed80020001e2030000000000000000aa")  # Mixed signs.
    write(_frame("weekly_monday_wednesday_sunday"))
    assert not bed.intended("alarm:overflow", "ValueError", _LIMIT, declared=True)
    write("ed800307058b03081e8100090f8203b1")
    assert bed.intended("alarm:overflow", "ValueError", _LIMIT, declared=True)
    assert not bed.intended("alarm:overflow", "ValueError", _LIMIT, declared=False)
    assert not bed.intended("alarm:overflow", "ValueError", "other", declared=True)
    assert not bed.intended("alarm:weekly", "ValueError", _LIMIT, declared=True)
    notify.assert_not_called()


@pytest.mark.parametrize(("style", "other"), [("A", "B.massage_timer"), ("B", "C.m3_out")])
def test_layout_specific_controls_are_not_interchangeable(style: str, other: str) -> None:
    scenario, layout = wire_inputs.case(_SIDS[style])
    recipe = build(Route(_APP, None, "arbitrary", layout, scenario.entry_data))
    assert recipe
    notify = Mock()
    recipe.bed.respond("subscribe", _RX, b"", 0, notify)
    recipe.bed.respond("write", _TX, bytes.fromhex(_frame("rtc_local_fields")), 0, notify)
    with pytest.raises(ValueError, match="Unknown key"):
        recipe.bed.respond("write", _TX, bytes.fromhex(_frame(other)), 100, notify)


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("style", _SIDS)
def test_remote_sequences_and_alarm_dispatch(style: str, instant: int) -> None:
    snapshot = wire_store.load(family=_APP)
    case = snapshot["scenarios"][_SIDS[style]]
    info = case["info"]
    change = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], change.get("commands", {})))
    assert info["receiver"] == "model" and info["time_controls"] == ["clock", "alarm"]
    assert not change.get("gaps", info.get("gaps"))
    assert not change.get("interrupted_writes", info.get("interrupted_writes"))
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    services = change.get("gatt_services", info.get("gatt_services", {}))
    for ordinal, op in enumerate(trace.operations, 1):
        if op.kind == "notify":
            assert op.characteristic == _RX
        else:
            assert op.characteristic == _TX and op.kind is (style != "C")
        if style == "C":
            assert services[str(ordinal)] == (_LAST_RX if op.kind == "notify" else _LAST_TX)
        writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
    reconnect = {
        "A": ("e780017e0002030428e8", "e780017e061002141fce"),
        "B": ("e780017e000203042be5", "e780017e0610021422cb"),
        "C": ("e780017e000203042ce4", "e780017e0610021423ca"),
    }
    assert writes.pop("connect") == [
        (0, ""),
        (0, ("e780017e00020304050b", "e780017e0610021338b6")[instant]),
    ]
    assert writes.pop(_RECONNECT) == [(0, ""), (0, reconnect[style][instant])]
    assert writes.pop("sync_clock") == [
        (0, ("e780017e0002030412fe", "e780017e0610021409e4")[instant])
    ]
    down = _frame(f"{style}.head_down")
    assert writes.pop("fault:link_loss") == [(0, down), (107, down)]

    def held(name: str, frame: str) -> None:
        sequence = writes.pop(name)
        release_at, release = sequence.pop()
        assert release_at in (1000, 1001) and release == _ZERO
        assert sequence == [(i * 107, frame) for i in range(10)]

    # C's memory keys, B's Music and A's Reset are held like motor keys.
    for name, vector in _VECTORS.items():
        if vector["inputs"].get("style") != style:
            continue
        key, behavior, frame = vector["action"], vector["inputs"]["behavior"], _frame(name)
        button = "preset_flat" if key == "flat" else "button:" + key
        if behavior == "timed":
            assert writes.pop(button) == [(0, frame), (307, _ZERO)]
        elif behavior == "single":
            assert writes.pop(button) == [(0, frame)]
        else:
            assert behavior == "held"
            held(f"hold_{key}", frame)
            if key not in ("head_up", "head_down", "foot_up", "foot_down"):
                held(button, frame)
                continue
            axis, direction = key.split("_")
            alias, motor = ("head", "back") if axis == "head" else ("feet", "legs")
            action = "open" if direction == "up" else "close"
            held(f"{alias}_{direction}", frame)
            held(f"{motor}_{direction}", frame)
            held(f"cover:{motor}_{action}", frame)
            assert writes.pop(f"stop:{motor}_{action}") == [
                (0, frame),
                (107, frame),
                (214, frame),
                (300, _ZERO),
                (307, _ZERO),
            ]
    for axis in ("head", "back", "feet", "legs", "cover:back", "cover:legs"):
        assert writes.pop(f"{axis}_stop") == [(0, _ZERO)]
    assert writes.pop("stop_all") == [(0, _ZERO)]
    if style == "A":
        assert writes.pop("after_reconnect:level") == [(0, _frame("A.level"))]
    else:
        for command in ("timer:next", "after_reconnect:timer"):
            assert writes.pop(command) == [(0, _frame(f"{style}.massage_timer")), (307, _ZERO)]
    control = {"A": "head_up", "B": "music", "C": "m3_out"}[style]
    for end, count, tail in (
        ("expire", 19, [(2000, _ZERO)]),
        ("stop", 13, [(1375, _ZERO), (1382, _ZERO)]),
    ):
        name = f"lease:{end}"
        row = rows[name]
        assert row["call"]["move"]["args"] == [control, 30000]
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert (row["before_release"], row["ended_ms"]) == (count, tail[0][0])
        if style == "B" and end == "stop":
            head_up = _frame("B.head_up")
            tail = [tail[0], (1382, head_up), (1482, head_up), (1489, _ZERO)]
        held_frame = _frame(f"{style}.{control}")
        assert writes.pop(name) == [(i * 107, held_frame) for i in range(count)] + tail

    assert writes.pop("rename_device") == [(0, "ef0242656400000000000000000000000003")]
    assert writes.pop("rename:limit") == [(0, _frame("name_ascii_max_ui_length"))]
    for name in ("stop_wake_routine", "button:dismiss_alarm"):
        assert writes.pop(name) == [(i * 207, _DISMISS) for i in range(4)]
        assert list(rows.values())[rows[name]["step"] + 1]["at_ms"] == rows[name]["at_ms"] + 828
    delay = ("ed800201123703000000000000000043", _frame("one_shot_plus_2h3m4s"))[instant]
    assert writes.pop("alarm:once") == [(0, delay)]
    assert writes.pop("alarm:weekly") == [
        (0, _frame("weekly_monday_wednesday_sunday")),
        (507, "ed800200000000000000000000000090"),
    ]
    assert writes.pop("alarm:quiet") == [(0, "ed800307058b03081e8100000000004e")]
    assert writes.pop("alarm:third") == [(0, "ed800307058b03081e8100090f8203b1")]
    assert {name for name, row in rows.items() if row.get("intended")} == {"alarm:overflow"}
    rejected = rows["alarm:overflow"]
    assert (rejected["error"], rejected["detail"], rejected["writes"]) == ("ValueError", _LIMIT, [])
    assert writes.pop("stop:after_recall") == [
        (0, _frame(f"{style}.flat")),
        (307, _ZERO),
        (314, _frame(f"{style}.head_up")),
        (414, _frame(f"{style}.head_up")),
        (421, _ZERO),
    ]
    assert not writes


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("style", _SIDS)
def test_timer_reports_and_suppression_on_both_links(style: str, instant: int) -> None:
    snapshot = wire_store.load(family=_APP)
    case = snapshot["scenarios"][_SIDS[style]]
    change = case["info"]["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], change.get("commands", {})))
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    reports = []
    for at, trigger, kind, uuid, frame, subscription in trace.device:
        if kind == "disconnect":
            continue
        op = trace.operations[trigger - 1]
        assert kind == "notify" and uuid == _RX
        assert op.kind == "notify" or op.payload.hex() == _frame(f"{style}.massage_timer")
        assert at == op.at_ms + (0 if op.kind == "notify" else 7)
        assert subscription == int(op.command in (_RECONNECT, "after_reconnect:timer"))
        reports.append((op.command, frame))
    initial = [
        "other_length_is_ignored",
        "notif_length16_minus1_layout_ui",
        "notif_length16_unknown_preserves_ui",
        "notif_length19_unmatched_marker",
    ]
    expected = [("connect", vector) for vector in initial]
    if style == "A":
        expected.extend((_RECONNECT, vector) for vector in initial)
        published = [(2, 0), (7, 0)]
    else:
        expected.extend(
            [
                ("button:massage_timer", "length16_bit5_set_is_ignored"),
                ("button:massage_timer", "length20_uses_byte14_without_header_check"),
                ("timer:next", "length16_nonzero_bytes7_to9_is_ignored"),
                ("timer:next", "length16_timer_status"),
                (_RECONNECT, "length19_signed_minus12_uses_byte15"),
                ("after_reconnect:timer", "length19_signed_minus15_uses_byte14"),
            ]
        )
        published = [(2, 0), (6, 10), (8, 20), (10, 20), (11, 30)]
    assert reports == [
        (command, bytes.fromhex(_VECTORS[vector]["inputs"]["input_hex"]).hex())
        for command, vector in expected
    ]
    assert trace.device[4 if style == "A" else 8] == [
        rows["fault:link_loss"]["at_ms"] + 155,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ]
    assert trace.published == [
        [trace.device[i - 1][0], i, "state", "app_timer_status", minutes]
        for i, minutes in published
    ]


async def test_replay_detects_a_wrong_timer_marker_after_reconnect() -> None:
    snapshot = wire_store.load(family=_APP)
    sid = _SIDS["C"]
    assert await wire_snapshot.replay(snapshot, [sid], require_full=True) == {}
    event = snapshot["scenarios"][sid]["info"]["device"][-1]
    assert event[4].startswith("f1")
    event[4] = "00" + event[4][2:]
    failures = await wire_snapshot.replay(snapshot, [sid], require_full=True)
    assert "published" in failures[sid]
