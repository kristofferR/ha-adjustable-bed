"""Ordinary BLE controls for OKIN smart remote 2.1 (de.dewertokin.okinremote.bts)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, cast

from aioesphomeapi.core import BluetoothGATTAPIError
from bleak import BleakClient
from bleak.exc import BleakError
from bleak_retry_connector import establish_connection

from ..address_lock import ReentrantAddressLock, async_get_connect_lock
from ..bluetooth_freshness import async_wait_for_advertisement
from ..bluetooth_transport import (
    async_path_for_source,
    async_prepare_fresh_proxy_gatt,
    client_source,
    client_uses_hci_management,
    esphome_backend,
    require_fresh_proxy_reconnect,
)
from ..card import CARD_MASSAGE, CARD_PRESET_SAVE, CARD_UTILITY
from ..codec import okin_nframe as codec
from ..command_scheduler import (
    capture_caller_cancellation,
    current_command_context,
    note_frame_skipped,
    note_frame_written,
    note_write_not_counted,
)
from ..const import (
    ADAPTER_AUTO,
    CONF_OKIN_REMOTE_BTS_RECEIVER,
    CONF_PREFERRED_ADAPTER,
    CONF_PROTOCOL_VARIANT,
    DEVICE_INFO_READ_TIMEOUT,
)
from ..errors import BedNotConnectedError, failed, invalid
from ..execution import HOLD_CEILING_MS, STREAM_HOLD, ExecutionCapabilities
from ..profiles import okin_remote_bts as app
from .base import BedController, require_controller
from .bluez_write import native_bluez_backend, write_bluez_with_admission
from .cancellation import settled
from .entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    MotorControlSpec,
)
from .gatt_write import GattWriteDeadlineExpired

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.service import BleakGATTService, BleakGATTServiceCollection
    from bleak_esphome.backend.client import ESPHomeClient
    from dbus_fast.aio import MessageBus
    from habluetooth.channels.att import ATTClient
    from habluetooth.channels.l2cap import L2CAPSocket
    from habluetooth.client_mgmt import HaMgmtClient

    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext
    from .lifecycle import ControllerSession

_INTERVAL = app.REFRESH_MS / 1000
_WRITE_TIMEOUT = 1.0
_RECEIVER_ERROR = "okin_remote_bts_receiver"
_STOP_UNCONFIRMED = "okin_remote_bts_stop_unconfirmed"
_WRITE_UNCONFIRMED = "okin_remote_bts_write_unconfirmed"
_ROLES_ERROR = "okin_remote_bts_gatt"


@dataclass(frozen=True, slots=True)
class Writer:
    characteristic: BleakGATTCharacteristic
    response: bool


@dataclass(frozen=True, slots=True)
class Roles:
    control: Writer
    led: BleakGATTCharacteristic
    compact: bool
    css: tuple[Writer, BleakGATTCharacteristic] | None
    information: tuple[tuple[str, BleakGATTCharacteristic], ...]


def require_peer(client: BleakClient, address: str) -> None:
    """Verify the actual receiver before inspecting or changing its GATT cache."""
    if not client.is_connected or client.address.casefold() != address.casefold():
        raise BedNotConnectedError(_RECEIVER_ERROR)
    for peer in (getattr(client, "_connected_device", None), getattr(client, "_backend", None)):
        actual = getattr(peer, "address", None)
        if isinstance(actual, str) and actual.casefold() != address.casefold():
            raise BedNotConnectedError(_RECEIVER_ERROR)
    if (proxy := esphome_backend(client)) is not None and (
        proxy._address_as_int != int(address.replace(":", ""), 16)
        or not proxy._source or client_source(client) not in (None, proxy._source)
    ):
        raise BedNotConnectedError(_RECEIVER_ERROR)


@dataclass(frozen=True, slots=True)
class _Gatt:
    table: BleakGATTServiceCollection

    def service(self, uuid: str) -> BleakGATTService | None:
        matches = [item for item in self.table if item.uuid.casefold() == uuid]
        if len(matches) > 1:
            raise BedNotConnectedError(_ROLES_ERROR)
        return matches[0] if matches else None

    def characteristic(self, parent: BleakGATTService, uuid: str) -> BleakGATTCharacteristic | None:
        matches = [item for item in parent.characteristics if item.uuid.casefold() == uuid]
        if not matches:
            return None
        char = matches[0]
        if (
            len(matches) != 1 or char.service_handle != parent.handle
            or char.service_uuid.casefold() != parent.uuid.casefold()
            or self.table.get_characteristic(char.handle) is not char
        ):
            raise BedNotConnectedError(_ROLES_ERROR)
        return char

    def writer(self, parent: BleakGATTService, uuid: str) -> Writer | None:
        if (char := self.characteristic(parent, uuid)) is None:
            return None
        # The app leaves the write type to Android. HA uses a declared ATT mode.
        if "write" in char.properties:
            return Writer(char, True)
        if "write-without-response" in char.properties:
            return Writer(char, False)
        return None

    def channels(self, parent: BleakGATTService, tx: str, rx: str) -> tuple[Writer, BleakGATTCharacteristic]:
        write, notify = self.writer(parent, tx), self.characteristic(parent, rx)
        if write is None or notify is None or "notify" not in notify.properties:
            raise BedNotConnectedError(_ROLES_ERROR)
        return write, notify


def select_roles(client: BleakClient, address: str) -> Roles:
    """Resolve the control session's characteristic instances within their services."""
    require_peer(client, address)
    gatt = _Gatt(client.services)
    if (control := gatt.service(codec.SERVICE_UUID)) is None:
        raise BedNotConnectedError(_ROLES_ERROR)
    write, led = gatt.channels(control, codec.WRITE_UUID, codec.STATUS_UUID)
    compact = gatt.characteristic(control, codec.REVISION_SELECTOR_UUID) is not None
    css = None
    if (settings := gatt.service(app.CSS_SERVICE)) is not None:
        css = gatt.channels(settings, codec.SETTINGS_WRITE_UUID, codec.SETTINGS_NOTIFY_UUID)
    info = []
    if (dis := gatt.service(app.DIS_SERVICE)) is not None:
        for uuid, field_name in app.DIS_ROLES.items():
            if (char := gatt.characteristic(dis, uuid)) is not None and "read" in char.properties:
                info.append((field_name, char))
    return Roles(write, led, compact, css, tuple(info))


