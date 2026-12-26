"""DoubleSleep 1.2.24 build 109, accepted binary catalog and existing P3 probes."""

from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_store
from scripts.wire_beds import doublesleep
from tests.test_wire_calma import (
    INFO,
    REVISION,
    RX,
    TX,
    UART,
    UartTrace,
    omit_release,
    route_for,
    stale_report,
)

_P1 = "doublesleep:p1"
_P2 = "doublesleep:p2"
_LIVE = "doublesleep:p2:xiaobao"
_P3 = "doublesleep:p3"
_MFP = "2a000005810900ffff00002225124b"
_STATUS = "2a0000078100"
_MASSAGE = "2a000002810103"
_SONIC = "2a0000068100"
_LIGHT = "2a0000048100"
_P1_IDLE = "a50b0000000000000000000000000000030000"
_P2_IDLE = "2a0000078109000002000000003203"


@pytest.fixture(scope="module")
def snapshot() -> wire_store.Snapshot:
    return wire_store.load(family="doublesleep")


def _revision(trace: UartTrace, *, denied: bool = False) -> None:
    assert trace.stream.operations[0] == (0, "connect", RX, "notify", b"")
    assert trace.info["setup"]["gatt"]["service_scoped"] is True
    assert REVISION in dict(trace.info["setup"]["gatt"]["services"])[UART]
    for i, op in enumerate(trace.stream.operations, 1):
        if op.kind != "read":
            continue
        assert op.characteristic == REVISION and trace.services[str(i)] == INFO
        assert op.command in ("connect", "reconnect:fault:link_loss")
        previous = trace.stream.operations[i - 2]
        assert previous.command == op.command and op.at_ms == previous.at_ms + 7
        assert previous.payload.hex() in ("00b0", _STATUS) or b'"s_init"' in previous.payload
        event = (
            [op.at_ms, i, "read_error", REVISION, "", "SleepEase revision unavailable"]
            if denied
            else [op.at_ms, i, "value", REVISION, "312e32"]
        )
        assert event in trace.stream.device
    assert trace.services and trace.commands["connect"]["status"] == "ok"


