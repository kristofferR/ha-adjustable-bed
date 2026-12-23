"""Ordinary Bluetooth control for DEWERT smart remote."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Final

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.service import BleakGATTService
from bleak.exc import BleakError

from ..bluetooth_transport import client_uses_esphome_proxy
from ..codec import okin_nframe as codec
from ..command_scheduler import (
    CommandContext,
    StreamCleanupDeferred,
    capture_caller_cancellation,
    current_command_context,
    note_frame_skipped,
)
from ..const import (
    CONF_DEWERT_SMART_REMOTE_RECEIVER,
    CONF_HAS_LAMP,
    CONF_HAS_LIGHT,
    DEVICE_INFO_READ_TIMEOUT,
)
from ..errors import BedNotConnectedError, invalid
from ..execution import HOLD_CEILING_MS, ExecutionCapabilities
from ..profiles import dewert_smart_remote as app
from ..profiles.okin_gateway_apps import INFO_ROLES
from ..profiles.okin_nframe import OkinNFrameProfile
from .base import BedController, ProfileExecution
from .bluez_write import native_bluez_backend, write_bluez_with_admission
from .builder import BuildContext
from .catalog_buttons import Kind, catalog_button
from .entity_specs import (
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    MotorControlSpec,
)
from .gatt_write import GattWriteDeadlineExpired

if TYPE_CHECKING:
    from ..command_scheduler import StreamMember
    from ..coordinator import AdjustableBedCoordinator
    from .lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)
RECEIVER_ERROR: Final = "dewert_smart_remote_receiver_mismatch"
INFO_SERVICE: Final = "0000180a-0000-1000-8000-00805f9b34fb"
_TAP_MS: Final = 270
_WRITE_TIMEOUT: Final = 1.0
_RELEASE_TIMEOUT: Final = 2.0
_LABELS: Final = {
    "back": "head", "legs": "feet", "combined": "combined_movement",
    "bed_height": "bed_height", "chair": "chair_position",
}


class _MovementEnded(Exception):
    """The admitted movement ended while waiting for its wire turn."""


@dataclass(slots=True, eq=False)
class _Link:
    client: BleakClient
    backend: object
    tx: BleakGATTCharacteristic
    rx: BleakGATTCharacteristic
    plain: bool
    is_current: Callable[[], bool]
    release_count: int = 0
    # Command writes nobody answered in time. A backend that does not correlate
    # replies may hand their late answers to the writes after them, in order.
    unanswered: int = 0
    subscriptions: list[BleakGATTCharacteristic] = field(default_factory=list)
    notify_token: object | None = None
    mask: int = 0
    status: int = 0
    range_value: int | None = None
    information: dict[str, str] = field(default_factory=dict)
    poll_due: float = 0.0
    poll_lane: asyncio.Lock = field(default_factory=asyncio.Lock)

    def frame(self, mask: int) -> bytes:
        return codec.frame(mask) if self.plain else codec.gateway_frame(mask)


def _service(client: BleakClient, uuid: str) -> BleakGATTService | None:
    matches = [service for service in client.services if service.uuid == uuid]
    return matches[0] if len(matches) == 1 else None


def _characteristic(
    service: BleakGATTService, uuid: str,
) -> BleakGATTCharacteristic | None:
    matches = [char for char in service.characteristics if char.uuid == uuid]
    return matches[0] if len(matches) == 1 else None


def _writable(char: BleakGATTCharacteristic) -> bool:
    return "write" in char.properties or "write-without-response" in char.properties


def _response_uncertain(
    error: BleakError | TimeoutError, client: BleakClient, char: BleakGATTCharacteristic,
) -> bool:
    if isinstance(error, TimeoutError):
        return True
    if error.__cause__ is None or not client_uses_esphome_proxy(client):
        return False
    from aioesphomeapi.core import APIConnectionError, BluetoothGATTAPIError

    cause = error.__cause__
    # The proxy identifies its GATT response by address and handle. A
    # corresponding ATT rejection settles this write and permits another.
    return isinstance(cause, APIConnectionError) and not (
        isinstance(cause, BluetoothGATTAPIError)
        and cause.error.error > 0
        and cause.error.address == int(client.address.replace(":", ""), 16)
        and cause.error.handle == char.handle
    )


def qualify_receiver(
    client: BleakClient, address: str, *, is_current: Callable[[], bool],
) -> _Link:
    """Resolve the exact service-scoped roles and choose the encoder before any write."""
    if not client.is_connected or not is_current() or client.address.casefold() != address.casefold():
        raise BedNotConnectedError(RECEIVER_ERROR)
    control = _service(client, codec.SERVICE_UUID)
    if control is None:
        raise BedNotConnectedError(RECEIVER_ERROR)
    tx = _characteristic(control, codec.WRITE_UUID)
    rx = _characteristic(control, codec.STATUS_UUID)
    markers = sum(char.uuid == codec.REVISION_SELECTOR_UUID for char in control.characteristics)
    if tx is None or not _writable(tx) or rx is None or "notify" not in rx.properties or markers > 1:
        raise BedNotConnectedError(RECEIVER_ERROR)
    return _Link(client, getattr(client, "_backend", None), tx, rx, markers == 1, is_current)


class DewertSmartRemoteController(ProfileExecution[OkinNFrameProfile], BedController):
    """Compose directional controls and bind feedback and release to their link."""

    profile = app.PROFILE

    def __init__(
        self, coordinator: AdjustableBedCoordinator, layout: str, *,
        lamp: bool = True, under_bed_light: bool = True,
    ) -> None:
        super().__init__(coordinator)
        self._motors = app.LAYOUTS[layout]
        self._light_keys = {
            key: app.LIGHT_KEYS[key]
            for key, shown in (("lamp", lamp), ("under_bed_light", under_bed_light))
            if shown
        }
        self._keys = {
            **{
                f"{motor}_{direction}": self.profile.keys[f"{motor}_{direction}"]
                for motor in self._motors
                for direction in ("up", "down")
            },
            **self._light_keys,
        }
        self._link: _Link | None = None
        self._stream_link: _Link | None = None
        self._poll_task: asyncio.Task[None] | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.WRITE_UUID

    @property
    def requires_notification_channel(self) -> bool:
        """Keep control feedback and Range subscriptions for the live link."""
        return True

    @property
    def execution(self) -> ExecutionCapabilities:
        resources = frozenset(f"motor:{axis}" for axis in self._motors)
        return replace(self.profile.execution, concurrent=resources if len(resources) > 1 else frozenset())

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    def on_gesture_release(self) -> bool:
        """Let the admitted movement finish and report its own neutral sequence."""
        return True

    on_gesture_cancel = on_gesture_release

    def _check_link(self, link: _Link) -> None:
        if (
            self._link is not link or self.client is not link.client
            or getattr(link.client, "_backend", None) is not link.backend
            or not link.client.is_connected or not link.is_current()
        ):
            raise BedNotConnectedError()

    def _live(self) -> _Link:
        link = self._link
        if link is None:
            raise BedNotConnectedError()
        self._check_link(link)
        return link

    async def async_on_connect(self, session: ControllerSession) -> None:
        self.on_disconnect()
        if session.client is None:
            raise BedNotConnectedError(RECEIVER_ERROR)
        self._link = link = qualify_receiver(session.client, session.address, is_current=session.is_current)
        await self._start_session(link)
        self._check_link(link)
        session.store_device_info(
            link.information.get("manufacturer"), link.information.get("model"),
            update_registry=True,
        )

    async def async_resume_session(self) -> None:
        await self._start_session(self._live())

    def on_disconnect(self) -> None:
        self._link = None
        if self._poll_task is not None:
            self._poll_task.cancel()
            self._poll_task = None

    async def stop_keepalive(self) -> None:
        task, self._poll_task = self._poll_task, None
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    async def stop_notify(self) -> None:
        link = self._link
        if link is None:
            return
        link.notify_token = None
        subscriptions, link.subscriptions = link.subscriptions, []
        for char in subscriptions:
            try:
                async with self._ble_lock, asyncio.timeout(_WRITE_TIMEOUT):
                    self._check_link(link)
                    await link.client.stop_notify(char)
            except (BleakError, ConnectionError, TimeoutError):
                _LOGGER.debug("Could not stop DEWERT notification", exc_info=True)

    async def _subscribe(
        self, link: _Link, char: BleakGATTCharacteristic, *, main: bool,
    ) -> bool:
        token = link.notify_token

        def receive(_sender: BleakGATTCharacteristic, payload: bytearray) -> None:
            if link.notify_token is not token:
                return
            try:
                self._check_link(link)
            except BedNotConnectedError:
                return
            data = bytes(payload)
            self.forward_raw_notification(char.uuid, data)
            if main:
                if data:
                    link.poll_due = asyncio.get_running_loop().time() + app.POLL_SECONDS
                link.mask, link.status = app.decode_feedback(
                    data, plain=link.plain, mask=link.mask, status=link.status,
                )
            elif (value := app.decode_range(data)) is not None:
                link.range_value = value

        try:
            async with self._ble_lock, asyncio.timeout(_WRITE_TIMEOUT):
                self._check_link(link)
                await link.client.start_notify(char, receive)
        except (BleakError, TimeoutError):
            _LOGGER.debug("Could not subscribe to DEWERT notifications", exc_info=True)
            return False
        self._check_link(link)
        link.subscriptions.append(char)
        return True

    async def _start_session(self, link: _Link) -> None:
        link.notify_token = object()
        if (service := _service(link.client, app.RANGE_SERVICE)) is not None:
            rx = _characteristic(service, codec.SETTINGS_NOTIFY_UUID)
            tx = _characteristic(service, codec.SETTINGS_WRITE_UUID)
            if rx is not None and tx is not None and "notify" in rx.properties and _writable(tx):
                if await self._subscribe(link, rx, main=False):
                    await self._query(link, tx, codec.SETTINGS_INIT)
        subscribed = await self._subscribe(link, link.rx, main=True)
        await self._read_information(link)
        if link.plain and subscribed:
            await self._query(link, link.tx, app.FEEDBACK_REQUEST)
            link.poll_due = asyncio.get_running_loop().time() + app.POLL_SECONDS
            self._poll_task = self._coordinator.entry.async_create_background_task(
                self._coordinator.hass, self._poll(link), "DEWERT control feedback",
            )

    async def _read_information(self, link: _Link) -> None:
        service = _service(link.client, INFO_SERVICE)
        if service is None:
            return
        for uuid, name in INFO_ROLES.items():
            char = _characteristic(service, uuid)
            if char is None or "read" not in char.properties:
                continue
            try:
                async with self._ble_lock, asyncio.timeout(DEVICE_INFO_READ_TIMEOUT):
                    self._check_link(link)
                    value = await link.client.read_gatt_char(char)
                    # Serial numbers never enter exported diagnostics.
                    if name != "serial":
                        link.information[name] = bytes(value).decode("utf-8", errors="replace").rstrip("\0")
            except (BleakError, TimeoutError):
                _LOGGER.debug("Could not read DEWERT device information field %s", name, exc_info=True)

    async def _query(
        self, link: _Link, char: BleakGATTCharacteristic, frame: bytes,
    ) -> None:
        try:
            await self._write(link, frame, asyncio.Event(), char=char, track=False, idle_only=True)
        except (BleakError, TimeoutError):
            _LOGGER.debug("Could not query DEWERT feedback", exc_info=True)

    async def _poll(self, link: _Link) -> None:
        loop = asyncio.get_running_loop()
        try:
            while True:
                await asyncio.sleep(max(0, link.poll_due - loop.time()))
                self._check_link(link)
                if loop.time() >= link.poll_due:
                    if not (link.poll_lane.locked() or link.release_count or link.unanswered):
                        async with link.poll_lane:
                            await self._query(link, link.tx, app.FEEDBACK_REQUEST)
                    link.poll_due = max(link.poll_due, loop.time() + app.POLL_SECONDS)
        except ConnectionError:
            return

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        link = self._link
        if link is None:
            return {}
        return {
            "format": "P1B" if link.plain else "P1A",
            "indicator_mask": link.mask,
            "app_status": link.status,
            "range_display": link.range_value,
            "device_information": dict(link.information),
        }

    async def _write(
        self,
        link: _Link,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        char: BleakGATTCharacteristic | None = None,
        track: bool = True,
        idle_only: bool = False,
        deadline: float | None = None,
        admit_movement: Callable[[], None] | None = None,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        self._check_link(link)
        char = char if char is not None else link.tx
        response = "write" in char.properties
        bluez = native_bluez_backend(link.client)
        submitted = False

        def admit() -> None:
            self._check_link(link)
            if link.unanswered and frame != link.frame(0):
                raise BedNotConnectedError("bed_stop_unconfirmed")
            if deadline is not None and asyncio.get_running_loop().time() >= deadline:
                raise GattWriteDeadlineExpired()
            if admit_movement is not None:
                admit_movement()

        def mark_submitted() -> None:
            nonlocal submitted
            submitted = True
            if on_submit is not None:
                on_submit()

        def submit() -> None:
            admit()
            mark_submitted()

        async def write_bluez(outbound: bytes) -> None:
            assert bluez is not None
            await write_bluez_with_admission(
                link.client, bluez, char, outbound, response=response,
                admit=admit, on_submit=mark_submitted, track_command_write=track,
            )

        try:
            await self._write_gatt_with_retry(
                char.uuid, frame, cancel_event=cancel, response=response,
                characteristic=char, expected_client=link.client,
                on_submit=submit if bluez is None else None,
                write_operation=write_bluez if bluez is not None else None,
                track_command_write=track, settle_write=True, write_timeout=_WRITE_TIMEOUT,
                write_deadline=deadline, skip_if_busy=idle_only,
            )
        except (BleakError, TimeoutError) as err:
            # BlueZ correlates replies to each D-Bus call. A late response on
            # other backends can instead be matched to the next write.
            if (
                submitted and char is link.tx and response and bluez is None
                and _response_uncertain(err, link.client, char)
            ):
                link.unanswered += 1
            raise
        self._check_link(link)

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(self._keys)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported("Movement")
        if type(duration_ms) is not int or not 1 <= duration_ms <= HOLD_CEILING_MS:
            raise invalid("dewert_smart_remote_hold_duration", limit=HOLD_CEILING_MS)

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        await self._hold(control, duration_ms, self._coordinator.cancel_command)

    async def _hold(self, control: str, duration_ms: int, cancel: asyncio.Event) -> None:
        self.validate_hold_control(control, duration_ms)
        link = self._live()
        context = current_command_context()
        caller_cancelling = capture_caller_cancellation()
        # Let a submitted poll settle before starting the finite motion clock.
        # While a motion waits here or owns this lane, no further poll can start.
        async with link.poll_lane:
            await self._move(link, control, duration_ms, cancel, context, caller_cancelling)

    async def _move(
        self, link: _Link, control: str, duration_ms: int, cancel: asyncio.Event,
        context: CommandContext | None, caller_cancelling: Callable[[], bool],
    ) -> None:
        frame = link.frame(self._keys[control])
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.leased_hold_ms(duration_ms) / 1000
        next_refresh = 0.0
        write_timed_out = False

        def admit_movement() -> None:
            now = loop.time()
            if (
                cancel.is_set() or caller_cancelling() or now >= deadline
                or (context is not None and (
                    not context.active or context.cancel_event.is_set()
                    or (context.hold_deadline is not None and now >= context.hold_deadline)
                    or (context.caller_is_cancelling is not None and context.caller_is_cancelling())
                ))
            ):
                note_frame_skipped()
                raise _MovementEnded

        def pressed() -> None:
            # The immediate key event is followed by a zero-delay timer tick.
            # Cancelling before that first tick leaves one extra neutral tick.
            link.release_count = self.profile.hold.releases + 1

        def refreshed() -> None:
            nonlocal next_refresh
            link.release_count = self.profile.hold.releases
            next_refresh = loop.time() + app.REFRESH_MS / 1000

        async def release() -> None:
            try:
                await self._release(link)
            except Exception as err:
                if context is not None:
                    context.hold_cleanup_error = err
                raise

        async def send(on_submit: Callable[[], None]) -> None:
            nonlocal write_timed_out
            try:
                await self._write(link, frame, cancel, admit_movement=admit_movement, on_submit=on_submit)
            except TimeoutError:
                write_timed_out = True
                raise

        if link.release_count:
            await release()
        timer = asyncio.timeout_at(deadline)
        async with self.releasing(release):
            try:
                async with timer:
                    await send(pressed)
                    while not cancel.is_set():
                        await send(refreshed)
                        with suppress(TimeoutError):
                            await asyncio.wait_for(cancel.wait(), max(0, next_refresh - loop.time()))
            except _MovementEnded:
                pass
            except TimeoutError:
                if write_timed_out or not timer.expired():
                    raise
                if not link.release_count:
                    note_frame_skipped()

    async def _release(self, link: _Link) -> None:
        if not link.release_count:
            return
        loop = asyncio.get_running_loop()
        deadline = loop.time() + _RELEASE_TIMEOUT
        cancel, neutral = asyncio.Event(), link.frame(0)
        # The answers to older frames come first and confirm nothing about these.
        owed, answers = link.unanswered, 0
        failure: Exception | None = None
        timer = asyncio.timeout_at(deadline)
        try:
            async with timer:
                for tick in range(link.release_count):
                    started = loop.time()
                    try:
                        await self._write(link, neutral, cancel, deadline=deadline, track=False)
                    except (BleakError, TimeoutError) as err:
                        failure = err
                    else:
                        answers += 1
                    if tick + 1 < link.release_count:
                        await asyncio.sleep(max(0, started + app.REFRESH_MS / 1000 - loop.time()))
        except TimeoutError as err:
            if not timer.expired():
                raise
            failure = err
        if answers <= owed:
            raise BedNotConnectedError("bed_stop_unconfirmed") from failure
        link.release_count = 0
        if (context := current_command_context()) is not None:
            context.cleanup_stop_sent = True

    async def stop_all(self) -> None:
        link = self._live()
        async with link.poll_lane:
            if link.release_count:
                await self._release(link)
                return
            context = current_command_context()
            if context is not None and any(owner.cleanup_stop_sent for owner in context.preempted_contexts):
                return
            if link.unanswered:
                # One answer proves nothing here, so send a whole, bounded release.
                link.release_count = self.profile.hold.releases
                await self._release(link)
                return
            await self._write(link, link.frame(0), asyncio.Event())

    async def write_command(
        self, command: bytes, repeat_count: int = 1, repeat_delay_ms: int = app.REFRESH_MS,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        link = self._live()
        if command == link.frame(0):
            await self.stop_all()
            return
        for control in self.held_control_options:
            if command == link.frame(self._keys[control]):
                await self._hold(
                    control, repeat_count * repeat_delay_ms,
                    cancel_event if cancel_event is not None else self._coordinator.cancel_command,
                )
                return
        raise self.not_supported("Movement")

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return tuple(
            spec
            for key, label in (("lamp", "Toggle lamp"), ("under_bed_light", "Toggle under-bed light"))
            if key in self._light_keys
            if (spec := catalog_button(
                f"toggle_{key}", label,
                lambda ctrl, selected=key: ctrl.hold_control(selected, _TAP_MS),
                kind=Kind.LIGHT, icon="mdi:lightbulb-outline", scheduler_resource="*",
            )) is not None
        )

    @property
    def requires_connection_reset(self) -> bool:
        # A new link has no old answers to mistake for the next frame's.
        return self._link is not None and self._link.unanswered > 0

    @property
    def stream_tick_s(self) -> float:
        return app.REFRESH_MS / 1000

    @asynccontextmanager
    async def stream_session(self) -> AsyncGenerator[None]:
        link = self._live()
        async with link.poll_lane:
            self._check_link(link)
            if link.unanswered:
                raise BedNotConnectedError("bed_stop_unconfirmed")
            if link.release_count:
                await self._release(link)
            self._stream_link = link
            try:
                yield
            finally:
                self._stream_link = None

    async def write_stream_tick(self, members: tuple[StreamMember, ...]) -> None:
        link = self._stream_link
        assert link is not None
        cancel = self._coordinator.cancel_command
        caller_is_cancelling = capture_caller_cancellation()
        loop = asyncio.get_running_loop()
        frame_mask = 0
        for member in members:
            frame_mask |= self._keys[f"{member.motor}_{member.action}"]
        frame = link.frame(frame_mask)

        def admit() -> None:
            # Expiry bars a new submission, but an ATT response already in
            # flight has its own timeout before the next write can start.
            now = loop.time()
            if (
                cancel.is_set() or caller_is_cancelling()
                or any(member.outcome is not None or member.deadline <= now for member in members)
            ):
                raise _MovementEnded

        def mark_press() -> None:
            link.release_count = self.profile.hold.releases + 1

        def mark_refresh() -> None:
            link.release_count = self.profile.hold.releases

        try:
            if not link.release_count:
                await self._write(
                    link, frame, cancel, admit_movement=admit, on_submit=mark_press,
                )
            await self._write(
                link, frame, cancel, admit_movement=admit, on_submit=mark_refresh,
            )
        except _MovementEnded:
            note_frame_skipped()

    async def end_stream_member(
        self, member: StreamMember, remaining: tuple[StreamMember, ...],
    ) -> None:
        if remaining:
            raise StreamCleanupDeferred

    async def release_stream(self) -> None:
        if self._stream_link is not None:
            await self._release(self._stream_link)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                motor, _LABELS[motor],
                lambda ctrl, up=f"{motor}_up": ctrl.hold_control(up, _TAP_MS),
                lambda ctrl, down=f"{motor}_down": ctrl.hold_control(down, _TAP_MS),
                lambda ctrl: ctrl.stop_all(),
                hold=ControllerMotorHoldSpec(
                    f"{motor}_up", f"{motor}_down",
                    stop_scope="motor" if self.execution.concurrent else "side",
                ),
                timed_move_fn=lambda ctrl, up, ms, motor=motor: ctrl.hold_control(
                    f"{motor}_{'up' if up else 'down'}", ms,
                ),
            )
            for motor in self._motors
        )

    async def move_back_up(self) -> None:
        await self.hold_control("back_up", _TAP_MS)

    async def move_back_down(self) -> None:
        await self.hold_control("back_down", _TAP_MS)

    async def move_legs_up(self) -> None:
        await self.hold_control("legs_up", _TAP_MS)

    async def move_legs_down(self) -> None:
        await self.hold_control("legs_down", _TAP_MS)

    move_head_up = move_back_up
    move_head_down = move_back_down
    move_feet_up = move_legs_up
    move_feet_down = move_legs_down
    move_head_stop = move_back_stop = move_feet_stop = move_legs_stop = stop_all

    async def preset_flat(self) -> None:
        raise self.not_supported("Flat")

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("Memory")

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported("Memory")


async def build_controller(ctx: BuildContext) -> DewertSmartRemoteController:
    """Do not build this route from a shared UUID or an unconfirmed entry."""
    if (
        ctx.variant is None or ctx.variant not in app.LAYOUTS
        or not app.confirmed_receiver(
            ctx.coordinator.address, ctx.data.get(CONF_DEWERT_SMART_REMOTE_RECEIVER),
        )
    ):
        raise BedNotConnectedError(RECEIVER_ERROR)
    return DewertSmartRemoteController(
        ctx.coordinator, ctx.variant,
        lamp=ctx.data.get(CONF_HAS_LAMP, True),
        under_bed_light=ctx.data.get(CONF_HAS_LIGHT, True) if CONF_HAS_LAMP in ctx.data else True,
    )


async def async_rename_receiver(coordinator: AdjustableBedCoordinator, name: str) -> None:
    """Rename the confirmed receiver through the app's shared settings page."""
    if not app.confirmed_receiver(
        coordinator.address, coordinator.entry.data.get(CONF_DEWERT_SMART_REMOTE_RECEIVER),
    ):
        raise BedNotConnectedError(RECEIVER_ERROR)
    from .okin_remote_bts import async_rename_settings, settings_page_name

    await async_rename_settings(
        coordinator, name, settings_page_name(name), receiver_error=RECEIVER_ERROR
    )
