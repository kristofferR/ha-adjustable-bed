"""Literal iPhone commands for 云智眠3.0 and 乐德飞翼."""

from __future__ import annotations

import pytest

from custom_components.adjustable_bed.codec import ldfy, yzm_p1
from custom_components.adjustable_bed.profiles.yzm_p1 import APPS, LDFY, YUNZHIMIAN

YUN = APPS[YUNZHIMIAN].format
FLY = APPS[LDFY].format


@pytest.mark.parametrize(("frame", "literal"), [
    (YUN.lift((11, 2, 11, 4)), "AA0AC70B020B041412"),
    (YUN.lift((5, 0, 3, 0), tail=(20, 20)), "AA0AC7050003001414"),
    (YUN.firmness((37, 5, 0, 0)), "AA08C525050000"),
    (YUN.heat(1), "AA05C401"),
    (YUN.mode(4), "AA0AD804000000000000"),
    (YUN.schedule(22, 30, (0, 2, 6), air_fill=True), "AA07C8161E450000"),
    (YUN.schedule(22, 30, (), air_fill=True), "AA07C8161E000000"),
    (yzm_p1.mode_time(False, 22, 5, 6, 15), "0B0A581605060FFFFFFFFF"),
    (yzm_p1.mode_time(True, 22, 5, 6, 15), "0B0A58FFFFFFFF1605060F"),
    (yzm_p1.snore((3, 8, 180), (7, 8, 3600)), "0B0A1E030800B407080E10"),
    (yzm_p1.snore((7, 0, 180)), "0B0A1E070000B4070000B4"),
    (FLY.lift((10, 2, 10, 2)), "AA0AC70A020A021414"),
    (FLY.firmness((65, 15, 15, 15)), "AA08C5410F0F0F"),
    (FLY.schedule(6, 30, (0, 6), level=3), "AA08D1061E410300"),
    (FLY.schedule(6, 30, tuple(range(7)), level=5), "AA08D1061E7F0500"),
    (FLY.schedule(6, 30, (), level=7), "AA08D1061E000700"),
    (ldfy.STOP, "07064F01010101"),
    (ldfy.snore_level(7), "AA08D307000000000000"),
    (ldfy.indexed(1, ldfy.INDEXED_STOP), "0101010000000000"),
    (ldfy.indexed(2, ldfy.position(2, 20)), "02010B014C040000"),
    (ldfy.indexed(2, ldfy.preset("flat", "all")), "0201110100000000"),
    (ldfy.indexed(2, ldfy.preset("tv", "all")), "0201020300000000"),
    (ldfy.indexed(2, ldfy.preset("reading", "right")), "0201330300000000"),
    (ldfy.indexed(2, ldfy.firmness((25, 40, 45, 55))), "0207061719282D37"),
    (ldfy.lift((7, 10, 7, 10)), "090818070A070A1414"),
    (yzm_p1.snore((3, 2, 540)), "0B0A1E0302021C0302021C"),
])
def test_direct_frames(frame, literal):
    assert frame == bytes.fromhex(literal)


def test_index_includes_the_intermediate_256():
    assert ldfy.advance(255) == 256
    assert ldfy.indexed(256, ldfy.position(0, 0)).hex() == "010001030100000000"
    assert ldfy.advance(256) == 1
