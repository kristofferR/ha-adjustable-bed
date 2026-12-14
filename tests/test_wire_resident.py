"""Standalone Resident Adjustable Base P1, live 36_33_01a vectors."""

import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.resident import Resident, build

_APP = "resident"
_MISSING = "resident:missing_model"
_WRITE = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_NOTIFY = "62741625-52f9-8864-b1ab-3b3a8d65950b"
_MODEL = "00002a24-0000-1000-8000-00805f9b34fb"
_STATE = "resident_massage_timer"
_REFRESH = "button:resident_check_massage"
_RECONNECT = "reconnect:fault:link_loss"
_LOST = "Resident BLE session changed or disconnected"

# The checked-in report vectors retain each getter's *final* transport bytes.
_VECTORS = json.loads((Path(__file__).parent / "fixtures/resident_vectors.json").read_bytes())
_P1 = {v["action"]: bytes.fromhex(v["expected_bytes"]) for v in _VECTORS if v["kind"] == "catalog"}
_STOP = _P1["stopCommand"]
_TIMER = _P1["checkMassage"]
_CLOCK = _P1["checkTime"]
_MOTORS = {
    "head_up": "headUp",
    "head_down": "headDown",
    "foot_up": "footUp",
    "foot_down": "footDown",
    "head_foot_up": "headfootUp",
    "head_foot_down": "headfootDown",
}
_TAPS = {
    "flat": ("flatPosition", "preset_flat"),
    "lounge": ("memory_lounge", "preset_lounge"),
    "tv_pc": ("memory_tvpc", "preset_tv"),
    "zero_g": ("memory_zero", "preset_zero_g"),
    "anti_snore": ("memory_antiSnore", "preset_anti_snore"),
    "memory_1": ("memory1_m5", "memory_recall_1"),
    "memory_2": ("memory2_m6", "memory_recall_2"),
    "light_toggle": ("underbedLighting", "lights_toggle"),
}
_MASSAGE = {
    "massage_switch": ("massageAll", "massage_toggle"),
    "massage_off": ("massageStopAll", "massage_off"),
    "strength_up": ("strengthAdd", "massage_intensity_up"),
    "strength_down": ("strengthReduce", "massage_intensity_down"),
    "massage_timer": ("massageTimerSwitch", "massage_mode_step"),
}


def test_live_catalog_clock_and_release_validation() -> None:
    _, layout = wire_inputs.case(_APP)
    recipe = build(Route(_APP, None, "arbitrary", layout, {}))
    assert recipe and isinstance(recipe.bed, Resident)
    bed = recipe.bed
    assert build(Route("okin_cst", "resident", _APP, layout, {})) is None
    assert build(Route(_APP, "13_22_21", _APP, layout, {})) is None
    props = {**layout["properties"], _WRITE: ["write-without-response"]}
    assert build(Route(_APP, None, _APP, {**layout, "properties": props}, {})) is None

    def send(data: bytes, at: int = 7) -> None:
        bed.respond("write", _WRITE, data, at, lambda *_: pytest.fail("unexpected reply"))

    with pytest.raises(ValueError, match="subscription"):
        send(_STOP)
    bed.respond("subscribe", _NOTIFY, b"", 0, lambda *_: None)
    with pytest.raises(ValueError, match="Unknown Resident"):
        send(_CLOCK)
    for invalid in (
        _P1["headUp"][2:],
        b"\x08\x02\x00\x04",
        _STOP + b"\x00",
        bytes.fromhex("08020000000600000000"),
    ):
        with pytest.raises(ValueError, match="Unknown Resident"):
            send(invalid)
    for at, v in zip((10, 120), (v for v in _VECTORS if v["kind"] == "clock"), strict=True):
        send(bytes.fromhex(v["expected_bytes"]), at)
        assert bed.clock == datetime(**v["inputs"])
        send(_CLOCK, at + 100)
    send(_P1["headUp"], 250)
    with pytest.raises(ValueError, match="both releases"):
        send(_P1["footDown"], 300)
    send(_STOP, 350)
    with pytest.raises(ValueError, match="300 ms"):
        send(_STOP, 357)
    with pytest.raises(ValueError, match="both releases"):
        bed.respond("before", "-", b"", 358, lambda *_: None)
    send(_STOP, 650)
    send(_P1["massageAll"], 700)
    send(_STOP, 707)
    with pytest.raises(ValueError, match="too early"):
        bed.respond("read", _MODEL, b"", 999, lambda *_: None)
    with pytest.raises(ValueError, match="timer query"):
        send(_STOP, 1007)
    assert not bed.intended("fault:link_loss", "ConnectionError", _LOST, declared=True)
    assert not bed.intended("lights_on", "KeyError", "'light_on'", declared=True)


