"""Fixed P1 codec literals independent from Home Assistant's service paths."""

import pytest

from custom_components.adjustable_bed.codec import yzm_p1 as wire
from custom_components.adjustable_bed.profiles.yzm_p1 import (
    APPS,
    CISLEEP,
    MINDCLOUD,
    fitting_target,
)


@pytest.mark.parametrize(("frame", "literal"), [
    (APPS[MINDCLOUD].format.lift((20, 10, 20, 10), (15, 9)), "AA0AC7140A140A14140F09"),
    (APPS[MINDCLOUD].format.heat(2, (29, 18)), "AA05C4021D12"),
    (APPS[MINDCLOUD].format.lift((0, 0, 0, 0), voice=True), "AA0AC7000000001412"),
    (APPS[CISLEEP].format.lift((3, 12, 9, 12)), "AA0AC7030C090C1412"),
    (APPS[CISLEEP].format.lift((3, 6, 9, 12)), "AA0AC70306090C1412"),
    (APPS[CISLEEP].format.firmness((40, 40, 25, 20)), "AA08C528281914"),
    (APPS[CISLEEP].format.lift((19, 20, 20, 20), voice=True), "AA0AC7131414141412"),
    (APPS[CISLEEP].format.lift((10, 0, 20, 20), voice=True), "AA0AC70A0014141412"),
    (APPS[CISLEEP].format.lift((20, 20, 17, 6), voice=True), "AA0AC7141411061412"),
    (APPS[CISLEEP].format.firmness((15, 20, 20, 100)), "AA08C50F141464"),
    (APPS[CISLEEP].format.firmness((20, 20, 20, 100)), "AA08C514141464"),
    (APPS[CISLEEP].format.firmness((17, 20, 20, 100)), "AA08C511141464"),
    (APPS[CISLEEP].format.firmness((0, 20, 20, 100)), "AA08C500141464"),
    (APPS[CISLEEP].format.heat(3), "AA05C403"),
    (APPS[CISLEEP].format.mode(8), "AA0AD808000000000000"),
    (APPS[CISLEEP].format.mode(9), "AA0AD809000000000000"),
    (APPS[MINDCLOUD].format.firmness((110, 20, 30, 40)), "AA08C56E141E281412"),
    (APPS[CISLEEP].format.schedule(6, 42, (0, 2, 4, 6)), "AA08D1062A551400"),
    (APPS[MINDCLOUD].format.schedule(6, 35, (0, 4, 6)), "AA08D106235103001412"),
    (APPS[MINDCLOUD].format.schedule(6, 35, ()), "AA08D106230003001412"),
    (APPS[MINDCLOUD].format.schedule(6, 35, (), (26, 12)), "AA08D106230003001A0C"),
    (APPS[MINDCLOUD].format.schedule(23, 45, (), air_fill=True), "AA07C8172D0000001412"),
])
def test_frozen_p1_bytes(frame, literal):
    assert frame == bytes.fromhex(literal)


def test_status_variants_and_short_reports():
    data = bytes.fromhex("BB1431050309060C01000F000000062A410000")
    expected = wire.Lift((3, 6, 9, 12), 1, (6, 42, 65), (0, 15, 0))
    assert wire.parse(data, cisleep=True) == expected
    assert wire.parse(data, cisleep=False) == expected
    assert wire.parse(data[:3] + b"\x04" + data[4:], cisleep=True) is None
    assert wire.parse(data[:3] + b"\x04" + data[4:], cisleep=False) is None
    assert wire.parse(data[:17], cisleep=True) is None
    right = bytes.fromhex("BB1431020000000000480F0100010000000000")
    assert wire.parse(right, cisleep=True) == wire.RightSleep(72, 15, True, True, False)
    assert wire.parse(right, cisleep=False) is None


@pytest.mark.parametrize(("weight", "age", "alternative", "sleep_position", "level"), [
    (39.9, 11, False, 0, 30),
    (40, 12, True, 1, 40),
    (60, 19, False, 2, 55),
    (70, 50, True, 0, 80),
    (80, 51, True, 0, 85),
])
def test_local_fitting_table(weight, age, alternative, sleep_position, level):
    assert fitting_target(weight, age, alternative, sleep_position) == level
