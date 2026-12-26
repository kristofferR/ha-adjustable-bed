"""Owner-selected Lattoflex CBI receiver and its cancellation-only motion."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak import BleakClient
from bleak.exc import BleakError

from ...card import CARD_CLIMATE, CARD_LIGHTING, CARD_PRESETS
from ...codec import vibradorm as codec
from ...command_scheduler import (
    Delivery,
    capture_caller_cancellation,
    current_command_context,
    delivered,
    note_frame_skipped,
    note_write_not_counted,
)
from ...const import BED_TYPE_LATTOFLEX
from ...controller_state import StateKey, StateUpdate
from ...errors import BedNotConnectedError, invalid
from ...execution import HOLD_CEILING_MS, ExecutionCapabilities
from ...profiles import lattoflex as app
from ...state_keys import LIGHT_LEVEL, LIGHT_TIMER_OPTION, UNDER_BED_LIGHTS_ON
from ..base import BedController, require_controller
from ..bluez_write import native_bluez_backend, write_bluez_with_admission
from ..cancellation import cancellable
from ..catalog_buttons import Kind, catalog_button, unique_buttons
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
)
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
_HEATING_ON: Final = StateKey[bool | None]("lattoflex_heating_on")
_HEATING_LEVEL: Final = StateKey[int | None]("lattoflex_heating_level")
_HEATING_TIMER: Final = StateKey[str | None]("lattoflex_heating_timer")
_CAN_UNDO: Final = StateKey[bool]("lattoflex_can_undo")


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
    settings: dict[app.Family, app.AccessoryInfo] = field(default_factory=dict)
    used_engine_report: app.Report | None = None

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

    async def subscribe(
        self, current: Callable[[], bool],
        on_accessory: Callable[[app.Family, app.AccessoryInfo], None] | None = None,
    ) -> None:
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
                    if isinstance(report, app.AccessoryInfo):
                        self.settings[family] = report
                        if on_accessory is not None:
                            on_accessory(family, report)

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
    *,
    refresh: bool = False,
) -> None:
    """Allow up to five 100 ms attempts on this subscription and stop on a reply."""
    loop = asyncio.get_running_loop()
    previous = link.reports.get(family) if refresh else None
    await asyncio.sleep(app.QUERY_INTERVAL)
    for _ in range(app.QUERY_ATTEMPTS):
        if link.reports.get(family) is not previous:
            return
        try:
            await send(family, loop.time() + app.QUERY_INTERVAL)
        except _DispatchEnded:
            pass
        if link.reports.get(family) is not previous:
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


@dataclass(frozen=True, slots=True)
class _Position:
    targets: app.Targets
    axes: int = app.AXIS_MASK
    interval_ms: int = app.POSITION_REFRESH_MS
    undo: bool = False


def _hold(control: str) -> ControllerHoldSpec:
    return ControllerHoldSpec(control, app.POSITION_TAP_MS, tap_before_hold=True)


class LattoflexController(BedController):
    """Use reported actuator bits and keep every direction refresh on its original link."""

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._link: _Link | None = None
        self._generation: int | None = None
        self._undo: app.Targets | None = None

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
        return self._axis_mask != 0

    @property
    def restore_notifications_after_cancel(self) -> bool:
        return False

    @property
    def requires_connection_reset(self) -> bool:
        return self._link is None or self._link.bed_info is None or self._link.subscription is None

    @property
    def memory_slot_count(self) -> int:
        return len(app.MEMORY_POSITIONS) if self._axis_mask else 0

    @property
    def memory_slot_names(self) -> tuple[str, ...]:
        return ("Seating and reading", "Leg elevation", "Relaxation") if self._axis_mask else ()

    @property
    def supports_memory_presets(self) -> bool:
        return self.memory_slot_count > 0

    @property
    def has_dynamic_buttons(self) -> bool:
        return True

    @property
    def has_dynamic_controller_entities(self) -> bool:
        return True

    @property
    def persisted_app_state(self) -> dict[str, object]:
        return {"undo": list(self._undo) if self._undo is not None else None}

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        self._undo = None
        match state.get("undo"):
            case [int() as head, int() as back, int() as legs, int() as feet, int() as height]:
                targets = (head, back, legs, feet, height)
                if all(type(value) is int and 0 <= value <= 255 for value in targets):
                    self._undo = targets

    def _remember_position(self, report: app.Report | None) -> None:
        self._undo = report.axes if isinstance(report, app.EngineInfo) else None
        self.forward_controller_state_updates(_CAN_UNDO(self._undo is not None))

    def _stored_capabilities(self) -> Mapping[str, object]:
        capabilities = self._coordinator.entry.data.get("capabilities")
        stored = capabilities.get(BED_TYPE_LATTOFLEX) if isinstance(capabilities, Mapping) else None
        return stored if isinstance(stored, Mapping) else {}

    @property
    def _axis_mask(self) -> int:
        if not app.confirmed_receiver(self._coordinator.entry.data, self._coordinator.address):
            return 0
        if self._link is not None and (info := self._link.bed_info) is not None:
            return info.mask & app.AXIS_MASK
        value = self._stored_capabilities().get("axis_mask")
        return value if type(value) is int and 0 <= value <= app.AXIS_MASK else 0

    @property
    def capability_snapshot_policy(self) -> CapabilitySnapshotPolicy:
        return CapabilitySnapshotPolicy(deferred_reload=True)

    def capability_snapshot(self) -> dict[str, int] | None:
        if self._link is None or (info := self._link.bed_info) is None:
            return None
        snapshot = {"axis_mask": info.mask & app.AXIS_MASK}
        if info.lamp:
            snapshot["lamp"] = 1
        if info.heating:
            snapshot["heating"] = 1
        return snapshot

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        if self._link is None or not self._current(self._link):
            return {}
        return {family.name.lower(): asdict(report) for family, report in self._link.reports.items()}

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        mask = self._axis_mask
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
            await link.subscribe(
                lambda: self._current(link),
                lambda family, report: self.forward_controller_state_updates(*_accessory_state(family, report)),
            )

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
        validate: Callable[[], None] | None = None,
        on_write: Callable[[], None] | None = None,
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
            if validate is not None:
                validate()

        async def dispatch(data: bytes) -> None:
            await link.write(data, admit, family=family)

        try:
            await self._write_gatt_with_retry(
                link.tx.uuid, frame, cancel_event=cancel, response=False,
                characteristic=link.tx, expected_client=link.client, before_write=admit,
                track_command_write=family is None, settle_write=True, write_timeout=_IO_TIMEOUT,
                write_operation=dispatch, on_write=on_write,
            )
        except (_DispatchEnded, ConnectionError):
            if family is None:
                note_frame_skipped()
            raise

    async def _move(self, axis: str, up: bool, duration_ms: int = app.REFRESH_MS) -> None:
        if (link := self._link) is None:
            raise BedNotConnectedError()
        self._live(link, require_bed=True)
        frame = codec.command(app.DIRECTIONS[axis][0 if up else 1])
        before = link.reports.get(app.Family.ENGINE)
        if before is link.used_engine_report:
            before = None
        first = True

        def remember_if_first() -> None:
            nonlocal first
            if first:
                self._remember_position(before)
                first = False
            link.used_engine_report = link.reports.get(app.Family.ENGINE)

        await self._refresh(link, frame, duration_ms, app.REFRESH_MS, axis=axis, on_write=remember_if_first)

    async def _refresh(
        self, link: _Link, frame: bytes, duration_ms: int, interval_ms: int, *,
        axis: str | None = None, validate: Callable[[], None] | None = None,
        on_write: Callable[[], None] | None = None,
    ) -> None:
        """Repeat a held frame. The bed stops without it, so nothing follows the last one."""
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        due = loop.time()
        bounded_ms = min(duration_ms, HOLD_CEILING_MS)
        end = due + bounded_ms / 1000
        for _ in range(0, bounded_ms, interval_ms):
            if cancel.is_set():
                note_frame_skipped()
                return
            if due >= end:
                return
            if (delay := due - loop.time()) > 0:
                await cancellable(asyncio.sleep(delay), cancel)
            expires = min(end, due + interval_ms / 1000)
            try:
                await self._write(
                    link, frame, cancel, expires, axis=axis, validate=validate, on_write=on_write
                )
            except _DispatchEnded:
                return
            # The app waits after the previous attempt. Never bunch late refreshes. One
            # slow write does not end the hold either.
            now = loop.time()
            due = now + interval_ms / 1000

    def _positions(self) -> dict[str, _Position]:
        """The buttons that send a target for as long as they are held."""
        if not (mask := self._axis_mask):
            return {}
        return {
            "flat": _Position((0, 0, 0, 0, 0)),
            **{
                f"memory_{slot}": _Position(targets, interval_ms=app.MEMORY_REFRESH_MS)
                for slot, targets in enumerate(app.MEMORY_POSITIONS, start=1)
            },
            **{
                f"finder_{index}": _Position(position.targets, axes=position.mask)
                for index, position in enumerate(app.FINDER_POSITIONS, start=1)
                if mask & position.mask
            },
            **({} if self._undo is None else {
                "undo": _Position(self._undo, interval_ms=app.REFRESH_MS, undo=True)
            }),
        }

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return (
            *(
                control
                for spec in self.motor_control_specs
                for control in (f"{spec.key}_up", f"{spec.key}_down")
            ),
            *self._positions(),
        )

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if (position := self._positions().get(control)) is not None:
            await self._send_position(
                app.target_frame(position.targets), axes=position.axes,
                remember=not position.undo, query_after=position.undo,
                interval_ms=position.interval_ms, duration_ms=self.leased_hold_ms(duration_ms),
            )
            return
        if control not in self.held_control_options:
            raise invalid("lattoflex_axis")
        axis, direction = control.rsplit("_", 1)
        await self._move(axis, direction == "up", self.leased_hold_ms(duration_ms))

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        control = key.removeprefix("preset_")
        return _hold(control) if control in self._positions() else None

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

    def _ready_link(self) -> _Link:
        if (link := self._link) is None:
            raise BedNotConnectedError()
        self._live(link, require_bed=True)
        return link

    async def _send_control(
        self, link: _Link, frame: bytes, validate: Callable[[], None] | None = None,
        *, on_write: Callable[[], None] | None = None,
    ) -> bool:
        cancel = self._coordinator.cancel_command
        sent = False

        def mark_sent() -> None:
            nonlocal sent
            sent = True
            if on_write is not None:
                on_write()

        try:
            await self._write(
                link, frame, cancel, asyncio.get_running_loop().time() + _REFRESH,
                validate=validate, on_write=mark_sent,
            )
        except _DispatchEnded:
            return False
        return sent

    async def _refresh_report(self, link: _Link, family: app.Family) -> None:
        cancel = self._coordinator.cancel_command

        async def send(request: app.Family, deadline: float) -> None:
            await self._write(link, app.query(request), cancel, deadline, family=request)

        await cancellable(_query(link, family, send, refresh=True), cancel)

    async def _send_position(
        self, frame: bytes, *, axes: int = app.AXIS_MASK, remember: bool = True,
        query_after: bool = False, interval_ms: int = app.POSITION_REFRESH_MS,
        duration_ms: int = app.POSITION_PRESS_MS,
    ) -> None:
        link = self._ready_link()
        before: app.Report | None = None

        def validate() -> None:
            if (info := link.bed_info) is None or not info.mask & axes:
                note_frame_skipped()
                raise invalid("lattoflex_axis")

        if remember:
            validate()
            previous = link.reports.get(app.Family.ENGINE)
            await self._refresh_report(link, app.Family.ENGINE)
            report = link.reports.get(app.Family.ENGINE)
            if report is not previous:
                before = report

        sent = False

        def record_position_write() -> None:
            nonlocal sent
            link.used_engine_report = link.reports.get(app.Family.ENGINE)
            if remember and not sent:
                self._remember_position(before)
            sent = True

        await self._refresh(
            link, frame, duration_ms, interval_ms, validate=validate, on_write=record_position_write
        )
        if query_after and sent and not self._coordinator.cancel_command.is_set():
            await self._refresh_report(link, app.Family.ENGINE)

    async def preset_flat(self) -> None:
        await self.hold_control("flat", app.POSITION_PRESS_MS)

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self.hold_control(f"memory_{memory_num}", app.POSITION_PRESS_MS)

    async def program_memory(self, memory_num: int) -> None:
        raise NotImplementedError

    async def reset_motor_position(self) -> None:
        await self._send_position(app.RESET, query_after=True, interval_ms=app.REFRESH_MS)

    async def undo_position(self) -> None:
        if self._undo is None:
            note_frame_skipped()
            raise invalid("lattoflex_undo")
        await self.hold_control("undo", app.POSITION_PRESS_MS)

    async def apply_drawing(
        self, targets: app.Targets, duration_ms: int = app.POSITION_PRESS_MS
    ) -> None:
        await self._send_position(app.target_frame(targets), duration_ms=duration_ms)

    async def finder_position(self, position: app.FinderPosition) -> None:
        await self._send_position(app.target_frame(position.targets), axes=position.mask)

    def _supports_accessory(self, family: app.Family) -> bool:
        if not app.confirmed_receiver(self._coordinator.entry.data, self._coordinator.address):
            return False
        info = self._link.bed_info if self._link is not None else None
        if info is not None:
            return info.lamp if family == app.Family.LAMP else info.heating
        return self._stored_capabilities().get(family.name.lower()) == 1

    @property
    def supports_lights(self) -> bool:
        return self._supports_accessory(app.Family.LAMP)

    supports_discrete_light_control = supports_light_state_feedback = supports_lights
    supports_light_toggle_control = supports_light_level_control = supports_light_timer = supports_lights

    @property
    def exposes_light_toggle_beside_light(self) -> bool:
        return True

    @property
    def light_level_min(self) -> int:
        return 1

    @property
    def light_level_max(self) -> int:
        return 6

    @property
    def light_timer_options(self) -> list[str]:
        return list(app.TIMERS[app.Family.LAMP])

    async def lights_on(self) -> None:
        await self._set_accessory(app.Family.LAMP, enabled=True)

    async def lights_off(self) -> None:
        await self._set_accessory(app.Family.LAMP, enabled=False)

    async def lights_toggle(self) -> None:
        await self._set_accessory(app.Family.LAMP, toggle=True)

    async def set_light_level(self, level: int) -> None:
        await self._set_accessory(app.Family.LAMP, level=level)

    async def set_light_timer(self, timer_option: str) -> None:
        await self._set_accessory(app.Family.LAMP, option=timer_option)

    async def _set_accessory(
        self, family: app.Family, *,
        enabled: bool | None = None, level: int | None = None, option: str | None = None,
        toggle: bool = False, memory: bool = False,
    ) -> None:
        link = self._ready_link()

        def validate() -> None:
            if not self._supports_accessory(family):
                note_frame_skipped()
                raise invalid("lattoflex_accessory")

        validate()
        before = link.settings.get(family)
        if before is None:
            await self._refresh_report(link, family)
            before = link.settings.get(family)
        if before is None:
            note_frame_skipped()
            raise invalid("lattoflex_accessory_report")

        minutes = before.minutes
        if option is not None:
            if option not in app.TIMERS[family]:
                note_frame_skipped()
                raise invalid("lattoflex_accessory_setting")
            minutes = app.TIMERS[family][option]
        if level is not None and not 1 <= level <= 6:
            note_frame_skipped()
            raise invalid("lattoflex_accessory_setting")
        if memory:
            level, minutes = app.MEMORY_SETTINGS[family]
            enabled = not (before.on and before.level == level)
            if not enabled:
                minutes = 0
        elif toggle:
            enabled = not before.on
        on = (before.on or level is not None) if enabled is None else enabled
        level = (level if level is not None else min(max(1, before.level), 6)) if on else 0
        setting = app.AccessoryInfo(on, level, minutes)
        def publish(delivery: Delivery) -> None:
            if delivery is Delivery.SENT and self._current(link) and link.settings.get(family) is before:
                link.settings[family] = setting
                self.forward_controller_state_updates(*_accessory_state(family, setting))

        with delivered(publish):
            if not await self._send_control(link, app.accessory_frame(family, level, minutes), validate):
                raise asyncio.CancelledError
        if not self._coordinator.cancel_command.is_set():
            await self._refresh_report(link, family)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        if not self._supports_accessory(app.Family.HEATING):
            return ()
        return (ControllerSwitchSpec(
            "lattoflex_heating", "lattoflex_heating", _heat_power, _HEATING_ON, card=CARD_CLIMATE,
        ),)

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        if not self._supports_accessory(app.Family.HEATING):
            return ()
        return (ControllerNumberSpec(
            "lattoflex_heating_level", "lattoflex_heating_level", _HEATING_LEVEL,
            1, 6, 1, _heat_level, cancel_running=False, card=CARD_CLIMATE,
        ),)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if not self._supports_accessory(app.Family.HEATING):
            return ()
        return (ControllerSelectSpec(
            "lattoflex_heating_timer", "lattoflex_heating_timer", _HEATING_TIMER,
            tuple(app.TIMERS[app.Family.HEATING]), _heat_timer, card=CARD_CLIMATE,
        ),)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        mask = self._axis_mask
        specs: list[ControllerButtonSpec | None] = []
        if mask:
            specs.extend((
                ControllerButtonSpec(
                    "lattoflex_reset_position", "Reset bed position", _unconfirmed_reset,
                    translation_key="lattoflex_reset_position", card=CARD_PRESETS,
                    requires_confirmation=True, enforce_confirmation=True,
                    confirmed_press_fn=lambda ctrl: require_controller(ctrl, LattoflexController).reset_motor_position(),
                    scheduler_resource="motor:*", invalidates_position=True,
                ),
                ControllerButtonSpec(
                    "lattoflex_undo_position", "Undo bed movement",
                    lambda ctrl: require_controller(ctrl, LattoflexController).undo_position(),
                    translation_key="lattoflex_undo_position", card=CARD_PRESETS,
                    scheduler_resource="motor:*", invalidates_position=True,
                    hold=_hold("undo"),
                ),
            ))
            specs.extend(
                catalog_button(
                    f"lattoflex_finder_{index}", position.name, partial(_finder_position, position=position),
                    kind=Kind.PRESET, scheduler_resource="motor:*", invalidates_position=True,
                    hold=_hold(f"finder_{index}"),
                )
                for index, position in enumerate(app.FINDER_POSITIONS, start=1) if mask & position.mask
            )
        for family, card in ((app.Family.LAMP, CARD_LIGHTING), (app.Family.HEATING, CARD_CLIMATE)):
            if self._supports_accessory(family):
                key = f"lattoflex_{family.name.lower()}_memory"
                specs.append(ControllerButtonSpec(
                    key, f"{family.name.capitalize()} memory", partial(_accessory_memory, family=family),
                    translation_key=key, cancel_movement=False, card=card,
                ))
        return unique_buttons(specs)

    def controller_button_available(self, key: str) -> bool:
        return key != "lattoflex_undo_position" or self._undo is not None


def _accessory_state(family: app.Family, report: app.AccessoryInfo) -> tuple[StateUpdate, ...]:
    level = report.level if 1 <= report.level <= 6 else None
    if family == app.Family.LAMP:
        option = "Off" if report.minutes == 0 or report.minutes > 60 else f"{report.minutes} min"
        return UNDER_BED_LIGHTS_ON(report.on), LIGHT_LEVEL(level), LIGHT_TIMER_OPTION(option)
    option = f"{report.minutes or 1} min"
    return _HEATING_ON(report.on), _HEATING_LEVEL(level), _HEATING_TIMER(option)


async def _unconfirmed_reset(_controller: BedController) -> None:
    raise invalid("button_confirmation_required")


async def _finder_position(controller: BedController, position: app.FinderPosition) -> None:
    await require_controller(controller, LattoflexController).finder_position(position)


async def _accessory_memory(controller: BedController, family: app.Family) -> None:
    await require_controller(controller, LattoflexController)._set_accessory(family, memory=True)


async def _heat_power(controller: BedController, enabled: bool) -> None:
    await require_controller(controller, LattoflexController)._set_accessory(app.Family.HEATING, enabled=enabled)


async def _heat_level(controller: BedController, level: float) -> None:
    await require_controller(controller, LattoflexController)._set_accessory(app.Family.HEATING, level=round(level))


async def _heat_timer(controller: BedController, option: str) -> None:
    await require_controller(controller, LattoflexController)._set_accessory(app.Family.HEATING, option=option)


def _motor_spec(axis: str) -> MotorControlSpec:
    async def move(controller: BedController, up: bool, duration_ms: int = app.REFRESH_MS) -> None:
        bed = require_controller(controller, LattoflexController)
        await bed._move(axis, up, bed.leased_hold_ms(duration_ms))

    # The app calls this motor "Angled positioning": it tilts the whole bed.
    name = "bed_tilt" if axis == "bed_height" else axis
    return MotorControlSpec(
        axis, name, lambda ctrl: move(ctrl, True), lambda ctrl: move(ctrl, False),
        lambda ctrl: ctrl.stop_all(), stop_scope="side",
        hold=ControllerMotorHoldSpec(
            f"{axis}_up", f"{axis}_down", press_hold_ms=app.REFRESH_MS,
            press_is_native=True, stop_scope="side",
        ),
        timed_move_fn=move,
    )
