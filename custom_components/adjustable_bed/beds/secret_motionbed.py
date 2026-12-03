"""Secret Motion Bed's Nordic UART session and cancellable controls."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Generator, Iterable
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError

from ..command_scheduler import (
    capture_caller_cancellation,
    current_command_context,
    note_frame_skipped,
)
from ..const import (
    BED_TYPE_SECRET_MOTIONBED,
    CONF_BED_TYPE,
    CONF_SECRET_MOTIONBED_RECEIVER,
    CONF_SIDE,
    SIDE_LEFT,
    SIDE_RIGHT,
)
from ..errors import BedNotConnectedError, invalid
from ..profiles import secret_motionbed as app
from .base import BedController
from .cancellation import cancellable, settled
from .entity_specs import ControllerMotorHoldSpec, MotorControlSpec
from .gatt_write import GattWriteDeadlineExpired

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..command_scheduler import CommandContext
    from ..coordinator import AdjustableBedCoordinator
    from ..execution import ExecutionCapabilities
    from .builder import BuildContext

_WRITE_TIMEOUT_S: Final = 2.0


@dataclass(slots=True)
class _Link:
    client: BleakClient
    writer: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic
    ready: bool = False
    init_reply: asyncio.Event | None = None
    stop_echo: asyncio.Event | None = None
    preset_busy: asyncio.Future[float] | None = None
    paired_disconnect: asyncio.Event | None = None


def require_roles(client: BleakClient) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic]:
    """Resolve exact property-qualified roles within the same UART service."""
    services = [item for item in client.services if item.uuid.lower() == app.SERVICE]
    if len(services) != 1:
        raise BedNotConnectedError("secret_motionbed_gatt")
    characteristics = services[0].characteristics
    writers = [item for item in characteristics if item.uuid.lower() == app.WRITE]
    notifiers = [item for item in characteristics if item.uuid.lower() == app.NOTIFY]
    if (
        len(writers) != 1
        or len(notifiers) != 1
        or "write-without-response" not in writers[0].properties
        or writers[0].max_write_without_response_size < len(app.INIT)
        or "notify" not in notifiers[0].properties
        or sum(item.uuid.lower() == app.CCCD for item in notifiers[0].descriptors) != 1
    ):
        raise BedNotConnectedError("secret_motionbed_gatt")
    return writers[0], notifiers[0]


class SecretMotionBedController(BedController):
    """Admit one owner-selected receiver and keep its command state link-local."""

    def __init__(self, coordinator: AdjustableBedCoordinator, *, primary: bool = True) -> None:
        super().__init__(coordinator)
        self._link: _Link | None = None
        self._primary = primary

    @property
    def control_characteristic_uuid(self) -> str:
        return app.WRITE

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def requires_linked_live_readiness(self) -> bool:
        return True

    @property
    def paired_abort_requires_registered_stop(self) -> bool:
        return True

    @property
    def stop_on_active_sequential_link(self) -> bool:
        return True

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def supports_preset_tv(self) -> bool:
        return True

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        def with_hold(spec: MotorControlSpec) -> MotorControlSpec:
            async def timed(controller: BedController, up: bool, duration_ms: int) -> None:
                await controller.hold_control(f"{spec.key}_{'up' if up else 'down'}", duration_ms)

            return replace(
                spec,
                hold=ControllerMotorHoldSpec(
                    f"{spec.key}_up", f"{spec.key}_down", stop_scope="side", press_hold_ms=None,
                ),
                scheduler_resource="motor:*",
                timed_move_fn=timed,
            )

        return tuple(with_hold(spec) for spec in super().motor_control_specs[:2])

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(app.MOVES)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in app.MOVES or not 1 <= duration_ms <= app.MAX_HOLD_MS:
            raise invalid("secret_motionbed_hold")

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        await self._move(control, self.leased_hold_ms(duration_ms))

    def _is_current(self, link: _Link) -> bool:
        return self._link is link and self.client is link.client and link.client.is_connected

    def _require_current(self, link: _Link) -> None:
        if not self._is_current(link):
            raise BedNotConnectedError()

    def _ready_link(self) -> _Link:
        link = self._link
        if link is None or not link.ready:
            raise BedNotConnectedError("secret_motionbed_init")
        self._require_current(link)
        return link

    async def async_validate_linked_readiness(self) -> None:
        self._ready_link()

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        client = self.client
        data = self._coordinator.entry.data
        address = self._coordinator.address
        if not app.address_matches(address, data.get(CONF_SECRET_MOTIONBED_RECEIVER)):
            raise BedNotConnectedError("secret_motionbed_selection")
        if client is None or not client.is_connected or not app.address_matches(address, client.address):
            raise BedNotConnectedError("secret_motionbed_gatt")
        if self._link is not None and self._is_current(self._link) and self._link.ready:
            return

        writer, notify = require_roles(client)
        link = self._link = _Link(client, writer, notify)
        try:
            await client.start_notify(notify, partial(self._notification, link))
            await asyncio.sleep(app.INIT_DELAY_S)
            reply = asyncio.Event()
            loop = asyncio.get_running_loop()
            submitted_at = loop.time()

            def arm_init() -> None:
                nonlocal submitted_at
                submitted_at = loop.time()
                link.init_reply = reply

            for _ in range(app.INIT_ATTEMPTS):
                self._require_current(link)
                with suppress(BleakError, OSError, TimeoutError):
                    await self._write(link, app.INIT, asyncio.Event(), setup=True, on_submit=arm_init)
                if await _wait_signal(reply, submitted_at + app.INIT_WAIT_S - loop.time()):
                    self._require_current(link)
                    link.init_reply = None
                    link.ready = True
                    return
            raise BedNotConnectedError("secret_motionbed_init")
        except BaseException:
            if self._is_current(link):
                with suppress(Exception):
                    await settled(self.stop_notify())
            raise

    def _notification(
        self, link: _Link, sender: BleakGATTCharacteristic, data: bytearray,
    ) -> None:
        if not self._is_current(link) or sender.handle != link.notify.handle:
            return
        packet = bytes(data)
        self.forward_raw_notification(sender.uuid, packet)
        if not link.ready:
            if link.init_reply is not None and packet.startswith(app.INIT_PREFIX):
                link.init_reply.set()
        elif self._primary:
            if link.stop_echo is not None and packet.startswith(app.STOP):
                link.stop_echo.set()
            elif (
                (busy := link.preset_busy) is not None
                and not busy.done()
                and app.preset_busy(packet)
            ):
                busy.set_result(asyncio.get_running_loop().time())

    def on_disconnect(self) -> None:
        link, self._link = self._link, None
        if link is not None:
            if link.paired_disconnect is not None:
                link.paired_disconnect.set()
            if link.init_reply is not None:
                link.init_reply.set()
            if link.stop_echo is not None:
                link.stop_echo.set()

    async def stop_notify(self) -> None:
        link = self._link
        self.on_disconnect()
        if link is not None and self.client is link.client and link.client.is_connected:
            await link.client.stop_notify(link.notify)

    async def _write(
        self,
        link: _Link,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        setup: bool = False,
        on_submit: Callable[[], None] | None = None,
        deadline: float | None = None,
        ordered: bool = False,
    ) -> None:
        caller_is_cancelling = capture_caller_cancellation()
        context = current_command_context()
        pair = _PAIRED_OPERATION.get() if ordered else None

        def before_write() -> None:
            scheduler_cancel = context.caller_is_cancelling if ordered and context is not None else None
            if caller_is_cancelling() or (scheduler_cancel is not None and scheduler_cancel()):
                note_frame_skipped()
                raise asyncio.CancelledError
            if deadline is not None and asyncio.get_running_loop().time() >= deadline:
                note_frame_skipped()
                raise GattWriteDeadlineExpired()
            if pair is not None:
                try:
                    pair.require_original_links(link)
                except BedNotConnectedError:
                    note_frame_skipped()
                    raise
            self._require_current(link)

        async def send() -> None:
            self._require_current(link)
            await self._write_gatt_with_retry(
                app.WRITE, frame, cancel_event=cancel, response=False, characteristic=link.writer,
                expected_client=link.client, before_write=before_write,
                track_command_write=not setup, settle_write=True, write_timeout=_WRITE_TIMEOUT_S,
                on_submit=on_submit,
            )

        if ordered and context is not None and context.paired_frame is not None:
            await context.paired_frame(send)
        else:
            await send()

    def _track_release(self, link: _Link) -> None:
        context = current_command_context()
        if context is not None and context.group_id is not None:
            async def release_original(operation: CommandContext) -> None:
                if not operation.cleanup_stop_sent:
                    await self._release(link)
                    operation.cleanup_stop_sent = True

            context.paired_abort_stop = release_original

    async def _release(self, link: _Link) -> None:
        self._require_current(link)
        echo = asyncio.Event()
        loop = asyncio.get_running_loop()
        submitted_at = loop.time()

        def arm_stop() -> None:
            nonlocal submitted_at
            submitted_at = loop.time()
            if self._primary:
                link.stop_echo = echo

        cancel = asyncio.Event()
        try:
            # STOP can safely be repeated even when submission failed ambiguously.
            with suppress(BleakError, OSError, TimeoutError):
                await self._write(link, app.STOP, cancel, on_submit=arm_stop)
            echoed = await _wait_signal(echo, submitted_at + app.STOP_WAIT_S - loop.time())
            self._require_current(link)
            if not echoed:
                await self._write(link, app.STOP, cancel)
            if (context := current_command_context()) is not None:
                context.cleanup_stop_sent = True
        finally:
            link.stop_echo = None

    async def stop_all(self) -> None:
        link = self._ready_link()
        await settled(self._release(link))

    async def _move(self, control: str, duration_ms: int | None = None) -> None:
        link = self._ready_link()
        cancel = self._coordinator.cancel_command
        if duration_ms is None:
            context = current_command_context()
            presses = (
                context.pulse_count
                if context is not None and context.pulse_count is not None
                else self._coordinator.motor_pulse_count
            )
            duration_ms = self.leased_hold_ms(min(presses * app.REFRESH_MS, app.MAX_HOLD_MS))
        refresh = app.REFRESH_MS / 1000
        loop = asyncio.get_running_loop()
        deadline = loop.time() + duration_ms / 1000
        caller_is_cancelling = capture_caller_cancellation()
        submitted = False

        def on_submit() -> None:
            nonlocal submitted
            if not submitted:
                self._track_release(link)
            submitted = True

        async def release() -> None:
            if submitted:
                await self._release(link)

        async with self.releasing(release):
            if cancel.is_set():
                note_frame_skipped()
                return
            timeout = asyncio.timeout_at(deadline)
            try:
                async with timeout:
                    ticks = (duration_ms + app.REFRESH_MS - 1) // app.REFRESH_MS
                    for _ in range(ticks):
                        if cancel.is_set() or caller_is_cancelling() or loop.time() >= deadline:
                            note_frame_skipped()
                            break
                        until = min(deadline, loop.time() + refresh)
                        await cancellable(
                            self._write(
                                link, app.MOVES[control], cancel, on_submit=on_submit,
                                deadline=deadline, ordered=True,
                            ),
                            cancel,
                        )
                        if await _wait_signal(cancel, max(0, until - loop.time())):
                            break
            except GattWriteDeadlineExpired:
                pass
            except TimeoutError:
                if not timeout.expired():
                    raise

    async def _preset(self, choice: str) -> None:
        link = self._ready_link()
        cancel = self._coordinator.cancel_command
        pair = _PAIRED_OPERATION.get()
        loop = asyncio.get_running_loop()
        busy = pair.preset_busy if pair is not None else loop.create_future()
        frame = app.PRESETS[choice]
        submitted = completed = False

        def on_submit() -> None:
            nonlocal submitted
            submitted = True
            self._track_release(link)
            if self._primary:
                link.preset_busy = busy

        async def release() -> None:
            if submitted and not completed:
                await self._release(link)

        async def send_preset() -> None:
            await self._write(link, frame, cancel, on_submit=on_submit, ordered=True)
            if not self._primary and pair is None:
                return
            # The signature has no command ID. Associate it only while the
            # original command still owns its lane and link.
            try:
                async with asyncio.timeout(app.BUSY_RETRY_S):
                    reported_at = await asyncio.shield(busy)
            except TimeoutError:
                return
            await asyncio.sleep(max(0, reported_at + app.BUSY_RETRY_S - loop.time()))
            await self._write(link, frame, cancel, ordered=True)

        async with self.releasing(release):
            try:
                if cancel.is_set():
                    note_frame_skipped()
                    return
                await cancellable(send_preset(), cancel)
                completed = True
            finally:
                link.preset_busy = None

    async def move_head_up(self) -> None:
        await self._move("back_up")

    async def move_head_down(self) -> None:
        await self._move("back_down")

    async def move_feet_up(self) -> None:
        await self._move("legs_up")

    async def move_feet_down(self) -> None:
        await self._move("legs_down")

    move_back_up = move_head_up
    move_back_down = move_head_down
    move_legs_up = move_feet_up
    move_legs_down = move_feet_down
    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all

    async def preset_flat(self) -> None:
        await self._preset("flat")

    async def preset_zero_g(self) -> None:
        await self._preset("zero_g")

    async def preset_anti_snore(self) -> None:
        await self._preset("anti_snore")

    async def preset_tv(self) -> None:
        await self._move("back_up", app.TV_HOLD_MS)

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("receiver memory presets")

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported("receiver memory programming")


class SecretMotionBedPairOperation:
    """Keep an admitted Both command on the two sessions that accepted it."""

    def __init__(self, receivers: list[tuple[SecretMotionBedController, _Link]]) -> None:
        self._receivers = receivers
        self._disconnected = asyncio.Event()
        self.preset_busy: asyncio.Future[float] = asyncio.get_running_loop().create_future()

    @classmethod
    @contextmanager
    def admit(cls, controllers: Iterable[BedController | None]) -> Generator[SecretMotionBedPairOperation]:
        receivers: list[tuple[SecretMotionBedController, _Link]] = []
        for controller in controllers:
            if not isinstance(controller, SecretMotionBedController):
                raise BedNotConnectedError()
            receivers.append((controller, controller._ready_link()))

        operation = cls(receivers)
        for _, link in receivers:
            link.paired_disconnect = operation._disconnected
        try:
            yield operation
        finally:
            for _, link in receivers:
                link.paired_disconnect = None

    def require_original_links(self, writer_link: _Link | None = None) -> None:
        if (
            self._disconnected.is_set()
            or (writer_link is not None and writer_link.paired_disconnect is not self._disconnected)
            or not all(
                controller._coordinator.controller is controller and controller._is_current(link)
                for controller, link in self._receivers
            )
        ):
            self._disconnected.set()
            raise BedNotConnectedError()

    async def run(self, operation: Callable[[], Awaitable[None]]) -> None:
        async def run_admitted() -> None:
            self.require_original_links()
            await operation()
            self.require_original_links()

        caller_is_cancelling = capture_caller_cancellation()
        token = _PAIRED_OPERATION.set(self)
        try:
            await cancellable(run_admitted(), self._disconnected)
        except asyncio.CancelledError:
            # Loss wakes the peer during a refresh delay or preset reply window.
            # Its existing release still settles on its own link before failure.
            if self._disconnected.is_set() and not caller_is_cancelling():
                raise BedNotConnectedError() from None
            raise
        finally:
            _PAIRED_OPERATION.reset(token)


_PAIRED_OPERATION: Final[ContextVar[SecretMotionBedPairOperation | None]] = ContextVar(
    "secret_motionbed_paired_operation", default=None,
)


async def _wait_signal(signal: asyncio.Event, timeout: float) -> bool:
    if not signal.is_set() and timeout > 0:
        with suppress(TimeoutError):
            async with asyncio.timeout(timeout):
                await signal.wait()
    return signal.is_set()


async def build_controller(ctx: BuildContext) -> SecretMotionBedController:
    """Apply the primary notification role only to a homogeneous two-link pair."""
    from ..coordinator import ChildEntryView

    entry = ctx.coordinator.entry
    primary = not (
        isinstance(entry, ChildEntryView)
        and ctx.data.get(CONF_SIDE) == SIDE_RIGHT
        and (left := entry.paired_child(SIDE_LEFT)) is not None
        and left.get(CONF_BED_TYPE) == BED_TYPE_SECRET_MOTIONBED
    )
    return SecretMotionBedController(ctx.coordinator, primary=primary)
