"""Beyosa standard two-motor controls on one verified Jiecang F1 link."""

from __future__ import annotations

import asyncio
import sys
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS

from ...codec import jiecang as codec
from ...command_scheduler import (
    capture_caller_cancellation,
    current_command_context,
    note_frame_skipped,
)
from ...const import CONF_BEYOSA_CONFIRMED_ADDRESS, CONF_BEYOSA_RECEIVER
from ...errors import BedNotConnectedError
from ...profiles.jiecang import BEYOSA, BeyosaProfile, beyosa_confirmation_matches
from ..base import BedController, ProfileExecution
from ..cancellation import cancellable, settled

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from bleak import BleakClient
    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.service import BleakGATTServiceCollection

    from ...coordinator import AdjustableBedCoordinator
    from ...profiles.jiecang import Schedule
    from ..builder import BuildContext
    from ..entity_specs import MotorControlSpec
    from ..lifecycle import ControllerSession

_IO_TIMEOUT = 2.0


@dataclass(frozen=True, slots=True)
class _Link:
    client: BleakClient
    services: BleakGATTServiceCollection
    out: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic
    response: bool


class _MissedRefresh(Exception):
    """The pending direction frame reached its dispatch deadline."""


def _bluez_backend(client: BleakClient) -> BleakClientBlueZDBus | None:
    """Find native BlueZ through the HA wrapper without importing it on other hosts."""
    if "bleak.backends.bluezdbus.client" not in sys.modules:
        return None
    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus

    backend = getattr(client, "_backend", None)
    return backend if isinstance(backend, BleakClientBlueZDBus) else None


async def _write_bluez(
    link: _Link,
    backend: BleakClientBlueZDBus,
    frame: bytes,
    admit: Callable[[], None],
    on_submit: Callable[[], None] | None,
) -> None:
    """Settle each WriteValue before retrying a rejected attempt under admission."""
    from bleak.backends.bluezdbus import defs
    from bleak.backends.bluezdbus.utils import assert_gatt_reply
    from dbus_fast.message import Message
    from dbus_fast.signature import Variant

    bus = backend._bus
    while (
        bus is not None
        and backend._bus is bus
        and getattr(link.client, "_backend", None) is backend
    ):
        message = Message(
            destination=defs.BLUEZ_SERVICE,
            path=link.out.obj[0],
            interface=defs.GATT_CHARACTERISTIC_INTERFACE,
            member="WriteValue",
            signature="aya{sv}",
            body=[frame, {"type": Variant("s", "request" if link.response else "command")}],
        )
        admit()
        if on_submit is not None:
            on_submit()
        reply = await bus.call(message)
        if reply.error_name != defs.BLUEZ_ERROR_IN_PROGRESS:
            assert_gatt_reply(reply)
            return
        # BlueZ rejected this call. Check admission again before the next poll.
        admit()
        await asyncio.sleep(0.01)
    note_frame_skipped()
    raise BedNotConnectedError()


def select_link(client: BleakClient | None, data: Mapping[str, object]) -> _Link:
    """Require the selected address and an isolated, complete GATT tuple."""
    address = data.get(CONF_ADDRESS)
    choice = data.get(CONF_BEYOSA_RECEIVER)
    route = BEYOSA.receivers.get(choice) if isinstance(choice, str) else None
    if (
        client is None
        or not client.is_connected
        or not beyosa_confirmation_matches(address, data.get(CONF_BEYOSA_CONFIRMED_ADDRESS))
        or not beyosa_confirmation_matches(client.address, address)
        or route is None
    ):
        raise BedNotConnectedError("beyosa_receiver")

    roles = (route.write_uuid, route.notify_uuid, route.name_uuid)
    known_services = {transport.service_uuid for transport in codec.TRANSPORTS.values()}
    known_roles = {
        uuid
        for transport in codec.TRANSPORTS.values()
        for uuid in (transport.write_uuid, transport.notify_uuid, transport.name_uuid)
        if uuid
    }
    services = client.services
    matching_services = [service for service in services if service.uuid.lower() in known_services]
    if len(matching_services) != 1 or matching_services[0].uuid.lower() != route.service_uuid:
        raise BedNotConnectedError("beyosa_receiver")
    service = matching_services[0]
    members: dict[str, BleakGATTCharacteristic] = {}
    for discovered in services:
        for characteristic in discovered.characteristics:
            uuid = characteristic.uuid.lower()
            if uuid not in known_roles:
                continue
            if discovered is not service or uuid not in roles or uuid in members:
                raise BedNotConnectedError("beyosa_receiver")
            members[uuid] = characteristic
    if len(members) != len(roles) or len({char.handle for char in members.values()}) != len(roles):
        raise BedNotConnectedError("beyosa_receiver")
    out, notify = members[route.write_uuid], members[route.notify_uuid]
    # Use the acknowledged mode when offered. The stock app's effective ATT mode is unknown.
    response = "write" in out.properties
    if (
        not (response or "write-without-response" in out.properties)
        or "notify" not in notify.properties
    ):
        raise BedNotConnectedError("beyosa_receiver")
    return _Link(client, services, out, notify, response)


