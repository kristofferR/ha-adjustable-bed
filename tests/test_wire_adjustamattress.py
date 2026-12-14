"""AdjustaMattress 1.6.0. Bind the frozen app literals to their selected pages and replies."""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.adjustamattress import AdjustaMattress, build

TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
WRITE_SERVICE = "0000ffe5-0000-1000-8000-00805f9b34fb"
NOTIFY_SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
NUS_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
NUS_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
VECTORS = {
    v["id"]: bytes.fromhex(v["expected_bytes"]).hex()
    for v in json.loads(
        (Path(__file__).parent / "fixtures/adjustamattress/commands.json").read_text()
    )
}
EXTRA_AXES = {
    "P1_L0": ("neck", "lumbar"),
    "P1_L1": ("back_legs",),
    "P1_L2": ("back_legs",),
    "P2_L0": ("neck", "lumbar"),
    "P2_L4": (),
    "P3_L5": ("neck",),
    "P4_L3": ("back_legs", "lumbar"),
    "P4_L6": ("adjustamattress_lift",),
}
AXIS_NAMES = {
    "back": "head",
    "legs": "foot",
    "neck": "neckTilt",
    "lumbar": "lumbar",
    "back_legs": "union",
    "adjustamattress_lift": "lift",
}
type Writes = dict[str, list[tuple[int, str]]]


def test_receiver_checks_service_release_and_session_boundaries() -> None:
    bed = AdjustaMattress("P1_L1", scoped=True)
    replies = []

    def notify(target: str, data: bytes) -> None:
        replies.append((target, data.hex()))

    with pytest.raises(ValueError, match="service"):
        bed.respond_gatt("subscribe", WRITE_SERVICE, RX, b"", 0, notify)
    bed.respond_gatt("subscribe", NOTIFY_SERVICE, RX, b"", 0, notify)

    def send(frame: str, ms: int) -> None:
        bed.respond_gatt("write", WRITE_SERVICE, TX, bytes.fromhex(frame), ms, notify)

    with pytest.raises(ValueError, match="clock"):
        send("e28003009a", 200)
    send("e780017e0b0305220cd8", 200)
    send("e28003009a", 407)
    assert replies == [(f"{NOTIFY_SERVICE}/{RX}", "ed800000000000000000")]
    bed.respond("before", "-", b"", 414, notify)
    with pytest.raises(ValueError, match="early movement"):
        send("e6fe16010000000004", 613)
    send("e6fe16010000000004", 614)
    with pytest.raises(ValueError, match="early refresh"):
        send("e6fe16010000000004", 813)
    with pytest.raises(ValueError, match="without release"):
        send("e6fe16020000000003", 814)
    with pytest.raises(ValueError, match="missing release"):
        bed.respond("before", "-", b"", 914, notify)
    send("e6fe16000000000005", 914)
    with pytest.raises(ValueError, match="checksum"):
        send("e6fe16020000000004", 1114)
    with pytest.raises(ValueError, match="absent"):
        send("e6fe161000000000f5", 1114)
    assert not bed.intended(
        "memory_recall_1",
        "ValueError",
        "This bed model cannot recall that memory position",
        declared=True,
    )


