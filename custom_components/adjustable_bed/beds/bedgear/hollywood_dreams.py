"""Dreams by Hollywood: VivaSleep's controls with this app's panels and confirmed saves."""

from __future__ import annotations

from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING

from ...errors import invalid
from ...profiles.hollywood_dreams import HollywoodDreamsProfile
from ..catalog_buttons import save_button
from .controller import Link
from .vivasleep import VivaSleepController, selected_name

if TYPE_CHECKING:
    from bleak import BleakClient

    from ..base import BedController
    from ..builder import BuildContext
    from ..entity_specs import ControllerButtonSpec, MotorControlSpec


async def _save_memory(controller: BedController, *, slot: int) -> None:
    await controller.program_memory_confirmed(slot)


class HollywoodDreamsController(VivaSleepController):
    profile: HollywoodDreamsProfile

    def _select_transport(self, client: BleakClient) -> Link:
        link = super()._select_transport(client)
        # This app listens only on the characteristic it writes to.
        return Link(client, link.write, (link.write,))

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        specs = super().motor_control_specs
        if self.profile.panel != "PanelZero":
            return specs
        # The app shows this panel's third motor only as a picture, so the part
        # of the bed it moves is not known.
        return tuple(
            replace(spec, translation_key="motor_3") if spec.key == "tilt" else spec
            for spec in specs
        )

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.memory_slot_count + 1))

    @property
    def _extra_buttons(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            *(
                replace(spec, enforce_confirmation=True) if spec.requires_confirmation else spec
                for spec in super()._extra_buttons
            ),
            *(
                save_button(
                    f"program_memory_{slot}",
                    f"Save memory {slot}",
                    partial(_save_memory, slot=slot),
                    requires_confirmation=True,
                    enforce_confirmation=True,
                    cancel_movement=False,
                )
                for slot in range(1, self.memory_slot_count + 1)
            ),
        )

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        await super().program_memory(memory_num)


async def build_controller(ctx: BuildContext) -> HollywoodDreamsController:
    return HollywoodDreamsController(
        ctx.coordinator, profile=HollywoodDreamsProfile(selected_name(ctx))
    )
