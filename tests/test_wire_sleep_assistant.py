"""Independent app vectors and observable receiver behavior at both wire instants."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest

from scripts import wire_beds, wire_contract, wire_inputs, wire_snapshot, wire_store

_UART = ("6e400002-b5a3-f393-e0a9-e50e24dcca9e", "6e400003-b5a3-f393-e0a9-e50e24dcca9e")
_INTL = ("0000b002-0000-1000-8000-00805f9b34fb", "0000b003-0000-1000-8000-00805f9b34fb")
_P1 = ("d973f2e2-b19e-11e2-9e96-0800200c9a66", "d973f2e1-b19e-11e2-9e96-0800200c9a66")
_UP = bytes.fromhex("aa03000a00040101000000f9f355")
_ZERO = bytes.fromhex("aa03000a00040100000000faf355")
_LIGHT = bytes.fromhex("aa03000a00040100000200f8f355")
_LIGHT_QUERY = bytes.fromhex("aa01000901210000020000d155")
_FLAT = bytes.fromhex("aa03000a00040100000008f2f355")
_HEAD = bytes.fromhex("aa03000a00040100080000f2f355")
_OFF = bytes.fromhex("aa03000a00040100000002f8f355")
_QUERY = bytes.fromhex("aa100009000303020708e8e755")
_RESTORE = bytes.fromhex("aa0b001000100a000000000000ee040000f3e555")
_REST = bytes.fromhex("aa07000c00040501b00400000045e955")
_SIDE_B = bytes.fromhex("aa03000b0004010100000002f7f355")
_STOP_B = bytes.fromhex("aa03000b0004010000000002f8f355")
_IDENTITY = "sleep_assistant:identity"
_SMART = "smart_life_base"
_RENEW = "wellness_retreat"
_RELAX = "wellness_retreat:relax"
_HEAT = "softide_335:heating"
_P2 = "softide_335:sfd1_p2"


class _Run:
    def __init__(self, case: wire_store.Snapshot, chars: dict[str, str], instant: int) -> None:
        self.instant = instant
        self.info = case["info"]
        delta = self.info["second"]["commands"] if instant else {}
        self.rows = dict(wire_contract.ordered(case["commands"], delta))
        self.trace = wire_contract.timeline(case, chars, instant)

    def writes(self, name: str) -> list[tuple[int, bytes]]:
        start = self.rows[name]["at_ms"]
        return [
            (op.at_ms - start, op.payload)
            for op in self.trace.operations
            if op.command == name and type(op.kind) is bool
        ]

    def reports(self, name: str) -> list[tuple[int, bytes, bytes, dict[str, object]]]:
        """Join each notification to its exact request and synchronous publications."""
        reports = []
        for ordinal, (at, trigger, kind, _, payload, _) in enumerate(self.trace.device, 1):
            if kind != "notify":
                continue
            op = self.trace.operations[trigger - 1]
            if op.command == name:
                values = {
                    key: value
                    for t, consumed, event, key, value in self.trace.published
                    if consumed == ordinal and t == at and event == "state"
                }
                reports.append(
                    (at - self.rows[name]["at_ms"], op.payload, bytes.fromhex(payload), values)
                )
        return reports


@pytest.fixture(scope="module", params=(0, 1))
def runs(request: pytest.FixtureRequest) -> dict[str, _Run]:
    snapshot = wire_store.load(family="sleep_assistant")
    assert len(snapshot["scenarios"]) == 65
    result = {}
    for sid, case in snapshot["scenarios"].items():
        wire_store.require_full(case)
        result[sid] = _Run(case, snapshot["chars"], request.param)
    return result


def test_endpoint_write_mode_and_current_subscription(runs: dict[str, _Run]) -> None:
    for sid, run in runs.items():
        assert run.info["receiver"] == "model"
        assert all(row[2] != "position" for row in run.trace.published)
        if run.info["bed_type"] == "softide":
            tx, rx = _INTL
            response = not sid.endswith(":no_response")
        elif run.info["bed_type"] == "softide_335":
            tx, rx = _INTL if sid == _P2 else _P1
            response = sid == _P2
        else:
            tx, rx = _UART
            response = sid != _IDENTITY
        silent = sid in {"softide_335", "softide_335:memory"}
        if silent:
            assert not run.trace.device
        else:
            assert run.trace.operations[0].kind == "notify"
            assert run.trace.operations[-1].kind == "unnotify"
        for op in run.trace.operations:
            if op.kind in {"notify", "unnotify"}:
                assert not silent and op.characteristic == rx
            else:
                assert op.characteristic == tx and op.kind is response, (sid, op)
        subscription = 0
        for at, trigger, kind, uuid, _, index in run.trace.device:
            if kind == "disconnect":
                subscription += 1
                continue
            op = run.trace.operations[trigger - 1]
            assert (kind, uuid, index, at) == ("notify", rx, subscription, op.at_ms + 7)
            assert op.characteristic == tx and op.kind is response


def test_renewal_expiry_and_explicit_stop_on_every_route(runs: dict[str, _Run]) -> None:
    for sid, run in runs.items():
        if sid in {"softide:-1:primary", "softide:-1:primary:no_response"}:
            assert run.info["no_lease"] == "This layout only has one-shot buttons"
            assert run.writes("lease:expire") == [
                (0, _REST),
                (200, _OFF),
                (217, _ZERO),
                (450, _ZERO),
            ]
            assert run.writes("lease:stop") == [(0, _REST), (125, _ZERO)]
            continue
        setup = run.info["setup"]
        app = run.info["bed_type"]
        up, stop = _UP, _ZERO
        if app == "softide":
            if setup["protocol_variant"] in {"4", "9"}:
                up = bytes.fromhex("aa03000a00040105000000f5f355")
            period, tail = 300, () if setup["entry_data"]["product_type"] == "care" else (0,)
        elif app == "softide_335":
            period, tail = 300, (200, 800)
        elif app == _SMART:
            period, tail = 100, (100,)
        elif app == _RENEW:
            up, stop = _SIDE_B, _STOP_B
            period, tail = 200, (200,)
        else:
            period, tail = 200, (800,)
        for name, end in (("lease:expire", 2000), ("lease:stop", 1375)):
            row = run.rows[name]
            ticks = [(ms, up) for ms in range(0, end, period)]
            releases = [(end + delay, stop) for delay in tail]
            # The UART STOP wrapper also sends a neutral after owner cleanup.
            if name == "lease:stop" and app in {"sleep_assistant", _SMART, _RENEW}:
                releases.append((releases[-1][0] + 7, stop))
            assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
            assert (row["ended_ms"], row["before_release"]) == (end, len(ticks)), sid
            assert run.writes(name) == ticks + releases, sid


def test_fault_after_one_write_and_fresh_subscription(runs: dict[str, _Run]) -> None:
    deadlines = {_IDENTITY: 1000, _SMART: 200, _RENEW: 400, "softide": 300, _P2: 500}
    assert {sid for sid, run in runs.items() if "fault:link_loss" in run.rows} == deadlines.keys()
    for sid, deadline in deadlines.items():
        run = runs[sid]
        fault = run.rows["fault:link_loss"]
        assert fault["intended"] and fault["elapsed_ms"] == deadline
        assert run.writes("fault:link_loss") == [(0, _SIDE_B if sid == _RENEW else _UP)]
        assert [event for event in run.trace.device if event[2] == "disconnect"] == [
            [fault["at_ms"] + 75, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
        ]
        new = "reconnect:fault:link_loss"
        assert run.rows[new]["call"]["first_handle"] == 257
        assert next(op for op in run.trace.operations if op.command == new).kind == "notify"
        assert run.writes(new)[:2] == run.writes("connect")[:2]
        up, stop = _UP, _ZERO
        if sid == _RENEW:
            up = bytes.fromhex("aa03000b0004010100000000f9f355")
            stop = bytes.fromhex("aa03000b0004010000000000faf355")
        assert run.writes("after_loss:head_up")[0][1] == up
        assert run.writes("after_loss:head_up")[-1][1] == stop


def test_serial_order_startup_and_local_clock(runs: dict[str, _Run]) -> None:
    assist, smart, wellness = runs[_IDENTITY], runs[_SMART], runs[_RELAX]
    # Same decimal serial, two different encodings. A11 reverses decimal pairs.
    serial = b"7D0E004E38220CAB54C1"
    clock = (b"7308141A01020503040740", b"7308141A07100402133AEC")[assist.instant]
    assert assist.writes("connect") == [
        (100, serial),
        (107, bytes.fromhex("aa050109003412569a78bc8655")),
        (114, b"610473653D3F46"),
        (121, b"79031602016A"),
        (128, b"7102060680"),
        *((at, _ZERO) for at in (635, 935, 1135, 1435)),
        (1442, _LIGHT_QUERY),
        (2249, _LIGHT_QUERY),
        (2256, clock),
        (2363, clock),
        (2370, b"781501020000030000050000000000040063"),
    ]
    assert assist.reports("connect")[:2] == [
        (
            107,
            serial,
            bytes.fromhex("8b00000218000001050205"),
            {"sleep_assistant_capability_revision": 1},
        ),
        (107, serial, b"\x8e", {}),
    ]
    assert smart.writes("connect") == [
        (100, b"7D0E0004030201AB546B"),
        (107, b"79031602016A"),
        (114, b"7102060680"),
        (421, _ZERO),
        (621, _ZERO),
        (821, _ZERO),
    ]
    assert wellness.writes("connect") == [(200, b"7D0E0012345678AB54C1")]
    assert wellness.reports("connect") == [
        (207, b"7D0E0012345678AB54C1", bytes.fromhex("8e00000000020500"), {})
    ]
    for run in (assist, smart):
        assert any(
            event[2:] == ["diagnostic", "versions", {"bt": "2.18", "dsp": "1.05", "mcu": "2.05"}]
            for event in run.trace.published
        )
    assert any(
        event[2:] == ["diagnostic", "hardware_version", "2.05"]
        for event in wellness.trace.published
    )
    for run in (smart, wellness):
        assert next(op for op in run.trace.operations if op.command == "background").at_ms == 207

    # Nepal is on the following day, 5h45m ahead of the second UTC instant.
    start = (datetime(2026, 1, 2, 3, 4, 5), datetime(2026, 7, 16, 2, 19, 56))[assist.instant]
    for run in runs.values():
        if run.info["bed_type"] not in {"sleep_assistant", _SMART, _RENEW}:
            continue
        assert run.info["time_controls"] == ["clock", "alarm"]
        assert len(run.writes("sync_clock")) == 1
        for op in run.trace.operations:
            if op.command in {"background", "sync_clock"} or op.payload.startswith(b"7308"):
                local = start + timedelta(milliseconds=op.at_ms)
                body = bytes(
                    (
                        0x73,
                        8,
                        20,
                        26,
                        local.month,
                        local.day,
                        local.isoweekday() % 7,
                        local.hour,
                        local.minute,
                        local.second,
                    )
                )
                assert op.payload == (body + bytes((255 - sum(body) % 256,))).hex().upper().encode()


def test_alarm_enable_clear_and_row_order(runs: dict[str, _Run]) -> None:
    for sid, run in runs.items():
        app = run.info["bed_type"]
        if app == _RENEW:
            assert run.writes("alarm:enabled") == [(100, b"7B0701061E00803E0199")]
            assert run.writes("alarm:clear") == [(100, b"7B07010000000000007C")]
            assert not run.reports("alarm:enabled")
            continue
        if app not in {"sleep_assistant", _SMART}:
            continue
        if app == _SMART:
            at, enable, display = 200, b"7B0701061E0010230124", "06:30 Zero G open Mon, Fri, Sun"
            assert run.writes("alarm:sixth") == [
                (200, b"7B0706142D0003000132"),
                (207, b"7102060680"),
            ]
            assert run.writes("alarm:clear_sixth")[0] == (200, b"7B070600000000000077")
            assert (
                run.reports("alarm:sixth")[5][3]["sleep_assistant_alarm_6"]
                == "20:45 Massage open Alarm"
            )
        else:
            at, enable, display = 0, b"7B0701071E0010000146", "07:30 Zero G open Alarm"
        assert run.writes("alarm:enabled") == [(at, enable), (207, b"7102060680")], sid
        assert run.writes("alarm:clear") == [(at, b"7B07010000000000007C"), (207, b"7102060680")]
        reports = run.reports("alarm:enabled")
        assert len(reports) == 6
        for slot, (when, request, reply, state) in enumerate(reports, 1):
            assert (when, request, reply[:3]) == (214, b"7102060680", b"\x83\x00\x00")
            assert f"sleep_assistant_alarm_{slot}" in state
        assert reports[0][2] == b"\x83\x00\x00" + bytes.fromhex(enable.decode())[3:9] + b"\x00"
        assert reports[0][3] == {"sleep_assistant_alarm_1": display}
        assert run.reports("alarm:clear")[0][3] == {"sleep_assistant_alarm_1": None}
        if app == "sleep_assistant":
            assert "Flat open Alarm" in str(reports[-1][3]["sleep_assistant_alarm_6"])
            assert reports[-1][2] == run.reports("alarm:clear")[-1][2]


def test_sleep_assist_visibility_and_auxiliary_vectors(runs: dict[str, _Run]) -> None:
    palette, selected, identity = (
        runs["sleep_assistant:palette"],
        runs["sleep_assistant:selected"],
        runs[_IDENTITY],
    )
    # Same [o2,o5] order. The second o5 remains callable below HW-218.
    assert "button:sleep_assistant_memory" not in palette.rows
    assert "button:sleep_assistant_one_button_sleep" in identity.rows
    assert palette.reports("button:sleep_assistant_one_button_sleep")[0][3] == {
        "sleep_assistant_one_button": True
    }
    memory = bytes.fromhex("aa03000a00040100000100f9f355")
    for run in (selected, identity):
        assert run.writes("button:sleep_assistant_memory") == [
            (600, memory),
            (1501, _ZERO),
            (1701, _ZERO),
            (1901, _ZERO),
        ]
        assert run.writes("hold_memory") == [
            *((at, memory) for at in range(200, 1200, 200)),
            (2000, _ZERO),
            (2500, _ZERO),
        ]
        assert run.writes("light:rgb") == [
            (0, bytes.fromhex("aa010010000a01000000000101bb102030d7ef55"))
        ]
        assert run.writes("light:white") == [
            (0, bytes.fromhex("aa010010000a01000000000101bb00000037ef55"))
        ]
    red = bytes.fromhex("aa010010000a01000000000001bb00000038ef55")
    assert palette.writes("select:sleep_assistant_palette=red") == [(0, red)]
    assert palette.reports("select:sleep_assistant_palette=red") == [
        (
            7,
            red,
            bytes.fromhex("ddee09a10000010000"),
            {"sleep_assistant_palette": "red", "under_bed_lights_on": True},
        )
    ]
    assert identity.writes("select:sleep_assistant_anti_snore=mid") == [
        (0, b"781502000200000300000500000000040062")
    ]
    assert identity.reports("select:sleep_assistant_anti_snore=mid")[0][3] == {
        "sleep_assistant_anti_snore": "mid"
    }
    assert identity.writes("async_refresh_diagnostics") == [(0, b"7A0606000015000064")]
    assert palette.rows["light_color"]["intended"] and not palette.writes("light_color")
    assert identity.rows["light_color"]["status"] == "ok"


def test_signed_light_feedback_and_silent_negative_routes(runs: dict[str, _Run]) -> None:
    for sid in ("sleep_assistant:palette", _SMART):
        run = runs[sid]
        for name, on in (("lights_toggle", False), ("lights_on", True), ("lights_off", False)):
            zeros = (
                (307, 507, 707)
                if sid == _SMART and name == "lights_toggle"
                else (407, 607, 807, 1007)
            )
            assert run.writes(name) == [(0, _LIGHT), *((t, _ZERO) for t in zeros)]
            [(at, request, report, state)] = run.reports(name)
            assert (at, request) == (zeros[0] + 7, _ZERO)
            assert (len(report), report[0]) == (22 if sid == _SMART else 19, 0xDD)
            assert report[15 if sid == _SMART else 14] == (0x40 if on else 0x80)
            assert state["under_bed_lights_on"] is on
            assert state["massage_timer"] == 10
    for sid, query in (("sleep_assistant", _LIGHT_QUERY), ("smart_life_base:series", _ZERO)):
        for name in ("lights_on", "lights_off"):
            assert runs[sid].rows[name]["intended"]
            assert runs[sid].writes(name) == [(0, query)]
            assert not runs[sid].reports(name)
    smart = runs[_SMART]
    assert smart.writes("switch:sleep_assistant_storage=on") == [(0, b"600473653D0185")]
    assert smart.writes("switch:sleep_assistant_storage=off") == [(0, b"600473653D0086")]
    assert not smart.reports("switch:sleep_assistant_storage=on")
    assert smart.rows["memory_recall_1"]["status"] == "ok"
    assert runs["smart_life_base:series"].rows["memory_recall_1"]["intended"]
    assert runs["smart_life_base:series"].reports("button:sleep_assistant_massage_timer_cycle") == [
        (314, _ZERO, bytes.fromhex("02000000000000000000000000000002000000"), {"massage_timer": 20})
    ]


def test_wellness_sides_keep_their_own_timer_and_release(runs: dict[str, _Run]) -> None:
    relax, renew = runs[_RELAX], runs[_RENEW]
    stop_a = bytes.fromhex("aa03000b0004010000000001f9f355")
    tilt_a = bytes.fromhex("aa03000b0004015000000001a9f355")
    assert renew.writes("side_a:move_tilt_up") == [
        *((at, tilt_a) for at in range(0, 2000, 200)),
        (2200, stop_a),
    ]
    assert renew.writes("side_b:preset_tv") == [
        (0, bytes.fromhex("aa03000b0004010040000802b0f355")),
        (207, _STOP_B),
    ]
    for name in ("tilt_up", "preset_tv"):
        assert relax.rows[name]["intended"] and not relax.writes(name)
        assert renew.rows[name]["status"] == "ok"
    for side, stop, key, initial, changed in (
        ("side_a", stop_a, "aa03000b0004010002000001f7f355", 10, 20),
        ("side_b", _STOP_B, "aa03000b0004010002000002f6f355", 20, 30),
    ):
        assert relax.writes(f"{side}:timer") == [(0, bytes.fromhex(key)), (307, stop)]
        for name, minutes in (("massage", initial), ("timer", changed)):
            [(at, request, report, state)] = relax.reports(f"{side}:{name}")
            assert at == 7 and request[11] == report[14] == stop[11]
            assert state == {"massage_timer": minutes}
    assert relax.writes("number:wellness_retreat_light_colour=0") == [
        (200, bytes.fromhex("aa0a0100000000d200bb0000008f"))
    ]
    assert relax.writes("number:wellness_retreat_light_colour=210") == [
        (200, bytes.fromhex("aa0a01000000000000bb0000008f"))
    ]


def test_international_programs_and_primary_vs_care(runs: dict[str, _Run]) -> None:
    primary = runs["softide"]
    care = runs["softide:3:care:no_response"]
    assert primary.writes("button:softide_massage_head") == [(0, _HEAD), (17, _ZERO), (700, _QUERY)]
    assert care.writes("button:softide_massage_head") == [
        (0, _RESTORE),
        (300, _HEAD),
        (1000, _QUERY),
    ]
    for run in (primary, care):
        assert run.reports("button:softide_massage_foot") == [
            (
                707,
                _QUERY,
                b'{"code":3,"data":{"Ftype":0,"FuncF":1,"Tim":6000}}',
                {"massage_timer": 2},
            )
        ]
    mode = bytes.fromhex("aa0b001000100a040404040000ee0a0000dde555")
    assert primary.writes("button:softide_relaxation") == [(0, mode), (17, _ZERO), (700, _QUERY)]
    assert care.writes("button:softide_relaxation") == [(0, mode)]
    assert primary.writes("button:softide_one_button_sleep") == [
        (0, bytes.fromhex("aa100009000303000000f9e755")),
        (17, _REST),
        (217, _OFF),
        (234, _ZERO),
        (817, _OFF),
        (834, _ZERO),
        (1417, bytes.fromhex("aa03000a00040100000040baf355")),
        (1434, _ZERO),
    ]
    layouts = set()
    for run in runs.values():
        if run.info["bed_type"] != "softide":
            continue
        data = run.info["setup"]["entry_data"]
        model = data["protocol_variant"]
        is_care = data["product_type"] == "care"
        tx_mode = run.info["setup"]["gatt"]["properties"][_INTL[0]]
        layouts.add((model, is_care, tuple(tx_mode)))
        assert ("button:softide_relaxation" in run.rows) == (
            model in {"3", "4", "8", "9", "10", "11"}
        )
        assert ("button:softide_rest" in run.rows) != is_care
        assert ("button:softide_bow" in run.rows) == (
            not is_care and model in {"-1", "3", "4", "8", "9", "other"}
        )
        assert run.rows["memory_recall_1"]["intended"]
        if is_care:
            assert all(op.payload != _ZERO for op in run.trace.operations)
        if model == "-1" and not is_care:
            assert run.rows["head_up"]["intended"] and not run.writes("head_up")
            assert run.writes("button:softide_rest")[-2:] == [(1400, _FLAT), (1417, _ZERO)]
        else:
            up = bytes.fromhex("aa03000a00040105000000f5f355") if model in {"4", "9"} else _UP
            assert run.writes("head_up") == [(0, up), (300, up), (600, up)] + (
                [] if is_care else [(900, _ZERO)]
            )
    assert len(layouts) == 52


def test_smart_relaxation_expires_without_a_control_write(runs: dict[str, _Run]) -> None:
    for sid in ("softide:10:primary", "softide:10:primary:no_response"):
        run = runs[sid]
        begin = run.rows["relax:begin"]["at_ms"]
        expired = run.rows["relax:expired"]["at_ms"]
        assert [
            (t - begin, value)
            for t, _, event, key, value in run.trace.published
            if event == "state" and key == "softide_program" and begin <= t <= expired
        ] == [(0, None), (1500, "Smart relaxation program"), (601500, None)]
        assert run.writes("relax:expired") == [(0, _QUERY)]
        assert all(op.at_ms < begin + 1500 or op.at_ms >= expired for op in run.trace.operations)


def test_sfd1_route_specific_programs_and_massage(runs: dict[str, _Run]) -> None:
    prepare = bytes.fromhex("aa07000c00040501680100000090e955")
    yoga = bytes.fromhex("aa03000a00040109000000f1f355")
    for sid in ("softide_335", "softide_335:memory", _HEAT, _P2):
        run = runs[sid]
        times = range(360, 40320, 60) if sid == _P2 else range(600, 40500, 300)
        assert run.writes("button:softide_335_start_yoga") == [
            (0, prepare),
            *((at, yoga) for at in times),
        ]
        if sid not in {_HEAT, _P2}:
            assert run.rows["massage_off"]["intended"] and not run.writes("massage_off")
            continue
        assert run.writes("massage_off") == [(0, _OFF), (600, _OFF), (807, _ZERO), (1407, _ZERO)]
        assert run.writes("massage:restore") == [
            (0, _RESTORE),
            (307, _HEAD),
            (514, _ZERO),
            (1114, _ZERO),
        ]
        active = (
            b'{"data":{"Ftype":0,"FuncF":1,"Tim":6000}}'
            if sid == _P2
            else bytes.fromhex("109c000000007117000000000000000001")
        )
        assert run.reports("massage:restore") == [(314, _HEAD, active, {"massage_timer": 2})]
        assert [row[3] for row in run.reports("massage_off")] == [{"massage_timer": 0}] * 2
    assert runs["softide_335:memory"].writes("memory_recall_2") == [
        (0, bytes.fromhex("aa03000a00040100400000baf355")),
        (207, _ZERO),
        (807, _ZERO),
    ]
    assert runs["softide_335"].rows["memory_recall_1"]["intended"]


def test_sfd1_waist_program_and_two_zone_readback(runs: dict[str, _Run]) -> None:
    run = runs[_HEAT]
    waist = bytes.fromhex("aa0700170008100100000000ce000000000000000000000020da55")
    foot = bytes.fromhex("aa0700170008100100000000ce01000000000000000000001fda55")
    assert run.writes("connect") == run.writes("heat:readback") == [(0, waist), (1007, foot)]
    assert not runs[_P2].writes("connect")
    start = bytes.fromhex(
        (
            "aa0700170008100100000000cc0004002400030f00000000e8da55",
            "aa0700170008100100000000cc0004002400020f00000000e9da55",
        )[run.instant]
    )
    end = bytes.fromhex(
        (
            "aa0700170008100100000000cc00ff002400030f00000000edda55",
            "aa0700170008100100000000cc00ff002400020f00000000eeda55",
        )[run.instant]
    )
    move = bytes.fromhex("aa03000a00040140000000baf355")
    assert run.writes("button:softide_335_start_waist_care") == [
        (0, start),
        (1007, move),
        (1307, bytes.fromhex("aa07000c00040501680100000090e955")),
        *((1607 + 300 * i, move) for i in range(99)),
        (900000, end),
        (900807, _FLAT),
    ]
    assert run.writes("button:softide_335_end_waist_care") == [
        (1000, end),
        (2007, _FLAT),
        (3014, end),
    ]
    assert run.writes("heat:waist")[-1] == (
        14,
        bytes.fromhex("aa0700170008100100000000cc0004002400011e00000200d9da55"),
    )
    assert run.writes("heat:foot")[-1] == (
        7,
        bytes.fromhex("aa0700170008100100000000cc0100ff0020000002000200feda55"),
    )
    assert run.reports("heat:readback") == [
        (
            7,
            waist,
            bytes.fromhex("129d000000000000cd000400242015180000"),
            {
                "softide_335_waist_heat_power": True,
                "softide_335_waist_heat_actual": 36.0,
                "softide_335_waist_heat_remaining": 90,
            },
        ),
        (
            1014,
            foot,
            bytes.fromhex("129d000000000000cd010400242015180000"),
            {
                "softide_335_foot_heat_power": False,
                "softide_335_foot_heat_actual": None,
                "softide_335_foot_heat_remaining": 0,
            },
        ),
    ]


def _receiver(sid: str) -> wire_beds.Bed:
    scenario, layout = wire_inputs.case(sid)
    recipe = wire_beds.create(
        scenario.bed_type,
        scenario.protocol_variant,
        "arbitrary-label",
        layout,
        scenario.entry_data,
        receiver_options=scenario.receiver_options,
        family="sleep_assistant",
    )
    assert recipe is not None
    return recipe.bed


def test_serial_and_calibration_must_match_the_selected_receiver() -> None:
    bed = _receiver(_IDENTITY)
    tx, rx = _UART
    notify = Mock()
    with pytest.raises(ValueError, match="before subscription"):
        bed.respond("write", tx, b"7D0E004E38220CAB54C1", 100, notify)
    bed.respond("subscribe", rx, b"", 0, notify)
    with pytest.raises(ValueError, match="expected selected serial"):
        bed.respond("write", tx, b"7D0E0012345678AB54C1", 100, notify)
    notify.assert_not_called()
    bed.respond("write", tx, b"7D0E004E38220CAB54C1", 100, notify)
    with pytest.raises(ValueError, match="calibration"):
        bed.respond("write", tx, bytes.fromhex("aa05010900000000000000f055"), 107, notify)
    bed.respond("write", tx, bytes.fromhex("aa050109003412569a78bc8655"), 107, notify)
    with pytest.raises(ValueError, match="remote frame"):
        bed.respond("write", tx, bytes.fromhex("aa03000a00040101000000faf355"), 114, notify)


def test_missing_or_cross_side_release_cannot_be_masked_by_another_call() -> None:
    notify = Mock()
    wellness = _receiver(_RENEW)
    tx, rx = _UART
    wellness.respond("subscribe", rx, b"", 0, notify)
    wellness.respond("write", tx, b"7D0E0000000000AB5475", 200, notify)
    wellness.respond("write", tx, _SIDE_B, 300, notify)
    with pytest.raises(ValueError, match="wrong side"):
        wellness.respond("write", tx, bytes.fromhex("aa03000b0004010000000001f9f355"), 500, notify)
    with pytest.raises(ValueError, match="missing remote release"):
        wellness.respond("before", "-", b"", 510, notify)
    wellness.respond("write", tx, _STOP_B, 520, notify)
    wellness.respond("before", "-", b"", 530, notify)

    # Same GATT service, two zeros for SFD1, one for primary, none for care.
    for sid, zeros in ((_P2, 2), ("softide", 1), ("softide:3:care", 0)):
        receiver = _receiver(sid)
        tx, rx = _INTL
        receiver.respond("subscribe", rx, b"", 0, notify)
        receiver.respond("write", tx, _UP, 10, notify)
        for i in range(zeros):
            with pytest.raises(ValueError, match="missing remote release"):
                receiver.respond("before", "-", b"", 200 + 600 * i, notify)
            receiver.respond("write", tx, _ZERO, 210 + 600 * i, notify)
        receiver.respond("before", "-", b"", 1000, notify)
        if not zeros:
            with pytest.raises(ValueError, match="care has no release"):
                receiver.respond("write", tx, _ZERO, 1100, notify)


def test_rejection_requires_the_exact_probe_route_and_failure() -> None:
    primary = _receiver("softide:-1:primary")
    care = _receiver("softide:-1:care")
    detail = "This control is unavailable for the selected Softide model or route."
    assert primary.intended("head_up", "ServiceValidationError", detail, declared=False)
    assert care.intended("head_up", "ServiceValidationError", detail, declared=False) is None
    assert primary.intended("head_up", "ServiceValidationError", detail, declared=True) is None
    assert (
        primary.intended("head_up", "ServiceValidationError", detail + "!", declared=False) is None
    )
    assert primary.intended("head_up", "ValueError", detail, declared=False) is None
    assert (
        primary.intended("button:softide_rest", "ServiceValidationError", detail, declared=False)
        is None
    )
    assert (
        _receiver(_SMART).intended(
            "fault:link_loss",
            "ServiceValidationError",
            "The bed connection or selected side changed. Try again.",
            declared=True,
        )
        is None
    )


def test_sfd1_ordinary_heat_toggle_needs_no_waist_program() -> None:
    bed = _receiver(_HEAT)
    tx, rx = _P1
    notify = Mock()
    bed.respond("subscribe", rx, b"", 0, notify)
    start = bytes.fromhex("aa0700170008100100000000cc0004002400030f00000000e8da55")
    stop = bytes.fromhex("aa0700170008100100000000cc00ff002400030f00000000edda55")
    bed.respond("write", tx, start, 7, notify)
    bed.respond("before", "-", b"", 14, notify)
    bed.respond("write", tx, stop, 21, notify)
    bed.respond("before", "-", b"", 28, notify)

    bed.respond("write", tx, start, 35, notify)
    bed.respond("write", tx, bytes.fromhex("aa03000a00040140000000baf355"), 1042, notify)
    with pytest.raises(ValueError, match="unfinished program"):
        bed.respond("before", "-", b"", 1049, notify)


def test_sfd1_duplicate_gate_and_restore_are_specific_to_massage() -> None:
    bed = _receiver(_P2)
    tx, rx = _INTL
    notify = Mock()
    bed.respond("subscribe", rx, b"", 0, notify)
    bed.respond("write", tx, _UP, 0, notify)
    bed.respond("write", tx, _UP, 300, notify)
    bed.respond("write", tx, _ZERO, 500, notify)
    bed.respond("write", tx, _ZERO, 1100, notify)
    notify.assert_not_called()
    frequency = bytes.fromhex("aa0b001000100a040404040000ee0a0000dde555")
    timer = bytes.fromhex("aa03000a00040100020000f8f355")
    for frame, start in ((frequency, 1200), (timer, 2100)):
        bed.respond("write", tx, frame, start, notify)
        bed.respond("write", tx, _ZERO, start + 200, notify)
        bed.respond("write", tx, _ZERO, start + 800, notify)
    with pytest.raises(ValueError, match="missing frequency restore"):
        bed.respond("write", tx, _OFF, 3000, notify)
    bed.respond("write", tx, _RESTORE, 3010, notify)
    bed.respond("write", tx, _OFF, 3317, notify)
    with pytest.raises(ValueError, match="duplicate massage"):
        bed.respond("write", tx, _OFF, 3826, notify)
    bed.respond("write", tx, _OFF, 3827, notify)
    bed.respond("write", tx, _ZERO, 4034, notify)
    bed.respond("write", tx, _ZERO, 4634, notify)
    bed.respond("before", "-", b"", 4641, notify)


def test_replay_rejects_a_stale_waist_power_report() -> None:
    snapshot = wire_store.load(family="sleep_assistant")
    case = snapshot["scenarios"][_HEAT]
    run = _Run(case, snapshot["chars"], 0)
    reports = {
        run.trace.operations[event[1] - 1].command: event
        for event in case["info"]["device"]
        if event[4].startswith("129d000000000000cd00")
    }
    after = reports["button:softide_335_refresh_heat"]
    assert after[4] == "129d000000000000cd000000242500000000"
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [_HEAT], require_full=True)) == {}
        after[4] = reports["connect"][4]
        changes = runner.run(wire_snapshot.replay(snapshot, [_HEAT], require_full=True))
    assert changes[_HEAT].startswith("command number:softide_335_waist_heat_duration=30 write 0")
