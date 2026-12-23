"""Light, massage and clock from the ``05``/``06`` status replies, for apps without RGB lighting."""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from homeassistant.util import dt as dt_util

from ...codec import jiecang as codec
from ...state_keys import UNDER_BED_LIGHTS_ON, massage_intensity
from .qualified import QualifiedJiecangController, _Session

if TYPE_CHECKING:
    from collections.abc import Mapping

    from ...coordinator import AdjustableBedCoordinator
    from ...profiles.jiecang import JiecangProfile, Layout
    from ..base import BedController


@dataclass(slots=True)
class AccessorySession(_Session):
    light: bool | None = None
    massage_reports: dict[str, int] = field(default_factory=dict)
    clock_requested: bool = False


class AccessoryController[SessionT: AccessorySession](QualifiedJiecangController[SessionT]):
    """Duroflex Wave and Dream Relax."""

    def __init__(
        self, coordinator: AdjustableBedCoordinator, profile: JiecangProfile, layout: Layout,
        session_type: type[SessionT], *, has_light: bool, has_massage: bool,
        massage_zones: Mapping[str, codec.MassageZone],
    ) -> None:
        super().__init__(coordinator, profile, layout, session_type)
        self._has_light = has_light
        self._has_massage = has_massage
        self._massage_zones = massage_zones
        """The bed's two zones, in the order the status reply reports them."""

    def _on_report(self, session: SessionT, report: codec.Notification) -> None:
        if report.clock_requested:
            session.clock_requested = True
            if session.admitted:
                self._coordinator.hass.async_create_task(self._answer_clock(session))
        if self._has_light and report.legacy_light is not None:
            session.light = report.legacy_light
            self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(session.light))
        if self._has_massage:
            for zone, value in zip(self._massage_zones, (report.massage_back, report.massage_legs), strict=True):
                if value is not None:
                    session.massage_reports[zone] = session.massage_reports.get(zone, 0) + 1
                    self.forward_controller_state_updates(
                        massage_intensity(zone)(self.profile.massage_levels.index(value))
                    )

    async def _answer_clock(self, session: SessionT) -> None:
        async def send(controller: BedController) -> None:
            if controller is self and self._current(session):
                await self.sync_clock()

        await self._coordinator.async_execute_controller_command(
            send, cancel_running=False, read_positions_after_operation=False,
            admit_if=lambda: self._current(session),
        )

    async def sync_clock(self) -> None:
        await self.write_command(codec.clock(dt_util.now()))

    async def move_head_up(self) -> None:
        await self._move_axis("head" if "head" in self.profile.layouts[self._configured_layout] else "back", True)

    async def move_head_down(self) -> None:
        await self._move_axis("head" if "head" in self.profile.layouts[self._configured_layout] else "back", False)

    @property
    def supports_lights(self) -> bool:
        return self._layout_verified and self._has_light

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.supports_lights

    @property
    def supports_light_state_feedback(self) -> bool:
        return self.supports_lights

    @property
    def publishes_rgb_light_state(self) -> bool:
        return True

    async def lights_toggle(self) -> None:
        if not self.supports_lights:
            raise self.not_supported("under-bed light")
        session = self._live()
        target = None if session.light is None else not session.light
        # On/off needs a fresh report before another relative write.
        session.light = None
        with self.sent_state(
            UNDER_BED_LIGHTS_ON(target),
            is_current=lambda: self._current(session) and session.light is None,
        ):
            await self._tap(codec.light_toggle(), self.profile.recall)

    async def _set_light(self, enabled: bool) -> None:
        light = self._live().light
        if light is None:
            raise self.not_supported("light on/off without receiver state")
        if light != enabled:
            await self.lights_toggle()

    async def lights_on(self) -> None:
        await self._set_light(True)

    async def lights_off(self) -> None:
        await self._set_light(False)

    @property
    def supports_massage(self) -> bool:
        return self._layout_verified and self._has_massage

    @property
    def supports_massage_intensity_control(self) -> bool:
        return self.supports_massage

    supports_massage_off_control = supports_massage_mode_step_control = supports_massage_intensity_control

    @property
    def massage_intensity_max(self) -> int:
        return len(self.profile.massage_levels) - 1

    @property
    def massage_intensity_zones(self) -> list[str]:
        return list(self._massage_zones)

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if not self.supports_massage or zone not in self.massage_intensity_zones:
            raise self.not_supported("massage zone")
        if not 0 <= level <= self.massage_intensity_max:
            raise self.not_supported("massage level")
        frame = codec.massage(self._massage_zones[zone], self.profile.massage_levels[level])
        await self._write_massage_levels(frame, {zone: level})

    async def _write_massage_levels(self, frame: bytes, levels: dict[str, int]) -> None:
        session = self._live()
        with ExitStack() as updates:
            for zone, level in levels.items():
                reports = session.massage_reports.get(zone, 0)
                updates.enter_context(self.sent_state(
                    massage_intensity(zone)(level),
                    is_current=lambda zone=zone, reports=reports: (
                        self._current(session) and session.massage_reports.get(zone, 0) == reports
                    ),
                ))
            await self.write_command(frame)

    async def massage_mode_step(self) -> None:
        if not self.supports_massage:
            raise self.not_supported("massage")
        await self.write_command(codec.massage_mode())

    async def massage_off(self) -> None:
        if not self.supports_massage:
            raise self.not_supported("massage")
        await self._write_massage_levels(
            codec.massage_stop(), dict.fromkeys(self.massage_intensity_zones, 0),
        )
