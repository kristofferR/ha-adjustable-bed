"""LP Control's Richmat receiver: the ``lp_control`` profile over the Richmat 6E codec.

LP Control finds this receiver by its ``FEE9`` service and writes classic
``6E 01 00 code`` keys to the WiLinke characteristic. The user's choice of
motors, massage and light sets the controls, as the app's setup does. See
``profiles/lp_control.py``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ...const import LEGGETT_RICHMAT_CHAR_UUID
from ...profiles import lp_control
from ..base import BedController, require_controller
from ..catalog_buttons import massage_button
from ..entity_specs import ControllerButtonSpec, MotorControlSpec
from ..richmat.controller import RichmatProfileController

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

# Each motor's entity key; the head and foot keep the MlRM route's keys.
_SPECS: dict[str, tuple[str, str]] = {
    "head": ("back", "back"),
    "feet": ("legs", "legs"),
    "pillow": ("pillow", "pillow"),
    "lumbar": ("lumbar", "lumbar"),
    "head_2": ("second_head", "lp_control_second_head"),
}


class LpControlRichmatController(RichmatProfileController):
    """LP Control on a Richmat receiver, with the motors and pages the user chose."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        motors: str | None,
        massage: bool,
        light: bool,
    ) -> None:
        super().__init__(
            coordinator,
            lp_control.profile(motors, massage=massage, light=light),
            char_uuid=LEGGETT_RICHMAT_CHAR_UUID,
        )
        self._motors = lp_control.motors(motors)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        moves = {
            "head": ("move_head_up", "move_head_down", "move_head_stop"),
            "feet": ("move_feet_up", "move_feet_down", "move_feet_stop"),
            "pillow": ("move_pillow_up", "move_pillow_down", "move_pillow_stop"),
            "lumbar": ("move_lumbar_up", "move_lumbar_down", "move_lumbar_stop"),
            "head_2": ("move_second_head_up", "move_second_head_down", "move_second_head_stop"),
        }
        return tuple(
            MotorControlSpec(
                key=_SPECS[motor][0],
                translation_key=_SPECS[motor][1],
                open_fn=lambda ctrl, name=moves[motor][0]: getattr(ctrl, name)(),
                close_fn=lambda ctrl, name=moves[motor][1]: getattr(ctrl, name)(),
                stop_fn=lambda ctrl, name=moves[motor][2]: getattr(ctrl, name)(),
                max_angle=45 if motor == "feet" else 68,
            )
            for motor in self._motors
        )

    async def move_second_head_up(self) -> None:
        await self._move_with_stop(lp_control.SECOND_HEAD_UP)

    async def move_second_head_down(self) -> None:
        await self._move_with_stop(lp_control.SECOND_HEAD_DOWN)

    async def move_second_head_stop(self) -> None:
        await self._send_stop()

    async def program_memory(self, memory_num: int) -> None:
        """Repeat the slot's save key for about six seconds, as the app does."""
        if not 1 <= memory_num <= len(self.profile.memory):
            raise self.not_supported(f"saving memory {memory_num}")
        await self.write_command(
            self._build_command(self.profile.memory[memory_num - 1][1]),
            repeat_count=lp_control.SAVE_REPEATS,
            repeat_delay_ms=lp_control.REFRESH_MS,
        )

    # Lights and massage exist only where the user chose them. The app has no
    # massage toggle or mode cycle on this receiver.
    @property
    def supports_lights(self) -> bool:
        return "light_toggle" in (self.profile.codes or {})

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.supports_lights

    @property
    def supports_massage_toggle_control(self) -> bool:
        return False

    @property
    def supports_head_massage_toggle_control(self) -> bool:
        return False

    @property
    def supports_foot_massage_toggle_control(self) -> bool:
        return False

    @property
    def supports_massage_mode_step_control(self) -> bool:
        return False

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        if "massage_wave" not in (self.profile.codes or {}):
            return ()
        return (
            massage_button(
                "lp_control_massage_wave", "Wave massage", _massage_wave
            ),
        )

    async def lights_on(self) -> None:
        """The app's light button only toggles."""
        await self.lights_toggle()

    async def lights_off(self) -> None:
        await self.lights_toggle()

    async def massage_off(self) -> None:
        await self._send("massage_off")

    async def massage_head_up(self) -> None:
        await self._send("massage_head_up")

    async def massage_head_down(self) -> None:
        await self._send("massage_head_down")

    async def massage_foot_up(self) -> None:
        await self._send("massage_foot_up")

    async def massage_foot_down(self) -> None:
        await self._send("massage_foot_down")

    async def massage_wave_toggle(self) -> None:
        await self._send("massage_wave")


async def _massage_wave(controller: BedController) -> None:
    await require_controller(controller, LpControlRichmatController).massage_wave_toggle()
