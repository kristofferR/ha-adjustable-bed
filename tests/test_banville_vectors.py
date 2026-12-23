"""BANVILLE SMART CONTROL 0.0.1, com.okin.banvilleco, frozen TX vectors."""

from datetime import datetime, timedelta, timezone

import pytest

from custom_components.adjustable_bed.codec import banville as wire
from custom_components.adjustable_bed.codec import dauphin
from custom_components.adjustable_bed.profiles import dauphin as dauphin_app
from custom_components.adjustable_bed.profiles.banville import PROFILES

NOW = datetime(2026, 12, 2, 19, 37, 49)
VECTORS = (
    ('P1-stop', wire.movement('p1', 0), "05 02 00 00 00 00 00"),
    ('P2-stop', wire.movement('p2', 0), "aa 00 00 01 01 04 00 00 00 00"),
    ('P1-m1up', wire.movement('p1', 1), "05 02 00 00 00 01 00"),
    ('P2-m1up', wire.movement('p2', 1), "aa 00 00 01 01 04 01 00 00 00"),
    ('P1-m1down', wire.movement('p1', 2), "05 02 00 00 00 02 00"),
    ('P2-m1down', wire.movement('p2', 2), "aa 00 00 01 01 04 02 00 00 00"),
    ('P1-m2up', wire.movement('p1', 3), "05 02 00 00 00 04 00"),
    ('P2-m2up', wire.movement('p2', 3), "aa 00 00 01 01 04 04 00 00 00"),
    ('P1-m2down', wire.movement('p1', 4), "05 02 00 00 00 08 00"),
    ('P2-m2down', wire.movement('p2', 4), "aa 00 00 01 01 04 08 00 00 00"),
    ('P1-m1m2up', wire.movement('p1', 5), "05 02 00 00 00 05 00"),
    ('P2-m1m2up', wire.movement('p2', 5), "aa 00 00 01 01 04 05 00 00 00"),
    ('P1-m1m2down', wire.movement('p1', 6), "05 02 00 00 00 0a 00"),
    ('P2-m1m2down', wire.movement('p2', 6), "aa 00 00 01 01 04 0a 00 00 00"),
    ('P1-m3up', wire.movement('p1', 7), "05 02 00 00 00 10 00"),
    ('P2-m3up', wire.movement('p2', 7), "aa 00 00 01 01 04 10 00 00 00"),
    ('P1-m3down', wire.movement('p1', 8), "05 02 00 00 00 20 00"),
    ('P2-m3down', wire.movement('p2', 8), "aa 00 00 01 01 04 20 00 00 00"),
    ('P1-m4up', wire.movement('p1', 9), "05 02 00 00 00 40 00"),
    ('P2-m4up', wire.movement('p2', 9), "aa 00 00 01 01 04 40 00 00 00"),
    ('P1-m4down', wire.movement('p1', 10), "05 02 00 00 00 80 00"),
    ('P2-m4down', wire.movement('p2', 10), "aa 00 00 01 01 04 80 00 00 00"),
    ('P1-m5up', wire.movement('p1', 11), "05 02 40 00 00 00 00"),
    ('P2-m5up', wire.movement('p2', 11), "aa 00 00 01 01 04 00 01 00 00"),
    ('P1-m5down', wire.movement('p1', 12), "05 02 80 00 00 00 00"),
    ('P2-m5down', wire.movement('p2', 12), "aa 00 00 01 01 04 00 02 00 00"),
    ('P1-m3m4up', wire.movement('p1', 13), "05 02 00 00 00 50 00"),
    ('P2-m3m4up', wire.movement('p2', 13), "aa 00 00 01 01 04 50 00 00 00"),
    ('P1-m3m4down', wire.movement('p1', 14), "05 02 00 00 00 a0 00"),
    ('P2-m3m4down', wire.movement('p2', 14), "aa 00 00 01 01 04 a0 00 00 00"),
    ('P1-flat', wire.preset('p1', 'flat'), "05 02 08 00 00 00 00"),
    ('P2-flat', wire.preset('p2', 'flat'), "aa 00 00 01 03 01 09"),
    ('P1-zero', wire.preset('p1', 'zero_g'), "05 02 00 00 10 00 00"),
    ('P2-zero', wire.preset('p2', 'zero_g'), "aa 00 00 01 03 01 01"),
    ('P2-save_zero', wire.preset('p2', 'zero_g', save=True), "aa 00 00 01 05 01 21"),
    ('P1-tv', wire.preset('p1', 'tv'), "05 02 00 00 40 00 00"),
    ('P2-tv', wire.preset('p2', 'tv'), "aa 00 00 01 03 01 03"),
    ('P2-save_tv', wire.preset('p2', 'tv', save=True), "aa 00 00 01 05 01 23"),
    ('P1-antisnore', wire.preset('p1', 'anti_snore'), "05 02 00 00 80 00 00"),
    ('P2-antisnore', wire.preset('p2', 'anti_snore'), "aa 00 00 01 03 01 04"),
    ('P2-save_antisnore', wire.preset('p2', 'anti_snore', save=True), "aa 00 00 01 05 01 24"),
    ('P1-m1m5', wire.preset('p1', 'memory_1'), "05 02 00 01 00 00 00"),
    ('P2-m1m5', wire.preset('p2', 'memory_1'), "aa 00 00 01 03 01 05"),
    ('P2-save_m1m5', wire.preset('p2', 'memory_1', save=True), "aa 00 00 01 05 01 25"),
    ('P1-m2m6', wire.preset('p1', 'memory_2'), "05 02 00 04 00 00 00"),
    ('P2-m2m6', wire.preset('p2', 'memory_2'), "aa 00 00 01 03 01 06"),
    ('P2-save_m2m6', wire.preset('p2', 'memory_2', save=True), "aa 00 00 01 05 01 26"),
    ('P1-checkState', wire.check_state('p1'), "00 b0"),
    ('P1-checkMassage', wire.check_massage('p1'), "00 b0"),
    ('P1-checkAlarm', wire.check_alarm('p1'), "00 c0"),
    ('P1-lightTurnOnOff', wire.light('p1'), "05 02 00 02 00 00 00"),
    ('P1-closeAlarm', wire.alarm('p1', enabled=False), "07 05 00 00 00 00 00 00 00 00"),
    ('P2-checkState', wire.check_state('p2'), "2a 00 00 07 81 00"),
    ('P2-checkMassage', wire.check_massage('p2'), "2a 00 00 02 81 01 03"),
    ('P2-checkAlarm', wire.check_alarm('p2'), "2a 00 00 03 81 01 01"),
    ('P2-checkLight', wire.CHECK_LIGHT, "2a 00 00 04 81 00"),
    ('P2-closeAlarm', wire.alarm('p2', enabled=False), "aa 00 00 03 02 08 01 00 00 00 00 00 00 00"),
    ('P1-timeUp', wire.massage('p1', 'timer', 0), "05 02 00 00 02 00 00"),
    ('P1-waveUp', wire.massage('p1', 'pattern', 0), "05 02 10 00 00 00 00"),
    ('P1-strengFootUp', wire.massage('p1', 'foot', 0), "05 02 00 00 04 00 00"),
    ('P1-strengHeadUp', wire.massage('p1', 'head', 0), "05 02 00 00 08 00 00"),
    ('P2-startup_mfp', wire.check_mfp(1), "2a 00 00 05 81 09 01 ff ff 00 00 22 25 12 4b"),
    ('P2-timeUp-1', wire.massage('p2', 'timer', 1), "aa 00 00 02 01 01 4a"),
    ('P2-timeUp-3', wire.massage('p2', 'timer', 3), "aa 00 00 02 01 01 41"),
    ('P2-waveUp-4', wire.massage('p2', 'pattern', 4), "aa 00 00 02 01 01 42"),
    ('P2-strengFootUp-2', wire.massage('p2', 'foot', 2), "aa 00 00 02 01 01 56"),
    ('P2-strengHeadUp-4', wire.massage('p2', 'head', 4), "aa 00 00 02 01 01 4f"),
    ('P2-light-mode-0', wire.light('p2', wire.LightReport(0, False, (1, 2, 3, 4))), "aa 00 00 04 01 06 00 01 01 02 03 04"),
    ('P2-light-mode-2', wire.light('p2', wire.LightReport(2, True, (4, 3, 2, 1))), "aa 00 00 04 01 06 02 00 04 03 02 01"),
    ('P1-clock-local', wire.clock('p1', NOW), "07 04 7e 0b 02 02 13 25 31"),
    ('P2-clock-positive-fraction', wire.clock('p2', NOW.replace(tzinfo=timezone(timedelta(microseconds=20700000000)))), "aa 00 00 03 01 08 1a 0c 02 03 13 25 31 05"),
    ('P2-clock-negative-fraction', wire.clock('p2', NOW.replace(tzinfo=timezone(timedelta(microseconds=-12600000000)))), "aa 00 00 03 01 08 1a 0c 02 03 13 25 31 fd"),
    ('P1-alarm-M1', wire.alarm('p1', enabled=True, hour=6, minute=42, wake='memory_1', soft=False), "07 05 ff 05 06 2a 00 01 01 00"),
    ('P2-alarm-M2', wire.alarm('p2', enabled=True, hour=22, minute=17, wake='memory_2', soft=True), "aa 00 00 03 02 08 01 ff 06 01 16 11 00 01"),
    ('P2-alarm-massage', wire.alarm('p2', enabled=True, hour=5, minute=35, wake='massage', soft=False), "aa 00 00 03 02 08 01 ff 08 01 05 23 00 00"),
)