@pytest.mark.parametrize("instant", [0, 1])
def test_wwr_cannot_replace_the_required_write_role(instant: int) -> None:
    sid = "adjustamattress:props_wwr"
    snapshot = wire_store.load(family="adjustamattress")
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    rows = dict(
        wire_contract.ordered(
            case["commands"], case["info"]["second"]["commands"] if instant else {}
        )
    )
    timeline = wire_contract.timeline(case, snapshot["chars"], instant)
    assert not timeline.operations and not timeline.device
    assert rows["connect"]["intended"] and rows["connect"]["error"] == "ConnectionError"
    assert rows["cover:back_open"]["intended"]
    assert rows["number:adjustamattress_alarm_draft_hour=23"]["status"] == "no_writes"
    assert not any(name.startswith("lease:") for name in rows)
    scenario, layout = wire_inputs.case(sid)
    recipe = build(Route(scenario.bed_type, scenario.protocol_variant, "label", layout, {}))
    assert recipe is not None
    assert not recipe.bed.intended(
        "unknown", "ConnectionError", rows["cover:back_open"]["detail"], declared=True
    )
    assert not recipe.bed.intended("cover:back_open", "ConnectionError", "other", declared=True)
    layout["services"][WRITE_SERVICE] = [RX]
    assert build(Route(scenario.bed_type, scenario.protocol_variant, "label", layout, {})) is None


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("variant", [None, *EXTRA_AXES])
def test_layout_and_traffic(variant: str | None, instant: int) -> None:
    snapshot = wire_store.load(family="adjustamattress")
    sid = "adjustamattress" + (":" + variant if variant else "")
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    info = case["info"]
    rows = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    timeline = wire_contract.timeline(case, snapshot["chars"], instant)
    assert info["setup"]["protocol_variant"] == variant
    page = variant or "P1_L1"
    model = page[:2]
    tx, rx = (NUS_TX, NUS_RX) if model in ("P3", "P4") else (TX, RX)
    writes: Writes = defaultdict(list)
    subscriptions = []
    for i, op in enumerate(timeline.operations, 1):
        if variant is None:
            assert info["gatt_services"][str(i)] == (
                NOTIFY_SERVICE if op.kind == "notify" else WRITE_SERVICE
            )
        if op.kind == "notify":
            assert op.characteristic == rx and op.at_ms == rows[op.command]["at_ms"]
            subscriptions.append(op.command)
        else:
            assert op.kind is True and op.characteristic == tx
            writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
    if variant is None:
        assert subscriptions == ["connect", "reconnect:fault:link_loss"]
        fault = rows["fault:link_loss"]
        assert fault["intended"] and fault["elapsed_ms"] == 600
        assert writes["fault:link_loss"] == [(200, "e6fe16010000000004")]
        assert [
            fault["at_ms"] + 275,
            "before:fault:link_loss",
            "disconnect",
            "-",
            "",
            "link_loss",
        ] in timeline.device
        assert rows[subscriptions[1]]["handles"][-2:] == [[264, TX], [265, RX]]
        assert writes["after_reconnect:back_up"] == writes["back_up"]
    else:
        assert subscriptions == ["connect"]
    clock = snapshot["capture"]["instants"][instant]
    start = (
        datetime.fromisoformat(clock["utc"]).replace(tzinfo=UTC).astimezone(ZoneInfo(clock["zone"]))
    )
    _check_controls(page, writes, rows, timeline.published)
    _check_alarms(model, start, rows, writes, subscriptions)
    _check_reports(model, rx, timeline)
    if page == "P4_L3":
        _check_sleep(writes)


