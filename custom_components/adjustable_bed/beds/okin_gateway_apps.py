"""Sessions for the owner-selected Okin gateway apps."""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Final

from bleak.exc import BleakError

from ..card import CARD_LIGHTING, memory_card
from ..codec import okin_nframe as codec
from ..command_scheduler import (
    StreamCleanupDeferred,
    StreamMember,
    capture_caller_cancellation,
    current_command_context,
    note_frame_skipped,
    note_write_not_counted,
)
from ..const import (
    CONF_OKIN_GATEWAY_RECEIVER,
    DEVICE_INFO_READ_TIMEOUT,
    OKIN_SMART_REMOTE_CSS_SERVICE_UUID,
)
from ..errors import BedNotConnectedError, invalid
from ..execution import HOLD_CEILING_MS, STREAM_HOLD, ExecutionCapabilities
from ..profiles import okin_gateway_apps as profile
from ..state_keys import StateKey
from .base import BedController, require_controller
from .bluez_write import native_bluez_backend, write_bluez_with_admission
from .entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerStateBinarySensorSpec,
    MotorControlSpec,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.service import BleakGATTService, BleakGATTServiceCollection

    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext
    from .lifecycle import ControllerSession

RECEIVER_ERROR = "okin_gateway_receiver"
_INTERVAL = profile.REFRESH_MS / 1000
_WRITE_TIMEOUT = 1.0
_NOTIFY_TIMEOUT = 3.0
_RECALL_MS = 1000
_SYNC_SHORTCUT = "sync_shortcut"

# Reported key states by the feedback role that carries them, with their icons.
STATUS: Final = {
    role: (StateKey[bool | None](f"okin_gateway_{role}"), icon)
    for role, icon in (
        ("light", "mdi:lightbulb"),
        ("sync", "mdi:link-variant"),
        ("plug", "mdi:power-socket-eu"),
        ("child_lock", "mdi:lock"),
    )
}


@dataclass(frozen=True, slots=True)
class Channels:
    write: BleakGATTCharacteristic
    feedback: BleakGATTCharacteristic
    response: bool


@dataclass(frozen=True, slots=True)
class Roles(Channels):
    information: tuple[BleakGATTCharacteristic, ...]
    plain: bool = False
    auxiliary: Channels | None = None
    table: BleakGATTServiceCollection | None = None
    # The receiver's Bluetooth name writer, if it has one.
    name: BleakGATTCharacteristic | None = None

    def encode(self, mask: int) -> bytes:
        return codec.frame(mask) if self.plain else codec.gateway_frame(mask)


def _write_mode(
    tx: BleakGATTCharacteristic, rx: BleakGATTCharacteristic, app: profile.GatewayApp,
) -> bool:
    modes = {"write", "write-without-response"}.intersection(tx.properties)
    if (
        tx.handle == rx.handle or not modes or (len(modes) > 1 and not app.default_write_mode)
        or {"notify", "indicate"}.intersection(rx.properties) != {"notify"}
    ):
        raise BedNotConnectedError(RECEIVER_ERROR)
    return "write-without-response" not in modes


