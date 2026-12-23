"""Smart Sleep P1 and P2 command, notification and local-time contracts."""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.smart_sleep import Receiver, build

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_NOTIFY = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_NAME = "00002a00-0000-1000-8000-00805f9b34fb"
_FIRMWARE = "00002a26-0000-1000-8000-00805f9b34fb"
_PROTOCOL = "00002a27-0000-1000-8000-00805f9b34fb"
_P2 = "smart_sleep:p2"
_V = {
    int(row["id"][1:]): bytes.fromhex(row["expected_bytes"]).hex()
    for row in json.loads((Path(__file__).parent / "fixtures/smart_sleep_vectors.json").read_text())
}


def test_format_model_and_gatt_must_all_match() -> None:
    scenario, layout = wire_inputs.case(_P2)
    route = Route("smart_sleep", "p2", "unrelated", layout, scenario.entry_data)
    assert build(route) is not None
    assert build(Route("smart_sleep", "p2", _P2, layout, {"product_type": "8"})) is None
    assert build(Route("smart_sleep", "p1", _P2, layout, {"product_type": "80"})) is not None
    props = layout["properties"]
    props[_WRITE] = ["write-without-response"]
    assert build(route) is None
    props["*"] = ["write", "indicate"]
    props[_WRITE] = []
    assert build(route) is None
    del props[_WRITE], props[_NOTIFY]
    assert build(route) is not None
    props[_NOTIFY] = []
    assert build(route) is None
    del layout["properties"]
    assert build(route) is not None
    layout["services"]["other"] = layout["services"].pop(_SERVICE)
    assert build(route) is None


@pytest.mark.parametrize("p2", [False, True])
def test_session_order_and_distinct_required_releases(p2: bool) -> None:
    bed, notify = Receiver(80, p2, set()), Mock()

    def write(frame: str) -> None:
        bed.respond("write", _WRITE, bytes.fromhex(frame), 0, notify)

    up, release, stop = (_V[67], _V[57], _V[36]) if p2 else (_V[35], _V[5], _V[5])
    with pytest.raises(ValueError, match="subscription"):
        write(up)
    with pytest.raises(ValueError, match="service"):
        bed.respond_gatt("subscribe", "other", _NOTIFY, b"", 0, notify)
    bed.respond("subscribe", _NOTIFY, b"", 0, notify)
    if p2:
        with pytest.raises(ValueError, match="initializer"):
            write(up)
        write(_V[1])
    for bad in (_V[1], _V[21], _V[38 if p2 else 6], up[:-2], _V[35 if p2 else 67]):
        with pytest.raises(ValueError):
            write(bad)
    write(up)
    for bad in (_V[36] if p2 else _V[57], _V[68]):
        with pytest.raises(ValueError, match="while held"):
            write(bad)
    with pytest.raises(ValueError, match="Missing"):
        bed.respond("before", "-", b"", 0, notify)
    write(release)
    write(_V[41 if p2 else 3])
    with pytest.raises(ValueError, match="while held"):
        write(_V[57])
    write(stop)
    bed.respond("before", "-", b"", 0, notify)
    with pytest.raises(ValueError, match="missing STOP"):
        write(_V[38 if p2 else 6])
    assert not bed.intended("memory_program_1", "ValueError", "different", declared=False)
    assert not bed.intended(
        "preset_tv", "ValueError", "This model does not offer that preset", declared=False
    )


def _feedback(run: wire_contract.Timeline, model: int) -> dict:
    """Check the triggering operation, active subscription and publication ordinal together."""
    reports = defaultdict(list)
    subscription = 0
    for n, (at, trigger, kind, uuid, payload, *rest) in enumerate(run.device, 1):
        # Child mode is local and can change in the same tick as a report.
        state = {
            key.removeprefix("smart_sleep_"): value
            for t, i, _, key, value in run.published
            if (t, i) == (at, n) and key != "smart_sleep_child_mode"
        }
        if kind == "disconnect":
            assert state["alarm_on"] is state["massage_on"] is state["privacy"] is None
            subscription += 1
            continue
        op = run.operations[trigger - 1]
        if kind == "value":
            assert (op.kind, op.characteristic, at) == ("read", uuid, op.at_ms)
            assert (
                bytes.fromhex(payload)
                == {
                    _NAME: b"SLEEP",
                    _FIRMWARE: b"1.1" if model == 67 else b"1.0",
                    _PROTOCOL: b"SLEEPVOICE",
                }[uuid]
            )
            continue
        assert (kind, uuid, rest) == ("notify", _NOTIFY, [subscription])
        if op.kind == "notify":
            assert op.characteristic == _NOTIFY and at == op.at_ms
            assert payload == "2a0000048106020100000064"
        else:
            assert at == op.at_ms + 7
            assert payload.startswith(
                {
                    _V[68]: "a50b",
                    _V[2]: "a50c",
                    _V[21]: "a70102",
                    _V[42]: "2a000002810703",
                    _V[39]: "2a000003810701",
                    _V[37]: "2a00000481060200",
                    _V[38]: "2a00000481060201",
                }[op.payload.hex()]
            )
        assert state
        reports[op.command].append((payload, state))
    return reports


