"""Superior sleep 1.0.0 (2) fixed keys, A1/A2 and G1 weekday witnesses."""

import asyncio
from collections import defaultdict
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from scripts import wire_contract, wire_inputs, wire_snapshot, wire_store
from scripts.wire_beds import Route
from scripts.wire_beds.superior_sleep import build
from tests.superior_sleep_vectors import VECTORS

_BT = "-0000-1000-8000-00805f9b34fb"
_NUS = "-b5a3-f393-e0a9-e50e24dcca9e"
_BLE = ("00001001" + _BT, "00001002" + _BT)
_NORDIC = ("6e400002" + _NUS, "6e400003" + _NUS)
_LITERAL = {v["id"]: v["expected_bytes"].replace(" ", "") for v in VECTORS}
_FIXED = {k.removeprefix("P1-"): v for k, v in _LITERAL.items() if k.startswith("P1-")}
_AXES = {
    "back_up": "neckTiltUp",
    "back_down": "neckTiltDown",
    "lumbar_up": "lumbarUp",
    "lumbar_down": "lumbarDown",
}
_PRESETS = {"memory_1": "m1", "memory_2": "m2", "lounge": "lounge"}


def test_receiver_enforces_route_startup_and_release() -> None:
    _, layout = wire_inputs.case("superior_sleep:ss650:ble")
    tx, rx = _BLE
    route = Route("superior_sleep", "ss650", "any label", layout, {"ble_device_name": "BLE123"})
    assert build(replace(route, entry_data={"ble_device_name": "Smartbed123"})) is None
    assert build(replace(route, variant="other")) is None
    assert (
        build(replace(route, layout={**layout, "properties": {tx: ["write"], rx: ["notify"]}}))
        is None
    )
    recipe = build(route)
    assert recipe is not None
    bed = recipe.bed
    replies = []

    def send(frame: str, at: int, uuid: str = tx) -> None:
        bed.respond(
            "write", uuid, bytes.fromhex(frame), at, lambda u, v: replies.append((u, v.hex()))
        )

    clock = _LITERAL["clock-2026"]
    with pytest.raises(ValueError, match="Unexpected"):
        send(clock, 0)
    bed.respond("subscribe", rx, b"", 0, lambda *_: pytest.fail("unsolicited reply"))
    with pytest.raises(ValueError, match="clock"):
        send(_FIXED["headUp"], 7)
    with pytest.raises(ValueError, match="weekday"):
        send("07041a0b14060e1e2d", 7)
    send(clock, 7)
    with pytest.raises(ValueError, match="cadence"):
        send(clock, 106)
    send(clock, 107)
    send("00b0", 507)
    assert not replies
    send("00b0", 607)
    assert replies == [(rx, _LITERAL["massage-status-600"])]
    for invalid in ("a55ade00002001", _FIXED["waveReduce"], _FIXED["meanwhileStrengthAdd"]):
        with pytest.raises(ValueError, match="Unknown"):
            send(invalid, 700)
    send(_FIXED["headUp"], 710)
    with pytest.raises(ValueError, match="gesture"):
        bed.respond("before", "-", b"", 810, lambda *_: None)
    send(_FIXED["stop"], 810)
    with pytest.raises(ValueError, match="Incomplete"):
        bed.respond("before", "-", b"", 910, lambda *_: None)
    send(_FIXED["stop"], 910)
    detail = "The selected Superior Sleep product or command input does not offer memory_1."
    assert (
        bed.intended("memory_recall_1", "ServiceValidationError", detail + "?", declared=False)
        is None
    )
    assert bed.intended("memory_recall_1", "ServiceValidationError", detail, declared=True) is None
    assert bed.intended("speech:memory_1", "ServiceValidationError", detail, declared=False) is None


def _burst(key: str, count: int = 2, start: int = 0) -> list[tuple[int, str]]:
    return [(start + 100 * i, _FIXED[key]) for i in range(count)]


