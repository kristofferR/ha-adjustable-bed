"""The Nowsleep family of remotes: held movement, presets and memory positions."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING

from bleak.exc import BleakError

from ..codec import richmat
from ..codec.okin_cb37 import is_movement, parse_save_reply
from ..command_scheduler import current_command_context
from ..const import CONF_PRODUCT_TYPE
from ..errors import BedNotConnectedError, failed, invalid
from ..execution import ExecutionCapabilities
from ..profiles import nowsleep as app
from .base import BedController, require_controller
from .cancellation import cancellable
from .catalog_buttons import save_button
from .entity_specs import ControllerButtonSpec, MotorControlSpec
from .lifecycle import CapabilitySnapshotPolicy
from .richmat_stop import RichmatStop, ends_position

if TYPE_CHECKING:
    from bleak import BleakClient, BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from ..profiles.richmat_stop import StopKeys
    from .builder import BuildContext
    from .lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)
_WRITABLE = frozenset({"write", "write-without-response"})


@dataclass(frozen=True, slots=True)
class _Link:
    client: BleakClient
    route: app.Route
    writer: BleakGATTCharacteristic
    notifier: BleakGATTCharacteristic | None

    @property
    def response(self) -> bool:
        """The app's write type, or the only one the characteristic has."""
        preferred = self.route.prefers_response
        wanted = "write" if preferred else "write-without-response"
        return preferred if wanted in self.writer.properties else not preferred


def _find_link(box: app.ControlBox, client: BleakClient) -> _Link | None:
    """The first of the box's services that also has its write characteristic."""
    for route in box.routes:
        for service in client.services:
            if service.uuid.lower() != route.service:
                continue
            writer = service.get_characteristic(route.write)
            if writer is not None and _WRITABLE.intersection(writer.properties):
                return _Link(client, route, writer, service.get_characteristic(route.notify))
    return None


async def _move(axis: str, up: bool, controller: BedController) -> None:
    await require_controller(controller, NowsleepController).move(axis, up)


async def _save_memory(slot: int, controller: BedController) -> None:
    await controller.program_memory_confirmed(slot)