@pytest.mark.parametrize(("_name", "actual", "expected"), VECTORS, ids=[row[0] for row in VECTORS])
def test_banville_frozen_transmit_vectors(_name, actual, expected):
    assert actual == bytes.fromhex(expected)


@pytest.mark.parametrize("byte_five", ("00", "01", "ff"))
def test_p2_alarm_does_not_test_byte_five(byte_five):
    data = bytes.fromhex(f"2a 00 00 03 81 {byte_five} 01 80 06 01 16 11 01")
    assert wire.parse_alarm("p2", data, NOW) == wire.AlarmReport(22, 17, 128, 6, 1, 1)
    assert wire.parse_alarm("p2", data[:6] + b"\x02" + data[7:], NOW) is None
    assert wire.parse_alarm("p2", data[:-1], NOW) is None


def test_p1_alarm_normalizes_week_and_empty_enabled_record():
    assert wire.parse_alarm(
        "p1", bytes.fromhex("a5 0c 00 00 7f 05 06 2a 00 01 00"), NOW,
    ) == wire.AlarmReport(6, 42, 0, 5, 1, 0)
    assert wire.parse_alarm(
        "p1", bytes.fromhex("a5 0c 00 00 00 00 00 00 00 01 01"), NOW,
    ) == wire.AlarmReport(19, 37, 0, 0, 0, 0)


