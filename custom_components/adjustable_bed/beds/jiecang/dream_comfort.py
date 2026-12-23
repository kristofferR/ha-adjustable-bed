"""Dream Comfort 1.0.0 on the motor layout the owner picks in the app."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, cast

from ...const import CONF_HAS_LIGHT, CONF_HAS_MASSAGE
from ...errors import BedNotConnectedError
from ...profiles.jiecang import (
    DREAM_COMFORT,
    DREAM_COMFORT_DATA_NOTIFY_MS,
    DREAM_COMFORT_DIVIDED_MASSAGE,
    DREAM_COMFORT_RECALL,
    DREAM_COMFORT_RECALL_PRESS_MS,
    DREAM_COMFORT_RESUME,
    Layout,
    Tap,
    is_bilateral,
    memory_command,
    preset_command,
)
from .motion_app import UNSIDED_LEVELS, OwnerLayoutController, select_last_receiver

if TYPE_CHECKING:
    from bleak import BleakClient

    from ...codec import jiecang as codec
    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext
    from ..entity_specs import ControllerButtonSpec
    from .qualified import Receiver


def select_receiver(client: BleakClient, address: str) -> Receiver:
    return select_last_receiver(
        client, address, DREAM_COMFORT, address_error="dream_comfort_address", gatt_error="dream_comfort_gatt",
    )


class DreamComfortController(OwnerLayoutController):
    app_profile = DREAM_COMFORT
    address_error = "dream_comfort_address"
    gatt_error = "dream_comfort_gatt"
    layout_error = "dream_comfort_layout"
    readiness_error = "dream_comfort_layout_report"
    key_prefix = "dream_comfort"
    data_notify_ms = DREAM_COMFORT_DATA_NOTIFY_MS
    resume_queries = DREAM_COMFORT_RESUME

    _color_confirmed = False
    """The bed passed the app's color test, so a light that is off keeps its color controls."""

    def __init__(
        self, coordinator: AdjustableBedCoordinator, layout: Layout, *, light: bool, massage: bool,
    ) -> None:
        super().__init__(coordinator, layout, light=light, massage=massage)
        if layout == "standard_3_split_upper" or is_bilateral(layout):
            # The alarm screen calls the first level Right, the massage screen Left.
            self.alarm_level_keys = UNSIDED_LEVELS

    # Presets and memory recall

    @property
    def held_control_options(self) -> tuple[str, ...]:
        # The alarm offers the same positions as the buttons.
        return self._alarm_actions

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self._live()
        if control not in self.held_control_options:
            raise self.not_supported(f"holding {control}")
        self.validate_hold_control(control, duration_ms)
        if control.startswith("memory_"):
            frame = memory_command(self.profile, int(control[-1]))
        else:
            frame = preset_command(self._configured_layout, cast("codec.Preset", control))
        await self._hold_frame(frame, DREAM_COMFORT_RECALL, duration_ms)

    async def _preset(self, preset: codec.Preset) -> None:
        await self.hold_control(preset, DREAM_COMFORT_RECALL_PRESS_MS)

    async def preset_memory(self, memory_num: int) -> None:
        await self.hold_control(f"memory_{memory_num}", DREAM_COMFORT_RECALL_PRESS_MS)

    # Light

    def _reset_reports(self) -> None:
        super()._reset_reports()
        self._color_confirmed = False

    def _update_light(self, report: codec.Notification) -> None:
        if report.capabilities is not None:
            self._color_confirmed = report.capabilities.light_config
        # 53 also carries the state of the app's person button, whose effect is not known. It gets no control.
        super()._update_light(replace(report, automatic_light=None))
        self._human_visible = False
        self._color_visible |= report.automatic_light is not None
        redrawn_off = report.legacy_light is False or (report.reapply_layout and self._light_on is False)
        if redrawn_off and not self._color_confirmed:
            self._color_visible = False

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        if not self._layout_verified:
            return ()
        return (*super().controller_button_specs, *self._light_button_specs)

    # Massage

    def _massage_tap(self, *, divided: bool) -> Tap:
        return DREAM_COMFORT_DIVIDED_MASSAGE if divided else Tap()


async def build_controller(ctx: BuildContext) -> DreamComfortController:
    layout = next((layout for layout in DREAM_COMFORT.layouts if layout == ctx.variant), None)
    if layout is None:
        raise BedNotConnectedError("dream_comfort_layout")
    return DreamComfortController(
        ctx.coordinator, layout, light=ctx.data.get(CONF_HAS_LIGHT) is True,
        massage=ctx.data.get(CONF_HAS_MASSAGE) is True,
    )
