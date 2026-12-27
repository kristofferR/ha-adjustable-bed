"""Vitapur RisePro 1.0.1 on the motor layout the owner picks in the app."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ...card import CARD_PRESETS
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
from ..base import require_controller
from ..entity_specs import ControllerButtonSpec
from .motion_app import RIGHT_LEFT_LEVELS, OwnerLayoutController, select_last_receiver

if TYPE_CHECKING:
    from bleak import BleakClient

    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext
    from .qualified import Receiver


def select_receiver(client: BleakClient, address: str) -> Receiver:
    return select_last_receiver(
        client, address, VITAPUR, address_error="vitapur_address", gatt_error="vitapur_gatt",
    )


class VitapurController(OwnerLayoutController):
    app_profile = VITAPUR
    tap_to_stop_recall = True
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
        if layout == "standard_3_split_upper" or is_bilateral(layout):
            # The alarm stores the right side first, unlike the live massage report.
            self.alarm_level_keys = RIGHT_LEFT_LEVELS

    # Presets

    @property
    def supports_preset_yoga(self) -> bool:
        # The app always shows Yoga, whatever the bed's capability reply says.
        return self._layout_verified

    async def _position(self, frame: bytes) -> None:
        await self._tap_with_submit(frame, self.profile.recall, on_submit=self._position_started)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        if not self._layout_verified:
            return ()

        def position(key: str, name: str, frame: bytes, icon: str) -> ControllerButtonSpec:
            return ControllerButtonSpec(
                key, name, lambda c: require_controller(c, VitapurController)._position(frame),
                icon=icon, translation_key=key, invalidates_position=True, card=CARD_PRESETS,
            )

        # With separate left and right feet, these two frames only move the right foot.
        positions = () if is_bilateral(self._configured_layout) else (
            position("vitapur_sleep", "Sleep", VITAPUR_SLEEP, "mdi:bed"),
            position("vitapur_wake_up", "Wake up", VITAPUR_WAKE_UP, "mdi:weather-sunset-up"),
        )
        return (
            *positions,
            *super().controller_button_specs,
            *self._light_button_specs,
        )

    # Alarm

    @property
    def _alarm_actions(self) -> tuple[str, ...]:
        actions = super()._alarm_actions
        return (*actions, "sleep", "wake_up") if actions else ()

    # Massage

    def _massage_tap(self, *, divided: bool) -> Tap:
        return VITAPUR_DIVIDED_MASSAGE if divided else Tap()


async def build_controller(ctx: BuildContext) -> VitapurController:
    layout = next((layout for layout in VITAPUR.layouts if layout == ctx.variant), None)
    if layout is None:
        raise BedNotConnectedError("vitapur_layout")
    return VitapurController(
        ctx.coordinator, layout, light=ctx.data.get(CONF_HAS_LIGHT) is True,
        massage=ctx.data.get(CONF_HAS_MASSAGE) is True,
    )
