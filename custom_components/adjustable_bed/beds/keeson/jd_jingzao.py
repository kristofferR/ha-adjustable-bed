"""JD Jingzao stock Bluetooth remote, limited to the two common motor axes."""

from __future__ import annotations

import asyncio
import sys
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final, cast

from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS

from ...codec import keeson as codec
from ...command_scheduler import (
    capture_caller_cancellation,
    current_command_context,
    note_frame_skipped,
)
from ...const import CONF_JD_JINGZAO_RECEIVER, CONF_PRODUCT_TYPE
from ...errors import BedNotConnectedError
from ...profiles.keeson import JD_JINGZAO as PROFILE
from ...profiles.keeson import JD_JINGZAO_LAYOUTS, JD_JINGZAO_STRETCH, encode
from ..catalog_buttons import Kind, catalog_button, unique_buttons
from ..entity_specs import ControllerMotorHoldSpec
from .controller import KeesonController, _wait_unless_cancelled

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from bleak import BleakClient
    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..base import BedController
    from ..builder import BuildContext
    from ..entity_specs import ControllerButtonSpec, MotorControlSpec
    from ..lifecycle import ControllerSession

_TRANSPORT: Final = codec.TRANSPORTS[PROFILE.transport]
_IO_TIMEOUT: Final = 5.0
_PRESET_FRAMES: Final = frozenset(
    encode(PROFILE, word) for word in (*PROFILE.presets.values(), JD_JINGZAO_STRETCH)
)
assert PROFILE.refresh_ms is not None
_REFRESH_MS: Final = PROFILE.refresh_ms
assert PROFILE.hold is not None
_TAP: Final = PROFILE.hold


@dataclass(frozen=True, slots=True)
class ReceiverLink:
    """The two fixed Nordic UART roles on one connected receiver."""

    client: BleakClient
    tx: BleakGATTCharacteristic
    rx: BleakGATTCharacteristic
    response: bool


def validate_selection(data: Mapping[str, object], address: str) -> None:
    """Require the owner to identify the stock app receiver and its layout."""
    layout = data.get(CONF_PRODUCT_TYPE)
    confirmed = data.get(CONF_JD_JINGZAO_RECEIVER)
    if (
        not address
        or data.get(CONF_ADDRESS) != address
        or not isinstance(confirmed, str)
        or confirmed.casefold() != address.casefold()
        or not isinstance(layout, str)
        or layout not in JD_JINGZAO_LAYOUTS
    ):
        raise BedNotConnectedError("jd_jingzao_selection")


def select_link(
    client: BleakClient, address: str, data: Mapping[str, object]
) -> ReceiverLink:
    """Validate the owner selection and resolve unique roles in the KSBT service."""
    validate_selection(data, address)
    if not client.is_connected or client.address.casefold() != address.casefold():
        raise BedNotConnectedError("jd_jingzao_address")

    try:
        table = client.services
    except BleakError as error:
        raise BedNotConnectedError("jd_jingzao_gatt") from error
    services = [service for service in table if service.uuid.lower() == _TRANSPORT.service_uuid]
    if len(services) != 1:
        raise BedNotConnectedError("jd_jingzao_gatt")
    (service,) = services
    writes = [char for char in service.characteristics if char.uuid.lower() == _TRANSPORT.write_uuid]
    notifies = [
        char for char in service.characteristics if char.uuid.lower() == _TRANSPORT.notify_uuid
    ]
    if len(writes) != 1 or len(notifies) != 1:
        raise BedNotConnectedError("jd_jingzao_gatt")
    (tx,), (rx,) = writes, notifies
    write = "write" in tx.properties
    write_without_response = "write-without-response" in tx.properties
    if (
        tx.handle == rx.handle
        or table.get_characteristic(tx.handle) is not tx
        or table.get_characteristic(rx.handle) is not rx
        or "notify" not in rx.properties
        or write == write_without_response
    ):
        raise BedNotConnectedError("jd_jingzao_gatt")
    return ReceiverLink(client, tx, rx, write)


class _WriteEnded(Exception):
    """The command or its current refresh slot ended before submission."""


