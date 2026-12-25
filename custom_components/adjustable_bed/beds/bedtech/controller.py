"""BedTech legacy and explicit 7.1.3 models over the Richmat 6E codec."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import TYPE_CHECKING

from ...codec import richmat as codec
from ...const import BEDTECH_WRITE_CHAR_UUID, CONF_PROTOCOL_VARIANT, SIDE_LEFT, SIDE_RIGHT
from ...profiles.richmat import BEDTECH, BEDTECH_APP_PROFILES, Button
from ...profiles.richmat_stop import StopKeys
from ...state_keys import MASSAGE_TIMER_MINUTES
from ..builder import BuildContext
from ..entity_specs import MotorControlSpec
from ..richmat.controller import RichmatProfileController
from ..running_position import BOTH_SIDES
from .routing import APP_ACTIONS

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator


class BedTechController(RichmatProfileController):
    """Retain the hardware-backed legacy route; explicit models use app evidence."""

    def __init__(self, coordinator: AdjustableBedCoordinator, model: str | None = None) -> None:
        self.model = model or str(coordinator.entry.data.get(CONF_PROTOCOL_VARIANT, "auto"))
        if self.model != "auto" and self.model not in BEDTECH_APP_PROFILES:
            raise ValueError(f"Unknown BedTech model: {self.model}")
        super().__init__(
            coordinator,
            BEDTECH_APP_PROFILES.get(self.model, BEDTECH),
            char_uuid=BEDTECH_WRITE_CHAR_UUID,
        )

    def motor_pulse_settings(self) -> tuple[int, int]:
        count, delay = super().motor_pulse_settings()
        return count, self.profile.motor_repeat_ms or delay

    @property
    def app_model(self) -> bool:
        return self.model in BEDTECH_APP_PROFILES

    @property
    def supports_single_address_pairing(self) -> bool:
        return self.app_model and self.model.endswith("fh")

    @property
    def commands_share_timer(self) -> bool:
        return self.app_model

    @property
    def auto_stops_on_idle(self) -> bool:
        # The app ends the refresh, with no release frame. Hardware is unverified.
        return self.profile.stop is None

    @property
    def stop_keys(self) -> StopKeys | None:
        keys = super().stop_keys
        if keys is None or not self.app_model:
            return None  # ``5E``, which already ends a position on a real bed (#194).
        if self.model == "bt6500":
            return replace(keys, tap=codec.COMPAT_STOP)
        return replace(keys, motors=keys.motors | {0x29, 0x2A})  # Both heads of a split bed.

    @property
    def _stopped_side(self) -> int | None:
        # An action for one sleeper can move one head, also on an entry without sides.
        both = self.command_side is None and self.supports_single_address_pairing
        return BOTH_SIDES if both else super()._stopped_side

    def _frame_side(self, frame: bytes) -> int:
        if not self.supports_single_address_pairing:
            return BOTH_SIDES
        # Only the head keys, and BT3000FH's presets, address one head. The rest go out as
        # the left side's for both.
        one_head = {0x24, 0x25} | ({0x31, 0x45, 0x46, 0x58} if self.model == "bt3000fh" else set())
        if len(frame) == 5 and frame[3] in one_head:
            return super()._frame_side(frame)
        return BOTH_SIDES

    def _build_command(self, command_byte: int) -> bytes:
        if not self.supports_single_address_pairing:
            return super()._build_command(command_byte)
        side = self.command_side
        if command_byte in (0x24, 0x25):
            if side == SIDE_RIGHT:
                return codec.command(command_byte, 1)
            if side != SIDE_LEFT:
                if command_byte == 0x25 and self.model != "bt3000fh":
                    raise NotImplementedError("This app model has no synchronized head-down action")
                return codec.command(0x29 if command_byte == 0x24 else 0x2A)
        if side == SIDE_RIGHT and command_byte in (0x31, 0x45, 0x46, 0x58, 0x3C):
            if self.model != "bt3000fh":
                raise NotImplementedError("This app model has no secondary preset or light action")
            return codec.command(command_byte, 1)
        # Foot, memory and massage stay in bank 0, even for the second sleeper.
        return super()._build_command(command_byte)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        if not self.app_model:
            return super().motor_control_specs
        motors = (
            MotorControlSpec(
                "back",
                "back",
                lambda c: c.move_back_up(),
                lambda c: c.move_back_down(),
                lambda c: c.move_back_stop(),
            ),
            MotorControlSpec(
                "legs",
                "legs",
                lambda c: c.move_legs_up(),
                lambda c: c.move_legs_down(),
                lambda c: c.move_legs_stop(),
            ),
        )
        if self.model == "bt6500":
            return (
                *motors,
                MotorControlSpec(
                    "head",
                    "pillow",
                    lambda c: c.move_pillow_up(),
                    lambda c: c.move_pillow_down(),
                    lambda c: c.move_pillow_stop(),
                ),
                MotorControlSpec(
                    "lumbar",
                    "lumbar",
                    lambda c: c.move_lumbar_up(),
                    lambda c: c.move_lumbar_down(),
                    lambda c: c.move_lumbar_stop(),
                ),
            )
        return motors

    def _supports_button(self, name: Button) -> bool:
        if name not in (self.profile.codes or {}):
            return False
        try:
            self._build_command(self._code(name))
        except NotImplementedError:
            return False
        return True

    @property
    def supports_preset_flat(self) -> bool:
        return self._supports_button("flat")

    @property
    def supports_preset_zero_g(self) -> bool:
        return self._supports_button("zero_g")

    @property
    def supports_preset_anti_snore(self) -> bool:
        return self._supports_button("anti_snore")

    @property
    def supports_preset_tv(self) -> bool:
        return self._supports_button("tv")

    @property
    def supports_lights(self) -> bool:
        return self._supports_button("light_toggle")

    @property
    def supports_light_toggle_control(self) -> bool:
        return self._supports_button("light_toggle")

    @property
    def supports_massage(self) -> bool:
        return self.app_model and any(
            key.startswith("massage_") for key in self.profile.codes or {}
        )

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_off_control(self) -> bool:
        return "massage_off" in (self.profile.codes or {})

    @property
    def supports_massage_toggle_control(self) -> bool:
        return "massage_toggle" in (self.profile.codes or {})

    @property
    def supports_head_massage_toggle_control(self) -> bool:
        return "massage_head" in (self.profile.codes or {})

    @property
    def supports_foot_massage_toggle_control(self) -> bool:
        return "massage_foot" in (self.profile.codes or {})

    @property
    def supports_massage_mode_step_control(self) -> bool:
        return "massage_mode" in (self.profile.codes or {})

    @property
    def supports_massage_timer(self) -> bool:
        return self._supports_button("massage_timer_20")

    @property
    def massage_timer_options(self) -> list[int]:
        # The app's only timer key is 20 minutes.
        return [20] if self.supports_massage_timer else []

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return self.supports_massage_off_control

    async def set_massage_timer(self, minutes: int) -> None:
        if minutes == 0 and self.supports_massage_off_control:
            await self.massage_off()
            return
        if minutes != 20 or not self._supports_button("massage_timer_20"):
            raise ValueError("This BedTech model only exposes the 20-minute timer")
        # The bed reports no timer, so the select shows the last one sent.
        with self.sent_state(MASSAGE_TIMER_MINUTES(20)):
            await self._send("massage_timer_20")

    async def massage_off(self) -> None:
        with self.sent_state(MASSAGE_TIMER_MINUTES(0)):
            await self._send("massage_off")

    async def lights_on(self) -> None:
        """The OEM app offers a toggle, without a discrete ON."""
        await self.lights_toggle()

    async def lights_off(self) -> None:
        await self._send("light_off")

    def validate_app_action(self, action: str) -> None:
        """Reject missing UI actions and routed model dead ends before any write."""
        if not self.app_model:
            raise ValueError("Choose the bed model in Reconfigure first")
        if action == "connectionTest" and self.supports_single_address_pairing and self.command_side == SIDE_RIGHT:
            raise ValueError("The connection test raises the left head. Target the left side or the whole bed")
        if action in {"stop", "connectionTest", "memory1", "memory1Save", "memory2", "memory2Save"}:
            return
        if action not in APP_ACTIONS:
            raise ValueError(f"Unknown BedTech action: {action}")
        self._build_command(self._code(APP_ACTIONS[action]))

    async def app_action(self, action: str) -> None:
        """One ordinary app action, bounded by HA's normal movement pulse count."""
        self.validate_app_action(action)
        if action == "connectionTest":
            # The app's explicit setup test holds the first head for two seconds.
            # HA owns connection handoff and cancellation, rather than a JS timer.
            with self.side_scope(SIDE_LEFT):
                deadline = asyncio.timeout(2)
                async with self.releasing(self._send_stop):
                    try:
                        async with deadline:
                            await self.write_command(
                                self._build_command(self._code("head_up")),
                                repeat_count=21,
                                repeat_delay_ms=100,
                            )
                    except TimeoutError:
                        if not deadline.expired():
                            raise
            return
        if action == "massageTimer20":
            await self.set_massage_timer(20)
            return
        if action == "stop":
            await self.stop_all()
            return
        if action.startswith("memory"):
            slot = int(action[6])
            if action.endswith("Save"):
                await self.program_memory(slot)
            else:
                await self.preset_memory(slot)
            return
        button = APP_ACTIONS[action]
        code = self._code(button)
        if button.endswith(("_up", "_down")):
            await self._move_with_stop(code)
        else:
            await self._send(button)


async def build_controller(ctx: BuildContext) -> BedTechController:
    return BedTechController(ctx.coordinator, ctx.variant or "auto")
