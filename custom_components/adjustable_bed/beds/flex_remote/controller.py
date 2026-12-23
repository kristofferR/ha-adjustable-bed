"""Flex Remote's service-qualified BLE session and held-key release."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Final
from weakref import WeakSet

from bleak.exc import BleakError

from ...address_lock import ReentrantAddressLock, async_get_connect_lock
from ...bluetooth_transport import esphome_backend
from ...card import CARD_LIGHTING, CARD_UTILITY
from ...codec.okin_nframe import parse_flex_range, parse_flex_status
from ...command_scheduler import (
    StreamCleanupDeferred,
    StreamReleaseRequired,
    capture_caller_cancellation,
    current_command_context,
    note_frame_skipped,
)
from ...const import DEVICE_INFO_SERVICE_UUID
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, invalid
from ...execution import HOLD_CEILING_MS, ExecutionCapabilities
from ...profiles import flex_remote as app
from ...state_keys import UNDER_BED_LIGHTS_ON
from ..base import BedController, require_controller
from ..bluez_write import native_bluez_backend, write_bluez_with_admission
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
)
from .transport import PROXY_WRITE_TIMEOUT, write_proxy_response, write_rejected

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.service import BleakGATTService

    from ...command_scheduler import StreamMember
    from ..lifecycle import ControllerSession

_INTERVAL = app.REFRESH_MS / 1000
_IO_TIMEOUT = 1.0
# Keep a movement fence across controller rebuilds after a physical reconnect.
_NEEDS_ACKNOWLEDGED_ZERO: WeakSet[ReentrantAddressLock] = WeakSet()


@dataclass(frozen=True, slots=True)
class _Writer:
    characteristic: BleakGATTCharacteristic
    response: bool


@dataclass(slots=True)
class _Link:
    client: BleakClient
    is_current: Callable[[], bool]
    writer: _Writer
    feedback: BleakGATTCharacteristic
    k1: bool
    css: tuple[_Writer, BleakGATTCharacteristic] | None
    subscriptions: dict[int, object] = field(default_factory=dict)
    information: dict[str, str] = field(default_factory=dict)
    mask: int | None = None
    known_indicators: int = 0
    status: int | None = None
    range_raw: int | None = None
    pending_release: bool = False
    uncertain_key_reply: bool = False
    css_setup_failed: bool = False
    ready: bool = False


@dataclass(slots=True)
class _Stream:
    link: _Link
    next_tick: float | None = None


class _PressEnded(Exception):
    """The held key lost admission before dispatch."""


def _service(client: BleakClient, uuid: str) -> BleakGATTService | None:
    matches = [service for service in client.services if service.uuid.lower() == uuid]
    return matches[0] if len(matches) == 1 else None


def _characteristics(service: BleakGATTService, uuid: str) -> list[BleakGATTCharacteristic]:
    return [char for char in service.characteristics if char.uuid.lower() == uuid]


def _writer(
    service: BleakGATTService, uuid: str, *, allow_dual_mode: bool = False,
) -> _Writer | None:
    matches = _characteristics(service, uuid)
    if len(matches) != 1:
        return None
    char = matches[0]
    modes = {"write", "write-without-response"}.intersection(char.properties)
    if not modes or (len(modes) != 1 and not allow_dual_mode):
        return None
    return _Writer(char, "write" in modes)


def _notifier(service: BleakGATTService, uuid: str) -> BleakGATTCharacteristic | None:
    matches = _characteristics(service, uuid)
    if len(matches) != 1:
        return None
    char = matches[0]
    if (
        {"notify", "indicate"}.intersection(char.properties) != {"notify"}
        or sum(descriptor.uuid.lower() == app.CCCD for descriptor in char.descriptors) != 1
    ):
        return None
    return char


def select_key_channel(
    client: BleakClient, address: str, *, aireloom: bool = False,
) -> tuple[_Writer, BleakGATTCharacteristic, bool]:
    """Qualify the selected physical peer and exact key service for setup and runtime."""
    error_key = "aireloom_key_channel" if aireloom else "flex_remote_key_channel"
    if not client.is_connected or client.address.casefold() != address.casefold():
        raise BedNotConnectedError(error_key)
    service = _service(client, app.KEY_SERVICE)
    if service is None:
        raise BedNotConnectedError(error_key)
    writer = _writer(service, app.KEY_WRITE, allow_dual_mode=aireloom)
    feedback = _notifier(service, app.KEY_NOTIFY)
    markers = _characteristics(service, app.K1_MARKER)
    if (
        writer is None or feedback is None or len(markers) > 1
        or writer.characteristic.handle == feedback.handle
    ):
        raise BedNotConnectedError(error_key)
    return writer, feedback, bool(markers)


class FlexRemoteController(BedController):
    """Run only the selected receiver's ordinary key and information routes."""

    _link: _Link | None = None
    _stream: _Stream | None = None
    _aireloom = False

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
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    def _is_current(self, link: _Link) -> bool:
        return (
            self._link is link and self.client is link.client
            and link.client.is_connected and link.is_current()
        )

    def _check_link(self, link: _Link) -> None:
        if not self._is_current(link):
            raise BedNotConnectedError()

    def _ready_link(self) -> _Link:
        link = self._link
        if link is None or not link.ready or link.feedback.handle not in link.subscriptions:
            raise BedNotConnectedError()
        self._check_link(link)
        return link

    async def async_validate_linked_readiness(self) -> None:
        self._ready_link()

    async def async_on_connect(self, session: ControllerSession) -> None:
        self.on_disconnect()
        client = session.client
        address = self._coordinator.address.upper()
        if (
            client is None or self.client is not client or not session.is_current()
            or session.address.upper() != address
        ):
            raise BedNotConnectedError()
        writer, feedback, k1 = select_key_channel(client, address, aireloom=self._aireloom)
        address_lock = async_get_connect_lock(self._coordinator.hass, address)
        if address_lock.proxy_disconnect_pending:
            raise BedNotConnectedError("bed_stop_unconfirmed")
        css = None
        if css_service := _service(client, app.CSS_SERVICE):
            css_writer = _writer(css_service, app.CSS_WRITE, allow_dual_mode=self._aireloom)
            css_feedback = _notifier(css_service, app.CSS_NOTIFY)
            if css_writer is not None and css_feedback is not None and len({
                writer.characteristic.handle, feedback.handle,
                css_writer.characteristic.handle, css_feedback.handle,
            }) == 4:
                css = (css_writer, css_feedback)

        link = _Link(client, session.is_current, writer, feedback, k1, css)
        self._link = link
        await self.start_notify()
        await self._read_information(link)
        if address_lock in _NEEDS_ACKNOWLEDGED_ZERO:
            # The original, quarantined link must be physically closed before
            # the coordinator starts this session. Prove neutral on this peer.
            if address_lock.proxy_disconnect_pending or not writer.response:
                raise BedNotConnectedError("bed_stop_unconfirmed")
            try:
                await self._write(
                    link, writer, app.key_frame(0, k1=k1), asyncio.Event(), track=False,
                )
            except (BleakError, TimeoutError) as err:
                raise BedNotConnectedError("bed_stop_unconfirmed") from err
            _NEEDS_ACKNOWLEDGED_ZERO.discard(address_lock)
        session.store_device_info(link.information.get("manufacturer"), link.information.get("model"))
        link.ready = True

    async def _read_information(self, link: _Link) -> None:
        service = _service(link.client, DEVICE_INFO_SERVICE_UUID)
        if service is None:
            return
        reads = []
        for uuid, role in app.INFO_ROLES.items():
            matches = _characteristics(service, uuid)
            if len(matches) == 1 and "read" in matches[0].properties:
                reads.append((matches[0], role))
        if not reads:
            return

        async with self._ble_lock:
            # The initial read peeks at the first DIS entry before normal iteration.
            for char, role in (reads[0], *reads):
                self._check_link(link)
                try:
                    async with asyncio.timeout(_IO_TIMEOUT):
                        value = await link.client.read_gatt_char(char)
                except (BleakError, TimeoutError):
                    continue
                self._check_link(link)
                if role != "serial":
                    link.information[role] = bytes(value).decode(errors="replace").strip("\x00")
            self._check_link(link)

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._link
        if link is None:
            raise BedNotConnectedError()
        self._check_link(link)
        if link.css_setup_failed:
            raise BedNotConnectedError(
                "aireloom_key_channel" if self._aireloom else "flex_remote_key_channel"
            )
        if link.css is not None:
            writer, feedback = link.css
            if feedback.handle not in link.subscriptions:
                try:
                    await self._subscribe(link, feedback, css=True)
                    await self._write_range_request(link, writer)
                except BaseException:
                    link.css_setup_failed = True
                    raise
        await self._subscribe(link, link.feedback)

    async def _write_range_request(self, link: _Link, writer: _Writer) -> None:
        try:
            await self._write(link, writer, app.CSS_RANGE_REQUEST, asyncio.Event(), track=False)
        except BleakError as err:
            self._check_link(link)
            if not write_rejected(err, writer.characteristic, esphome_backend(link.client)):
                raise

    async def _subscribe(
        self, link: _Link, char: BleakGATTCharacteristic, *, css: bool = False
    ) -> None:
        token = object()

        def receive(sender: BleakGATTCharacteristic, payload: bytearray) -> None:
            if (
                not self._is_current(link) or link.subscriptions.get(char.handle) is not token
                or sender.handle != char.handle or sender.uuid.lower() != char.uuid.lower()
            ):
                return
            data = bytes(payload)
            self.forward_raw_notification(char.uuid, data)
            if css:
                if (value := parse_flex_range(data)) is not None:
                    link.range_raw = value
            elif (update := parse_flex_status(data, link.mask or 0, k1=link.k1)) is not None:
                link.mask = update.mask
                link.known_indicators |= update.determined
                if update.status is not None:
                    link.status = update.status
                self._publish_indicators(link, affected=update.determined | update.toggled)

        async with self._ble_lock:
            self._check_link(link)
            if char.handle in link.subscriptions:
                return
            link.subscriptions[char.handle] = token
            try:
                async with asyncio.timeout(_IO_TIMEOUT):
                    await link.client.start_notify(char, receive)
                self._check_link(link)
            except BaseException:
                link.subscriptions.pop(char.handle, None)
                raise

    async def stop_notify(self) -> None:
        link = self._link
        if link is None or not self._is_current(link):
            return
        async with self._ble_lock:
            channels = (link.feedback,) if link.css is None else (link.feedback, link.css[1])
            for char in channels:
                self._check_link(link)
                if link.subscriptions.pop(char.handle, None) is not None:
                    async with asyncio.timeout(_IO_TIMEOUT):
                        await link.client.stop_notify(char)
            link.mask = link.status = link.range_raw = None
            link.known_indicators = 0
            self._publish_indicators(None)

    def on_disconnect(self) -> None:
        link, self._link = self._link, None
        if link is not None and link.mask is not None:
            self._publish_indicators(None)

    def _publish_indicators(self, link: _Link | None, *, affected: int = 0) -> None:
        """Expose the indicators an app profile uses as entity state."""

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        link = self._link
        if link is None or not self._is_current(link):
            return {}
        diagnostics: dict[str, object] = {"wire_mode": "K1" if link.k1 else "K0"}
        if link.mask is not None:
            indicators = {
                role: bool(link.mask & bit) for role, bit in app.INDICATORS.items()
                if not self._aireloom or link.known_indicators & bit
            }
            if self._aireloom and "lock" in indicators:
                indicators["movement_group"] = indicators.pop("lock")
            if indicators:
                diagnostics["app_indicators"] = indicators
        if link.status is not None:
            diagnostics["key_status_raw"] = link.status
        if link.range_raw is not None:
            diagnostics["css_range_raw"] = link.range_raw
        if link.information:
            diagnostics["device_information"] = dict(link.information)
        return diagnostics

    async def _write(
        self, link: _Link, writer: _Writer, frame: bytes, cancel: asyncio.Event, *,
        track: bool, press_deadline: float | None = None,
        on_submit: Callable[[], None] | None = None,
        validate_press: Callable[[], None] | None = None,
    ) -> None:
        self._check_link(link)
        # An unanswered write bars new keys, never a release or Stop.
        release = writer is link.writer and frame == app.key_frame(0, k1=link.k1)
        if link.uncertain_key_reply and not release:
            raise BedNotConnectedError("bed_stop_unconfirmed")
        context = current_command_context()
        caller_is_cancelling = capture_caller_cancellation()
        loop = asyncio.get_running_loop()

        def admit() -> None:
            self._check_link(link)
            if press_deadline is not None and (
                cancel.is_set() or caller_is_cancelling() or loop.time() >= press_deadline
                or (context is not None and context.hold_deadline is not None
                    and loop.time() >= context.hold_deadline)
            ):
                note_frame_skipped()
                raise _PressEnded
            if validate_press is not None:
                validate_press()

        def submit() -> None:
            admit()
            if on_submit is not None:
                on_submit()

        backend = native_bluez_backend(link.client)

        async def write_native(payload: bytes) -> None:
            assert backend is not None
            await write_bluez_with_admission(
                link.client, backend, writer.characteristic, payload, response=writer.response,
                admit=admit, on_submit=on_submit, track_command_write=track,
            )

        proxy = esphome_backend(link.client) if writer.response else None
        caller = asyncio.current_task()
        address_lock = async_get_connect_lock(self._coordinator.hass, self._coordinator.address)

        def ambiguous() -> None:
            if writer is link.writer:
                link.uncertain_key_reply = True
                _NEEDS_ACKNOWLEDGED_ZERO.add(address_lock)

        async def write_proxy(payload: bytes) -> None:
            assert proxy is not None
            await write_proxy_response(
                link.client, proxy, writer.characteristic, payload,
                lock=address_lock, caller=caller, submit=submit,
                check_link=lambda: self._check_link(link), ambiguous=ambiguous, release=release,
            )

        write_operation = write_native if backend is not None else write_proxy if proxy is not None else None
        try:
            await self._write_gatt_with_retry(
                writer.characteristic.uuid, frame, cancel_event=cancel,
                characteristic=writer.characteristic, expected_client=link.client, response=writer.response,
                on_submit=submit if write_operation is None else None, write_operation=write_operation,
                settle_write=True, write_timeout=PROXY_WRITE_TIMEOUT if proxy is not None else _IO_TIMEOUT,
                track_command_write=track,
            )
            self._check_link(link)
        except (BleakError, TimeoutError, BedNotConnectedError) as err:
            if link.uncertain_key_reply:
                raise BedNotConnectedError("bed_stop_unconfirmed") from err
            raise

    @staticmethod
    async def _wait(cancel: asyncio.Event, until: float) -> None:
        try:
            async with asyncio.timeout_at(until):
                await cancel.wait()
        except TimeoutError:
            pass

    async def _release(self, link: _Link, next_tick: float | None = None) -> None:
        if not link.pending_release:
            return
        context = current_command_context()
        loop = asyncio.get_running_loop()
        fresh = asyncio.Event()
        zero = app.key_frame(0, k1=link.k1)
        # Release immediately, then finish the timer's zero tail. If the first
        # refresh never dispatched, the timer still had its original count of ten.
        tail = app.RELEASE_TICKS if next_tick is not None else app.RELEASE_TICKS + 1
        first_tick = next_tick
        end = loop.time() + (tail + 1) * _INTERVAL + PROXY_WRITE_TIMEOUT
        failure: BleakError | ConnectionError | TimeoutError | None = None
        unanswered: BleakError | ConnectionError | TimeoutError | None = None
        sent = False
        for tick in range(tail + 1):
            if tick and next_tick is not None:
                await self._wait(fresh, next_tick)
            next_tick = loop.time() + _INTERVAL
            try:
                await self._write(link, link.writer, zero, fresh, track=False)
            except (BleakError, ConnectionError, TimeoutError) as err:
                failure = err
                if isinstance(err, ConnectionError) or (
                    isinstance(err, TimeoutError) and link.writer.response
                    and native_bluez_backend(link.client) is None
                ):
                    # The rest still goes out, but the next answer may be this frame's.
                    unanswered = unanswered or err
                    if not self._is_current(link) or loop.time() >= end:
                        break
            else:
                if unanswered is not None:
                    continue
                sent = True
                link.pending_release = False
                if context is not None:
                    context.cleanup_stop_sent = True
            if tick == 0:
                # The first idle timer tick follows the previous refresh's clock.
                next_tick = first_tick

        if sent and unanswered is not None:
            raise unanswered
        if not sent:
            error = BedNotConnectedError("bed_stop_unconfirmed")
            if context is not None and context.hold_owns_release:
                context.hold_cleanup_error = error
            raise error from failure

    def _begin_press(self) -> _Link:
        link = self._ready_link()
        if link.uncertain_key_reply:
            raise BedNotConnectedError("bed_stop_unconfirmed")
        if link.pending_release:
            raise invalid("okin_gateway_release_pending")
        return link

    @property
    def stream_tick_s(self) -> float:
        # The app writes on the touch event, then schedules its first timer
        # tick immediately. Subsequent refreshes take the normal interval.
        return 0 if self._stream is not None and self._stream.next_tick is None else _INTERVAL

    async def _write_stream_mask(
        self, stream: _Stream, members: tuple[StreamMember, ...], *, refresh: bool,
    ) -> bool:
        link = stream.link
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        mask = 0
        dispatched = False
        for member in members:
            mask |= app.MOVEMENT[f"{member.motor}_{member.action}"]

        def validate() -> None:
            if any(member.outcome is not None or member.deadline <= loop.time() for member in members):
                note_frame_skipped()
                raise _PressEnded

        def submitted() -> None:
            nonlocal dispatched
            dispatched = True
            if refresh and link.pending_release:
                stream.next_tick = loop.time() + _INTERVAL
            link.pending_release = True

        try:
            await self._write(
                link, link.writer, app.key_frame(mask, k1=link.k1), cancel, track=True,
                press_deadline=min(member.deadline for member in members),
                on_submit=submitted, validate_press=validate,
            )
        except _PressEnded:
            return False
        # The GATT writer can also skip a write if cancellation wins the lane.
        return dispatched

    async def write_stream_tick(self, members: tuple[StreamMember, ...]) -> None:
        if self._stream is None:
            self._stream = _Stream(self._begin_press())
        await self._write_stream_mask(self._stream, members, refresh=True)

    async def end_stream_member(
        self, member: StreamMember, remaining: tuple[StreamMember, ...],
    ) -> None:
        stream = self._stream
        if stream is None or not stream.link.pending_release or member.wire_started is None:
            return
        now = asyncio.get_running_loop().time()
        live = tuple(other for other in remaining if other.outcome is None and now < other.deadline)
        active = tuple(other for other in live if other.wire_started is not None)
        if remaining and not live:
            raise StreamReleaseRequired
        if live and not active:
            # The next tick starts these holds under the scheduler's deadline
            # and cancellation rules. The old mask still needs replacement.
            raise StreamCleanupDeferred
        if active and not await self._write_stream_mask(stream, active, refresh=False):
            raise StreamReleaseRequired

    async def release_stream(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            await self._release(stream.link, stream.next_tick)

    async def _press(self, mask: int, duration_ms: int, cancel: asyncio.Event) -> None:
        link = self._begin_press()
        context = current_command_context()
        loop = asyncio.get_running_loop()
        end = loop.time() + duration_ms / 1000
        frame = app.key_frame(mask, k1=link.k1)
        refreshes = (duration_ms + app.REFRESH_MS - 1) // app.REFRESH_MS
        next_tick = None

        def pressed() -> None:
            link.pending_release = True
            if context is not None and context.lease is not None:
                context.hold_owns_release = True
                context.cleanup_stop_sent = False
                context.hold_cleanup_error = None

        def refreshed() -> None:
            nonlocal next_tick
            next_tick = loop.time() + _INTERVAL

        async with self.releasing(lambda: self._release(link, next_tick)):
            timeout = asyncio.timeout_at(end)
            try:
                async with timeout:
                    await self._write(link, link.writer, frame, cancel, track=True,
                                      press_deadline=end, on_submit=pressed)
                    for _ in range(refreshes):
                        if not link.pending_release or cancel.is_set() or loop.time() >= end:
                            break
                        await self._write(link, link.writer, frame, cancel, track=True,
                                          press_deadline=end, on_submit=refreshed)
                        if next_tick is None:
                            break
                        await self._wait(cancel, min(next_tick, end))
            except _PressEnded:
                return
            except TimeoutError:
                if not timeout.expired():
                    raise

    async def stop_all(self) -> None:
        link = self._ready_link()
        if link.pending_release:
            await self._release(link)
        else:
            await self._write(
                link, link.writer, app.key_frame(0, k1=link.k1), asyncio.Event(), track=True
            )

    move_back_stop = move_legs_stop = stop_all

    async def async_prepare_disconnect(self, client: BleakClient) -> None:
        link = self._link
        if link is not None and link.client is client:
            await self._release(link)

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(app.MOVEMENT)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in app.MOVEMENT:
            raise invalid("aireloom_control" if self._aireloom else "flex_remote_control")
        if type(duration_ms) is not int or not 1 <= duration_ms <= HOLD_CEILING_MS:
            raise invalid("okin_gateway_hold_duration", limit=HOLD_CEILING_MS)

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        await self._press(app.MOVEMENT[control], self.leased_hold_ms(duration_ms), self._coordinator.cancel_command)

    async def _tap(self, control: str) -> None:
        duration = min(HOLD_CEILING_MS, self._coordinator.motor_pulse_count * app.REFRESH_MS)
        await self.hold_control(control, duration)

    async def write_command(
        self, command: bytes, repeat_count: int = 1,
        repeat_delay_ms: int = app.REFRESH_MS, cancel_event: asyncio.Event | None = None,
    ) -> None:
        link = self._ready_link()
        if command == app.key_frame(0, k1=link.k1):
            await self.stop_all()
            return
        for control, mask in app.MOVEMENT.items():
            if command == app.key_frame(mask, k1=link.k1):
                duration = repeat_count * app.REFRESH_MS
                self.validate_hold_control(control, duration)
                await self._press(mask, duration, cancel_event or self._coordinator.cancel_command)
                return
        raise invalid("aireloom_control" if self._aireloom else "flex_remote_control")

    async def move_back_up(self) -> None:
        await self._tap("back_up")

    async def move_back_down(self) -> None:
        await self._tap("back_down")

    async def move_legs_up(self) -> None:
        await self._tap("legs_up")

    async def move_legs_down(self) -> None:
        await self._tap("legs_down")

    async def move_head_up(self) -> None:
        raise self.not_supported("Head")

    async def move_head_down(self) -> None:
        raise self.not_supported("Head")

    async def move_feet_up(self) -> None:
        raise self.not_supported("Feet")

    async def move_feet_down(self) -> None:
        raise self.not_supported("Feet")

    move_head_stop = move_head_down
    move_feet_stop = move_feet_down

    @property
    def supports_preset_flat(self) -> bool:
        return False

    async def preset_flat(self) -> None:
        raise self.not_supported("Flat")

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("Memory")

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported("Memory")

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        def spec(motor: str) -> MotorControlSpec:
            up, down = f"{motor}_up", f"{motor}_down"
            return MotorControlSpec(
                key=motor, translation_key="combined_movement" if motor == "combined" else motor,
                open_fn=lambda c: require_controller(c, FlexRemoteController)._tap(up),
                close_fn=lambda c: require_controller(c, FlexRemoteController)._tap(down),
                stop_fn=lambda c: c.stop_all(),
                timed_move_fn=lambda c, raising, ms: c.hold_control(up if raising else down, ms),
                scheduler_resource=f"motor:{motor}" if motor in app.CONCURRENT_MOTORS else "*",
                hold=ControllerMotorHoldSpec(
                    up, down, stop_scope="side", press_hold_ms=None,
                ),
            )

        return tuple(spec(motor) for motor in ("back", "legs", "combined"))

    async def _press_accessory(self, key: str) -> None:
        await self._press(app.ACCESSORIES[key], app.REFRESH_MS, self._coordinator.cancel_command)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return tuple(
            ControllerButtonSpec(
                key=f"flex_{key}", name=name, translation_key=f"flex_{key}",
                press_fn=lambda c, control=key: require_controller(c, FlexRemoteController)._press_accessory(control),
                icon=icon, combine_sides=False, card=CARD_LIGHTING if key == "light" else CARD_UTILITY,
            )
            for key, name, icon in (
                ("outlet", "Toggle power outlet", "mdi:power-socket"),
                ("lock", "Toggle lock", "mdi:lock"),
                ("light", "Toggle light", "mdi:lightbulb"),
            )
        )


AIRELOOM_OUTLET_ON: Final = StateKey[bool | None]("aireloom_outlet_on")


class AireloomRemoteController(FlexRemoteController):
    """Use the same key protocol with Aireloom's light and outlet indicators."""

    _aireloom = True

    @property
    def supports_lights(self) -> bool:
        return True

    @property
    def supports_light_state_feedback(self) -> bool:
        return True

    async def lights_toggle(self) -> None:
        await self._press_accessory("light")

    async def _apply_light_toggle(self, on: bool) -> None:
        await self.lights_toggle()

    def _publish_indicators(self, link: _Link | None, *, affected: int = 0) -> None:
        if link is None or link.mask is None:
            self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(None), AIRELOOM_OUTLET_ON(None))
            return
        self.forward_controller_state_updates(*(
            key(bool(link.mask & app.INDICATORS[role]))
            for role, key in (("light", UNDER_BED_LIGHTS_ON), ("outlet", AIRELOOM_OUTLET_ON))
            if link.known_indicators & affected & app.INDICATORS[role]
        ))

    async def set_outlet(self, on: bool) -> None:
        bit = app.INDICATORS["outlet"]

        def known() -> bool:
            link = self._ready_link()
            return link.mask is not None and bool(link.known_indicators & bit)

        # Like the light: nothing asks, so wait briefly for the bed's own report.
        if not await self.await_report(known):
            if self._coordinator.cancel_command.is_set():
                return
            raise invalid("aireloom_outlet_state_unknown")
        link = self._ready_link()
        if link.mask is not None and bool(link.mask & bit) != on:
            await self._press_accessory("outlet")

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return (ControllerSwitchSpec(
            "aireloom_outlet", "aireloom_outlet",
            lambda ctrl, on: require_controller(ctrl, AireloomRemoteController).set_outlet(on),
            state_key=AIRELOOM_OUTLET_ON, icon="mdi:power-socket",
        ),)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return tuple(
            replace(spec, key=spec.key.replace("flex_", "aireloom_", 1))
            for spec in super().controller_button_specs
        )
