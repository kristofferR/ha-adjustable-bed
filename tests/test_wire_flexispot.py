"""Independent Flexispot V0–V3 and GhostBed P1 transport and state checks."""

import json
from collections import defaultdict
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import wire_contract, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.flexispot import Loctek, build

_SERVICE = "0000fff0-0000-1000-8000-00805f9b34fb"
_TX = "0000fff2-0000-1000-8000-00805f9b34fb"
_RX = "0000fff1-0000-1000-8000-00805f9b34fb"
_V0, _V1, _V2, _V3 = "flexispot", "flexispot:eb703", "flexispot:eb704", "flexispot:eb803"
_AXES = {
    _V0: {"back": 1, "feet": 2},
    _V1: {"back": 1, "feet": 2, "lumbar": 4},
    _V2: {"back": 1, "feet": 2, "head": 3, "lumbar": 4},
    _V3: {"left_back": 1, "feet": 2, "right_back": 3},
    "ghostbed": {"back": 1, "feet": 2},
}
_LOCAL = (datetime(2026, 1, 2, 3, 4, 5), datetime(2026, 7, 16, 2, 19, 56))


def _vectors(app: str) -> dict[str, str]:
    path = Path(__file__).parent / "fixtures" / f"{app}_vectors.json"
    return {v["id"]: v["expected_bytes"] for v in json.loads(path.read_text())}


_FLEX = _vectors("flexispot")
_GHOST = _vectors("ghostbed")


def test_roles_layouts_and_release() -> None:
    layout = {"services": {_SERVICE: [_TX, _RX]}}
    route = Route("flexispot", None, "", layout, {"product_type": "eb703"})
    assert build(replace(route, variant="other")) is None
    assert build(replace(route, entry_data={"product_type": "ghostbed"})) is None
    assert build(replace(route, layout={"services": {"other": [_TX, _RX]}})) is None
    for props in ({"*": []}, {_TX: [], "*": ["write", "notify"]}, {_RX: ["read"]}):
        assert build(replace(route, layout={**layout, "properties": props})) is None
    props = {_TX: ["write-without-response"], _RX: ["notify"]}
    recipe = build(replace(route, layout={**layout, "properties": props}))
    assert recipe and isinstance(recipe.bed, Loctek)
    bed, notify = recipe.bed, Mock()
    bed.respond("subscribe", _RX, b"", 0, notify)

    def write(name: str) -> None:
        bed.respond("write", _TX, bytes.fromhex(_FLEX[name]), 0, notify)

    for name in (
        "motor-3-up",
        "light-1",
        "save-1",
        "save-5",
        "massage-time-60",
        "snore-3-9-9",
        "alarm-1-all-days",
    ):
        with pytest.raises(ValueError):
            write(name)
    bad = bytearray.fromhex(_FLEX["motor-1-up"])
    bad[3] = 2
    with pytest.raises(ValueError, match="CRC"):
        bed.respond("write", _TX, bytes(bad), 0, notify)
    write("motor-4-down")
    for key in ("motor-1-up", "motor-1-stop", "flat-restore-2"):
        with pytest.raises(ValueError, match="active motor"):
            write(key)
    with pytest.raises(ValueError, match="before release"):
        bed.respond("before", "-", b"", 0, notify)
    write("motor-4-stop")
    notify.assert_not_called()
    bed.respond("before", "-", b"", 0, notify)
    notify.assert_called_once_with(_RX, bytes.fromhex("9b002701651e02061eff01072d8002239500009d"))
    assert bed.intended("lumbar_up", "unsupported", "", declared=False)
    assert not bed.intended("lumbar_up", "unsupported", "", declared=True)
    assert not bed.intended("lumbar_up", "unsupported", "new", declared=False)
    assert not bed.intended("lights_on", "ServiceValidationError", "new", declared=False)


