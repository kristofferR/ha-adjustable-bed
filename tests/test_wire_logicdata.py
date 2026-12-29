"""LOGICDATA phone, tablet, Sleep Smart bed and pump, and the bare SLIP route."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import datetime, timedelta

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.logicdata import Bare, Pump, build
from tests.logicdata_vectors import FROZEN_FRAMES

FAMILY = "logicdata"
PUMP = "logicdata_air_pump"
SILENT = "logicdata_app:phone:p1:standard_2:t1"
PHONE_T3 = "logicdata_app:phone:p1:standard_2:t3"
SPLIT = "logicdata_app:phone:p1:split_series:t1"
BARE = "b9934c44-5c91-462b-80a1-30fccc29d758"
TX1 = "0000ff01-0000-1000-8000-00805f9b34fb"
RX1 = "0000ff02-0000-1000-8000-00805f9b34fb"
NAME1 = "0000ff06-0000-1000-8000-00805f9b34fb"
SHARED = "88121427-11e2-52a2-4615-ff00dec16801"
TX3 = "0000fe61-0000-1000-8000-00805f9b34fb"
RX3 = "0000fe62-0000-1000-8000-00805f9b34fb"
NAME3 = "0000fe63-0000-1000-8000-00805f9b34fb"
SHORT = "f1f14e004e7e"
LONG = "f1f14e020000507e"
ALARM = "f1f1510801012a061e030203b17e"
LEVEL_FOUR = "f2f2510801017f061e030204007e"
BACK = ("f1f1010101037e", "f1f1020101047e")
MIDDLE = ("f1f101020000037e", "f1f102020000047e")
type Writes = dict[str, list[tuple[int, str]]]


def _run(sid: str, instant: int) -> tuple[dict, wire_contract.Timeline, Writes]:
    snapshot = wire_store.load(family=FAMILY)
    case = snapshot["scenarios"][sid]
    wire_store.require_full(case)
    delta = case["info"]["second"]["commands"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], delta))
    timeline = wire_contract.timeline(case, snapshot["chars"], instant)
    writes: Writes = defaultdict(list)
    for op in timeline.operations:
        if op.payload:
            writes[op.command].append(
                (op.at_ms - rows[op.command].get("at_ms", 0), op.payload.hex())
            )
    return rows, timeline, writes


def _clock(instant: int, at_ms: int) -> str:
    # The second UTC instant is already Thursday in Kathmandu.
    now = (datetime(2026, 1, 2, 3, 4, 5), datetime(2026, 7, 16, 2, 19, 56))[instant]
    local = now + timedelta(milliseconds=at_ms)
    body = bytes(
        (
            0x50,
            7,
            56,
            local.month,
            local.day,
            (5, 4)[instant],
            local.hour,
            local.minute,
            local.second,
        )
    )
    return "f1f1" + body.hex() + f"{sum(body) & 255:02x}7e"


def _startup(profile: str, middle: bool) -> list[tuple[int, str]]:
    actuator = "f1f1000101027e" if profile == "tablet" else "f1f1000150517e"
    config, software, vibration = "f1f1000140417e", "f1f100024000427e", "f1f1000108097e"
    if profile == "sleep_smart":
        light, status = "f1f100020100037e", "f1f10000007e"
        return [
            (700, software),
            (1000, vibration),
            (1300, config),
            (1400, actuator),
            (1500, actuator),
            (1600, actuator),
            (1607, config),
            (1700, config),
            (1800, vibration),
            (1900, actuator),
            (1907, vibration),
            (2200, light),
            (2500, light),
            (2800, status),
            (3100, status),
        ]
    return [
        (2000, actuator),
        (2100, actuator),
        (2200, software if middle else config),
        (2300, software if middle else config),
        (2400, vibration),
        (2500, vibration),
    ]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize(
    "sid",
    [key for key in wire_inputs.load_inputs(FAMILY).scenarios if key.startswith("logicdata_app")],
)
def test_app_traffic(sid: str, instant: int) -> None:
    rows, trace, writes = _run(sid, instant)
    profile = (
        "tablet" if ":tablet:" in sid else "sleep_smart" if ":sleep_smart:" in sid else "phone"
    )
    middle = ":p2:" in sid
    sleep = profile == "sleep_smart"
    tx, rx, name = (TX3, RX3, NAME3) if sid.endswith(":t3") else (TX1, RX1, NAME1)
    if sid.endswith(":t2"):
        # Mixed T1, T3, T2. The final service replaces the data role only.
        tx, rx, name = SHARED, SHARED, NAME3

    subscriptions = [(1000, rx)]
    if sleep:
        subscriptions = [
            (300, rx),
            *((300, other) for other in (RX1, SHARED, RX3) if other != rx),
            (400, NAME3),
        ]
    elif name == NAME3:
        subscriptions.append((4000, NAME3))
    for connect in ("connect", "reconnect:fault:link_loss"):
        if connect not in rows:
            continue
        start = rows[connect]["at_ms"]
        assert [
            (op.at_ms - start, op.characteristic)
            for op in trace.operations
            if op.command == connect and op.kind == "notify"
        ] == subscriptions
        assert [
            (t, frame) for t, frame in writes[connect] if not frame.startswith("f1f150")
        ] == _startup(profile, middle)

    clocks = []
    for op in trace.operations:
        if op.kind == "notify":
            continue
        assert op.kind is True
        if op.command in {"rename_device", "rename:uppercase"}:
            assert op.characteristic == name
        else:
            assert op.characteristic == tx
            if op.payload.startswith(b"\xf1\xf1\x50"):
                assert op.payload.hex() == _clock(instant, op.at_ms)
                clocks.append(op.at_ms)
            else:
                assert op.payload.hex() in FROZEN_FRAMES[profile]
    if sleep:
        requests = [row for row in trace.device if row[4] == "f2f250"]
        assert clocks == [row[0] for row in requests] == [2807, 3107]
        assert all(trace.operations[row[1] - 1].payload.hex() == "f1f10000007e" for row in requests)
    elif profile == "phone":
        if ":split_series:" in sid:
            assert "button:logicdata_app_reset_memory" not in writes
        else:
            assert writes["button:logicdata_app_reset_memory"] == [(0, "f1f11d0200001f7e")]
        assert clocks == [
            row["at_ms"] + t
            for key, row in rows.items()
            if key in ("connect", "reconnect:fault:link_loss")
            for t in (4000, 4100)
        ]
    else:
        assert not clocks

    encoded = "01fc0703426564" if sleep or tx == TX3 else "426564"
    assert writes["rename_device"] == (
        [(0, encoded), (500, encoded)] if profile == "tablet" else [(0, encoded)]
    )
    if sid == PHONE_T3:
        assert writes["rename:uppercase"] == [(0, "01fc0703424544")]
    if profile == "tablet" and not middle:
        assert writes["massage_mode_step"] == [(0, "f1f116010a217e")]
        if tx == TX3:
            assert writes["rename:uppercase"] == [(0, "01fc0703424544"), (500, "01fc0703424544")]
            assert writes["massage_right_3"] == [(0, "f1f122020804307e")]
        else:
            assert writes["massage_foot_3"] == [(0, "f1f114020804227e")]
    up, down = MIDDLE if middle else BACK
    assert (
        writes["back_up"]
        == writes["cover:back_open"]
        == [*((i * 100, up) for i in range(11)), (1100, SHORT)]
    )
    assert writes["stop:back_close"] == [
        (0, down),
        (100, down),
        (200, down),
        (300, SHORT),
        (307, SHORT),
    ]
    assert writes["stop_all"] == [(0, SHORT)]
    for end, ms, count, releases in (
        ("expire", 2000, 20, [(2100, SHORT)]),
        ("stop", 1375, 14, [(1375, SHORT), (1382, SHORT)]),
    ):
        label = f"lease:{end}"
        row = rows[label]
        call = row["call"]
        assert (call["mode"], call["duration_ms"], call["renew_after_ms"]) == ("stream", 1200, 800)
        assert (row["ended_ms"], row["before_release"]) == (ms, count)
        assert writes[label] == [*((i * 100, down) for i in range(count)), *releases]

    if sleep:
        assert writes["memory_program_1"] == [(0, "f1f10a000a7e")]
        assert writes["memory_recall_1"] == [
            *((i * 200, "f1f10b01010d7e") for i in range(10)),
            (2100, SHORT),
        ]
        assert writes["factory_reset"] == [(0, "f1f11d0200001f7e")]
    else:
        store = "f1f10c0200000e7e" if middle else "f1f10c01010e7e"
        assert writes["memory_program_2"] == [(0, store), (30, store), (60, store)]
        assert writes["memory_recall_2"] == [
            (0, "f1f10d0200000f7e" if middle else "f1f10d01010f7e"),
            (100, SHORT),
        ]
    if middle:
        assert writes["hold_preset_flat"] == [
            *((100 * i, "f1f1080200000a7e") for i in range(11)),
            (1100, SHORT),
        ]
        for key in ("preset_zero_g", "preset_anti_snore"):
            assert rows[key]["intended"] and rows[key]["error"] == "ValueError" and not writes[key]
    else:
        assert writes["preset_zero_g"][0] == (0, "f1f1070101097e")
        assert writes["preset_anti_snore"][0] == (0, "f1f10901010b7e")

    light = [
        (0, "f1f10f020000117e" if middle else "f1f10f000f7e"),
        (80, SHORT),
        (87, LONG),
        (100, SHORT),
    ]
    assert writes["lights_toggle"] == light
    if sid == SILENT:
        assert not any(r[4].startswith(("f2f205", "f2f206")) for r in trace.device)
        for key in ("lights_on", "lights_off"):
            assert (
                rows[key]["intended"]
                and rows[key]["error"] == "ServiceValidationError"
                and not writes[key]
            )
    else:
        assert writes["lights_on"] == writes["lights_off"] == light
        initial = {
            "phone": "f2f2060203000400407e",
            "tablet": "f2f206000200030040",
            "sleep_smart": "f2f206050200040040",
        }[profile]
        assert next(r[4] for r in trace.device if r[4].startswith("f2f206")) == initial
    if profile == "phone" and not middle:
        assert writes["alarm:weekdays"] == [(0, ALARM)]
    else:
        assert "alarm:weekdays" not in rows
    _reports(trace, rx, sid, middle)


def _reports(trace: wire_contract.Timeline, rx: str, sid: str, middle: bool) -> None:
    light = []
    alarms = []
    families = []
    for n, (at, trigger, kind, uuid, frame, _) in enumerate(trace.device, 1):
        if kind == "disconnect":
            assert [at, n, "state", "under_bed_lights_on", None] in trace.published
            continue
        op = trace.operations[trigger - 1]
        assert (kind, uuid, at) == ("notify", rx, op.at_ms + 7)
        values = {
            key: value for t, count, _, key, value in trace.published if count == n and t == at
        }
        if frame.startswith("f2f211"):
            families.append(op.command)
            assert op.payload.hex() == ("f1f100024000427e" if middle else "f1f1000140417e")
            mismatch = sid == SILENT and op.command == "reconnect:fault:link_loss"
            assert frame == ("f2f2110001" if middle or mismatch else "f2f2110000")
            assert values["logicdata_app_family_match"] is not mismatch
        elif frame.startswith("f2f205"):
            light.append((op.command, frame, values["under_bed_lights_on"]))
        elif frame.startswith("f2f206"):
            assert values["under_bed_lights_on"] is bool(bytes.fromhex(frame)[8] & 0x40)
        elif frame.startswith("f2f251"):
            if op.command == "connect":
                assert sid == PHONE_T3 and frame == LEVEL_FOUR
                weekdays = [True, True, True, True, True, True, False]
                leg_level = 4
            else:
                alarms.append(op.command)
                assert frame == "f2f2510801012a061e030203007e"
                assert op.command in ("alarm:weekdays", "reconnect:fault:link_loss")
                weekdays = [True, False, True, False, True, False, False]
                leg_level = 3
            assert values == {
                "logicdata_app_alarm": True,
                "logicdata_app_alarm_config": {
                    "enabled": True,
                    "hour": 6,
                    "minute": 30,
                    "wake": "memory_1",
                    "back_level": 2,
                    "leg_level": leg_level,
                    "weekdays": weekdays,
                },
            }
        elif frame.startswith("f2f20d"):
            assert op.payload.hex() in ("f1f116010a217e", "f1f1000208000a7e")
            assert frame == "f2f20d0102" and values == {
                "logicdata_app_massage_mode": "short_interval"
            }
        else:
            assert frame == "f2f250"
    if ":sleep_smart:" in sid:
        assert not families
    else:
        expected = ["connect", "connect"]
        if sid in (SILENT, PHONE_T3):
            expected += ["reconnect:fault:link_loss"] * 2
        assert families == expected
    if not middle and ":tablet:" not in sid and ":sleep_smart:" not in sid:
        assert alarms == ["alarm:weekdays"] + (
            ["reconnect:fault:link_loss"] * 2 if sid == PHONE_T3 else []
        )
    else:
        assert not alarms
    if sid != SILENT:
        assert light == [
            ("lights_toggle", "f2f205000000000000", False),
            ("lights_on", "f2f205000000000040", True),
            ("lights_off", "f2f205000000000000", False),
        ]


@pytest.mark.parametrize("instant", [0, 1])
def test_split_and_sleep_smart_massage(instant: int) -> None:
    _, trace, writes = _run(SPLIT, instant)
    for direction, frame in (("open", "f1f1200101227e"), ("close", "f1f1210101237e")):
        assert writes[f"cover:right_back_{direction}"] == [
            *((t, frame) for t in range(0, 1100, 100)),
            (1100, SHORT),
        ]
    assert not any("foot_intensity" in row[3] for row in trace.published)
    for level, right in enumerate(
        ("f1f1220208002c7e", "f1f1220208022e7e", "f1f1220208032f7e", "f1f122020804307e")
    ):
        key = f"massage_right_{level}"
        assert writes[key] == [(0, right)]
        [(n, event)] = [
            (i, row)
            for i, row in enumerate(trace.device, 1)
            if trace.operations[row[1] - 1].command == key
        ]
        assert event[4] == f"f2f2060204000{(0, 2, 3, 4)[level]}00007e"
        assert [event[0], n, "state", "massage_right_intensity", level] in trace.published
        assert [event[0], n, "state", "massage_head_intensity", 3] in trace.published

    _, trace, writes = _run("logicdata_app:sleep_smart:p1:standard_2:t3", instant)
    assert writes["massage_mode_step"] == [(0, "f1f116010a217e"), (1000, LONG), (1100, SHORT)]
    assert writes["massage_foot_3"] == [(0, "f1f114020804227e")]
    assert writes["button:logicdata_app_query_massage"] == [
        (t, "f1f1000208000a7e") for t in (100, 250, 450)
    ]
    assert [r[4] for r in trace.device[-6:]] == ["f2f206050400040000", "f2f20d0102"] * 3
    assert trace.published[-2][3:] == ["massage_foot_intensity", 3]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [SILENT, PHONE_T3])
def test_loss_while_held_rechecks_family_on_new_handles(sid: str, instant: int) -> None:
    rows, trace, writes = _run(sid, instant)
    lost = rows["fault:link_loss"]
    assert lost["intended"] and lost["elapsed_ms"] == 200
    assert writes["fault:link_loss"] == [(0, BACK[0])]
    assert [
        lost["at_ms"] + 50,
        "before:fault:link_loss",
        "disconnect",
        "-",
        "",
        "link_loss",
    ] in trace.device
    assert rows["reconnect:fault:link_loss"]["handles"][0] == [258, TX1 if sid == SILENT else TX3]
    key = "after_reconnect:back_up"
    if sid == SILENT:
        assert trace.published[-1][3:] == ["logicdata_app_family_match", False]
        assert rows[key]["intended"] and writes[key] == [(100, SHORT)]
    else:
        assert writes[key] == writes["back_up"]
        assert [row[4] for row in trace.device if row[4].startswith("f2f251")] == [
            LEVEL_FOUR,
            LEVEL_FOUR,
            *(["f2f2510801012a061e030203007e"] * 3),
        ]


@pytest.mark.parametrize("instant", [0, 1])
def test_bare_guide_literals_without_feedback(instant: int) -> None:
    rows, trace, writes = _run(FAMILY, instant)
    assert not trace.device and not trace.published
    assert all(op.characteristic == BARE and op.kind is False for op in trace.operations)
    up, stop = "c00a85cbf95a9e86b85dc23ac0", "c00ae052c414a78260de3146c0"
    assert writes["legs_down"] == [
        *((37 * i, "c00a4ce5f36769437adbdde595c0") for i in range(10)),
        (340, stop),
    ]
    for command, recall in (
        ("preset_flat", "c00a7ae878fa175c7f16a193c0"),
        ("memory_recall_1", "c00aa2add4f21c16c2724501c0"),
        ("memory_recall_2", "c00aafa9f5cd82bf2d692f02c0"),
    ):
        assert writes[command] == [
            *((t, "c00ac974bfa6146225417a24c0") for t in (0, 37, 74)),
            *((t, recall) for t in (131, 168, 205)),
        ]
    for end, ms, count in (("expire", 160, 5), ("stop", 90, 3)):
        key = f"lease:{end}"
        assert rows[key]["call"]["mode"] == "finite_probe"
        assert (rows[key]["ended_ms"], rows[key]["before_release"]) == (ms, count)
        assert writes[key] == [*((i * 37, up) for i in range(count)), (ms, stop)] + (
            [(97, stop)] if end == "stop" else []
        )


@pytest.mark.parametrize("instant", [0, 1])
def test_pump_stop_save_recall_and_pressure(instant: int) -> None:
    rows, trace, _ = _run(PUMP, instant)
    tx, rx = "0000ffe1-0000-1000-8000-00805f9b34fb", "0000ffe2-0000-1000-8000-00805f9b34fb"
    assert trace.operations[0] == (0, "connect", rx, "notify", b"")
    writes = defaultdict(list)
    polls = []
    for i, op in enumerate(trace.operations[1:], 2):
        assert op.characteristic == tx and op.kind is True
        writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload))
        if op.payload == b"R>SP>0\n":
            polls.append((i, op.at_ms))
    assert writes["rename_device"] == [
        (0, b"AT+ENAT\r\n"),
        (50, b"AT+LENABed\r\n"),
        (100, b"AT+REST\r\n"),
    ]
    stop, fill, query = b"C>STOPN\n", b"C>FILL>0\n", b"R>SP>0\n"
    assert writes["button:logicdata_air_pump_save_memory"] == [(493, stop), (993, b"C>MEM_S>0\n")]
    assert writes["lease:expire"] == [(493, fill), (500, query), (1000, query)]
    assert writes["lease:stop"] == [(0, fill), (7, query), (250, stop)]
    assert writes["pressure:save"] == [(0, stop), (500, b"C>MEM_S>0\n")]
    assert writes["pressure:firmness"] == [(493, b"C>SETP>0>30\n"), (500, query)]
    assert writes["pressure:recall"] == [(486, b"C>MEMORY>0\n"), (493, query)]
    for end, ms in (("expire", 750), ("stop", 250)):
        row = rows[f"lease:{end}"]
        assert (row["call"]["mode"], row["ended_ms"], row["before_release"]) == (
            "finite_probe",
            ms,
            2,
        )
    assert polls[0][1] == 800
    for n, ((trigger, at), value) in enumerate(
        zip(polls, (30, 21, 22, 23, 23, 30, 23), strict=True), 1
    ):
        data = f"RET>SP>000000{value:02X}".encode()
        assert trace.device[n - 1] == [at + 7, trigger, "notify", rx, data.hex(), 0]
        assert trace.published[n - 1] == [at + 7, n, "state", "logicdata_air_pump_pressure", value]


def test_receiver_rejects_missing_releases_misrouted_keys_and_invalid_probes() -> None:
    def quiet(uuid: str, frame: bytes) -> None:
        pytest.fail(f"unexpected notification {uuid} {frame.hex()}")

    scenario, layout = wire_inputs.case("logicdata_app")
    route = Route(scenario.bed_type, None, "arbitrary", layout, {})
    recipe = build(route)
    assert recipe
    bed = recipe.bed
    bed.respond("subscribe", RX1, b"", 0, quiet)
    for message, literal in (
        ("checksum", "f1f1010101047e"),
        ("unexpected", MIDDLE[0]),
        ("unexpected", "f1f1200101227e"),
    ):
        with pytest.raises(ValueError, match=message):
            bed.respond("write", TX1, bytes.fromhex(literal), 7, quiet)
    bed.respond("write", TX1, bytes.fromhex(BACK[0]), 7, quiet)
    with pytest.raises(ValueError, match="release"):
        bed.respond("before", "-", b"", 100, quiet)
    with pytest.raises(ValueError, match="release"):
        bed.respond("write", TX1, bytes.fromhex(LONG), 107, quiet)
    bed.respond("write", TX1, bytes.fromhex(SHORT), 107, quiet)
    detail = "Motor axis is absent from the selected layout"
    assert bed.intended("head_up", "ValueError", detail, declared=False)
    assert not bed.intended("head_up", "ValueError", detail, declared=True)
    assert not bed.intended("back_up", "ValueError", detail, declared=False)
    assert not bed.intended("head_up", "ValueError", "changed", declared=False)
    layout["properties"][TX1] = ["notify"]
    assert build(route) is None

    bare = Bare()
    with pytest.raises(ValueError, match="AnyKey"):
        bare.respond("write", BARE, bytes.fromhex("c00a7ae878fa175c7f16a193c0"), 0, quiet)
    bare.respond("write", BARE, bytes.fromhex("c00a85cbf95a9e86b85dc23ac0"), 7, quiet)
    with pytest.raises(ValueError, match="STOP"):
        bare.respond("before", "-", b"", 17, quiet)

    pump = Pump()
    pump.respond("subscribe", "0000ffe2-0000-1000-8000-00805f9b34fb", b"", 0, quiet)
    with pytest.raises(ValueError, match="STOPN"):
        pump.respond("write", "0000ffe1-0000-1000-8000-00805f9b34fb", b"C>MEM_S>0\n", 500, quiet)


def test_replay_rejects_stale_feedback_and_an_altered_bare_stop() -> None:
    snapshot = wire_store.load(family=FAMILY)
    cases = snapshot["scenarios"]
    ids = [FAMILY, PUMP, PHONE_T3]
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, ids, require_full=True)) == {}
        cases[FAMILY]["commands"]["back_up"]["writes"][-1][3] = "c00a85cbf95a9e86b85dc23ac0"
        pressure = cases[PUMP]["info"]["device"]
        pressure[2][4] = pressure[1][4]
        alarm = next(
            row
            for row in cases[PHONE_T3]["info"]["device"]
            if row[4] == "f2f2510801012a061e030203007e"
        )
        alarm[4] = LEVEL_FOUR
        errors = runner.run(wire_snapshot.replay(snapshot, ids, require_full=True))
        assert "command back_up write" in errors[FAMILY]
        assert "published" in errors[PUMP] and "published" in errors[PHONE_T3]