@pytest.mark.parametrize(("driver", "frame", "fields"), (
    ("p1", "a6 11", {}),
    ("p1", "a5 0b 00 00 58 02 00 00 00", {"raw_pair_4_5": 600, "massage_timer_index": 2}),
    ("p1", "a5 0b 00 00 11 22 00 00 00 00 00 00 00 00 0e 0f 03 00 00", {
        "raw_pair_4_5": 8721, "massage_timer_index": 15,
        "status_14": 14, "status_15": 15, "mapped_16": 2,
    }),
    ("p1", "a5 0b 00 00 34 12 00 00 00 00 00 00 00 00 40 50 06 00 00", {
        "raw_pair_4_5": 4660, "massage_timer_index": 8,
        "status_14": 64, "status_15": 80, "mapped_16": 3,
    }),
    ("p2", "ea 00 00 07 02 01", {}),
    ("p2", "ea 00 00 07 01", {}),
    ("p2", "ea 00 00 07 02 ff", {}),
    ("p2", "2a 00 00 07 81 09 06 00 08 00 00 0b 00 00 00", {
        "status_6": 6, "status_8": 8, "status_11": 11,
    }),
))
def test_frozen_observer_subset(driver, frame, fields):
    assert wire.state_observers(driver, bytes.fromhex(frame)) == fields


