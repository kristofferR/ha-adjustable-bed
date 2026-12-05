"""Serialize a receiver-requested clock reply on its original connection."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Coroutine
from contextvars import Context
from typing import TYPE_CHECKING, Any

from bleak.exc import BleakError

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ..base import BedController

_LOGGER = logging.getLogger(__name__)


def queue_clock_reply(
    coordinator: AdjustableBedCoordinator,
    current: Callable[[], bool],
    reply: Callable[[BedController], Coroutine[Any, Any, None]],
    delay: float = 0,
) -> asyncio.Task[None]:
    async def answer() -> None:
        if delay:
            await asyncio.sleep(delay)
        try:
            await coordinator.async_execute_controller_query(
                reply, run_if=current, skip_disconnect=True, preserve_idle_deadline=True
            )
        except asyncio.CancelledError, OSError, BleakError:
            _LOGGER.debug("Receiver clock reply did not complete", exc_info=True)

    # Notifications can arrive during a command's write. The new operation
    # needs its own admission instead of inheriting the writer's reservation.
    return Context().run(coordinator.hass.async_create_task, answer())