class NowsleepController(RichmatStop):
    """Drive one control box. The bed reports nothing but its answer to a save."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        box: app.ControlBox,
        snapshot: Mapping[str, object] | None = None,
    ) -> None:
        super().__init__(coordinator)
        self._box = box
        saved = snapshot.get("route") if snapshot else None
        # Only a connection tells which of the box's routes this bed has.
        self._route = next((route for route in box.routes if route.key == saved), None)
        self._link: _Link | None = None
        for route in box.routes:
            if route.interrupt is not None:
                self.position_frames = frozenset(
                    frame for key, frame in route.frames.items()
                    if key in ("flat", "zero_g", "lounge") or key.startswith("memory_")
                )
                self.motor_frames = frozenset(
                    frame for key, frame in route.frames.items() if key.endswith(("_up", "_down"))
                )
        self._save_reply: asyncio.Future[bool] | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        if self._link is not None:
            return self._link.writer.uuid
        return (self._route or self._box.routes[0]).write

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def execution(self) -> ExecutionCapabilities:
        return self._box.execution

    # Connection

    async def async_on_connect(self, session: ControllerSession) -> None:
        client = session.client
        if client is None or not session.is_current():
            raise BedNotConnectedError
        link = _find_link(self._box, client)
        if link is None:
            raise BedNotConnectedError("bed_missing_service")
        self._link, self._route = link, link.route
        if self._box.save_slots is None:
            session.persist_capability_snapshot()
        await self._subscribe(link)
        if link.route.greeting is not None:
            await self._send(link, link.route.greeting, asyncio.Event(), counted=False)

    async def _subscribe(self, link: _Link) -> None:
        """Listen as the apps do. Every control works without it."""
        notifier = link.notifier
        if notifier is None or not {"notify", "indicate"}.intersection(notifier.properties):
            return

        def receive(_char: BleakGATTCharacteristic, data: bytearray) -> None:
            self.forward_raw_notification(notifier.uuid, bytes(data))
            reply = self._save_reply
            if reply is None or reply.done():
                return
            if (saved := parse_save_reply(bytes(data), app.MEMORY_1)) is not None:
                reply.set_result(saved)

        try:
            async with self._ble_lock:
                await link.client.start_notify(notifier, receive)
        except (BleakError, TimeoutError):
            _LOGGER.debug("Could not subscribe to the bed", exc_info=True)

    @property
    def capability_snapshot_policy(self) -> CapabilitySnapshotPolicy:
        return CapabilitySnapshotPolicy(deferred_reload=True)

    def capability_snapshot(self) -> dict[str, object] | None:
        return {"route": self._route.key} if self._route is not None else None

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True  # The apps read no Device Information.

    def on_disconnect(self) -> None:
        self._link = None

    def _live(self) -> _Link:
        link = self._link
        if link is None or self.client is not link.client or not link.client.is_connected:
            raise BedNotConnectedError
        return link

    # Writes

    async def _send(
        self,
        link: _Link,
        frame: bytes,
        cancel: asyncio.Event | None = None,
        repeat_count: int = 1,
        repeat_delay_ms: int = app.REPEAT_MS,
        *,
        counted: bool = True,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        await self._write_gatt_with_retry(
            link.writer.uuid,
            frame,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel,
            response=link.response,
            wall_clock_pacing=True,
            characteristic=link.writer,
            expected_client=link.client,
            settle_write=True,
            track_command_write=counted,
            on_submit=on_submit,
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = app.REPEAT_MS,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._send(self._live(), command, cancel_event, repeat_count, repeat_delay_ms)

    async def _release(self, link: _Link) -> None:
        # A fresh event, so the Stop that ended the movement cannot hold this back.
        await self._send(link, link.route.frames[app.STOP], asyncio.Event(), counted=False)
        if (context := current_command_context()) is not None:
            context.cleanup_stop_sent = True

    @property
    def stop_keys(self) -> StopKeys | None:
        return self._route.stop_keys if self._route is not None else None

    async def _write_stop_key(self, code: int) -> None:
        link = self._live()
        single = len(link.route.frames[app.STOP]) == 1
        await self._send(link, richmat.function(code, single=single), asyncio.Event())

    def _needs_release(self, frame: bytes) -> bool:
        interrupted = self._route is not None and self._route.interrupt is not None
        return is_movement(frame) if interrupted else super()._needs_release(frame)

    @ends_position
    async def stop_all(self) -> None:
        link = self._live()
        if (interrupt := link.route.interrupt) is None:
            await self._release(link)
            return
        await self._stop_then_interrupt(
            lambda: self._release(link),
            lambda: self._send(link, interrupt, asyncio.Event()),
        )

    # Movement

    def motor_pulse_settings(self) -> tuple[int, int]:
        return super().motor_pulse_settings()[0], app.REPEAT_MS

    async def move(self, axis: str, up: bool) -> None:
        link = self._live()
        frame = link.route.frames[f"{axis}_{'up' if up else 'down'}"]
        refreshes = self.leased_hold_refreshes(app.REPEAT_MS) or self.motor_pulse_settings()[0]
        submitted = False

        def mark_submitted() -> None:
            nonlocal submitted
            submitted = True

        async def release() -> None:
            if submitted:
                await self._release(link)

        async with self.releasing(release):
            await self._send(link, frame, repeat_count=refreshes, on_submit=mark_submitted)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                axis,
                axis,
                partial(_move, axis, True),
                partial(_move, axis, False),
                lambda ctrl: ctrl.stop_all(),
                max_angle=45 if axis == "legs" else 68,
                # Both motors at once, so either motor's stop or reversal must end it.
                scheduler_resource="motor:*" if axis == "all_motors" else None,
                # The one stop frame ends every motor.
                stop_scope="side",
            )
            for axis in ("back", "legs", "all_motors")
        )

    async def move_back_up(self) -> None:
        await self.move("back", True)

    async def move_back_down(self) -> None:
        await self.move("back", False)

    async def move_legs_up(self) -> None:
        await self.move("legs", True)

    async def move_legs_down(self) -> None:
        await self.move("legs", False)

    async def _no_motor(self) -> None:
        raise self.not_supported("this motor")

    move_head_up = move_head_down = move_feet_up = move_feet_down = _no_motor
    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all

    # Presets and memory

    async def _press(self, control: str) -> None:
        link = self._live()
        await self._send(link, link.route.frames[control])

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    supports_preset_lounge = supports_memory_presets = supports_preset_zero_g

    async def preset_flat(self) -> None:
        await self._press("flat")

    async def preset_zero_g(self) -> None:
        await self._press("zero_g")

    async def preset_lounge(self) -> None:
        await self._press("lounge")

    @property
    def memory_slot_count(self) -> int:
        return len(self._box.routes[0].slots("memory"))

    async def preset_memory(self, memory_num: int) -> None:
        self._check_slot(memory_num)
        await self._press(f"memory_{memory_num}")

    def _check_slot(self, slot: int) -> None:
        if not 1 <= slot <= self.memory_slot_count:
            raise invalid(
                "invalid_preset_number",
                device_name=self._coordinator.name,
                max_preset=str(self.memory_slot_count),
                requested_preset=str(slot),
            )

    @property
    def _save_slots(self) -> tuple[int, ...]:
        if self._box.save_slots is not None:
            return self._box.save_slots
        return self._route.slots("save") if self._route is not None else ()

    @property
    def supports_memory_programming(self) -> bool:
        return bool(self._save_slots)

    def is_memory_slot_programmable(self, memory_num: int) -> bool:
        return memory_num in self._save_slots

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(self._save_slots)

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        self._check_slot(memory_num)
        link = self._live()
        if memory_num not in link.route.slots("save"):
            raise self.not_supported(f"saving memory {memory_num}")
        if not link.route.confirms_save:
            await self._press(f"save_{memory_num}")
            return
        reply = self._save_reply = asyncio.get_running_loop().create_future()
        try:
            await self._press(f"save_{memory_num}")
            saved = await cancellable(self._saved(reply), self._coordinator.cancel_command)
        except TimeoutError as err:
            raise failed("nowsleep_not_saved", device_name=self._coordinator.name) from err
        finally:
            self._save_reply = None
        if not saved:
            raise failed("nowsleep_save_refused", device_name=self._coordinator.name)

    @staticmethod
    async def _saved(reply: asyncio.Future[bool]) -> bool:
        async with asyncio.timeout(app.SAVE_REPLY_SECONDS):
            return await reply

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return tuple(
            save_button(
                f"program_memory_{slot}",
                f"Save memory {slot}",
                partial(_save_memory, slot),
                enforce_confirmation=True,
            )
            for slot in self._save_slots
        )


async def build_controller(ctx: BuildContext) -> NowsleepController:
    box = app.APPS[ctx.bed_type].get(str(ctx.data.get(CONF_PRODUCT_TYPE)))
    if box is None:
        raise invalid("option_unavailable")
    return NowsleepController(ctx.coordinator, box, ctx.stored_capabilities(ctx.bed_type))
