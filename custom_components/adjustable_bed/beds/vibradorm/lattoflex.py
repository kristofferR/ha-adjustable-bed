"""Owner-selected Lattoflex CBI receiver and its cancellation-only motion."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Final

from bleak import BleakClient
from bleak.exc import BleakError

from ...codec import vibradorm as codec
from ...command_scheduler import (
    capture_caller_cancellation,
    current_command_context,
    note_frame_skipped,
    note_write_not_counted,
)
from ...const import BED_TYPE_LATTOFLEX
from ...errors import BedNotConnectedError, invalid
from ...execution import HOLD_CEILING_MS, ExecutionCapabilities
from ...profiles import lattoflex as app
from ..base import BedController, require_controller
from ..bluez_write import native_bluez_backend, write_bluez_with_admission
from ..cancellation import cancellable
from ..entity_specs import ControllerMotorHoldSpec, MotorControlSpec
from ..lifecycle import CapabilitySnapshotPolicy, ControllerSession
from ..proxy_write import esphome_peer

if TYPE_CHECKING:
    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.service import BleakGATTServiceCollection
    from bleak_esphome.backend.client import ESPHomeClient
    from dbus_fast.aio import MessageBus

    from ...coordinator import AdjustableBedCoordinator

_IO_TIMEOUT: Final = 2.0
_REFRESH: Final = app.REFRESH_MS / 1000


class _DispatchEnded(Exception):
    """A cancelled or expired operation never reached another native dispatch."""


@dataclass(slots=True)
class _Link:
    client: BleakClient
    address: str
    backend: BleakClientBlueZDBus | None
    bus: MessageBus | None
    proxy: ESPHomeClient | None
    services: BleakGATTServiceCollection
    tx: BleakGATTCharacteristic
    rx: BleakGATTCharacteristic
    reports: dict[app.Family, app.Report] = field(default_factory=dict)
    requested: set[app.Family] = field(default_factory=set)
    subscription: object | None = None

    @property
    def bed_info(self) -> app.BedInfo | None:
        report = self.reports.get(app.Family.BED)
        return report if isinstance(report, app.BedInfo) else None

    def check(self) -> None:
        if (
            not self.client.is_connected
            or self.client.address.casefold() != self.address.casefold()
            or native_bluez_backend(self.client) is not self.backend
            or (self.backend is not None and self.backend._bus is not self.bus)
            or esphome_peer(self.client, self.address) is not self.proxy
            or self.client.services is not self.services
        ):
            raise BedNotConnectedError()

    async def subscribe(self, current: Callable[[], bool]) -> None:
        self.check()
        if not current():
            raise BedNotConnectedError()
        if self.subscription is not None:
            return
        token = object()

        def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if sender is not self.rx or self.subscription is not token or not current():
                return
            try:
                self.check()
            except BedNotConnectedError:
                return
            if (decoded := app.parse_report(bytes(data))) is not None:
                family, report = decoded
                if family in self.requested:
                    self.reports[family] = report

        async with asyncio.timeout(_IO_TIMEOUT):
            await self.client.start_notify(self.rx, receive)
        self.check()
        if not current():
            raise BedNotConnectedError()
        self.subscription = token

    async def write(
        self,
        frame: bytes,
        admit: Callable[[], None],
        *,
        family: app.Family | None = None,
    ) -> None:
        def check() -> None:
            self.check()
            if self.subscription is None:
                raise BedNotConnectedError()
            admit()

        def submitted() -> None:
            if family is not None:
                self.requested.add(family)

        if self.proxy is not None:
            check()
            submitted()
            await self.client.write_gatt_char(self.tx, frame, response=False)
            note_write_not_counted()  # Only the enclosing movement write records delivery.
            return

        assert self.backend is not None
        await write_bluez_with_admission(
            self.client, self.backend, self.tx, frame,
            response=False, admit=check, on_submit=submitted if family is not None else None,
            track_command_write=False,
        )


def require_receiver(data: Mapping[str, object], address: str, peer: str) -> None:
    """The configured app and exact Bluetooth address both need owner confirmation."""
    if not app.confirmed_receiver(data, address) or address.casefold() != peer.casefold():
        raise BedNotConnectedError("lattoflex_selection")


def _select_link(client: BleakClient, address: str, data: Mapping[str, object]) -> _Link:
    require_receiver(data, address, client.address)
    if not client.is_connected:
        raise BedNotConnectedError()
    backend = native_bluez_backend(client)
    bus = backend._bus if backend is not None else None
    proxy = esphome_peer(client, address)
    if bus is None and proxy is None:
        raise BedNotConnectedError("lattoflex_backend")

    table = client.services
    services = [service for service in table if service.uuid.casefold() == codec.SERVICE_UUID]
    if len(services) != 1:
        raise BedNotConnectedError("lattoflex_roles")
    (service,) = services

    def role(uuid: str, prop: str) -> BleakGATTCharacteristic:
        matches = [char for char in service.characteristics if char.uuid.casefold() == uuid]
        if len(matches) != 1:
            raise BedNotConnectedError("lattoflex_roles")
        (char,) = matches
        if (
            prop not in char.properties
            or char.service_handle != service.handle
            or table.get_characteristic(char.handle) is not char
        ):
            raise BedNotConnectedError("lattoflex_roles")
        return char

    tx = role(codec.CBI_CHAR_UUID, "write-without-response")
    rx = role(codec.RESPONSE_CHAR_UUID, "notify")
    if tx.handle == rx.handle:
        raise BedNotConnectedError("lattoflex_roles")
    return _Link(client, address, backend, bus, proxy, table, tx, rx)


async def _query(
    link: _Link,
    family: app.Family,
    send: Callable[[app.Family, float], Awaitable[None]],
) -> None:
    """Allow up to five 100 ms attempts on this subscription and stop on a reply."""
    loop = asyncio.get_running_loop()
    await asyncio.sleep(app.QUERY_INTERVAL)
    for _ in range(app.QUERY_ATTEMPTS):
        if family in link.reports:
            return
        try:
            await send(family, loop.time() + app.QUERY_INTERVAL)
        except _DispatchEnded:
            pass
        if family in link.reports:
            return
        await asyncio.sleep(app.QUERY_INTERVAL)


async def probe_receiver(client: BleakClient, address: str, data: Mapping[str, object]) -> int:
    """Check live roles and a same-link bed report without issuing any movement."""
    link = _select_link(client, address, data)
    await link.subscribe(lambda: client.is_connected)

    async def send(family: app.Family, deadline: float) -> None:
        def admit() -> None:
            if asyncio.get_running_loop().time() >= deadline:
                raise _DispatchEnded

        try:
            async with asyncio.timeout(_IO_TIMEOUT):
                await link.write(app.query(family), admit, family=family)
        finally:
            note_write_not_counted()

    try:
        await _query(link, app.Family.BED, send)
        link.check()
        if link.bed_info is None:
            raise BedNotConnectedError("lattoflex_bed_report")
        return link.bed_info.mask & app.AXIS_MASK
    finally:
        # The setup operation closes this client. Drop callback ownership now.
        link.subscription = None


class LattoflexController(BedController):
    """Use reported actuator bits and keep every direction refresh on its original link."""

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._link: _Link | None = None
        self._generation: int | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.CBI_CHAR_UUID

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def startup_verifies_control_access(self) -> bool:
        return False

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def restore_notifications_after_cancel(self) -> bool:
        return False

    @property
    def requires_connection_reset(self) -> bool:
        return self._link is None or self._link.bed_info is None or self._link.subscription is None

    @property
    def memory_slot_count(self) -> int:
        return 0

    @property
    def capability_snapshot_policy(self) -> CapabilitySnapshotPolicy:
        return CapabilitySnapshotPolicy(deferred_reload=True)

    def capability_snapshot(self) -> dict[str, int] | None:
        return (
            {"axis_mask": info.mask & app.AXIS_MASK}
            if self._link is not None and (info := self._link.bed_info) is not None
            else None
        )

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        if self._link is None or not self._current(self._link):
            return {}
        return {family.name.lower(): asdict(report) for family, report in self._link.reports.items()}

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        if not app.confirmed_receiver(self._coordinator.entry.data, self._coordinator.address):
            return ()
        snapshot = self.capability_snapshot()
        if snapshot is None:
            capabilities = self._coordinator.entry.data.get("capabilities")
            stored = capabilities.get(BED_TYPE_LATTOFLEX) if isinstance(capabilities, Mapping) else None
            value = stored.get("axis_mask") if isinstance(stored, Mapping) else None
            mask = value if type(value) is int and 0 <= value <= app.AXIS_MASK else 0
        else:
            mask = snapshot["axis_mask"]
        return tuple(_motor_spec(axis) for axis, bit in app.AXIS_BITS.items() if mask & bit)

    @property
    def has_bed_height_support(self) -> bool:
        return any(spec.key == "bed_height" for spec in self.motor_control_specs)

    def _current(self, link: _Link) -> bool:
        return (
            self._link is link
            and self._coordinator.controller is self
            and self.client is link.client
            and self._coordinator.address.casefold() == link.address.casefold()
            and self._coordinator.connection_generation == self._generation
        )

    def _live(self, link: _Link, *, require_bed: bool = False) -> None:
        if not self._current(link):
            raise BedNotConnectedError()
        link.check()
        if require_bed and (link.subscription is None or link.bed_info is None):
            raise BedNotConnectedError("lattoflex_bed_report")

    async def async_on_connect(self, session: ControllerSession) -> None:
        if self.client is None or not session.is_current():
            raise BedNotConnectedError()
        self.on_disconnect()
        link = self._link = _select_link(
            self.client, session.address, self._coordinator.entry.data,
        )
        self._generation = self._coordinator.connection_generation
        await self.start_notify()

        async def send(family: app.Family, deadline: float) -> None:
            await self._write(
                link, app.query(family), asyncio.Event(), deadline, family=family,
            )

        await _query(link, app.Family.BED, send)
        self._live(link, require_bed=True)
        session.persist_capability_snapshot()
        info = link.bed_info
        assert info is not None
        families = [app.Family.ENGINE]
        if info.lamp:
            families.append(app.Family.LAMP)
        if info.heating:
            families.append(app.Family.HEATING)
        for family in families:
            try:
                await _query(link, family, send)
            except (BleakError, TimeoutError):
                # Readback is diagnostic. A failed optional query cannot gate direction.
                self._live(link, require_bed=True)
        self._live(link, require_bed=True)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if (link := self._link) is None:
            raise BedNotConnectedError()
        async with self._ble_lock:
            await link.subscribe(lambda: self._current(link))

    async def stop_notify(self) -> None:
        if (link := self._link) is None:
            return
        subscribed = link.subscription is not None
        link.subscription = None
        try:
            if subscribed and self._current(link):
                async with self._ble_lock, asyncio.timeout(_IO_TIMEOUT):
                    self._live(link)
                    await link.client.stop_notify(link.rx)
        finally:
            if self._link is link:
                self.on_disconnect()

    def on_disconnect(self) -> None:
        if self._link is not None:
            self._link.subscription = None
        self._link = None
        self._generation = None

    async def _write(
        self,
        link: _Link,
        frame: bytes,
        cancel: asyncio.Event,
        deadline: float,
        *,
        axis: str | None = None,
        family: app.Family | None = None,
    ) -> None:
        caller_is_cancelling = capture_caller_cancellation()
        context = current_command_context()
        if context is not None and context.cancel_event is not cancel:
            context = None

        def admit() -> None:
            self._live(link, require_bed=axis is not None)
            now = asyncio.get_running_loop().time()
            if (
                cancel.is_set()
                or caller_is_cancelling()
                or now >= deadline
                or (
                    context is not None and (
                        (context.hold_deadline is not None and now >= context.hold_deadline)
                        or (context.caller_is_cancelling is not None
                            and context.caller_is_cancelling())
                    )
                )
            ):
                raise _DispatchEnded
            if axis is not None and (
                (info := link.bed_info) is None or not info.mask & app.AXIS_BITS[axis]
            ):
                raise invalid("lattoflex_axis")

        async def dispatch(data: bytes) -> None:
            await link.write(data, admit, family=family)

        try:
            await self._write_gatt_with_retry(
                link.tx.uuid, frame, cancel_event=cancel, response=False,
                characteristic=link.tx, expected_client=link.client, before_write=admit,
                track_command_write=family is None, settle_write=True, write_timeout=_IO_TIMEOUT,
                write_operation=dispatch,
            )
        except (_DispatchEnded, ConnectionError):
            if family is None:
                note_frame_skipped()
            raise

    async def _move(self, axis: str, up: bool, duration_ms: int = app.REFRESH_MS) -> None:
        if (link := self._link) is None:
            raise BedNotConnectedError()
        self._live(link, require_bed=True)
        cancel = self._coordinator.cancel_command
        frame = codec.command(app.DIRECTIONS[axis][0 if up else 1])
        loop = asyncio.get_running_loop()
        due = loop.time()
        bounded_ms = min(duration_ms, HOLD_CEILING_MS)
        end = due + bounded_ms / 1000
        for _ in range(0, bounded_ms, app.REFRESH_MS):
            if cancel.is_set():
                note_frame_skipped()
                return
            if due >= end:
                return
            if (delay := due - loop.time()) > 0:
                await cancellable(asyncio.sleep(delay), cancel)
            expires = min(end, due + _REFRESH)
            try:
                await self._write(link, frame, cancel, expires, axis=axis)
            except _DispatchEnded:
                return
            now = loop.time()
            if now >= expires:
                return
            # The app waits after the previous attempt. Never bunch late refreshes.
            due = now + _REFRESH

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(
            control
            for spec in self.motor_control_specs
            for control in (f"{spec.key}_up", f"{spec.key}_down")
        )

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise invalid("lattoflex_axis")
        axis, direction = control.rsplit("_", 1)
        await self._move(axis, direction == "up", self.leased_hold_ms(duration_ms))

    async def move_head_up(self) -> None:
        await self._move("head", True)

    async def move_head_down(self) -> None:
        await self._move("head", False)

    async def move_back_up(self) -> None:
        await self._move("back", True)

    async def move_back_down(self) -> None:
        await self._move("back", False)

    async def move_legs_up(self) -> None:
        await self._move("legs", True)

    async def move_legs_down(self) -> None:
        await self._move("legs", False)

    async def move_feet_up(self) -> None:
        await self._move("feet", True)

    async def move_feet_down(self) -> None:
        await self._move("feet", False)

    async def move_bed_height_up(self) -> None:
        await self._move("bed_height", True)

    async def move_bed_height_down(self) -> None:
        await self._move("bed_height", False)

    async def stop_all(self) -> None:
        """The scheduler fences the refresh. Direction release has no wire frame."""

    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = move_bed_height_stop = stop_all

    async def write_command(
        self, command: bytes, repeat_count: int = 1, repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        raise NotImplementedError

    async def preset_flat(self) -> None:
        raise NotImplementedError

    async def preset_memory(self, memory_num: int) -> None:
        raise NotImplementedError

    program_memory = preset_memory


def _motor_spec(axis: str) -> MotorControlSpec:
    async def move(controller: BedController, up: bool, duration_ms: int = app.REFRESH_MS) -> None:
        bed = require_controller(controller, LattoflexController)
        await bed._move(axis, up, bed.leased_hold_ms(duration_ms))

    return MotorControlSpec(
        axis, axis, lambda ctrl: move(ctrl, True), lambda ctrl: move(ctrl, False),
        lambda ctrl: ctrl.stop_all(), stop_scope="side",
        hold=ControllerMotorHoldSpec(
            f"{axis}_up", f"{axis}_down", press_hold_ms=app.REFRESH_MS,
            press_is_native=True, stop_scope="side",
        ),
        timed_move_fn=move,
    )
