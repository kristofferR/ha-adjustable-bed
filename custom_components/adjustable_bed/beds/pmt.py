"""PMT (SMART CONTROL) recliner remotes over the Octo Star2 receiver protocol."""

from __future__ import annotations

from collections.abc import Mapping
from functools import partial
from typing import TYPE_CHECKING

from ..codec.octo_star2 import key_frame
from ..const import CONF_PRODUCT_TYPE
from ..errors import invalid
from ..execution import ExecutionCapabilities
from ..profiles import pmt as app
from .base import BedController, require_controller
from .entity_specs import ControllerHoldSpec, MotorControlSpec
from .swiss_sense import SwissSenseController

if TYPE_CHECKING:
    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext


async def _move_axis(axis: str, up: bool, controller: BedController) -> None:
    await require_controller(controller, PmtController)._move(axis, up)


class PmtController(SwissSenseController):
    """Stream held motor keys by selected button-count layout; tap-only light."""

    def __init__(self, coordinator: AdjustableBedCoordinator, layout: app.Layout) -> None:
        super().__init__(coordinator)
        self.layout = layout

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    def motor_pulse_settings(self) -> tuple[int, int]:
        return super().motor_pulse_settings()[0], app.REFRESH_MS

    async def _move(self, motor: str, up: bool) -> None:
        if (pair := self.layout.motors.get(motor)) is None:
            raise self.not_supported(f"the {motor} motor")
        refreshes = self.leased_hold_refreshes(app.REFRESH_MS) or self.motor_pulse_settings()[0]
        await self.write_command(key_frame(pair[0 if up else 1]), refreshes)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                axis,
                axis,
                partial(_move_axis, axis, True),
                partial(_move_axis, axis, False),
                lambda ctrl: ctrl.stop_all(),
                max_angle=45 if axis == "legs" else 68,
                # Combined motion drives both motors, so either motor's stop/reversal ends it.
                scheduler_resource="motor:*" if axis == "back_legs" else None,
            )
            for axis in self.layout.motors
        )

    @property
    def estimated_position_motor_groups(self) -> Mapping[str, tuple[str, ...]]:
        return {}

    @property
    def held_control_options(self) -> tuple[str, ...]:
        # PMT attaches only OnClickListener to its light button; no held repeat exists.
        return ()

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        return None

    async def hold_control(self, control: str, duration_ms: int) -> None:
        raise self.not_supported(control)


async def build_controller(ctx: BuildContext) -> PmtController:
    raw = ctx.data.get(CONF_PRODUCT_TYPE)
    key = app.DEFAULT_LAYOUT if raw is None else str(raw)
    if (layout := app.LAYOUTS.get(key)) is None:
        raise invalid("option_unavailable")
    return PmtController(ctx.coordinator, layout)
