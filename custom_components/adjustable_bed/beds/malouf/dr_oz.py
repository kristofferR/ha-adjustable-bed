"""Explicit Dr Oz Base 1.0.6 receivers and their link-bound controls."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine, Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Final

from bleak.exc import BleakError
from bluetooth_data_tools import parse_advertisement_data
from homeassistant.const import CONF_ADDRESS

from ...bluetooth_freshness import fresh_raw_advertisement_from_source
from ...bluetooth_transport import client_source, client_uses_hci_management
from ...codec.malouf import STOP_OPCODE, STOP_WORD, TRANSPORTS, Family, TransportKey, command
from ...command_scheduler import (
    CommandContext,
    capture_caller_cancellation,
    current_command_context,
    note_frame_skipped,
)
from ...const import (
    APP_PROFILE_DR_OZ,
    CONF_DR_OZ_RECEIVER,
    CONF_MALOUF_APP_MODEL,
    CONF_MALOUF_APP_PROFILE,
)
from ...errors import BedNotConnectedError, DrOzAdvertisementError, DrOzBackendError
from ...profiles.malouf import DR_OZ, DR_OZ_MODELS, DR_OZ_RICHMAT_TRANSPORTS
from ...state_keys import UNDER_BED_LIGHTS_ON
from ..bluez_write import native_bluez_backend, write_bluez_with_admission
from ..cancellation import cancellable
from .app import MASSAGE_REMAINING_MINUTES, MaloufAppController

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from homeassistant.core import HomeAssistant

    from ...coordinator import AdjustableBedCoordinator
    from ..base import BedController
    from ..entity_specs import ControllerStateSensorSpec, MotorControlSpec
    from ..lifecycle import ControllerSession

_SCAN_SERVICES: Final = frozenset(
    TRANSPORTS[key].command_service for key in DR_OZ_RICHMAT_TRANSPORTS
)
_MOVE_ACTIONS: Final = {"back": "head", "legs": "foot", "tilt": "tilt", "lumbar": "lumbar"}
_WRITE_TIMEOUT: Final = 5.0
_FRAMES: Final = {
    transport: frozenset(
        command(transport, opcode)
        for opcode in (DR_OZ.richmat if TRANSPORTS[transport].family == "richmat" else DR_OZ.okin).values()
    )
    for transport in DR_OZ.routes
}


def _scan_family(hass: HomeAssistant, address: str, source: str | None) -> Family | None:
    """Use the actual link source's current, connectable raw advertisement."""
    raw = fresh_raw_advertisement_from_source(hass, address, source)
    if raw is None:
        return None
    # HA's decoded name and service list can carry values from older packets.
    packet = parse_advertisement_data((raw,))
    family = DR_OZ.family(packet.local_name)
    if family == "richmat" and not _SCAN_SERVICES.intersection(packet.service_uuids):
        return None
    return family


@dataclass(frozen=True, slots=True)
class ReceiverLink:
    client: BleakClient
    tx: BleakGATTCharacteristic
    transport: TransportKey
    backend: object
    rx: BleakGATTCharacteristic | None = None