def _smart_remote_roles(table: BleakGATTServiceCollection, app: profile.GatewayApp) -> Roles:
    """Select the documented roles within their exact services."""
    def find_service(uuid: str) -> BleakGATTService | None:
        services = [service for service in table if service.uuid.lower() == uuid]
        if len(services) > 1:
            raise BedNotConnectedError(RECEIVER_ERROR)
        return services[0] if services else None

    def role(
        service: BleakGATTService, uuid: str, *, optional: bool = False,
    ) -> BleakGATTCharacteristic | None:
        matches = [char for char in service.characteristics if char.uuid.lower() == uuid]
        if not matches and optional:
            return None
        if len(matches) != 1:
            raise BedNotConnectedError(RECEIVER_ERROR)
        char = matches[0]
        if (
            char.service_handle != service.handle or char.service_uuid.lower() != service.uuid.lower()
            or table.get_characteristic(char.handle) is not char
        ):
            raise BedNotConnectedError(RECEIVER_ERROR)
        return char

    def channels(service: BleakGATTService, write_uuid: str, notify_uuid: str) -> Channels:
        tx, rx = role(service, write_uuid), role(service, notify_uuid)
        assert tx is not None and rx is not None
        if sum(desc.uuid.lower() == profile.CCCD for desc in rx.descriptors) != 1:
            raise BedNotConnectedError(RECEIVER_ERROR)
        return Channels(tx, rx, _write_mode(tx, rx, app))

    control = find_service(codec.SERVICE_UUID)
    if control is None:
        raise BedNotConnectedError(RECEIVER_ERROR)
    main = channels(control, profile.WRITE_UUID, profile.FEEDBACK_UUID)
    plain = role(control, codec.REVISION_SELECTOR_UUID, optional=True) is not None
    auxiliary = None
    if (service := find_service(OKIN_SMART_REMOTE_CSS_SERVICE_UUID)) is not None:
        auxiliary = channels(service, codec.SETTINGS_WRITE_UUID, codec.SETTINGS_NOTIFY_UUID)
    information = ()
    if (service := find_service(profile.INFO_SERVICE)) is not None:
        information = tuple(
            char for uuid in profile.INFO_ROLES
            if (char := role(service, uuid, optional=True)) is not None and "read" in char.properties
        )
    if auxiliary is not None:
        name = auxiliary.write
    else:
        # An ambiguous optional name role leaves rename unavailable, not control.
        names = [
            char for service in table if service.uuid.lower() == profile.NAME_SERVICE
            for char in service.characteristics if char.uuid.lower() == profile.NAME_WRITE
        ]
        name = names[0] if len(names) == 1 else None
    return Roles(main.write, main.feedback, main.response, information, plain, auxiliary, table, name)


def select_roles(client: BleakClient, address: str, app: profile.GatewayApp) -> Roles:
    """Find unique exact roles across the peer's discovered services."""
    if not client.is_connected or client.address.upper() != address.upper():
        raise BedNotConnectedError(RECEIVER_ERROR)
    if app.smart_remote:
        return _smart_remote_roles(client.services, app)
    chars = [char for service in client.services for char in service.characteristics]
    tx = [char for char in chars if char.uuid.lower() == profile.WRITE_UUID]
    rx = [char for char in chars if char.uuid.lower() == profile.FEEDBACK_UUID]
    if len(tx) != 1 or len(rx) != 1:
        raise BedNotConnectedError(RECEIVER_ERROR)
    info = [char for char in chars if char.uuid.lower() in profile.INFO_ROLES]
    counts = Counter(char.uuid.lower() for char in info)
    name = [char for char in chars if char.uuid.lower() == profile.NAME_WRITE]
    return Roles(
        tx[0], rx[0], _write_mode(tx[0], rx[0], app),
        tuple(char for char in info if counts[char.uuid.lower()] == 1 and "read" in char.properties),
        name=name[0] if len(name) == 1 else None,
    )


@dataclass(slots=True, eq=False)
class _Link:
    client: BleakClient
    roles: Roles
    is_current: Callable[[], bool]
    icons: dict[str, str] = field(default_factory=dict)
    information: dict[str, str] = field(default_factory=dict)
    notification_token: object | None = None
    subscribed: bool = False
    pending_release: bool = False
    memory_mask: int | None = None
    feedback_status: int | None = None
    auxiliary_range: int | None = None


class _CommandEnded(Exception):
    """A write reached dispatch after its admission ended."""


