"""BANVILLE candidate controls, corrected parser boundaries and the Q1–Q5 routes."""

from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route, banville

_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_MFP = "2a000005810901ffff00002225124b"
_STATE = "2a0000078100"
_LIGHT = "2a0000048100"
_MASSAGE = "2a000002810103"
_ALARM = "2a000003810101"
_VARIANTS = ("p1_2", "p1_3", "p1_5", "p1_unknown", "p2_4", "p2_5", "p2_unknown")
type Traffic = dict[str, list[tuple[int, str]]]


def _clock(p2: bool, instant: int, at_ms: int) -> str:
    local = (datetime(2026, 1, 2, 3, 4, 5), datetime(2026, 7, 16, 2, 19, 56))[instant]
    stamp = local + timedelta(milliseconds=at_ms)
    time = bytes((stamp.hour, stamp.minute, stamp.second)).hex()
    if p2:
        return (
            "aa0000030108"
            + ("1a071004" if instant else "1a010205")
            + time
            + ("05" if instant else "00")
        )
    return "0704" + ("7e061003" if instant else "7e000204") + time


@pytest.mark.parametrize("variant", _VARIANTS)
@pytest.mark.parametrize("instant", [0, 1])
def test_app_route(variant: str, instant: int) -> None:
    data = wire_store.load(family="banville")
    case = data["scenarios"]["banville" if variant == "p1_2" else f"banville:{variant}"]
    wire_store.require_full(case)
    info = case["info"]
    rows = dict(
        wire_contract.ordered(case["commands"], info["second"]["commands"] if instant else {})
    )
    trace = wire_contract.timeline(case, data["chars"], instant, write_ms=7)
    assert info["setup"]["protocol_variant"] == variant
    p2, model = variant.startswith("p2"), variant[3:]
    light = model in ("3", "4", "unknown")
    massage = model in ("3", "4")
    assert info["setup"]["factory_kwargs"]["device_name"] == ("SmartBedD1" if p2 else "SmartBed1")
    traffic: Traffic = {}
    for op in trace.operations:
        if op.kind == "notify":
            assert op.characteristic == _RX
        else:
            assert op.kind is False and op.characteristic == _TX
        traffic.setdefault(op.command, []).append(
            (op.at_ms - rows[op.command]["at_ms"], op.payload.hex())
        )

    alarm = _ALARM if p2 else "00c0"
    for command in ("connect", "reconnect:fault:link_loss"):
        expected = [(0, "")]
        if p2:
            expected.extend([(0, _MFP), (7, _MFP)])
        expected.extend([(300, _clock(p2, instant, rows[command]["at_ms"] + 300)), (307, alarm)])
        if massage:
            expected.append((514, _MASSAGE if p2 else "00b0"))
        assert traffic[command] == expected
    assert traffic["sync_clock"] == [(0, _clock(p2, instant, rows["sync_clock"]["at_ms"]))]
    refresh = [_STATE if p2 else "00b0", alarm]
    if p2 and massage:
        refresh.append(_MASSAGE)
    if p2 and light:
        refresh.append(_LIGHT)
    assert (
        traffic["button:banville_refresh"]
        == traffic["after_reconnect:refresh"]
        == [(7 * i, q) for i, q in enumerate(refresh)]
    )
    assert traffic["alarm:enable"] == [
        (0, "aa000003020801ff060116110001" if p2 else "0705ff05062a00010100"),
        (307, alarm),
    ]
    assert traffic["alarm:disable"] == [
        (0, "aa00000302080100000000000000" if p2 else "07050000000000000000"),
        (307, alarm),
    ]
    # Unknown offers a massage alarm but has no massage tab.
    assert ("alarm:massage" in rows) is light
    if light:
        assert traffic["alarm:massage"] == [
            (0, "aa000003020801ff080105230000" if p2 else "0705ff08052300010100"),
            (307, alarm),
        ]
    _accessories(traffic, p2, model)
    _movement(traffic, p2, model)
    for command in ("lease:expire", "lease:stop"):
        assert rows[command]["call"]["renew_after_ms"] == 800
    fault = rows["fault:link_loss"]
    assert fault["error"] == "BedNotConnectedError" and fault["elapsed_ms"] == 200
    assert rows["reconnect:fault:link_loss"]["at_ms"] == fault["at_ms"] + 200
    _reports(trace, p2, model, fault["at_ms"])


