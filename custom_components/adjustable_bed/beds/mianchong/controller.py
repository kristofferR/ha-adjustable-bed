"""Pick the Mianchong Sleep product."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ...const import CONF_BLE_DEVICE_NAME
from ...detection import is_mac_like_name
from ...profiles import mianchong as app
from .mattress import MianchongMattress
from .records import MianchongBed

if TYPE_CHECKING:
    from ..builder import BuildContext
    from .link import MianchongController


async def build_controller(ctx: BuildContext) -> MianchongController:
    if ctx.variant == app.MATTRESS:
        return MianchongMattress(ctx.coordinator)
    if ctx.variant != app.BASE:
        from ...errors import invalid

        raise invalid("option_unavailable")
    live = (ctx.live_device_name, ctx.advertisement_local_name, ctx.advertisement_name)
    # A bed that is heard without its name keeps the one setup saw.
    names = [name for name in live if name and not is_mac_like_name(name)] or [
        ctx.data.get(CONF_BLE_DEVICE_NAME)
    ]
    return MianchongBed(ctx.coordinator, app.direction(names))
