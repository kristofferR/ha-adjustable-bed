"""Comfort Plus3's picture and exact-code routes on its single selected BLE link."""

import asyncio
import json
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.comfort_enhancement3 import build

_FAMILY = "comfort_enhancement3"
_MANUAL = f"{_FAMILY}:manual_code"
_REMOTES = {_FAMILY: 0, **{f"{_FAMILY}:apex_{i}": i for i in range(15)}, _MANUAL: 12}
_SERVICE = "62741523-52f9-8864-b1ab-3b3a8d65950b"
_TX = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_RX = "62741625-52f9-8864-b1ab-3b3a8d65950b"
_CHANGED = "00002a05-0000-1000-8000-00805f9b34fb"
_MODEL = "00002a24-0000-1000-8000-00805f9b34fb"
_FIRMWARE = "00002a26-0000-1000-8000-00805f9b34fb"
_RECONNECT = "reconnect:fault:link_loss"
_VECTORS = Path(__file__).parent / "fixtures/comfort_enhancement3"
_FRAMES = {
    v["id"]: v["expected_bytes"] for v in json.loads((_VECTORS / "controls.json").read_text())
}
_GROUPS = {
    2: {"m3_m4": "m3m4"},
    4: {"lumbar": "m3"},
    5: {"m3_m4": "m3m4"},
    6: {"m3_m4": "m3m4"},
    7: {"head_foot": "m1m2"},
    8: {"head_foot": "m1m2"},
    9: {"midbody": "m3m4"},
    10: {"m3_m4": "m3m4", "tflat": "m4"},
    11: {"midbody": "m3m4"},
    12: {"head_tilt": "m3m4"},
    13: {"midbody": "m3", "tflat": "m4"},
    14: {"midbody": "m3", "head_tilt": "m4"},
}
_TV = {3, 7, 8, 9, 10, 13, 14}
_LIVE_MASSAGE = {3, 4, 5, 6, 8, 9, 10, 13, 14}
_LOCAL = (
    datetime.fromisoformat("2026-01-02T03:04:05+00:00"),
    datetime.fromisoformat("2026-07-16T02:19:56+05:45"),
)

type Writes = dict[str, list[tuple[int, str]]]


def _burst(action: str, count: int = 1, at: int = 0) -> list[tuple[int, str]]:
    return [(at + i * 100, _FRAMES[action]) for i in range(count)]


def _tap(action: str) -> list[tuple[int, str]]:
    return _burst(action) + _burst("stopCommand", 2, 207)


@pytest.fixture(scope="module")
def snapshot() -> dict:
    return wire_store.load(family=_FAMILY)


@pytest.mark.parametrize("instant", (0, 1))
def test_frozen_literals(snapshot: dict, instant: int) -> None:
    assert snapshot["scenarios"].keys() == _REMOTES.keys()
    sent = set()
    for case in snapshot["scenarios"].values():
        stream = wire_contract.timeline(case, snapshot["chars"], instant)
        info = case["info"]
        delta = info["second"] if instant else {}
        dropped = delta.get("interrupted_writes", info.get("interrupted_writes", []))
        interrupted = {ordinal for ordinal, _ in dropped}
        sent.update(
            op.payload.hex()
            for i, op in enumerate(stream.operations, 1)
            if op.kind is True and i not in interrupted
        )
    assert set(_FRAMES.values()) <= sent
    # Other schedule vectors exercise the field formatter in isolation.
    matched = {
        v["id"]
        for v in json.loads((_VECTORS / "schedule.json").read_text())
        if v["expected_bytes"] in sent
    }
    expected = {"fixed-stop-equivalent", "schedule-wave-slot3", "schedule-delete-slot2"}
    if not instant:
        expected.add("schedule-stop-slot1-delay60s")
    assert matched == expected


