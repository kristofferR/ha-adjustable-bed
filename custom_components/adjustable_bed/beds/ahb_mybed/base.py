"""The AHB MyBed adjustable base: Keeson keys, no release frame and a 16-byte status."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Final

from ...card import CARD_MASSAGE
from ...codec import keeson
from ...codec.ahb_mybed import BaseStatus, parse_base_status
from ...controller_state import StateKey
from ...profiles import ahb_mybed as app
from ...profiles.keeson import KeesonCommands as K
from ...state_keys import MASSAGE_TIMER_MINUTES, massage_intensity
from ..catalog_buttons import MASSAGE_KEY
from ..entity_specs import ControllerButtonSpec, ControllerStateSensorSpec
from ..keeson.controller import KeesonController
from ..running_position import RunningPosition, only_releases

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

BODY_LEVEL: Final = StateKey[str | None]("ahb_mybed_body_massage_level")


class MyBedBase(KeesonController, RunningPosition):
    tap_hold_s = app.INTERVAL_MS / 1000
    position_frames = frozenset(keeson.frame(word) for word in app.BASE.presets.values())
    motor_frames = frozenset(
        keeson.frame(word)
        for word in (K.MOTOR_HEAD_UP, K.MOTOR_HEAD_DOWN, K.MOTOR_FEET_UP, K.MOTOR_FEET_DOWN)
    )

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator, char_uuid=keeson.TRANSPORTS["base"].write_uuid)
        self.profile = app.BASE
        self._status: BaseStatus | None = None

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def _subscribes(self) -> bool:
        return True

    @property
    def supports_stop_all(self) -> bool:
        return True

    @property
    def reports_massage_state(self) -> bool:
        return True

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        # One key steps both zones through off, low, medium and high.
        name = "Cycle whole-body massage level"
        return (
            ControllerButtonSpec(
                "ahb_mybed_body_massage",
                name,
                lambda ctrl: ctrl.massage_toggle(),
                "mdi:vibrate",
                translation_key=MASSAGE_KEY,
                translation_placeholders={"action": name},
                card=CARD_MASSAGE,
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec(
                BODY_LEVEL,
                BODY_LEVEL,
                BODY_LEVEL,
                "mdi:vibrate",
                entity_registry_enabled_default=True,
                entity_category=None,
                card=CARD_MASSAGE,
            ),
        )

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        status = self._status
        return {
            "head_count": status.head if status else None,
            "foot_count": status.foot if status else None,
            "massage_timer_count": status.timer if status else None,
            "activity_flags": status.flags if status else None,
        }

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        """Keep a hold on the link it started on. A new link must not resume it."""
        await self._write_gatt_with_retry(
            self._char_uuid,
            command,
            repeat_count,
            repeat_delay_ms,
            cancel_event,
            wall_clock_pacing=True,
            expected_client=self.client,
            settle_write=True,
        )

    async def _move_motor(self, motor: str, direction: bool | None) -> None:
        if motor not in ("head", "feet"):
            raise self.not_supported("this motor")
        if direction is None:
            await self.stop_all()
        else:
            await super()._move_motor(motor, direction)

    async def stop_all(self) -> None:
        if only_releases():
            return
        cancel = asyncio.Event()
        await self._press_then_stop(
            lambda: self.write_command(self._build_command(K.MOTOR_HEAD_UP), cancel_event=cancel),
            lambda: self.write_command(self._build_command(app.MOTOR_STOP), cancel_event=cancel),
            repeat=True,
        )

    def _parse_notification(self, data: bytes) -> None:
        status = parse_base_status(data)
        if status is None or self._coordinator.controller is not self:
            return
        self._status = status
        option = status.timer_option
        self.forward_controller_state_updates(
            massage_intensity("head")(status.head_level),
            massage_intensity("foot")(status.foot_level),
            BODY_LEVEL(app.BODY_LEVELS[status.body_level]),
            MASSAGE_TIMER_MINUTES(
                app.TIMER_MINUTES[option] if option < len(app.TIMER_MINUTES) else None
            ),
        )

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._status = None
        self.forward_controller_state_updates(
            massage_intensity("head")(None),
            massage_intensity("foot")(None),
            BODY_LEVEL(None),
            MASSAGE_TIMER_MINUTES(None),
        )