@pytest.fixture(
    scope="module",
    params=[
        "smart_sleep",
        *(f"smart_sleep:p1_{model}" for model in (2, 3, 4, 5, 6, 7, 8, 11, 67, 80)),
        _P2,
    ],
)
def scenario(request):
    snapshot = wire_store.load(family="smart_sleep")
    case = snapshot["scenarios"][request.param]
    wire_store.require_full(case)
    setup = case["info"]["setup"]
    model = int(setup["entry_data"]["product_type"])
    p2 = setup["protocol_variant"] == "p2"
    assert request.param == (_P2 if p2 else f"smart_sleep:p1_{model}" if model else "smart_sleep")
    assert not p2 or model == 80
    return snapshot["chars"], case, p2, model


@pytest.fixture(scope="module", params=[0, 1])
def capture(scenario, request):
    chars, case, p2, model = scenario
    instant, info = request.param, case["info"]
    overlay = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], overlay.get("commands", {})))
    run = wire_contract.timeline(case, chars, instant, write_ms=7)
    assert info["time_controls"] == ["clock", "alarm"] and not info.get("gaps")
    assert all(kind == "state" for _, _, kind, _, _ in run.published)
    expected = set() if p2 else {"memory_program_1", "memory_program_2"}
    if model == 8:
        expected.update(("preset_zero_g", "preset_lounge", "preset_tv", "preset_anti_snore"))
    if p2 or model == 0:
        expected.update(("child:move", "fault:link_loss"))
    assert {key for key, row in rows.items() if row.get("intended")} == expected
    assert not overlay.get("interrupted_writes", info.get("interrupted_writes"))
    writes = defaultdict(list)
    for op in run.operations:
        if op.kind in ("notify", "read"):
            continue
        assert op.kind is True and op.characteristic == _WRITE
        writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
    return p2, model, instant, rows, run, writes, _feedback(run, model)


def test_session_motion_release_and_renewal(capture) -> None:
    p2, model, _, rows, run, writes, reports = capture
    identity = [("read", _NAME), ("read", _FIRMWARE), ("read", _PROTOCOL), ("notify", _NOTIFY)]
    assert [(op.kind, op.characteristic) for op in run.operations if isinstance(op.kind, str)] == (
        identity * (2 if p2 or model == 0 else 1)
    )
    assert writes["connect"] == (
        [(0, _V[1]), (7, _V[68]), (314, _V[68]), (321, _V[42]), (328, _V[39])]
        if p2
        else [(0, _V[68]), (307, _V[68]), (614, _V[2])]
    )
    release, stop = (_V[57], _V[36]) if p2 else (_V[5], _V[5])
    for axis, name in enumerate(("back", "legs", "head", "lumbar", "hips")):
        for direction, gesture in enumerate(("open", "close")):
            # V069–V088 are independent per-axis formulas, interleaved P1/P2.
            frame = _V[69 + 4 * axis + 2 * direction + p2]
            assert writes[f"cover:{name}_{gesture}"] == [(100 * i, frame) for i in range(10)] + [
                (907 if p2 else 1007, release)
            ]
    up = _V[67 if p2 else 35]
    # In the longer P1 plans the refresh at expiry starts before cancellation
    # and completes its seven-ms write before the delayed release.
    last_refresh = not p2 and model != 8
    for end, count, deadline in (("expire", 21 if last_refresh else 20, 2000), ("stop", 14, 1375)):
        key = f"lease:{end}"
        row = rows[key]
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert (row["before_release"], row["ended_ms"]) == (count, deadline)
        offset = max(deadline, (count - 1) * 100 + 7) + (0 if p2 else 100)
        expected = [(i * 100, up) for i in range(count)] + [(offset, release)]
        if end == "stop":
            expected.append((offset + (7 if p2 else 107), stop))
        assert writes[key] == expected
    if p2 or model == 0:
        assert not writes["child:enable"] and not writes["child:disable"]
        assert not writes["child:move"] and rows["child:move"]["error"] == "ValueError"
        assert writes["child:stop"] == [(0 if p2 else 100, stop)]
        assert writes["fault:link_loss"] == [(0, up), (100, up)]
        start = rows["fault:link_loss"]["at_ms"]
        assert [
            value
            for t, _, _, key, value in run.published
            if key == "smart_sleep_child_mode" and rows["child:enable"]["at_ms"] <= t <= start
        ] == ["on", "off"]
        assert [e for e in run.device if e[2] == "disconnect"] == [
            [start + 150, "before:fault:link_loss", "disconnect", "-", "", "link_loss"]
        ]
        reconnect = "reconnect:fault:link_loss"
        assert rows[reconnect]["at_ms"] == start + (200 if p2 else 300)
        assert rows[reconnect]["handles"][:2] == [[258, _WRITE], [259, _NOTIFY]]
        assert writes[reconnect] == writes["connect"]
        assert reports[reconnect][-1] == reports["alarm:once"][0]
        assert writes["after_reconnect:back"] == writes["cover:back_close"]