@pytest.mark.parametrize(("sid", "index"), _REMOTES.items())
@pytest.mark.parametrize("instant", (0, 1))
def test_selected_remote(snapshot: dict, sid: str, index: int, instant: int) -> None:
    case = snapshot["scenarios"][sid]
    info = case["info"]
    delta = info["second"] if instant else {}
    rows = dict(wire_contract.ordered(case["commands"], delta.get("commands", {})))
    stream = wire_contract.timeline(case, snapshot["chars"], instant)
    assert info["receiver"] == "model" and info["time_controls"] == ["alarm"]
    assert info["setup"]["gatt"]["services"][0] == [_SERVICE, [_TX, _RX]]
    writes: Writes = defaultdict(list)
    session = []
    for op in stream.operations:
        offset = op.at_ms - rows[op.command]["at_ms"]
        if op.kind in ("notify", "read", "unnotify"):
            session.append((op.command, offset, op.characteristic, op.kind))
        else:
            assert op.characteristic == _TX and op.kind is True
            writes[op.command].append((offset, op.payload.hex()))
    assert all(
        p[2] == "state" and p[3] in {"apex_firmware", "apex_local_massage_end"}
        for p in stream.published
    )
    if sid == _MANUAL:
        assert info["setup"]["protocol_variant"] == "15"
        assert info["setup"]["entry_data"] == {"comfort_enhancement3_remote_code": "PMT-5020"}
        _check_manual(
            rows,
            session,
            stream,
            writes,
            delta.get("interrupted_writes", info["interrupted_writes"]),
        )
    else:
        assert session == [
            ("connect", 0, _RX, "notify"),
            ("session:unsubscribe", 0, _RX, "unnotify"),
        ]
        assert stream.device == [[0, 1, "notify", _RX, "a50b0eff", 0]]
        assert not any(value for _, _, _, key, value in stream.published if key == "apex_firmware")
    _check_motion(index, rows, writes)
    _check_live_controls(index, rows, writes, stream, _LOCAL[instant])
    _check_wake(index, rows, writes, _LOCAL[instant])


def _check_motion(index: int, rows: dict, writes: Writes) -> None:
    groups = _GROUPS.get(index, {})
    axes = {"head": "head", "feet": "foot", **groups}
    for axis, prefix in axes.items():
        for direction in ("up", "down"):
            key = f"{axis}_{direction}"
            motion = _burst(prefix + direction.title(), 10)
            button = f"button:apex_{key}" if axis in groups else key
            assert writes[button] == motion + _burst("stopCommand", 2, 1107)
            assert writes[f"hold_{key}"] == motion + _burst("stopCommand", 2, 1200)
    assert {k for k in rows if k.startswith("hold_")} - {"hold_tilt"} == {
        f"hold_{axis}_{direction}" for axis in axes for direction in ("up", "down")
    }
    assert writes["stop_all"] == _burst("stopCommand", 2, 200)
    assert writes["stop:back_open"] == (
        _burst("headUp", 3) + _burst("stopCommand", 2, 500) + _burst("stopCommand", 2, 807)
    )
    axis = next(reversed(axes))
    for name, ended, count in (("lease:expire", 2000, 20), ("lease:stop", 1375, 14)):
        row = rows[name]
        assert row["call"]["move"]["args"] == [f"{axis}_up", 30000]
        assert (row["call"]["duration_ms"], row["call"]["renew_after_ms"]) == (1200, 800)
        assert (row["ended_ms"], row["before_release"]) == (ended, count)
        expected = _burst(axes[axis] + "Up", count) + _burst("stopCommand", 2, ended + 200)
        if name == "lease:stop":
            # The separate STOP context sends another pair after movement cleanup.
            expected += _burst("stopCommand", 2, 1882)
        assert writes[name] == expected
    if index == 8:
        assert writes["lower:head_foot"] == _burst("m1m2Down", 30) + _burst("stopCommand", 2, 3200)


def _check_live_controls(
    index: int, rows: dict, writes: Writes, stream: wire_contract.Timeline, start: datetime
) -> None:
    refused = {"preset_anti_snore"}
    for name, action, available in (
        ("preset_flat", "flat", index not in (11, 12)),
        ("preset_zero_g", "zeroGravity", index not in (11, 12)),
        ("preset_tv", "TV", index in _TV),
        ("lights_toggle", "ubl", index != 1),
        ("lights_on", "ubl", index != 1),
        ("lights_off", "ubl", index != 1),
    ):
        if available:
            assert writes[name] == _tap(action)
        else:
            refused.add(name)
    assert ("button:apex_qs" in rows) == (index in _TV | {4, 5})
    if "button:apex_qs" in rows:
        assert writes["button:apex_qs"] == _tap("QS")
    # Tilt runs two motors, so it repeats like their own keys.
    assert ("button:apex_tilt" in rows) == ("hold_tilt" in rows) == (index == 6)
    if index == 6:
        assert writes["button:apex_tilt"] == _burst("tilt", 10) + _burst("stopCommand", 2, 1107)
        assert writes["hold_tilt"] == _burst("tilt", 10) + _burst("stopCommand", 2, 1200)
    slots = (1,) if index in (4, 5, 6) else (1, 2)
    assert ("memory_program_2" in rows) == ("memory_recall_2" in rows) == (2 in slots)
    for slot in slots:
        assert writes[f"memory_recall_{slot}"] == _tap(f"m{slot}")
        assert writes[f"memory_program_{slot}"] == _burst("storeMemoryPosition", 40, 100) + _burst(
            f"m{slot}", 3, 4100
        )
    if index in _LIVE_MASSAGE:
        _check_massage(index, rows, writes, stream, start)
    else:
        refused.update(
            ("massage_toggle", "massage_head_toggle", "massage_foot_toggle", "massage_off")
        )
        assert "massage:start" not in rows and not any(
            name.startswith("button:apex_massage") for name in rows
        )
        assert all(
            v is None for _, _, _, key, v in stream.published if key == "apex_local_massage_end"
        )
    assert {
        n for n, r in rows.items() if r["status"] == "error" and n != "fault:link_loss"
    } == refused
    for name in refused:
        assert rows[name]["error"] == "ValueError" and rows[name]["intended"]
        assert "expect" not in rows[name]["call"] and not writes[name]