def _fixed_keys(trace: UartTrace, driver: str, legacy: bool) -> None:
    # Match each app index on its own action, including the aliased P1 keys.
    static = json.loads((Path(__file__).parent / "fixtures/doublesleep_commands.json").read_text())
    calls = {
        1: "stop_all",
        14: "memory_recall_1",
        15: "memory_recall_2",
        16: "preset_anti_snore",
        17: "preset_lounge",
        18: "preset_tv",
        19: "preset_zero_g",
        20: "memory_program_1",
        21: "memory_program_2",
        22: "save:anti_snore",
        23: "save:lounge",
        24: "save:tv",
        25: "save:zero_g",
        26: "preset_flat",
        28: "switch:doublesleep_massage=on",
        29: "switch:doublesleep_massage=off",
        59: "switch:doublesleep_privacy=on",
        60: "switch:doublesleep_privacy=off",
        64: "background",
        89: "switch:doublesleep_sonic=on",
        90: "switch:doublesleep_sonic=off",
    }
    for row in static:
        if row["driver"] != driver:
            continue
        index = row["index"]
        default = "hold_doublesleep_" if 2 <= index <= 13 else "button:doublesleep_"
        name = calls.get(index, default + str(index))
        if not legacy and index in (64, 66):
            assert name not in trace.commands
        else:
            # Stop lets the keys go first, so its own command comes last.
            frame = trace.writes(name)[-1 if index == 27 else 0][1]
            assert frame == row["expected"].replace(" ", ""), name


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", ["doublesleep", _P1, _P2, _LIVE])
def test_binary_driver_and_session(snapshot: wire_store.Snapshot, sid: str, instant: int) -> None:
    trace = UartTrace(snapshot, sid, instant)
    _revision(trace, denied=sid == _P1)
    p1 = sid in ("doublesleep", _P1)
    _fixed_keys(trace, "p1" if p1 else "p2", sid != _LIVE)
    assert trace.info["time_controls"] == ["clock", "alarm"]
    assert not any(row[2] == "position" for row in trace.stream.published)
    assert trace.commands["read_positions"]["status"] == "no_writes"
    if p1:
        clock = ("07047e000204030405", "07047e061003021338")[instant]
        sync = ("07047e000204030526", "07047e06100302151d")[instant]
        calibration = ("07047e00020403052b", "07047e061003021522")[instant]
        assert trace.writes("connect") == [(200, clock), (407, clock), (914, "00b0")]
        state = trace.feedback("connect", _P1_IDLE)
        assert state["doublesleep_anti_mode"] == 2 and not state["doublesleep_massage_running"]
        alarm, query, reply = "07058208070f00010100", "00c0", "a50c00008208070f000100"
        privacy, status, on, off = (
            "01b2",
            "00b0",
            "a50b0000000000000000000000000100030000",
            _P1_IDLE,
        )
        up, stop = "05020000000100", "05020000000000"
    else:
        clock = ("aa00000301081a01020503040500", "aa00000301081a07100402133805")[instant]
        sync = ("aa00000301081a01020503050e00", "aa00000301081a07100402150505")[instant]
        calibration = ("aa00000301081a01020503051300", "aa00000301081a07100402150a05")[instant]
        assert trace.writes("connect") == [(0, _MFP), (207, clock), (414, clock), (921, _STATUS)]
        state = trace.feedback("connect", _P2_IDLE)
        assert (
            state["doublesleep_left_sensitivity"],
            state["doublesleep_right_sensitivity"],
            state["doublesleep_use_side"],
        ) == (2, 3, 3)
        alarm, query, reply = (
            "aa000003020801820801070f0000",
            "2a000003810101",
            "2a000003810801820801070f0000",
        )
        privacy, status, on, off = (
            "aa0000070201",
            _STATUS,
            "2a0000078109000002000001003203",
            _P2_IDLE,
        )
        up, stop = "aa000001010401000000", "aa000001010400000000"
    assert trace.writes("sync_clock") == [(0, sync)]
    assert trace.writes("alarm:program") == [(0, calibration), (7, alarm), (314, query)]
    state = trace.feedback("alarm:program", reply)
    assert state["doublesleep_alarm"] == {
        "days": 130,
        "preset": 4,
        "enabled": 1,
        "hour": 7,
        "minute": 15,
        "massage": 0,
    }
    assert state["doublesleep_alarm_enabled"] == 1
    disable = "07050000000000000000" if p1 else "aa00000302080100000000000000"
    assert trace.writes("button:doublesleep_48") == [(0, disable), (307, query)]
    cleared = "a50c000000000000000000" if p1 else "2a00000381080100000000000000"
    assert trace.feedback("button:doublesleep_48", cleared)["doublesleep_alarm_enabled"] == 0
    assert trace.writes("privacy:refresh") == [
        (0, privacy + "01"),
        (7, status),
        (14, privacy + "00"),
        (21, status),
    ]
    assert trace.feedback("privacy:refresh", on, write=1)["doublesleep_privacy"] == "on"
    assert trace.feedback("privacy:refresh", off)["doublesleep_privacy"] == "off"

    # The cover waits 300 ms after delivery. Timed control refreshes start-to-start.
    assert trace.writes("head_up") == [*((i * 307, up) for i in range(10)), (2770, stop)]
    assert trace.writes("hold_doublesleep_2") == [*((i * 300, up) for i in range(4)), (1000, stop)]
    interrupt = "aa0000010200"
    assert trace.writes("stop:head_open") == [(0, up), (300, stop), (307, stop)] + (
        [] if p1 else [(314, interrupt)]
    )
    for key, end, count in (("lease:expire", 950, 4), ("lease:stop", 650, 3)):
        row = trace.commands[key]
        assert row["call"]["mode"] == "finite_probe"
        assert (row["ended_ms"], row["before_release"]) == (end, count)
        release = [(end, stop)] if key == "lease:expire" else [(end, stop), (end + 7, stop)]
        if not p1 and key == "lease:stop":
            release.append((end + 14, interrupt))
        assert trace.writes(key) == [*((i * 300, up) for i in range(count)), *release]
    blocked = trace.commands["child_lock:blocked"]
    assert blocked["call"]["steps"][0] == {
        "entity": "switch",
        "key": "doublesleep_child_lock",
        "value": True,
    }
    assert blocked["error"] == "ValueError" and blocked["intended"] and not blocked["writes"]
    assert trace.writes("child_lock:unblocked") == [
        *((i * 300, up) for i in range(5)),
        (1400, stop),
    ]
    if sid != _LIVE:
        legacy = trace.commands["button:doublesleep_66"]
        assert trace.writes("background") == [(legacy["at_ms"] + 507, "01b301")]
        assert not any(
            event[2] == "notify" and event[4].startswith("a6") for event in trace.stream.device
        )