def select_link(
    hass: HomeAssistant, client: BleakClient, address: str, data: Mapping[str, object]
) -> ReceiverLink:
    """Apply the same address, advertisement and writer checks at setup and on reconnect."""
    model = data.get(CONF_MALOUF_APP_MODEL)
    confirmed = data.get(CONF_DR_OZ_RECEIVER)
    if (
        data.get(CONF_MALOUF_APP_PROFILE) != APP_PROFILE_DR_OZ
        or not isinstance(model, str)
        or model not in DR_OZ_MODELS
        or not address
        or data.get(CONF_ADDRESS) != address
        or not isinstance(confirmed, str)
        or confirmed.casefold() != address.casefold()
    ):
        raise BedNotConnectedError("dr_oz_selection")
    if not client.is_connected or client.address.casefold() != address.casefold():
        raise BedNotConnectedError("dr_oz_gatt")
    backend = getattr(client, "_backend", None)
    # The management client's internal ATT queue can retry after admission ends.
    if client_uses_hci_management(client):
        raise DrOzBackendError
    family = _scan_family(hass, address, client_source(client))
    if family is None:
        raise DrOzAdvertisementError

    try:
        table = client.services
    except BleakError as err:
        raise BedNotConnectedError("dr_oz_gatt") from err
    candidates = DR_OZ_RICHMAT_TRANSPORTS if family == "richmat" else ("okin_legacy",)
    for transport in candidates:
        spec = TRANSPORTS[transport]
        services = [service for service in table if service.uuid.lower() == spec.command_service]
        if not services:
            continue
        # Modern service presence ends the search, even without a usable writer.
        if len(services) != 1:
            break
        (service,) = services
        writers = [
            char for char in service.characteristics
            if char.uuid.lower() == spec.command_characteristic
        ]
        if len(writers) != 1:
            break
        (tx,) = writers
        if "write" not in tx.properties or table.get_characteristic(tx.handle) is not tx:
            break
        readers = [
            char
            for notify_service in table
            if notify_service.uuid.lower() == spec.notify_service
            for char in notify_service.characteristics
            if char.uuid.lower() == spec.notify_characteristic
        ]
        rx = readers[0] if len(readers) == 1 else None
        if rx is not None and (
            "notify" not in rx.properties or table.get_characteristic(rx.handle) is not rx
        ):
            rx = None
        return ReceiverLink(client, tx, transport, backend, rx)
    raise BedNotConnectedError("dr_oz_gatt")


class _WriteEnded(Exception):
    """The command ended before the next Bluetooth submission."""