@pytest.mark.parametrize("instant", [0, 1])
def test_product_buttons_and_selected_speech_on_both_transports(instant: int) -> None:
    snapshot = wire_store.load(family="superior_sleep")
    seen = set()
    for case in snapshot["scenarios"].values():
        wire_store.require_full(case)
        info = case["info"]
        setup = info["setup"]
        small = setup["protocol_variant"] == "ss350"
        tx, rx = _BLE if setup["entry_data"]["ble_device_name"].startswith("BLE") else _NORDIC
        seen.add((setup["protocol_variant"], tx))
        assert info["time_controls"] == ["clock", "alarm"]
        overlay = info["second"] if instant else {}
        rows = dict(wire_contract.ordered(case["commands"], overlay.get("commands", {})))
        run = wire_contract.timeline(case, snapshot["chars"], instant)
        frames: defaultdict[str, list[tuple[int, str]]] = defaultdict(list)
        subscriptions = []
        for i, op in enumerate(run.operations, 1):
            if op.kind == "notify":
                assert op.characteristic == rx
                subscriptions.append((i, op.command))
            else:
                assert op.kind is False and op.characteristic == tx
                frames[op.command].append((op.at_ms - rows[op.command]["at_ms"], op.payload.hex()))
        assert subscriptions[0] == (1, "connect")
        _check_buttons_and_speech(small, rows, frames)
        for name, end, count in (("lease:expire", 2000, 21), ("lease:stop", 1375, 14)):
            row = rows[name]
            call = row["call"]
            assert (call["mode"], call["duration_ms"], call["renew_after_ms"]) == (
                "stream",
                1200,
                800,
            )
            assert (row["ended_ms"], row["before_release"]) == (end, count)
            # The last expiry tick is in flight. Explicit STOP also issues its own pair.
            release = (
                _burst("stop", start=2007)
                if end == 2000
                else _burst("stop", start=1375) + _burst("stop", start=1482)
            )
            assert frames[name] == _burst("headUp", count) + release
        loss = not small and tx == _BLE[0]
        interrupted = overlay.get("interrupted_writes", info.get("interrupted_writes", []))
        if loss:
            start = rows["fault:link_loss"]["at_ms"]
            assert rows["fault:link_loss"]["intended"] and frames["fault:link_loss"] == _burst(
                "headUp"
            )
            assert len(subscriptions) == 2
            index, name = subscriptions[1]
            assert name == "reconnect:fault:link_loss" and rows[name]["call"]["first_handle"] == 257
            assert interrupted == [[index - 1, start + 107]]
            assert [
                start + 103,
                "before:fault:link_loss",
                "disconnect",
                "-",
                "",
                "link_loss",
            ] in run.device
            assert frames["after_reconnect:alarm"] == _burst("queryAlarm")
        else:
            assert len(subscriptions) == 1 and not interrupted
        _check_clock_and_alarm(snapshot["capture"]["instants"][instant], rows, frames)
        _check_feedback(run, rx, small, loss)
    assert seen == {(p, t) for p in ("ss350", "ss650") for t in (_BLE[0], _NORDIC[0])}


def _check_buttons_and_speech(small: bool, rows: dict, frames: dict) -> None:
    controls = {
        "head_up": "headUp",
        "head_down": "headDown",
        "foot_up": "footUp",
        "foot_down": "footDown",
        "light": "underbedLighting",
        "anti_snore": "anti",
        "zero_g": "zeroGravity",
        "flat": "flatPosition",
        **(_PRESETS if small else _AXES),
    }
    assert frames["stop_all"] == _burst("stop")
    for name, key in controls.items():
        assert frames["hold_" + name] == _burst(key, 10) + _burst("stop", start=1000)
    for name, key in (_AXES if small else _PRESETS).items():
        assert "hold_" + name not in rows
        expected = _burst(key, 4) + _burst("stop", start=350) if small else _burst(key)
        assert frames["speech:" + name] == expected
    unavailable = (
        ("head_up", "head_down", "lumbar_up", "lumbar_down")
        if small
        else ("memory_recall_1", "memory_program_1", "preset_lounge")
    )
    for name in (*unavailable, "feet_up", "feet_down"):
        assert rows[name]["intended"] and not frames[name]
    saves = {
        "button:superior_sleep_reset_memories": "resetMemory",
        "button:superior_sleep_save_zero_g": "zeroGravity",
    }
    if small:
        saves.update(
            {
                "memory_program_1": "m1",
                "memory_program_2": "m2",
                "button:superior_sleep_save_lounge": "lounge",
            }
        )
    for name, key in saves.items():
        assert frames[name] == _burst(key, 60) + _burst("stop", start=6000)
    adjustments = (
        {
            "massage_up": "meanwhileStrengthAdd",
            "massage_down": "meanwhileStrengthReduce",
            "wave_up": "waveAdd",
            "wave_down": "waveReduce",
        }
        if small
        else {
            "massage_head_up": "headStrengthAdd",
            "massage_head_down": "headStrengthReduce",
            "massage_foot_up": "footStrengthAdd",
            "massage_foot_down": "footStrengthReduce",
            "massage_mode": "massageMode",
        }
    )
    for name, key in {
        **adjustments,
        "massage_timer": "massageTimer",
        "massage_on": "massageOn",
        "massage_off": "massageOff",
    }.items():
        assert frames["hold_" + name] == _burst(key, 11) + _burst("queryMassage", start=1100)
    for suffix in ("on", "off"):
        assert frames["switch:superior_sleep_motion=" + suffix] == _burst(
            "motionSensor" + suffix.title(), 50
        )
        assert frames["speech:massage_" + suffix] == _burst("massage" + suffix.title())
    assert frames["button:superior_sleep_speech_stop"] == _burst("voiceStop")
    assert frames["button:after_speech"] == _burst("massageTimer", 11) + _burst(
        "queryMassage", start=1100
    )


