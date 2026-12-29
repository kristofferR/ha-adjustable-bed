"""BedTech sleeper routing and the explicit connection-test gesture."""

import asyncio
from collections.abc import Awaitable

from ...card import memory_card
from ...const import SIDE_BOTH, SIDE_LEFT, SIDE_RIGHT
from ...profiles.bedtech import AUDIO_ACTIONS
from ...profiles.richmat import Button
from ..entity_specs import ControllerButtonSpec

MEMORY_SAVE_KEYS = frozenset({"program_memory_1", "program_memory_2"})


def memory_save_buttons() -> tuple[ControllerButtonSpec, ...]:
    """Replace the standard saves in place, including saved-position card slots."""
    return tuple(
        ControllerButtonSpec(
            key,
            f"Save memory {slot}",
            lambda ctrl, slot=slot: ctrl.program_memory(slot),
            icon="mdi:content-save",
            translation_key=key,
            cancel_movement=False,
            requires_confirmation=True,
            enforce_confirmation=True,
            confirmed_press_fn=lambda ctrl, slot=slot: ctrl.program_memory_confirmed(slot),
            combine_confirmed=True,
            card=memory_card(slot, save=True),
        )
        for slot, key in enumerate(sorted(MEMORY_SAVE_KEYS), 1)
    )


def app_side(model: str, sleeper: int, action: str) -> str:
    """Resolve app selectors 1..5 to HA sides (Hermes relayCommand #4377)."""
    if sleeper not in range(1, 6):
        raise ValueError("BedTech sleeper must be 1..5")
    if model.endswith("fh"):
        # All FH actions use one receiver. 1/2 are unchanged methods, like 4.
        return {3: SIDE_BOTH, 5: SIDE_RIGHT}.get(sleeper, SIDE_LEFT)
    if sleeper == 3 or (sleeper in (4, 5) and ("foot" in action or action == "stop")):
        return SIDE_BOTH
    return SIDE_LEFT if sleeper in (1, 4) else SIDE_RIGHT


APP_ACTIONS: dict[str, Button] = {
    "headUp": "head_up",
    "headDown": "head_down",
    "footUp": "feet_up",
    "footDown": "feet_down",
    "pillowUp": "pillow_up",
    "pillowDown": "pillow_down",
    "lumbarUp": "lumbar_up",
    "lumbarDown": "lumbar_down",
    "presetFlat": "flat",
    "presetZeroG": "zero_g",
    "presetAntiSnore": "anti_snore",
    "presetTV": "tv",
    "lightToggle": "light_toggle",
    "massageOn": "massage_toggle",
    "massageOff": "massage_off",
    "headMassageUp": "massage_head",
    "headMassageDown": "massage_head_down",
    "footMassageUp": "massage_foot",
    "footMassageDown": "massage_foot_down",
    "massageMode": "massage_mode",
    "massageTimer10": "massage_timer_10",
    "massageTimer20": "massage_timer_20",
}
APP_ACTION_CHOICES = (
    *APP_ACTIONS,
    "memory1",
    "memory1Save",
    "memory2",
    "memory2Save",
    "stop",
    "connectionTest",
    "frameFrontUp",
    "frameFrontDown",
    "frameRearUp",
    "frameRearDown",
    "frameBothUp",
    "frameBothDown",
    *AUDIO_ACTIONS,
)


async def test_movement(send: Awaitable[None]) -> None:
    """Bound the explicit setup test to its two-second refresh window."""
    deadline = asyncio.timeout(2)
    try:
        async with deadline:
            await send
    except TimeoutError:
        if not deadline.expired():
            raise
