"""End massage and heating on time, as the app does: the unit is only told to stop."""

from __future__ import annotations

import logging
from collections.abc import Callable, Coroutine
from datetime import datetime
from typing import TYPE_CHECKING, Any, Final

from bleak.exc import BleakError
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later
from homeassistant.util import dt as dt_util

from ...command_scheduler import copy_context_without_command
from . import state

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

    from ...controller_state import ControllerState, StateKey
    from ...coordinator import AdjustableBedCoordinator
    from ..base import BedController

_LOGGER = logging.getLogger(__name__)
ATTEMPTS: Final = 5
RETRY_SECONDS: Final = 60


async def _end_massage(controller: BedController) -> None:
    from .controller import BTvibroController, require_controller

    await require_controller(controller, BTvibroController).set_massage(False)


async def _end_heat(controller: BedController) -> None:
    from .controller import BTvibroController, require_controller

    await require_controller(controller, BTvibroController).set_heat("off")


_SESSIONS: Final[
    dict[StateKey[float | None], tuple[str, Callable[[BedController], Coroutine[Any, Any, None]]]]
] = {
    state.MASSAGE_END: ("massage", _end_massage),
    state.HEAT_END: ("heating", _end_heat),
}


def watch_timers(
    hass: HomeAssistant, entry: ConfigEntry, coordinator: AdjustableBedCoordinator
) -> None:
    """Follow the published end times, which outlive a connection and its controller."""
    armed: dict[StateKey[float | None], tuple[float, Callable[[], None]]] = {}

    @callback
    def arm(key: StateKey[float | None], end: float, delay: float, attempts: int) -> None:
        label, turn_off = _SESSIONS[key]

        def running() -> bool:
            return coordinator.controller_state.get(key) == end

        async def end_session(controller: BedController) -> None:
            # A command ahead of this one may have extended or ended the session.
            if running():
                await turn_off(controller)

        async def due(_now: datetime) -> None:
            try:
                await coordinator.async_execute_controller_command(
                    end_session, cancel_running=False
                )
            except (HomeAssistantError, BleakError, OSError):
                _LOGGER.debug("Could not end the %s of %s", label, entry.title, exc_info=True)
            # A command that took its place leaves the session running without an error.
            if not running() or key not in armed:
                return
            if attempts > 1:
                arm(key, end, RETRY_SECONDS, attempts - 1)
            else:
                _LOGGER.warning(
                    "%s could not be reached to end its %s. Turn it off by hand",
                    entry.title,
                    label,
                )

        # The command that publishes an end time must not lend its place to the timer.
        armed[key] = end, copy_context_without_command().run(async_call_later, hass, delay, due)

    @callback
    def follow(current: ControllerState) -> None:
        for key in _SESSIONS:
            end = current.get(key)
            if key in armed:
                if armed[key][0] == end:
                    continue
                armed.pop(key)[1]()
            if end is not None:
                arm(key, end, max(0.0, end - dt_util.utcnow().timestamp()), ATTEMPTS)

    @callback
    def cancel() -> None:
        unregister()
        while armed:
            armed.popitem()[1][1]()

    unregister = coordinator.register_controller_state_callback(follow)
    entry.async_on_unload(cancel)
