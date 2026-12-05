"""Luna's AiDi frame, position feedback and memory preamble."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping

from ...codec import aidi
from ...profiles import luna as app
from ..entity_specs import POSITION_UNIT_DEGREES, PositionNumberSpec, build_position_number_spec
from .frames import LunaFrameController
from .transport import Link


class LunaAidiController(LunaFrameController):
    presets = app.AIDI_RECALL
    extra_presets = (("sleep_aid", "Sleep aid"), ("yoga", "Yoga"))

    def _motor_frames(self, control: str) -> tuple[bytes, bytes]:
        return aidi.fixed(control), aidi.fixed("stop")

    def _heartbeat_frame(self) -> bytes:
        return aidi.fixed("heartbeat")

    async def _recall_or_save(self, key: str) -> None:
        link = self._live()
        cancel = self._coordinator.cancel_command
        await self._send(link, aidi.fixed("stop"), cancel)
        await self._send(link, aidi.fixed(key), cancel, delay_ms=app.AIDI_PRESET_EXTRA_MS)

    async def _preset(self, name: str) -> None:
        if name not in self.presets:
            raise self.not_supported("Preset")
        await self._recall_or_save(name)

    @property
    def memory_slot_count(self) -> int:
        return 2

    async def _memory(self, slot: int, *, save: bool) -> None:
        await self._recall_or_save(f"save_{slot}" if save else f"memory_{slot}")

    @property
    def supports_direct_position_control(self) -> bool:
        return True

    @property
    def supports_combined_position_control(self) -> bool:
        return True

    @property
    def supports_position_feedback(self) -> bool:
        return True

    @property
    def reports_angles(self) -> bool:
        return True

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        return tuple(
            build_position_number_spec(axis, unit=POSITION_UNIT_DEGREES, max_value=app.AIDI_AXIS_LIMITS[axis][1])
            for axis in self.profile.axes
        )

    async def read_positions(self, motor_count: int = 2) -> None:
        await self._send(self._live(), aidi.query(), asyncio.Event(), track=False)

    async def set_motor_position(self, motor: str, position: int) -> None:
        if motor not in self.profile.axes:
            raise self.not_supported("Set motor position")
        axis, maximum = app.AIDI_AXIS_LIMITS[motor]
        link = self._live()
        cancel = self._coordinator.cancel_command
        await self._send(link, aidi.target(axis, 100, max(0, min(maximum, position))), cancel)
        await self._send(link, aidi.query(), cancel, delay_ms=2500, track=False)

    async def set_motor_positions(self, positions: Mapping[str, int]) -> None:
        if not positions.keys() <= set(self.profile.axes):
            raise self.not_supported("Set motor position")
        link = self._live()
        cancel = self._coordinator.cancel_command
        for index, (motor, position) in enumerate(positions.items()):
            axis, maximum = app.AIDI_AXIS_LIMITS[motor]
            frame = aidi.target(axis, 100, max(0, min(maximum, position)))
            delay = 1000 + index * 1200
            await self._send(link, frame, cancel, delay_ms=delay)
            await self._send(link, frame, cancel, delay_ms=delay + 600)
            if cancel.is_set():
                break

    def _receive(self, link: Link, payload: bytes) -> None:
        self.forward_raw_notification(link.rx.uuid if link.rx else link.tx.uuid, payload)
        if (positions := aidi.angles(payload)) is None:
            return
        if self._notify_callback is not None:
            for motor, position in zip(app.AIDI_AXIS_LIMITS, positions, strict=True):
                if motor in self.profile.axes:
                    self._notify_callback(motor, float(position))