@pytest.mark.parametrize("instant", [0, 1])
def test_missing_model_prevents_all_gatt_traffic(instant: int) -> None:
    data = wire_store.load(family=_APP)
    case = data["scenarios"][_MISSING]
    run = wire_contract.timeline(case, data["chars"], instant)
    assert not run.operations and not run.device
    assert run.published == [[0, 0, "state", _STATE, None]]
    connect = case["commands"]["connect"]
    assert connect["error"] == "ValueError"
    assert (
        connect["detail"] == "Resident requires its exact write, notification and model-read roles"
    )
    assert all(row["status"] == "error" and row["intended"] for row in case["commands"].values())
    bed = Resident(missing_model=True)
    assert bed.intended("hold_head_up", "ConnectionError", _LOST, declared=True)
    assert not bed.intended("hold_head_up", "ConnectionError", "unexpected", declared=True)
    assert not bed.intended("hold_neck_up", "ConnectionError", _LOST, declared=True)
    assert not Resident().intended("hold_head_up", "ConnectionError", _LOST, declared=True)


@pytest.mark.parametrize("instant", [0, 1])
def test_live_controls_refresh_and_both_release_endings(instant: int) -> None:
    data = wire_store.load(family=_APP)
    case = data["scenarios"][_APP]
    commands, info = case["commands"], case["info"]
    assert info["receiver"] == "model" and info["time_controls"] == ["clock"]
    assert not info.get("gaps") and not info.get("interrupted_writes")
    run = wire_contract.timeline(case, data["chars"], instant)
    assert set(_P1.values()) <= {op.payload for op in run.operations if op.kind is True}
    writes: dict[str, list[tuple[int, bytes]]] = defaultdict(list)
    for op in run.operations:
        offset = op.at_ms - commands[op.command]["at_ms"]
        if op.kind == "notify":
            assert op.characteristic == _NOTIFY and op.command in ("connect", _RECONNECT)
            assert offset == 0
        elif op.kind == "read":
            assert op.characteristic == _MODEL and op.command in ("connect", _RECONNECT)
            assert offset == 1000
        else:
            assert op.kind is True and op.characteristic == _WRITE
        writes[op.command].append((offset, op.payload))

    # Clock fields are binary local time with year since 1900 and zero-based month.
    startup = ("e780017e0002030405", "e780017e0610021338")[instant]
    sync = ("e780017e000203041b", "e780017e0610021412")[instant]
    rebound = ("e780017e0002030507", "e780017e061002143a")[instant]
    for name, stamp in (("connect", startup), (_RECONNECT, rebound)):
        assert writes[name] == [
            (0, b""),
            (0, _TIMER),
            (300, bytes.fromhex(stamp)),
            (307, _TIMER),
            (400, _CLOCK),
            (1000, b""),
        ]
    assert writes["sync_clock"] == [(0, bytes.fromhex(sync)), (100, _CLOCK)]
    assert writes[_REFRESH] == [(0, _TIMER), (300, _TIMER)]

    def release(at: int, *, massage: bool = False) -> list[tuple[int, bytes]]:
        pair = [(at, _STOP), (at + 300, _STOP)]
        if massage:
            return [pair[0], (at + 7, _TIMER), pair[1], (at + 307, _TIMER)]
        return pair

    def stream(getter: str, count: int = 4) -> list[tuple[int, bytes]]:
        return [(300 * i, _P1[getter]) for i in range(count)]

    for control, getter in _MOTORS.items():
        assert writes[f"hold_{control}"] == stream(getter) + release(1000)
    for hold, motor, cover in (("head", "head", "back"), ("foot", "feet", "legs")):
        for direction, action in (("up", "open"), ("down", "close")):
            getter = _MOTORS[f"{hold}_{direction}"]
            for name in (f"{motor}_{direction}", f"{cover}_{direction}", f"cover:{cover}_{action}"):
                assert writes[name] == stream(getter) + release(907)
            stopped = stream(getter, 1) + release(300) + release(607)
            assert writes[f"stop:{cover}_{action}"] == stopped
        for name in (f"{motor}_stop", f"{cover}_stop", f"cover:{cover}_stop"):
            assert writes[name] == release(0)
    assert writes["stop_all"] == writes["lumbar_stop"] == release(0)
    assert writes["move_back_legs_up"] == stream("headfootUp") + release(907)
    assert {key for key, row in commands.items() if row.get("intended") and not row["writes"]} == {
        "lumbar_up",
        "lumbar_down",
        "memory_program_1",
        "memory_program_2",
        "lights_on",
        "lights_off",
        "combined:opposed",
    }
    for control, (getter, tap) in (_TAPS | _MASSAGE).items():
        massage = control in _MASSAGE
        assert writes[f"hold_{control}"] == stream(getter) + release(1000, massage=massage)
        assert writes[tap] == stream(getter, 1) + release(7, massage=massage)
    for direction in ("up", "down"):
        assert writes[f"massage_head_{direction}"] == writes[f"massage_intensity_{direction}"]
    assert writes["after_reconnect:timer"] == writes["massage_mode_step"]

    for name, count, end in (("lease:expire", 7, 2000), ("lease:stop", 5, 1375)):
        row = commands[name]
        assert row["before_release"] == count and row["ended_ms"] == end
        assert row["call"]["renew_after_ms"] == 800 and row["call"]["duration_ms"] == 1200
        cleanup = release(end)
        if name == "lease:stop":
            cleanup += release(end + 307)  # The scheduler explicitly calls stop_all after cleanup.
        assert writes[name] == stream("headfootUp", count) + cleanup
    assert writes["fault:link_loss"] == stream("headfootDown", 2)
    fault = commands["fault:link_loss"]
    assert fault["elapsed_ms"] == 900 and fault["detail"] == _LOST and fault["intended"]
    assert commands[_RECONNECT]["handles"] == [[258, _WRITE], [259, _NOTIFY], [261, _MODEL]]