def test_alarm_selector_is_outside_crc() -> None:
    bed, notify = Loctek("ghostbed"), Mock()
    bed.respond("subscribe", _RX, b"", 0, notify)
    for name in ("alarm-12", "alarm-34"):
        packet = bytes.fromhex(_GHOST[name])
        with pytest.raises(ValueError, match="alarm bank"):
            bed.respond("write", _TX, packet[:1] + b"\x03" + packet[2:], 0, notify)
        bed.respond("write", _TX, packet, 0, notify)
    notify.assert_not_called()
    bed.respond("before", "-", b"", 0, notify)
    assert [(c.args[1][3], c.args[1][7:15].hex()) for c in notify.call_args_list] == [
        (1, "071eff0108000002"),
        (0x81, "090fc00100000000"),
    ]
    # The equal-CRC Flexispot vectors edit different slots. The starting
    # report already has daily Basic in slot 1, but not daily Pro in slot 2.
    split = Loctek("eb803")
    split.respond("subscribe", _RX, b"", 0, notify)
    with pytest.raises(ValueError, match="unselected"):
        split.respond("write", _TX, bytes.fromhex(_FLEX["alarm-1-all-days"]), 0, notify)
    split.respond("write", _TX, bytes.fromhex(_FLEX["alarm-2-all-days"]), 0, notify)