def _name_role(client: BleakClient, address: str) -> tuple[Writer | None, bool]:
    require_peer(client, address)
    gatt = _Gatt(client.services)
    if (css := gatt.service(app.CSS_SERVICE)) is not None:
        return gatt.writer(css, codec.SETTINGS_WRITE_UUID), True
    if (plain := gatt.service(app.NAME_SERVICE)) is not None:
        return gatt.writer(plain, app.NAME_WRITE), False
    return None, False


def _proxy_disconnect_confirmation(
    client: BleakClient, proxy: ESPHomeClient,
) -> Callable[[], Coroutine[object, object, None]]:
    """Keep the original proxy peer even after the wrapper reports a local drop."""
    api, peer, source = proxy._client, proxy._address_as_int, proxy._source

    def same_backend() -> bool:
        return proxy._client is api and proxy._address_as_int == peer and proxy._source == source

    async def confirm_disconnect() -> None:
        # The wrapper may have detached after a drop. The original backend
        # still owns the API disconnect reply for this receiver.
        attached, current_route = getattr(client, "_backend", None), client_source(client)
        if attached not in (None, proxy) or current_route not in (None, source) or not same_backend():
            raise BedNotConnectedError(_WRITE_UNCONFIRMED)

        def same_route() -> bool:
            return (
                getattr(client, "_backend", None) is attached
                and client_source(client) == current_route and same_backend()
            )

        try:
            async with asyncio.timeout(_WRITE_TIMEOUT):
                await proxy.disconnect()
            if proxy.is_connected or not same_route():
                raise BedNotConnectedError(_WRITE_UNCONFIRMED)
        finally:
            if same_route():
                if (untrack := getattr(client, "_untrack_if_down", None)) is not None:
                    untrack()

    return confirm_disconnect


