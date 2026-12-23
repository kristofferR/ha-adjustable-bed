"""MattressPoint position pages, active-only massage and alarm readback."""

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
from scripts.wire_beds.mattresspoint import MattressPoint, build

FAMILY = "mattresspoint"
SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
VECTORS = {
    row["id"].removeprefix("V-"): row["expected_bytes"].replace(" ", "")
    for row in json.loads(
        (Path(__file__).parent / "fixtures/mattresspoint_vectors.json").read_text()
    )
}
STOP = VECTORS["stopCommand"]


def test_pages_require_their_uart_and_release() -> None:
    _, layout = wire_inputs.case(FAMILY)
    route = Route(FAMILY, "BOX2422", "any", layout, {})
    assert build(replace(route, variant="BOX2443")) is None
    assert build(replace(route, layout={"services": {SERVICE: [TX], "other": [RX]}})) is None
    for props in ({"*": ["write", "notify"]}, {"*": ["write-without-response", "notify"], RX: []}):
        assert build(replace(route, layout={**layout, "properties": props})) is None
    recipe = build(route)
    assert recipe and isinstance(recipe.bed, MattressPoint)
    bed, notify = recipe.bed, Mock()
    bed.respond("subscribe", RX, b"", 0, notify)

    def write(frame: str, ms: int = 0) -> None:
        bed.respond("write", TX, bytes.fromhex(frame), ms, notify)

    with pytest.raises(ValueError, match="BOX2422 key"):
        write(VECTORS["headTiltUp"])
    with pytest.raises(ValueError, match="Invalid MattressPoint frame"):
        write("05020000000101")
    write(VECTORS["HFDown"])
    with pytest.raises(ValueError, match="before STOP"):
        write(VECTORS["HFUp"])
    with pytest.raises(ValueError, match="without STOP"):
        bed.respond("before", "-", b"", 0, notify)
    write(STOP)
    write(VECTORS["underbedLighting"])
    with pytest.raises(ValueError, match="without STOP"):
        bed.respond("before", "-", b"", 300, notify)
    write(STOP, 300)
    write(VECTORS["clock1"])
    with pytest.raises(ValueError, match="weekday"):
        write("07041a0b1b000e0506")
    with pytest.raises(ValueError, match="alarm"):
        write("070505ff071e000100")
    with pytest.raises(ValueError, match="while massage is off"):
        write(VECTORS["timerSwitch"])
    notify.assert_not_called()
    write(VECTORS["massageAll"])
    write(VECTORS["massageCheck"], 1000)
    notify.assert_called_once_with(RX, bytes.fromhex("a50b0e000257040204"))
    write(VECTORS["massageCheck"], 600_000)
    notify.assert_called_with(RX, bytes.fromhex(VECTORS["massage3"]))
    detail = "Contract Test Bed does not support tv."
    assert not bed.intended("preset_tv", "ServiceValidationError", detail, declared=False)
    other = MattressPoint("BOX2442")
    assert other.intended("preset_tv", "ServiceValidationError", detail, declared=False)
    assert not other.intended("preset_tv", "ServiceValidationError", detail, declared=True)
    assert not other.intended("preset_lounge", "ServiceValidationError", detail, declared=False)
    assert not other.intended(
        "massage:timer_while_off",
        "ServiceValidationError",
        "Start massage before changing its timer, level, or mode.",
        declared=True,
    )


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [FAMILY, f"{FAMILY}:BOX2422", f"{FAMILY}:BOX2442"])
def test_layout_controls_and_boundaries(sid: str, instant: int) -> None:
    snapshot = wire_store.load(family=FAMILY)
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
        wait = 0 if name == "sync_clock" else 200
        local = start + timedelta(milliseconds=rows[name]["at_ms"] + wait)
        clock = bytes(
            (
                7,
                4,
                local.year - 2000,
                local.month,
                local.day,
                local.isoweekday(),
                local.hour,
                local.minute,
                local.second,
            )
        ).hex()
        assert writes[name] == [(wait, clock), (wait + 500, clock)]
        if wait:
            assert [op.kind for op in trace.operations if op.command == name] == [
                "notify",
                False,
                False,
            ]

    def held(vector: str, end: int) -> list[tuple[int, str]]:
        times = list(range(0, end, 300))
        if vector in {"memory_zero", "flatPosition"}:
            times = [0, *(ms + 7 for ms in times)]
        return [(ms, VECTORS[vector]) for ms in times] + [(end + 100, STOP)]

    assert writes["lights_toggle"] == [(0, VECTORS["underbedLighting"]), (307, STOP)]
    for name, key in (("flat", "flatPosition"), ("zero_g", "memory_zero")):
        assert writes[f"preset_{name}"] == [(0, VECTORS[key]), (7, VECTORS[key]), (114, STOP)]
        assert writes[f"hold_{name}"] == held(key, 1000)
    assert writes["button:mattresspoint_save_zero_g"] == held("memory_zero", 6000)
    assert writes["button:mattresspoint_reset_positions"] == held("reset", 6000)
    axes = {"back": "head", "legs": "foot", "both": "HF"}
    denied = {"memory_recall_1", "memory_program_1", "massage:timer_while_off"}
    presets = {"tv": "memory_tvpc", "lounge": "memory_lounge", "anti_snore": "memory_antiSnore"}
    if sid.endswith("BOX2442"):
        axes.update(head_tilt="headTilt", lumbar="lumbar")
        denied.update(f"preset_{name}" for name in presets)
        denied.add("fault:link_loss")
        assert not any(f"button:mattresspoint_save_{name}" in rows for name in presets)
        fault = rows["fault:link_loss"]
        assert writes["fault:link_loss"] == [(0, VECTORS["HFUp"])]
        assert trace.device[-4] == [
            fault["at_ms"] + 150,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ]
        assert (fault["elapsed_ms"], fault["error"]) == (300, "BedNotConnectedError")
        assert rows["reconnect:fault:link_loss"]["handles"] == [[258, TX], [259, RX]]
        assert writes["after_reconnect:tilt"] == held("headTiltDown", 3000)
        assert trace.device[-3][4:] == ["a50c0e009208062d0001", 1]
        assert writes["massage:timer_while_off"] == [(0, "00b0")]
    else:
        for name, key in presets.items():
            assert writes[f"preset_{name}"] == [(0, VECTORS[key]), (107, STOP)]
            assert writes[f"button:mattresspoint_save_{name}"] == held(key, 6000)
        assert "massage:timer_while_off" not in writes
    assert {name for name, row in rows.items() if row.get("intended")} == denied
    assert not (denied - {"fault:link_loss", "massage:timer_while_off"}) & writes.keys()
    for axis, prefix in axes.items():
        for direction in ("up", "down"):
            assert writes[f"hold_{axis}_{direction}"] == held(prefix + direction.title(), 1000)
    for end, ms in (("expire", 2000), ("stop", 1375)):
        row = rows[f"lease:{end}"]
        assert (row["ended_ms"], row["call"]["renew_after_ms"]) == (ms, 800)
        assert writes[f"lease:{end}"] == held("headUp", ms)
        assert row["before_release"] == len(writes[f"lease:{end}"]) - 1
    for name, key in (("on", "massageAll"), ("off", "massageStopAll"), ("timer", "timerSwitch")):
        assert writes[f"hold_massage_{name}"] == [
            *((ms, VECTORS[key]) for ms in range(0, 1000, 300)),
            (1000, "00b0"),
        ]
        button = (
            "button:mattresspoint_timer"
            if name == "timer"
            else f"switch:mattresspoint_massage={name}"
        )
        assert writes[button] == [(0, VECTORS[key]), (7, "00b0")]
    for control, prefix in (("head", "headStrength"), ("foot", "footStrength"), ("wave", "wave")):
        for direction, suffix in (("up", "Add"), ("down", "Reduce")):
            assert writes[f"button:mattresspoint_{control}_{direction}"] == [
                (0, VECTORS[prefix + suffix]),
                (207, "00b0"),
            ]

    def setting(frame: str, at: int = 0) -> list[tuple[int, str]]:
        return [*((at + t, frame) for t in (0, 300, 600)), (at + 807, "00c0"), (at + 1007, "00c0")]

    assert writes["button:mattresspoint_disable_alarm"] == setting(VECTORS["closeAlarm"])
    assert writes["set_alarm:memory_1"] == setting(
        ("07052005062d000100", "07051005062d000100")[instant]
    )
    assert writes["set_alarm:massage"] == setting("07051208062d000100")
    assert writes["alarm:daily_memory"] == setting(VECTORS["closeAlarm"]) + setting(
        VECTORS["alarm1"], 1014
    )
    assert writes["alarm:from_daily"] == setting("07059208062d000100")
    if sid.endswith("BOX2442"):
        assert writes["alarm:lounge"] == setting("070504020700000100")
        assert "a50c0e00040207000001" in {event[4] for event in trace.device}
    _check_reports(trace, instant, tilt=sid.endswith("BOX2442"))