@pytest.mark.parametrize("instant", [0, 1])
def test_p1_aliases_short_massage_reply_and_loss_while_held(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    trace = UartTrace(snapshot, "doublesleep", instant)
    assert trace.writes("preset_flat") == [
        *((i * 307, "05020800000000") for i in range(10)),
        (2770, "05020000000000"),
    ]
    for n in (1, 2):
        assert not trace.writes(f"memory_program_{n}")
        assert trace.commands[f"memory_program_{n}"]["intended"]
    assert trace.writes("button:doublesleep_32") == [
        (200, "00b0")
    ]  # Empty builder, still a refresh.
    for action, report, head, foot, running in (
        ("on", "a50b0000580203f506", 4, 3, True),
        ("off", _P1_IDLE, 0, 0, False),
    ):
        name = f"switch:doublesleep_massage={action}"
        assert trace.writes(name) == [(0, "05020000010000"), (207, "00b0")]
        state = trace.feedback(name, report)
        assert (state["doublesleep_massage_head"], state["doublesleep_massage_foot"]) == (
            head,
            foot,
        )
        assert state["doublesleep_massage_on"] is running
    fault = trace.commands["fault:link_loss"]
    assert trace.writes("fault:link_loss") == [(0, "05020000000100")]
    assert fault["elapsed_ms"] == 300 and fault["error"] == "ConnectionError" and fault["intended"]
    assert [e for e in trace.stream.device if e[2] == "disconnect"] == [
        [fault["at_ms"] + 100, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
    ]
    assert trace.commands["reconnect:fault:link_loss"]["call"]["first_handle"] == 257
    assert (
        trace.feedback("reconnect:fault:link_loss", _P1_IDLE, subscription=1)["doublesleep_privacy"]
        == "off"
    )
    assert trace.writes("after_reconnect:move") == [
        (0, "05020000000800"),
        (300, "05020000000800"),
        (400, "05020000000000"),
    ]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [_P2, _LIVE])
def test_p2_capabilities_and_report_driven_commands(
    snapshot: wire_store.Snapshot, sid: str, instant: int
) -> None:
    trace = UartTrace(snapshot, sid, instant)
    live = sid == _LIVE
    if live:
        setup = trace.info["setup"]
        assert setup["protocol_variant"] is None and setup["entry_data"]["product_type"] == "10135"
        assert setup["factory_kwargs"] == {
            "device_name": "sleepbt",
            "advertisement_name": "sleepbt",
            "manufacturer_data": {"89": "01020304050686"},
        }
    mfp = (
        "2a000005810e0002010700000200000000000000"
        if live
        else "2a000005810e0002010100000100000000000000"
    )
    state = trace.feedback("connect", mfp, write=0)
    assert state["doublesleep_functions"] == ([7] if live else [1])
    assert state["doublesleep_ui"]["sonic_ui"] is live
    assert (
        trace.feedback("button:doublesleep_73", "2a00000881020118")["doublesleep_sensor_version"]
        == "1.24"
    )
    assert state["doublesleep_ui"]["profile"] == ("p2:10135" if live else "p2:3")
    assert trace.writes("preset_flat") == [(0, "aa000001030109"), (7, "aa000001010400000000")]
    for key, code in (
        ("memory_program_1", "25"),
        ("memory_program_2", "26"),
        ("save:anti_snore", "24"),
        ("save:lounge", "22"),
        ("save:tv", "23"),
        ("save:zero_g", "21"),
    ):
        assert trace.writes(key) == [(0, "aa0000010501" + code), (7, "aa000001010400000000")]
    for index, code, report, head, foot in (
        (35, "50", "110707000707", 1, 0),
        (36, "53", "190707000707", 4, 0),
        (37, "54", "190707110707", 4, 1),
        (38, "57", "190707190707", 4, 4),
    ):
        key = f"button:doublesleep_{index}"
        assert trace.writes(key) == [(0, "aa0000020101" + code), (207, _MASSAGE)]
        state = trace.feedback(key, "2a000002816303" + report)
        assert (state["doublesleep_massage_head"], state["doublesleep_massage_foot"]) == (
            head,
            foot,
        )
    state = trace.feedback("switch:doublesleep_massage=on", "2a000002816303355802065802")
    assert (state["doublesleep_massage_mode"], state["doublesleep_massage_time"]) == (3, 2)
    assert (
        trace.feedback("switch:doublesleep_massage=off", "2a000002816303000000000000")[
            "doublesleep_massage_on"
        ]
        is False
    )

    if live:
        assert trace.commands["button:doublesleep_54"]["step"] == 1
        assert trace.feedback("button:doublesleep_54", "2a0000048106020101020304")[
            "doublesleep_light_raw"
        ] == [2, 1, 1, 2, 3, 4]
        assert trace.writes("button:doublesleep_58") == [(0, "aa0000040106020001020304")]
        assert trace.writes("light:readback") == [(0, _LIGHT)]
        assert (
            trace.feedback("light:readback", "2a0000048106020001020304")["doublesleep_light_on"]
            == 0
        )
        sonic = trace.feedback("button:doublesleep_51", "2a000006810b0004080100050058025802")
        assert (
            sonic["doublesleep_sonic_head"],
            sonic["doublesleep_sonic_foot"],
            sonic["doublesleep_sonic_mode"],
        ) == (1, 3, 5)
        assert trace.writes("button:doublesleep_79") == [(0, "aa0000060203000106"), (207, _SONIC)]
        assert (
            trace.feedback("button:doublesleep_79", "2a000006810b0006080100050058025802")[
                "doublesleep_sonic_head"
            ]
            == 2
        )
        assert trace.writes("button:doublesleep_80") == [(0, "aa0000060203000104"), (207, _SONIC)]
        assert trace.writes("button:doublesleep_85") == [
            (0, "aa0000060b060003af04af04"),
            (207, _SONIC),
        ]
        assert (
            trace.feedback("button:doublesleep_85", "2a000006810b00040801000500b004b004")[
                "doublesleep_sonic_time"
            ]
            == 2
        )
    else:
        assert trace.writes("button:doublesleep_58") == [(0, "aa0000040106000100000000")]
        assert (
            trace.feedback("button:doublesleep_54", "2a0000048106000100000000")[
                "doublesleep_light_on"
            ]
            == 1
        )
        assert trace.writes("light:readback") == [(0, "aa0000040106000000000000"), (7, _LIGHT)]
        assert (
            trace.feedback("light:readback", "2a0000048106000000000000")["doublesleep_light_on"]
            == 0
        )
        assert trace.writes("button:doublesleep_79") == [(0, "aa0000060203000104"), (207, _SONIC)]
        assert trace.writes("button:doublesleep_80") == [(0, "aa0000060203000100"), (207, _SONIC)]


@pytest.mark.parametrize("instant", [0, 1])
def test_p3_retains_existing_json_only_compatibility(
    snapshot: wire_store.Snapshot, instant: int
) -> None:
    trace = UartTrace(snapshot, _P3, instant, response=True)
    _revision(trace)
    assert trace.info["time_controls"] == ["clock"]
    assert not any(key.startswith(("lease:", "alarm:")) for key in trace.commands)
    assert trace.commands["stop_all"]["status"] == "no_writes"
    for key in ("head_up", "legs_stop", "memory_recall_1", "memory_program_1", "preset_flat"):
        assert not trace.writes(key) and trace.commands[key]["intended"]
    stamp, offset = ((1767323045, 0), (1784147696, 5))[instant]
    writes = [(at, bytes.fromhex(data)) for at, data in trace.writes("connect")]
    assert [at for at, _ in writes] == [0, 507, 1014, 1021, 1028, 1035]
    assert [frame[1] for _, frame in writes] == [2, 4, 6, 8, 10, 12]
    assert (
        writes[0][1]
        == bytes.fromhex("020201003e000011035944593700")
        + (f'{{"id":1,"cmd":"s_time","val":{{"ts":{stamp},"utc":{offset}}}}}').encode()
    )
    assert [json.loads(frame[14:])["cmd"] for _, frame in writes[1:]] == [
        "q_realtime",
        "q_antiSnore",
        "q_sens",
        "q_part",
        "s_init",
    ]
    assert trace.writes("sync_clock") == [
        (
            0,
            "021c01003f000011035944593800"
            + (f'{{"id":27,"cmd":"s_time","val":{{"ts":{stamp + 1},"utc":{offset}}}}}')
            .encode()
            .hex(),
        )
    ]
    assert [1028, 1, "state", "doublesleep_left_sensitivity", 1] in trace.stream.published
    assert [1028, 1, "state", "doublesleep_right_sensitivity", 3] in trace.stream.published
    assert [1035, 2, "state", "doublesleep_use_side", 3] in trace.stream.published
    assert [1042, 3, "state", "doublesleep_sensor_version", "12"] in trace.stream.published
    assert [e[1] for e in trace.stream.device if e[2] == "notify"] == [5, 6, 7, 10, 11, 12]


def test_enabled_alarm_requires_explicit_time_in_both_passes(snapshot: wire_store.Snapshot) -> None:
    case = deepcopy(snapshot["scenarios"][_P2])
    assert wire_contract.missing_time_controls(case) == set()
    for rows in (case["commands"], case["info"]["second"]["commands"]):
        call = rows["alarm:program"]["call"]
        data = call["data"]
        assert call["service"] == "doublesleep.request" and "enabled" not in data
        call["data"] = {k: v for k, v in data.items() if k not in ("weekdays", "alarm_massage")}
        assert wire_contract.missing_time_controls(case) == set()
        for key in ("hour", "minute", "alarm_preset"):
            call["data"] = {k: v for k, v in data.items() if k != key}
            assert wire_contract.missing_time_controls(case) == {"alarm"}
        for override in (
            {"enabled": True},
            {"enabled": False},
            {"action": "save_preset"},
            {"minute": 60},
            {"hour": False},
            {"alarm_preset": "unknown"},
            {"weekdays": ["noday"]},
            {"weekdays": "sun"},
            {"alarm_massage": "yes"},
            {"alarm_massage": 1},
        ):
            call["data"] = {**data, **override}
            assert wire_contract.missing_time_controls(case) == {"alarm"}
        call["data"] = data


def test_gatt_selection_and_rejection_boundaries() -> None:
    route = route_for(_P2)
    recipe = doublesleep.build(route)
    assert recipe and isinstance(recipe.bed, doublesleep.DoubleSleep)
    assert not doublesleep.build(replace(route, variant="p3"))
    assert not doublesleep.build(replace(route, variant="unrelated"))
    assert not doublesleep.build(replace(route, entry_data={"product_type": "11135"}))
    assert not doublesleep.build(replace(route, layout={**route.layout, "service_scoped": False}))
    props = route.layout["properties"]
    props["*"] = ["notify", "write-without-response"]
    props[TX] = []
    assert not doublesleep.build(route)
    del props[TX]
    assert doublesleep.build(route)
    props[RX] = ["read"]
    assert not doublesleep.build(route)
    del route.layout["properties"]
    assert doublesleep.build(route)
    bed = recipe.bed
    bed.respond_gatt("subscribe", UART, RX, b"", 0, Mock())
    with pytest.raises(ValueError, match="service"):
        bed.respond_gatt("read", UART, REVISION, b"", 0, Mock())
    with pytest.raises(ValueError, match="service"):
        bed.respond_gatt("write", INFO, TX, b"\x00\xb0", 0, Mock())
    with pytest.raises(ValueError, match="P2 key"):
        bed.respond_gatt("write", UART, TX, b"\x00\xb0", 0, Mock())
    reject = bed.intended
    assert not reject(
        "memory_program_1",
        "ValueError",
        "This bed cannot save that memory position",
        declared=False,
    )
    assert not reject(
        "head_up",
        "ValueError",
        "The selected SleepEase profile has no bed controls",
        declared=False,
    )
    assert not reject("child_lock:blocked", "ValueError", "different", declared=True)
    assert not reject(
        "fault:link_loss", "ConnectionError", "SleepEase session ended", declared=True
    )


@pytest.mark.parametrize(
    ("sid", "arrow", "stop"),
    [
        (_P1, "05020000000100", "05020000000000"),
        (_P2, "aa000001010401000000", "aa000001010400000000"),
    ],
)
async def test_missing_arrow_release_aborts_fresh_capture(
    monkeypatch: pytest.MonkeyPatch,
    sid: str,
    arrow: str,
    stop: str,
) -> None:
    await omit_release(monkeypatch, "doublesleep", sid, arrow, stop, "missing SleepEase release")


def test_valid_stale_massage_response_changes_the_next_key() -> None:
    snapshot = wire_store.load(family="doublesleep")
    events = snapshot["scenarios"][_LIVE]["info"]["device"]
    _, idle, head_up, *_ = [e for e in events if e[4].startswith("2a00000281")]
    assert "button:doublesleep_36" in stale_report(snapshot, _LIVE, idle, head_up)
