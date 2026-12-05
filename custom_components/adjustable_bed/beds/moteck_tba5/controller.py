"""MOTECK TBA5 endpoint qualification, address exchange and held movement."""

from __future__ import annotations

import asyncio
from abc import abstractmethod
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from bleak.exc import BleakError

from ...address_lock import async_get_connect_lock
from ...bluetooth_bond import async_read_local_bonds
from ...bluetooth_transport import TransportClass, async_path_for_source, client_source
from ...codec.aminach import ADDRESS_REQUEST, adapter_response
from ...command_scheduler import (
    capture_caller_cancellation,
    current_command_context,
    note_frame_skipped,
    note_write_not_counted,
)
from ...errors import BedNotConnectedError
from ...execution import HOLD_CEILING_MS
from ...profiles import moteck_tba5 as app
from ...validators import is_valid_mac_address
from ..base import BedController, ProfileExecution, require_controller
from ..bluez_write import native_bluez_backend, write_bluez_with_admission
from ..cancellation import cancellable
from ..entity_specs import ControllerMotorHoldSpec, MotorControlSpec
from ..proxy_write import esphome_peer, write_proxy_response
from .connection import usable_adapter_address

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.service import BleakGATTServiceCollection
    from bleak_esphome.backend.client import ESPHomeClient
    from homeassistant.core import HomeAssistant

    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession

_IDENTITY_TIMEOUT = 10


@dataclass(eq=False, slots=True)
class _Link:
    hass: HomeAssistant
    client: BleakClient
    address: str
    source: str
    backend: BleakClientBlueZDBus | None
    bus: object
    proxy: ESPHomeClient | None
    services: BleakGATTServiceCollection
    rx: BleakGATTCharacteristic
    tx: BleakGATTCharacteristic
    response: bool
    identity: bytes = field(repr=False)
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    closed: bool = False
    subscribed: bool = False
    responses: set[asyncio.Task[None]] = field(default_factory=set)

    def require_current(self) -> None:
        if (
            self.closed
            or not self.client.is_connected
            or native_bluez_backend(self.client) is not self.backend
            or (self.backend is not None and self.backend._bus is not self.bus)
            or esphome_peer(self.client, self.address) is not self.proxy
            or client_source(self.client) != self.source
            or self.client.services is not self.services
        ):
            raise BedNotConnectedError()

    async def write(
        self, frame: bytes, admit: Callable[[], None], submitted: Callable[[], None] | None = None,
        *, owner: asyncio.Task[object] | None = None,
    ) -> None:
        if self.proxy is not None:
            if self.response:
                await write_proxy_response(
                    self.client, self.proxy, async_get_connect_lock(self.hass, self.address),
                    self.rx, frame, asyncio.get_running_loop().time() + 2,
                    admit=admit, on_submit=submitted, owner=owner,
                )
            else:
                admit()
                if submitted is not None:
                    submitted()
                await self.client.write_gatt_char(self.rx, frame, response=False)
                note_write_not_counted()  # The enclosing GATT write records delivery.
            return

        assert self.backend is not None
        await write_bluez_with_admission(
            self.client, self.backend, self.rx, frame, response=self.response,
            admit=admit, on_submit=submitted, retry_in_progress=False,
        )

    async def start(
        self,
        send_reply: Callable[[], Awaitable[None]],
        raw_notify: Callable[[str, bytes], None] | None = None,
        *,
        once: bool = False,
    ) -> None:
        async def reply() -> None:
            try:
                await send_reply()
                self.require_current()
            except (BleakError, ConnectionError, TimeoutError):
                return
            self.ready.set()

        reply_started = False

        def receive(_sender: BleakGATTCharacteristic, payload: bytearray) -> None:
            nonlocal reply_started
            try:
                self.require_current()
            except ConnectionError:
                return
            data = bytes(payload)
            if raw_notify is not None:
                raw_notify(app.TX, data)
            if data == ADDRESS_REQUEST and not (once and reply_started):
                reply_started = True
                task = asyncio.create_task(reply())
                self.responses.add(task)
                task.add_done_callback(self.responses.discard)

        try:
            async with asyncio.timeout(_IDENTITY_TIMEOUT):
                self.require_current()
                await self.client.start_notify(self.tx, receive)
                self.subscribed = True
                await self.ready.wait()
                self.require_current()
        except TimeoutError:
            raise BedNotConnectedError("moteck_tba5_identity") from None

    def close(self) -> None:
        self.closed = True
        self.ready.set()
        for task in self.responses:
            task.cancel()

    async def stop(self) -> None:
        self.close()
        if self.responses:
            await asyncio.gather(*self.responses, return_exceptions=True)
        if (
            self.subscribed and self.client.is_connected and self.client.services is self.services
            and (self.backend is None or self.backend._bus is self.bus)
            and not async_get_connect_lock(self.hass, self.address).proxy_disconnect_pending
        ):
            await self.client.stop_notify(self.tx)
            self.subscribed = False