@pytest.mark.parametrize("instant", [0, 1])
def test_queries_publish_only_complete_timer_samples_on_the_current_link(instant: int) -> None:
    data = wire_store.load(family=_APP)
    case = data["scenarios"][_APP]
    run = wire_contract.timeline(case, data["chars"], instant)
    events = []
    expected = [[0, 0, "state", _STATE, None]]
    samples = {v["id"]: v["inputs"]["chunks"] for v in _VECTORS if v["kind"] == "parser"}
    timer, subscription = 10, 0
    for ordinal, op in enumerate(run.operations, 1):
        if op.command == _RECONNECT and op.kind == "notify":
            lost = case["commands"]["fault:link_loss"]["at_ms"] + 455
            events.append([lost, "before:fault:link_loss", "disconnect", "-", "", "link_loss"])
            for ms in (lost, op.at_ms):
                expected.append([ms, len(events), "state", _STATE, None])
            subscription = 1
        if op.kind == "read":
            events.append([op.at_ms, ordinal, "value", _MODEL, b"Test Base".hex()])
        if op.payload != _TIMER:
            continue
        if not events:
            for name in (
                "short-ignored",
                "short-matching",
                "legacy-fragment",
                "fragment-tiny-tail",
            ):
                for chunk in samples[name]:
                    events.append([op.at_ms + 7, ordinal, "notify", _NOTIFY, bytes(chunk).hex(), 0])
            # The tiny tail leaves a pending fragment that swallows the next timer sample.
            events.append(
                [op.at_ms + 7, ordinal, "notify", _NOTIFY, bytes(samples["timer-30"][0]).hex(), 0]
            )
        timer = {
            "massage_mode_step": 20,
            "hold_massage_timer": 30,
            "after_reconnect:timer": 10,
        }.get(op.command, timer)
        frame = bytes(samples[f"timer-{timer}"][0])
        events.append([op.at_ms + 7, ordinal, "notify", _NOTIFY, frame.hex(), subscription])
        expected.append([op.at_ms + 7, len(events), "state", _STATE, timer])
    assert run.device == events
    assert run.published == expected


async def test_replay_detects_a_stale_timer_on_reconnect() -> None:
    data = wire_store.load(family=_APP)
    events = data["scenarios"][_APP]["info"]["device"]
    first = next(row for row in events if row[2] == "notify" and row[5] == 1)
    assert first[4] == "090b000000000000000003"
    first[4] = "090b000000000000000002"
    failures = await wire_snapshot.replay(data, [_APP], require_full=True)
    assert "published" in failures[_APP] and _STATE in failures[_APP]
