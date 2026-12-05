"""Exact MI codec vectors from the accepted Stareep 1.0.6 report."""

import pytest

from custom_components.adjustable_bed.codec import stareep_mi
from tests.stareep_vectors import MI_106_VECTORS


@pytest.mark.parametrize(("tlvs", "literal"), MI_106_VECTORS)
def test_mi_106_literals(tlvs: tuple[str, ...], literal: str) -> None:
    assert stareep_mi._frame(*(bytes.fromhex(element) for element in tlvs)).hex() == literal
