"""The two TBA3 app profiles on the shared MOTECK adapter session."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from ..card import CARD_HIDDEN
from ..profiles import moteck_tba3 as app
from .base import BedController, ProfileExecution, require_controller
from .catalog_buttons import Kind, catalog_button, save_button, unique_buttons
from .entity_specs import ControllerButtonSpec, ControllerHoldSpec
from .moteck_tba5.controller import MoteckAdapterController

if TYPE_CHECKING:
    from .builder import BuildContext

_RELEASE = "moteck_release"


async def _press(control: str, controller: BedController) -> None:
    await require_controller(controller, MoteckTba3Controller).press(control)


class MoteckTba3Controller(ProfileExecution[app.AdapterProfile], MoteckAdapterController):
    _answer_challenge_once = True

    def __init__(self, ctx: BuildContext) -> None:
        super().__init__(ctx.coordinator)
        self.profile = app.PROFILES[ctx.bed_type]
        self._settings = ctx.data
        self._layout = app.layout_for(self._settings)

    @property
    def refresh_ms(self) -> int:
        return self.profile.refresh_ms(self._layout)

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(key for key in self._layout.controls if key != "store")

    def _control_frame(self, control: str) -> bytes:
        return self._layout.frame(control, self._settings)

    async def move_head_up(self) -> None:
        await self._tap("head_up")

    async def move_head_down(self) -> None:
        await self._tap("head_down")

    @property
    def memory_slot_count(self) -> int:
        return 2 if self._layout.memory else 0

    @property
    def supports_memory_presets(self) -> bool:
        return self._layout.memory

    @property
    def supports_held_memory_recall(self) -> bool:
        return self._layout.memory

    async def preset_memory(self, memory_num: int) -> None:
        await self._tap(f"memory_{memory_num}")

    async def recall_memory(self, slot: int, *, hold_ms: int) -> None:
        await self.hold_control(f"memory_{slot}", hold_ms)

    async def press(self, control: str) -> None:
        if control == "store":
            if not self._layout.memory:
                raise self.not_supported("storing memory")
            await self._refresh(
                self._control_frame(control), self.refresh_ms, self._coordinator.cancel_command,
            )
        else:
            await self._tap(control)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        controls = [
            catalog_button(
                key, label, partial(_press, key), kind=Kind.MOTOR,
                hold=ControllerHoldSpec(key, release_button_key=_RELEASE),
            )
            for key, label in (("all_up", "All motors up"), ("all_down", "All motors down"))
        ]
        if self._layout.memory:
            controls.append(save_button(
                "moteck_store", "Save position", partial(_press, "store"), enforce_confirmation=True,
            ))
        return (
            *unique_buttons(controls),
            ControllerButtonSpec(
                _RELEASE, "Release held control", lambda ctrl: ctrl.stop_all(),
                translation_key="aminach_release", release_only=True, card=CARD_HIDDEN,
            ),
        )


async def build_controller(ctx: BuildContext) -> BedController:
    return MoteckTba3Controller(ctx)