async def _select_link(
    hass: HomeAssistant, client: BleakClient, address: str,
) -> _Link:
    """Qualify one actual connection, using the same gate in setup and runtime."""
    if (
        not is_valid_mac_address(address)
        or not client.is_connected
        or client.address.casefold() != address.casefold()
    ):
        raise BedNotConnectedError("moteck_tba5_endpoint")

    backend = native_bluez_backend(client)
    source = client_source(client)
    if source is None or not usable_adapter_address(source, address):
        raise BedNotConnectedError("moteck_tba5_adapter")
    proxy = esphome_peer(client, address)
    bus = None
    if proxy is not None:
        # The scanner source alone may fall back to the proxy's network MAC.
        # Use its reported Bluetooth controller address for the identity reply.
        adapter_address = proxy._device_info.bluetooth_mac_address
        if not isinstance(adapter_address, str) or adapter_address.casefold() != source.casefold():
            raise BedNotConnectedError("moteck_tba5_adapter")
    else:
        path = async_path_for_source(hass, source)
        if (
            backend is None or (bus := backend._bus) is None
            or (device_path := backend._device_path) is None
            or path is None or path.transport is not TransportClass.LOCAL
            or not path.adapter
        ):
            raise BedNotConnectedError("moteck_tba5_adapter")

        inventory = await async_read_local_bonds(address)
        if (
            not inventory.readable
            or not client.is_connected
            or native_bluez_backend(client) is not backend
            or backend._bus is not bus
            or backend._device_path != device_path
            or client_source(client) != source
        ):
            raise BedNotConnectedError("moteck_tba5_adapter")
        records = [
            record for record in inventory.records
            if record.connected and record.device_path == device_path
        ]
        if len(records) != 1:
            raise BedNotConnectedError("moteck_tba5_adapter")
        (record,) = records
        if (
            record.adapter_path != f"/org/bluez/{path.adapter}"
            or record.adapter_address is None
            or record.adapter_address.casefold() != source.casefold()
        ):
            raise BedNotConnectedError("moteck_tba5_adapter")

    table = client.services
    services = [service for service in table if service.uuid.lower() == app.SERVICE]
    if len(services) == 1:
        (service,) = services
        writers = [char for char in service.characteristics if char.uuid.lower() == app.RX]
        notifiers = [char for char in service.characteristics if char.uuid.lower() == app.TX]
        if len(writers) == len(notifiers) == 1:
            (rx,), (tx,) = writers, notifiers
            write_properties = {"write", "write-without-response"}.intersection(rx.properties)
            if (
                write_properties
                and "notify" in tx.properties
                and sum(desc.uuid.lower() == app.CCCD for desc in tx.descriptors) == 1
                and table.get_characteristic(rx.handle) is rx
                and table.get_characteristic(tx.handle) is tx
            ):
                # Android's characteristic initializer selects this property even
                # when the same RX also advertises Write with Response.
                response = "write-without-response" not in write_properties
                return _Link(
                    hass, client, address, source, backend, bus, proxy, table,
                    rx, tx, response, adapter_response(source),
                )
    raise BedNotConnectedError("moteck_tba5_endpoint")


async def probe_receiver(
    hass: HomeAssistant, client: BleakClient, address: str, *, once: bool = False,
) -> None:
    """Verify the exchange without moving the bed."""
    link = await _select_link(hass, client, address)
    owner = asyncio.current_task()
    try:
        await link.start(lambda: link.write(link.identity, link.require_current, owner=owner), once=once)
    finally:
        await link.stop()
        lock = async_get_connect_lock(hass, address)
        if lock.proxy_disconnect_pending:
            await lock.async_confirm_proxy_disconnect()


