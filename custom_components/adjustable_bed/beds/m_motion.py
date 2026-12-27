"""M-Motion Bed: the INNOVA Sleep System keys, and three saved positions with a name."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import TYPE_CHECKING

from ..codec import innova_sleep as codec
from ..const import BED_TYPE_M_MOTION, CONF_PRODUCT_TYPE
from ..errors import BedNotConnectedError
from ..profiles import m_motion as app
from .innova_sleep import InnovaSleepController

if TYPE_CHECKING:
    from ..alarm import AlarmCapability, AlarmRequest
    from .builder import BuildContext


class MMotionController(InnovaSleepController):
    """Every repeat of a held key carries one counter, and a release sends one STOP."""

    bed_type = BED_TYPE_M_MOTION
    gatt_error_key = "m_motion_receiver"
    refresh_ms = app.REFRESH_MS
    release_ms = app.RELEASE_MS
    save_frames = app.SAVE_FRAMES
    stop_times_ms = (0,)
    most_stops = 1
    alarm_step_ms = app.ALARM_STEP_MS
    alarm_read_ms = app.ALARM_READ_MS

    def _key(self, opcode: int) -> bytes:
        return codec.key(opcode, self._counter.take())

    def _data_counter(self) -> int:
        return self._counter.take()

    def _receive_alarm(self, data: bytes) -> None:
        if len(data) >= 13 and data[5] == 0x60:  # This app checks more than INNOVA's.
            super()._receive_alarm(data)

    # Presets

    @property
    def preset_button_names(self) -> Mapping[str, str]:
        return {"preset_memory_3": "Memory 3 / Lounger"}

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    supports_preset_tv = supports_preset_anti_snore = supports_preset_zero_g

    async def preset_zero_g(self) -> None:
        await self.press("zero_g")

    async def preset_tv(self) -> None:
        await self.press("tv")

    async def preset_anti_snore(self) -> None:
        await self.press("anti_snore")

    async def massage_mode_step(self) -> None:
        await self.press("massage_mode")

    # Alarm

    @property
    def alarm_capability(self) -> AlarmCapability:
        # The app can store an alarm that neither moves nor massages, so ask for "none".
        return replace(super().alarm_capability, requires_wake_action=True)

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        """The app accepts every combination, also none at all."""


async def build_controller(ctx: BuildContext) -> MMotionController:
    bed = app.LAYOUTS.get(str(ctx.data.get(CONF_PRODUCT_TYPE)))
    if bed is None:
        raise BedNotConnectedError("m_motion_layout")
    return MMotionController(ctx.coordinator, bed)
