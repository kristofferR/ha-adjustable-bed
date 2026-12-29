"""Leggett & Platt MlRM beds: the ``LEGGETT_WILINKE`` profile over the Richmat 6E codec.

These beds use Richmat WiLinke hardware with Leggett & Platt codes. Unlike the
Richmat remotes they have discrete massage up/down codes per zone, direct
massage timers, and presets held for 100 writes 300 ms apart before STOP.
"""

from __future__ import annotations

import asyncio
import logging
from functools import partial
from typing import TYPE_CHECKING, Final

from ...const import (
    BED_TYPE_LEGGETT_WILINKE,
    CONF_HAS_LIGHT,
    CONF_HAS_MASSAGE,
    CONF_PRODUCT_TYPE,
    LEGGETT_RICHMAT_CHAR_UUID,
)
from ...profiles import lp_control
from ...profiles.richmat import LEGGETT_WILINKE, Button
from ...state_keys import MASSAGE_TIMER_MINUTES
from ..base import require_controller
from ..catalog_buttons import catalog_button, save_button
from ..richmat.controller import RichmatProfileController

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ..base import BedController
    from ..builder import BuildContext
    from ..entity_specs import ControllerButtonSpec

_LOGGER = logging.getLogger(__name__)
_TIMERS: dict[int, Button] = {
    10: "massage_timer_10",
    20: "massage_timer_20",
    30: "massage_timer_30",
}
# The MlRM screen sends a save or Reset once, then STOP when the key is let go.
_RELEASE_S: Final = 0.15


class LeggettWilinkeController(RichmatProfileController):
    """Controller for Leggett & Platt beds using the WiLinke protocol."""

    # L&P Adjustable Base 2.3.25 sends it for the spoken "stop".
    sends_all_off = True
    tap_hold_s = _RELEASE_S

    def __init__(self, coordinator: AdjustableBedCoordinator, char_uuid: str | None = None) -> None:
        super().__init__(
            coordinator, LEGGETT_WILINKE, char_uuid=char_uuid or LEGGETT_RICHMAT_CHAR_UUID
        )
        # The timer is optimistic (no BLE feedback); the remote can desync it.
        self.forward_controller_state_update(MASSAGE_TIMER_MINUTES, 0)

    @property
    def has_discrete_motor_control(self) -> bool:
        return True

    @property
    def supports_massage_timer(self) -> bool:
        return True

    @property
    def massage_timer_options(self) -> list[int]:
        return list(_TIMERS)

    async def lights_on(self) -> None:
        """Toggle-only lights."""
        await self.lights_toggle()

    async def lights_off(self) -> None:
        await self.lights_toggle()

    async def massage_off(self) -> None:
        await self._send("massage_off")
        self.forward_controller_state_update(MASSAGE_TIMER_MINUTES, 0)

    async def massage_head_up(self) -> None:
        await self._send("massage_head_up")

    async def massage_head_down(self) -> None:
        await self._send("massage_head_down")

    async def massage_foot_up(self) -> None:
        await self._send("massage_foot_up")

    async def massage_foot_down(self) -> None:
        await self._send("massage_foot_down")

    async def massage_intensity_up(self) -> None:
        await self._send("massage_intensity_up")

    async def massage_intensity_down(self) -> None:
        await self._send("massage_intensity_down")

    async def massage_wave_toggle(self) -> None:
        await self._send("massage_wave")

    async def set_massage_timer(self, minutes: int) -> None:
        """Set the massage timer: 0 stops massage, else 10, 20 or 30 minutes."""
        if minutes == 0:
            await self.massage_off()
        elif minutes in _TIMERS:
            await self._send(_TIMERS[minutes])
            self.forward_controller_state_update(MASSAGE_TIMER_MINUTES, minutes)
        else:
            _LOGGER.warning("Invalid timer duration: %d (valid: 0, 10, 20, 30)", minutes)

    async def tap(self, button: Button) -> None:
        """The key once, then STOP after the app's release delay, even if cancelled."""
        async with self.releasing(self._send_stop):
            await self._send(button)
            await asyncio.sleep(_RELEASE_S)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        reset = catalog_button(
            "leggett_wilinke_reset", "Reset bed settings", _reset,
            requires_confirmation=True, enforce_confirmation=True,
        )
        assert reset is not None
        return (
            *super().controller_button_specs,
            save_button(
                "leggett_wilinke_save_zero_g", "Save zero gravity",
                partial(_save, button="save_zero_g"), enforce_confirmation=True,
            ),
            save_button(
                "leggett_wilinke_save_anti_snore", "Save anti-snore",
                partial(_save, button="save_anti_snore"), enforce_confirmation=True,
            ),
            reset,
        )


def _wilinke(controller: BedController) -> LeggettWilinkeController:
    return require_controller(controller, LeggettWilinkeController)


async def _save(controller: BedController, *, button: Button) -> None:
    await _wilinke(controller).tap(button)


async def _reset(controller: BedController) -> None:
    await _wilinke(controller).tap("reset")



async def build_controller(ctx: BuildContext) -> BedController:
    """The MlRM remote's controls, or LP Control's on the same receiver."""
    if ctx.variant != lp_control.VARIANT:
        return LeggettWilinkeController(ctx.coordinator)
    await ctx.preload("leggett.lp_control")
    from .lp_control import LpControlRichmatController

    product = ctx.data.get(CONF_PRODUCT_TYPE)
    # A live link shows whether the receiver is enhanced; its model, when read,
    # reports what it has. Offline, or when the model read failed, the last
    # link's snapshot says the same.
    stored = ctx.stored_capabilities(BED_TYPE_LEGGETT_WILINKE) or {}
    saved = stored.get("capabilities")
    saved_mask = saved if stored.get("enhanced") is True and type(saved) is int else None
    if ctx.client is not None:
        enhanced = ctx.has_characteristic(lp_control.DEVICE_INFO_SERVICE, lp_control.MODEL_NUMBER)
        live_mask = lp_control.capabilities(ctx.ble_model)
        mask = saved_mask if live_mask is None else live_mask
    else:
        # An offline side with no prior link still needs live memory checks.
        saved_enhanced = stored.get("enhanced")
        enhanced = saved_enhanced if isinstance(saved_enhanced, bool) else None
        mask = saved_mask
    # The box reports Frame7 after connecting; until then the last report
    # stands, as the app's saved state does. None: no report yet.
    reported = stored.get("frame7")
    frame7 = reported if isinstance(reported, bool) else None
    # An enhanced receiver's model decides its massage and light, as the app's
    # tabs do, so its profile carries every key and the controller shows those
    # the model has; the setup answers decide them on a plain receiver.
    massage = enhanced is True or bool(ctx.data.get(CONF_HAS_MASSAGE, True))
    light = enhanced is True or bool(ctx.data.get(CONF_HAS_LIGHT, True))
    services = ctx.client.services if ctx.client is not None else None
    writer = services.get_characteristic(LEGGETT_RICHMAT_CHAR_UUID) if services is not None else None
    props = writer.properties if writer is not None else ()
    return LpControlRichmatController(
        ctx.coordinator,
        motors=product if isinstance(product, str) else None,
        massage=massage,
        light=light,
        enhanced=enhanced,
        capabilities=mask,
        frame7=frame7,
        repeat_presets=product == "auto",
        write_with_response="write-without-response" not in props or "read" in props,
    )