def test_p2_startup_and_accessory_cache_inputs():
    prefix = bytes.fromhex("2a 00 00 05 81 0e")
    assert wire.parse_mfp(prefix + bytes((3, 1, 0, 0, 0, 0, 2))) == (None, 2)
    assert wire.parse_mfp(prefix + bytes((0, 1, 0, 0, 0, 0, 2))) == (1, None)
    assert wire.parse_mfp(prefix + bytes((2, 0, 0, 0, 0, 0, 1))) == (None, None)
    assert wire.parse_mfp(prefix + bytes((1, 1, 0, 0, 0, 0, 1))) == (None, 0)

    light = bytes.fromhex("2a 00 00 04 81 06 02 01 04 03 02 01")
    assert wire.parse_light(light) == (2, True, (4, 3, 2, 1))
    assert wire.parse_light(light[:6] + b"\x04" + light[7:], 0) == (0, True, (4, 3, 2, 1))
    assert wire.parse_light(light[:-1]) is None

    # Mode 4 on the head, mode 2 on the feet, with 600 and 1200 timer ticks.
    massage = bytes.fromhex("2a 00 00 02 81 ff 03 49 58 02 23 b0 04")
    assert wire.parse_massage_p2(massage) == (2, 4, 2, 4, True)
    assert wire.parse_massage_p2(massage[:-1]) is None
    assert wire.parse_massage_p2(massage[:7] + bytes(6)) == (0, 0, 0, 0, False)


def test_massage_observer_active_and_timer_boundaries():
    p1 = bytes.fromhex("a5 0b 00 00 58 02 03 f4 02")
    assert wire.parse_massage_p1(p1) == (2, 3, 3, 3, True)
    assert wire.parse_massage_p1(p1[:4] + bytes(2) + p1[6:]) == (0, 0, 3, 3, False)
    assert wire.parse_massage_p1(p1[:-1]) is None

    p2 = bytes.fromhex("2a 00 00 02 81 ff 03 31")
    assert wire.parse_massage_p2(p2 + bytes((1, 0, 0, 0, 0))) == (0, 0, 0, 0, False)
    assert wire.parse_massage_p2(p2 + bytes((2, 0, 0, 0, 0))) == (1, 3, 0, 1, True)


@pytest.mark.parametrize("driver", ("p1", "p2"))
def test_banville_and_dauphin_are_builds_of_one_driver(driver):
    """The two apps ship identical drivers, so every shared message has to match."""
    for motors, model in ((2, "fjora"), (3, "confort"), (4, "signature"), (5, "duo")):
        ours = {
            axis: (wire.movement(driver, up), wire.movement(driver, up + 1))
            for axis, up in PROFILES[f"{driver}_{motors}"].axes
        }
        assert ours == {
            axis.key: (axis.frame(driver, True), axis.frame(driver, False))
            for axis in dauphin_app.LAYOUTS[model]
        }
    # The bed's record is Monday to Sunday, memory 1, on, 06:30, gentle.
    record = {"p1": "a50c0000ff05061e000101", "p2": "2a000003810101ff0501061e01"}[driver]
    report, state = (
        wire.parse_alarm(driver, bytes.fromhex(record), NOW), dauphin.parse(driver, bytes.fromhex(record))
    )
    assert report is not None and isinstance(state, dauphin.AlarmState)
    assert (report.hour, report.minute, report.week, report.wake, report.is_enabled, report.soft) == (
        state.hour, state.minute, state.days, state.mode, state.enabled, state.soft
    ) == (6, 30, 0xFF, 5, True, 1)