def _check_controls(page: str, writes: Writes, rows: dict, published: list) -> None:
    model = page[:2]

    def vector(key: str) -> str:
        return VECTORS[f"{model}-{key}"]

    stop = vector("stop")
    up = vector("headUp")
    axes = ("back", "legs", *EXTRA_AXES[page])
    assert {n for n in rows if n.startswith("cover:") and n.endswith("_open")} == {
        f"cover:{axis}_open" for axis in axes
    }
    assert writes["back_up"] == [*((i * 200, up) for i in range(1, 6)), (1400, stop)]
    # These captured taps include the refresh at the 1200 ms boundary.
    for axis in axes:
        for direction, action in (("Up", "open"), ("Down", "close")):
            packet = vector(AXIS_NAMES[axis] + direction)
            assert writes[f"cover:{axis}_{action}"] == [
                *((i * 200, packet) for i in range(1, 7)),
                (1407, stop),
            ]
        assert writes[f"cover:{axis}_stop"] == [(200, stop)]
    if page.endswith("L0"):
        assert writes["memory_recall_1"] == [
            *((i * 200, vector("m1")) for i in range(6)),
            (1207, stop),
        ]
    else:
        assert rows["memory_recall_1"]["intended"] and not writes["memory_recall_1"]
    for name, action in (
        ("preset_anti_snore", "anti"),
        ("preset_lounge", "lounge"),
        ("preset_tv", "tv"),
    ):
        if page == "P4_L6":
            assert rows[name]["intended"] and not writes[name]
        else:
            assert writes[name][0] == (0, vector(action)) and writes[name][-1][1] == stop
    if page == "P4_L6":
        for key, action in (("head", "liftHead"), ("foot", "liftFoot")):
            assert writes[f"button:adjustamattress_lift_{key}"] == [
                *((i * 200, vector(action)) for i in range(1, 6)),
                (1400, stop),
            ]
    light = "button:adjustamattress_underbed_lighting"
    if page in ("P1_L2", "P2_L0", "P2_L4"):
        assert light not in rows
    else:
        assert writes[light][0] == (0, vector("underbedLighting"))
    if page == "P2_L0":
        assert "button:adjustamattress_wave_add" not in rows
        for zone in ("head", "foot", "wave"):
            entity = f"adjustamattress_{zone}_massage"
            prefix = zone + "Massage" if zone != "wave" else "wave"
            one = vector("WaveOne" if zone == "wave" else prefix + "One")
            assert writes[f"number:{entity}=1"] == [(0, one)]
            assert writes[f"number:{entity}=4"] == [(0, vector(prefix + "Four"))]
            assert writes[f"massage:{zone}"] == [
                (0, vector(prefix + "Two")),
                (7, vector(prefix + "Three")),
            ]
            assert [value for _, _, _, key, value in published if key == entity] == [1, 4, 2, 3]
        for minutes, count in ((10, 6), (20, 5), (30, 5)):
            assert writes[f"massage_timer_{minutes}"] == [
                *((200 * i, vector(f"timer{minutes}")) for i in range(count)),
                (1207 if count == 6 else 1200, stop),
            ]
    else:
        queries = [(1400, "00b0"), (1600, "00b0")] if model in ("P3", "P4") else []
        for key, action in (
            ("wave_add", "waveAdd"),
            ("massage_timer", "massageTimer"),
            ("head_strength_add", "headStrengthAdd"),
            ("foot_strength_add", "footStrengthAdd"),
        ):
            assert writes["button:adjustamattress_" + key] == [
                *((i * 200, vector(action)) for i in range(5)),
                (1200, stop),
                *queries,
            ]
    renewable = model in ("P1", "P2")
    for name, count, until in (
        (("lease:expire", 9, 2000), ("lease:stop", 6, 1375))
        if renewable
        else (("lease:expire", 4, 850), ("lease:stop", 2, 475))
    ):
        row = rows[name]
        call = row["call"]
        if renewable:
            assert (call["mode"], call["duration_ms"], call["renew_after_ms"]) == (
                "stream",
                1200,
                800,
            )
        else:
            assert call["mode"] == "finite_probe" and call["duration_ms"] == 850
        assert (row["ended_ms"], row["before_release"]) == (until, count)
        extra = [(until + 407, stop)] if name == "lease:stop" else []
        assert writes[name] == [
            *((200 * i, up) for i in range(1, count + 1)),
            (until + 200, stop),
            *extra,
        ]


def _checked(body: bytes) -> str:
    return body.hex() + f"{~sum(body) & 255:02x}"


def _p2_query(now: datetime) -> str:
    return _checked(bytes((0xE2, 0xFE, 0x16, now.second, now.minute, now.hour, now.isoweekday())))