async def _write_proxy_response(
    client: BleakClient, proxy: ESPHomeClient, lock: ReentrantAddressLock,
    char: BleakGATTCharacteristic, payload: bytes, expires: float, *,
    admit: Callable[[], None], on_submit: Callable[[], None] | None,
    owner: asyncio.Task[object] | None,
) -> None:
    """Keep the address and handle's waiter until reply or original-link teardown."""
    api, peer, source = proxy._client, proxy._address_as_int, proxy._source
    route = client_source(client)
    confirm_disconnect = _proxy_disconnect_confirmation(client, proxy)

    def same_link() -> bool:
        return (
            esphome_backend(client) is proxy and client_source(client) == route
            and proxy._client is api and proxy._address_as_int == peer and proxy._source == source
        )

    admit()
    if not same_link() or not lock.reserve_proxy_write(confirm_disconnect, caller=owner):
        raise BedNotConnectedError(_WRITE_UNCONFIRMED)
    replied = True
    try:
        if on_submit is not None:
            on_submit()
        replied = False
        try:
            async with asyncio.timeout_at(expires):
                await client.write_gatt_char(char, payload, response=True)
                note_write_not_counted()  # The enclosing operation owns delivery accounting.
        except BleakError as err:
            cause = err.__cause__
            replied = (
                isinstance(cause, BluetoothGATTAPIError) and cause.error.error > 0
                and cause.error.address == peer and cause.error.handle == char.handle and same_link()
            )
            if replied:
                raise
            raise BedNotConnectedError(_WRITE_UNCONFIRMED) from err
        except (Exception, asyncio.CancelledError) as err:
            raise BedNotConnectedError(_WRITE_UNCONFIRMED) from err
        if not same_link() or not client.is_connected or asyncio.get_running_loop().time() >= expires:
            raise BedNotConnectedError(_WRITE_UNCONFIRMED)
        replied = True
    finally:
        lock.finish_proxy_write(confirm_disconnect, settled=replied)


@dataclass(frozen=True, slots=True)
class _ManagementLink:
    backend: HaMgmtClient
    att: ATTClient
    socket: L2CAPSocket | None

    def is_current(self, client: BleakClient) -> bool:
        return (
            client._backend is self.backend and self.backend._att is self.att
            and self.backend._sock is self.socket
        )


async def _write_management(
    client: BleakClient, management: _ManagementLink, char: BleakGATTCharacteristic,
    payload: bytes, *, response: bool, admit: Callable[[], None], on_submit: Callable[[], None],
) -> None:
    """Recheck admission on each ATT submit, including the codec's security retry."""
    from habluetooth.channels.att import ATT_WRITE_CMD, ATT_WRITE_REQ

    att = management.att
    send = att._send
    task = asyncio.current_task()
    pdu = bytes([ATT_WRITE_REQ if response else ATT_WRITE_CMD]) + char.handle.to_bytes(2, "little") + payload

    async def admitted_send(data: bytes) -> None:
        if asyncio.current_task() is task and data == pdu:
            admit()
            on_submit()
        await send(data)

    # Keep HA's normal ATT transaction lock, reply handling and encryption.
    # Only this operation's PDU is guarded. Indication confirms still pass through.
    att._send = admitted_send
    try:
        await client.write_gatt_char(char, payload, response=response)
        note_write_not_counted()  # The enclosing GATT write records delivery.
    finally:
        if att._send is admitted_send:
            att._send = send


@dataclass(slots=True)
class _Link:
    session: ControllerSession
    client: BleakClient
    services: BleakGATTServiceCollection
    roles: Roles
    native_backend: BleakClientBlueZDBus | None
    native_bus: MessageBus | None
    proxy: ESPHomeClient | None
    management: _ManagementLink | None
    subscribed: list[BleakGATTCharacteristic] = field(default_factory=list)
    information: dict[str, str] = field(default_factory=dict)
    led: codec.SmartRemoteLed | None = None
    css_range: int | None = None
    ready: bool = False
    release_ticks: int = 0
    next_tick: float = 0.0
    unconfirmed: BedNotConnectedError | None = None

    def frame(self, mask: int) -> bytes:
        return codec.frame(mask) if self.roles.compact else codec.gateway_frame(mask)


class _HoldEnded(Exception):
    """The held key is no longer admitted when its next write reaches dispatch."""


