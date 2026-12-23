"""SS-Sleep: held movement, positions and massage, stored presets and a light."""

from __future__ import annotations

from collections.abc import Mapping
from functools import partial
from typing import TYPE_CHECKING

from ..const import CONF_PRODUCT_TYPE
from ..errors import invalid
from ..execution import HOLD_CEILING_MS
from ..profiles import ss_sleep as app
from ..state_keys import UNDER_BED_LIGHTS_ON
from .base import BedController, require_controller
from .catalog_buttons import massage_button
from .entity_specs import ControllerButtonSpec
from .hhc_binary import HeldKey, HhcBinaryController

if TYPE_CHECKING:
    from bleak import BleakClient, BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext


async def _massage(control: str, controller: BedController) -> None:
    await require_controller(controller, SsSleepController).tap(control)


class SsSleepController(HhcBinaryController):
    """One write-only link. The app only logs what the bed sends, so nothing is read."""

    release_sends = app.RELEASE_SENDS
    axis_names = {"back": "left_back"}

    def __init__(self, coordinator: AdjustableBedCoordinator, model: app.Model) -> None:
        super().__init__(coordinator, model.motors)
        self.model = model

    def _find_writer(self, client: BleakClient) -> BleakGATTCharacteristic | None:
        """The app takes FFE1 under FFE0 anywhere in the bed's own UUIDs. The last one wins."""
        chars = [
            char
            for service in client.services
            if "FFE0" in service.uuid.upper()
            for char in service.characteristics
            if "FFE1" in char.uuid.upper()
        ]
        return chars[-1] if chars else None

    @property
    def held_keys(self) -> Mapping[str, HeldKey]:
        keys = {"flat": HeldKey("preset_flat", app.FLAT)}
        if self.model.positions:
            keys |= {name: HeldKey(f"preset_{name}", code) for name, code in app.POSITIONS.items()}
        if self.model.massage:
            keys |= {
                "massage_back": HeldKey("massage_back", app.MASSAGE_BACK, app.MASSAGE_PRELUDE),
                "massage_legs": HeldKey("massage_legs", app.MASSAGE_LEGS, app.MASSAGE_PRELUDE),
                "massage_off": HeldKey("massage_all_off", app.MASSAGE_OFF),
            }
        return keys

    # The app moves to a position only while its key is held, and nothing says when
    # the bed has arrived. A press therefore holds the key for the longest hold.
    async def preset_flat(self) -> None:
        await self.hold_control("flat", HOLD_CEILING_MS)

    @property
    def supports_preset_zero_g(self) -> bool:
        return self.model.positions

    supports_preset_tv = supports_preset_anti_snore = supports_preset_zero_g

    async def _position(self, name: str) -> None:
        if not self.model.positions:
            raise self.not_supported("this preset")
        await self.hold_control(name, HOLD_CEILING_MS)

    async def preset_zero_g(self) -> None:
        await self._position("zero_g")

    async def preset_tv(self) -> None:
        await self._position("tv")

    async def preset_anti_snore(self) -> None:
        await self._position("anti_snore")

    # The app recalls presets but has no way to save one.
    @property
    def supports_memory_presets(self) -> bool:
        return bool(self.model.presets)

    @property
    def memory_slot_count(self) -> int:
        return len(self.model.presets)

    async def preset_memory(self, memory_num: int) -> None:
        if not self.model.presets:
            raise self.not_supported("memory presets")
        if not 1 <= memory_num <= self.memory_slot_count:
            raise invalid(
                "invalid_preset_number",
                device_name=self._coordinator.name,
                max_preset=str(self.memory_slot_count),
                requested_preset=str(memory_num),
            )
        await self._key(self.model.presets[memory_num - 1])

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported("saving memory presets")

    async def tap(self, control: str) -> None:
        """The app's shortest press of a massage key."""
        if (key := self.held_keys.get(control)) is None:
            raise self.not_supported("massage")
        await self._key(key.code, prelude=key.prelude)

    @property
    def supports_massage(self) -> bool:
        return self.model.massage

    supports_massage_off_control = supports_massage

    async def massage_off(self) -> None:
        await self.tap("massage_off")

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        if not self.model.massage:
            return ()
        # The app never says whether these keys toggle or step a level.
        return tuple(
            massage_button(key, label, partial(_massage, key), hold=self._hold_spec(key))
            for key, label in (("massage_back", "Back massage"), ("massage_legs", "Leg massage"))
        )

    @property
    def supports_lights(self) -> bool:
        return self.model.light

    supports_discrete_light_control = light_state_is_assumed = supports_lights

    async def _light(self, on: bool) -> None:
        if not self.model.light:
            raise self.not_supported("a light")
        with self.sent_state(UNDER_BED_LIGHTS_ON(on)):
            await self._key(app.LIGHT_ON if on else app.LIGHT_OFF)

    async def lights_on(self) -> None:
        await self._light(True)

    async def lights_off(self) -> None:
        await self._light(False)


async def build_controller(ctx: BuildContext) -> SsSleepController:
    model = app.MODELS.get(str(ctx.data.get(CONF_PRODUCT_TYPE)))
    if model is None:
        raise invalid("option_unavailable")
    return SsSleepController(ctx.coordinator, model)
