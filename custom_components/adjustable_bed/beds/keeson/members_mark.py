"""Member's Mark Base Remote FFE9/FFE4 controller."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import TYPE_CHECKING, Final

from ...codec import keeson as codec
from ...command_scheduler import CommandKind, current_command_context, fail_on_lost_release
from ...const import CONF_CB24_BED_SELECTION, CONF_PRODUCT_TYPE
from ...controller_state import StateKey
from ...errors import BedModelMismatchError, invalid
from ...position_seek import PositionSeekPolicy
from ...profiles.keeson import AppAction, app_profile
from ..builder import BuildContext
from ..catalog_buttons import Kind
from ..entity_specs import (
    POSITION_UNIT_DEGREES,
    ControllerStateSensorSpec,
    MotorControlSpec,
    PositionNumberSpec,
    build_position_number_spec,
)
from .layout_app import APP_TIMER_STATUS, FFE4, FFE9, AppController, app_timer_minutes

if TYPE_CHECKING:
    from bleak import BleakClient

SELECTIONS: Final = {0: "Both", 1: "A", 2: "B"}
BACK_ANGLE: Final = StateKey[float]("members_mark_back_angle")
LEGS_ANGLE: Final = StateKey[float]("members_mark_legs_angle")


class _NotificationSeek(PositionSeekPolicy):
    waits_for_position_notifications = True
    check_interval = 0.0
    # Each burst ends with release. One fresh sample decides the next burst,
    # even when the receiver rounds two consecutive positions to the same degree.
    chains_steps_while_moving = True
    stall_count = 1
    reverses_on_overshoot = False


def require_receiver(client: BleakClient) -> None:
    """Check both roles without sending a command during setup."""
    chars = {
        char.uuid.lower(): char
        for service in client.services
        for char in service.characteristics
        if char.uuid.lower() in (FFE4, FFE9)
    }
    writer = chars.get(FFE9)
    if (
        FFE4 not in chars
        or writer is None
        or not {
            "write",
            "write-without-response",
        }.intersection(writer.properties)
    ):
        raise BedModelMismatchError("members_mark_gatt_roles")


class MembersMarkController(AppController):
    """Use the selected layout and address for one BLE receiver."""

    def _frame(self, mask: int) -> bytes:
        return codec.members_mark_key(mask, self._side)

    def _frame_submitted(self, frame: bytes) -> None:
        super()._frame_submitted(frame)
        if frame[:3] in (b"\xe5\xfe\x16", b"\xe6\xfe\x16") and any(frame[3:7]):
            if (context := current_command_context()) is not None:
                context.cleanup_stop_sent = False

    @property
    def stop_session_token(self) -> object:
        return self._session_cancel

    @property
    def stop_on_active_sequential_link(self) -> bool:
        return True

    async def hold_control(self, control: str, duration_ms: int) -> None:
        hold = super().hold_control
        await fail_on_lost_release(lambda _: hold(control, duration_ms))(self)

    async def _send_zero(self, wait_ms: int, session: asyncio.Event, *, cleanup: bool) -> None:
        generation = self._coordinator.connection_generation
        await super()._send_zero(wait_ms, session, cleanup=cleanup)
        if not session.is_set() and (context := current_command_context()) is not None:
            context.cleanup_stop_sent = True
            context.cleanup_stop_session = (generation, session)

    async def stop_all(self) -> None:
        if (context := current_command_context()) is not None:
            generation = self._coordinator.connection_generation
            session = self.stop_session_token
            if context.cleanup_stop_matches(generation, session):
                return
            # Only a separate STOP can rely on the previous movement's release.
            # A replacement seek must settle its own movement, even after a failed write.
            if context.kind is CommandKind.STOP and any(
                owner.cleanup_stop_matches(generation, session)
                for owner in context.preempted_contexts
            ):
                return
        await super().stop_all()

    async def async_discover_capabilities(self) -> None:
        if self.client is not None:
            require_receiver(self.client)

    def _shown(self, action: AppAction) -> tuple[str, Kind | None]:
        if action.key == "light":
            return action.name, Kind.LIGHT
        if action.key in {
            "head_massage",
            "foot_massage",
            "massage_off",
            "massage_wave",
            "pattern_1",
            "pattern_2",
            "pattern_3",
        }:
            return action.name, Kind.MASSAGE
        return super()._shown(action)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            replace(
                spec,
                max_angle=self.motor_max_angles.get(spec.key, spec.max_angle),
                scheduler_resource="motor:*",
                reports_position=self._side == "Both" and spec.key in ("back", "legs"),
            )
            for spec in super().motor_control_specs
        )

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        if self._side != "Both":
            return ()
        return (
            build_position_number_spec("back", max_value=60, unit=POSITION_UNIT_DEGREES),
            build_position_number_spec("legs", max_value=32, unit=POSITION_UNIT_DEGREES),
        )

    @property
    def position_seek_policy(self) -> PositionSeekPolicy:
        return _NotificationSeek(self)

    def validate_position_request(self, motor: str, position: float) -> None:
        if self._side != "Both":
            raise invalid("position_feedback_not_supported", device_name=self._coordinator.name)
        super().validate_position_request(motor, position)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        specs = super().controller_state_sensor_specs
        if self._side == "Both" or self._coordinator.disable_angle_sensing:
            return specs
        return specs + tuple(
            ControllerStateSensorSpec(
                key,
                state,
                state,
                "mdi:angle-acute",
                native_unit_of_measurement=POSITION_UNIT_DEGREES,
                entity_registry_enabled_default=True,
            )
            for key, state in (("back_angle", BACK_ANGLE), ("legs_angle", LEGS_ANGLE))
        )

    def _parse_notification(self, data: bytes | None) -> None:
        status = codec.members_mark_status(data, self._side) if data else None
        if status is None:
            return
        if status.timer is not None and (minutes := app_timer_minutes(status.timer)) is not None:
            self._timer_status = minutes
            self.forward_controller_state_updates(APP_TIMER_STATUS(minutes))
        if (angles := status.angles) is not None:
            back, legs = map(float, angles)
            if self._side == "Both":
                if self._notify_callback is not None:
                    self._notify_callback("back", back)
                    self._notify_callback("legs", legs)
            elif not self._coordinator.disable_angle_sensing:
                self.forward_controller_state_updates(BACK_ANGLE(back), LEGS_ANGLE(legs))


async def build_controller(ctx: BuildContext) -> MembersMarkController:
    """Construct the explicitly selected remote, independently of its broadcast name."""
    profile = app_profile("members_mark", ctx.data.get(CONF_PRODUCT_TYPE))
    selection = ctx.data.get(CONF_CB24_BED_SELECTION, 0)
    if type(selection) is not int or selection not in SELECTIONS:
        raise invalid("members_mark_bed_side")
    return MembersMarkController(ctx.coordinator, profile, side=SELECTIONS[selection])
