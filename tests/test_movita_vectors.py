"""Independent wire literals from Movita AI-1000 1.1.0 (APK 072)."""

from datetime import datetime

import pytest

from custom_components.adjustable_bed.codec import keeson as codec
from custom_components.adjustable_bed.profiles import movita as app
from custom_components.adjustable_bed.profiles.keeson import KeesonCommands as K
from custom_components.adjustable_bed.profiles.keeson import encode

WIRE = {
    "W01": "e6 fe 16 00 00 00 00 00 05",
    "W02": "e6 fe 16 01 00 00 00 00 04",
    "W03": "e6 fe 16 02 00 00 00 00 03",
    "W04": "e6 fe 16 04 00 00 00 00 01",
    "W05": "e6 fe 16 08 00 00 00 00 fd",
    "W06": "e6 fe 16 05 00 00 00 00 00",
    "W07": "e6 fe 16 0a 00 00 00 00 fb",
    "W08": "e6 fe 16 40 00 00 00 00 c5",
    "W09": "e6 fe 16 80 00 00 00 00 85",
    "W10": "e6 fe 16 10 00 00 00 00 f5",
    "W11": "e6 fe 16 20 00 00 00 00 e5",
    "W12": "e6 fe 16 00 10 00 00 00 f5",
    "W13": "e6 fe 16 00 00 00 08 00 fd",
    "W14": "e6 fe 16 00 10 00 08 00 ed",
    "W15": "e6 fe 16 00 80 00 00 00 85",
    "W16": "e6 fe 16 00 20 00 00 00 e5",
    "W17": "e6 fe 16 00 00 01 00 00 04",
    "W18": "e6 fe 16 00 00 02 00 00 03",
    "W19": "e6 fe 16 00 40 00 00 00 c5",
    "W20": "e6 fe 16 00 01 00 00 00 04",
    "W21": "e6 fe 16 00 02 00 00 40 c3",
    "W22": "e6 fe 16 00 02 00 00 80 83",
    "W23": "e6 fe 16 00 02 00 00 c0 43",
    "W24": "e6 fe 16 00 00 08 00 00 fd",
    "W25": "e6 fe 16 00 00 10 00 00 f5",
    "W26": "e6 fe 16 00 00 20 00 00 e5",
    "W27": "e6 fe 16 00 00 00 10 20 d5",
    "W28": "e6 fe 16 00 00 00 10 40 b5",
    "W29": "e6 fe 16 00 00 00 10 80 75",
    "W30": "e6 fe 16 00 00 00 10 c0 35",
    "W31": "e6 fe 16 00 00 00 00 00 05",
    "W32": "e1 80 03 9b",
    "W33": "ed 80 03 06 1e be 0d 00 00 00 00 00 00 00 00 a0",
    "W34": "ed 80 03 16 05 00 10 00 00 00 00 00 00 00 00 64",
    "W35": "ed 80 03 06 1e a0 00 00 00 00 00 00 00 00 00 cb",
    "W36": "ed 80 03 06 1e a0 09 00 00 00 00 00 00 00 00 c2",
    "W37": "ed 80 03 06 1e a0 10 00 00 00 00 00 00 00 00 bb",
    "W38": "ed 80 03 06 1e 01 0d 00 00 00 00 00 00 00 00 5d",
    "W39": "ed 80 03 06 1e 04 0d 00 00 00 00 00 00 00 00 5a",
    "W40": "ed 80 03 06 1e 08 0d 00 00 00 00 00 00 00 00 56",
    "W41": "e7 80 01 7e 0b 01 07 08 09 f5",
    "W42": "e7 80 01 7c 00 1f 17 3b 3a 70",
}


@pytest.mark.parametrize(
    ("vector", "word"),
    [
        ("W01", codec.RELEASE),
        ("W02", app.MOTORS["head"][0]),
        ("W03", app.MOTORS["head"][1]),
        ("W04", app.MOTORS["feet"][0]),
        ("W05", app.MOTORS["feet"][1]),
        ("W06", app.MOTORS["back_legs"][0]),
        ("W07", app.MOTORS["back_legs"][1]),
        ("W08", app.MOTORS["lumbar"][0]),
        ("W09", app.MOTORS["lumbar"][1]),
        ("W10", app.MOTORS["tilt"][0]),
        ("W11", app.MOTORS["tilt"][1]),
        ("W12", app.PRESETS["zero_g"]),
        ("W13", app.PRESETS["flat"]),
        ("W14", app.RESET),
        ("W15", app.PRESETS["anti_snore"]),
        ("W16", app.PRESETS["lounge"]),
        ("W17", app.MEMORY),
        ("W18", app.LIGHT),
        ("W19", app.PRESETS["tv"]),
        ("W20", app.MASSAGE_TOGGLE),
        ("W24", app.MASSAGE_INTENSITIES[1]),
        ("W25", app.MASSAGE_INTENSITIES[2]),
        ("W26", app.MASSAGE_INTENSITIES[3]),
    ],
)
def test_k1_words(vector, word):
    assert encode(app.PROFILE, word) == bytes.fromhex(WIRE[vector])


