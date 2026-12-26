"""Avanti Motion 1.2.9 on a single, owner-selected Bluetooth receiver."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from ...codec import jiecang as codec
from ...command_scheduler import note_frame_skipped
from ...errors import BedNotConnectedError, invalid
from ...profiles.jiecang import (
    AVANTI_DATA_NOTIFY_MS,
    AVANTI_MODELS,
    AVANTI_MOTION,
    AVANTI_PICKER_DELAY_MS,
    AVANTI_RESUME,
    QUERY_LIGHT,
    AvantiModel,
    wake_schedule,
)
from ...state_keys import (
    AUTOMATIC_LIGHT,
    LIGHT_LEVEL,
    LIGHT_TIMER_OPTION,
    UNDER_BED_LIGHTS_ON,
    UNDER_BED_LIGHTS_RGB,
)
from ..entity_specs import ControllerButtonSpec
from .motion_app import ToggleLightController, select_last_receiver, snap_timer

if TYPE_CHECKING:
    from bleak import BleakClient

    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext
    from .qualified import Receiver


def select_avanti_receiver(client: BleakClient, address: str) -> Receiver:
    return select_last_receiver(
        client, address, AVANTI_MOTION, address_error="avanti_address", gatt_error="avanti_gatt",
    )


class AvantiController(ToggleLightController):
    app_profile = AVANTI_MOTION
    tap_to_stop_recall = True
    address_error = "avanti_address"
    gatt_error = "avanti_gatt"
    layout_error = "avanti_model"
    readiness_error = "avanti_layout_report"
    key_prefix = "avanti"
    data_notify_ms = AVANTI_DATA_NOTIFY_MS
    resume_queries = AVANTI_RESUME

    def __init__(self, coordinator: AdjustableBedCoordinator, model: AvantiModel) -> None:
        super().__init__(coordinator, model.layout, light=model.light, massage=model.massage)
        self.model = model
        self._power_revision = 0
        self._picker_suppressed = False

    def _reset_reports(self) -> None:
        super()._reset_reports()
        self._picker_suppressed = False

    @property
    def supports_wake_routine(self) -> bool:
        return self._layout_verified

    async def execute_wake_routine(self, *, preset: str, head_level: int = 0, foot_level: int = 0) -> None:
        wake = next((action for action in codec.WAKE_CODES if action == preset and action != "yoga"), None)
        if wake is None:
            raise invalid("neomotion_preset")
        schedule = wake_schedule(self.profile, self._configured_layout, wake, head_level, foot_level)
        session = self._live()
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        start = loop.time()
        remaining = 0

        def started() -> None:
            nonlocal remaining
            remaining = 3

        try:
            for offset, frame in schedule:
                if await self._pause(offset - (loop.time() - start) * 1000, cancel):
                    note_frame_skipped()
                    return
                if frame == codec.SHORT_RELEASE:
                    await self._release(session, frame, 0, None)
                    remaining -= 1
                elif not await self._write(session, frame, cancel, on_submit=started if offset < 800 else None):
                    return
        finally:
            if remaining:
                releases = tuple((30 * i, codec.SHORT_RELEASE) for i in range(remaining))
                await self._release_schedule(session, releases, loop.time(), None)

    async def stop_wake_routine(self) -> None:
        await self.write_command(codec.massage_stop())

    def _picker_allowed(self, capabilities: codec.Capabilities) -> bool:
        # 0E tests the selected model, not a light capability bit.
        self._picker_suppressed = not self.model.human
        return self.model.human

    def _update_light(self, report: codec.Notification) -> None:
        if self.model.human and (report.capabilities or report.automatic_light is not None):
            self._human_visible = True
            if report.automatic_light is not None:
                self._human_reported = True
                self._human = report.automatic_light == 0
                self.forward_controller_state_updates(AUTOMATIC_LIGHT(self._human))
        if rgb := report.rgb:
            if not self._picker_suppressed:
                self._color_visible = True
            if (snapped := snap_timer(rgb)) is not None:
                self._rgb = snapped
                self._light_on = rgb.on
                self._publish_rgb(self._rgb)
        elif report.legacy_light is not None:
            self._power_revision += 1
            self._light_on = report.legacy_light
            self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(self._light_on))

    @property
    def supports_light_color_control(self) -> bool:
        return self.supports_lights and self._color_visible

    async def _write_picker(self, rgb: codec.RGBState, *, repeats: int = 0) -> None:
        session = self._live()
        if repeats and await self._pause(AVANTI_PICKER_DELAY_MS, self._coordinator.cancel_command):
            note_frame_skipped()
            return
        if not self._current(session) or not self.supports_light_color_control:
            raise invalid("neomotion_light_state")
        previous = self._rgb
        power_revision = self._power_revision

        def written() -> None:
            # A power-only report supersedes only the power part of this write.
            if self._current(session) and self._rgb is previous:
                self._rgb = rgb
                if self._power_revision == power_revision:
                    self._light_on = True

        def current() -> bool:
            return self._current(session) and self._rgb is rgb

        picker = (
            UNDER_BED_LIGHTS_RGB((rgb.red, rgb.green, rgb.blue)),
            LIGHT_LEVEL(rgb.brightness),
            LIGHT_TIMER_OPTION(str(rgb.seconds)),
        )
        # Publish a single coherent update even when a power report won the race.
        with (
            self.sent_state(
                UNDER_BED_LIGHTS_ON(True), *picker,
                is_current=lambda: current() and self._power_revision == power_revision,
            ),
            self.sent_state(
                *picker, is_current=lambda: current() and self._power_revision != power_revision,
            ),
        ):
            await self._write(
                session, self._rgb_frame(rgb), self._coordinator.cancel_command, on_written=written,
            )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        if not self._layout_verified:
            return ()
        buttons = list(super().controller_button_specs)
        buttons.append(ControllerButtonSpec(
            "avanti_refresh_light", "Refresh light settings", lambda c: c.write_command(QUERY_LIGHT),
            translation_key="avanti_refresh_light", diagnostic=True, cancel_movement=False,
        ))
        return (*buttons, *self._light_button_specs)


async def build_controller(ctx: BuildContext) -> AvantiController:
    model = AVANTI_MODELS.get(ctx.variant or "")
    if model is None:
        raise BedNotConnectedError("avanti_model")
    return AvantiController(ctx.coordinator, model)