def test_model_presets_and_report_driven_light(capture) -> None:
    p2, model, _, _, _, writes, reports = capture
    for name, p1_id, p2_id in (
        ("memory_recall_1", 20, 48),
        ("memory_recall_2", 19, 46),
        ("preset_flat", 18, 44),
        ("preset_zero_g", 23, 52),
        ("preset_lounge", 25, 56),
        ("preset_tv", 24, 54),
        ("preset_anti_snore", 22, 50),
    ):
        if p2:
            assert writes[name] == [(0, _V[36]), (7, _V[p2_id])]
        elif model == 8 and p1_id >= 22:
            assert not writes[name]
        else:
            assert writes[name] == [(100 * i, _V[p1_id]) for i in range(10)] + [(1007, _V[5])]
    if p2:
        assert writes["hold_preset_memory_1"] == [(1000, _V[36]), (1007, _V[48])]
        assert writes["hold:save_memory_1"] == [(5500, _V[47]), (5607, _V[36]), (5614, _V[48])]
        for name, on in (
            ("lights_toggle", False),
            ("lights_on", True),
            ("lights_off", False),
            ("light:toggle_again", True),
        ):
            assert writes[name] == [(0, _V[36]), (7, _V[38 if on else 37])]
            assert reports[name][0][1] == {
                "under_bed_lights_on": on,
                "light_brightness": 100 if on else 0,
            }
    else:
        assert not writes["memory_program_1"] and not writes["memory_program_2"]
        assert (
            writes["lights_toggle"] == [(100, _V[5]), (107, _V[6])] and not reports["lights_toggle"]
        )
        if model == 8:
            key = "button:smart_sleep_ai_zero"
            assert writes[key] == [(0, _V[21]), (300, _V[21]), (407, _V[5])]
            assert reports[key] == [("a70102002a", {"ai_status": 0, "ai_score": 42})]
            # Only duplicates due before release survive the one-second hold.
            ticks = [107 * i for i in range(10)]
            duplicates = [t + 307 for t in ticks if t + 307 < 1000]
            assert writes["hold_preset_ai_zero"] == [
                (t, _V[21]) for t in sorted(ticks + duplicates)
            ] + [(1100, _V[5])]


def test_settings_and_massage_project_the_reported_timer(capture) -> None:
    p2, model, _, _, _, writes, reports = capture
    for option, vector in (("off", 116), ("1", 117), ("3", 118), ("6", 119), ("demo", 11)):
        key = f"select:smart_sleep_antisnore={option}"
        assert writes[key] == [(0, _V[vector]), (307, _V[68])]
        assert reports[key][0][1]["antisnore"] == ("6" if option == "demo" else option)
    for level in range(1, 4):
        key = f"select:smart_sleep_sensitivity={level}"
        assert writes[key] == [(0, _V[119 + level])] and not reports[key]
    for option, vector, suffix in (
        ("on", 12, "0002" if model == 67 else "0100"),
        ("off", 13, "0000"),
    ):
        key = f"switch:smart_sleep_privacy={option}"
        assert writes[key] == [(0, _V[vector]), (307, _V[68])]
        payload, state = reports[key][0]
        assert payload.endswith(suffix) and (state["privacy"], state["sensitivity"]) == (
            option,
            "3",
        )
    for option, p1_id, p2_id in (("on", 3, 41), ("off", 4, 43)):
        key = f"switch:smart_sleep_massage={option}"
        assert writes[key] == (
            [(0, _V[p2_id]), (7, _V[36]), (14, _V[42])]
            if p2
            else [(0, _V[p1_id]), (107, _V[5]), (414, _V[68])]
        )
        assert reports[key][0][1]["massage_on"] is (option == "on")
    assert writes["massage_toggle"] == writes["switch:smart_sleep_massage=off"]
    payload, state = reports["massage_toggle"][0]
    assert ("13000026" if p2 else "0000020304") in payload
    assert not state["massage_on"] and state["timer"] is None
    assert state["wave"] == state["head_strength"] == state["foot_strength"] == "0"
    if p2:
        assert writes["massage_mode_step"] == [(0, _V[101]), (7, _V[36]), (14, _V[42])]
        for key, vector in (("hold_massage_wave", 101), ("hold_massage_timer", 98)):
            assert writes[key] == [(i * 307, _V[vector]) for i in range(4)] + [
                (1228, _V[36]),
                (1235, _V[42]),
            ]
        for setting, base, count in (
            ("wave", 0x42, 4),
            ("head_strength", 0x50, 4),
            ("foot_strength", 0x54, 4),
            ("timer", 0x49, 3),
        ):
            for i in range(count):
                key = f"select:smart_sleep_{setting}={i + 1}"
                assert writes[key] == [
                    (0, f"aa0000020101{base + i:02x}"),
                    (7, _V[36]),
                    (14, _V[42]),
                ]
                assert reports[key][0][1][setting] == str(i + 1)
    else:
        assert writes["hold_massage_wave"] == [(i * 307, _V[14]) for i in range(4)] + [
            (1328, _V[5]),
            (1635, _V[68]),
        ]
        assert reports["hold_massage_timer"][0][1]["timer"] == "1"


