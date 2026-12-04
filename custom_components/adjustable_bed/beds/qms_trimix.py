"""Adjustable bed 8.0 (8) on the shared FFFF frame family."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError

from ..app_session import app_session
from ..bluetooth_transport import client_uses_esphome_proxy, client_uses_hci_management
from ..card import CARD_PRESETS
from ..command_scheduler import (
    capture_caller_cancellation,
    current_command_context,
    note_frame_skipped,
)
from ..const import CONF_PROTOCOL_VARIANT
from ..errors import BedNotConnectedError, invalid
from ..profiles.qms_trimix import APP_PACKAGE, APP_VERSION, LAYOUTS, QMS_TRIMIX, selection_errors
from .bedsense import CHARACTERISTIC, BedSenseController, BedSenseSession
from .bluez_write import native_bluez_backend, write_bluez_with_admission
from .catalog_buttons import PRESET_KEY

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..command_scheduler import CommandContext
    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext
    from .entity_specs import ControllerButtonSpec, ControllerStateSensorSpec
    from .lifecycle import ControllerSession

_WRITE_TIMEOUT: Final = 1.0
_PRESET_FRAMES: Final = frozenset(
    action.frame
    for key, action in QMS_TRIMIX.actions.items()
    if key in {"flat", "leg_relax", "music", "lumbar"} or key.startswith(("recall_", "builtin_"))
)


@dataclass(frozen=True, slots=True)
class Roles:
    write: BleakGATTCharacteristic
    read: tuple[BleakGATTCharacteristic, ...]
    notify: tuple[BleakGATTCharacteristic, ...]
    response: bool


def require_selection(data: Mapping[str, object], address: str) -> None:
    if selection_errors(data, address):
        raise BedNotConnectedError("qms_trimix_selection")


def select_roles(client: BleakClient, address: str) -> Roles:
    """Resolve exact live FFE1 object roles on the confirmed peer."""
    if not client.is_connected or client.address.casefold() != address.casefold():
        raise BedNotConnectedError("qms_trimix_receiver")
    table = client.services
    matches = [
        char
        for service in table
        for char in service.characteristics
        if char.uuid.lower() == CHARACTERISTIC
    ]
    if (
        not matches
        or len({char.handle for char in matches}) != len(matches)
        or any(table.get_characteristic(char.handle) is not char for char in matches)
    ):
        raise BedNotConnectedError("qms_trimix_receiver")
    write = matches[-1]
    read = tuple(char for char in matches if "read" in char.properties)
    notify = tuple(char for char in matches if "notify" in char.properties)
    if not read or not notify or not {"write", "write-without-response"}.intersection(write.properties):
        raise BedNotConnectedError("qms_trimix_receiver")
    # The Android wrapper leaves the mode to its stack. Prefer an acknowledged
    # write here. On BlueZ we fence native retries, while ESPHome sends a command
    # RPC immediately. HA's management backend can wait/retry past admission.
    response = "write" in write.properties
    if client_uses_hci_management(client) or (
        not response and native_bluez_backend(client) is None and not client_uses_esphome_proxy(client)
    ):
        raise BedNotConnectedError("qms_trimix_write_mode")
    return Roles(write, read, notify, response)


@dataclass(slots=True)
class _Link:
    client: BleakClient
    roles: Roles
    is_current: Callable[[], bool]
    subscribed: list[BleakGATTCharacteristic] = field(default_factory=list)
    ready: bool = False


class _WriteEnded(Exception):
    """A cancelled or expired operation reached the dispatch boundary."""


class QmsTrimixController(BedSenseController):
    """The signed app layouts with a fenced receiver session."""

    profile = QMS_TRIMIX

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        variant: str,
        session: BedSenseSession | None = None,
    ) -> None:
        super().__init__(coordinator, variant=variant, session=session)
        self._link: _Link | None = None

    def _select_layout(self, variant: str, device_name: str | None) -> int:
        return LAYOUTS[variant]

    def _button_name(self, key: str) -> str:
        return "Music position" if key == "music" else super()._button_name(key)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        """Expose the app's Music position with its other bed presets."""
        music_key = self._key("music")
        return tuple(
            replace(
                spec,
                card=CARD_PRESETS,
                translation_key=PRESET_KEY,
                translation_placeholders={"action": spec.name},
                entity_registry_enabled_default=True,
            )
            if spec.key == music_key else spec
            for spec in super().controller_button_specs
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return tuple(
            spec for spec in super().controller_state_sensor_specs
            if self.layout in (1, 2, 4, 5) or spec.key != self._key("circulation")
        )

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {**super().protocol_diagnostics, "app_package": APP_PACKAGE, "app_version": APP_VERSION}

    @property
    def requires_linked_live_readiness(self) -> bool:
        return True

    @property
    def paired_abort_requires_registered_stop(self) -> bool:
        return True

    def is_memory_slot_recallable(self, memory_num: int) -> bool:
        return memory_num != 1 and super().is_memory_slot_recallable(memory_num)

    def validate_memory_recall(self, memory_num: int) -> None:
        if memory_num == 1:
            raise invalid("qms_trimix_m1_recall")
        super().validate_memory_recall(memory_num)

    def _is_current(self, link: _Link) -> bool:
        return (
            self._link is link
            and self._coordinator.controller is self
            and self.client is link.client
            and link.is_current()
        )

    def _live(self, *, startup: bool = False) -> _Link:
        link = self._link
        if link is None or not self._is_current(link) or not (startup or link.ready):
            raise BedNotConnectedError("qms_trimix_receiver")
        return link

    async def async_validate_linked_readiness(self) -> None:
        self._live()

    async def async_on_connect(self, session: ControllerSession) -> None:
        self.on_disconnect()
        client = session.client
        if client is None or not session.is_current():
            raise BedNotConnectedError("qms_trimix_receiver")
        self._link = _Link(client, select_roles(client, session.address), session.is_current)
        await session.async_start_notify()

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._live(startup=True)
        if link.ready:
            return
        self._notify_callback = callback

        def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if self._is_current(link):
                self._notification(sender, data)

        async def query(frame: bytes) -> None:
            await self._send(link, frame, asyncio.Event(), startup=True)

        try:
            for characteristic in link.roles.notify:
                if not self._is_current(link):
                    raise BedNotConnectedError("qms_trimix_receiver")
                await link.client.start_notify(characteristic, receive)
                link.subscribed.append(characteristic)
            await asyncio.sleep(self.profile.read_delay_ms / 1000)
            for characteristic in link.roles.read:
                if not self._is_current(link):
                    raise BedNotConnectedError("qms_trimix_receiver")
                async with self._ble_lock:
                    data = await link.client.read_gatt_char(characteristic)
                if not self._is_current(link):
                    raise BedNotConnectedError("qms_trimix_receiver")
                self._parse(bytes(data), "read")
            await asyncio.sleep((self.profile.query_start_ms - self.profile.read_delay_ms) / 1000)
            await self._query_memory(initial_delay=False, send=query)
            if not self._is_current(link):
                raise BedNotConnectedError("qms_trimix_receiver")
            link.ready = True
        except BaseException:
            await self._stop_notifications(link)
            raise

    async def _stop_notifications(self, link: _Link) -> None:
        link.ready = False
        if self._link is link:
            self._notify_callback = None
        while link.subscribed and self._is_current(link):
            with suppress(BleakError, ConnectionError):
                await link.client.stop_notify(link.subscribed.pop())

    async def stop_notify(self) -> None:
        if self._link is not None:
            await self._stop_notifications(self._link)

    def on_disconnect(self) -> None:
        self._link = None
        self._notify_callback = None
        super().on_disconnect()

    async def _send(
        self,
        link: _Link,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        startup: bool = False,
        cleanup: bool = False,
        on_submit: Callable[[], None] | None = None,
        on_rejected: Callable[[], None] | None = None,
        on_write: Callable[[], None] | None = None,
    ) -> None:
        context = current_command_context()
        if context is not None and context.cancel_event is not cancel:
            context = None
        cancelling = capture_caller_cancellation()
        written = False

        def admit() -> None:
            if (
                not self._is_current(link) or not (startup or link.ready)
                or link.client.services.get_characteristic(link.roles.write.handle)
                is not link.roles.write
            ):
                raise BedNotConnectedError("qms_trimix_receiver")
            if (
                cancel.is_set()
                or cancelling()
                or (
                    context is not None and (
                        context.hold_deadline is not None
                        and asyncio.get_running_loop().time() >= context.hold_deadline
                        or context.caller_is_cancelling is not None and context.caller_is_cancelling()
                    )
                )
            ):
                raise _WriteEnded

        def submit() -> None:
            admit()
            if on_submit is not None:
                on_submit()

        def record() -> None:
            nonlocal written
            written = True
            if self._is_current(link):
                if on_write is not None:
                    on_write()
                self._parse(frame, "local_write")

        roles = link.roles
        backend = native_bluez_backend(link.client)

        async def write_native(outbound: bytes) -> None:
            assert backend is not None
            await write_bluez_with_admission(
                link.client, backend, roles.write, outbound, response=roles.response,
                admit=admit, on_submit=on_submit, on_rejected=on_rejected,
                disconnected_key="qms_trimix_receiver", track_command_write=False,
            )

        try:
            await self._write_gatt_with_retry(
                CHARACTERISTIC,
                frame,
                cancel_event=cancel,
                expected_client=link.client,
                characteristic=roles.write,
                response=roles.response,
                on_submit=submit if backend is None else None,
                write_operation=write_native if backend is not None else None,
                on_write=record,
                track_command_write=not startup and not cleanup,
                settle_write=True,
                write_timeout=_WRITE_TIMEOUT,
            )
        except _WriteEnded:
            if not startup and not cleanup:
                note_frame_skipped()
            raise asyncio.CancelledError from None
        if not written:
            raise asyncio.CancelledError
        if not self._is_current(link):
            raise BedNotConnectedError("qms_trimix_receiver")

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
        *,
        on_write: Callable[[], None] | None = None,
    ) -> None:
        if repeat_count != 1:
            raise ValueError("Adjustable bed commands send one frame")
        link = self._live()
        cancel = cancel_event or self._coordinator.cancel_command
        context = current_command_context()
        if context is None or context.group_id is None or command not in _PRESET_FRAMES:
            await self._send(link, command, cancel, on_write=on_write)
            return

        async def stop_preset(operation: CommandContext) -> None:
            if not operation.cleanup_stop_sent:
                await self._send(
                    link, self.profile.actions["release"].frame, asyncio.Event(), cleanup=True,
                )
                operation.cleanup_stop_sent = True

        def mark_submitted() -> None:
            context.paired_abort_stop = stop_preset

        def mark_rejected() -> None:
            if context.paired_abort_stop is stop_preset:
                context.paired_abort_stop = None

        await self._send(
            link, command, cancel, on_submit=mark_submitted, on_rejected=mark_rejected, on_write=on_write,
        )

    async def _move_latched(self, frame: bytes) -> None:
        link = self._live()
        cancel = self._coordinator.cancel_command
        context = current_command_context()
        submitted = False

        def mark_submitted() -> None:
            nonlocal submitted
            submitted = True

        def mark_rejected() -> None:
            nonlocal submitted
            submitted = False

        async def start() -> None:
            await self._send(link, frame, cancel, on_submit=mark_submitted, on_rejected=mark_rejected)

        async def release() -> None:
            if not submitted or not self._is_current(link):
                return
            try:
                await self._send(link, self.profile.actions["release"].frame, asyncio.Event(), cleanup=True)
            except Exception as err:
                if context is not None:
                    context.hold_cleanup_error = err
                raise
            if context is not None:
                context.cleanup_stop_sent = True

        await self._latched_motion(start, release)

    async def stop_all(self) -> None:
        context = current_command_context()
        if context is not None and any(owner.cleanup_stop_sent for owner in context.preempted_contexts):
            return
        await super().stop_all()

    move_back_stop = move_head_stop = move_legs_stop = move_feet_stop = stop_all


async def build_controller(ctx: BuildContext) -> QmsTrimixController:
    address = ctx.coordinator.address
    require_selection(ctx.data, address)
    variant = ctx.data[CONF_PROTOCOL_VARIANT]
    if ctx.variant != variant:
        raise BedNotConnectedError("qms_trimix_selection")
    return QmsTrimixController(
        ctx.coordinator,
        variant=variant,
        session=app_session(ctx.coordinator.hass, address, QMS_TRIMIX.key, BedSenseSession),
    )