class OkinGatewayAppController(BedController):
    """Run only the selected layout on the qualified, subscribed link."""

    def __init__(
        self, coordinator: AdjustableBedCoordinator, app: profile.GatewayApp,
        layout: profile.Layout, address: str,
    ) -> None:
        super().__init__(coordinator)
        self._app = app
        self._smart_remote = app.smart_remote
        self._layout = layout
        self._address = address
        self._link: _Link | None = None
        self._stream_link: _Link | None = None
        self._name_write: bytes | None = None
        self._controls = {
            f"{motor}_{direction}": mask
            for motor, masks in (
                *((motor, app.motion_keys[motor]) for motor in layout.motors),
                ("combined", layout.combined),
            )
            for direction, mask in zip(("up", "down"), masks, strict=True)
        }
        self._controls.update(
            (f"memory_{slot}", mask)
            for slot, mask in enumerate(app.memory_keys[:layout.slots], 1)
        )
        if app.shortcut_no_release is not None:
            self._controls[_SYNC_SHORTCUT] = app.icon_keys[app.shortcut_no_release]

    @property
    def control_characteristic_uuid(self) -> str:
        return profile.WRITE_UUID

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def startup_verifies_control_access(self) -> bool:
        return not self._smart_remote

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def supports_device_rename(self) -> bool:
        return True

    @property
    def device_rename_needs_live_validation(self) -> bool:
        return True

    def _name_payload(self, link: _Link, name: str) -> bytes:
        writer = link.roles.name
        if writer is None or not {"write", "write-without-response"}.intersection(writer.properties):
            raise invalid("device_rename_not_supported", device_name=self._coordinator.name)
        if self._smart_remote:
            css = link.roles.auxiliary is not None
            try:
                return codec.smart_remote_name(name, css=css)
            except ValueError as error:
                raise invalid("okin_remote_bts_name", limit=18 if css else 20) from error
        # Java's trim() drops every character up to U+0020; length counts UTF-16 units.
        trimmed = name.strip("".join(map(chr, range(0x21))))
        if not 1 <= len(trimmed.encode("utf-16-le")) // 2 <= profile.NAME_UNITS:
            raise invalid("okin_gateway_name", limit=profile.NAME_UNITS)
        return trimmed.encode()

    def validate_device_rename(self, name: str) -> None:
        self._name_payload(self._live(), name)

    async def rename_device(self, name: str) -> None:
        link = self._live()
        payload = self._name_payload(link, name)
        char = link.roles.name
        assert char is not None
        self._name_write = payload
        try:
            # Android's default write type: without response only when the receiver offers it.
            await self._write_gatt_with_retry(
                char.uuid, payload, cancel_event=self._coordinator.cancel_command,
                characteristic=char, expected_client=link.client,
                response="write-without-response" not in char.properties,
                before_write=lambda: self._check_link(link), settle_write=True, write_timeout=_WRITE_TIMEOUT,
            )
        finally:
            self._name_write = None

    def _format_command_trace_payload(self, command: bytes) -> dict[str, Any] | None:
        if command == self._name_write:
            # A typed name stays out of logs and support bundles.
            return {"redacted": True, "length": len(command), "command": "rename"}
        return super()._format_command_trace_payload(command)

    @property
    def supports_lights(self) -> bool:
        return not self._smart_remote

    @property
    def supports_light_toggle_control(self) -> bool:
        return not self._smart_remote

    async def lights_toggle(self) -> None:
        if self._smart_remote:
            raise self.not_supported("Light toggle")
        await self._press_icon(20)

    async def _press_icon(self, key: int) -> None:
        await self._press_key(self._app.icon_keys[key])

    async def _press_key(self, mask: int) -> None:
        await self._hold(mask, profile.REFRESH_MS, self._coordinator.cancel_command)

    @property
    def execution(self) -> ExecutionCapabilities:
        if not self._app.concurrent:
            return STREAM_HOLD
        return replace(
            STREAM_HOLD, concurrent=frozenset(f"motor:{motor}" for motor in self._layout.motors)
        )

    def _check_link(self, link: _Link) -> None:
        if (
            self._link is not link or self.client is not link.client
            or not link.client.is_connected or not link.is_current()
            or (link.roles.table is not None and (
                link.client.services is not link.roles.table or link.client.address.upper() != self._address
            ))
        ):
            raise BedNotConnectedError()

    def _live(self) -> _Link:
        link = self._link
        if link is None or not link.subscribed:
            raise BedNotConnectedError()
        self._check_link(link)
        return link

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._link = None
        client = session.client
        if client is None or session.address.upper() != self._address:
            raise BedNotConnectedError(RECEIVER_ERROR)
        link = _Link(client, select_roles(client, self._address, self._app), session.is_current)
        self._link = link
        if self._smart_remote:
            await self.start_notify()
        await self._read_information(link)
        if not self._smart_remote:
            await self.start_notify()
        session.store_device_info(link.information.get("manufacturer"), link.information.get("model"))

    async def async_after_connect(self, session: ControllerSession) -> None:
        if (delay := self._app.startup_lock_delay_ms) is None:
            return
        link = self._live()
        cancel = asyncio.Event()
        await asyncio.sleep(delay / 1000)
        lock = self._app.icon_keys[25]
        sequence = (lock,) * profile.STARTUP_LOCK_TICKS + (0,) * profile.STARTUP_IDLE_TICKS
        async with self.releasing(lambda: self._release(link)):
            for mask in sequence:
                submitted = await self._write(link, mask, cancel, owns_release=bool(mask), startup=True)
                if submitted is None:
                    return
                await self._wait(cancel, submitted + _INTERVAL)
            link.pending_release = False

    async def _read_information(self, link: _Link) -> None:
        # The signed read queue starts with an initial read of its first item.
        info = link.roles.information
        async with self._ble_lock:
            for char in (*info[:1], *info):
                self._check_link(link)
                try:
                    async with asyncio.timeout(DEVICE_INFO_READ_TIMEOUT):
                        payload = await link.client.read_gatt_char(char)
                except (BleakError, TimeoutError):
                    continue
                self._check_link(link)
                role = profile.INFO_ROLES[char.uuid.lower()]
                link.information[role] = bytes(payload).decode(errors="replace").strip("\x00")

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._link
        if link is None:
            raise BedNotConnectedError()

        token = object()

        def receiver(target: BleakGATTCharacteristic) -> Callable[[BleakGATTCharacteristic, bytearray], None]:
            def receive(sender: BleakGATTCharacteristic, payload: bytearray) -> None:
                if link.notification_token is not token:
                    return
                try:
                    self._check_link(link)
                except BedNotConnectedError:
                    return
                if sender.handle != target.handle or sender.uuid.lower() != target.uuid.lower():
                    return
                data = bytes(payload)
                self.forward_raw_notification(target.uuid, data)
                if target is not link.roles.feedback:
                    if (value := codec.parse_bicoflex_range(data)) is not None:
                        link.auxiliary_range = value
                elif self._smart_remote:
                    parsed = codec.parse_bicoflex_feedback(data, link.memory_mask or 0, plain=link.roles.plain)
                    if parsed is not None:
                        link.memory_mask, status = parsed
                        if status is not None:
                            link.feedback_status = status
                elif state := self._app.feedback.get(data[2:7]):
                    role, appearance = state
                    link.icons[role] = appearance
                    if self._app.status_sensors:
                        self.forward_controller_state_updates(STATUS[role][0](appearance == "red"))
            return receive

        async with self._ble_lock:
            self._check_link(link)
            if link.subscribed:
                return
            link.notification_token = token
            try:
                if (aux := link.roles.auxiliary) is not None:
                    async with asyncio.timeout(_NOTIFY_TIMEOUT):
                        await link.client.start_notify(aux.feedback, receiver(aux.feedback))
                    self._check_link(link)
                    await self._query_auxiliary(link, aux)
                    self._check_link(link)
                async with asyncio.timeout(_NOTIFY_TIMEOUT):
                    await link.client.start_notify(link.roles.feedback, receiver(link.roles.feedback))
                self._check_link(link)
            except BaseException:
                self._clear_notifications(link)
                raise
            link.subscribed = True

    async def _query_auxiliary(self, link: _Link, aux: Channels) -> None:
        """Send the ordinary Range query after subscribing on the same link."""
        backend = native_bluez_backend(link.client)
        async with asyncio.timeout(_WRITE_TIMEOUT):
            if backend is None:
                await link.client.write_gatt_char(aux.write, codec.SETTINGS_INIT, response=aux.response)
            else:
                await write_bluez_with_admission(
                    link.client, backend, aux.write, codec.SETTINGS_INIT, response=aux.response,
                    admit=lambda: self._check_link(link), on_submit=None, track_command_write=False,
                )
            note_write_not_counted()

    @staticmethod
    def _clear_notifications(link: _Link) -> None:
        link.notification_token = None
        link.icons.clear()
        link.memory_mask = link.feedback_status = link.auxiliary_range = None

    async def stop_notify(self) -> None:
        link = self._link
        if link is None or not link.subscribed or not link.client.is_connected:
            return
        async with self._ble_lock:
            self._check_link(link)
            if not link.subscribed:
                return
            self._clear_notifications(link)
            link.subscribed = False
            async with asyncio.timeout(_NOTIFY_TIMEOUT):
                await link.client.stop_notify(link.roles.feedback)
                if (aux := link.roles.auxiliary) is not None:
                    self._check_link(link)
                    await link.client.stop_notify(aux.feedback)

    def on_disconnect(self) -> None:
        self._link = None

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        try:
            link = self._live()
        except BedNotConnectedError:
            return {}
        # Serial is read in the app's metadata sequence and omitted from exports.
        result: dict[str, object] = {
            "app_indicators": dict(link.icons),
            "device_information": {key: value for key, value in link.information.items() if key != "serial"},
        }
        if self._smart_remote:
            result["wire_mode"] = "P2" if link.roles.plain else "P1"
            if link.memory_mask is not None and not self._app.memory_keys:
                # No key of this app shows the reported state, so keep it as reported.
                result["receiver_state_raw"] = link.memory_mask
            elif link.memory_mask is not None:
                result["app_indicators"] = {
                    f"memory_{slot}": bool(link.memory_mask & mask)
                    for slot, mask in enumerate(self._app.memory_keys, 1)
                }
            if link.feedback_status is not None:
                result["feedback_status"] = link.feedback_status
            if link.auxiliary_range is not None:
                result["receiver_range_raw"] = link.auxiliary_range
        return result

    async def _write(
        self, link: _Link, mask: int, cancel: asyncio.Event, *,
        deadline: float | None = None, cleanup: bool = False, owns_release: bool = False,
        startup: bool = False, members: tuple[StreamMember, ...] = (),
    ) -> float | None:
        self._check_link(link)
        # A hold can expire while the connection it opened is still starting.
        context = None if startup else current_command_context()
        caller_is_cancelling = capture_caller_cancellation()
        loop = asyncio.get_running_loop()
        submitted_at = None

        def admit() -> None:
            self._check_link(link)
            if cleanup:
                return
            now = loop.time()
            if (
                cancel.is_set() or caller_is_cancelling()
                or (deadline is not None and now >= deadline)
                or any(member.outcome is not None or now >= member.deadline for member in members)
                or (context is not None and (
                    (context.hold_deadline is not None and now >= context.hold_deadline)
                    or (context.caller_is_cancelling is not None and context.caller_is_cancelling())
                ))
            ):
                note_frame_skipped()
                raise _CommandEnded

        def record_submission() -> None:
            nonlocal submitted_at
            submitted_at = loop.time()
            if owns_release:
                link.pending_release = True

        def submit() -> None:
            admit()
            record_submission()

        backend = native_bluez_backend(link.client)

        async def guarded_write(frame: bytes) -> None:
            assert backend is not None
            await write_bluez_with_admission(
                link.client, backend, link.roles.write, frame,
                response=link.roles.response, admit=admit, on_submit=record_submission,
                track_command_write=not (startup or cleanup),
            )

        await self._write_gatt_with_retry(
            profile.WRITE_UUID, link.roles.encode(mask), cancel_event=cancel,
            characteristic=link.roles.write, expected_client=link.client, response=link.roles.response,
            on_submit=submit if backend is None else None,
            write_operation=guarded_write if backend is not None else None,
            settle_write=True, write_timeout=_WRITE_TIMEOUT, track_command_write=not (startup or cleanup),
        )
        return submitted_at

    async def _release(self, link: _Link) -> None:
        if not link.pending_release:
            return
        fresh = asyncio.Event()
        loop = asyncio.get_running_loop()
        delivered = False
        failure: BleakError | TimeoutError | None = None
        # Both the synchronous idle and the first timer idle are due at release.
        ticks = self._app.release_ticks
        for tick in range(ticks + 1):
            started = loop.time()
            try:
                submitted = await self._write(link, 0, fresh, cleanup=True)
            except BleakError as err:
                failure = err
            except TimeoutError as err:
                # BlueZ correlates D-Bus replies to individual calls. Other
                # response writers may match a late reply to the next write.
                if link.roles.response and native_bluez_backend(link.client) is None:
                    raise
                failure = err
            else:
                if submitted is not None:
                    delivered = True
                    started = submitted
            if 0 < tick < ticks:
                await self._wait(fresh, started + _INTERVAL)
        if not delivered:
            if failure is not None:
                raise failure
            raise BedNotConnectedError()
        link.pending_release = False
        if (context := current_command_context()) is not None:
            context.cleanup_stop_sent = True

    @property
    def stream_tick_s(self) -> float:
        return _INTERVAL

    @asynccontextmanager
    async def stream_session(self) -> AsyncGenerator[None]:
        """Keep every composed frame and the final release on one link."""
        link = self._live()
        if link.pending_release:
            raise invalid("okin_gateway_release_pending")
        self._stream_link = link
        try:
            yield
        finally:
            self._stream_link = None

    async def write_stream_tick(self, members: tuple[StreamMember, ...]) -> None:
        link = self._stream_link
        assert link is not None
        mask = 0
        for member in members:
            mask |= self._controls[f"{member.motor}_{member.action}"]
        try:
            await self._write(
                link, mask, self._coordinator.cancel_command, owns_release=True, members=members,
            )
        except _CommandEnded:
            return

    async def end_stream_member(
        self, member: StreamMember, remaining: tuple[StreamMember, ...],
    ) -> None:
        if remaining:
            # The next refresh drops this motor's bits.
            raise StreamCleanupDeferred

    async def release_stream(self) -> None:
        if self._stream_link is not None:
            await self._release(self._stream_link)

    async def stop_all(self) -> None:
        link = self._live()
        context = current_command_context()
        if link.pending_release:
            await self._release(link)
        elif context is None or not any(owner.cleanup_stop_sent for owner in context.preempted_contexts):
            await self._write(link, 0, asyncio.Event())

    move_head_stop = move_back_stop = move_feet_stop = move_legs_stop = stop_all

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(self._controls)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self._controls:
            raise invalid("okin_gateway_hold_control")
        if type(duration_ms) is not int or not 1 <= duration_ms <= HOLD_CEILING_MS:
            raise invalid("okin_gateway_hold_duration", limit=HOLD_CEILING_MS)

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        await self._hold(
            self._controls[control], duration_ms, self._coordinator.cancel_command,
            release_on_end=control != _SYNC_SHORTCUT,
        )

    async def _hold(
        self, mask: int, duration_ms: int, cancel: asyncio.Event, *, release_on_end: bool = True,
    ) -> None:
        link = self._live()
        if link.pending_release:
            raise invalid("okin_gateway_release_pending")
        loop = asyncio.get_running_loop()
        hold_ms = self.leased_hold_ms(duration_ms)
        end = loop.time() + hold_ms / 1000
        refreshes = (hold_ms + profile.REFRESH_MS - 1) // profile.REFRESH_MS
        async with self.releasing(lambda: self._release(link)):
            limit = asyncio.timeout_at(end)
            try:
                async with limit:
                    for _ in range(refreshes):
                        if cancel.is_set() or loop.time() >= end:
                            break
                        submitted = await self._write(
                            link, mask, cancel, deadline=end, owns_release=release_on_end,
                        )
                        if submitted is None:
                            return
                        await self._wait(cancel, min(submitted + _INTERVAL, end))
            except _CommandEnded:
                return
            except TimeoutError:
                if not limit.expired():
                    raise

    @staticmethod
    async def _wait(cancel: asyncio.Event, until: float) -> None:
        try:
            async with asyncio.timeout_at(until):
                await cancel.wait()
        except TimeoutError:
            pass

    async def write_command(
        self, command: bytes, repeat_count: int = 1,
        repeat_delay_ms: int = profile.REFRESH_MS, cancel_event: asyncio.Event | None = None,
    ) -> None:
        """Allow only the active layout's movement and recall words."""
        encode = self._live().roles.encode
        if command == encode(0):
            await self.stop_all()
            return
        for control, mask in self._controls.items():
            if command == encode(mask):
                duration_ms = repeat_count * profile.REFRESH_MS
                self.validate_hold_control(control, duration_ms)
                await self._hold(mask, duration_ms, cancel_event or self._coordinator.cancel_command)
                return
        raise invalid("okin_gateway_hold_control")

    async def _tap(self, control: str) -> None:
        duration = min(HOLD_CEILING_MS, self._coordinator.motor_pulse_count * profile.REFRESH_MS)
        await self.hold_control(control, duration)

    async def move_back_up(self) -> None:
        await self._tap("back_up")

    async def move_back_down(self) -> None:
        await self._tap("back_down")

    async def move_legs_up(self) -> None:
        await self._tap("legs_up")

    async def move_legs_down(self) -> None:
        await self._tap("legs_down")

    async def move_head_up(self) -> None:
        await self._tap("head_up")

    async def move_head_down(self) -> None:
        await self._tap("head_down")

    async def move_feet_up(self) -> None:
        await self._tap("feet_up")

    async def move_feet_down(self) -> None:
        await self._tap("feet_down")

    async def preset_flat(self) -> None:
        raise self.not_supported("Flat")

    @property
    def supports_memory_presets(self) -> bool:
        return bool(self._layout.slots)

    @property
    def memory_slot_count(self) -> int:
        return self._layout.slots

    @property
    def supports_memory_programming(self) -> bool:
        return not self._smart_remote

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    async def preset_memory(self, memory_num: int) -> None:
        await self.recall_memory(memory_num, hold_ms=_RECALL_MS)

    async def recall_memory(self, slot: int, *, hold_ms: int) -> None:
        self._memory_number(slot)
        await self.hold_control(f"memory_{slot}", hold_ms)

    def _memory_number(self, slot: int) -> int:
        if type(slot) is not int or not 1 <= slot <= self.memory_slot_count:
            raise self.not_supported(f"Memory {slot}")
        return self._app.memory_keys[slot - 1]

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        if self._smart_remote:
            raise self.not_supported("Program memory slot")
        mask = self._memory_number(memory_num)
        link = self._live()
        if link.pending_release:
            raise invalid("okin_gateway_release_pending")
        lock_icon = self._app.save_lock_icon
        if lock_icon is not None and link.icons.get(lock_icon) == "red":
            raise invalid("okin_gateway_save_locked")
        cancel = self._coordinator.cancel_command
        sequence = (profile.ARM_MASK,) * profile.ARM_TICKS + (mask,) * profile.SAVE_TICKS
        async with self.releasing(lambda: self._release(link)):
            try:
                for tick, word in enumerate(sequence):
                    if cancel.is_set():
                        note_frame_skipped()
                        return
                    submitted = await self._write(
                        link, word, cancel, owns_release=tick >= profile.ARM_TICKS,
                    )
                    if submitted is None:
                        return
                    await self._wait(cancel, submitted + _INTERVAL)
            except _CommandEnded:
                return
            link.pending_release = False

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        control = key.removeprefix("preset_")
        if key != control and control.startswith("memory_") and control in self._controls:
            return ControllerHoldSpec(control)
        return None

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        if self._app is profile.RUF_BETTEN_MOTOR:
            return ()
        if self._smart_remote:
            return (
                ControllerButtonSpec(
                    key="memory_save_key", name="Memory save key",
                    press_fn=lambda c: require_controller(c, OkinGatewayAppController)._press_key(profile.BICOFLEX_SAVE),
                    translation_key="memory_save_key", requires_confirmation=True, enforce_confirmation=True,
                    cancel_movement=False, scheduler_resource="configuration", combine_sides=False,
                ),
                ControllerButtonSpec(
                    key="pocket_light", name="Pocket light",
                    press_fn=lambda c: require_controller(c, OkinGatewayAppController)._press_key(profile.BICOFLEX_POCKET_LIGHT),
                    translation_key="pocket_light", cancel_movement=False, combine_sides=False,
                    card=CARD_LIGHTING,
                ),
            )
        memory_saves = tuple(
            ControllerButtonSpec(
                key=f"program_memory_{slot}", name=f"Save memory {slot}",
                press_fn=lambda c, n=slot: c.program_memory_confirmed(n),
                translation_key=f"program_memory_{slot}",
                enforce_confirmation=True, scheduler_resource="configuration", combine_sides=False,
                card=memory_card(slot, save=True),
            )
            for slot in range(1, self.memory_slot_count + 1)
        )
        accessory_presses = tuple(
            ControllerButtonSpec(
                key=key, name=name,
                press_fn=lambda c, icon_id=icon_id: require_controller(c, OkinGatewayAppController)._press_icon(icon_id),
                cancel_movement=False, combine_sides=False, entity_registry_enabled_default=False,
            )
            for key, name, icon_id in (
                ("toggle_sync", "Synchronization", 13),
                ("toggle_outlet", "Outlet", 14),
                ("toggle_child_lock", "Child lock", 25),
            )
        )
        if self._app.shortcut_no_release is None:
            return (*memory_saves, *accessory_presses)
        sync_shortcut = ControllerButtonSpec(
            key=_SYNC_SHORTCUT, name="Synchronization shortcut",
            press_fn=lambda c: c.hold_control(_SYNC_SHORTCUT, profile.REFRESH_MS),
            hold=ControllerHoldSpec(_SYNC_SHORTCUT),
            cancel_movement=False, combine_sides=False, entity_registry_enabled_default=False,
        )
        return (*memory_saves, *accessory_presses, sync_shortcut)

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        if not self._app.status_sensors:
            return ()
        return tuple(
            ControllerStateBinarySensorSpec(str(key), str(key), key, icon)
            for key, icon in STATUS.values()
        )

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.memory_slot_count + 1)) if self.supports_memory_programming else frozenset()

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        def spec(motor: str) -> MotorControlSpec:
            up, down = f"{motor}_up", f"{motor}_down"
            own = f"motor:{motor}" in self.execution.concurrent
            return MotorControlSpec(
                key=motor, translation_key="combined_movement" if motor == "combined" else motor,
                open_fn=lambda c: require_controller(c, OkinGatewayAppController)._tap(up),
                close_fn=lambda c: require_controller(c, OkinGatewayAppController)._tap(down),
                stop_fn=lambda c: c.stop_all(),
                timed_move_fn=lambda c, raising, ms: c.hold_control(up if raising else down, ms),
                scheduler_resource=f"motor:{motor}" if own else "*",
                hold=ControllerMotorHoldSpec(
                    up, down, stop_scope="motor" if own else "side",
                    press_hold_ms=None if self._smart_remote else _RECALL_MS,
                ),
            )
        return tuple(spec(motor) for motor in (*self._layout.motors, "combined"))


async def build_controller(ctx: BuildContext) -> OkinGatewayAppController:
    """Allow only an explicit, matching app, layout and owner-confirmed address."""
    app = profile.PROFILES[ctx.bed_type]
    address = ctx.coordinator.address
    variant = ctx.variant
    if (
        variant is None or variant not in app.layouts
        or ctx.data.get(CONF_OKIN_GATEWAY_RECEIVER)
        != profile.receiver_confirmation(ctx.bed_type, variant, address)
    ):
        raise BedNotConnectedError(RECEIVER_ERROR)
    return OkinGatewayAppController(ctx.coordinator, app, app.layouts[variant], address.upper())
