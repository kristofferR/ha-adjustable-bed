"""Encode the 90 sealed Emons app vectors without opening a Bluetooth link."""

import json
from datetime import datetime, timedelta
from pathlib import Path

from custom_components.adjustable_bed.codec import emons as codec

VECTORS = json.loads((Path(__file__).parent / "fixtures" / "emons_vectors.json").read_text())

MASSAGE_LEVELS = codec.MASSAGE_INTENSITY
MASSAGE_TIMERS = tuple(codec.MASSAGE_TIMER)
ACTIONS = {
    **{key.replace("_", "-"): code for key, code in codec.MOTION.items()},
    **{f"recall-{key.replace('_', '-').replace('zero-g', 'zero-gravity')}": code
       for key, code in codec.RECALL.items()},
    **{f"save-{key.replace('_', '-').replace('zero-g', 'zero-gravity')}": code
       for key, code in codec.SAVE.items()},
    "motion-release": codec.RELEASE,
    "preset-toggle-stop": codec.CANCEL_PRESET,
    "massage-off": codec.MASSAGE_OFF,
    **{f"massage-intensity-{i}": code for i, code in enumerate(MASSAGE_LEVELS, 1)},
}


def replay(action, inputs):
    if action in ACTIONS:
        return (codec.command(ACTIONS[action]),)
    if action == "sync-clock":
        return (codec.clock(**inputs),)
    if action == "set-alarm":
        current = inputs["current"]
        alarm = {key: value for key, value in inputs.items() if key != "current"}
        return codec.clock(**current), codec.alarm(**alarm)
    if action.startswith("sleep-timer-"):
        return codec.clock(**inputs["current"]), codec.sleep_timer(inputs["minutes"])
    if action == "stop-alarm":
        return codec.stop_alarm()
    wave, intensity = inputs["wave"], inputs["intensity"]
    if action == "massage-on":
        return codec.massage_on(wave, intensity)
    if action.startswith("massage-wave-"):
        return codec.massage_wave(wave, intensity)
    assert action.startswith("massage-timer-")
    return codec.massage_timer(MASSAGE_TIMERS[inputs["timer"]], wave, intensity)


def test_all_frozen_frames():
    assert len(VECTORS["vectors"]) == 90
    total = 0
    for vector in VECTORS["vectors"]:
        expected = tuple(bytes.fromhex(frame) for frame in vector["expected_bytes"].split(" / "))
        assert replay(vector["action"], vector["inputs"]) == expected, vector["id"]
        total += len(expected)
    assert total == 250


def test_clock_from_local_time():
    # 2026-11-29 is a Sunday, the app's weekday zero.
    for vector in VECTORS["vectors"]:
        if vector["action"] == "sync-clock":
            inputs = vector["inputs"]
            now = datetime(2026, 11, 29) + timedelta(days=inputs["day"], seconds=inputs["seconds"])
            assert codec.clock_at(now).hex(" ") == vector["expected_bytes"], vector["id"]