def _check_alarms(
    model: str, start: datetime, rows: dict, writes: Writes, subscriptions: list[str]
) -> None:
    for name in subscriptions:
        now = start + timedelta(milliseconds=rows[name]["at_ms"])
        if model == "P2":
            assert writes[name] == [(200, _p2_query(now))]
        elif model == "P1":
            clock = _checked(
                bytes((0xE7, 0x80, 1, 126, now.month, now.day, now.hour, now.minute, now.second))
            )
            assert writes[name] == [(200, clock), (407, "e28003009a")]
        else:
            year, month = (26, now.month) if model == "P3" else (126, now.month - 1)
            clock = bytes(
                (7, 4, year, month, now.day, now.isoweekday(), now.hour, now.minute, now.second)
            )
            assert writes[name] == [(200, clock.hex()), (407, "00c0")]
    for name, enabled, kind in (
        ("switch:adjustamattress_alarm=on", True, 9),
        ("switch:adjustamattress_alarm=off", False, 9),
        ("alarm:memory_b", True, 19),
        ("alarm:disable", False, 19),
        ("alarm:memory_a", True, 17),
        ("alarm:off", False, 17),
    ):
        hour, minute = (0, 0) if kind == 9 else (7, 30)
        repeat = 255 if enabled else 0
        if model == "P1":
            alarm = _checked(bytes((0xED, 0x80, 3, hour, minute, repeat, kind)) + bytes(8))
            query = "e28003009a"
        elif model == "P2":
            now = start + timedelta(milliseconds=rows[name]["at_ms"])
            # The app snapshots the clock when each delayed packet is built.
            head = bytes((0xEB, 0xFE, 0x16, now.second, now.minute, now.hour))
            tail = {9: "1111ff", 17: "ffff08", 19: "ffff09"}[kind] if enabled else "ffffff"
            at = bytes((minute, hour)) if enabled else b"\xff\xff"
            alarm = _checked(head + at + bytes((now.isoweekday(), 255)) + bytes.fromhex(tail))
            query = _p2_query(now + timedelta(milliseconds=400))
        else:
            fields = bytes((repeat, {9: 8, 17: 5, 19: 6}[kind], hour, minute, 0, enabled)).hex()
            alarm = "0705" + fields + "01" if model == "P3" else "0805" + fields + "0000"
            query = "00c0"
        assert writes[name] == [(200, alarm), (600, query)]


