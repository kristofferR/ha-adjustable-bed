"""TSI RFP receiver controls, with layout selection and session-scoped status."""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import Callable
from contextvars import Context
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Final
from weakref import WeakKeyDictionary

from bleak.exc import BleakError
from homeassistant.exceptions import HomeAssistantError

from ..card import CARD_MASSAGE
from ..codec import tsi_rfp as codec
from ..command_scheduler import note_frame_skipped
from ..const import CONF_TSI_RFP_CHANNEL, CONF_TSI_RFP_LAYOUT, CONF_TSI_RFP_RECEIVER
from ..controller_state import StateKey
from ..errors import BedNotConnectedError, invalid
from ..execution import STREAM_HOLD, ExecutionCapabilities
from ..profiles import tsi_rfp as app
from .base import BedController, require_controller
from .bluez_write import native_bluez_backend, write_bluez_with_admission
from .cancellation import cancellable
from .catalog_buttons import Kind, catalog_button
from .entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerNumberSpec,
    ControllerStateBinarySensorSpec,
    MotorControlSpec,
)
from .running_position import BOTH_SIDES, RunningPosition, only_releases

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext

_WRITE_TIMEOUT: Final = 5.0
_FREQUENCY: Final = StateKey[int | None]("tsi_rfp_massage_frequency")
# The status reply's music massage flag: the app then shows its music icon.
_MUSIC_MASSAGE: Final = StateKey[bool | None]("tsi_rfp_music_massage")
_LOGGER = logging.getLogger(__name__)


@dataclass(slots=True)
class _ReceiverSession:
    csn: int = 0
    queried_generation: int | None = None
    abandoned_query_generation: int | None = None
    # Yoga and Sleep aid move the bed until the app's interrupt ends them.
    routine: bool = False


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
    if not modes or "notify" not in notify.properties or "indicate" in notify.properties:
        raise BedNotConnectedError("tsi_rfp_gatt")
    if any(char.descriptors for char in table.characteristics.values()):
        cccds = [desc for desc in notify.descriptors if desc.uuid == app.CCCD]
        if len(cccds) != 1 or cccds[0].characteristic_handle != notify.handle:
            raise BedNotConnectedError("tsi_rfp_gatt")
    # Android's discovered characteristic defaults to write without response
    # when that property is present, including dual-property writers.
    return _Roles(write, notify, "write-without-response" not in modes)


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


async def _move(controller: BedController, *, action: str) -> None:
    await require_controller(controller, TsiRfpController)._tap_motion(action)


async def _routine(controller: BedController, *, action: str) -> None:
    await require_controller(controller, TsiRfpController).start_routine(action)


