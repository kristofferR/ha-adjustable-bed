"""Guarded native BLE movement for the two opt-in legacy Okin apps."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

from ..codec import okin_nframe as codec
from ..command_scheduler import (
    capture_caller_cancellation,
    current_command_context,
    note_frame_skipped,
)
from ..const import CONF_BED_TYPE, CONF_PROTOCOL_VARIANT, DEVICE_INFO_READ_TIMEOUT
from ..errors import BedNotConnectedError, invalid
from ..execution import HOLD_CEILING_MS
from ..profiles import okin_legacy_remotes as app
from .base import BedController, ProfileExecution, require_controller
from .bluez_write import native_bluez_backend, write_bluez_with_admission
from .builder import BuildContext
from .entity_specs import ControllerMotorHoldSpec, MotorControlSpec
from .gatt_write import GattWriteDeadlineExpired

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from bleak import BleakClient
    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.service import BleakGATTService, BleakGATTServiceCollection
    from dbus_fast import Message
    from dbus_fast.aio import MessageBus

    from ..coordinator import AdjustableBedCoordinator
    from .lifecycle import ControllerSession

_REFRESH: Final = app.REFRESH_MS / 1000
# Host transport watchdog for an outstanding WriteValue, independent of the handset cadence.
_WRITE_SETTLEMENT_S: Final = 1.0


class _MotionEnded(Exception):
    """This direction can no longer be submitted."""


@dataclass(frozen=True, slots=True)
class _Roles:
    writer: BleakGATTCharacteristic
    notifier: BleakGATTCharacteristic
    response: bool


@dataclass(slots=True)
class _Link:
    client: BleakClient
    address: str
    backend: BleakClientBlueZDBus
    bus: MessageBus
    services: BleakGATTServiceCollection
    main: _Roles
    aux: _Roles | None
    revision_one: bool
    is_current: Callable[[], bool]
    subscribed: list[BleakGATTCharacteristic] = field(default_factory=list)
    reports: dict[str, str] = field(default_factory=dict)
    ready: bool = False
    unconfirmed: BedNotConnectedError | None = None

    def encode(self, mask: int) -> bytes:
        return codec.frame(mask) if self.revision_one else codec.gateway_frame(mask)

    def check(self) -> None:
        if self.unconfirmed is not None:
            raise self.unconfirmed
        if (
            not self.is_current()
            or not self.client.is_connected
            or self.client.address.casefold() != self.address.casefold()
            or native_bluez_backend(self.client) is not self.backend
            or self.backend._bus is not self.bus
            or self.client.services is not self.services
        ):
            raise BedNotConnectedError()


def _select_link(
    client: BleakClient, address: str, profile: app.LegacyRemoteProfile, is_current: Callable[[], bool],
) -> _Link:
    if client.address.casefold() != address.casefold():
        raise BedNotConnectedError("okin_legacy_receiver")
    if not client.is_connected or not is_current():
        raise BedNotConnectedError()
    backend = native_bluez_backend(client)
    if backend is None or (bus := backend._bus) is None:
        raise BedNotConnectedError("okin_legacy_bluez")
    table = client.services

    def service_for(uuid: str) -> BleakGATTService | None:
        matches = [service for service in table if service.uuid.casefold() == uuid]
        if len(matches) > 1:
            raise BedNotConnectedError("okin_legacy_roles")
        return matches[0] if matches else None

    def role(
        service: BleakGATTService, uuid: str, *, optional: bool = False,
    ) -> BleakGATTCharacteristic | None:
        matches = [char for char in service.characteristics if char.uuid.casefold() == uuid]
        if not matches and optional:
            return None
        if len(matches) != 1:
            raise BedNotConnectedError("okin_legacy_roles")
        (char,) = matches
        if (
            char.service_handle != service.handle
            or char.service_uuid.casefold() != service.uuid.casefold()
            or table.get_characteristic(char.handle) is not char
        ):
            raise BedNotConnectedError("okin_legacy_roles")
        return char

    def roles(service: BleakGATTService, tx: str, rx: str) -> _Roles:
        writer, notifier = role(service, tx), role(service, rx)
        if writer is None or notifier is None or "notify" not in notifier.properties:
            raise BedNotConnectedError("okin_legacy_roles")
        response = "write" in writer.properties
        if not response and "write-without-response" not in writer.properties:
            raise BedNotConnectedError("okin_legacy_roles")
        return _Roles(writer, notifier, response)

    control = service_for(codec.SERVICE_UUID)
    if control is None:
        raise BedNotConnectedError("okin_legacy_roles")
    main = roles(control, codec.WRITE_UUID, codec.STATUS_UUID)
    revision_one = role(control, codec.REVISION_SELECTOR_UUID, optional=True) is not None
    aux = None
    if profile.auxiliary_status and (service := service_for(app.AUX_SERVICE)) is not None:
        aux = roles(service, app.AUX_WRITE, app.AUX_NOTIFY)
    return _Link(client, address, backend, bus, table, main, aux, revision_one, is_current)


def verify_receiver(client: BleakClient, address: str, data: Mapping[str, object]) -> None:
    """Verify the exact native route and GATT table without issuing BLE traffic."""
    selection = app.confirmed_profile(data, address)
    if selection is None:
        raise BedNotConnectedError("okin_legacy_receiver")
    profile, _ = selection
    _select_link(client, address, profile, lambda: client.is_connected)


class LegacyRemoteController(ProfileExecution[app.LegacyRemoteProfile], BedController):
    """Serialize single-axis movement and its one original-link release."""

    def __init__(
        self, coordinator: AdjustableBedCoordinator, profile: app.LegacyRemoteProfile, layout: app.Layout,
    ) -> None:
        super().__init__(coordinator)
        self.profile = profile
        self._layout = layout
        self._link: _Link | None = None
        self._masks = {
            f"{axis}_{direction}": mask
            for axis in layout.axes
            for direction, mask in zip(("up", "down"), profile.directions[axis], strict=True)
        }

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.WRITE_UUID

    @property
    def supports_preset_flat(self) -> bool:
        return False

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
    def startup_verifies_control_access(self) -> bool:
        return False

    @property
    def restore_notifications_after_cancel(self) -> bool:
        return False

    @property
    def requires_connection_reset(self) -> bool:
        try:
            self._live()
        except BedNotConnectedError:
            return True
        return False

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        try:
            link = self._live()
        except BedNotConnectedError:
            return {}
        return {"revision": "R1" if link.revision_one else "R0", **link.reports}

    def _check(self, link: _Link) -> None:
        if self._link is not link or self.client is not link.client:
            raise BedNotConnectedError()
        link.check()

    def _live(self) -> _Link:
        link = self._link
        if link is None:
            raise BedNotConnectedError()
        self._check(link)
        if not link.ready:
            raise BedNotConnectedError()
        return link

    async def async_on_connect(self, session: ControllerSession) -> None:
        self.on_disconnect()
        if session.client is None:
            raise BedNotConnectedError()
        selection = app.confirmed_profile(self._coordinator.entry.data, session.address)
        if selection != (self.profile, self._layout):
            raise BedNotConnectedError("okin_legacy_receiver")
        link = self._link = _select_link(
            session.client, session.address, self.profile, session.is_current,
        )
        deadline = asyncio.get_running_loop().time() + DEVICE_INFO_READ_TIMEOUT
        try:
            async with asyncio.timeout_at(deadline):
                if link.aux is not None:
                    await self._subscribe(link, link.aux.notifier, "aux")
                    await self._write(
                        link, link.aux, app.AUX_STARTUP, asyncio.Event(),
                        deadline,
                        track=False,
                    )
                await self._subscribe(link, link.main.notifier, "led")
                self._check(link)
                link.ready = True
        except BaseException:
            if self._link is link:
                self.on_disconnect()
            raise

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    async def _subscribe(
        self, link: _Link, char: BleakGATTCharacteristic, channel: str,
    ) -> None:
        def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if sender is not char or char not in link.subscribed:
                return
            try:
                self._check(link)
            except BedNotConnectedError:
                return
            link.reports[channel] = bytes(data).hex()

        async with self._ble_lock:
            self._check(link)
            link.subscribed.append(char)
            await link.client.start_notify(char, receive)
            self._check(link)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        self._live()  # Startup owns the subscriptions and their order.

    async def stop_notify(self) -> None:
        if (link := self._link) is None:
            return
        link.ready = False
        subscribed = tuple(link.subscribed)
        link.subscribed.clear()
        try:
            async with self._ble_lock, asyncio.timeout(DEVICE_INFO_READ_TIMEOUT):
                for char in subscribed:
                    self._check(link)
                    await link.client.stop_notify(char)
        finally:
            if self._link is link:
                self.on_disconnect()

    def on_disconnect(self) -> None:
        if (link := self._link) is not None:
            link.ready = False
            link.subscribed.clear()
            self._link = None

    async def _write(
        self,
        link: _Link,
        roles: _Roles,
        frame: bytes,
        cancel: asyncio.Event,
        deadline: float,
        *,
        track: bool,
        motion_admit: Callable[[], None] | None = None,
        on_submit: Callable[[], None] | None = None,
        on_rejected: Callable[[], None] | None = None,
    ) -> None:
        caller_cancelling = capture_caller_cancellation()
        loop = asyncio.get_running_loop()
        wait_for_lane = asyncio.timeout_at(deadline)

        def admit() -> None:
            self._check(link)
            if (
                (roles is link.main and not link.ready)
                or link.services.get_characteristic(roles.writer.handle) is not roles.writer
            ):
                raise BedNotConnectedError()
            if caller_cancelling() or cancel.is_set():
                raise _MotionEnded
            if loop.time() >= deadline:
                raise GattWriteDeadlineExpired
            if motion_admit is not None:
                motion_admit()

        def lane_acquired() -> None:
            admit()
            # Only acquisition is timed here. A submitted bus call owns this lane
            # until the separate settlement watchdog has run.
            wait_for_lane.reschedule(None)

        async def dispatch(outbound: bytes) -> None:
            await write_bluez_with_admission(
                link.client, link.backend, roles.writer, outbound,
                response=roles.response, admit=admit, on_submit=on_submit,
                on_rejected=on_rejected, track_command_write=False,
                call_write=lambda message: self._settle_write(link, message),
            )

        try:
            async with wait_for_lane:
                await self._write_gatt_with_retry(
                    roles.writer.uuid, frame, response=roles.response, cancel_event=cancel,
                    expected_client=link.client, characteristic=roles.writer, before_write=lane_acquired,
                    settle_write=True, write_operation=dispatch, track_command_write=track,
                )
        except TimeoutError as error:
            if wait_for_lane.expired():
                raise GattWriteDeadlineExpired from error
            raise

    async def _settle_write(self, link: _Link, message: Message) -> Message:
        from dbus_fast import MessageType

        loop = asyncio.get_running_loop()
        expires = loop.time() + _WRITE_SETTLEMENT_S
        try:
            async with asyncio.timeout_at(expires):
                # MessageBus.call correlates the reply to this method call's serial.
                reply = await link.bus.call(message)
            if loop.time() < expires and reply is not None and (
                (reply.message_type is MessageType.METHOD_RETURN and not reply.error_name and not reply.body)
                or (
                    reply.message_type is MessageType.ERROR
                    and reply.error_name is not None
                    and reply.error_name.startswith("org.bluez.Error.")
                    and (not reply.body or isinstance(reply.body[0], str))
                )
            ):
                return reply
        except (Exception, asyncio.CancelledError) as error:
            raise self._retire_unconfirmed_link(link) from error
        raise self._retire_unconfirmed_link(link)

    def _retire_unconfirmed_link(self, link: _Link) -> BedNotConnectedError:
        # Cancelling the reply waiter does not cancel BlueZ's WriteValue.
        # The coordinator will reset the transport before the next command.
        error = BedNotConnectedError("okin_legacy_write_unconfirmed")
        link.unconfirmed = error
        link.ready = False
        if (context := current_command_context()) is not None:
            context.hold_cleanup_error = error
        return error

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(self._masks)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self._masks:
            raise invalid("okin_legacy_direction")
        if type(duration_ms) is not int or not 1 <= duration_ms <= HOLD_CEILING_MS:
            raise invalid("okin_legacy_duration", limit=HOLD_CEILING_MS)

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        link = self._live()
        cancel = self._coordinator.cancel_command
        context = current_command_context()
        if context is not None and context.cancel_event is not cancel:
            context = None
        loop = asyncio.get_running_loop()
        due = loop.time()
        end = due + self.leased_hold_ms(duration_ms) / 1000
        submissions = 0
        last_submit = due
        frame = link.encode(self._masks[control])

        def motion_admit() -> None:
            if context is not None and (
                (context.hold_deadline is not None and loop.time() >= context.hold_deadline)
                or (context.caller_is_cancelling is not None and context.caller_is_cancelling())
            ):
                raise _MotionEnded

        def submitted() -> None:
            nonlocal last_submit, submissions
            last_submit = loop.time()
            submissions += 1

        def rejected() -> None:
            nonlocal submissions
            submissions -= 1

        async def release() -> None:
            if not submissions:
                return
            # Only a completed neutral burst resolves admitted motion. The
            # receiver's controller can disappear while this intent settles.
            self._coordinator.okin_legacy_stop_unconfirmed = True
            if link.unconfirmed is None:
                await self._release(link, refreshed=submissions > 1)
                self._coordinator.okin_legacy_stop_unconfirmed = False

        async with self.releasing(release):
            while due < end:
                if cancel.is_set():
                    note_frame_skipped()
                    return
                deadline = min(end, due + _REFRESH)
                try:
                    await self._write(
                        link, link.main, frame, cancel, deadline, track=True,
                        motion_admit=motion_admit, on_submit=submitted, on_rejected=rejected,
                    )
                except (_MotionEnded, GattWriteDeadlineExpired):
                    note_frame_skipped()
                    return
                except ConnectionError:
                    note_frame_skipped()
                    raise
                if loop.time() >= deadline:
                    # A late reply permits cleanup, not another movement tick.
                    return
                # The app spaces submissions. Settlement uses part of that interval.
                due = last_submit + _REFRESH
                try:
                    async with asyncio.timeout_at(min(due, end)):
                        await cancel.wait()
                except TimeoutError:
                    continue
                return

    async def _release(self, link: _Link, *, refreshed: bool) -> None:
        count = app.RELEASE_AFTER_REFRESH if refreshed else app.RELEASE_BEFORE_REFRESH
        context = current_command_context()
        cancel = asyncio.Event()
        loop = asyncio.get_running_loop()
        end = loop.time() + count * _REFRESH
        neutral = link.encode(0)
        try:
            for index in range(count):
                due = loop.time() + _REFRESH
                await self._write(link, link.main, neutral, cancel, min(end, due), track=False)
                if index + 1 < count:
                    await asyncio.sleep(max(0, due - loop.time()))
        except Exception as error:
            if context is not None:
                context.hold_cleanup_error = error
            raise
        if context is not None:
            context.cleanup_stop_sent = True

    async def stop_all(self) -> None:
        """The coordinator fences movement and reports its neutral release outcome."""

    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all

    async def move_head_up(self) -> None:
        await self.hold_control("head_up", app.REFRESH_MS)

    async def move_head_down(self) -> None:
        await self.hold_control("head_down", app.REFRESH_MS)

    async def move_back_up(self) -> None:
        await self.hold_control("back_up", app.REFRESH_MS)

    async def move_back_down(self) -> None:
        await self.hold_control("back_down", app.REFRESH_MS)

    async def move_legs_up(self) -> None:
        await self.hold_control("legs_up", app.REFRESH_MS)

    async def move_legs_down(self) -> None:
        await self.hold_control("legs_down", app.REFRESH_MS)

    async def move_feet_up(self) -> None:
        await self.hold_control("feet_up", app.REFRESH_MS)

    async def move_feet_down(self) -> None:
        await self.hold_control("feet_down", app.REFRESH_MS)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(_motor_spec(axis) for axis in self._layout.axes)

    async def write_command(
        self, command: bytes, repeat_count: int = 1, repeat_delay_ms: int = app.REFRESH_MS,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        raise invalid("okin_legacy_direction")

    async def preset_flat(self) -> None:
        raise self.not_supported("Flat")

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("Memory")

    program_memory = preset_memory


def _motor_spec(axis: str) -> MotorControlSpec:
    up, down = f"{axis}_up", f"{axis}_down"

    async def move(controller: BedController, rising: bool, duration_ms: int = app.REFRESH_MS) -> None:
        await require_controller(controller, LegacyRemoteController).hold_control(
            up if rising else down, duration_ms,
        )

    return MotorControlSpec(
        axis, axis, lambda ctrl: move(ctrl, True), lambda ctrl: move(ctrl, False),
        lambda ctrl: ctrl.stop_all(),
        hold=ControllerMotorHoldSpec(
            up, down, press_hold_ms=app.REFRESH_MS, press_is_native=True, stop_scope="side",
        ),
        timed_move_fn=move,
    )


async def build_controller(ctx: BuildContext) -> LegacyRemoteController:
    """Require an explicit app, layout and exact owner-confirmed receiver."""
    selection = app.confirmed_profile(ctx.data, ctx.coordinator.address)
    if (
        selection is None
        or ctx.data.get(CONF_BED_TYPE) != ctx.bed_type
        or ctx.data.get(CONF_PROTOCOL_VARIANT) != ctx.variant
    ):
        raise BedNotConnectedError("okin_legacy_receiver")
    return LegacyRemoteController(ctx.coordinator, *selection)