def _capture(
    sid: str, instant: int
) -> tuple[
    wire_store.Snapshot, dict[str, dict], wire_contract.Timeline, dict[str, list[tuple[int, str]]]
]:
    snapshot = wire_store.load(family="flexispot")
    case = snapshot["scenarios"][sid]
    info = case["info"]
    delta = info["second"]["commands"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], delta))
    trace = wire_contract.timeline(case, snapshot["chars"], instant)
    writes: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for op in trace.operations:
        if op.kind != "notify":
            writes[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
    return info, rows, trace, writes


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", _AXES)
def test_direction_timing_and_reports(sid: str, instant: int) -> None:
    info, rows, trace, writes = _capture(sid, instant)
    ghost = sid == "ghostbed"
    assert info["setup"]["gatt"]["services"] == [[_SERVICE, [_TX, _RX]]]
    assert info["receiver"] == "model" and not info.get("position_pairs")
    assert info["time_controls"] == (
        ["clock", "alarm"] if ghost else ["alarm"] if sid == _V3 else []
    )
    assert not info.get("gaps") and not info.get("interrupted_writes")
    clocks = []
    subscriptions = []
    for op in trace.operations:
        delay = op.at_ms - rows[op.command]["at_ms"]
        if op.kind == "notify":
            assert op.characteristic == _RX and delay == 0
            subscriptions.append(op.command)
            continue
        assert op.characteristic == _TX and op.kind is True
        if op.payload[2:4] == b"\x34\x03":
            assert ghost and delay == 0
            at = _LOCAL[instant] + timedelta(milliseconds=op.at_ms)
            assert op.payload[4:8] == bytes((at.hour, at.minute, at.second, at.isoweekday()))
            clocks.append(op.command)
    assert subscriptions == ["connect", "reconnect:fault:link_loss"]
    assert clocks == (["connect", "sync_clock", "reconnect:fault:link_loss"] if ghost else [])
    assert len(writes["connect"]) == len(writes["reconnect:fault:link_loss"]) == int(ghost)
    assert rows["reconnect:fault:link_loss"]["handles"] == [[258, _TX], [259, _RX]]

    def motor(key: int, action: str) -> str:
        if ghost:
            return _GHOST[
                ("head" if key == 1 else "foot") + "-" + ("release" if action == "stop" else action)
            ]
        return _FLEX[f"motor-{key}-{action}"]

    stops = [(i * 7, motor(n, "stop")) for i, n in enumerate(_AXES[sid].values())]
    assert writes["stop_all"] == stops
    for axis, key in _AXES[sid].items():
        for direction in ("up", "down"):
            frame = motor(key, direction)
            expected = [(i * 200, frame) for i in range(6)] + [(1107, motor(key, "stop"))]
            assert writes[f"hold_{axis}_{direction}"] == expected
            cover = "back" if axis == "left_back" else axis
            assert writes[f"cover:{cover}_{'open' if direction == 'up' else 'close'}"] == expected
    # A final refresh can coincide with the expiry tick. Settle it before the release delay.
    axis = 3 if sid == _V3 else 1
    count = 10 if sid in (_V2, _V3) else 11
    for ending, ms, pulses in (("expire", 2000, count), ("stop", 1375, 7)):
        row = rows[f"lease:{ending}"]
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert (row["ended_ms"], row["before_release"]) == (ms, pulses)
        release = ms + 100 + (7 if pulses == 11 else 0)
        expected = [(i * 200, motor(axis, "up")) for i in range(pulses)] + [
            (release, motor(axis, "stop"))
        ]
        if ending == "stop":
            expected.extend((release + 7 + t, frame) for t, frame in stops)
        assert writes[f"lease:{ending}"] == expected
    fault = rows["fault:link_loss"]
    assert writes["fault:link_loss"] == [(0, motor(1, "up"))]
    assert fault["elapsed_ms"] == 300 and fault["error"] == "BedNotConnectedError"
    count = 6 if sid == _V0 else 5
    assert writes["after_reconnect:feet_down"] == [
        (i * 200, motor(2, "down")) for i in range(count)
    ] + [(1107 if count == 6 else 1100, motor(2, "stop"))]


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", _AXES)
def test_reports_and_available_actions(sid: str, instant: int) -> None:
    _, rows, trace, writes = _capture(sid, instant)
    ghost = sid == "ghostbed"
    fault = rows["fault:link_loss"]
    subscriptions = {"connect", "reconnect:fault:link_loss"}
    counts: dict[str, int] = defaultdict(int)
    for idx, (t, trigger, kind, target, payload, *details) in enumerate(trace.device, 1):
        if kind == "disconnect":
            assert (
                trigger == "before:fault:link_loss"
                and t == fault["at_ms"] + 150
                and details == ["link_loss"]
            )
            assert [t, idx, "state", "under_bed_lights_on", None] in trace.published
            continue
        assert kind == "notify" and target == _RX
        if isinstance(trigger, int):
            op = trace.operations[trigger - 1]
            assert op.command in ("lights_on", "lights_off") and t == op.at_ms + 7
            assert payload[4:8] == ("0401" if op.command == "lights_on" else "0402")
            if ghost and op.command == "lights_off":
                assert [t, idx, "diagnostic", "raw_status", payload] in trace.published
            if not ghost:
                assert [
                    t,
                    idx,
                    "state",
                    "under_bed_lights_on",
                    op.command == "lights_on",
                ] in trace.published
            continue
        name = trigger.removeprefix("before:")
        assert t == rows[name]["at_ms"]
        new_session = name == "after_reconnect:feet_down"
        assert details == [int(new_session)]
        raw = bytes.fromhex(payload)
        assert raw[2] == (0x26 if new_session else 0x27)
        assert raw[3] >> 4 == counts[name] * 8
        counts[name] += 1
    assert counts == {k: 2 if ghost else 1 for k in rows if k not in subscriptions}
    assert [trace.device[0][0], 1, "state", "massage_timer", 30 if ghost else 31] in trace.published
    if not ghost:
        assert trace.device[0][4] == "9b002701651e02061eff01072d8002239500009d"
    rejected = {key for key, row in rows.items() if row.get("intended")}
    probes = {key for key, row in rows.items() if row["status"] == "unsupported" and row["inputs"]}
    assert len(probes) == 23
    errors = {"fault:link_loss"}
    if sid in (_V1, _V2, _V3):
        errors.update(("memory_recall_1", "memory_program_1"))
    if sid == _V1:
        errors.update(("lights_on", "lights_off"))
    if sid == _V3 or ghost:
        errors.add("alarm:overlap")
    assert rejected == probes | errors

    if sid in (_V0, "ghostbed"):
        for slot, key in enumerate((1, 3, 2), 1):
            assert writes[f"memory_recall_{slot}"] == [
                (0, _GHOST[f"m{slot}"] if ghost else _FLEX[f"recall-{key}"])
            ]
    elif sid == _V3:
        assert writes["button:right_flat"] == [(0, _FLEX["flat-restore-130"])]
        assert writes["button:save_right_memory"] == [(0, _FLEX["save-131"])]
        assert writes["button:right_zero_g"] == [(0, _FLEX["recall-133"])]
    else:
        assert writes["button:_tv"] == [(0, _FLEX["recall-2"])]
    assert writes["button:restore"] == [
        (0, _GHOST["restore"] if ghost else _FLEX["flat-restore-10"])
    ]
    assert writes["massage_timer_30"] == [
        (0, _GHOST["timer-30"] if ghost else _FLEX["massage-time-30"])
    ]
    assert ("massage_timer_60" in rows) == (sid == _V3 or ghost)


@pytest.mark.parametrize("instant", [0, 1])
@pytest.mark.parametrize("sid", [_V3, "ghostbed"])
def test_banked_alarms_and_relative_controls(sid: str, instant: int) -> None:
    _, rows, trace, writes = _capture(sid, instant)
    initial = {"upper": 5 if sid == "ghostbed" else 6, "feet": 5}
    if sid == _V3:
        initial["right"] = 2
    for zone, level in initial.items():
        for target, count in ((0, level), (6, 6)):
            name = f"number:{zone}_massage={target}"
            if zone == "feet":
                opcode = "11" if target else "0d"
            else:
                opcode = "0c" if target else "12"
            key = "80" if zone == "right" else "00"
            assert [(t, frame[4:8]) for t, frame in writes[name]] == [
                (i * 200, opcode + key) for i in range(1, count + 1)
            ]
            index = next(i for i, e in enumerate(trace.device, 1) if e[1] == "before:" + name)
            assert [
                rows[name]["at_ms"],
                index,
                "state",
                f"flexispot_{zone}_massage",
                0 if target else level,
            ] in trace.published
    overlap = rows["alarm:overlap"]
    assert overlap["error"] == "ServiceValidationError" and not writes["alarm:overlap"]
    t, n = trace.device[-1][0], len(trace.device)
    assert [t, n, "state", "flexispot_massage_mode", "wave"] in trace.published
    assert [t, n, "state", "flexispot_upper_massage", 6] in trace.published
    assert [t, n, "state", "massage_timer", 60 if sid == "ghostbed" else None] in trace.published
    if sid == _V3:
        # The right side keeps its high angle; the app would replace it with the sensitivity.
        assert writes["select:left_angle=8"][0][1][4:10] == "350338"
        assert writes["select:right_angle=15"] == [(0, _FLEX["snore-3-9-9"])]
        for side, mask in (("left", 1), ("right", 2)):
            assert writes[f"switch:{side}_snore=on"] == [(0, _FLEX[f"snore-{mask}-9-9"])]
        assert writes["alarm:second"] == [(0, _FLEX["alarm-2-all-days"])]
        assert writes["alarm:first"] == [(0, _FLEX["alarm-1-all-days"])]
        assert writes["alarm:disable_first"] == [(0, _FLEX["alarm-1-off"])]
        assert writes["alarm:disable_last"] == [(0, _FLEX["alarm-2-off"])]
        assert trace.device[-1][4][14:30] == "173b400200002001"
        assert trace.published[-1][-1]["alarms"] == [
            {"hour": 23, "minute": 59, "flags": 64, "pattern": 2},
            {"hour": 0, "minute": 0, "flags": 32, "pattern": 1},
        ]
    else:
        assert writes["select:snore_angle=8"][0][1][4:10] == "350117"
        assert writes["switch:snore_home=off"][0][1][4:10] == "350077"
        assert writes["alarm:third"] == [(0, _GHOST["alarm-34"])]
        assert writes["alarm:second"][0][1][2:24] == "023401071eff0108010102"
        assert writes["alarm:disable_first"][0][1][2:24] == "013401071e7f0108010102"
        assert writes["alarm:compact"] == [
            (0, "9b013401071e7f01090fc001000000000077db9d"),
            (207, "9b0434340a00c10200000000000000000000639d"),
        ]
        assert [e[4][14:30] for e in trace.device[-2:]] == ["071e7f01090fc001", "0a00c10200000000"]
        assert [
            t,
            n,
            "state",
            "ghostbed_alarms",
            "1: 07:30 · Off · Mon, Tue, Wed, Thu, Fri, Sat, Sun · Basic; 2: 09:15 · On · Sun · Basic; 3: 10:00 · On · Mon, Sun · Pro; 4: Not set",
        ] in trace.published


async def test_replay_rejects_a_valid_stale_second_bank() -> None:
    snapshot = wire_store.load(family="flexispot")
    assert await wire_snapshot.replay(snapshot, ["ghostbed"], require_full=True) == {}
    events = snapshot["scenarios"]["ghostbed"]["info"]["device"]
    earlier = next(e for e in events if e[1] == "before:alarm:compact" and e[4][6:8] == "82")
    assert earlier[4][14:30] == "090fc0010a00c102"
    events[-1][4] = earlier[4]
    failure = await wire_snapshot.replay(snapshot, ["ghostbed"], require_full=True)
    assert "published at" in failure["ghostbed"]