class BeyosaController(ProfileExecution[BeyosaProfile], BedController):
    """Send one direction stream or one Flat tap on its originating subscription."""

    profile = BEYOSA

    def __init__(self, coordinator: AdjustableBedCoordinator, data: Mapping[str, object]) -> None:
        super().__init__(coordinator)
        self._binding = {
            CONF_ADDRESS: coordinator.address,
            CONF_BEYOSA_CONFIRMED_ADDRESS: data.get(CONF_BEYOSA_CONFIRMED_ADDRESS),
            CONF_BEYOSA_RECEIVER: data.get(CONF_BEYOSA_RECEIVER),
        }
        self._link: _Link | None = None
        self._subscription: tuple[_Link, int] | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return self._link.out.uuid if self._link is not None else ""

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def commands_share_timer(self) -> bool:
        return True

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(self.profile.directions)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        def held(spec: MotorControlSpec) -> MotorControlSpec:
            async def timed_move(controller: BedController, up: bool, duration_ms: int) -> None:
                control = f"{spec.key}_{'up' if up else 'down'}"
                await controller.hold_control(control, duration_ms)

            return replace(spec, timed_move_fn=timed_move, stop_scope="side")

        return tuple(
            held(spec) for spec in super().motor_control_specs if spec.key in {"back", "legs"}
        )

    def _current(self, link: _Link, generation: int) -> bool:
        return (
            self._link is link
            and self.client is link.client
            and link.client.is_connected
            and link.client.services is link.services
            and self._coordinator.connection_generation == generation
        )

    def _ready(self) -> tuple[_Link, int]:
        if (session := self._subscription) is None:
            note_frame_skipped()
            raise BedNotConnectedError()
        self._require_subscription(session)
        return session

    def _require_subscription(self, session: tuple[_Link, int]) -> None:
        if self._subscription is not session or not self._current(*session):
            note_frame_skipped()
            raise BedNotConnectedError()

    async def async_discover_capabilities(self) -> None:
        self.on_disconnect()
        self._link = select_link(self.client, self._binding)

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()
        self._ready()

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._link
        generation = self._coordinator.connection_generation
        async with self._ble_lock:
            if link is None or not self._current(link, generation):
                raise BedNotConnectedError()
            if self._subscription is not None:
                self._ready()
                return
            subscription = (link, generation)

            def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
                if self._subscription is subscription and self._current(*subscription):
                    self.forward_raw_notification(sender.uuid, bytes(data))

            async def subscribe() -> None:
                async with asyncio.timeout(_IO_TIMEOUT):
                    await link.client.start_notify(link.notify, receive)
                if not self._current(*subscription):
                    raise BedNotConnectedError()
                self._subscription = subscription

            await settled(subscribe(), eager_start=True)

    async def stop_notify(self) -> None:
        async with self._ble_lock:
            session, self._subscription = self._subscription, None
            if session is not None and self._current(*session):
                link, _ = session
                async with asyncio.timeout(_IO_TIMEOUT):
                    await link.client.stop_notify(link.notify)

    def on_disconnect(self) -> None:
        self._subscription = self._link = None

    async def _send(
        self,
        session: tuple[_Link, int],
        frame: bytes,
        cancel: asyncio.Event,
        *,
        cleanup: bool = False,
        deadline: Callable[[], float | None] | None = None,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        link, _ = session
        context = current_command_context() if not cleanup else None
        if context is not None and context.cancel_event is not cancel:
            context = None
        caller_is_cancelling = capture_caller_cancellation()

        def admit() -> None:
            self._require_subscription(session)
            now = asyncio.get_running_loop().time()
            if (
                cancel.is_set()
                or caller_is_cancelling()
                or (
                    context is not None
                    and (
                        (context.hold_deadline is not None and now >= context.hold_deadline)
                        or (
                            context.caller_is_cancelling is not None
                            and context.caller_is_cancelling()
                        )
                    )
                )
            ):
                note_frame_skipped()
                raise asyncio.CancelledError
            if deadline is not None and (expires := deadline()) is not None and now >= expires:
                note_frame_skipped()
                raise _MissedRefresh

        def dispatch() -> None:
            admit()
            if on_submit is not None:
                on_submit()

        backend = _bluez_backend(link.client)

        async def bluez_write(outbound: bytes) -> None:
            assert backend is not None
            await _write_bluez(link, backend, outbound, admit, on_submit)

        await self._write_gatt_with_retry(
            link.out.uuid,
            frame,
            cancel_event=cancel,
            response=link.response,
            characteristic=link.out,
            command_factory=lambda: frame,
            track_command_write=not cleanup,
            settle_write=True,
            write_timeout=_IO_TIMEOUT,
            on_submit=dispatch if backend is None else None,
            write_operation=bluez_write if backend is not None else None,
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        if repeat_count != 1:
            raise self.not_supported("repeated writes")
        await self._send(self._ready(), command, cancel_event or self._coordinator.cancel_command)

    async def _release(
        self,
        session: tuple[_Link, int],
        schedule: Schedule,
        anchor: float,
        *,
        cleanup: bool = True,
    ) -> None:
        loop = asyncio.get_running_loop()
        cancel = asyncio.Event()
        failure: BleakError | TimeoutError | None = None
        for offset, frame in schedule:
            if (delay := anchor + offset / 1000 - loop.time()) > 0:
                await asyncio.sleep(delay)
            try:
                await self._send(session, frame, cancel, cleanup=cleanup)
            except (BleakError, TimeoutError) as err:
                if failure is None:
                    failure = err
            else:
                if cleanup and (context := current_command_context()) is not None:
                    context.cleanup_stop_sent = True
        if failure is not None:
            raise failure

    async def _direction(self, control: str, duration_ms: int) -> None:
        session = self._ready()
        frame = self.profile.directions[control]
        loop = asyncio.get_running_loop()
        cancel = self._coordinator.cancel_command
        context = current_command_context()
        started: float | None = None
        last_dispatch: float | None = None
        end: float | None = None

        def dispatched() -> None:
            nonlocal started, last_dispatch, end
            last_dispatch = loop.time()
            if started is None:
                started = last_dispatch
                if duration_ms > 0:
                    end = started + duration_ms / 1000

        async def release() -> None:
            if started is not None:
                anchor = min(started + duration_ms / 1000, loop.time())
                if context is not None:
                    for deadline in (context.hold_deadline, context.cancellation_started_at):
                        if deadline is not None:
                            anchor = min(anchor, deadline)
                await self._release(session, self.profile.hold.releases, anchor)

        async with self.releasing(release):
            try:
                await self._send(session, frame, cancel, deadline=lambda: end, on_submit=dispatched)
            except _MissedRefresh:
                return
            if started is None or last_dispatch is None or end is None:
                return

            movement_end = end
            interval = self.profile.hold.repeat_ms
            cadence_shift = last_dispatch - started
            for offset in range(interval, duration_ms, interval):
                due = started + offset / 1000 + cadence_shift
                if due >= movement_end:
                    break
                if (delay := due - loop.time()) > 0:
                    await cancellable(asyncio.sleep(delay), cancel)
                expires = min(movement_end, due + interval / 1000)
                try:
                    await self._send(
                        session,
                        frame,
                        cancel,
                        deadline=lambda expiry=expires: expiry,
                        on_submit=dispatched,
                    )
                except _MissedRefresh:
                    pass
                if cancel.is_set():
                    return
                # A delayed submission starts the next interval. A missed slot
                # with no submission leaves the cadence unchanged.
                cadence_shift += max(0.0, last_dispatch - due)
            if (delay := movement_end - loop.time()) > 0:
                await cancellable(asyncio.sleep(delay), cancel)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.profile.directions:
            raise self.not_supported(control)
        await self._direction(control, self.leased_hold_ms(duration_ms))

    async def stop_all(self) -> None:
        if (context := current_command_context()) is not None and any(
            owner.cleanup_stop_sent for owner in context.preempted_contexts
        ):
            return
        await self._release(
            self._ready(),
            self.profile.hold.releases,
            asyncio.get_running_loop().time(),
            cleanup=False,
        )

    async def move_back_up(self) -> None:
        await self._direction("back_up", self.leased_hold_ms(0))

    async def move_back_down(self) -> None:
        await self._direction("back_down", self.leased_hold_ms(0))

    async def move_legs_up(self) -> None:
        await self._direction("legs_up", self.leased_hold_ms(0))

    async def move_legs_down(self) -> None:
        await self._direction("legs_down", self.leased_hold_ms(0))

    move_back_stop = move_legs_stop = stop_all

    async def move_head_up(self) -> None:
        raise self.not_supported("head movement")

    move_head_down = move_head_stop = move_head_up
    move_feet_up = move_feet_down = move_feet_stop = move_head_up

    async def preset_flat(self) -> None:
        session = self._ready()
        loop = asyncio.get_running_loop()
        cancel = self._coordinator.cancel_command
        context = current_command_context()
        started: float | None = None

        def dispatched() -> None:
            nonlocal started
            started = loop.time()

        async def release() -> None:
            if started is None:
                return
            if cancel.is_set() or loop.time() < started + self.profile.flat[1][0] / 1000:
                cancelled_at = context.cancellation_started_at if context is not None else None
                await self._release(
                    session,
                    self.profile.hold.releases,
                    loop.time() if cancelled_at is None else cancelled_at,
                )
            else:
                await self._release(session, self.profile.flat[1:], started)

        async with self.releasing(release):
            await self._send(session, self.profile.flat[0][1], cancel, on_submit=dispatched)
            if started is not None:
                delay = started + self.profile.flat[1][0] / 1000 - loop.time()
                if delay > 0:
                    await cancellable(asyncio.sleep(delay), cancel)

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("memory presets")

    program_memory = preset_memory


async def build_controller(ctx: BuildContext) -> BedController:
    """Build the explicit profile from the owner-confirmed receiver binding."""
    return BeyosaController(ctx.coordinator, ctx.data)
