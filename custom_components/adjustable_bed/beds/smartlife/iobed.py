"""iOBED: the mobile frames at its own pace, with today's sleep and no history."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from homeassistant.util import dt as dt_util

from ...codec import smartlife as wire
from ...errors import invalid
from ...profiles import smartlife as app
from . import state
from .mobile import MobileController

if TYPE_CHECKING:
    from homeassistant.util.json import JsonObjectType

    from ..entity_specs import ControllerStateSensorSpec
    from ..lifecycle import ControllerSession
    from .link import Link


class IobedController(MobileController):
    _sleep_side = "L"
    _sleep_due = 0.0

    def _receive(self, link: Link, frame: str) -> None:
        super()._receive(link, frame)
        reply = self.mobile.reports.pop(("QR", ""), None)
        if reply is None or not isinstance(reply.value, tuple):
            return
        # The app credits the sleeper it asked about.
        side = frame[3] if frame[3] in "LR" else self._sleep_side
        if side in self.profile.sides:
            values = [v for v in reply.value if isinstance(v, int)]
            self.forward_controller_state_updates(*state.sleep(side, *values))

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()
        link = self.link
        if self.mobile.ready:
            return
        await self.request(link, wire.VERSION, wait=False)
        await self.status("L")
        await self.request(link, wire.clock(dt_util.now()), required=False)
        await asyncio.sleep(app.IOBED_STEP)
        await self._read_sleep(link, "L")
        await asyncio.sleep(app.IOBED_STEP)
        await self.request(link, wire.ALARMS, required=False)
        self._check(link)
        self.mobile.ready = True

    async def async_refresh_diagnostics(self) -> None:
        link = self.link
        if link.settings_read:
            await self.status(self.mobile.selected, app.IOBED_POLL)
            if asyncio.get_running_loop().time() >= self._sleep_due:
                await self._read_today(link)
            return
        # The app reads the other sleeper and the settings when their tabs open.
        session, selected = self.mobile, self.mobile.selected
        try:
            for side in self.profile.sides:
                if side != selected:
                    await self.status(side)
        finally:
            session.selected = selected
        await self.settings()
        link.settings_read = True

    async def status(self, side: str, gap: float | None = None) -> None:
        await super().status(side, app.IOBED_STEP if gap is None else gap)

    def passive_readings(self, side: str) -> JsonObjectType:
        return {}

    async def settings(self) -> None:
        link = self.link
        sides = self.profile.sides
        for request in (
            *(wire.self_check(side) for side in sides),
            # The app reads the right side of a one-zone mattress too.
            wire.relief("L"),
            None,
            wire.relief("R"),
            *(wire.duration(side) for side in sides),
        ):
            self._check(link)
            if request is None:
                await asyncio.sleep(app.IOBED_RELIEF)
            else:
                await self.request(link, request, required=False)
        await self._read_today(link)

    async def _read_today(self, link: Link) -> None:
        for side in self.profile.sides:
            await self._read_sleep(link, side)
        self._sleep_due = asyncio.get_running_loop().time() + app.IOBED_SLEEP

    async def _read_sleep(self, link: Link, side: str) -> None:
        self._sleep_side = side
        await self.request(link, wire.today(side), required=False)

    async def _set_level(self, link: Link, side: str, level: int) -> None:
        """The reply carries the level and whether the mattress still adjusts."""
        if not self._ready(side):
            raise invalid("smartlife_busy")
        await self.request(link, wire.firmness(side, level), track=True)

    async def _read_back(self, link: Link, request: wire.Request) -> None:
        # A stop is read back at once, the minutes after a pause.
        if request.prefix.startswith("<RS"):
            await asyncio.sleep(app.IOBED_STEP)
        await self.request(link, request)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (*super().controller_state_sensor_specs, *state.sleep_sensors(self.profile))
