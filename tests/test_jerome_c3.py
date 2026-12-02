"""Signed literal coverage for the opt-in Jerome C3 iFlex app."""

import pytest

from custom_components.adjustable_bed.profiles.jerome_c3 import JEROME_C3
from custom_components.adjustable_bed.profiles.rize_clarity_ii import RIZE_CLARITY_II
from custom_components.adjustable_bed.profiles.rize_contempo_iii import RIZE_CONTEMPO_III, TEARDOWN
from tests.jerome_c3_vectors import VECTORS


@pytest.mark.parametrize(("field", "action", "literal"), VECTORS, ids=[row[0] for row in VECTORS])
def test_frozen_frames(field, action, literal):
    if action == "activate":
        frame = JEROME_C3.wake[0]
    elif action == "teardown":
        frame = TEARDOWN
    else:
        frame = JEROME_C3.frame(action)
    assert frame == bytes.fromhex(literal), field


def test_catalog_is_exact_and_massage_on_is_app_specific():
    assert len(VECTORS) == 34
    assert set(JEROME_C3.frames) == {action for _, action, _ in VECTORS} - {"activate", "teardown"}
    assert len(JEROME_C3.wake) == 1
    assert JEROME_C3.frames.keys() - RIZE_CONTEMPO_III.frames.keys() == {"massage_on"}
    assert "massage_on" not in RIZE_CLARITY_II.frames
    assert "massage_on" not in (JEROME_C3.execution.hold_controls or ())
