"""Exact Stareep 1.0.6 frames from the accepted FI and MI reports."""

import pytest

from custom_components.adjustable_bed.codec import ff_frame, stareep_mi
from tests.stareep_vectors import FI_106_VECTORS, MI_106_VECTORS


@pytest.mark.parametrize("literal", FI_106_VECTORS)
def test_fi_106_literals(literal: str) -> None:
    frame = bytes.fromhex(literal)
    body = frame[:-2]
    rebuilt = ff_frame.with_sum(body) if body[4] == 1 else ff_frame.with_crc(body)
    assert rebuilt == frame


@pytest.mark.parametrize(("tlvs", "literal"), MI_106_VECTORS)
def test_mi_106_literals(tlvs: tuple[str, ...], literal: str) -> None:
    assert stareep_mi._frame(*(bytes.fromhex(element) for element in tlvs)).hex() == literal
