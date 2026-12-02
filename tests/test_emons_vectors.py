"""Encode the 90 sealed Emons app vectors without opening a Bluetooth link."""

import json
from pathlib import Path

from custom_components.adjustable_bed.codec import emons as codec

VECTORS = json.loads((Path(__file__).parent / "fixtures" / "emons_vectors.json").read_text())

MASSAGE_WAVES = (0x37, 0x73, 0x7C)
MASSAGE_LEVELS = (0x1A, 0x65, 0xC1)
MASSAGE_TIMERS = (0x91, 0x30, 0x88)
ACTIONS = {
    **{key.replace("_", "-"): code for key, code in codec.MOTION.items()},
    **{f"recall-{key.replace('_', '-').replace('zero-g', 'zero-gravity')}": code
       for key, code in codec.RECALL.items()},
    **{f"save-{key.replace('_', '-').replace('zero-g', 'zero-gravity')}": code
       for key, code in codec.SAVE.items()},
    "motion-release": codec.RELEASE,
    "preset-toggle-stop": codec.CANCEL_PRESET,
    "massage-off": 0xCB,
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
        return codec.command(codec.CANCEL_PRESET), codec.command(0xCB)
    intensity = MASSAGE_LEVELS[inputs["intensity"]]
    wave = MASSAGE_WAVES[inputs["wave"]]
    if action == "massage-on":
        codes = (MASSAGE_TIMERS[0], MASSAGE_LEVELS[0], wave, intensity)
    elif action.startswith("massage-wave-"):
        codes = (wave, intensity)
    else:
        assert action.startswith("massage-timer-")
        codes = (0xCB, MASSAGE_TIMERS[inputs["timer"]], MASSAGE_LEVELS[0], wave, intensity)
    return tuple(map(codec.command, codes))


def test_all_frozen_frames():
    assert len(VECTORS["vectors"]) == 90
    total = 0
    for vector in VECTORS["vectors"]:
        expected = tuple(bytes.fromhex(frame) for frame in vector["expected_bytes"].split(" / "))
        assert replay(vector["action"], vector["inputs"]) == expected, vector["id"]
        total += len(expected)
    assert total == 250