class _MovementEnded(Exception):
    """A refresh reached the write lane after its movement ended."""


class MoteckAdapterController(BedController):
    """Shared addressed UART session and cancel-to-release movement."""

    _answer_challenge_once = False

    @property
    @abstractmethod
    def refresh_ms(self) -> int: ...

    @abstractmethod
    def _control_frame(self, control: str) -> bytes: ...

    def _motor_translation_key(self, spec: MotorControlSpec) -> str:
        return "moteck_foot" if spec.key == "legs" else spec.translation_key

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._link: _Link | None = None
        self._generation: int | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return app.RX

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_memory_presets(self) -> bool:
        return False

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def auto_stops_on_idle(self) -> bool:
        return True

    @property
    def commands_share_timer(self) -> bool:
        return True

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        options = self.held_control_options
        return tuple(
            replace(
                spec,
                translation_key=self._motor_translation_key(spec),
                hold=ControllerMotorHoldSpec(
                    f"{spec.key}_up", f"{spec.key}_down", stop_scope="side", press_hold_ms=None
                ),
                timed_move_fn=self._timed_move(spec.key),
            )
            for spec in super().motor_control_specs
            if f"{spec.key}_up" in options
        )

    @staticmethod
    def _timed_move(axis: str) -> Callable[[BedController, bool, int], Coroutine[object, object, None]]:
        async def move(controller: BedController, up: bool, duration_ms: int) -> None:
            await require_controller(controller, MoteckAdapterController).hold_control(
                f"{axis}_{'up' if up else 'down'}", duration_ms
            )
        return move

    def _current(self, link: _Link) -> None:
        link.require_current()
        if (
            self.client is not link.client
            or self._link is not link
            or self._coordinator.controller is not self
            or self._coordinator.connection_generation != self._generation
        ):
            raise BedNotConnectedError()

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        await super().start_notify(callback)
        if self._link is not None:
            self._current(self._link)
            return
        client = self.client
        if client is None:
            raise BedNotConnectedError()
        generation = self._coordinator.connection_generation
        link = await _select_link(
            self._coordinator.hass, client, self._coordinator.address,
        )
        if self._link is not None:
            raise BedNotConnectedError()
        self._link, self._generation = link, generation
        try:
            self._current(link)
            owner = asyncio.current_task()
            await link.start(
                lambda: self._reply(link, owner), self.forward_raw_notification,
                once=self._answer_challenge_once,
            )
            self._current(link)
        except (BleakError, ConnectionError, asyncio.CancelledError):
            if self._link is link:
                self.on_disconnect()
            try:
                await link.stop()
            except (BleakError, ConnectionError):
                # The caller owns closing the client after failed startup.
                pass
            raise

    async def _reply(self, link: _Link, owner: asyncio.Task[object] | None) -> None:
        async def send(outbound: bytes) -> None:
            await link.write(outbound, lambda: self._current(link), owner=owner)

        await self._write_gatt_with_retry(
            app.RX, link.identity, cancel_event=asyncio.Event(), response=link.response,
            characteristic=link.rx, expected_client=link.client, track_command_write=False,
            write_operation=send, write_timeout=_IDENTITY_TIMEOUT, log_errors=False, settle_write=True,
        )

    async def stop_notify(self) -> None:
        await super().stop_notify()
        link = self._link
        self.on_disconnect()
        if link is not None:
            await link.stop()

    def on_disconnect(self) -> None:
        link, self._link = self._link, None
        self._generation = None
        if link is not None:
            link.close()

    def on_app_state_replaced(self) -> None:
        self.on_disconnect()

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {"adapter_reply_submitted": bool(self._link and self._link.ready.is_set())}

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    def _format_command_trace_payload(self, command: bytes) -> dict[str, object] | None:
        if command.startswith(b"\xb1\x07\x00"):
            return {"redacted": True, "length": len(command)}
        return super()._format_command_trace_payload(command)

    async def write_command(
        self, command: bytes, repeat_count: int = 1, repeat_delay_ms: int | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        if (
            repeat_delay_ms not in (None, self.refresh_ms)
            or not 1 <= repeat_count <= HOLD_CEILING_MS // self.refresh_ms
        ):
            raise self.not_supported("this Bluetooth command")
        if command not in {self._control_frame(control) for control in self.held_control_options}:
            raise self.not_supported("this Bluetooth command")
        await self._refresh(
            command, repeat_count * self.refresh_ms,
            cancel_event if cancel_event is not None else self._coordinator.cancel_command,
        )

    async def _refresh(self, frame: bytes, duration_ms: int, cancel: asyncio.Event) -> None:
        link = self._link
        if link is None or not link.ready.is_set():
            raise BedNotConnectedError("moteck_tba5_identity")
        self._current(link)
        context = current_command_context()
        if context is not None and context.cancel_event is not cancel:
            context = None
        caller_cancelling = capture_caller_cancellation()
        loop = asyncio.get_running_loop()
        next_tick = loop.time()
        window_ms = self.leased_hold_ms(duration_ms)
        refresh_ms = self.refresh_ms
        end = next_tick + window_ms / 1000
        interval = refresh_ms / 1000
        remaining = (window_ms + refresh_ms - 1) // refresh_ms
        sent_at: float | None = None

        def deadline() -> float:
            if context is not None and context.hold_deadline is not None:
                return min(end, context.hold_deadline)
            return end

        def admit() -> None:
            self._current(link)
            if (
                cancel.is_set() or caller_cancelling() or loop.time() >= deadline()
                or context is not None and context.caller_is_cancelling is not None
                and context.caller_is_cancelling()
            ):
                raise _MovementEnded

        def submitted() -> None:
            nonlocal sent_at
            sent_at = loop.time()

        async def send(outbound: bytes) -> None:
            await link.write(outbound, admit, submitted)

        try:
            while remaining > 0 and not cancel.is_set() and (now := loop.time()) < deadline():
                if now < next_tick:
                    await cancellable(asyncio.sleep(min(next_tick, deadline()) - now), cancel)
                    continue
                sent_at = None
                await self._write_gatt_with_retry(
                    app.RX, frame, cancel_event=cancel, response=link.response,
                    characteristic=link.rx, expected_client=link.client,
                    before_write=admit, write_operation=send, write_timeout=2 if link.proxy is None else None,
                    settle_write=True, track_command_write=True,
                )
                if sent_at is None:
                    return
                remaining -= 1
                next_tick = sent_at + interval
            if sent_at is None:
                note_frame_skipped()
        except _MovementEnded:
            note_frame_skipped()
        except asyncio.CancelledError:
            note_frame_skipped()
            task = asyncio.current_task()
            if not cancel.is_set() or task is not None and task.cancelling():
                raise

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        await self._refresh(self._control_frame(control), duration_ms, self._coordinator.cancel_command)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported("this motor")

    async def _tap(self, control: str) -> None:
        await self.hold_control(control, self._coordinator.motor_pulse_count * self.refresh_ms)

    async def move_back_up(self) -> None:
        await self._tap("back_up")

    async def move_back_down(self) -> None:
        await self._tap("back_down")

    async def move_legs_up(self) -> None:
        await self._tap("legs_up")

    async def move_legs_down(self) -> None:
        await self._tap("legs_down")

    async def stop_all(self) -> None:
        """The scheduler ends refresh by cancelling its active command."""

    move_back_stop = move_legs_stop = move_head_stop = move_feet_stop = stop_all

    async def _unsupported(self, memory_num: int = 0) -> None:
        raise NotImplementedError

    move_feet_up = move_feet_down = _unsupported
    preset_flat = program_memory = _unsupported

class MoteckTba5Controller(ProfileExecution[app.Tba5Profile], MoteckAdapterController):
    profile = app.TBA5

    @property
    def refresh_ms(self) -> int:
        return self.profile.refresh_ms

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return self.profile.controls(self._coordinator.motor_count)

    def _control_frame(self, control: str) -> bytes:
        return self.profile.frame(control)

    move_head_up = move_head_down = MoteckAdapterController._unsupported
    preset_memory = MoteckAdapterController._unsupported

    def _motor_translation_key(self, spec: MotorControlSpec) -> str:
        if self._coordinator.motor_count == 1:
            return "moteck_single_motor"
        return super()._motor_translation_key(spec)
