"""Bounded controls for an owner-confirmed Smartrest Motion Bed receiver."""

from typing import cast

from ...const import BED_TYPE_SMARTREST
from ...profiles import smartrest as app
from ...profiles.keeson_qualified import RECEIVERS, TAP_MS
from ..catalog_buttons import save_button
from ..entity_specs import ControllerButtonSpec, ControllerMotorHoldSpec, MotorControlSpec
from .qualified import QualifiedKeesonController


class SmartrestController(QualifiedKeesonController):
    """One start and release per finite press, plus direct preset controls."""

    receiver = RECEIVERS[BED_TYPE_SMARTREST]
    moves = app.MOVES
    presets = app.PRESETS
    word_order = "big"

    @property
    def supports_clock_sync(self) -> bool:
        return False

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    async def stop_all(self) -> None:
        await self._stop_link(require_completed_release=True)

    move_back_stop = stop_all
    move_legs_stop = stop_all
    move_head_stop = stop_all
    move_feet_stop = stop_all

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return (
            *super().motor_control_specs,
            MotorControlSpec(
                "both", "smartrest_all_sections",
                lambda c: c.hold_control("combined_up", TAP_MS),
                lambda c: c.hold_control("combined_down", TAP_MS),
                lambda c: c.stop_all(),
                hold=ControllerMotorHoldSpec(
                    "combined_up", "combined_down", stop_scope="side",
                    press_hold_ms=None, timed_move=False,
                ),
            ),
        )

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return len(app.MEMORY)

    async def preset_memory(self, memory_num: int) -> None:
        if memory_num not in app.MEMORY:
            raise self.not_supported(f"memory preset {memory_num}")
        await self._send_word(app.MEMORY[memory_num])

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    async def program_memory(self, memory_num: int) -> None:
        if memory_num not in app.SAVE_MEMORY:
            raise self.not_supported(f"programming memory preset {memory_num}")
        await self._send_word(app.SAVE_MEMORY[memory_num])

    @property
    def replaced_standard_button_keys(self) -> frozenset[str]:
        return super().replaced_standard_button_keys | {
            f"program_memory_{slot}" for slot in app.SAVE_MEMORY
        }

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            *super().controller_button_specs,
            save_button(
                "smartrest_program_zero_g", "Save Zero Gravity",
                lambda c: cast(SmartrestController, c)._send_word(app.SAVE_ZERO_G),
                requires_confirmation=True, enforce_confirmation=True,
            ),
            *(
                save_button(
                    f"program_memory_{slot}", f"Save Memory {slot}",
                    lambda c, slot=slot: c.program_memory(slot),
                    requires_confirmation=True, enforce_confirmation=True,
                )
                for slot in app.SAVE_MEMORY
            ),
        )