def _check_reports(model: str, rx: str, timeline: wire_contract.Timeline) -> None:
    # The alarm notification triggers a draft callback followed by the unordered
    # parser batch. The setup hook then publishes the draft again at the same time.
    drafts = ["alarm_draft_hour", "alarm_draft_minute", "alarm_draft_type", "strength_setting"]
    fields = ["alarm_hour", "alarm_minute", "alarm_on", "alarm_repeat", "alarm_type"]
    hydration = [
        k.removeprefix("adjustamattress_") for _, i, _, k, _ in timeline.published if i == 1
    ]
    assert hydration[:13] == drafts + fields + drafts
    alarms = {
        "P1": ("e28003009a", "ed8000071eff13000000"),
        "P2": ("e2fe16", "e2fe001e0700ffffff09"),
        "P3": ("00c0", "a50c0000ff06071e0001"),
        "P4": ("00c0", "a50c0000ff06071e0001"),
    }
    query, stored = alarms[model]
    triggers = [
        i
        for i, op in enumerate(timeline.operations, 1)
        if op.payload.hex().startswith(query)
        or op.payload.hex() in ("e6fe16030000000002", "00b0", "01b500", "01b501")
    ]
    # The only split reply is the second P1 massage read after reconnect.
    replies = [row[1] for row in timeline.device if row[2] == "notify" and row[4] != "0007000400"]
    assert replies == triggers
    subscription = 0
    alarm_reads = []
    for i, (at, trigger, kind, uuid, data, sub) in enumerate(timeline.device, 1):
        if kind == "disconnect":
            subscription += 1
            continue
        op = timeline.operations[trigger - 1]
        assert (at, kind, uuid, sub) == (op.at_ms + 7, "notify", rx, subscription)
        state = {
            k.removeprefix("adjustamattress_"): v
            for t, event, _, k, v in timeline.published
            if event == i and t == at
        }
        if op.payload.hex().startswith(query):
            alarm_reads.append(op.command)
            if op.command in ("alarm:memory_b", "reconnect:fault:link_loss"):
                assert data == stored
                assert [state[k] for k in fields] == [7, 30, True, 255, 19]
            if op.command == "alarm:memory_a":
                assert [state[k] for k in fields] == [7, 30, True, 255, 17]
            if op.command in ("alarm:off", "alarm:disable"):
                assert state["alarm_on"] is False
                if model == "P2":
                    assert data == "e2fe00ffff00ffffffff" and state["alarm_hour"] == 255
                    assert state["alarm_draft_hour"] == 7
                else:
                    assert state["alarm_repeat"] == 0
        elif data == "a640":
            assert op.payload.hex() in ("01b501", "01b500")
            assert state["busy"] is True
            assert [at + 300, i, "state", "adjustamattress_busy", False] in timeline.published
        else:
            assert op.payload.hex() == VECTORS[f"{model}-queryMassage"]
            if model == "P1":
                if data.startswith("f4fe16"):
                    assert state == {}
                    assert timeline.device[i] == [at, trigger, "notify", RX, "0007000400", sub]
                    continue
                expected = {
                    "0000000000000000000000060300000000000007000400": (7, 3, 2, 4),
                    "00000000000000030600000000004500": (5, 2, 3, 4),
                    "00000000000000000900": (9, 0, 0, 0),
                    "0007000400": (7, 3, 2, 4),
                }[data]
            else:
                expected = (2, 2, 3, 4)
                if model == "P3":
                    assert data == "a50b0e000259040306"
                else:
                    assert data.startswith("a50b00005902040306000000000002")
                    assert state["sensitivity"] == 2 and state["auxiliary_status_bit_1"] is True
                    if op.command == "sleep:already_asleep":
                        assert data.endswith("0203000006")
                        assert (
                            state["sleeping"]
                            and state["demonstration"]
                            and not state["snore_enabled"]
                        )
                        assert state["strength_index"] == 1
                    if op.command == "sleep:wake" and data.endswith("02"):
                        assert state["snore_enabled"] and not state["sleeping"]
            assert (
                tuple(
                    state[k] for k in ("massage_time", "head_intensity", "foot_intensity", "wave")
                )
                == expected
            )
    assert alarm_reads == [
        "connect",
        "switch:adjustamattress_alarm=on",
        "switch:adjustamattress_alarm=off",
        "alarm:memory_b",
        *(["reconnect:fault:link_loss"] if subscription else []),
        "alarm:disable",
        "alarm:memory_a",
        "alarm:off",
    ]


def _check_sleep(writes: Writes) -> None:
    assert writes["switch:adjustamattress_sleep=on"] == [
        (0, "00b0"),
        (7, "050b0103012300"),
        (207, "01b501"),
        (507, "00b0"),
    ]
    assert writes["snore:demo"] == [(0, "050b0003012300"), (7, "050b0206012300")]
    assert writes["sleep:demo"] == [
        (0, "00b0"),
        (7, "050b0203012300"),
        (207, "01b501"),
        (507, "00b0"),
    ]
    assert writes["sleep:already_asleep"] == [(0, "00b0")]
    assert (
        writes["sleep:stop"] == writes["sleep:wake"] == [(0, "00b0"), (7, "01b500"), (507, "00b0")]
    )
    assert writes["sleep:enabled"] == [
        (0, "050b0103012300"),
        (7, "00b0"),
        (14, "01b501"),
        (514, "00b0"),
    ]
    assert writes["snore:low"] == [
        (0, "050b0003012300"),
        (7, "050b0101012300"),
        (14, "050b0001012300"),
    ]


def test_replay_rejects_stale_status_that_would_restart_sleep() -> None:
    snapshot = wire_store.load(family="adjustamattress")
    sid = "adjustamattress:P4_L3"
    case = snapshot["scenarios"][sid]
    timeline = wire_contract.timeline(case, snapshot["chars"], 0)
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True)) == {}
        events = case["info"]["device"]
        target = next(
            event
            for event in events
            if timeline.operations[event[1] - 1].command == "sleep:already_asleep"
        )
        assert target[4].endswith("06")
        target[4] = target[4][:-2] + "02"
        failure = runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True))
        assert "sleep:already_asleep" in failure[sid]