def _bluez_backend(client: BleakClient) -> BleakClientBlueZDBus | None:
    """Recognize native BlueZ, including when Home Assistant wraps it."""
    if "bleak.backends.bluezdbus.client" not in sys.modules:
        return None
    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus

    backend = getattr(client, "_backend", None)
    return backend if isinstance(backend, BleakClientBlueZDBus) else None


async def _write_bluez(
    link: ReceiverLink,
    backend: BleakClientBlueZDBus,
    frame: bytes,
    admit: Callable[[], None],
    on_submit: Callable[[], None] | None,
) -> None:
    """Check admission at each actual BlueZ submission, including busy retries."""
    from bleak.backends.bluezdbus import defs
    from bleak.backends.bluezdbus.utils import assert_gatt_reply
    from dbus_fast.message import Message
    from dbus_fast.signature import Variant

    bus = backend._bus
    while bus is not None and backend._bus is bus and link.client._backend is backend:
        message = Message(
            destination=defs.BLUEZ_SERVICE,
            path=link.tx.obj[0],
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
        admit()
        await asyncio.sleep(0.01)
    note_frame_skipped()
    raise BedNotConnectedError("jd_jingzao_notify")


class JingzaoController(KeesonController):
    """Reuse Keeson controls with command admission bound to a subscribed link."""

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator, variant=PROFILE.key)
        self._link: ReceiverLink | None = None
        self._generation: int | None = None
        self._subscription: object | None = None

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def startup_verifies_control_access(self) -> bool:
        return False

    @property
    def commands_share_timer(self) -> bool:
        return True

    def _is_current(self, link: ReceiverLink) -> bool:
        return (
            self._link is link
            and self.client is link.client
            and self._generation == self._coordinator.connection_generation
            and link.client.is_connected
        )

    def _require_link(self) -> ReceiverLink:
        link = self._link
        if link is None or not self._is_current(link):
            raise BedNotConnectedError
        return link

    def _ready_link(self) -> tuple[ReceiverLink, object]:
        link = self._require_link()
        if (subscription := self._subscription) is None:
            raise BedNotConnectedError("jd_jingzao_notify")
        return link, subscription

    async def async_discover_capabilities(self) -> None:
        self.on_disconnect()
        client = self.client
        if client is None:
            raise BedNotConnectedError
        self._link = select_link(client, self._coordinator.address, self._coordinator.entry.data)

    async def async_on_connect(self, session: ControllerSession) -> None:
        # The coordinator advances the generation after capability discovery.
        self._generation = self._coordinator.connection_generation
        await session.async_start_notify()

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        async with self._ble_lock:
            link = self._require_link()
            if self._subscription is not None:
                return
            subscription = object()

            def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
                if (
                    self._subscription is subscription
                    and self._is_current(link)
                    and sender.handle == link.rx.handle
                ):
                    self.forward_raw_notification(link.rx.uuid, bytes(data))

            async with asyncio.timeout(_IO_TIMEOUT):
                await link.client.start_notify(link.rx, receive)
            if not self._is_current(link):
                raise BedNotConnectedError
            self._subscription = subscription

    async def stop_notify(self) -> None:
        async with self._ble_lock:
            link, subscription = self._link, self._subscription
            self._subscription = None
            if subscription is not None and link is not None and self._is_current(link):
                async with asyncio.timeout(_IO_TIMEOUT):
                    await link.client.stop_notify(link.rx)

    def on_disconnect(self) -> None:
        self._subscription = None
        self._link = None
        self._generation = None

    async def _send(
        self,
        link: ReceiverLink,
        subscription: object,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        deadline: float | None = None,
        on_submit: Callable[[], None] | None = None,
        cleanup: bool = False,
    ) -> None:
        context = current_command_context()
        if context is not None and context.cancel_event is not cancel:
            context = None
        caller_is_cancelling = capture_caller_cancellation()

        def require_subscription() -> None:
            if not self._is_current(link) or self._subscription is not subscription:
                note_frame_skipped()
                raise BedNotConnectedError("jd_jingzao_notify")

        def admit() -> None:
            require_subscription()
            now = asyncio.get_running_loop().time()
            if (
                cancel.is_set()
                or caller_is_cancelling()
                or (deadline is not None and now >= deadline)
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
                raise _WriteEnded

        def submit() -> None:
            admit()
            if on_submit is not None:
                on_submit()

        backend = _bluez_backend(link.client)

        async def write_bluez(outbound: bytes) -> None:
            assert backend is not None
            await _write_bluez(link, backend, outbound, admit, on_submit)

        require_subscription()
        try:
            await self._write_gatt_with_retry(
                link.tx.uuid,
                frame,
                cancel_event=cancel,
                characteristic=link.tx,
                expected_client=link.client,
                response=link.response,
                on_submit=submit if backend is None else None,
                track_command_write=not cleanup,
                settle_write=True,
                write_timeout=_IO_TIMEOUT,
                write_operation=write_bluez if backend is not None else None,
            )
        except _WriteEnded:
            if caller_is_cancelling():
                raise asyncio.CancelledError from None

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        if command not in _PRESET_FRAMES or repeat_count != 1:
            raise self.not_supported("this Bluetooth command")
        link, subscription = self._ready_link()
        cancel = cancel_event if cancel_event is not None else self._coordinator.cancel_command
        await self._send(link, subscription, command, cancel)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            replace(
                spec,
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec(
                    f"{spec.key}_up", f"{spec.key}_down", stop_scope="side",
                    press_is_native=True, press_hold_ms=None,
                ),
            )
            for spec in super().motor_control_specs
        )

    def motor_pulse_settings(self) -> tuple[int, int]:
        return _TAP

    async def _move_motor(self, motor: str, direction: bool | None) -> None:
        if direction is None:
            if f"{motor}_up" not in self.held_control_options:
                raise self.not_supported(motor)
            await self.stop_all()
            return
        await self.hold_control(
            f"{motor}_{'up' if direction else 'down'}", _TAP[0] * _TAP[1],
        )

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported(control)
        link, subscription = self._ready_link()
        frame = self._build_command(PROFILE.held_controls[control][0])
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        start = loop.time()
        duration_ms = self.leased_hold_ms(duration_ms)
        deadline = start + duration_ms / 1000
        submitted = False

        def mark_submitted() -> None:
            nonlocal submitted
            submitted = True

        async def release() -> None:
            if submitted:
                await self._send(
                    link, subscription, self._build_command(codec.RELEASE),
                    asyncio.Event(), cleanup=True,
                )
                if (context := current_command_context()) is not None:
                    context.cleanup_stop_sent = True

        async with self.releasing(release):
            for offset in range(0, duration_ms, _REFRESH_MS):
                if cancel.is_set() or loop.time() >= deadline:
                    break
                due = start + offset / 1000
                # A write can keep the lane across several ticks. Resume at
                # the next phase tick instead of replaying a missed one.
                if offset and loop.time() > due:
                    continue
                await _wait_unless_cancelled(cancel, due - loop.time())
                slot_end = min(deadline, start + (offset + _REFRESH_MS) / 1000)
                await self._send(
                    link, subscription, frame, cancel,
                    deadline=slot_end, on_submit=mark_submitted,
                )
            await _wait_unless_cancelled(cancel, deadline - loop.time())

    async def stop_all(self) -> None:
        if (context := current_command_context()) is not None:
            if any(previous.cleanup_stop_sent for previous in context.preempted_contexts):
                return
        link, subscription = self._ready_link()
        await self._send(link, subscription, self._build_command(codec.RELEASE), asyncio.Event())

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return unique_buttons((
            catalog_button(
                "jd_jingzao_stretch", "Stretch",
                lambda ctrl: cast(JingzaoController, ctrl).preset_stretch(), kind=Kind.PRESET,
            ),
        ))

    async def preset_stretch(self) -> None:
        await self._write_single_shot(self._build_command(JD_JINGZAO_STRETCH))


async def build_controller(ctx: BuildContext) -> BedController:
    """Build the explicit app route; offline builders still expose its entities."""
    return JingzaoController(ctx.coordinator)
