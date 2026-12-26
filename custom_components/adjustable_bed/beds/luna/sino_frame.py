"""Luna's Sino frame properties, release and target acknowledgement."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

from ...codec import sino
from ...controller_state import StateKey
from ...profiles import luna as app
from ..base import require_controller
from ..entity_specs import ControllerNumberSpec
from .frames import LunaFrameController
from .transport import Link

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

_AXES: Final = {"back": 1, "lumbar": 2, "legs": 3}
_TARGETS: Final = {axis: StateKey[int | None](f"luna_{axis}_target") for axis in _AXES}


class LunaSinoFrameController(LunaFrameController):
    tap_interrupts_position = True
    presets = app.SINO_FRAME_PRESETS
    release_only_active_key = True
    extra_presets = (("lullaby", "Lullaby"), ("sleep", "Sleep"), ("leisure", "Leisure"), ("pregnancy", "Pregnancy"))

    def __init__(self, coordinator: AdjustableBedCoordinator, route: app.Route) -> None:
        super().__init__(coordinator, route)
        self.position_frames = frozenset((
            *(sino.control(2, 2, mode) for mode in (*app.SINO_FRAME_PRESETS.values(), *app.SINO_FRAME_MEMORY)),
            *(sino.control(10, axis, value) for axis in _AXES.values() for value in range(101)),
        ))
        self.motor_frames = frozenset(self._motor_frames(control)[0] for control in self.held_control_options)
        self._parser = sino.Replies()
        self._target_reply: tuple[int, int, asyncio.Future[None]] | None = None

    def _motor_frames(self, control: str) -> tuple[bytes, bytes]:
        motor, direction = control.rsplit("_", 1)
        axis = _AXES[motor]
        return sino.control(11, axis, 1 if direction == "up" else 2), sino.control(11, axis, 0)

    async def _send_clock(self, link: Link, cancel: asyncio.Event, *, track: bool) -> None:
        await self._send(link, sino.control(8, 4, 80), cancel, track=track)
        await self._send(link, sino.control(8, 3, int(datetime.now(UTC).timestamp())), cancel, track=track)

    async def _startup(self, link: Link) -> None:
        startup = asyncio.Event()
        await self._send_clock(link, startup, track=False)
        await self._send(link, sino.query((2, 1), (2, 2)), startup, track=False)

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        await self._send_clock(self._live(), self._coordinator.cancel_command, track=True)

    def _heartbeat_frame(self) -> bytes:
        return sino.query()

    async def _preset(self, name: str) -> None:
        if name == "pregnancy":
            # The app sends both targets at once, without waiting for the back to arrive.
            for axis, value in app.SINO_PREGNANCY_POSITIONS.items():
                with self.sent_state(_TARGETS[axis](value)):
                    await self.write_command(sino.control(10, _AXES[axis], value))
            return
        if (mode := app.SINO_FRAME_PRESETS.get(name)) is None:
            raise self.not_supported("Preset")
        await self.write_command(sino.control(2, 2, mode))

    @property
    def memory_slot_count(self) -> int:
        return len(app.SINO_FRAME_MEMORY)

    async def _memory(self, slot: int, *, save: bool) -> None:
        frame = sino.control(8, slot, 1) if save else sino.control(2, 2, app.SINO_FRAME_MEMORY[slot - 1])
        await self.write_command(frame)

    @property
    def supports_direct_position_control(self) -> bool:
        return True

    @property
    def supports_combined_position_control(self) -> bool:
        return True

    def validate_position_request(self, motor: str, position: float) -> None:
        if motor not in _AXES:
            raise self.not_supported("Set motor position")

    async def set_motor_positions(self, positions: Mapping[str, int]) -> None:
        for axis in positions:
            self.validate_position_request(axis, positions[axis])
        for axis, value in positions.items():
            if self._coordinator.cancel_command.is_set():
                break
            await self.set_motor_position(axis, value)

    async def set_motor_position(self, motor: str, position: int) -> None:
        self.validate_position_request(motor, position)
        link = self._live()
        route = _AXES[motor]
        position = min(100, max(0, position))
        reply = asyncio.get_running_loop().create_future()
        cancel = self._coordinator.cancel_command
        self._target_reply = (route, position, reply)
        try:
            with self.sent_state(_TARGETS[motor](position)):
                await self._send(link, sino.control(10, route, position), cancel)
            if not cancel.is_set():
                stopped = asyncio.create_task(cancel.wait())
                try:
                    done, _ = await asyncio.wait(
                        (reply, stopped), timeout=15, return_when=asyncio.FIRST_COMPLETED,
                    )
                    if reply in done:
                        reply.result()
                finally:
                    stopped.cancel()
                    await asyncio.gather(stopped, return_exceptions=True)
        finally:
            reply.cancel()
            self._target_reply = None

    def _receive(self, link: Link, payload: bytes) -> None:
        self.forward_raw_notification(link.rx.uuid if link.rx else link.tx.uuid, payload)
        for service, number, value, _, has_value in self._parser.feed(payload, asyncio.get_running_loop().time()):
            if service == 2 and number in (1, 2):
                self._details["fault" if number == 1 else "mode"] = value
            if service == 10 and has_value and self._target_reply is not None:
                axis, position, waiter = self._target_reply
                if number == axis and value == position and not waiter.done():
                    waiter.set_result(None)

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._parser = sino.Replies()
        if self._target_reply is not None:
            _, _, waiter = self._target_reply
            waiter.cancel()

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return tuple(
            ControllerNumberSpec(
                str(key), str(key), key, 0, 100, 1,
                lambda ctrl, value, motor=motor: require_controller(ctrl, LunaSinoFrameController).set_motor_position(motor, round(value)),
                assumed_state=True,
            )
            for motor, key in _TARGETS.items()
        )
