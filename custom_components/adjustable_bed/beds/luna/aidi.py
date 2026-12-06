"""Luna's AiDi frame, position feedback, memory preamble and angle presets."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING

from ...codec import aidi
from ...profiles import luna as app
from ..entity_specs import POSITION_UNIT_DEGREES, PositionNumberSpec, build_position_number_spec
from .frames import LunaFrameController
from .transport import Link

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator


class LunaAidiController(LunaFrameController):
    presets = (*app.AIDI_RECALL, *app.AIDI_ANGLE_PRESETS)
    extra_presets = (("sleep_aid", "Sleep aid"), ("yoga", "Yoga"), ("pregnancy", "Pregnancy"))

    def __init__(self, coordinator: AdjustableBedCoordinator, route: app.Route) -> None:
        super().__init__(coordinator, route)
        # The app remembers an angle preset as the active mode until another preset runs.
        self._angle_mode = False

    @property
    def persisted_app_state(self) -> Mapping[str, bool]:
        return {"angle_mode": self._angle_mode}

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        self._angle_mode = state.get("angle_mode") is True

    def _set_angle_mode(self, active: bool) -> None:
        if self._angle_mode != active:
            self._angle_mode = active
            self._coordinator.save_app_state(self)

    def _motor_frames(self, control: str) -> tuple[bytes, bytes]:
        return aidi.fixed(control), aidi.fixed("stop")

    def _heartbeat_frame(self) -> bytes:
        return aidi.fixed("heartbeat")

    async def _recall_or_save(self, key: str) -> None:
        link = self._live()
        cancel = self._coordinator.cancel_command
        await self._send(link, aidi.fixed("stop"), cancel)
        await self._send(link, aidi.fixed(key), cancel, delay_ms=app.AIDI_PRESET_EXTRA_MS)

    async def _angle_steps(self, link: Link, steps: Iterable[tuple[str, int, int]], start_ms: int) -> None:
        """Send each motor's angle target twice, then the next motor's, with no release."""
        cancel = self._coordinator.cancel_command
        for index, (motor, angle, speed) in enumerate(steps):
            axis, angle = app.aidi_axis(motor, angle)
            frame = aidi.target(axis, speed, angle)
            delay = start_ms + index * app.AIDI_ANGLE_STEP_MS
            await self._send(link, frame, cancel, delay_ms=delay)
            await self._send(link, frame, cancel, delay_ms=delay + app.AIDI_ANGLE_REPEAT_MS)
            if cancel.is_set():
                break

    async def _preset(self, name: str) -> None:
        if name not in self.presets:
            raise self.not_supported("Preset")
        link = self._live()
        angle_flat = name == "flat" and self._angle_mode
        self._set_angle_mode(name in app.AIDI_ANGLE_PRESETS)
        if (steps := app.AIDI_ANGLE_PRESETS.get(name)) is not None:
            await self._angle_steps(link, steps, app.AIDI_ANGLE_START_MS)
        elif angle_flat:
            await self._angle_steps(link, app.AIDI_ANGLE_FLAT, 0)
        else:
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
        axis, angle = app.aidi_axis(motor, position)
        link = self._live()
        cancel = self._coordinator.cancel_command
        await self._send(link, aidi.target(axis, app.AIDI_ANGLE_SPEED, angle), cancel)
        await self._send(link, aidi.query(), cancel, delay_ms=2500, track=False)

    async def set_motor_positions(self, positions: Mapping[str, int]) -> None:
        if not positions.keys() <= set(self.profile.axes):
            raise self.not_supported("Set motor position")
        await self._angle_steps(
            self._live(), ((motor, position, app.AIDI_ANGLE_SPEED) for motor, position in positions.items()),
            app.AIDI_ANGLE_START_MS,
        )

    def _receive(self, link: Link, payload: bytes) -> None:
        self.forward_raw_notification(link.rx.uuid if link.rx else link.tx.uuid, payload)
        if (positions := aidi.angles(payload)) is None:
            return
        if self._notify_callback is not None:
            for motor, position in zip(app.AIDI_AXIS_LIMITS, positions, strict=True):
                if motor in self.profile.axes:
                    self._notify_callback(motor, float(position))
