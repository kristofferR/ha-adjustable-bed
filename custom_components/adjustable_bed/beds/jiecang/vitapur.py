"""Vitapur RisePro 1.0.1 on the motor layout the owner picks in the app."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ...card import CARD_PRESETS
from ...codec import jiecang as codec
from ...const import CONF_HAS_LIGHT, CONF_HAS_MASSAGE
from ...errors import BedNotConnectedError
from ...profiles.jiecang import (
    VITAPUR,
    VITAPUR_DATA_NOTIFY_MS,
    VITAPUR_DIVIDED_MASSAGE,
    VITAPUR_RESUME,
    VITAPUR_SLEEP,
    VITAPUR_WAKE_UP,
    Layout,
    Tap,
    is_bilateral,
)
from ...state_keys import AUTOMATIC_LIGHT, UNDER_BED_LIGHTS_ON
from ..base import require_controller
from ..entity_specs import ControllerButtonSpec
from .motion_app import RIGHT_LEFT_LEVELS, MotionAppController, select_last_receiver, snap_timer

if TYPE_CHECKING:
    from bleak import BleakClient

    from ...alarm import AlarmRequest
    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext
    from .qualified import Receiver


def select_receiver(client: BleakClient, address: str) -> Receiver:
    return select_last_receiver(
        client, address, VITAPUR, address_error="vitapur_address", gatt_error="vitapur_gatt",
    )


class VitapurController(MotionAppController):
    app_profile = VITAPUR
    address_error = "vitapur_address"
    gatt_error = "vitapur_gatt"
    layout_error = "vitapur_layout"
    readiness_error = "vitapur_layout_report"
    key_prefix = "vitapur"
    data_notify_ms = VITAPUR_DATA_NOTIFY_MS
    resume_queries = VITAPUR_RESUME

    def __init__(
        self, coordinator: AdjustableBedCoordinator, layout: Layout, *, light: bool, massage: bool,
    ) -> None:
        super().__init__(coordinator, layout, light=light, massage=massage)
        self._picker_suppressed = False
        if layout == "standard_3_split_upper" or is_bilateral(layout):
            # The alarm stores the right side first, unlike the live massage report.
            self.alarm_level_keys = RIGHT_LEFT_LEVELS

    # Presets

    @property
    def supports_preset_yoga(self) -> bool:
        # The app always shows Yoga, whatever the bed's capability reply says.
        return self._layout_verified

    async def _position(self, frame: bytes) -> None:
        await self._tap(frame, self.profile.recall)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        if not self._layout_verified:
            return ()

        def position(key: str, name: str, frame: bytes, icon: str) -> ControllerButtonSpec:
            return ControllerButtonSpec(
                key, name, lambda c: require_controller(c, VitapurController)._position(frame),
                icon=icon, translation_key=key, invalidates_position=True, card=CARD_PRESETS,
            )

        return (
            position("vitapur_sleep", "Sleep", VITAPUR_SLEEP, "mdi:bed"),
            position("vitapur_wake_up", "Wake up", VITAPUR_WAKE_UP, "mdi:weather-sunset-up"),
            *super().controller_button_specs,
            *self._light_button_specs,
        )

    # Alarm

    @property
    def _alarm_actions(self) -> tuple[str, ...]:
        actions = super()._alarm_actions
        return (*actions, "sleep", "wake_up") if actions else ()

    def _alarm_levels(self, alarm: AlarmRequest) -> tuple[int, int]:
        if self._has_massage:
            return super()._alarm_levels(alarm)
        # Without massage the app still sends its stored levels: the bed's own, else 1 and 1.
        return (self._alarm.back_level, self._alarm.leg_level) if self._alarm else (1, 1)

    # Massage

    def _massage_tap(self, *, divided: bool) -> Tap:
        return VITAPUR_DIVIDED_MASSAGE if divided else Tap()

    # Light

    def _reset_reports(self) -> None:
        super()._reset_reports()
        self._picker_suppressed = False

    def _picker_allowed(self, capabilities: codec.Capabilities) -> bool:
        # One failed light test keeps later color reports from showing the picker.
        self._picker_suppressed |= not capabilities.light_config
        return capabilities.light_config

    def _update_light(self, report: codec.Notification) -> None:
        if report.capabilities is not None:
            self._human_visible = report.capabilities.light_config and not self._divided
            self._human_reported &= self._human_visible
        if report.automatic_light is not None and not self._divided:
            self._color_visible = self._human_visible = self._human_reported = True
            self._human = report.automatic_light == 0
            self.forward_controller_state_updates(AUTOMATIC_LIGHT(self._human))
        if (rgb := report.rgb) is not None:
            self._color_visible |= not self._picker_suppressed
            if (snapped := snap_timer(rgb)) is not None:
                self._rgb = snapped
                self._light_on = snapped.on
                self._publish_rgb(snapped)
        elif report.legacy_light is not None:
            self._light_on = report.legacy_light
            self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(self._light_on))


async def build_controller(ctx: BuildContext) -> VitapurController:
    layout = next((layout for layout in VITAPUR.layouts if layout == ctx.variant), None)
    if layout is None:
        raise BedNotConnectedError("vitapur_layout")
    return VitapurController(
        ctx.coordinator, layout, light=ctx.data.get(CONF_HAS_LIGHT) is True,
        massage=ctx.data.get(CONF_HAS_MASSAGE) is True,
    )
