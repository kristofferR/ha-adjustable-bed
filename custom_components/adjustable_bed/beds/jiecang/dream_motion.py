"""Dream Motion 2.4.3 on the motor layout the owner picks in the app."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ...const import CONF_HAS_LIGHT, CONF_HAS_MASSAGE
from ...errors import BedNotConnectedError
from ...profiles.jiecang import (
    DREAM_MOTION,
    DREAM_MOTION_BRIGHTNESS_REPEATS,
    DREAM_MOTION_DATA_NOTIFY_MS,
    DREAM_MOTION_RESUME,
    Layout,
)
from .motion_app import (
    UNSIDED_LEVELS,
    OwnerLayoutController,
    ToggleLightController,
    select_last_receiver,
)

if TYPE_CHECKING:
    from bleak import BleakClient

    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext
    from ..entity_specs import ControllerButtonSpec
    from .qualified import Receiver


def select_receiver(client: BleakClient, address: str) -> Receiver:
    return select_last_receiver(
        client, address, DREAM_MOTION, address_error="dream_motion_address", gatt_error="dream_motion_gatt",
    )


class DreamMotionController(ToggleLightController, OwnerLayoutController):
    app_profile = DREAM_MOTION
    tap_to_stop_recall = True
    address_error = "dream_motion_address"
    gatt_error = "dream_motion_gatt"
    layout_error = "dream_motion_layout"
    readiness_error = "dream_motion_layout_report"
    key_prefix = "dream_motion"
    data_notify_ms = DREAM_MOTION_DATA_NOTIFY_MS
    resume_queries = DREAM_MOTION_RESUME
    brightness_repeats = DREAM_MOTION_BRIGHTNESS_REPEATS
    # The app's sensor report shows the sensor button only, never the color picker.
    automatic_report_shows_color = False

    def __init__(
        self, coordinator: AdjustableBedCoordinator, layout: Layout, *, light: bool, massage: bool,
    ) -> None:
        super().__init__(coordinator, layout, light=light, massage=massage)
        if layout == "standard_3_split_upper":
            # The alarm screen calls the first level Right, the massage screen Left.
            self.alarm_level_keys = UNSIDED_LEVELS

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        if not self._layout_verified:
            return ()
        return (*super().controller_button_specs, *self._light_button_specs)


async def build_controller(ctx: BuildContext) -> DreamMotionController:
    layout = next((layout for layout in DREAM_MOTION.layouts if layout == ctx.variant), None)
    if layout is None:
        raise BedNotConnectedError("dream_motion_layout")
    return DreamMotionController(
        ctx.coordinator, layout, light=ctx.data.get(CONF_HAS_LIGHT) is True,
        massage=ctx.data.get(CONF_HAS_MASSAGE) is True,
    )
