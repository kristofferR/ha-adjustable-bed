"""Shared mattress capabilities. Neither app controls adjustable base motors."""

import asyncio
from typing import Any

from ...command_scheduler import note_frame_skipped
from ..base import BedController
from ..entity_specs import MotorControlSpec


class MattressController(BedController):
    @property
    def requires_notification_channel(self) -> bool:
        return True

    def _format_command_trace_payload(self, command: bytes) -> dict[str, Any] | None:
        return None

    @property
    def supports_motor_control(self) -> bool:
        return False

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def supports_stop_all(self) -> bool:
        return False

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return ()

    async def stop_all(self) -> None:
        """Cancellation only. Feature-specific stops are separate actions."""

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._unsupported()

    async def _unsupported(self, memory_num: int | None = None) -> None:
        note_frame_skipped()
        raise self.not_supported("adjustable base motors or position presets")

    move_head_up = move_head_down = move_head_stop = _unsupported
    move_back_up = move_back_down = move_back_stop = _unsupported
    move_legs_up = move_legs_down = move_legs_stop = _unsupported
    move_feet_up = move_feet_down = move_feet_stop = _unsupported
    preset_memory = program_memory = _unsupported

    async def preset_flat(self) -> None:
        await self._unsupported()