def _check_massage(
    index: int, rows: dict, writes: Writes, stream: wire_contract.Timeline, start: datetime
) -> None:
    zero = _FRAMES["massageStopCommand"]
    head, foot = _FRAMES["massageHeadPlus"], _FRAMES["massageFootPlus"]
    duration, wave = _FRAMES["duration-cycle"], _FRAMES["massageWave3"]
    assert writes["massage_head_toggle"] == [(0, zero), (7, head)]
    assert writes["massage_foot_toggle"] == [(0, zero), (7, foot)]
    assert writes["button:apex_massage_both"] == [(0, head), (107, zero), (114, foot)]
    assert writes["button:apex_massage_duration"] == [(0, zero), (107, duration)]
    assert writes["massage_toggle"] == writes["button:apex_massage_wave"] == [(0, zero), (7, wave)]
    stop = [(t, _FRAMES[f"massageStop-{i}"]) for t, i in ((0, 0), (7, 1), (100, 0), (107, 1))]
    assert writes["massage_off"] == stop
    # The relative HF sequence above differs from starting a timed HF massage.
    minutes = 30 if index == 14 else 20
    actions = [duration] * (minutes // 10)
    actions += {3: [head] * 3, 4: [wave], 5: [foot] * 3}.get(index, [head] * 3 + [foot] * 3)
    expected = []
    at = 0
    for action in actions:
        delay = 7 if action == wave else 107
        expected += [(at, zero), (at + delay, action)]
        at += 2 * delay
    assert writes["massage:start"] == expected
    end = rows["massage:start"]["at_ms"] + at
    stamp = start + timedelta(milliseconds=end, minutes=minutes)
    # Flat clears the local timer without the dedicated 6+13 byte stop command.
    clears = end if index == 14 else end + 114
    assert writes["massage:end"] == (_tap("flat") if index == 14 else stop)
    assert [p for p in stream.published if p[3] == "apex_local_massage_end"][-2:] == [
        [end, 1, "state", "apex_local_massage_end", {"iso": stamp.isoformat()}],
        [clears, 1, "state", "apex_local_massage_end", None],
    ]


def _check_wake(index: int, rows: dict, writes: Writes, start: datetime) -> None:
    slot = {3: 3, 8: 1, 10: 10, 14: 9}.get(index, 2)
    minute = 6 if index == 8 else 0
    row = rows["alarm:enable"]
    request = row["call"]["args"][0]["alarm"]
    assert request["enabled"] and request["reference_time"] == "local_start"
    assert (request["hour"], request["minute"], request["slot"]) == (3, minute, slot)
    target = start.replace(hour=3, minute=minute, second=0)
    if target <= start:
        target += timedelta(days=1)
    # The app truncates complete seconds before converting to 100 ms ticks.
    elapsed = timedelta(milliseconds=row["at_ms"])
    ticks = int((target - start - elapsed).total_seconds()) * 10
    delete = f"0b0d{slot:02}00000000000000000000"
    packets = [delete, f"0b0d{slot:02}00{ticks:08x}0000000005"]
    effects = []
    if index == 3:
        effects = ["duration-cycle"] * 3 + ["massageWave3"]
    elif index == 8:
        effects = ["duration-cycle", "massageHeadPlus"]
    elif index == 14:
        effects = ["duration-cycle"] * 3 + ["massageHeadPlus"] * 3 + ["massageFootPlus"] * 3
    elif index in (4, 5, 6, 9, 10, 12, 13):
        effects = ["duration-cycle", "massageHeadPlus", "massageFootPlus"]
    if index != 1:
        effects.append("ubl")
    preset = (
        "m1",
        "zeroGravity",
        "m1",
        "TV",
        "QS",
        "QS",
        "zeroGravity",
        "TV",
        "m1",
        "TV",
        "TV",
        "m1",
        "m2",
        "TV",
        "m2",
    )[index]
    for step, action in enumerate([*effects, preset], 1):
        # Decimal text parsed as hex makes step 10 byte 0x10.
        packets.append(f"0b0d{slot:02}{step * 2 - 1:02}000000000000000005")
        duration = "05" if action == preset else "00"
        packets.append(f"0b0d{slot:02}{step * 2:02}00000000{_FRAMES[action][4:]}{duration}")
    assert writes["alarm:enable"] == [(7 * i, p) for i, p in enumerate(packets)]
    assert writes["alarm:delete"] == [(0, delete)]
    if index == 14:
        assert packets[-1] == "0b0d0922000000000000200005"


def _check_manual(
    rows: dict, session: list, stream: wire_contract.Timeline, writes: Writes, interrupted: list
) -> None:
    assert session == [
        (name, delay, char, kind)
        for name in ("connect", _RECONNECT)
        for delay, char, kind in (
            (0, _CHANGED, "notify"),
            (0, _RX, "notify"),
            (1000, _MODEL, "read"),
            (1000, _FIRMWARE, "read"),
        )
    ] + [("session:unsubscribe", 0, char, "unnotify") for char in (_CHANGED, _RX)]
    fault = rows["fault:link_loss"]
    assert (fault["error"], fault["detail"], fault["elapsed_ms"]) == (
        "ConnectionError",
        "Comfort Enhancement 3 BLE session changed",
        407,
    )
    assert fault["intended"] and writes["fault:link_loss"] == _burst("headUp", 2)
    start = fault["at_ms"]
    assert len(interrupted) == 1 and interrupted[0][1] == start + 107
    seq = interrupted[0][0]
    assert stream.operations[seq - 1].command == "fault:link_loss"
    assert stream.operations[seq - 1].at_ms == start + 100
    assert rows[_RECONNECT]["handles"][:2] == [[258, _TX], [259, _RX]]
    assert writes["after_reconnect:move"] == _burst("headUp", 10) + _burst("stopCommand", 2, 1107)
    reconnected = rows[_RECONNECT]["at_ms"]
    assert stream.device == [
        [0, 2, "notify", _RX, "a50b0eff", 1],
        [1000, 3, "value", _MODEL, "4845313530"],
        [1000, 4, "value", _FIRMWARE, "312e34"],
        [start + 103, "before:fault:link_loss", "disconnect", "-", "", "link_loss"],
        [reconnected, seq + 2, "notify", _RX, "a50b0eff", 3],
        [
            reconnected + 1000,
            seq + 3,
            "read_error",
            _MODEL,
            "",
            "Model unavailable after reconnect",
        ],
        [reconnected + 1000, seq + 4, "value", _FIRMWARE, "312e34"],
    ]
    assert [(t, n, v) for t, n, _, key, v in stream.published if key == "apex_firmware"] == [
        (0, 0, None),
        (1000, 3, "V.1.4"),
        (start + 103, 4, None),
        (reconnected, 4, None),
        (reconnected + 1000, 7, "V.1.4"),
        (rows["session:unsubscribe"]["at_ms"], 7, None),
    ]


@pytest.mark.parametrize(
    ("properties", "startup"),
    [
        ({}, [_CHANGED, _RX, _MODEL, _FIRMWARE]),
        ({"*": ["write", "indicate"], _CHANGED: [], _FIRMWARE: ["read"]}, [_RX, _FIRMWARE]),
    ],
)
async def test_startup_uses_inherited_properties(properties: dict, startup: list[str]) -> None:
    scenario, layout = wire_inputs.case(_MANUAL)
    layout["properties"] = properties
    case = await wire_snapshot.capture_scenario(scenario, layout, family=_FAMILY)
    assert case["receiver"] == "model"
    assert [op[1] for op in case["commands"]["connect"]["writes"]] == startup


@pytest.mark.parametrize("role", ("service", "write_without_response", "missing_notify"))
async def test_wrong_transport_is_refused_before_traffic(role: str) -> None:
    scenario, layout = wire_inputs.case(_FAMILY)
    if role == "service":
        layout["services"][_TX] = layout["services"].pop(_SERVICE)
    elif role == "write_without_response":
        layout["properties"][_TX] = ["write-without-response"]
    else:
        layout["properties"][_RX] = ["read"]
    assert build(Route(_FAMILY, None, "renamed", layout, {})) is None
    recorder = wire_snapshot.Recorder(wire_snapshot.FakeClock())
    controller = await wire_snapshot._build(
        scenario, wire_snapshot.FakeClient(recorder, layout, {})
    )
    with pytest.raises(
        ValueError, match="Bed requires the exact writable 1525 and notifying 1625 roles"
    ):
        await controller.async_discover_capabilities()
    assert not recorder.events


@pytest.mark.parametrize("code", ("pmt-5020", "PMT-5020 ", ""))
async def test_manual_code_is_exact(code: str) -> None:
    scenario, layout = wire_inputs.case(_MANUAL)
    scenario.entry_data["comfort_enhancement3_remote_code"] = code
    assert build(Route(_FAMILY, "15", "renamed", layout, scenario.entry_data)) is None
    recorder = wire_snapshot.Recorder(wire_snapshot.FakeClock())
    with pytest.raises(ValueError, match="Choose an exact supported remote code"):
        await wire_snapshot._build(scenario, wire_snapshot.FakeClient(recorder, layout, {}))
    assert not recorder.events


def test_reject_missing_release_before_the_next_gesture() -> None:
    _, layout = wire_inputs.case(_FAMILY)
    recipe = build(Route(_FAMILY, "apex_12", "renamed", layout, {}))
    assert recipe
    bed = recipe.bed
    bed.respond("subscribe", _RX, b"", 0, lambda *_: None)
    bed.respond("write", _TX, bytes.fromhex(_FRAMES["m3m4Up"]), 7, lambda *_: None)
    for at in (214, 314):
        with pytest.raises(ValueError, match="delayed STOP pair"):
            bed.respond("before", "-", b"", at, lambda *_: None)
        bed.respond("write", _TX, bytes.fromhex(_FRAMES["stopCommand"]), at, lambda *_: None)
    bed.respond("before", "-", b"", 315, lambda *_: None)
    detail = "Unsupported relative massage action"
    assert bed.intended("massage_toggle", "ValueError", detail, declared=False)
    assert not bed.intended("massage_toggle", "ValueError", detail, declared=True)
    assert not bed.intended("massage_toggle", "ValueError", "changed", declared=False)
    assert not bed.intended("massage_toggle", "ConnectionError", detail, declared=False)
    assert not bed.intended("lights_toggle", "ValueError", detail, declared=False)
    assert not bed.intended(
        "fault:link_loss",
        "ConnectionError",
        "Comfort Enhancement 3 BLE session changed",
        declared=True,
    )


@pytest.mark.parametrize(
    ("index", "command", "change", "reason"),
    (
        # Favorites accepts only the first ZG press until release.
        (0, "hold_head_up", ("040200000001", "040200004000"), "invalid Comfort Plus3 refresh"),
        (12, "massage_toggle", None, "main massage"),
        (11, "alarm:enable", None, "wake effects"),
        (12, "alarm:enable", ("0b0d0210", "0b0d020a"), "decimal text"),
        (12, "alarm:enable", ("0b0d0203", "0b0d0303"), "slot changed"),
    ),
)
def test_reject_mismatched_remote_or_program(
    snapshot: dict, index: int, command: str, change: tuple[str, str] | None, reason: str
) -> None:
    _, layout = wire_inputs.case(_FAMILY)
    recipe = build(Route(_FAMILY, f"apex_{index}", "renamed", layout, {}))
    assert recipe
    bed = recipe.bed
    bed.respond("subscribe", _RX, b"", 0, lambda *_: None)
    source = 3 if command == "massage_toggle" else 12
    case = snapshot["scenarios"][f"{_FAMILY}:apex_{source}"]
    stream = wire_contract.timeline(case, snapshot["chars"], 0)
    for op in stream.operations:
        if op.command == command:
            frame = op.payload.hex()
            if change:
                frame = frame.replace(*change)
            bed.respond("write", _TX, bytes.fromhex(frame), op.at_ms + 7, lambda *_: None)
    with pytest.raises(ValueError, match=reason):
        bed.respond("before", "-", b"", case["info"]["plan_end_ms"], lambda *_: None)


def test_replay_detects_changed_firmware_after_reconnect() -> None:
    saved = wire_store.load(family=_FAMILY)
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(saved, [_MANUAL], require_full=True)) == {}
        firmware = saved["scenarios"][_MANUAL]["info"]["device"][-1]
        assert firmware[2:] == ["value", _FIRMWARE, "312e34"]
        firmware[4] = "312e35"
        errors = runner.run(wire_snapshot.replay(saved, [_MANUAL], require_full=True))
        assert "published" in errors[_MANUAL]