def _movement(traffic: Traffic, p2: bool, model: str) -> None:
    def key(value: int) -> str:
        if p2:
            return "aa0000010104" + value.to_bytes(3, "little").hex() + "00"
        return f"0502{value:08x}00"

    def hold(frame: str, end: int) -> list[tuple[int, str]]:
        return [(t, frame) for t in range(0, end, 200)] + [(end, key(0)), (end + 100, key(0))]

    axes = {"head": 1, "feet": 4}
    if model != "2":
        axes["tilt"] = 16
    if model in ("4", "unknown"):
        axes["lumbar"] = 64
    if model == "5":
        axes = {
            "left_head": 1,
            "right_head": 4,
            "both_heads": 5,
            "right_tilt": 16,
            "left_tilt": 64,
            "feet": 0x100 if p2 else 0x40000000,
            "both_tilts": 0x50,
        }
    for axis, up in axes.items():
        assert traffic[f"hold_{axis}_up"] == hold(key(up), 1000)
        assert traffic[f"hold_{axis}_down"] == hold(key(2 * up), 1000)
    assert traffic["head_up"] == hold(key(5 if model == "5" else 1), 200)
    assert traffic["lease:expire"] == hold(key(1), 2000)
    interrupt = "aa0000010200"
    assert traffic["lease:stop"] == hold(key(1), 1375) + ([(1482, interrupt)] if p2 else [])
    assert traffic["fault:link_loss"] == [(0, key(1))]
    tap = "stop:left_head_open" if model == "5" else "stop:head_open"
    assert traffic[tap] == hold(key(1), 200) + [(307, key(0)), (407, key(0))] + (
        [(414, interrupt)] if p2 else []
    )
    for name, mask, slot in (
        ("preset_flat", 0x8000000, 9),
        ("preset_zero_g", 0x1000, 1),
        ("preset_tv", 0x4000, 3),
        ("preset_anti_snore", 0x8000, 4),
        ("memory_recall_1", 0x10000, 5),
        ("memory_recall_2", 0x40000, 6),
    ):
        assert traffic[name] == ([(0, f"aa0000010301{slot:02x}")] if p2 else hold(key(mask), 3000))
    for name, code in (
        ("button:banville_save_zero_g", "21"),
        ("button:banville_save_tv", "23"),
        ("button:banville_save_anti_snore", "24"),
        ("memory_program_1", "25"),
        ("memory_program_2", "26"),
    ):
        assert traffic.get(name) == ([(0, "aa0000010501" + code)] if p2 else None)


def _accessories(traffic: Traffic, p2: bool, model: str) -> None:
    if model in ("2", "5"):
        assert "lights_toggle" not in traffic
    elif not p2:
        assert traffic["lights_toggle"] == [(0, "05020002000000")]
    else:
        on = "aa0000040106000101020304" if model == "unknown" else "aa0000040106020104030201"
        off = "aa0000040106000001020304" if model == "unknown" else "aa0000040106020004030201"
        assert (
            traffic["lights_toggle"]
            == traffic["lights_off"]
            == [(0, _LIGHT), (7, off), (14, _LIGHT)]
        )
        assert traffic["lights_on"] == [(0, _LIGHT), (7, on), (14, _LIGHT)]
        assert traffic["underbed_lights_off"] == [(0, _LIGHT)]
    for name, word, step in (
        ("timer", "05020000020000", "4a"),
        ("pattern", "05021000000000", "42"),
        ("foot", "05020000040000", "56"),
        ("head", "05020000080000", "4f"),
    ):
        command = f"button:banville_massage_{name}"
        if model not in ("3", "4"):
            assert command not in traffic
        elif p2:
            assert traffic[command] == [(0, _MASSAGE), (7, "aa0000020101" + step), (214, _MASSAGE)]
        else:
            assert traffic[command] == [(0, word), (207, "00b0")]
    if p2 and model == "4":
        assert traffic["massage:timer30"] == [(0, _MASSAGE), (7, "aa00000201014b"), (214, _MASSAGE)]
        assert traffic["massage:timer_off"] == [
            (0, _MASSAGE),
            (7, "aa000002010141"),
            (214, _MASSAGE),
        ]


