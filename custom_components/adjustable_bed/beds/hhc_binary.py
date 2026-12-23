"""Remotes that write HHC ``$#`` binary keys to FFE1 and read nothing back.

Held motor keys, their zero-frame release and the other held keys. Which codes a
remote has, and what else it offers, comes from its own controller and profile.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from functools import partial
from itertools import chain, repeat
from math import ceil
from typing import TYPE_CHECKING, ClassVar, Final

from bleak.exc import BleakError

from ..codec.motomotion import binary_command
from ..command_scheduler import current_command_context
from ..errors import BedNotConnectedError
from ..execution import HOLD_CEILING_MS, ExecutionCapabilities
from ..profiles.hhc_binary import EXECUTION, INTERVAL_MS, SERVICE, STOP, TAP_MS, WRITE, Pair
from .base import BedController, require_controller
from .entity_specs import ControllerHoldSpec, MotorControlSpec
from .gatt_write import GattWriteDeadlineExpired, gatt_write_deadline

if TYPE_CHECKING:
    from bleak import BleakClient, BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .lifecycle import ControllerSession

_MAX_ANGLE: Final = {"legs": 45, "feet": 45}


@dataclass(frozen=True, slots=True)
class HeldKey:
    """A key repeated while held whose release sends nothing."""

    button: str
    code: int
    prelude: int | None = None


@dataclass(frozen=True, slots=True)
class _Link:
    client: BleakClient
    writer: BleakGATTCharacteristic


async def _axis(axis: str, up: bool, controller: BedController) -> None:
    await require_controller(controller, HhcBinaryController).move(axis, up)


class HhcBinaryController(BedController):
    """One write-only link. ``motors`` maps each axis to its up and down code."""

    release_sends: ClassVar[int]
    # Cover names that differ from the axis.
    axis_names: Mapping[str, str] = {}

    def __init__(
        self, coordinator: AdjustableBedCoordinator, motors: Mapping[str, Pair]
    ) -> None:
        super().__init__(coordinator)
        self._motors = motors
        self._link: _Link | None = None

    @property
    def held_keys(self) -> Mapping[str, HeldKey]:
        """The other held keys this remote has, by control name."""
        return {}

    @property
    def execution(self) -> ExecutionCapabilities:
        return EXECUTION

    @property
    def control_characteristic_uuid(self) -> str:
        return self._link.writer.uuid if self._link else WRITE

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    def _find_writer(self, client: BleakClient) -> BleakGATTCharacteristic | None:
        service = client.services.get_service(SERVICE)
        return service.get_characteristic(WRITE) if service is not None else None

    async def async_on_connect(self, session: ControllerSession) -> None:
        client = session.client
        if client is None or not session.is_current():
            raise BedNotConnectedError
        writer = self._find_writer(client)
        if writer is None or not {"write", "write-without-response"}.intersection(writer.properties):
            raise BedNotConnectedError("bed_missing_service")
        self._link = _Link(client, writer)

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True  # The apps read nothing.

    def on_disconnect(self) -> None:
        self._link = None

    def _live(self) -> _Link:
        link = self._link
        if link is None or self.client is not link.client or not link.client.is_connected:
            raise BedNotConnectedError
        return link

    async def _send(
        self,
        link: _Link,
        frame: bytes,
        repeat_count: int = 1,
        cancel: asyncio.Event | None = None,
        *,
        repeat_delay_ms: int = INTERVAL_MS,
        cleanup: bool = False,
        next_frame: Callable[[], bytes] | None = None,
    ) -> None:
        await self._write_gatt_with_retry(
            link.writer.uuid,
            frame,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel,
            # The apps write without a response wherever the bed allows it.
            response="write-without-response" not in link.writer.properties,
            wall_clock_pacing=True,
            characteristic=link.writer,
            expected_client=link.client,
            settle_write=True,
            track_command_write=not cleanup,
            command_factory=next_frame,
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = INTERVAL_MS,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._send(
            self._live(), command, repeat_count, cancel_event, repeat_delay_ms=repeat_delay_ms
        )

    async def _key(self, code: int, sends: int = 1, *, prelude: int | None = None) -> None:
        """Send a key, behind one prelude where the app puts one first."""
        frame = binary_command(code)
        if prelude is None:
            await self.write_command(frame, sends)
            return
        first = binary_command(prelude)
        frames = chain((first,), repeat(frame))
        await self._send(self._live(), first, sends + 1, next_frame=partial(next, frames))

    async def _release(self, link: _Link) -> None:
        """Send every zero frame. One that fails on a live link does not cost the others."""
        loop = asyncio.get_running_loop()
        errors: list[Exception] = []
        next_send = loop.time()
        for _ in range(self.release_sends):
            await asyncio.sleep(max(0, next_send - loop.time()))
            next_send = loop.time() + INTERVAL_MS / 1000
            try:
                # A fresh event, so the STOP that ended the movement cannot hold this back.
                await self._send(link, binary_command(STOP), cancel=asyncio.Event(), cleanup=True)
            except (BleakError, TimeoutError) as err:
                errors.append(err)
        if len(errors) == self.release_sends:
            raise errors[-1]
        if (context := current_command_context()) is not None:
            context.cleanup_stop_sent = True

    async def stop_all(self) -> None:
        await self._release(self._live())

    def motor_pulse_settings(self) -> tuple[int, int]:
        return super().motor_pulse_settings()[0], INTERVAL_MS

    async def move(self, axis: str, up: bool) -> None:
        if (codes := self._motors.get(axis)) is None:
            raise self.not_supported(f"the {axis} motor")
        link = self._live()
        refreshes = self.leased_hold_refreshes(INTERVAL_MS) or self.motor_pulse_settings()[0]
        async with self.releasing(lambda: self._release(link)):
            await self._send(link, binary_command(codes[0 if up else 1]), refreshes)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                axis,
                self.axis_names.get(axis, axis),
                partial(_axis, axis, True),
                partial(_axis, axis, False),
                lambda ctrl: ctrl.stop_all(),
                max_angle=_MAX_ANGLE.get(axis, 68),
                # Moves every motor, so any one motor's stop or reversal must end it.
                scheduler_resource="motor:*" if axis == "all_motors" else None,
                stop_scope="side",
            )
            for axis in self._motors
        )

    async def move_head_up(self) -> None:
        await self.move("head", True)

    async def move_head_down(self) -> None:
        await self.move("head", False)

    async def move_back_up(self) -> None:
        await self.move("back", True)

    async def move_back_down(self) -> None:
        await self.move("back", False)

    async def move_legs_up(self) -> None:
        await self.move("legs", True)

    async def move_legs_down(self) -> None:
        await self.move("legs", False)

    async def move_feet_up(self) -> None:
        await self.move("feet", True)

    async def move_feet_down(self) -> None:
        await self.move("feet", False)

    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(self.held_keys)

    def _hold_spec(self, control: str) -> ControllerHoldSpec:
        return ControllerHoldSpec(control, TAP_MS, tap_before_hold=True)

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        for control, held in self.held_keys.items():
            if held.button == key:
                return self._hold_spec(control)
        return None

    async def hold_control(self, control: str, duration_ms: int) -> None:
        """Repeat a key, for 30 seconds at most. Its release sends nothing, unlike a motor's."""
        if (key := self.held_keys.get(control)) is None:
            raise self.not_supported(control)
        hold_ms = min(self.leased_hold_ms(duration_ms), HOLD_CEILING_MS)
        deadline = asyncio.get_running_loop().time() + hold_ms / 1000
        with suppress(GattWriteDeadlineExpired):
            async with gatt_write_deadline(deadline):
                await self._key(key.code, ceil(hold_ms / INTERVAL_MS), prelude=key.prelude)