class OkinSmartRemoteController(BedController):
    """Use one selected layout and serialize held keys and their release."""

    def __init__(self, coordinator: AdjustableBedCoordinator, layout: app.Layout) -> None:
        super().__init__(coordinator)
        self._layout = layout
        self._controls = layout.controls
        self._link: _Link | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.WRITE_UUID

    @property
    def execution(self) -> ExecutionCapabilities:
        return STREAM_HOLD

    @property
    def commands_share_timer(self) -> bool:
        return True

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def restore_notifications_after_cancel(self) -> bool:
        return False

    @property
    def startup_verifies_control_access(self) -> bool:
        return False

    @property
    def requires_connection_reset(self) -> bool:
        return self._link is not None and self._link.unconfirmed is not None

    def _require_current(self, link: _Link) -> None:
        if link.unconfirmed is not None:
            raise link.unconfirmed
        if (
            self._link is not link or self.client is not link.client or not link.session.is_current()
            or not link.client.is_connected or link.client.services is not link.services
            or native_bluez_backend(link.client) is not link.native_backend
            or esphome_backend(link.client) is not link.proxy
            or (link.native_backend is not None and link.native_backend._bus is not link.native_bus)
            or (link.management is not None and not link.management.is_current(link.client))
        ):
            raise BedNotConnectedError()
        require_peer(link.client, link.session.address)

    def _live(self) -> _Link:
        link = self._link
        if link is None or not link.ready:
            raise BedNotConnectedError()
        self._require_current(link)
        return link

    async def async_on_connect(self, session: ControllerSession) -> None:
        self.on_disconnect()
        if session.client is None or session.address.casefold() != self._coordinator.address.casefold():
            raise BedNotConnectedError(_RECEIVER_ERROR)
        client = session.client
        roles = select_roles(client, session.address)
        backend = native_bluez_backend(client)
        management = None
        if client_uses_hci_management(client):
            mgmt = cast("HaMgmtClient", client._backend)
            management = _ManagementLink(mgmt, mgmt._codec(), mgmt._sock)
        link = self._link = _Link(
            session, client, client.services, roles, backend, backend._bus if backend else None, esphome_backend(client),
            management,
        )
        try:
            async with asyncio.timeout(DEVICE_INFO_READ_TIMEOUT):
                if roles.css is not None:
                    writer, notify = roles.css
                    await self._subscribe(link, notify, css=True)
                    await self._write(link, writer, codec.SETTINGS_INIT, asyncio.Event(), track=False)
                await self._subscribe(link, roles.led, css=False)
            async with self._ble_lock:
                # The app's first read is submitted before it removes the queue head.
                for name, char in (*roles.information[:1], *roles.information):
                    self._require_current(link)
                    try:
                        async with asyncio.timeout(_WRITE_TIMEOUT):
                            data = await client.read_gatt_char(char)
                    except (BleakError, TimeoutError):
                        continue
                    self._require_current(link)
                    if name != "serial":
                        link.information[name] = bytes(data).decode("utf-8", errors="replace")
            session.store_device_info(link.information.get("manufacturer"), link.information.get("model"))
            self._require_current(link)
            link.ready = True
        except BaseException:
            if self._link is link:
                self.on_disconnect()
            raise

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    async def _subscribe(self, link: _Link, char: BleakGATTCharacteristic, *, css: bool) -> None:
        def receive(sender: BleakGATTCharacteristic, payload: bytearray) -> None:
            if sender is not char or char not in link.subscribed:
                return
            try:
                self._require_current(link)
            except BedNotConnectedError:
                return
            data = bytes(payload)
            if css:
                if (value := codec.parse_smart_remote_range(data)) is not None:
                    link.css_range = value
            else:
                self.forward_raw_notification(char.uuid, data)
                if (led := (link.led or codec.SmartRemoteLed()).update(data, compact=link.roles.compact)) is not None:
                    link.led = led

        async with self._ble_lock:
            self._require_current(link)
            link.subscribed.append(char)
            await link.client.start_notify(char, receive)
            self._require_current(link)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        self._live()

    async def stop_notify(self) -> None:
        link = self._link
        if link is None:
            return
        try:
            async with self._ble_lock, asyncio.timeout(DEVICE_INFO_READ_TIMEOUT):
                for char in reversed(link.subscribed):
                    self._require_current(link)
                    await link.client.stop_notify(char)
        finally:
            if self._link is link:
                self.on_disconnect()

    def on_disconnect(self) -> None:
        self._link = None

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        try:
            link = self._live()
        except BedNotConnectedError:
            return {}
        result: dict[str, object] = {
            "frame_format": "compact" if link.roles.compact else "legacy",
            "device_information": dict(link.information),
        }
        if link.led is not None:
            visible = {**self._controls, **({"save_memory": app.SAVE_MEMORY} if self._layout.save else {})}
            result["app_indicators"] = {
                key: bool(link.led.mask & mask)
                for key, mask in app.LED_MASKS.items()
                if key in visible or key == "movement"
            }
            if self._layout.massage and link.led.status is not None:
                result["massage_indicator_status"] = link.led.status
        if link.css_range is not None:
            result["css_range"] = link.css_range
        return result

    def _mark_unconfirmed(self, link: _Link) -> BedNotConnectedError:
        if link.unconfirmed is None:
            link.unconfirmed = BedNotConnectedError(_STOP_UNCONFIRMED)
        if (context := current_command_context()) is not None:
            context.hold_cleanup_error = link.unconfirmed
        return link.unconfirmed

    async def _write(
        self, link: _Link, writer: Writer, payload: bytes, cancel: asyncio.Event, *,
        track: bool, on_submit: Callable[[], None] | None = None,
        admit_until: float | None = None, settle_until: float | None = None,
    ) -> bool:
        self._require_current(link)
        char = writer.characteristic
        loop = asyncio.get_running_loop()
        lane_deadline = min(admit_until if admit_until is not None else float("inf"), loop.time() + _WRITE_TIMEOUT)
        lane_timeout = asyncio.timeout_at(lane_deadline)
        owner = asyncio.current_task()
        submitted = False
        lane_waiter = None

        async def stop_waiting_for_lane() -> None:
            await cancel.wait()
            if not lane_timeout.expired():
                lane_timeout.reschedule(loop.time())

        def admit() -> None:
            self._require_current(link)
            if link.services.get_characteristic(char.handle) is not char:
                raise BedNotConnectedError()
            if cancel.is_set():
                note_frame_skipped()
                raise _HoldEnded
            if admit_until is not None and loop.time() >= admit_until:
                raise GattWriteDeadlineExpired

        def lane_acquired() -> None:
            admit()
            if lane_waiter is not None:
                lane_waiter.cancel()
            lane_timeout.reschedule(None)

        def mark_submitted() -> None:
            nonlocal submitted
            if on_submit is not None:
                on_submit()
            submitted = True

        async def dispatch(data: bytes) -> None:
            admit()
            expires = loop.time() + _WRITE_TIMEOUT
            if settle_until is not None:
                expires = min(expires, settle_until)
            if expires <= loop.time():
                raise GattWriteDeadlineExpired
            try:
                if link.proxy is not None and writer.response:
                    await _write_proxy_response(
                        link.client, link.proxy, async_get_connect_lock(link.session.hass, link.session.address),
                        char, data, expires, admit=admit, on_submit=mark_submitted, owner=owner,
                    )
                else:
                    async with asyncio.timeout_at(expires):
                        if link.native_backend is not None:
                            await write_bluez_with_admission(
                                link.client, link.native_backend, char, data, response=writer.response,
                                admit=admit, on_submit=mark_submitted, track_command_write=track,
                            )
                        elif link.management is not None:
                            await _write_management(
                                link.client, link.management, char, data, response=writer.response,
                                admit=admit, on_submit=mark_submitted,
                            )
                        else:
                            mark_submitted()
                            await link.client.write_gatt_char(char, data, response=writer.response)
                            note_write_not_counted()  # The shared GATT writer marks delivery.
                    if loop.time() >= expires:
                        raise TimeoutError
            except GattWriteDeadlineExpired:
                raise
            except (TimeoutError, BedNotConnectedError) as error:
                if submitted and writer is link.roles.control:
                    raise self._mark_unconfirmed(link) from error
                raise

        try:
            async with lane_timeout:
                if on_submit is not None:
                    # The scheduler sets this at the latest lease deadline.
                    # It stops lane admission without cancelling a dispatched write.
                    lane_waiter = asyncio.create_task(stop_waiting_for_lane())
                await self._write_gatt_with_retry(
                    char.uuid, payload, cancel_event=cancel, response=writer.response, characteristic=char,
                    expected_client=link.client, before_write=lane_acquired, write_operation=dispatch,
                    settle_write=True, track_command_write=track,
                )
        except TimeoutError as error:
            if lane_timeout.expired():
                raise GattWriteDeadlineExpired from error
            raise
        finally:
            if lane_waiter is not None:
                lane_waiter.cancel()
        return submitted

    @staticmethod
    async def _wait(cancel: asyncio.Event, until: float) -> None:
        try:
            async with asyncio.timeout_at(until):
                await cancel.wait()
        except TimeoutError:
            pass

    async def _release(self, link: _Link) -> None:
        if not link.release_ticks:
            return
        fresh = asyncio.Event()
        loop = asyncio.get_running_loop()
        neutral = link.frame(0)
        deadline = loop.time() + link.release_ticks * _INTERVAL + _WRITE_TIMEOUT
        failure: BleakError | None = None
        sent = False
        try:
            for tick in range(link.release_ticks + 1):
                if tick:
                    await self._wait(fresh, min(link.next_tick, deadline))
                    link.next_tick = loop.time() + _INTERVAL
                try:
                    sent_now = await self._write(
                        link, link.roles.control, neutral, fresh, track=False,
                        admit_until=deadline, settle_until=deadline,
                    )
                    sent |= sent_now
                except BleakError as error:
                    failure = error
            self._require_current(link)
            if not sent:
                raise failure or BedNotConnectedError()
        except (BleakError, ConnectionError, TimeoutError) as error:
            unconfirmed = self._mark_unconfirmed(link)
            if unconfirmed is error:
                raise
            raise unconfirmed from error
        link.release_ticks = 0
        if (context := current_command_context()) is not None:
            context.cleanup_stop_sent = True

    async def _hold(self, mask: int, duration_ms: int, cancel: asyncio.Event) -> None:
        link = self._live()
        if link.release_ticks:
            raise invalid("okin_remote_bts_release_pending")
        loop = asyncio.get_running_loop()
        end = loop.time() + duration_ms / 1000
        frame = link.frame(mask)
        caller_is_cancelling = capture_caller_cancellation()
        context = current_command_context()

        def active(now: float) -> bool:
            return (
                now < end and not cancel.is_set() and not caller_is_cancelling()
                and (context is None or (
                    (context.hold_deadline is None or now < context.hold_deadline)
                    and (context.caller_is_cancelling is None or not context.caller_is_cancelling())
                ))
            )

        def submit(*, timer_tick: bool) -> None:
            now = loop.time()
            if not active(now):
                note_frame_skipped()
                raise _HoldEnded
            link.release_ticks = app.RELEASE_TICKS if timer_tick else app.RELEASE_TICKS + 1
            link.next_tick = now + _INTERVAL if timer_tick else now
            if context is not None:
                context.hold_owns_release = True

        async with self.releasing(lambda: self._release(link)):
            try:
                await self._write(
                    link, link.roles.control, frame, cancel, track=True,
                    on_submit=lambda: submit(timer_tick=False), admit_until=end,
                )
                while link.release_ticks and active(loop.time()):
                    await self._wait(cancel, min(end, link.next_tick))
                    if not active(loop.time()):
                        break
                    await self._write(
                        link, link.roles.control, frame, cancel, track=True,
                        on_submit=lambda: submit(timer_tick=True), admit_until=end,
                    )
            except _HoldEnded:
                return
            except GattWriteDeadlineExpired:
                note_frame_skipped()
                return

    async def stop_all(self) -> None:
        link = self._live()
        if link.release_ticks:
            await settled(self._release(link))
        else:
            context = current_command_context()
            if context is not None and any(
                owner.cleanup_stop_sent for owner in context.preempted_contexts
            ):
                return
            deadline = asyncio.get_running_loop().time() + _WRITE_TIMEOUT
            try:
                await self._write(
                    link, link.roles.control, link.frame(0), asyncio.Event(), track=True,
                    admit_until=deadline, settle_until=deadline,
                )
                self._require_current(link)
            except (BleakError, ConnectionError, TimeoutError) as error:
                unconfirmed = self._mark_unconfirmed(link)
                if unconfirmed is error:
                    raise
                raise unconfirmed from error

    move_back_stop = move_legs_stop = move_head_stop = move_feet_stop = stop_all

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(self._controls)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self._controls:
            raise invalid("okin_remote_bts_hold")
        if type(duration_ms) is not int or not 1 <= duration_ms <= HOLD_CEILING_MS:
            raise invalid("okin_gateway_hold_duration", limit=HOLD_CEILING_MS)

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        await self._hold(self._controls[control], duration_ms, self._coordinator.cancel_command)

    async def write_command(
        self, command: bytes, repeat_count: int = 1, repeat_delay_ms: int = app.REFRESH_MS,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        link = self._live()
        if command == link.frame(0):
            await self.stop_all()
            return
        for control, mask in self._controls.items():
            if command == link.frame(mask):
                duration = repeat_count * app.REFRESH_MS
                self.validate_hold_control(control, duration)
                await self._hold(mask, duration, cancel_event or self._coordinator.cancel_command)
                return
        raise invalid("okin_remote_bts_hold")

    async def _tap(self, control: str) -> None:
        await self.hold_control(control, app.REFRESH_MS)

    async def _move(self, axis: str, direction: str) -> None:
        duration = min(app.REFRESH_MS * self.motor_pulse_settings()[0], HOLD_CEILING_MS)
        await self.hold_control(f"{axis}_{direction}", self.leased_hold_ms(duration))

    async def move_back_up(self) -> None:
        await self._move("back", "up")

    async def move_back_down(self) -> None:
        await self._move("back", "down")

    async def move_legs_up(self) -> None:
        await self._move("legs", "up")

    async def move_legs_down(self) -> None:
        await self._move("legs", "down")

    async def move_head_up(self) -> None:
        await self._move("head", "up")

    async def move_head_down(self) -> None:
        await self._move("head", "down")

    async def move_feet_up(self) -> None:
        await self._move("feet", "up")

    async def move_feet_down(self) -> None:
        await self._move("feet", "down")

    @property
    def supports_preset_flat(self) -> bool:
        return self._layout.flat

    async def preset_flat(self) -> None:
        await self._tap("flat")

    @property
    def supports_memory_presets(self) -> bool:
        return self.memory_slot_count > 0

    @property
    def memory_slot_count(self) -> int:
        return self._layout.slots

    @property
    def supports_held_memory_recall(self) -> bool:
        return self.supports_memory_presets

    def supports_memory_recall_duration(self, slot: int) -> bool:
        return self.is_memory_slot_recallable(slot)

    async def preset_memory(self, memory_num: int) -> None:
        await self._tap(f"memory_{memory_num}")

    async def recall_memory(self, slot: int, *, hold_ms: int) -> None:
        await self.hold_control(f"memory_{slot}", hold_ms)

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported("Saving to a specific memory slot")

    @property
    def supports_lights(self) -> bool:
        return self._layout.light

    @property
    def supports_massage(self) -> bool:
        return self._layout.massage

    @property
    def supports_light_toggle_control(self) -> bool:
        return self._layout.light

    @property
    def exposes_assumed_toggle_light(self) -> bool:
        return False

    async def lights_toggle(self) -> None:
        await self._tap("light")

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        control = "light" if key == "toggle_light" else key.removeprefix("preset_")
        if key != control and control in self._controls:
            return ControllerHoldSpec(control)
        return None

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        def spec(axis: str) -> MotorControlSpec:
            up, down = f"{axis}_up", f"{axis}_down"
            return MotorControlSpec(
                key=axis, translation_key="combined_movement" if axis == "combined" else axis,
                open_fn=lambda c: require_controller(c, OkinSmartRemoteController)._move(axis, "up"),
                close_fn=lambda c: require_controller(c, OkinSmartRemoteController)._move(axis, "down"),
                stop_fn=lambda c: c.stop_all(),
                timed_move_fn=lambda c, raising, ms: c.hold_control(up if raising else down, ms),
                hold=ControllerMotorHoldSpec(up, down, stop_scope="side"),
            )
        return tuple(spec(axis) for axis in self._layout.motors)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        actions = [
            ControllerButtonSpec(
                key=f"okin_remote_bts_{control}", name=label, translation_key=f"okin_remote_bts_{control}",
                press_fn=lambda c, key=control: require_controller(c, OkinSmartRemoteController)._tap(key),
                hold=ControllerHoldSpec(control), card=CARD_MASSAGE if massage else CARD_UTILITY,
                combine_sides=False, entity_registry_enabled_default=massage,
            )
            for control, label, massage in (
                ("massage_mode_1", "Massage mode 1", True),
                ("massage_mode_2", "Massage mode 2", True),
                ("massage_mode_3", "Massage mode 3", True),
                ("massage_off", "Massage off", True),
                ("massage_head_up", "Increase head massage", True),
                ("massage_head_down", "Decrease head massage", True),
                ("massage_foot_up", "Increase foot massage", True),
                ("massage_foot_down", "Decrease foot massage", True),
                ("massage_toggle", "Toggle massage", True),
                ("massage_wave", "Wave massage", True),
                ("sync", "Toggle synchronization", False),
                ("outlet", "Toggle outlet", False),
                ("lock", "Toggle control lock", False),
            )
            if control in self._controls
        ]
        if self._layout.save:
            actions.append(ControllerButtonSpec(
                key="save_memory", name="Save memory", translation_key="okin_remote_bts_save_memory",
                press_fn=lambda c: require_controller(c, OkinSmartRemoteController)._save_memory(),
                enforce_confirmation=True, requires_confirmation=True, combine_sides=False, card=CARD_PRESET_SAVE,
            ))
        return tuple(actions)

    async def _save_memory(self) -> None:
        if not self._layout.save:
            raise self.not_supported("Save memory")
        await self._hold(app.SAVE_MEMORY, app.REFRESH_MS, self._coordinator.cancel_command)


async def build_controller(ctx: BuildContext) -> OkinSmartRemoteController:
    if (
        ctx.variant is None or (layout := app.LAYOUTS.get(ctx.variant)) is None
        or str(ctx.data.get(CONF_OKIN_REMOTE_BTS_RECEIVER, "")).casefold() != ctx.coordinator.address.casefold()
    ):
        raise BedNotConnectedError(_RECEIVER_ERROR)
    return OkinSmartRemoteController(ctx.coordinator, layout)


async def async_rename_receiver(coordinator: AdjustableBedCoordinator, name: str) -> None:
    """Use a fresh settings connection while the normal command link is released."""
    address = coordinator.address
    data = coordinator.entry.data
    if (
        str(data.get(CONF_OKIN_REMOTE_BTS_RECEIVER, "")).casefold() != address.casefold()
        or data.get(CONF_PROTOCOL_VARIANT) not in app.LAYOUTS
    ):
        raise BedNotConnectedError(_RECEIVER_ERROR)
    try:
        plain = codec.smart_remote_name(name, css=False)
    except ValueError as error:
        raise invalid("okin_remote_bts_name", limit=20) from error

    source = data.get(CONF_PREFERRED_ADAPTER)
    try:
        async with coordinator.async_transport_operation("okin_smart_remote_rename"):
            _, device = await async_wait_for_advertisement(
                coordinator.hass, address, source=source if source != ADAPTER_AUTO else None,
            )
            if device is None or device.address.casefold() != address.casefold():
                raise BedNotConnectedError(_RECEIVER_ERROR)
            if device.name == name:
                return
            lock = async_get_connect_lock(coordinator.hass, address)

            async def connect() -> BleakClient:
                return await establish_connection(
                    BleakClient, device, address, max_attempts=1, use_services_cache=False,
                )

            client = await connect()
            proxy = esphome_backend(client)
            close_pending = True
            try:
                require_peer(client, address)
                path_source = client_source(client)
                path = async_path_for_source(coordinator.hass, path_source) if path_source else None
                if (proxy_source := await async_prepare_fresh_proxy_gatt(client, path)) is not None:
                    previous = client
                    close_pending = False
                    await _close_settings(previous, lock, proxy)
                    client = await connect()
                    proxy = esphome_backend(client)
                    close_pending = True
                    require_peer(client, address)
                    require_fresh_proxy_reconnect(client, previous, proxy_source)
                writer, css = _name_role(client, address)
                if writer is None:
                    raise invalid("device_rename_not_supported", device_name=coordinator.name)
                try:
                    payload = codec.smart_remote_name(name, css=True) if css else plain
                except ValueError as error:
                    raise invalid("okin_remote_bts_name", limit=18) from error
                char, table = writer.characteristic, client.services

                def admit() -> None:
                    require_peer(client, address)
                    if client.services is not table or table.get_characteristic(char.handle) is not char:
                        raise BedNotConnectedError(_ROLES_ERROR)

                # The private settings write stays out of command traces.
                if writer.response and proxy is not None:
                    await _write_proxy_response(
                        client, proxy, lock, char, payload, asyncio.get_running_loop().time() + _WRITE_TIMEOUT,
                        admit=admit, on_submit=None, owner=asyncio.current_task(),
                    )
                else:
                    admit()
                    async with asyncio.timeout(_WRITE_TIMEOUT):
                        await client.write_gatt_char(char, payload, response=writer.response)
                note_frame_written(None)
            finally:
                if close_pending:
                    await _close_settings(client, lock, proxy)
    except BedNotConnectedError:
        raise
    except (BleakError, TimeoutError, OSError) as error:
        raise failed("okin_remote_bts_rename_failed") from error


async def _close_settings(
    client: BleakClient, lock: ReentrantAddressLock, proxy: ESPHomeClient | None,
) -> None:
    if proxy is not None:
        if not lock.proxy_disconnect_pending:
            confirm = _proxy_disconnect_confirmation(client, proxy)
            if not lock.reserve_proxy_write(confirm, caller=asyncio.current_task()):
                raise BedNotConnectedError(_WRITE_UNCONFIRMED)
            # Even a completed write keeps the address until physical teardown.
            lock.finish_proxy_write(confirm, settled=False)
        await lock.async_confirm_proxy_disconnect()
        return
    if not client.is_connected:
        return

    async def disconnect() -> None:
        async with asyncio.timeout(_WRITE_TIMEOUT):
            await client.disconnect()
        if client.is_connected:
            raise failed("okin_remote_bts_rename_failed")

    try:
        await settled(disconnect())
    finally:
        if client.is_connected:
            lock.retain_setup_client(client)
