"""Learn an action's result on receivers that only stream their state."""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING

from .state import LEGACY_LIGHT_REPORT_WAIT_SECONDS

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator


class FirstReport:
    """The first status report a passive receiver sends on each connection.

    It arrives seconds after connecting, later than a released link stays open.
    """

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        self._coordinator = coordinator
        self._arrived = asyncio.Event()
        self._hold: asyncio.Task[None] | None = None

    def arrived(self) -> None:
        """Note that the bed reports on the current link."""
        self._arrived.set()

    def link_lost(self) -> None:
        """Wait for a new first report on the next link."""
        self._arrived.clear()
        if self._hold is not None:
            self._hold.cancel()
            self._hold = None

    def hold_link(self) -> None:
        """Keep the link an action just used until the bed has reported.

        Never opens a link and leaves the command lane free. A disconnect,
        such as a sequential pair switching sides, ends it.
        """
        if self._arrived.is_set() or (self._hold is not None and not self._hold.done()):
            return
        self._hold = self._coordinator.entry.async_create_background_task(
            self._coordinator.hass, self._async_hold(), "Malouf first status report"
        )

    async def _async_hold(self) -> None:
        with self._coordinator.hold_command_connection(), contextlib.suppress(TimeoutError):
            async with asyncio.timeout(LEGACY_LIGHT_REPORT_WAIT_SECONDS):
                await self._arrived.wait()