class TsiRfpController(RunningPosition):
    """One explicitly selected receiver and app remote layout."""

    def __init__(
        self, coordinator: AdjustableBedCoordinator, *, layout: app.Layout | None = None,
        side: int = app.AB,
    ) -> None:
        super().__init__(coordinator)
        self._address = coordinator.address.casefold()
        self._link: _Link | None = None
        self._layout = layout
        self._side = side
        self._sleep_aid_timer: asyncio.TimerHandle | None = None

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
        return self._layout is not None

    @property
    def has_lumbar_support(self) -> bool:
        return self.supports_motor_control

    @property
    def execution(self) -> ExecutionCapabilities:
        return STREAM_HOLD if self.supports_motor_control else super().execution

    @property
    def auto_stops_on_idle(self) -> bool:
        return self.supports_motor_control

    @property
    def requires_persistent_connection(self) -> bool:
        timer = self._sleep_aid_timer
        # At expiry the queued interrupt owns the link like any other command.
        # Its cleanup can then start the idle timer even if transmission fails.
        return timer is not None and asyncio.get_running_loop().time() < timer.when()

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        if not self.supports_motor_control:
            return ()
        return tuple(
            MotorControlSpec(
                key, key,
                partial(_move, action=f"{axis}_up"),
                partial(_move, action=f"{axis}_down"),
                lambda ctrl: ctrl.stop_all(),
                hold=ControllerMotorHoldSpec(f"{axis}_up", f"{axis}_down", stop_scope="side"),
            )
            for key, axis in (("back", "head"), ("legs", "foot"), ("lumbar", "lumbar"))
        )

    @property
    def supports_stop_all(self) -> bool:
        return self.supports_motor_control

    @property
    def supports_preset_flat(self) -> bool:
        return self.supports_motor_control

    @property
    def supports_preset_zero_g(self) -> bool:
        return self.supports_motor_control

    @property
    def supports_memory_presets(self) -> bool:
        return self._layout is not None

    @property
    def memory_slot_count(self) -> int:
        return max(self._layout.slots) if self._layout is not None else 0

    def is_memory_slot_recallable(self, memory_num: int) -> bool:
        return self._layout is not None and memory_num in self._layout.slots

    @property
    def memory_slot_names(self) -> tuple[str | None, ...]:
        names = app.PICKER_NAMES if self._layout and self._layout.picker else app.POSITION_NAMES
        return tuple(names.get(slot) for slot in range(1, self.memory_slot_count + 1))

    @property
    def supports_massage(self) -> bool:
        return self._layout is not None and self._layout.massage

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    @property
    def supports_head_massage_intensity_up_control(self) -> bool:
        return self.supports_massage

    @property
    def supports_head_massage_intensity_step_control(self) -> bool:
        return self._layout is not None and self._layout.weaken_head

    @property
    def supports_foot_massage_intensity_up_control(self) -> bool:
        return self._layout is not None and self._layout.massage and not self._layout.weaken_head

    @property
    def held_control_options(self) -> tuple[str, ...]:
        if self._layout is None:
            return ()
        return tuple(codec.MOTION) + (("massage_mode",) if self.supports_massage else ())

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        toggle = catalog_button(
            "tsi_rfp_light_toggle",
            "Toggle under-bed light",
            _toggle_light,
            kind=Kind.LIGHT,
        )
        assert toggle is not None
        buttons = [
            ControllerButtonSpec(
                "tsi_rfp_status_refresh",
                "Refresh receiver status",
                _refresh_status,
                icon="mdi:refresh",
                translation_key="tsi_rfp_status_refresh",
                diagnostic=True,
            ),
            toggle,
        ]
        if self._layout is not None:
            for action, label in (("yoga", "Yoga"), ("sleep_aid", "Sleep aid")):
                button = catalog_button(
                    f"tsi_rfp_{action}", label, partial(_routine, action=action),
                    kind=Kind.PRESET, invalidates_position=True,
                )
                if button is not None:
                    buttons.append(button)
            buttons.append(ControllerButtonSpec(
                "tsi_rfp_interrupt_routine", "Interrupt bed routine",
                lambda ctrl: require_controller(ctrl, TsiRfpController).interrupt_routine(),
                translation_key="tsi_rfp_interrupt_routine", scheduler_resource="motor:*",
            ))
        if self.supports_massage:
            buttons.append(ControllerButtonSpec(
                "tsi_rfp_massage_mode", "Cycle massage mode",
                lambda ctrl: ctrl.hold_control("massage_mode", app.BURST_INTERVAL_MS),
                translation_key="massage_mode_step", card=CARD_MASSAGE,
                hold=ControllerHoldSpec("massage_mode"),
            ))
        if self._layout is not None and self._layout.frequency:
            buttons.append(ControllerButtonSpec(
                "tsi_rfp_restore_frequency", "Restore massage frequency",
                lambda ctrl: require_controller(ctrl, TsiRfpController).set_frequency(app.FREQUENCY_DEFAULT),
                translation_key="tsi_rfp_restore_frequency", card=CARD_MASSAGE,
            ))
        return tuple(buttons)

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        if not self.supports_massage:
            return ()
        return (
            ControllerStateBinarySensorSpec(
                "tsi_rfp_music_massage",
                "tsi_rfp_music_massage",
                _MUSIC_MASSAGE,
                "mdi:music-note",
                entity_registry_enabled_default=True,
                card=CARD_MASSAGE,
                entity_category=None,
            ),
        )

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        if self._layout is None or not self._layout.frequency:
            return ()
        return (ControllerNumberSpec(
            _FREQUENCY, _FREQUENCY, _FREQUENCY, app.FREQUENCY_MIN, app.FREQUENCY_MAX, 1,
            lambda ctrl, value: require_controller(ctrl, TsiRfpController).set_frequency(value),
            card=CARD_MASSAGE,
        ),)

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
            if self.supports_massage:
                self.forward_controller_state_updates(_MUSIC_MASSAGE(status.music_massage))
            if self._layout is not None and self._layout.frequency:
                frequency = (
                    status.best_plus_frequency if self._layout.frequency_from_tail
                    else status.mode_or_best_frequency
                )
                self.forward_controller_state_updates(_FREQUENCY(
                    frequency if not status.music_massage and app.FREQUENCY_MIN <= frequency <= app.FREQUENCY_MAX
                    else None
                ))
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
                self._session,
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
        self._cancel_sleep_aid_timer()
        if self._layout is not None and self._layout.frequency:
            self.forward_controller_state_updates(_FREQUENCY(None))
        if self.supports_massage:
            self.forward_controller_state_updates(_MUSIC_MASSAGE(None))
        if link is not None and link.explicit_reply is not None:
            link.explicit_reply.set()

    async def stop_notify(self) -> None:
        link = self._link
        if link is None or not link.ready:
            return
        link.ready = False
        self._cancel_sleep_aid_timer()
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
        parameter: int | None = None,
        on_submit: Callable[[], None] | None = None,
        on_write: Callable[[], None] | None = None,
        admit: Callable[[], None] | None = None,
        track: bool = True,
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
            command_factory=lambda: codec.frame(codec.next_csn(link.session.csn), self._side, key, parameter),
            on_submit=submitted if backend is None else None,
            on_write=on_write,
            write_operation=bluez_write if backend is not None else None,
            track_command_write=track,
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
            self._require_status_queries_available(link)

        def open_window() -> None:
            # The receiver echoes a key, with no transaction identifier or
            # proven response deadline. Submission spends this link's chance.
            link.session.queried_generation = link.generation
            link.explicit_reply = reply
            link.status = None
            link.reply_deadline = loop.time() + app.STATUS_REPLY_SECONDS

        require_unused_link()
        try:
            if (remaining := link.reply_deadline - loop.time()) > 0:
                await cancellable(asyncio.sleep(remaining), cancel)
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
                self._finish_status_query(link)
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
            await self._status_burst(link, cancel)
            complete = not cancel.is_set()
        finally:
            if not complete:
                link.reply_deadline = 0.0
                link.status = None

    def _require_layout(self) -> app.Layout:
        if self._layout is None:
            note_frame_skipped()
            raise invalid("tsi_rfp_unsupported")
        return self._layout

    async def _status_burst(self, link: _Link, cancel: asyncio.Event, *, track: bool = True) -> None:
        def open_window() -> None:
            link.reply_deadline = asyncio.get_running_loop().time() + app.STATUS_REPLY_SECONDS

        await self._send(link, cancel, codec.STATUS, count=app.BURST_COUNT, on_submit=open_window, track=track)

    async def _burst(
        self, key: bytes, *, parameter: int | None = None, on_submit: Callable[[], None] | None = None
    ) -> None:
        self._require_layout()
        link = self._ready_link()
        link.baseline_deadline = 0
        cancel = self._coordinator.cancel_command
        await self._send(link, cancel, key, count=app.BURST_COUNT, parameter=parameter, on_submit=on_submit)
        await self._status_burst(link, cancel)

    async def _query_status(self, link: _Link, cancel: asyncio.Event) -> codec.Status:
        self._require_status_queries_available(link)
        # A preceding burst can produce several zero-key echoes. Let its
        # receive window finish before admitting another query on this link.
        loop = asyncio.get_running_loop()
        if (remaining := link.reply_deadline - loop.time()) > 0:
            await cancellable(asyncio.sleep(remaining), cancel)
        reply = asyncio.Event()

        def expect_reply() -> None:
            link.explicit_reply = reply
            link.reply_deadline = loop.time() + app.STATUS_REPLY_SECONDS

        link.baseline_deadline = 0
        link.status = None
        try:
            await self._send(link, cancel, codec.STATUS, on_submit=expect_reply, track=False)
            self._require_current(link)
            if cancel.is_set():
                raise asyncio.CancelledError
            async with asyncio.timeout_at(link.reply_deadline):
                await cancellable(reply.wait(), cancel)
            self._require_current(link)
            if cancel.is_set():
                raise asyncio.CancelledError
            if link.status is None:
                raise BedNotConnectedError
            return link.status
        finally:
            if link.explicit_reply is reply:
                self._finish_status_query(link)

    def _require_status_queries_available(self, link: _Link) -> None:
        if link.session.abandoned_query_generation == link.generation:
            note_frame_skipped()
            raise invalid("tsi_rfp_status_reconnect")

    @staticmethod
    def _finish_status_query(link: _Link) -> None:
        link.explicit_reply = None
        if link.status is not None:
            link.reply_deadline = 0.0
        else:
            # A delayed zero-key reply carries no verified transaction ID.
            # Keep its receive window, but don't use another reply for admission
            # on this physical connection after an unanswered submission.
            link.session.abandoned_query_generation = link.generation

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        link = self._ready_link()
        link.baseline_deadline = 0
        cancel = self._coordinator.cancel_command
        interval = app.BURST_INTERVAL_MS
        count = self.leased_hold_refreshes(interval) or max(1, (duration_ms + interval - 1) // interval)
        massage = control == "massage_mode"
        key = codec.MASSAGE_MODE if massage else codec.MOTION[control]
        submitted = False

        def started() -> None:
            nonlocal submitted
            submitted = True

        try:
            await self._send(
                link, cancel, key, count=count, on_submit=started,
                on_write=None if massage else partial(self._position_ended, self._scoped_side()),
            )
        finally:
            # Ending the refresh is the movement release. Only the massage
            # mode uses a separate status burst after release.
            if massage and submitted and self._is_current(link) and link.ready:
                await self._status_burst(link, asyncio.Event(), track=False)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options or duration_ms <= 0:
            raise invalid("tsi_rfp_unsupported")

    async def _tap_motion(self, action: str) -> None:
        self._require_layout()
        await self.hold_control(action, self._coordinator.motor_pulse_count * app.BURST_INTERVAL_MS)

    async def start_routine(self, action: str) -> None:
        layout = self._require_layout()
        link = self._ready_link()
        cancel = self._coordinator.cancel_command
        status = await self._query_status(link, cancel)
        if status.routine_gate or max(status.counter_magnitudes[:layout.routine_counters]) >= app.ROUTINE_COUNTER_LIMIT:
            note_frame_skipped()
            raise invalid("tsi_rfp_routine_requires_flat")
        if action == "yoga":
            await cancellable(asyncio.sleep(app.YOGA_DELAY_SECONDS), cancel)
        self._require_current(link)

        def started() -> None:
            link.session.routine = True
            if action == "sleep_aid" and self._sleep_aid_timer is None:
                self._sleep_aid_timer = asyncio.get_running_loop().call_later(
                    app.SLEEP_AID_SECONDS, self._auto_interrupt, link, context=Context(),
                )

        await self._burst(codec.ROUTINES[action], on_submit=started)

    def _cancel_sleep_aid_timer(self) -> None:
        if self._sleep_aid_timer is not None:
            self._sleep_aid_timer.cancel()
            self._sleep_aid_timer = None

    def _auto_interrupt(self, link: _Link) -> None:
        timer = self._sleep_aid_timer

        def current() -> bool:
            return self._sleep_aid_timer is timer and self._is_current(link) and link.ready

        async def interrupt(controller: BedController) -> None:
            if controller is self and current():
                await self.interrupt_routine()

        async def run() -> None:
            try:
                await self._coordinator.async_execute_controller_command(
                    interrupt, resource="motor:*", admit_if=current, read_positions_after_operation=False,
                )
            except (BleakError, OSError, HomeAssistantError):
                _LOGGER.debug("TSI RFP sleep aid interrupt did not complete", exc_info=True)
            finally:
                if self._sleep_aid_timer is timer:
                    self._cancel_sleep_aid_timer()

        self._coordinator.hass.async_create_task(run())

    async def interrupt_routine(self) -> None:
        await self._burst(codec.INTERRUPT)
        if not self._coordinator.cancel_command.is_set():
            self._routine_ended()

    def _routine_ended(self) -> None:
        self._session.routine = False
        self._cancel_sleep_aid_timer()

    async def set_frequency(self, value: float) -> None:
        if (
            not self._require_layout().frequency or not float(value).is_integer()
            or not app.FREQUENCY_MIN <= value <= app.FREQUENCY_MAX
        ):
            raise invalid("tsi_rfp_frequency_unavailable")
        link = self._ready_link()
        if (await self._query_status(link, self._coordinator.cancel_command)).music_massage:
            note_frame_skipped()
            raise invalid("tsi_rfp_frequency_unavailable")
        await self._burst(codec.MASSAGE_MODE, parameter=int(value))

    async def massage_head_up(self) -> None:
        if not self.supports_head_massage_intensity_up_control:
            await self._unsupported()
        await self._burst(codec.HEAD_MASSAGE)

    async def massage_head_down(self) -> None:
        if not self.supports_head_massage_intensity_step_control:
            await self._unsupported()
        await self._burst(codec.WEAKEN_HEAD_MASSAGE)

    async def massage_foot_up(self) -> None:
        if not self.supports_foot_massage_intensity_up_control:
            await self._unsupported()
        await self._burst(codec.FOOT_MASSAGE)

    async def preset_flat(self) -> None:
        await self._burst(codec.FLAT, on_submit=partial(self._position_started, self._scoped_side()))

    async def preset_zero_g(self) -> None:
        await self._burst(codec.ZERO_G, on_submit=partial(self._position_started, self._scoped_side()))

    async def preset_memory(self, memory_num: int) -> None:
        layout = self._require_layout()
        self.validate_memory_recall(memory_num)
        frame = codec.MEMORY[memory_num]
        started = partial(self._position_started, self._scoped_side())
        if layout.picker and memory_num in (2, 6, 7, 8):
            link = self._ready_link()
            link.baseline_deadline = 0
            await self._send(link, self._coordinator.cancel_command, frame, on_submit=started)
        else:
            await self._burst(frame, on_submit=started)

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

    async def move_head_up(self) -> None:
        await self._tap_motion("head_up")

    async def move_head_down(self) -> None:
        await self._tap_motion("head_down")

    async def move_feet_up(self) -> None:
        await self._tap_motion("foot_up")

    async def move_feet_down(self) -> None:
        await self._tap_motion("foot_down")

    async def move_lumbar_up(self) -> None:
        await self._tap_motion("lumbar_up")

    async def move_lumbar_down(self) -> None:
        await self._tap_motion("lumbar_down")

    def _scoped_side(self) -> int:
        return self._side - 1 if self._side else BOTH_SIDES

    @property
    def _session(self) -> _ReceiverSession:
        return _SESSIONS.setdefault(self._coordinator, _ReceiverSession())

    @property
    def _position_may_run(self) -> bool:
        return super()._position_may_run or self._session.routine and not only_releases()

    async def stop_all(self) -> None:
        self._require_layout()
        if not self._position_may_run:
            note_frame_skipped()
            return
        link = self._ready_link()
        link.baseline_deadline = 0
        await self._press_then_stop(
            lambda: self._send(link, asyncio.Event(), codec.INTERRUPT, count=app.BURST_COUNT),
            lambda: self._status_burst(link, asyncio.Event(), track=False),
            interval_s=0,
        )
        self._routine_ended()

    move_back_up = move_head_up
    move_back_down = move_head_down
    move_legs_up = move_feet_up
    move_legs_down = move_feet_down
    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all
    program_memory = _unsupported


async def build_controller(ctx: BuildContext) -> TsiRfpController:
    if not app.receiver_confirmed(ctx.coordinator.address, ctx.data.get(CONF_TSI_RFP_RECEIVER)):
        raise BedNotConnectedError("tsi_rfp_receiver")
    return TsiRfpController(
        ctx.coordinator,
        layout=app.selected_layout(
            ctx.data.get(CONF_TSI_RFP_LAYOUT),
            ctx.advertisement_local_name or ctx.advertisement_name or ctx.device_name,
        ),
        side=app.selected_channel(ctx.data.get(CONF_TSI_RFP_CHANNEL)),
    )
