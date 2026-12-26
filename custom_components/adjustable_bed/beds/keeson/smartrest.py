"""Bounded controls for an owner-confirmed Smartrest Motion Bed receiver."""

import asyncio
from datetime import timedelta
from typing import cast

from homeassistant.util import dt as dt_util

from ...card import CARD_PRESETS
from ...codec import keeson as codec
from ...command_scheduler import note_frame_skipped
from ...const import BED_TYPE_SMARTREST
from ...execution import ExecutionCapabilities
from ...profiles import smartrest as app
from ...profiles.keeson_qualified import RECEIVERS, TAP_MS
from ..catalog_buttons import PRESET_KEY, save_button
from ..entity_specs import ControllerButtonSpec, ControllerMotorHoldSpec, MotorControlSpec
from .qualified import QualifiedPresetStopController


class SmartrestController(QualifiedPresetStopController):
    """One start and release per finite press, plus direct preset controls."""

    receiver = RECEIVERS[BED_TYPE_SMARTREST]
    moves = app.MOVES
    presets = app.PRESETS
    word_order = "big"

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    @property
    def supports_clock_sync(self) -> bool:
        return False

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    def _recalls_word(self, word: int) -> bool:
        return word in app.MEMORY.values() or super()._recalls_word(word)

    async def stop_all(self) -> None:
        if not self._position_may_run:
            await self._stop_link(require_completed_release=True)
            return
        link = self._connection()
        frame = self._control_frame(app.MOVES["back_up"])
        await self._press_then_stop(
            lambda: self._write(link, frame, asyncio.Event(), cleanup=True),
            lambda: self._release_movement(link, track=True),
            repeat=False,
            interval_s=0.2,
        )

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

    async def smart_sleep(self) -> None:
        now = dt_util.now()
        # The app adds 40 elapsed minutes, so a clock change between keeps the gap.
        later = dt_util.as_local(dt_util.as_utc(now) + timedelta(minutes=app.SMART_SLEEP_MINUTES))
        await self.write_command(codec.ea_clock(now, later.time(), app.SMART_SLEEP_OPTIONS))
        try:
            await asyncio.sleep(app.SMART_SLEEP_RECALL_S)
        except asyncio.CancelledError:
            note_frame_skipped()
            raise
        await self._preset("zero_g")

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            *super().controller_button_specs,
            # "Smart sleep" names a sleep-tracking extra elsewhere; here it is a preset.
            ControllerButtonSpec(
                "smartrest_smart_sleep", "Smart sleep",
                lambda c: cast(SmartrestController, c).smart_sleep(),
                translation_key=PRESET_KEY, translation_placeholders={"action": "Smart sleep"},
                card=CARD_PRESETS, invalidates_position=True,
            ),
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
