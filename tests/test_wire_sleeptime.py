"""Sleeptime's four SmartBed selectors, shared alarm buffer and status parser."""

import json
from collections import defaultdict
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.sleeptime import Sleeptime, build

FAMILY = "sleeptime"
SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
VECTORS = {
    row["id"]: row["expected_bytes"].replace(" ", "")
    for row in json.loads((Path(__file__).parent / "fixtures/sleeptime_vectors.json").read_text())
}
STOP = VECTORS["release-stop"]


def test_selector_transport_and_unreleased_key() -> None:
    _, layout = wire_inputs.case(FAMILY)
    route = Route(FAMILY, "404", "any", layout, {})
    assert build(replace(route, variant="auto")) is None
    assert build(replace(route, layout={"services": {"other": [TX, RX]}})) is None
    for props in ({"*": ["write", "notify"]}, {"*": ["write-without-response", "notify"], TX: []}):
        assert build(replace(route, layout={**layout, "properties": props})) is None
    props = {"*": ["write-without-response"], RX: ["indicate"]}
    recipe = build(replace(route, layout={**layout, "properties": props}))
    assert recipe and isinstance(recipe.bed, Sleeptime)
    bed, notify = recipe.bed, Mock()
    bed.respond("subscribe", RX, b"", 0, notify)

    def write(hex_frame: str, ms: int = 0) -> None:
        bed.respond("write", TX, bytes.fromhex(hex_frame), ms, notify)

    for frame in ("05020000000100", "05020000000001", VECTORS["flat"], VECTORS["memory-reset"]):
        with pytest.raises(ValueError, match="404 key"):
            write(frame)
    write(VECTORS["liftingup"])
    with pytest.raises(ValueError, match="before STOP"):
        write(VECTORS["light"])
    with pytest.raises(ValueError, match="without STOP"):
        bed.respond("before", "-", b"", 100, notify)
    write(STOP)
    write(VECTORS["clock-sun"])
    with pytest.raises(ValueError, match="Sunday-zero"):
        write("07041b010307000102")
    with pytest.raises(ValueError, match="alarm"):
        write("070503ff071e000100")
    notify.assert_not_called()
    write(VECTORS["massage-all"])
    write("00b0", 1000)
    notify.assert_called_once_with(RX, bytes.fromhex("a50b0e000258030306"))
    write("00b0", 601000)
    notify.assert_called_with(RX, bytes.fromhex("a50b0e000000000000"))
    detail = "Contract Test Bed does not support flat."
    assert bed.intended("preset_flat", "ServiceValidationError", detail, declared=False)
    assert not bed.intended("preset_flat", "ServiceValidationError", detail, declared=True)
    assert not bed.intended("preset_tv", "ServiceValidationError", detail, declared=False)
    assert not Sleeptime("205").intended(
        "preset_flat", "ServiceValidationError", detail, declared=False
    )


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("selector", ["205", "402", "404", "405"])
def test_real_layout_controls_and_renewal(selector: str, instant: int) -> None:
    snapshot = wire_store.load(family=FAMILY)
    sid = FAMILY if selector == "205" else f"{FAMILY}:{selector}"
    case = snapshot["scenarios"][sid]
    info = case["info"]
    delta = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], delta.get("commands", {})))
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    assert info["time_controls"] == ["clock", "alarm"]
    assert info["setup"]["gatt"]["services"] == [[SERVICE, [TX, RX]]]
    assert not delta.get("interrupted_writes", info.get("interrupted_writes"))
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for op in trace.operations:
        if op.kind == "notify":
            assert op.characteristic == RX
        else:
            assert op.characteristic == TX and op.kind is False
            writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
    point = snapshot["capture"]["instants"][instant]
    start = (
        datetime.fromisoformat(point["utc"]).replace(tzinfo=UTC).astimezone(ZoneInfo(point["zone"]))
    )
    for name in ("connect", "sync_clock", "reconnect:fault:link_loss"):
        if name not in rows:
            continue
        local = start + timedelta(milliseconds=rows[name]["at_ms"])
        clock = bytes(
            (
                7,
                4,
                local.year - 2000,
                local.month,
                local.day,
                local.isoweekday() % 7,
                local.hour,
                local.minute,
                local.second,
            )
        )
        assert writes[name] == [(0, clock.hex()), (507, clock.hex())]
        if name != "sync_clock":
            assert [op.kind for op in trace.operations if op.command == name] == [
                "notify",
                False,
                False,
            ]

    def held(vector: str, end: int) -> list[tuple[int, str]]:
        return [(ms, VECTORS[vector]) for ms in range(0, end, 300)] + [(end + 100, STOP)]

    axes = {"back": "head", "legs": "foot"}
    if selector == "404":
        axes.update(head_tilt="headtilt", foot_tilt="foottilt", bed_height="lifting")
    elif selector != "205":
        axes.update(neck="neck", lumbar="lumbar")
    for axis, prefix in axes.items():
        for direction in ("up", "down"):
            # The vector ID for lift-down is spelled "ligtingdown".
            key = (
                "ligtingdown" if (axis, direction) == ("bed_height", "down") else prefix + direction
            )
            assert writes[f"hold_{axis}_{direction}"] == held(key, 1000)
    assert writes["lights_toggle"] == [(0, VECTORS["light"])]
    assert writes["memory_program_1"] == held("m1", 6300)
    assert writes["memory_recall_2"] == held("m2", 300)
    assert writes["preset_reading"] == held("read", 300)
    assert writes["preset_anti_snore"] == held("anti", 300)
    for end, ms in (("expire", 2000), ("stop", 1375)):
        row = rows[f"lease:{end}"]
        assert (row["ended_ms"], row["call"]["renew_after_ms"]) == (ms, 800)
        assert writes[f"lease:{end}"] == held("headup", ms)
        assert row["before_release"] == len(writes[f"lease:{end}"]) - 1

    denied = {name for name, row in rows.items() if row.get("intended")}
    presets = {"preset_tv": "tv", "preset_zero_g": "zg", "preset_flat": "flat"}
    if selector == "404":
        assert denied == {*presets, "fault:link_loss"}
        assert not presets.keys() & writes.keys()
        assert "button:sleeptime_reset_memory" not in rows
        fault = rows["fault:link_loss"]
        assert writes["fault:link_loss"] == [(0, VECTORS["liftingup"])]
        assert trace.device[-2] == [
            fault["at_ms"] + 150,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ]
        assert (fault["elapsed_ms"], fault["error"]) == (300, "BedNotConnectedError")
        assert rows["reconnect:fault:link_loss"]["handles"] == [[258, TX], [259, RX]]
        assert writes["after_reconnect:lower"] == held("ligtingdown", 700)
        assert trace.device[-1][4:] == [trace.device[-4][4], 1]
    else:
        assert not denied
        for name, key in presets.items():
            assert writes[name] == held(key, 300)
        assert writes["button:sleeptime_reset_memory"] == held("memory-reset", 300)

    for name, key in {
        "timer": "timer",
        "head_up": "head-plus",
        "head_down": "head-minus",
        "foot_up": "foot-plus",
        "foot_down": "foot-minus",
        "mode_next": "mode-plus",
        "mode_previous": "mode-minus",
    }.items():
        assert writes[f"button:sleeptime_massage_{name}"] == [
            (0, VECTORS[f"massage-{key}"]),
            (307 if name == "timer" else 207, "00b0"),
        ]
    assert (
        writes["massage_toggle"]
        == writes["massage:off"]
        == [(0, VECTORS["massage-all"]), (207, "00b0")]
    )

    # A query replaces the shared payload before the nominal third setting.
    once = ("070509201507000100", VECTORS["alarm-once-today"])[instant]
    alarms = [
        ("sleeptime_alarm_weekdays", "0705053e071e000100", 0),
        ("sleeptime_alarm_disable", "0705053e071e000000", 7),
        ("alarm:once", once, 0),
    ]
    if selector == "205":
        alarms.extend(
            [
                ("alarm:two_days", "07050903072d000100", 0),
                ("alarm:tuesday", "07050604173b000100", 0),
                ("alarm:clear_tuesday", VECTORS["alarm-disable"], 7),
            ]
        )
        assert trace.device[-13][4] == VECTORS["alarm-ack"]
        assert trace.device[-1][4] == "a50c0e000406173b0000"
    for name, frame, offset in alarms:
        expected = [
            (offset, frame),
            (offset + 300, frame),
            *((offset + t, "00c0") for t in (500, 600, 700)),
        ]
        assert writes[name] == ([(0, "00c0")] if offset else []) + expected
        if offset:
            queries = [
                i
                for i, op in enumerate(trace.operations, 1)
                if op.command == name and op.payload == b"\x00\xc0"
            ]
            reports = [
                (trigger, payload)
                for _, trigger, _, _, payload, _ in trace.device
                if trigger in queries
            ]
            # The first poll reads the enabled schedule. All three later polls
            # must return that same schedule with its enable bit cleared.
            disabled = {
                "sleeptime_alarm_disable": "a50c0e003e05071e0000",
                "alarm:clear_tuesday": "a50c0e000406173b0000",
            }[name]
            assert reports == list(
                zip(queries, [disabled[:-2] + "01", disabled, disabled, disabled], strict=True)
            )
    _check_reports(trace, instant)


