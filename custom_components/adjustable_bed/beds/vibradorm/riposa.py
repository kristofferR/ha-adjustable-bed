"""riposa remote 1.5: four memories, two fixed positions and saves that ask first."""

from __future__ import annotations

from bleak import BleakClient

from ...errors import invalid
from ...profiles.vibradorm import RIPOSA_PRESETS, RIPOSA_RECALL_MS
from ..catalog_buttons import save_button
from ..entity_specs import ControllerButtonSpec
from .app import VibradormAppController


class RiposaController(VibradormAppController):
    """The VMAT session and frames with this app's own presets and save rules."""

    @property
    def _starting_link(self) -> BleakClient | None:
        """A stop sent after a reconnect must not end the new link's command."""
        return self.client

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return (*super().held_control_options, *RIPOSA_PRESETS)

    def _held_opcode(self, control: str) -> int:
        preset = RIPOSA_PRESETS.get(control)
        return super()._held_opcode(control) if preset is None else preset

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    async def preset_anti_snore(self) -> None:
        await self.hold_control("anti_snore", RIPOSA_RECALL_MS)

    async def preset_zero_g(self) -> None:
        await self.hold_control("zero_g", RIPOSA_RECALL_MS)

    async def preset_memory(self, memory_num: int) -> None:
        if not self.is_memory_slot_recallable(memory_num):
            raise self.not_supported(f"Memory {memory_num}")
        await self.hold_control(f"memory_{memory_num}", RIPOSA_RECALL_MS)

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        """Every save button is a controller button that asks first."""
        return frozenset(range(1, self.memory_slot_count + 1))

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        await super().program_memory(memory_num)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        saves = (
            save_button(
                f"program_memory_{slot}",
                f"Save memory {slot}",
                lambda c, slot=slot: c.program_memory_confirmed(slot),
                requires_confirmation=True,
                enforce_confirmation=True,
            )
            for slot in sorted(self.memory_slots_programmed_by_presets)
        )
        return (*saves, *super().controller_button_specs)
