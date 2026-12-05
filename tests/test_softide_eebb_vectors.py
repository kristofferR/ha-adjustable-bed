"""Frozen control, device-name and timer literals from A115, A137 and A138."""

import json
from datetime import datetime
from pathlib import Path

import pytest

from custom_components.adjustable_bed.codec import sleep_assistant, softide_eebb

FIXTURES = Path(__file__).parent / "fixtures" / "softide_eebb"


@pytest.mark.parametrize("order", ("A115", "A137", "A138"))
def test_frozen_vectors(order: str) -> None:
    vectors = json.loads((FIXTURES / f"{order}.json").read_text())
    for case, side, key, clock, expected in vectors["control"]:
        frame = bytes.fromhex(expected)
        assert sleep_assistant.aa_key(key) != frame, case
        assert softide_eebb.control(side, key, datetime.fromisoformat(clock)) == frame, case
    for case, name, expected in vectors.get("rename", ()):
        assert softide_eebb.rename(name) == bytes.fromhex(expected), case
    for case, reply, minutes in vectors["feedback"]:
        assert softide_eebb.timer_minutes(bytes.fromhex(reply)) == minutes, case
