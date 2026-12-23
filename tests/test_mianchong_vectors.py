"""Mianchong Sleep frames against the app's frozen literals.

The four firmware frames of the report are left out. Nothing here may send them.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from custom_components.adjustable_bed.codec import mianchong as codec
from custom_components.adjustable_bed.profiles import mianchong as app

VECTORS: list[dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "mianchong_vectors.json").read_text(encoding="utf-8")
)
OPERATIONS = {
    "query mode": app.QUERY, "brake": app.BRAKE, "reset": app.RESET,
    "entertainment": app.ENTERTAINMENT, "zero gravity": app.ZERO_GRAVITY,
    "save angle": app.SAVE_ANGLE, "recall saved angle": app.SAVED_ANGLE, "help up": app.GET_UP,
    "one-tap sleep start": app.SLEEP_PROGRAM,
    **{
        f"{motor} {way} {end}": operation
        for motor, pair in app.MOTORS.items()
        for way, operation in zip(("up", "down"), pair, strict=True)
        for end in ("start", "release")
    },
}
RECORDS = {
    "D01": codec.VITALS, "D02": codec.SLEEP_START, "D03": codec.SLEEP_DAY,
    "D04": codec.SLEEP_TODAY, "D06": codec.RATES_START, "D07": codec.RATES_DAY,
    "D08": codec.RATES_TODAY,
    # The app's "uploaded" acknowledgements. No builder names them.
    "D05": 0x12, "D09": 0x17,
}


def _alarm(row: list[Any]) -> codec.Alarm:
    hour, minute, on, days = row
    return codec.Alarm(bool(on), hour, minute, tuple(day - 1 for day in days))


def _mattress(inputs: dict[str, Any]) -> bytes:
    state = {"work": 0, "hardness": 1, "assist": 0, "seconds": 0, "gears": [5] * 6}
    if (status := inputs.get("last_status")) is None:
        state |= inputs
    elif inputs["page"] == "main":
        state |= {
            "work": app.WORK[status["work"]], "hardness": status["hardness"],
            "assist": status["assist"], "seconds": inputs["seconds_last_sent_by_main_page"],
        } | inputs["action_sets"]
    else:
        state |= {
            "work": app.MANUAL, "hardness": status["hardness"], "gears": status["gears"],
        } | inputs["action_sets"]
    return codec.control_mattress(codec.MattressState(
        state["work"], state["hardness"], state["assist"], state["seconds"], tuple(state["gears"])
    ))


def build(vector: dict[str, Any]) -> bytes:
    kind, inputs, action = vector["id"], vector["inputs"], vector["action"]
    if kind == "S01":
        return codec.frame(codec.HEARTBEAT)
    if kind == "S02":
        return codec.clock((inputs["epoch_ms"] + inputs["raw_offset_ms"]) // 1000)
    if kind == "S03":
        return codec.pair(inputs["android_id"])
    if kind in RECORDS:
        return codec.frame(RECORDS[kind], bytes.fromhex(inputs["payload"] or ""))
    if kind.startswith("X"):
        return codec.frame(codec.CONTROL, bytes.fromhex(inputs["payload"]))
    if kind.startswith("B"):
        return codec.operate(
            inputs["direction"], OPERATIONS[action], stop=action.endswith("release")
        )
    if kind.startswith("C"):
        # Without a report the app sends zeros. Home Assistant sends nothing then.
        if inputs["last_status_config"] is None:
            return codec.configure(inputs["direction"], codec.Settings())
        settings = codec.Settings.from_byte(inputs["last_status_config"])
        return codec.configure(inputs["direction"], codec.Settings(
            bool(inputs.get("snore", settings.anti_snore)),
            bool(inputs.get("night", settings.night_light)),
            inputs.get("vib", settings.vibration),
        ))
    if kind == "A01":
        return codec.frame(codec.ALARM_READ)
    if kind in ("A06", "A07"):
        stored = [_alarm(row) for row in inputs["stored_alarms"]]
        on = not any(alarm.enabled for alarm in stored)
        return codec.save_alarms(
            codec.Alarm(on, alarm.hour, alarm.minute, alarm.weekdays) for alarm in stored
        )
    if kind.startswith("A"):
        return codec.save_alarms(map(_alarm, inputs["alarms"]))
    assert kind.startswith("M")
    return codec.frame(codec.MATTRESS_STATUS) if kind == "M01" else _mattress(inputs)


@pytest.mark.parametrize(
    "vector", [v for v in VECTORS if "expected_state" not in v], ids=lambda v: v["id"]
)
def test_commands(vector):
    literal = bytes.fromhex(vector["expected_bytes"])
    assert build(vector) == literal
    message = codec.parse(literal)
    assert message is not None and codec.frame(message.command, message.payload) == literal


def _read(kind: str, payload: bytes) -> dict[str, Any]:
    if kind in ("R01", "R02"):
        status = codec.base_status(payload)
        assert status is not None
        return {
            "mode": f"{status.mode:02X}", "anti_snore": status.settings.anti_snore,
            "night_light": status.settings.night_light, "vibration": status.settings.vibration,
        }
    if kind == "R03":
        return {"angle_saved": payload[1] == app.SAVE_ANGLE and payload[2] & 0x0F == 1}
    if kind == "R04":
        return {"alarms_saved": payload == b"\x01"}
    if kind == "R05":
        return {"alarms": [
            {
                "hour": alarm.hour, "minute": alarm.minute, "on": alarm.enabled,
                "days": [day + 1 for day in alarm.weekdays], "id": number,
            }
            for number, alarm in enumerate(codec.alarms(payload) or (), 1)
        ]}
    if kind == "R06":
        report = codec.mattress_status(payload)
        assert report is not None
        return {
            "work_mode": report.state.work, "hardness": report.state.firmness,
            "assist_mode": report.state.sleep_aid, "assist_remaining_s": report.state.seconds,
            "gears": list(report.state.zones), "pressures": list(report.pressures),
            "fault": report.faults,
        }
    if kind == "R07":
        vitals = codec.vitals(payload)
        assert vitals is not None
        return {
            "state": vitals.state, "heart_rate": vitals.heart_rate,
            "breath_rate": vitals.breathing_rate, "snoring": vitals.snoring,
        }
    if kind == "R08":
        return {"paired": payload == b"\x00"}
    return {"product_model": "0101", "version": codec.version(payload)}


@pytest.mark.parametrize(
    "vector", [v for v in VECTORS if "expected_state" in v], ids=lambda v: v["id"]
)
def test_replies(vector):
    message = codec.parse(bytes.fromhex(vector["expected_bytes"]))
    assert message is not None
    assert _read(vector["id"], message.payload) == vector["expected_state"]


@pytest.mark.parametrize("damaged", [
    "", "7e", "7eaaaa010120777e", "7eaaaa010102587f", "aaaa010102587e", "7eaaaa0101205e007e",
    "7eaaaa01012008 5e7e",
])
def test_damaged_frames_are_dropped(damaged):
    assert codec.parse(bytes.fromhex(damaged)) is None


def test_short_replies_are_dropped():
    assert codec.base_status(b"\x00\x00\x02") is None
    assert codec.alarms(bytes(19)) is None
    assert codec.vitals(bytes(3)) is None
    assert codec.mattress_status(bytes(17)) is None
    assert codec.day_packet(b"\x00\x02\x00\x05\x00\x01") is None
    assert codec.night(bytes(2890)) is None


@pytest.mark.parametrize(("version", "stored"), [
    ("MODEL_V1.0_V1.0.5_X", True), ("MODEL_V1.0_V1.0.4_X", False), ("MODEL_V1.0", False),
    ("MODEL_V1.0_V1.0.x_X", False), ("", False), (None, False),
])
def test_rates_need_newer_firmware(version, stored):
    assert app.stores_rates(version) is stored