def test_local_clock_enabled_alarm_and_readback(capture) -> None:
    p2, model, instant, _, _, writes, reports = capture
    if p2:
        assert writes["sync_clock"] == [
            (0, ("aa00000301071a010205030417", "aa00000301071a07100402140e")[instant])
        ]
        for label, vector, action in (
            ("app_zero_g", 105, 9),
            ("app_flat", 106, 1),
            ("app_memory_1", 107, 2),
            ("app_memory_2", 108, 3),
            ("app_vibration", 109, 4),
            ("tv", 112, 3),
            ("flat", 113, 9),
        ):
            key = f"alarm:{label}"
            assert writes[key] == [(0, _V[vector]), (7, _V[39])]
            assert reports[key][0][1]["alarm_action"] == action
        # Past in UTC on Friday, so Saturday. Still ahead on Thursday in Kathmandu.
        week = ("40", "10")[instant]
        assert writes["alarm:once"] == [(0, f"aa000003020701{week}0601022d00"), (7, _V[39])]
        assert reports["alarm:once"] == [
            (
                f"2a000003810701{week}0601022d00",
                {
                    "alarm_on": True,
                    "alarm_week": int(week, 16),
                    "alarm_action": 6,
                    "alarm_time": "02:45:00",
                },
            )
        ]
        assert writes["alarm:off"] == [(0, _V[40]), (7, _V[39])]
        assert reports["alarm:off"] == [("2a000003810701000000000000", {"alarm_on": False})]
    else:
        clock = ("07047e000204030422", "07047e061003021419")
        saved = ("07047e000204030516", "07047e06100302150d")
        if model == 8:
            clock = ("07047e00020403041f", "07047e061003021416")
            saved = ("07047e00020403050f", "07047e061003021506")
        assert writes["sync_clock"] == [(0, clock[instant])]
        flex = model == 67
        key = "alarm:flexible" if flex else "alarm:once"
        # Later today: Friday, then Thursday.
        today = (0x20, 0x10)[instant]
        alarm = _V[110] if flex else f"0705{today:02x}08173b00010100"
        assert writes[key] == [(0, alarm), (307, saved[instant]), (614, _V[2])]
        assert reports[key][0][1] == {
            "alarm_on": True,
            "alarm_week": 0,
            "alarm_action": 5 if flex else 8,
            "alarm_time": "06:30:00" if flex else "23:59:00",
            "flexible_wake": flex,
        }
        assert writes["alarm:off"] == [(0, _V[115 if flex else 114]), (307, _V[2])]
        assert reports["alarm:off"][0][1]["alarm_on"] is False


def test_replay_rejects_stale_massage_state_before_wave_step() -> None:
    snapshot = wire_store.load(family="smart_sleep")
    case = snapshot["scenarios"][_P2]
    run = wire_contract.timeline(case, snapshot["chars"], 0)
    replies = {
        run.operations[e[1] - 1].command: e
        for e in case["info"]["device"]
        if e[4].startswith("2a000002810703")
    }
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [_P2], require_full=True)) == {}
        replies["massage_toggle"][4] = replies["connect"][4]
        failure = runner.run(wire_snapshot.replay(snapshot, [_P2], require_full=True))
        assert "massage_mode_step write 0" in failure[_P2]
