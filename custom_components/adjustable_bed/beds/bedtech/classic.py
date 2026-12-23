"""Bed Tech's selected Classic receiver."""

from ..base import BedController
from ..builder import BuildContext
from ..richmat_mh.app_catalog import catalog
from ..richmat_mh.selected import SelectedSurfaceController


class BedTechClassicController(SelectedSurfaceController):
    """Bed Tech 2.8.3, independent of the modern BedTech app."""


async def build_classic_controller(ctx: BuildContext) -> BedController:
    if ctx.variant == "sleep":
        await ctx.preload("bedtech.sleep")
        from ..bedtech.sleep import BedTechSleepController

        return BedTechSleepController(ctx.coordinator)
    await ctx.coordinator.hass.async_add_executor_job(catalog, "bedtech_classic")
    return BedTechClassicController(
        ctx.coordinator, variant=ctx.variant or "auto", name=ctx.live_device_name
    )
