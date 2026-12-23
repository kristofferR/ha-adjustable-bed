"""芝华仕智能床Z系: held movement with a release pair, presets, memory, massage and light."""

from __future__ import annotations

from collections.abc import Mapping
from functools import partial
from typing import TYPE_CHECKING

from ..const import CONF_PRODUCT_TYPE
from ..errors import invalid
from ..execution import HOLD_CEILING_MS
from ..profiles import cheers_z_series as app
from .base import BedController, require_controller
from .catalog_buttons import massage_button, save_button
from .entity_specs import ControllerButtonSpec
from .hhc_binary import HeldKey, HhcBinaryController

if TYPE_CHECKING:
    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext


async def _massage(code: int, controller: BedController) -> None:
    await require_controller(controller, CheersZSeriesController).press(code)


async def _save_memory(slot: int, controller: BedController) -> None:
    await controller.program_memory_confirmed(slot)


class CheersZSeriesController(HhcBinaryController):
    """One write-only link. The bed reports nothing."""

    release_sends = app.RELEASE_SENDS

    def __init__(self, coordinator: AdjustableBedCoordinator, remote: app.Remote) -> None:
        super().__init__(coordinator, remote.motors)
        self.remote = remote

    @property
    def held_keys(self) -> Mapping[str, HeldKey]:
        return {"flat": HeldKey("preset_flat", app.FLAT)}

    async def preset_flat(self) -> None:
        await self.hold_control("flat", HOLD_CEILING_MS)

    @property
    def supports_preset_zero_g(self) -> bool:
        return self.remote.presets

    supports_preset_tv = supports_preset_anti_snore = supports_preset_zero_g

    async def _preset(self, code: int) -> None:
        await self._key(code, app.PRESET_SENDS)

    async def _named_preset(self, name: str) -> None:
        if not self.remote.presets:
            raise self.not_supported("this preset")
        await self._preset(app.PRESETS[name])

    async def preset_zero_g(self) -> None:
        await self._named_preset("zero_g")

    async def preset_tv(self) -> None:
        await self._named_preset("tv")

    async def preset_anti_snore(self) -> None:
        await self._named_preset("anti_snore")

    @property
    def supports_memory_presets(self) -> bool:
        return self.remote.memory

    supports_memory_programming = supports_memory_presets

    @property
    def memory_slot_count(self) -> int:
        return len(app.MEMORY_RECALL) if self.remote.memory else 0

    def _memory_code(self, codes: tuple[int, ...], slot: int) -> int:
        if not self.remote.memory:
            raise self.not_supported("memory presets")
        if not 1 <= slot <= self.memory_slot_count:
            raise invalid(
                "invalid_preset_number",
                device_name=self._coordinator.name,
                max_preset=str(self.memory_slot_count),
                requested_preset=str(slot),
            )
        return codes[slot - 1]

    async def preset_memory(self, memory_num: int) -> None:
        await self._preset(self._memory_code(app.MEMORY_RECALL, memory_num))

    # The app saves only after a five-second press, so a save here asks first.
    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.memory_slot_count + 1))

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        await self._preset(self._memory_code(app.MEMORY_SAVE, memory_num))

    async def press(self, code: int) -> None:
        """Send a massage or light key behind the prelude the app puts first."""
        await self._key(code, prelude=app.PRELUDE)

    @property
    def supports_massage(self) -> bool:
        return self.remote.massage

    supports_massage_off_control = supports_massage

    async def massage_off(self) -> None:
        if not self.remote.massage:
            raise self.not_supported("massage")
        await self.press(app.MASSAGE_OFF)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        saves = tuple(
            save_button(
                f"program_memory_{slot}",
                f"Save memory {slot}",
                partial(_save_memory, slot),
                enforce_confirmation=True,
            )
            for slot in range(1, self.memory_slot_count + 1)
        )
        if not self.remote.massage:
            return saves
        # The app never says whether these keys toggle or step a level.
        return (
            *saves,
            massage_button("massage_head", "Head massage", partial(_massage, app.MASSAGE_HEAD)),
            massage_button("massage_foot", "Foot massage", partial(_massage, app.MASSAGE_FOOT)),
        )

    @property
    def supports_lights(self) -> bool:
        return self.remote.light

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.remote.light

    async def lights_toggle(self) -> None:
        if not self.remote.light:
            raise self.not_supported("a light")
        await self.press(app.LIGHT)


async def build_controller(ctx: BuildContext) -> CheersZSeriesController:
    remote = app.REMOTES.get(str(ctx.data.get(CONF_PRODUCT_TYPE)))
    if remote is None:
        raise invalid("option_unavailable")
    return CheersZSeriesController(ctx.coordinator, remote)
