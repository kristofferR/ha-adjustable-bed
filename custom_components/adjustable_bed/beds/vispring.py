"""Direct BLE control for the explicitly selected Vispring Remote app."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from bleak.exc import BleakError

from ..codec import okin_nframe
from ..command_scheduler import (
    capture_caller_cancellation,
    command_frames_counted,
    current_command_context,
    note_frame_skipped,
)
from ..errors import BedNotConnectedError, invalid
from ..execution import HOLD_CEILING_MS, STREAM_HOLD, ExecutionCapabilities
from ..profiles import vispring as app
from .base import BedController, require_controller
from .bluez_write import native_bluez_backend, write_bluez_with_admission
from .catalog_buttons import catalog_button
from .entity_specs import ControllerButtonSpec, ControllerMotorHoldSpec, MotorControlSpec
from .proxy_write import response_uncertain

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.service import BleakGATTService

    from .lifecycle import ControllerSession

_INTERVAL = app.REFRESH_MS / 1000
_GATT_TIMEOUT = 1.0
_STARTUP_TIMEOUT = 4.0


@dataclass(frozen=True, slots=True)
class _Writer:
    char: BleakGATTCharacteristic
    response: bool


@dataclass(frozen=True, slots=True)
class _Roles:
    key: _Writer
    led: BleakGATTCharacteristic
    encode: Callable[[int], bytes]
    plain: bool
    dis: tuple[BleakGATTCharacteristic, ...]
    css: tuple[_Writer, BleakGATTCharacteristic] | None


def _mismatch() -> BedNotConnectedError:
    return BedNotConnectedError("vispring_receiver_mismatch")


def _characteristic(
    service: BleakGATTService, uuid: str, *, optional: bool = False,
) -> BleakGATTCharacteristic | None:
    matches = [char for char in service.characteristics if char.uuid.lower() == uuid]
    if len(matches) == 1:
        return matches[0]
    if matches or not optional:
        raise _mismatch()
    return None


def _writer(service: BleakGATTService, uuid: str) -> _Writer:
    char = _characteristic(service, uuid)
    assert char is not None
    modes = {"write", "write-without-response"}.intersection(char.properties)
    if len(modes) != 1:
        raise _mismatch()
    return _Writer(char, "write" in modes)


def _notifier(service: BleakGATTService, uuid: str) -> BleakGATTCharacteristic:
    char = _characteristic(service, uuid)
    assert char is not None
    if (
        {"notify", "indicate"}.intersection(char.properties) != {"notify"}
        or sum(desc.uuid.lower() == app.CCCD for desc in char.descriptors) != 1
    ):
        raise _mismatch()
    return char


def select_roles(client: BleakClient, address: str) -> _Roles:
    """Qualify the selected peer without probing it with any command."""
    if not client.is_connected or client.address.casefold() != address.casefold():
        raise _mismatch()
    services: dict[str, BleakGATTService] = {}
    for service in client.services:
        uuid = service.uuid.lower()
        if uuid in (app.SERVICE, app.CSS_SERVICE, app.DIS_SERVICE):
            if uuid in services:
                raise _mismatch()
            services[uuid] = service
    control = services.get(app.SERVICE)
    information = services.get(app.DIS_SERVICE)
    if control is None or information is None:
        raise _mismatch()
    key = _writer(control, app.KEY_WRITE)
    led = _notifier(control, app.LED_NOTIFY)
    selector = _characteristic(control, app.PLAIN_SELECTOR, optional=True)
    dis = tuple(
        char for uuid in app.DIS_ORDER
        if (char := _characteristic(information, uuid, optional=True)) is not None
    )
    if not dis or any("read" not in char.properties for char in dis):
        raise _mismatch()
    css = None
    handles = [key.char.handle, led.handle, *(char.handle for char in dis)]
    if selector is not None:
        handles.append(selector.handle)
    if (service := services.get(app.CSS_SERVICE)) is not None:
        css = (_writer(service, app.CSS_WRITE), _notifier(service, app.CSS_NOTIFY))
        handles.extend((css[0].char.handle, css[1].handle))
    if len(handles) != len(set(handles)):
        raise _mismatch()
    plain = selector is not None
    return _Roles(key, led, okin_nframe.frame if plain else okin_nframe.gateway_frame, plain, dis, css)


@dataclass(slots=True)
class _Link:
    client: BleakClient
    roles: _Roles
    is_current: Callable[[], bool]
    subscribed: dict[int, object] = field(default_factory=dict)
    ready: bool = False
    release_pending: bool = False
    # Key writes nobody answered in time. A backend that does not correlate replies
    # may hand their late answers to the writes after them, in order.
    unanswered: int = 0
    led_mask: int = 0
    status_octet: int | None = None
    css_range: int | None = None


class _PressEnded(Exception):
    """A queued movement reached submission after its admission expired."""


class VispringController(BedController):
    """Use the app's ordinary startup and bounded key presses on one BLE link."""

    @property
    def control_characteristic_uuid(self) -> str:
        return app.KEY_WRITE

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def execution(self) -> ExecutionCapabilities:
        return STREAM_HOLD

    _link: _Link | None = None

    def _require_current(self, link: _Link) -> None:
        if (
            self._link is not link or self.client is not link.client
            or not link.client.is_connected or not link.is_current()
        ):
            raise BedNotConnectedError()

    def _live(self) -> _Link:
        link = self._link
        if link is None or not link.ready or link.roles.led.handle not in link.subscribed:
            raise BedNotConnectedError()
        self._require_current(link)
        return link

    async def _subscribe(self, link: _Link, char: BleakGATTCharacteristic) -> None:
        token = object()

        def receive(sender: BleakGATTCharacteristic, packet: bytearray) -> None:
            if (
                link.subscribed.get(char.handle) is not token
                or sender.handle != char.handle or sender.uuid.lower() != char.uuid.lower()
            ):
                return
            try:
                self._require_current(link)
            except BedNotConnectedError:
                return
            data = bytes(packet)
            self.forward_raw_notification(char.uuid, data)
            if char is link.roles.led:
                update = okin_nframe.parse_vispring_led(data, plain=link.roles.plain, previous=link.led_mask)
                if update is not None:
                    link.led_mask, status = update
                    if status is not None:
                        link.status_octet = status
            elif (value := okin_nframe.parse_vispring_range(data)) is not None:
                link.css_range = value

        async with self._ble_lock:
            self._require_current(link)
            if char.handle in link.subscribed:
                return
            link.subscribed[char.handle] = token
            try:
                async with asyncio.timeout(_GATT_TIMEOUT):
                    await link.client.start_notify(char, receive)
                self._require_current(link)
            except BaseException:
                link.subscribed.pop(char.handle, None)
                raise

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._link
        if link is None:
            raise BedNotConnectedError()
        if link.roles.css is not None:
            await self._subscribe(link, link.roles.css[1])
        await self._subscribe(link, link.roles.led)

    async def stop_notify(self) -> None:
        link = self._link
        if link is None or not link.client.is_connected:
            return
        chars = [link.roles.led]
        if link.roles.css is not None:
            chars.append(link.roles.css[1])
        async with self._ble_lock:
            self._require_current(link)
            for char in chars:
                if link.subscribed.pop(char.handle, None) is not None:
                    async with asyncio.timeout(_GATT_TIMEOUT):
                        await link.client.stop_notify(char)

    def on_disconnect(self) -> None:
        self._link = None

    async def async_on_connect(self, session: ControllerSession) -> None:
        client = session.client
        if client is None or session.address.casefold() != self._coordinator.address.casefold():
            raise _mismatch()
        link = _Link(client, select_roles(client, session.address), session.is_current)
        self._link = link
        info: dict[str, str] = {}
        async with asyncio.timeout(_STARTUP_TIMEOUT):
            if link.roles.css is not None:
                writer, notify = link.roles.css
                await self._subscribe(link, notify)
                await self._send(link, writer, app.CSS_REQUEST, asyncio.Event(), counted=False)
            await session.async_start_notify()
            async with self._ble_lock:
                for char in (link.roles.dis[0], *link.roles.dis):
                    self._require_current(link)
                    value = await client.read_gatt_char(char)
                    if char.uuid.lower() in app.DIS_ORDER[1:3]:
                        info[char.uuid.lower()] = bytes(value).decode(errors="replace").strip("\x00")
        self._require_current(link)
        session.store_device_info(info.get(app.DIS_ORDER[1]), info.get(app.DIS_ORDER[2]))
        link.ready = True

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        link = self._link
        if link is None or not link.ready:
            return {}
        return {
            "frame_format": "plain" if link.roles.plain else "gateway",
            "led_mask": link.led_mask,
            "status_octet": link.status_octet,
            "css_range": link.css_range,
        }

    async def _send(
        self, link: _Link, writer: _Writer, frame: bytes, cancel: asyncio.Event, *,
        counted: bool, deadline: float | None = None,
    ) -> float | None:
        self._require_current(link)
        loop = asyncio.get_running_loop()
        context = current_command_context()
        caller_cancelling = capture_caller_cancellation()
        submitted_at = None

        def admit() -> None:
            self._require_current(link)
            if writer is link.roles.key and link.unanswered and frame != link.roles.encode(0):
                raise BedNotConnectedError("bed_stop_unconfirmed")
            if deadline is not None and (
                cancel.is_set() or caller_cancelling() or loop.time() >= deadline
                or (context is not None and (
                    (context.hold_deadline is not None and loop.time() >= context.hold_deadline)
                    or (context.caller_is_cancelling is not None and context.caller_is_cancelling())
                ))
            ):
                note_frame_skipped()
                raise _PressEnded

        def submitted() -> None:
            nonlocal submitted_at
            submitted_at = loop.time()
            if deadline is not None:
                link.release_pending = True
                if context is not None:
                    context.hold_owns_release = True

        def submit() -> None:
            admit()
            submitted()

        backend = native_bluez_backend(link.client)

        async def guarded_write(payload: bytes) -> None:
            assert backend is not None
            await write_bluez_with_admission(
                link.client, backend, writer.char, payload, response=writer.response,
                admit=admit, on_submit=submitted, track_command_write=counted,
            )

        async def end_lease_wait(window: asyncio.Timeout) -> None:
            # The scheduler signals this event at the current lease deadline,
            # including renewals made while the write is queued for the lock.
            await cancel.wait()
            if not window.expired():
                window.reschedule(loop.time())

        backend_timed_out = False
        try:
            async with asyncio.timeout_at(deadline) as window:
                lease_waiter = (
                    asyncio.create_task(end_lease_wait(window))
                    if deadline is not None and context is not None
                    and context.lease is not None and context.cancel_event is cancel else None
                )
                try:
                    await self._write_gatt_with_retry(
                        writer.char.uuid, frame, characteristic=writer.char, expected_client=link.client,
                        response=writer.response, cancel_event=cancel, track_command_write=counted,
                        on_submit=submit if backend is None else None,
                        write_operation=guarded_write if backend is not None else None,
                        settle_write=True, write_timeout=_GATT_TIMEOUT,
                    )
                except (BleakError, TimeoutError) as error:
                    # A settled write can fail after the press deadline cancelled
                    # its caller. Preserve that failure through the outer timer.
                    backend_timed_out = isinstance(error, TimeoutError)
                    if (
                        submitted_at is not None and writer is link.roles.key and writer.response
                        and backend is None and response_uncertain(error, link.client, writer.char)
                    ):
                        link.unanswered += 1
                    raise
                finally:
                    if lease_waiter is not None:
                        lease_waiter.cancel()
        except TimeoutError:
            if backend_timed_out:
                raise
            if submitted_at is None:
                note_frame_skipped()
        return submitted_at

    @staticmethod
    async def _wait(cancel: asyncio.Event, until: float) -> None:
        try:
            async with asyncio.timeout_at(until):
                await cancel.wait()
        except TimeoutError:
            pass

    async def _release(self, link: _Link, *, idle_stop: bool = False) -> None:
        if not (link.release_pending or idle_stop):
            return
        fresh = asyncio.Event()
        zero = link.roles.encode(0)
        loop = asyncio.get_running_loop()
        last_error: BleakError | ConnectionError | TimeoutError | None = None
        sent = False
        # The answers to older keys come first and confirm nothing about these.
        owed, answers = link.unanswered, 0
        # A hold sends its immediate release and ten zero ticks. An explicit
        # idle STOP stops at the first confirmed write, using the same retry cap.
        for tick in range(app.RELEASE_TICKS + 1):
            started = loop.time()
            try:
                submitted = await self._send(link, link.roles.key, zero, fresh, counted=idle_stop)
            except (BleakError, TimeoutError) as error:
                if idle_stop and tick == 0 and not isinstance(error, TimeoutError):
                    raise
                last_error = error
            except ConnectionError as error:
                if idle_stop and tick == 0:
                    raise
                last_error = error
                break
            else:
                if submitted is not None:
                    answers += 1
                    sent = answers > owed
                    if idle_stop and sent:
                        return
                    started = submitted
            if 0 < tick < app.RELEASE_TICKS:
                await self._wait(fresh, started + _INTERVAL)
        context = current_command_context()
        if not sent:
            error = BedNotConnectedError("bed_stop_unconfirmed")
            if context is not None and context.hold_owns_release:
                context.hold_cleanup_error = error
            raise error from last_error
        link.release_pending = False
        if context is not None:
            context.cleanup_stop_sent = True

    @property
    def requires_connection_reset(self) -> bool:
        # A new link has no old answers to mistake for the next key's.
        return self._link is not None and self._link.unanswered > 0

    async def _press(self, word: int, duration_ms: int, cancel: asyncio.Event) -> None:
        link = self._live()
        if link.release_pending:
            raise invalid("vispring_release_pending")
        loop = asyncio.get_running_loop()
        end = loop.time() + duration_ms / 1000
        refreshes = (duration_ms + app.REFRESH_MS - 1) // app.REFRESH_MS
        async with self.releasing(lambda: self._release(link)):
            try:
                frame = link.roles.encode(word)
                for _ in range(refreshes):
                    if cancel.is_set() or loop.time() >= end:
                        note_frame_skipped()
                        return
                    submitted = await self._send(
                        link, link.roles.key, frame, cancel, counted=True, deadline=end,
                    )
                    if submitted is None:
                        return
                    await self._wait(cancel, min(end, submitted + _INTERVAL))
            except _PressEnded:
                return

    async def write_command(
        self, command: bytes, repeat_count: int = 1, repeat_delay_ms: int = app.REFRESH_MS,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        link = self._live()
        if command == link.roles.encode(0):
            await self.stop_all()
            return
        duration = repeat_count * app.REFRESH_MS
        for control, word in app.MOVEMENT.items():
            if command == link.roles.encode(word):
                self.validate_hold_control(control, duration)
                await self._press(word, duration, cancel_event or self._coordinator.cancel_command)
                return
        raise self.not_supported("this Bluetooth command")

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(app.MOVEMENT)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if (
            control not in app.MOVEMENT or type(duration_ms) is not int
            or not 1 <= duration_ms <= HOLD_CEILING_MS
        ):
            raise self.not_supported("this held movement")

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        await self._press(
            app.MOVEMENT[control], self.leased_hold_ms(duration_ms), self._coordinator.cancel_command,
        )

    async def _tap(self, control: str) -> None:
        count, _ = self.motor_pulse_settings()
        await self.hold_control(control, min(HOLD_CEILING_MS, count * app.REFRESH_MS))

    async def move_back_up(self) -> None:
        await self._tap("back_up")

    async def move_back_down(self) -> None:
        await self._tap("back_down")

    async def move_legs_up(self) -> None:
        await self._tap("legs_up")

    async def move_legs_down(self) -> None:
        await self._tap("legs_down")

    move_head_up = move_back_up
    move_head_down = move_back_down
    move_feet_up = move_legs_up
    move_feet_down = move_legs_down

    async def stop_all(self) -> None:
        link = self._live()
        context = current_command_context()
        if link.release_pending:
            await self._release(link)
        elif context is None or not any(owner.cleanup_stop_sent for owner in context.preempted_contexts):
            with command_frames_counted():
                await self._release(link, idle_stop=True)

    move_head_stop = move_back_stop = move_feet_stop = move_legs_stop = stop_all

    async def preset_flat(self) -> None:
        raise self.not_supported("Flat")

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("Memory positions")

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported("Memory programming")

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        def spec(motor: str) -> MotorControlSpec:
            up, down = f"{motor}_up", f"{motor}_down"
            return MotorControlSpec(
                motor, "combined_movement" if motor == "combined" else motor,
                lambda ctrl: require_controller(ctrl, VispringController)._tap(up),
                lambda ctrl: require_controller(ctrl, VispringController)._tap(down),
                lambda ctrl: ctrl.stop_all(),
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec(up, down, stop_scope="side", press_hold_ms=None),
                timed_move_fn=lambda ctrl, raises, ms: ctrl.hold_control(up if raises else down, ms),
            )

        return tuple(spec(motor) for motor in ("back", "legs", "combined"))

    async def _accessory(self, word: int) -> None:
        await self._press(word, app.REFRESH_MS, self._coordinator.cancel_command)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return tuple(
            spec for key, (label, word) in app.ACCESSORIES.items()
            if (spec := catalog_button(
                key, label, lambda ctrl, mask=word: require_controller(ctrl, VispringController)._accessory(mask),
                combine_sides=False,
            )) is not None
        )