def _check_reports(trace: wire_contract.Timeline, instant: int, *, tilt: bool) -> None:
    states = []
    masks = []
    for index, (ms, trigger, kind, uuid, payload, _) in enumerate(trace.device, 1):
        if kind == "disconnect":
            continue
        op = trace.operations[trigger - 1]
        assert uuid == RX and ms == op.at_ms + 7
        state = {
            key.removeprefix("mattresspoint_"): value
            for at, event, _, key, value in trace.published
            if event == index and at == ms
        }
        if op.payload.hex() == VECTORS["massageCheck"]:
            assert payload.startswith("a50b0e00")
            assert state["massage_active"] is (int(payload[-4:], 16) != 0)
            states.append(
                (
                    state["massage_timer"],
                    state["massage_mode"],
                    state["massage_head_level"],
                    state["massage_foot_level"],
                )
            )
        else:
            assert op.payload.hex() == VECTORS["checkAlarm"] and payload.startswith("a50c0e00")
            assert state["alarm_enabled"] is (payload[-2:] == "01")
            assert state["alarm_time"] == (
                f"{int(payload[12:14], 16):02}:{int(payload[14:16], 16):02}"
                if state["alarm_enabled"]
                else None
            )
            if report := state.get("alarm_report"):
                masks.append((report["repeat_mask"], report["wake_action"], report["enabled"]))
    off = (0, 0, 0, 0)
    assert states[:14] == [
        off,
        off,
        (10, 4, 1, 2),
        (20, 4, 1, 2),
        (30, 4, 1, 2),
        (30, 4, 2, 2),
        (30, 4, 1, 2),
        (30, 4, 1, 3),
        (30, 4, 1, 2),
        (30, 1, 1, 2),
        (30, 4, 1, 2),
        (30, 4, 1, 2),
        (30, 4, 1, 2),
        off,
    ]
    assert states[14:] == ([off] if tilt else [])
    assert masks == [
        (255, "massage", False),
        ((32, 16)[instant], "memory_1", True),
        (18, "massage", True),
        *([(4, "lounge", True)] if tilt else []),
        (255, "memory_1", True),
        (146, "massage", True),
    ]


async def test_stale_alarm_uses_the_wrong_high_bit() -> None:
    snapshot = wire_store.load(family=FAMILY)
    assert await wire_snapshot.replay(snapshot, [FAMILY], require_full=True) == {}
    events = snapshot["scenarios"][FAMILY]["info"]["device"]
    assert events[18][4] == events[19][4] == "a50c0e002005062d0001"
    events[19][4] = events[14][4]
    failure = await wire_snapshot.replay(snapshot, [FAMILY])
    assert "set_alarm:massage write 0" in failure[FAMILY]
