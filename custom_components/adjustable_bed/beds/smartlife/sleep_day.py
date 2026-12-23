"""Clear iOBED's sleep figures when the day they describe ends."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_change
from homeassistant.util import dt as dt_util

from ...const import CONF_PROTOCOL_VARIANT
from ...profiles.smartlife import IOBED
from . import state

if TYPE_CHECKING:
    from datetime import datetime

    from homeassistant.config_entries import ConfigEntry

    from ...coordinator import AdjustableBedCoordinator


def watch_sleep_day(
    hass: HomeAssistant, entry: ConfigEntry, coordinator: AdjustableBedCoordinator
) -> None:
    """The figures outlive the connection and controller that read them."""
    if entry.data.get(CONF_PROTOCOL_VARIANT) != IOBED:
        return

    day = dt_util.now().date()

    @callback
    def expire(now: datetime) -> None:
        nonlocal day
        if now.date() == day:
            return
        day = now.date()
        for side, rating in state.SLEEP_RATING.items():
            if rating in coordinator.controller_state:
                coordinator.handle_controller_state_updates(*state.sleep(side, 0, 0, 0, 0))

    # Every hour, since a clock change can skip midnight.
    entry.async_on_unload(async_track_time_change(hass, expire, minute=0, second=0))