class DrOzController(MaloufAppController):
    """Use Malouf's model controls with the Dr Oz receiver and release contract."""

    _profiles = {DR_OZ.key: DR_OZ}
    _models = DR_OZ_MODELS

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(
            coordinator, app_profile=APP_PROFILE_DR_OZ,
            model=coordinator.entry.data[CONF_MALOUF_APP_MODEL],
        )
        self._link: ReceiverLink | None = None
        self._notifying: ReceiverLink | None = None
        self._generation: int | None = None
        # Sequential pairs cache this controller's capabilities between links.
        self._verified_family: Family = "richmat"
        self._verified_feedback = False

    @property
    def _family(self) -> Family:
        return self._verified_family

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def exposes_light_toggle_with_feedback(self) -> bool:
        return True

    @property
    def supports_light_state_feedback(self) -> bool:
        return self.supports_lights and self._verified_feedback

    @property
    def light_state_retention_seconds(self) -> float | None:
        return None

    def _light_report_wait_seconds(self) -> float | None:
        return None

    @property
    def requires_notification_channel(self) -> bool:
        return self._link is not None and self._link.rx is not None

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return super().controller_state_sensor_specs if self._verified_feedback else ()

    @property
    def supports_massage_toggle_control(self) -> bool:
        return False

    @property
    def supports_clock_sync(self) -> bool:
        return False

    @property
    def commands_share_timer(self) -> bool:
        return True

    @property
    def paired_abort_requires_registered_stop(self) -> bool:
        return True

    @property
    def sequential_stop_on_current_link(self) -> bool:
        return True

    @property
    def stop_on_active_sequential_link(self) -> bool:
        return True

    async def async_discover_capabilities(self) -> None:
        self.on_disconnect()
        client = self.client
        if client is None:
            raise BedNotConnectedError
        self._link = select_link(
            self._coordinator.hass, client, self._coordinator.address, self._coordinator.entry.data
        )
        self._transport = self._link.transport
        self._verified_family = TRANSPORTS[self._transport].family
        self._verified_feedback = self._link.rx is not None

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._generation = self._coordinator.connection_generation
        self._require_link()
        if self.requires_notification_channel:
            await session.async_start_notify()

    def on_disconnect(self) -> None:
        self._legacy_assembler.reset()
        self._light_toggle_settle_until = 0.0
        self._light_state_generation += 1
        if self._light_status is not None:
            self._light_status = None
            self.forward_controller_state_update(UNDER_BED_LIGHTS_ON, None)
        if self._massage_remaining is not None:
            self._massage_remaining = None
            self.forward_controller_state_update(MASSAGE_REMAINING_MINUTES, None)
        self._notifying = None
        self._link = None
        self._generation = None
        self._transport = None

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._require_link()
        rx = link.rx
        if rx is None:
            return

        def handle(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if self._notifying is link and self._is_current(link) and sender.handle == rx.handle:
                if len(data) in (16, 20):
                    self._notification_handler(sender, data)
                else:
                    self.forward_raw_notification(sender.uuid, bytes(data))

        async with self.ble_lock:
            if not self._is_current(link) or self._notifying is link:
                return
            self._notifying = link
            try:
                await link.client.start_notify(rx, handle)
            except BaseException:
                self._notifying = None
                raise

    async def stop_notify(self) -> None:
        async with self.ble_lock:
            link, self._notifying = self._notifying, None
            if link is not None and link.rx is not None and self._is_current(link):
                await link.client.stop_notify(link.rx)

    def _is_current(self, link: ReceiverLink) -> bool:
        return (
            link is self._link
            and link.client is self.client
            and link.client.is_connected
            and getattr(link.client, "_backend", None) is link.backend
            and self._generation == self._coordinator.connection_generation
        )

    def _require_link(self) -> ReceiverLink:
        if self._link is None or not self._is_current(self._link):
            raise BedNotConnectedError
        return self._link

    def _resolve_transport(self) -> TransportKey:
        return self._require_link().transport

    async def _write_on(
        self,
        link: ReceiverLink,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        deadline: float | None = None,
        on_submit: Callable[[], None] | None = None,
        cleanup: bool = False,
    ) -> bool:
        context = current_command_context()
        if context is not None and context.cancel_event is not cancel:
            context = None
        caller_cancelling = capture_caller_cancellation()
        written = False

        def admit() -> None:
            if not self._is_current(link):
                note_frame_skipped()
                raise BedNotConnectedError
            now = asyncio.get_running_loop().time()
            if (
                cancel.is_set()
                or caller_cancelling()
                or (deadline is not None and now >= deadline)
                or (context is not None and (
                    (context.hold_deadline is not None and now >= context.hold_deadline)
                    or (context.caller_is_cancelling is not None and context.caller_is_cancelling())
                ))
            ):
                note_frame_skipped()
                raise _WriteEnded

        def submit() -> None:
            admit()
            if on_submit is not None:
                on_submit()

        def delivered() -> None:
            nonlocal written
            written = True

        backend = native_bluez_backend(link.client)

        async def write_local(outbound: bytes) -> None:
            assert backend is not None
            await write_bluez_with_admission(
                link.client, backend, link.tx, outbound,
                response=True, admit=admit, on_submit=self._submits(frame, on_submit),
            )

        try:
            admit()
            await self._write_gatt_with_retry(
                link.tx.uuid,
                frame,
                cancel_event=cancel,
                response=True,
                characteristic=link.tx,
                expected_client=link.client,
                on_submit=submit if backend is None else None,
                on_write=delivered,
                track_command_write=not cleanup,
                settle_write=True,
                write_timeout=_WRITE_TIMEOUT,
                write_operation=write_local if backend is not None else None,
            )
        except _WriteEnded:
            if caller_cancelling():
                raise asyncio.CancelledError from None
        return written

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 150,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        # Only the movement method refreshes; every other Dr Oz action writes once.
        link = self._require_link()
        if repeat_count != 1 or command not in _FRAMES[link.transport]:
            raise self.not_supported("this Bluetooth command")
        await self._write_on(link, command, cancel_event or self._coordinator.cancel_command)

    async def _action(self, action: str) -> None:
        # A completed one-shot has no follow-up query, even if its link drops.
        await self.write_command(self._frame(action))

    async def _stop_on(self, link: ReceiverLink, *, cleanup: bool = False) -> bool:
        stop = STOP_WORD if link.transport == "okin_legacy" else STOP_OPCODE
        return await self._write_on(
            link, command(link.transport, stop), asyncio.Event(), cleanup=cleanup
        )

    async def _write_stop_key(self, code: int) -> None:
        link = self._require_link()
        await self._write_on(link, command(link.transport, code), asyncio.Event())

    async def _send_stop(self) -> None:
        context = current_command_context()
        if context is not None and any(c.cleanup_stop_sent for c in context.preempted_contexts):
            return
        await self._stop_on(self._require_link())

    def _admit_release(
        self, link: ReceiverLink, context: CommandContext | None,
    ) -> Callable[[], None]:
        """Register an original-link abort only after a write reaches the backend."""
        async def abort(owner: CommandContext) -> None:
            if not owner.cleanup_stop_sent:
                owner.cleanup_stop_sent = await self._stop_on(link, cleanup=True)

        def submitted() -> None:
            if context is not None:
                context.paired_abort_stop = abort

        return submitted

    async def _motion(self, action: str, duration_ms: int | None = None) -> None:
        link = self._require_link()
        frame = self._frame(action)
        cancel = self._coordinator.cancel_command
        count, interval_ms = self.motor_pulse_settings()
        context = current_command_context()
        if (leased := self.leased_hold_refreshes(interval_ms)) is not None:
            count, duration_ms = leased, None
        elif duration_ms is not None:
            count = self.timed_move_repeat_count(duration_ms, interval_ms)
        interval = interval_ms / 1000
        loop = asyncio.get_running_loop()
        deadline = loop.time() + duration_ms / 1000 if duration_ms is not None else None
        release_on_abort = self._admit_release(link, context)
        sent_at: float | None = None

        def submitted() -> None:
            nonlocal sent_at
            sent_at = loop.time()
            release_on_abort()

        async def release() -> None:
            if sent_at is None:
                return
            ended = context.cancellation_started_at if context is not None else None
            if ended is None:
                ended = loop.time()
            await asyncio.sleep(max(0, ended + DR_OZ.release_ms / 1000 - loop.time()))
            stopped = await self._stop_on(link, cleanup=True)
            if context is not None:
                context.cleanup_stop_sent = stopped

        async with self.releasing(release):
            try:
                for index in range(count):
                    if not await self._write_on(
                        link, frame, cancel, deadline=deadline, on_submit=submitted
                    ):
                        return
                    if index + 1 == count:
                        break
                    assert sent_at is not None
                    next_pulse = sent_at + interval
                    if deadline is not None and next_pulse >= deadline:
                        await cancellable(asyncio.sleep(max(0, deadline - loop.time())), cancel)
                        break
                    await cancellable(asyncio.sleep(max(0, next_pulse - loop.time())), cancel)
            except asyncio.CancelledError:
                note_frame_skipped()
                task = asyncio.current_task()
                if not cancel.is_set() or (task is not None and task.cancelling()):
                    raise

    async def _preset(self, action: str) -> None:
        link = self._require_link()
        frame = self._frame(action)
        route = DR_OZ.routes[link.transport]
        cancel = self._coordinator.cancel_command
        context = current_command_context()
        release_on_abort = self._admit_release(link, context)
        started = False

        def submitted() -> None:
            nonlocal started
            started = True
            release_on_abort()

        async def release() -> None:
            if started and route.recall.stop and action not in route.no_stop_presets:
                stopped = await self._stop_on(link, cleanup=True)
                if context is not None:
                    context.cleanup_stop_sent = stopped

        async with self.releasing(release):
            for _ in range(route.recall.repeats):
                if not await self._write_on(link, frame, cancel, on_submit=submitted):
                    break

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        # Keep timed_move inside this controller's original-link release scope.
        def timed_move(axis: str) -> Callable[[BedController, bool, int], Coroutine[Any, Any, None]]:
            async def move(controller: BedController, up: bool, duration_ms: int) -> None:
                if not isinstance(controller, DrOzController):
                    raise TypeError("Expected a Dr Oz Base controller")
                controller._require_manual(axis)
                await controller._motion(f"{_MOVE_ACTIONS[axis]}_{'up' if up else 'down'}", duration_ms)

            return move

        return tuple(
            replace(spec, scheduler_resource="*", stop_scope="side", timed_move_fn=timed_move(spec.key))
            for spec in super().motor_control_specs
        )