@pytest.mark.parametrize(
    ("vector", "word", "selector"),
    [
        ("W21", K.MASSAGE_TIMER_STEP, app.MASSAGE_TIMERS[10]),
        ("W22", K.MASSAGE_TIMER_STEP, app.MASSAGE_TIMERS[20]),
        ("W23", K.MASSAGE_TIMER_STEP, app.MASSAGE_TIMERS[30]),
        ("W27", K.MASSAGE_WAVE_STEP, app.MASSAGE_MODES["1"]),
        ("W28", K.MASSAGE_WAVE_STEP, app.MASSAGE_MODES["2"]),
        ("W29", K.MASSAGE_WAVE_STEP, app.MASSAGE_MODES["3"]),
        ("W30", K.MASSAGE_WAVE_STEP, app.MASSAGE_MODES["4"]),
    ],
)
def test_k1_options(vector, word, selector):
    assert app.massage_option(word, selector) == bytes.fromhex(WIRE[vector])


def test_query_frames():
    assert bytes.fromhex(WIRE["W31"]) == app.MASSAGE_QUERY
    assert bytes.fromhex(WIRE["W32"]) == codec.MOVITA_ALARM_QUERY


@pytest.mark.parametrize(
    ("vector", "hour", "minute", "days", "wake"),
    [
        ("W33", 6, 30, 190, "zero_g"),
        ("W34", 22, 5, 0, "anti_snore"),
        ("W35", 6, 30, 160, "none"),
        ("W36", 6, 30, 160, "massage"),
        ("W37", 6, 30, 160, "anti_snore"),
        ("W38", 6, 30, 1, "zero_g"),
        ("W39", 6, 30, 4, "zero_g"),
        ("W40", 6, 30, 8, "zero_g"),
    ],
)
def test_alarm_builder(vector, hour, minute, days, wake):
    alarm = codec.MovitaAlarm(hour, minute, days, app.WAKE_ACTIONS[wake])
    assert alarm.encode() == bytes.fromhex(WIRE[vector])


@pytest.mark.parametrize(
    ("vector", "now"),
    [("W41", datetime(2026, 12, 1, 7, 8, 9)), ("W42", datetime(2024, 1, 31, 23, 59, 58))],
)
def test_clock_builder(vector, now):
    assert codec.clock(now) == bytes.fromhex(WIRE[vector])


@pytest.mark.parametrize(
    ("now", "weekdays", "mask"),
    [
        (datetime(2026, 12, 1, 6), (), 4),
        (datetime(2026, 12, 1, 6, 30), (), 8),
        (datetime(2026, 12, 5, 6, 31), (), 1),
        (datetime(2026, 12, 1, 6), (0, 1, 2, 3, 4), 190),
        (datetime(2026, 12, 1, 6), tuple(range(7)), 255),
    ],
)
def test_alarm_day_selection(now, weekdays, mask):
    assert app.alarm_days(now, 6, 30, weekdays) == mask


@pytest.mark.parametrize("header", ["ed8003", "a50c0e"])
def test_alarm_reply_at_seven_byte_boundary(header):
    decoder = codec.MovitaReplyDecoder()
    frame = bytes.fromhex(header + "061e020d")
    assert decoder.receive(frame[:-1]) is None
    expected = codec.MovitaAlarm(6, 30, 2, 13)
    assert decoder.receive(frame) == expected
    assert decoder.receive(frame + b"\xff") == expected


def test_cb24_header_and_ed_massage():
    decoder = codec.MovitaReplyDecoder()
    assert decoder.receive(bytes.fromhex("a50b0e")) == codec.MovitaMassage(0xA5, 11, 14)
    assert decoder.receive(bytes.fromhex("edfe16000000000006000000000032")) == codec.MovitaMassage(
        2, 3, 3
    )
    assert decoder.receive(bytes.fromhex("e6fe16000000000005")) is None


@pytest.mark.parametrize(
    ("ticks", "timer"),
    [
        (0, 0),
        (1, 1),
        (60_000, 1),
        (60_001, 2),
        (120_000, 2),
        (120_001, 3),
        (180_000, 3),
        (180_001, 0),
    ],
)
def test_f4_timer_slice_and_carry_replacement(ticks, timer):
    frame = (
        bytes.fromhex("f4fe16a1a2a3a4a5a6a7a8a903aa")
        + ticks.to_bytes(4, "little")
        + bytes.fromhex("bbccddee03ff")
    )
    # A different carry is discarded, a short chunk leaves the replacement intact.
    decoder = codec.MovitaReplyDecoder()
    assert decoder.receive(bytes.fromhex("edfe16") + bytes(17)) is None
    assert decoder.receive(frame[:20]) is None
    assert decoder.receive(frame[20:22]) is None
    expected = codec.MovitaMassage(timer, 2, 0xEE)
    assert decoder.receive(frame[20:]) == expected
    assert decoder.receive(frame[:21]) is None
    assert decoder.receive(frame[:22]) == expected
