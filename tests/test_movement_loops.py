"""Loops that raise and lower a section until Stop are movements, not massage.

The apps draw them on the motor page with the raised section, under names like "FULL
CYCLE" or "head circulation", next to a massage page of their own.
"""

from __future__ import annotations

import pytest

from custom_components.adjustable_bed.card import CARD_PRESETS
from tests.test_lost_release import connected_bed

# Group 5 of the shared frame, and type 3's own whole-bed loop.
LOOPS = {
    *(bytes.fromhex(f"ffffffff05000500{code}") for code in ("e3", "e4", "e5", "e6", "e8")),
    bytes.fromhex("ffffffff05000000e7"),
}
# One scenario per controller that has them as its own buttons.
SCENARIOS = ("bedsense", "bedsense:bedsense_1", "bedsense:bedsense_4", "qms_trimix", "electrobed:w3", "motion_bed:s4_n")


@pytest.mark.parametrize("scenario_id", SCENARIOS)
async def test_a_loop_is_a_one_touch_movement(scenario_id: str) -> None:
    async with connected_bed(scenario_id) as (controller, client, _scheduler):
        sent: list[bytes] = []
        deliver = client.write_gatt_char

        async def write(char, data, response=None) -> None:
            sent.append(bytes(data))
            await deliver(char, data, response)

        client.write_gatt_char = write
        found = 0
        for spec in controller.controller_button_specs:
            if spec.requires_confirmation or not controller.controller_button_available(spec.key):
                continue
            sent.clear()
            await spec.press_fn(controller)
            loop = any(frame[:9] in LOOPS for frame in sent)
            assert loop == spec.name.endswith("movement loop"), (spec.key, spec.name)
            if loop:
                found += 1
                assert spec.card == CARD_PRESETS and spec.invalidates_position
        assert found >= 3