def _check_reports(trace: wire_contract.Timeline, instant: int) -> None:
    assert trace.device[0][4] == VECTORS["massage-state"]
    assert trace.device[9][4] == VECTORS["alarm-state"]
    states = []
    for index, (ms, trigger, kind, uuid, payload, _) in enumerate(trace.device, 1):
        if kind == "disconnect":
            continue
        op = trace.operations[trigger - 1]
        assert uuid == RX and ms == op.at_ms + 7
        state = {
            key: value
            for at, event, _, key, value in trace.published
            if event == index and at == ms
        }
        if payload.startswith("a50b"):
            assert op.payload.hex() == "00b0"
            states.append(
                (
                    state["massage_timer_band"],
                    state["head_massage_level"],
                    state["foot_massage_level"],
                    state["massage_mode"],
                )
            )
            assert state["massage_remaining_seconds"] == int(payload[8:12], 16)
        else:
            if payload.startswith("ed80"):
                assert op.payload.hex().startswith("0705")
                assert payload[8:] == (op.payload[3:4] + op.payload[2:3] + op.payload[4:8]).hex()
            else:
                assert op.payload.hex() == "00c0"
            if op.command in {"alarm:once", "after_reconnect:alarm"}:
                assert state["alarm_editor_weekday_mask"] == (32, 16)[instant]
                assert state["alarm_editor_time"] == "21:07" and state["alarm_editor_mode"] == 9
            elif op.command.startswith("sleeptime_alarm_"):
                assert state["alarm_editor_time"] == "07:30" and state["alarm_editor_mode"] == 5
                assert state["alarm_editor_weekday_mask"] == 62
            elif op.command in {"alarm:tuesday", "alarm:clear_tuesday"}:
                assert state["alarm_editor_time"] == "23:59" and state["alarm_editor_mode"] == 6
                assert state["alarm_editor_weekday_mask"] == 4
            elif op.command == "alarm:two_days":
                assert state["alarm_editor_time"] == "07:45" and state["alarm_editor_mode"] == 9
                assert state["alarm_editor_weekday_mask"] == 3
            assert state["alarm_editor_enabled"] is (payload[-2:] == "01")
    assert states == [
        (2, 2, 3, 3),
        (2, 2, 3, 3),
        (2, 3, 3, 3),
        (2, 2, 3, 3),
        (2, 2, 4, 3),
        (2, 2, 3, 3),
        (2, 2, 3, 4),
        (2, 2, 3, 3),
        (2, 2, 3, 3),
        (0, 0, 0, 0),
    ]


async def test_stale_editor_reply_changes_the_disable_frame() -> None:
    snapshot = wire_store.load(family=FAMILY)
    assert await wire_snapshot.replay(snapshot, [FAMILY], require_full=True) == {}
    events = snapshot["scenarios"][FAMILY]["info"]["device"]
    assert events[14][4] == "a50c0e003e05071e0001"
    events[14][4] = events[9][4]
    failure = await wire_snapshot.replay(snapshot, [FAMILY])
    assert "sleeptime_alarm_disable write 1" in failure[FAMILY]
