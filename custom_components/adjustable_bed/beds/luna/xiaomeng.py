"""Luna's Xiaomeng text keys and cradle transition."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ...app_session import app_session
from ...codec import xiaomeng
from ...profiles import luna as app
from .frames import LunaFrameController
from .transport import Link

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator


@dataclass(slots=True)
class _Cradle:
    """When the last cradle resets itself. It keeps rocking across a reconnect."""

    until: float = 0.0


class LunaXiaomengController(LunaFrameController):
    tap_interrupts_position = True
    presets = app.XIAOMENG_PRESETS
    release_only_active_key = True
    extra_presets = (
        ("yoga", "Yoga"), ("game", "Gaming"), ("assist_rise", "Assist rise"), ("cradle", "Cradle"),
    )

    def __init__(self, coordinator: AdjustableBedCoordinator, route: app.Route) -> None:
        super().__init__(coordinator, route)
        self.position_frames = frozenset(xiaomeng.key_frame(key) for key in app.XIAOMENG_PRESETS.values())
        self.motor_frames = frozenset(self._motor_frames(control)[0] for control in self.held_control_options)
        self._cradle = app_session(
            coordinator.hass, coordinator.address, ("luna", route), _Cradle
        )
        self._identity_buffer = b""
        self._quiet_until = 0.0

    def _motor_frames(self, control: str) -> tuple[bytes, bytes]:
        key = app.XIAOMENG_KEYS[control]
        return xiaomeng.key_frame(key, pressed=True), xiaomeng.key_frame(key, pressed=False)

    def _frame_submitted(self, frame: bytes) -> None:
        super()._frame_submitted(frame)
        if frame == xiaomeng.key_frame(app.XIAOMENG_PRESETS["cradle"]):
            self._position_lasts(app.XIAOMENG_CRADLE_SECONDS)

    async def stop_all(self) -> None:
        interrupted = self._position_may_run
        await super().stop_all()
        if interrupted:
            self._cradle.until = 0.0

    async def _startup(self, link: Link) -> None:
        await self._send(link, xiaomeng.IDENTITY_QUERY, asyncio.Event(), delay_ms=1500, track=False)

    def _heartbeat_frame(self) -> bytes | None:
        return xiaomeng.IDENTITY_QUERY

    def _heartbeat_allowed(self) -> bool:
        return super()._heartbeat_allowed() and asyncio.get_running_loop().time() >= self._quiet_until

    def _receive(self, link: Link, payload: bytes) -> None:
        # The reply can contain the hardware address, which is private.
        self._identity_buffer = (self._identity_buffer + payload)[-256:]
        if xiaomeng.identity(self._identity_buffer) is not None:
            self._details["identity_received"] = True
            self._identity_buffer = b""

    def on_disconnect(self) -> None:
        self._identity_buffer = b""
        super().on_disconnect()

    async def _preset(self, name: str) -> None:
        key = app.XIAOMENG_PRESETS.get(name)
        if key is None:
            raise self.not_supported("Preset")
        link = self._live()
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        self._quiet_until = loop.time() + 3
        if name not in ("cradle", "flat") and loop.time() < self._cradle.until:

            def reset() -> None:
                self._cradle.until = 0.0

            await self._send(
                link, xiaomeng.key_frame(app.XIAOMENG_PRESETS["flat"]), cancel, on_written=reset
            )
            self._motion = True
            try:
                await self._wait(cancel, app.XIAOMENG_RESET_SECONDS)
            finally:
                self._motion = False

        def pressed() -> None:
            self._cradle.until = loop.time() + app.XIAOMENG_CRADLE_SECONDS if name == "cradle" else 0.0

        await self._send(link, xiaomeng.key_frame(key), cancel, on_written=pressed)
