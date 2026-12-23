"""What both Bryte mattress generations share around their Bluetooth link."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from ...codec import bryte as wire
from ...codec.bryte import Side
from ...command_scheduler import copy_context_without_command, note_frame_skipped
from ...errors import BedNotConnectedError, invalid
from ...profiles import bryte as app
from ..base import BedController
from ..cancellation import settled
from ..entity_specs import MotorControlSpec
from .session import Link

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator


def sides(side: Side) -> tuple[Side, ...]:
    return (Side.LEFT, Side.RIGHT) if side == Side.BOTH else (side,)


class BryteMattress(BedController):
    """A mattress without base motors, driven over one validated link."""

    # Broadcasts whose length counts pairs instead of bytes.
    _paired_reports: tuple[int, ...] = ()

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._link: Link | None = None
        self._broadcasts = wire.Receiver(self._paired_reports)
        self._details: dict[str, object] = {}

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return ()

    @property
    def supports_motor_control(self) -> bool:
        return False

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def control_characteristic_uuid(self) -> str:
        return self._link.route.writer if self._link else app.V4.writer

    @property
    def stop_session_token(self) -> object | None:
        return self._link

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        return dict(self._details)

    def _format_command_trace_payload(self, command: bytes) -> None:
        return None

    def _live(self) -> Link:
        if not self._link or not self._link.ready:
            raise BedNotConnectedError()
        self._link.check()
        return self._link

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        client = self.client
        if not client:
            raise BedNotConnectedError()
        if self._link:
            self._live()
            return
        link = Link(
            client,
            self.ble_lock,
            lambda: self._link is link and self.client is client,
            self._broadcast,
        )
        self._link = link
        try:
            await self._open(link)
        except BaseException as err:
            if self._link is link:
                self.on_disconnect()
                await settled(link.close())
            if isinstance(err, ValueError):
                raise invalid("bryte_reply") from None
            raise

    async def _open(self, link: Link) -> None:
        """Validate the mattress and prove that it answers on this link."""
        raise NotImplementedError

    def _broadcast(self, data: bytes) -> None:
        """Read one report from the live mattress."""
        raise NotImplementedError

    def _reset_session(self) -> None:
        """Forget what only this connection knew."""
        raise NotImplementedError

    async def stop_notify(self) -> None:
        link = self._link
        self.on_disconnect()
        if link:
            await link.close()

    def on_disconnect(self) -> None:
        if self._link:
            self._link.invalidate()
        self._link = None
        self._reset_session()
        self._broadcasts = wire.Receiver(self._paired_reports)
        self._details.clear()

    def _queue(self, link: Link, action: Callable[[], Any]) -> None:
        async def run(ctrl: BedController) -> None:
            if ctrl is self and self._link is link:
                await action()

        async def ordered() -> None:
            await self._coordinator.async_execute_controller_command(
                run,
                cancel_running=False,
                resource="configuration",
                admit_if=lambda: self._link is link,
            )

        copy_context_without_command().run(self._coordinator.hass.async_create_task, ordered())

    async def firmness(
        self,
        side: Side,
        mode: str,
        values: Sequence[int] = (),
        *,
        target: int = 50,
        level: float | None = None,
        code: str = "default",
    ) -> None:
        raise invalid("bryte_feature")

    async def play(
        self, side: Side, content_id: str, duration: int, timeline: str, device: str = ""
    ) -> None:
        raise invalid("bryte_feature")

    async def stop_motion(
        self, side: Side, *, wake_only: bool = False, device: str | None = None
    ) -> None:
        raise invalid("bryte_feature")

    async def preferences(self, side: Side, settings: Mapping[str, Any]) -> None:
        raise invalid("bryte_feature")

    async def control(self, side: Side, action: str, *, minutes: int = 0) -> None:
        raise invalid("bryte_feature")

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._unsupported()

    async def _unsupported(self, memory_num: int | None = None) -> None:
        note_frame_skipped()
        raise self.not_supported("adjustable base motors or position presets")

    move_head_up = move_head_down = move_head_stop = _unsupported
    move_back_up = move_back_down = move_back_stop = _unsupported
    move_legs_up = move_legs_down = move_legs_stop = _unsupported
    move_feet_up = move_feet_down = move_feet_stop = _unsupported
    preset_flat = preset_memory = program_memory = _unsupported
