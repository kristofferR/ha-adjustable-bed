"""Explicit status and guarded under-bed light toggle for TSI RFP."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final
from weakref import WeakKeyDictionary

from ..codec import tsi_rfp as codec
from ..command_scheduler import note_frame_skipped
from ..const import CONF_TSI_RFP_RECEIVER
from ..errors import BedNotConnectedError, invalid
from ..profiles import tsi_rfp as app
from .base import BedController, require_controller
from .bluez_write import native_bluez_backend, write_bluez_with_admission
from .cancellation import cancellable
from .catalog_buttons import Kind, catalog_button
from .entity_specs import ControllerButtonSpec, MotorControlSpec

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext

_WRITE_TIMEOUT: Final = 5.0


@dataclass(slots=True)
class _ReceiverSession:
    csn: int = 0
    queried_generation: int | None = None


# Keep CSNs across reconnects. Remember the spent query even if the current
# connection's subscription or controller has to be restored.
_SESSIONS: WeakKeyDictionary[AdjustableBedCoordinator, _ReceiverSession] = WeakKeyDictionary()


@dataclass(frozen=True, slots=True)
class _Roles:
    write: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic
    response: bool


def require_peer(address: str, peer: str) -> None:
    if address.casefold() != peer.casefold():
        raise BedNotConnectedError("tsi_rfp_receiver")


def qualify_receiver(client: BleakClient, address: str) -> _Roles:
    """Check the selected peer and its exact roles without sending any writes."""
    require_peer(address, client.address)
    if not client.is_connected:
        raise BedNotConnectedError
    # This backend's ATT queue can resend after security escalation without
    # returning to the controller. A stateless toggle cannot use that path.
    mgmt = getattr(sys.modules.get("habluetooth.client_mgmt"), "HaMgmtClient", None)
    if mgmt is not None and isinstance(getattr(client, "_backend", None), mgmt):
        raise BedNotConnectedError("tsi_rfp_backend")

    table = client.services
    services = [service for service in table if service.uuid == app.SERVICE]
    if len(services) != 1:
        raise BedNotConnectedError("tsi_rfp_gatt")
    roles = services[0].characteristics
    writers = [char for char in roles if char.uuid == app.WRITE]
    notifiers = [char for char in roles if char.uuid == app.NOTIFY]
    if len(writers) != 1 or len(notifiers) != 1:
        raise BedNotConnectedError("tsi_rfp_gatt")
    (write,), (notify,) = writers, notifiers
    if (
        table.get_characteristic(write.handle) is not write
        or table.get_characteristic(notify.handle) is not notify
    ):
        raise BedNotConnectedError("tsi_rfp_gatt")
    modes = {"write", "write-without-response"}.intersection(write.properties)
    if len(modes) != 1 or "notify" not in notify.properties or "indicate" in notify.properties:
        raise BedNotConnectedError("tsi_rfp_gatt")
    if any(char.descriptors for char in table.characteristics.values()):
        cccds = [desc for desc in notify.descriptors if desc.uuid == app.CCCD]
        if len(cccds) != 1 or cccds[0].characteristic_handle != notify.handle:
            raise BedNotConnectedError("tsi_rfp_gatt")
    return _Roles(write, notify, "write" in modes)


@dataclass(slots=True)
class _Link:
    client: BleakClient
    generation: int
    roles: _Roles
    session: _ReceiverSession
    ready: bool = False
    explicit_reply: asyncio.Event | None = None
    reply_deadline: float = 0.0
    baseline_deadline: float = 0.0
    status: codec.Status | None = None
    diagnostic_deadline: float = 0.0


async def _refresh_status(controller: BedController) -> None:
    await require_controller(controller, TsiRfpController).refresh_status()


async def _toggle_light(controller: BedController) -> None:
    await require_controller(controller, TsiRfpController).toggle_light()


class TsiRfpController(BedController):
    """Two opt-in actions on one explicitly selected AB receiver."""

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._address = coordinator.address.casefold()
        self._link: _Link | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return app.WRITE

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
    def supports_motor_control(self) -> bool:
        return False

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return ()

    @property
    def supports_stop_all(self) -> bool:
        return False

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        toggle = catalog_button(
            "tsi_rfp_light_toggle",
            "Toggle under-bed light",
            _toggle_light,
            kind=Kind.LIGHT,
        )
        assert toggle is not None
        return (
            ControllerButtonSpec(
                "tsi_rfp_status_refresh",
                "Refresh receiver status",
                _refresh_status,
                icon="mdi:refresh",
                translation_key="tsi_rfp_status_refresh",
                diagnostic=True,
            ),
            toggle,
        )

    @property
    def protocol_diagnostics(self) -> dict[str, bool | int | tuple[int, int, int] | None]:
        link = self._link
        if (
            link is None
            or not link.ready
            or not self._is_current(link)
            or (status := link.status) is None
            or asyncio.get_running_loop().time() >= link.diagnostic_deadline
        ):
            return {"app_reported_light_bit": None}
        fields = {
            "app_reported_light_bit": status.light,
            "routine_gate_flag": status.routine_gate,
            "music_massage_flag": status.music_massage,
            "raw_counter_magnitudes": status.counter_magnitudes,
        }
        if not status.music_massage:
            fields.update(
                mode_or_best_frequency_candidate=status.mode_or_best_frequency,
                best_plus_frequency_candidate=status.best_plus_frequency,
            )
        return fields

    def _is_current(self, link: _Link) -> bool:
        return (
            self._link is link
            and self.client is link.client
            and link.client.is_connected
            and self._coordinator.connection_generation == link.generation
            and self._coordinator.address.casefold()
            == self._address
            == link.client.address.casefold()
        )

    def _require_current(self, link: _Link) -> None:
        if not self._is_current(link) or not link.ready:
            note_frame_skipped()
            raise BedNotConnectedError

    def _ready_link(self) -> _Link:
        link = self._link
        if link is None:
            note_frame_skipped()
            raise BedNotConnectedError
        self._require_current(link)
        return link

    def _receive(self, link: _Link, sender: BleakGATTCharacteristic, data: bytearray) -> None:
        if not self._is_current(link) or not link.ready or sender is not link.roles.notify:
            return
        self.forward_raw_notification(sender.uuid, bytes(data))
        now = asyncio.get_running_loop().time()
        if now >= link.reply_deadline:
            return
        reply = link.explicit_reply
        if (status := codec.decode_status(data)) is not None and (
            reply is None or not reply.is_set()
        ):
            link.status = status
            link.diagnostic_deadline = now + app.STATUS_FRESH_SECONDS
            if reply is not None:
                reply.set()

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        async with self.ble_lock:
            if self._link is not None and self._link.ready and self._is_current(self._link):
                return
            client = self.client
            if client is None:
                raise BedNotConnectedError
            require_peer(self._address, self._coordinator.address)
            link = _Link(
                client,
                self._coordinator.connection_generation,
                qualify_receiver(client, self._address),
                _SESSIONS.setdefault(self._coordinator, _ReceiverSession()),
            )
            self._link = link

            def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
                self._receive(link, sender, data)

            try:
                await client.start_notify(link.roles.notify, receive)
                if not self._is_current(link):
                    raise BedNotConnectedError
                link.ready = True
            except BaseException:
                if self._link is link:
                    self.on_disconnect()
                raise

    def on_disconnect(self) -> None:
        link, self._link = self._link, None
        if link is not None and link.explicit_reply is not None:
            link.explicit_reply.set()

    async def stop_notify(self) -> None:
        link = self._link
        if link is None or not link.ready:
            return
        link.ready = False
        link.baseline_deadline = 0.0
        if link.explicit_reply is not None:
            link.explicit_reply.set()
        async with self.ble_lock:
            if self._is_current(link):
                await link.client.stop_notify(link.roles.notify)

    async def _send(
        self,
        link: _Link,
        cancel: asyncio.Event,
        key: bytes,
        *,
        count: int = 1,
        on_submit: Callable[[], None] | None = None,
        admit: Callable[[], None] | None = None,
    ) -> None:
        def check() -> None:
            self._require_current(link)
            if admit is not None:
                admit()

        def submitted() -> None:
            link.session.csn = codec.next_csn(link.session.csn)
            if on_submit is not None:
                on_submit()

        writer = link.roles.write
        backend = native_bluez_backend(link.client)

        async def bluez_write(frame: bytes) -> None:
            assert backend is not None
            await write_bluez_with_admission(
                link.client,
                backend,
                writer,
                frame,
                response=link.roles.response,
                admit=check,
                on_submit=submitted,
                retry_in_progress=False,
            )

        await self._write_gatt_with_retry(
            writer.uuid,
            key,
            repeat_count=count,
            repeat_delay_ms=app.BURST_INTERVAL_MS,
            cancel_event=cancel,
            response=link.roles.response,
            wall_clock_pacing=True,
            characteristic=writer,
            expected_client=link.client,
            before_write=check,
            command_factory=lambda: codec.frame(codec.next_csn(link.session.csn), app.AB, key),
            on_submit=submitted if backend is None else None,
            write_operation=bluez_write if backend is not None else None,
            track_command_write=True,
            settle_write=True,
            write_timeout=_WRITE_TIMEOUT,
        )

    async def refresh_status(self) -> None:
        link = self._ready_link()
        loop = asyncio.get_running_loop()
        cancel = self._coordinator.cancel_command
        reply = asyncio.Event()

        def require_unused_link() -> None:
            if link.session.queried_generation == link.generation:
                note_frame_skipped()
                raise invalid("tsi_rfp_refresh_unavailable")

        def open_window() -> None:
            # The receiver echoes a key, with no transaction identifier or
            # proven response deadline. Submission spends this link's chance.
            link.session.queried_generation = link.generation
            link.explicit_reply = reply
            link.reply_deadline = loop.time() + app.STATUS_REPLY_SECONDS

        require_unused_link()
        try:
            await self._send(
                link, cancel, codec.STATUS, on_submit=open_window, admit=require_unused_link
            )
            if cancel.is_set():
                return
            if not reply.is_set():
                async with asyncio.timeout_at(link.reply_deadline):
                    await cancellable(reply.wait(), cancel)
            self._require_current(link)
            if not cancel.is_set():
                link.baseline_deadline = (
                    link.reply_deadline - app.STATUS_REPLY_SECONDS + app.STATUS_FRESH_SECONDS
                )
        finally:
            if link.explicit_reply is reply:
                link.explicit_reply = None
                link.reply_deadline = 0.0
                if not link.baseline_deadline:
                    link.status = None

    async def toggle_light(self) -> None:
        link = self._ready_link()
        loop = asyncio.get_running_loop()
        cancel = self._coordinator.cancel_command
        baseline = link.baseline_deadline
        link.baseline_deadline = 0.0

        def fresh_baseline() -> None:
            if loop.time() >= baseline:
                note_frame_skipped()
                raise invalid("tsi_rfp_status_required")

        def open_followup_window() -> None:
            link.reply_deadline = loop.time() + app.STATUS_REPLY_SECONDS

        fresh_baseline()
        link.status = None
        previous = link.session.csn

        def admit_first() -> None:
            if link.session.csn == previous:
                fresh_baseline()

        complete = False
        try:
            await self._send(
                link, cancel, codec.LIGHT_TOGGLE, count=app.BURST_COUNT, admit=admit_first
            )
            await self._send(
                link, cancel, codec.STATUS, count=app.BURST_COUNT, on_submit=open_followup_window
            )
            complete = not cancel.is_set()
        finally:
            if not complete:
                link.reply_deadline = 0.0
                link.status = None

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._unsupported()

    async def _unsupported(self, memory_num: int | None = None) -> None:
        note_frame_skipped()
        raise invalid("tsi_rfp_unsupported")

    move_head_up = move_head_down = move_head_stop = _unsupported
    move_back_up = move_back_down = move_back_stop = _unsupported
    move_legs_up = move_legs_down = move_legs_stop = _unsupported
    move_feet_up = move_feet_down = move_feet_stop = _unsupported
    stop_all = preset_flat = preset_memory = program_memory = _unsupported


async def build_controller(ctx: BuildContext) -> TsiRfpController:
    if not app.receiver_confirmed(ctx.coordinator.address, ctx.data.get(CONF_TSI_RFP_RECEIVER)):
        raise BedNotConnectedError("tsi_rfp_receiver")
    return TsiRfpController(ctx.coordinator)