def _reports(trace: wire_contract.Timeline, p2: bool, model: str, lost: int) -> None:
    reports = []
    subscriber = 0
    for n, (at, trigger, kind, target, frame, index) in enumerate(trace.device, 1):
        if kind == "disconnect":
            assert (at, trigger, index) == (lost + 135, "before:fault:link_loss", "link_loss")
            subscriber += 1
            continue
        reports.append(trigger)
        op = trace.operations[trigger - 1]
        assert (at, kind, target, index) == (op.at_ms + 7, "notify", _RX, subscriber)
        q = op.payload.hex()
        state = {
            k: v for t, i, category, k, v in trace.published if (t, i, category) == (at, n, "state")
        }
        if q == _MFP:
            match = int(trace.operations[trigger - 2].payload.hex() == _MFP)
            assert frame == f"2a000005810e0{match}0100000000" + (
                "01" if model == "unknown" else "02"
            )
        elif q in ("00c0", _ALARM):
            if op.command == "alarm:disable":
                assert state == {"banville_alarm_enabled": False, "banville_alarm_time": None}
            else:
                massage = (op.command == "alarm:massage" or subscriber) and model in (
                    "3",
                    "4",
                    "unknown",
                )
                assert state["banville_alarm_time"] == (
                    "05:35" if massage else "22:17" if p2 else "06:42"
                )
                assert state["banville_alarm_enabled"] is True
                if op.command == "alarm:enable":
                    assert frame == (
                        "2a000003810001ff0601161101" if p2 else "a50c0000ff05062a000100"
                    )
        elif q == _LIGHT:
            assert frame[:14] == "2a0000048106ff"
            assert frame[16:] == ("01020304" if model == "unknown" else "04030201")
            assert state["under_bed_lights_on"] is (frame[14:16] == "01")
        elif q == _STATE:
            assert frame == "2a000007810906000800000b000000" and not state
        elif model not in ("3", "4"):
            assert frame == (
                "a50b0000341200000000000000004050060000"
                if model == "unknown"
                else "a50b0000112200000000000000000e0f030000"
            )
            assert not state
        elif op.command == "connect":
            assert [
                state[key]
                for key in (
                    "massage_head_intensity",
                    "massage_foot_intensity",
                    "massage_pattern",
                    "massage_timer",
                )
            ] == ([4, 2, 4, 10] if p2 else [3, 1, 3, 20])
        elif op.command == "after_reconnect:refresh":
            assert state["massage_timer"] == (0 if p2 else 30)
            assert state["massage_active"] is (not p2)
    queries = {_MFP, _ALARM, _STATE, _MASSAGE, _LIGHT} if p2 else {"00b0", "00c0"}
    assert reports == [i for i, op in enumerate(trace.operations, 1) if op.payload.hex() in queries]
    assert subscriber == 1
    assert not any(row[2] == "position" for row in trace.published)
    statuses = [row[4] for row in trace.published if row[3] == "status"]
    assert len(statuses) == 2
    if p2:
        assert statuses[0] == {"status_6": 6, "status_8": 8, "status_11": 11}
    else:
        assert statuses[0]["mapped_16"] == (3 if model == "unknown" else 2)
    alarms = [row[4] for row in trace.published if row[3] == "alarm"]
    assert (alarms[0]["week"], alarms[1]["week"], alarms[1]["soft"]) == (
        128 if p2 else 0,
        255,
        int(p2),
    )


def test_uart_selection_and_incomplete_stop() -> None:
    _, layout = wire_inputs.case("banville")
    route = Route("banville", "p1_2", "banville", layout, {})
    layout["properties"] = {"*": ["write-without-response", "notify"], _TX: ["write"]}
    assert banville.build(route) is None
    layout["properties"] = {"*": [], _TX: ["write-without-response"]}
    assert banville.build(route) is None
    layout.pop("properties")
    recipe = banville.build(route)
    assert recipe
    bed, notify = recipe.bed, Mock()
    bed.respond("subscribe", _RX, b"", 0, notify)
    bed.respond("write", _TX, bytes.fromhex("07047e000204030405"), 307, notify)
    with pytest.raises(ValueError, match="layout"):
        bed.respond("write", _TX, bytes.fromhex("05020002000000"), 314, notify)
    bed.respond("write", _TX, bytes.fromhex("05020000000100"), 321, notify)
    with pytest.raises(ValueError, match="both STOPs"):
        bed.respond("before", "-", b"", 521, notify)
    bed.respond("write", _TX, bytes.fromhex("05020000000000"), 521, notify)
    with pytest.raises(ValueError, match="second STOP"):
        bed.respond("write", _TX, bytes.fromhex("05020000000100"), 621, notify)
    with pytest.raises(ValueError, match="both STOPs"):
        bed.respond("before", "-", b"", 621, notify)
    assert (
        bed.intended(
            "fault:link_loss",
            "BedNotConnectedError",
            "The bed is not connected. Check that it is powered on and in range, then try again.",
            declared=True,
        )
        is None
    )


async def test_replay_rejects_stale_timer_index() -> None:
    data = wire_store.load(family="banville")
    sid = "banville:p2_4"
    assert not await wire_snapshot.replay(data, [sid], require_full=True)
    case = data["scenarios"][sid]
    reports = case["info"]["device"]
    before_off = case["commands"]["massage:timer_off"]["at_ms"] + 7
    latest = next(row for row in reports if row[0] == before_off)
    earlier = next(row for row in reports if row[4] == "2a00000281ff0349580223b004")
    latest[4] = earlier[4]
    failures = await wire_snapshot.replay(data, [sid], require_full=True)
    assert failures[sid].startswith("command massage:timer_off write")