def _check_clock_and_alarm(spec: dict, rows: dict, frames: dict) -> None:
    local = (
        datetime.fromisoformat(spec["utc"]).replace(tzinfo=UTC).astimezone(ZoneInfo(spec["zone"]))
    )
    for name in ("connect", "sync_clock", "reconnect:fault:link_loss"):
        if name not in rows:
            continue
        now = local + timedelta(milliseconds=rows[name]["at_ms"])
        clock = bytes(
            (
                7,
                4,
                now.year - 2000,
                now.month,
                now.day,
                now.isoweekday(),
                now.hour,
                now.minute,
                now.second,
            )
        ).hex()
        query = [] if name == "sync_clock" else _burst("queryMassage", start=500)
        assert frames[name] == [(0, clock), (100, clock)] + query
    assert frames["button:superior_sleep_query_alarm"] == _burst("queryAlarm")
    assert frames["button:superior_sleep_query_massage"] == _burst("queryMassage")
    for name, vector in (
        ("alarm:empty_picker", "01"),
        ("alarm:weekdays", "09"),
        ("alarm:sunday", "08"),
        ("alarm:disable", "11"),
    ):
        literal = _LITERAL["G1-weekday-" + vector]
        assert frames[name] == [(0, literal), (100, literal)] + _burst("queryAlarm", start=500)


def _check_feedback(run: wire_contract.Timeline, rx: str, small: bool, loss: bool) -> None:
    reports = {}
    connection = 0
    for i, (at, trigger, kind, uuid, raw, link) in enumerate(run.device, 1):
        updates = {
            key.removeprefix("superior_sleep_"): value
            for ms, n, source, key, value in run.published
            if (ms, n, source) == (at, i, "state")
        }
        if kind == "disconnect":
            assert loss and len(updates) == 13 and all(v is None for v in updates.values())
            connection += 1
            continue
        assert link == connection
        first, second = run.operations[trigger - 2 : trigger]
        assert kind == "notify" and uuid == rx and first.payload == second.payload
        assert at == second.at_ms + 7 == first.at_ms + 107
        assert first.command == second.command
        if raw.startswith("a50b"):
            assert second.payload.hex() == _FIXED["queryMassage"]
        else:
            assert raw.startswith("a50c") and second.payload.hex() == _FIXED["queryAlarm"]
        reports[second.command] = (raw, updates)
    long_timer = small and rx == _BLE[1]
    first, state = reports["connect"]
    assert first == _LITERAL["massage-status-1201" if long_timer else "massage-status-600"]
    keys = ("timer_minutes", "timer_seconds", "massage_mode", "head_level", "foot_level")
    assert tuple(state[k] for k in keys) == (
        (30, 1201, 0, 4, 3) if long_timer else (10, 600, 1, 3, 2)
    )
    adjusted = reports["hold_massage_up" if small else "hold_massage_head_up"][1]
    assert (adjusted["head_level"], adjusted["foot_level"]) == (
        4,
        4 if long_timer else 3 if small else 2,
    )
    assert reports["hold_massage_off"][1]["timer_seconds"] == 0
    assert reports["button:after_speech"][1]["timer_seconds"] == 600
    initial, status = reports["button:superior_sleep_query_alarm"]
    assert initial == _LITERAL["alarm-status6" if loss else "alarm-status5"]
    assert status["alarm_selector"] == (19 if loss else 17)
    assert status["alarm_enabled"] is (not loss)
    # E19 display witnesses are independent of the picker order in G1.
    for name, mask, days in (
        ("alarm:empty_picker", 0x80, ""),
        ("alarm:weekdays", 0x51, "Mon, Wed, Sun"),
        ("alarm:sunday", 1, "Sun"),
        ("alarm:disable", 0, ""),
    ):
        raw, state = reports[name]
        hour, minute = (6, 42) if mask else (0, 0)
        assert raw == f"a50c0000{mask:02x}06{hour:02x}{minute:02x}00000000"
        assert state == {
            "alarm_hour": hour,
            "alarm_minute": minute,
            "alarm_mask": mask,
            "alarm_selector": 19,
            "alarm_enabled": bool(mask),
            "alarm_display_days": days,
        }
    if loss:
        assert reports["after_reconnect:alarm"] == reports["alarm:sunday"]
        assert reports["reconnect:fault:link_loss"] == reports["button:after_speech"]


def test_replay_detects_a_stale_alarm_reply() -> None:
    snapshot = wire_store.load(family="superior_sleep")
    sid = "superior_sleep:ss650:ble"
    with asyncio.Runner(debug=False) as runner:
        assert runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True)) == {}
        events = snapshot["scenarios"][sid]["info"]["device"]
        assert events[-1][4] == "a50c00000006000000000000"
        events[-1][4] = events[-2][4]
        failure = runner.run(wire_snapshot.replay(snapshot, [sid], require_full=True))
        assert "published" in failure[sid]
