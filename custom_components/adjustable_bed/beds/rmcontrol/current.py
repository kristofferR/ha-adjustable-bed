"""The RMControl 21.4.1 session for explicitly selected products."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, replace
from datetime import datetime
from functools import partial
from typing import TYPE_CHECKING, Final

from ...codec import richmat as codec
from ...command_scheduler import CommandKind, current_command_context, note_frame_skipped
from ...const import (
    CONF_RMCONTROL_SIDE,
    RICHMAT_VARIANT_NORDIC,
    RICHMAT_VARIANT_WILINKE,
)
from ...errors import BedNotConnectedError
from ...profiles.richmat import RMCONTROL_2141_PREFIX
from ...state_keys import LIGHT_TIMER_OPTION
from ..base import require_controller
from ..gatt_write import GattWriteDeadlineExpired
from .controller import (
    _MOTOR_ACTIONS,
    WRITE_RESPONSE_TIMEOUT,
    WRITE_SPACING_MS,
    RmcontrolController,
)
from .products_2141 import DETAILS, PRODUCTS_2141, product_profile
from .protocol import Notification, RepeatAlarm, build_light_timer
from .protocol_2141 import Notifications2141, action_frame, alarm_clock, repeat_alarm

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..base import BedController
    from ..builder import BuildContext
    from ..entity_specs import MotorControlSpec
    from .profiles import RichmatAction, RichmatProductProfile

_TRANSPORTS = {
    transport.service_uuid: (key != "n1", transport.write_uuid)
    for key, transport in codec.TRANSPORTS.items()
    if key in {"w1", "w2", "w3", "w4", "w5", "n1"}
}
LIGHT_TIMERS: Final = {"Always On": 0, "5 min": 300, "10 min": 600, "15 min": 900}
RNRN_LIGHT_TIMERS: Final = {
    "Always On": 0,
    "30 min": 1800,
    "1 hr": 3600,
    "4 hr": 14400,
    "8 hr": 28800,
}


@dataclass(frozen=True, slots=True)
class Transport:
    framed: bool
    write: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic


def select_transport(client: BleakClient) -> Transport:
    """Select independent characteristic roles across the app's ordered service list."""
    framed = None
    write = notify = None
    for service in client.services:
        transport = _TRANSPORTS.get(service.uuid.lower())
        if transport is None:
            continue
        framed, write_uuid = transport
        for char in service.characteristics:
            if write is None and char.uuid.lower() == write_uuid and "write" in char.properties:
                write = char
            if notify is None and "notify" in char.properties:
                notify = char
    if framed is None or write is None or notify is None:
        raise ValueError(
            "RMControl 21.4.1 requires a write-with-response and notify characteristic"
        )
    return Transport(framed, write, notify)


class Rmcontrol2141Controller(RmcontrolController):
    """Use the selected link and the version's framing for the whole session."""

    _record: codec.Record = staticmethod(codec.record_len_20)

    def __init__(
        self,
        ctx: BuildContext,
        profile: RichmatProductProfile,
        client: BleakClient,
        transport: Transport,
    ) -> None:
        super().__init__(
            ctx.coordinator,
            profile.code,
            ctx.data.get(CONF_RMCONTROL_SIDE, "left"),
            is_wilinke=transport.framed,
            char_uuid=transport.write.uuid,
            profile=profile,
        )
        self._session_client = client
        self._session_services = client.services
        self._transport = transport
        self._notification_buffer = Notifications2141()
        self._stop_receipts = (object(), object(), object())

    @property
    def stop_keys(self) -> None:
        # This app releases with the explicit STOP byte.
        return None

    def _stop_receipt(self) -> tuple[int, object]:
        side = 0 if self._nordic else self._side_value
        return self._coordinator.connection_generation, self._stop_receipts[side]

    async def _send_stop(self) -> None:
        context = current_command_context()
        if context is not None and context.kind is CommandKind.STOP and self._session_is_current():
            receipt = self._stop_receipt()
            if any(
                owner.cleanup_stop_sent and owner.cleanup_stop_session == receipt
                for owner in context.preempted_contexts
            ):
                return
        await super()._send_stop()

    def _lookup(self, name: str) -> RichmatAction | None:
        return self.product_profile.resolve_action("deviceFunctionItem" + name, getter=DETAILS)

    def _button_actions(self) -> tuple[RichmatAction, ...]:
        return tuple(action for action in self.product_profile.actions if action.getter == DETAILS)

    @property
    def _massage_off_long_press(self) -> bool:
        return self.rmcontrol_product == "T5RN"

    def _button_name(self, action: RichmatAction, long_press: bool, name: str) -> str:
        if (
            self._massage_off_long_press
            and not long_press
            and action.action == "deviceFunctionItemMassageModeAllOff"
        ):
            return "Increase head massage intensity (alternate button)"
        return name

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            replace(spec, timed_move_fn=partial(_timed_move, spec.key))
            if all(
                (item := self._lookup(name)) and item.operate == "sustainPress"
                for name in _MOTOR_ACTIONS[spec.key]
            )
            else spec
            for spec in super().motor_control_specs
        )

    @property
    def alarm_capability_requires_live(self) -> bool:
        return self._has_alarm_catalog

    def command_capabilities_require_live(self, action: str) -> bool:
        return action == "alarm" and self._has_alarm_catalog

    @property
    def command_capability_session(self) -> object | None:
        if self._notify_uuid is not None and self._session_is_current():
            return self._notification_buffer
        return None

    async def massage_head_toggle(self) -> None:
        await self._execute("MassageHeadToggle")

    async def massage_foot_toggle(self) -> None:
        await self._execute("MassageFootToggle")

    @property
    def supports_light_color_control(self) -> bool:
        return self.rmcontrol_product != "RNRN" and super().supports_light_color_control

    @property
    def light_color_control_pending(self) -> bool:
        return self.rmcontrol_product != "RNRN" and super().light_color_control_pending

    @property
    def _timers(self) -> dict[str, int]:
        return RNRN_LIGHT_TIMERS if self.rmcontrol_product == "RNRN" else LIGHT_TIMERS

    @property
    def light_timer_options(self) -> list[str]:
        return list(self._timers) if self.supports_light_timer else []

    def _reported_light_timer(self, seconds: object) -> str | None:
        if seconds == 65535:
            return "Always On"
        return next((option for option, value in self._timers.items() if value == seconds), None)

    async def set_light_timer(self, timer_option: str) -> None:
        if timer_option not in self.light_timer_options:
            raise self.not_supported("light timer")
        with self.sent_state(LIGHT_TIMER_OPTION(timer_option)):
            await self.write_command(build_light_timer(self._timers[timer_option]))

    def _action_frame(self, command_byte: int, action: str = "") -> bytes:
        return action_frame(command_byte, self._side_value, self._nordic, action)

    def _clock_frames(self, now: datetime) -> tuple[bytes, ...]:
        return alarm_clock(now)

    def _repeat_alarm_frame(self, alarm: RepeatAlarm) -> bytes:
        return repeat_alarm(alarm)

    def _accept_notification(self, notification: Notification) -> None:
        if notification.kind in {
            "capability",
            "motor_angle",
            "motor_travel",
            "motor_height",
            "single_alarm",
            "repeat_alarm",
            "light_timer",
            "rgb",
        }:
            super()._accept_notification(notification)

    async def _startup_frames(self) -> AsyncIterator[bytes]:
        yield action_frame(0, 0, self._nordic, "deviceFunctionItemExitLimit")
        if self._has_alarm_catalog:
            yield self._query("CheckClock")
        if self.product_profile.settings.is_have_light_strip:
            yield self._query("CheckLight")

    async def _write_startup_frame(self, frame: bytes) -> None:
        await self._write_series(frame, 1, track_command_write=False)

    def _session_is_current(self) -> bool:
        client = self._session_client
        return (
            self.client is client
            and client.is_connected
            and client.services is self._session_services
        )

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        self._notify_callback = callback
        if self._notify_uuid is not None:
            return
        client = self._session_client
        characteristic = self._transport.notify
        self._reset_session()
        buffer = Notifications2141()
        self._notification_buffer = buffer

        def receive(_sender: object, data: bytearray) -> None:
            if (
                not self._session_is_current()
                or self._notify_uuid is None
                or self._notification_buffer is not buffer
            ):
                return
            payload = bytes(data)
            self._forward_notification(characteristic.uuid, payload)
            for notification in buffer.feed(payload):
                self._accept_notification(notification)

        async with self.ble_lock:
            if not self._session_is_current():
                raise BedNotConnectedError
            self._notify_uuid = characteristic.uuid
            try:
                await client.start_notify(characteristic, receive)
            except BaseException:
                self._notify_uuid = None
                raise
        await self._probe_menus()

    async def stop_notify(self) -> None:
        enabled = self._notify_uuid is not None
        self._notify_uuid = None
        self._notify_callback = None
        self._notification_buffer.clear()
        client = self._session_client
        if enabled:
            async with self.ble_lock:
                if self._session_is_current():
                    await client.stop_notify(self._transport.notify)

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = WRITE_SPACING_MS,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._write_series(command, repeat_count, cancel_event)

    async def _write_series(
        self,
        command: bytes,
        count: int,
        cancel: asyncio.Event | None = None,
        on_submit: Callable[[], None] | None = None,
        *,
        track_command_write: bool = True,
        settle_write: bool = False,
        generation: int | None = None,
    ) -> None:
        if generation is None:
            generation = self._coordinator.connection_generation
        cancel = cancel if cancel is not None else self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        if self._last_write_at is not None:
            delay = self._last_write_at + WRITE_SPACING_MS / 1000 - loop.time()
            if delay > 0:
                await asyncio.sleep(delay)
        if cancel.is_set():
            if track_command_write:
                note_frame_skipped()
            return

        def record_time() -> None:
            if (
                generation != self._coordinator.connection_generation
                or not self._session_is_current()
            ):
                raise ConnectionError("Command belongs to a previous BLE connection")
            self._last_write_at = loop.time()

        await self._write_gatt_with_retry(
            self._transport.write.uuid,
            command,
            repeat_count=count,
            repeat_delay_ms=WRITE_SPACING_MS,
            wall_clock_pacing=True,
            cancel_event=cancel,
            characteristic=self._transport.write,
            expected_client=self._session_client,
            before_write=record_time,
            on_submit=on_submit,
            response=True,
            track_command_write=track_command_write,
            settle_write=settle_write,
            write_timeout=WRITE_RESPONSE_TIMEOUT,
        )

    async def _send_product_gesture(
        self, packet: bytes, action: RichmatAction, holds: bool
    ) -> None:
        if action.operate not in ("shortPress", "sustainPress"):
            await self.write_command(packet)
            return
        await self._send_gesture(packet, holds)

    async def _send_gesture(
        self,
        packet: bytes,
        holds: bool,
        duration_ms: int | None = None,
    ) -> None:
        cancel = self._coordinator.cancel_command
        stop = self._build_stop_command()
        receipt = self._stop_receipt()
        if holds:
            # The app arms a periodic timer and sends nothing before its first tick.
            try:
                async with asyncio.timeout(WRITE_SPACING_MS / 1000):
                    await cancel.wait()
            except TimeoutError:
                pass
        if cancel.is_set():
            note_frame_skipped()
            return

        context = current_command_context()
        lease_count = self.leased_hold_refreshes(WRITE_SPACING_MS) if holds else None
        finite = duration_ms is not None and lease_count is None
        repeat_count = lease_count or (self._coordinator.motor_pulse_count if holds else 1)
        if finite:
            assert duration_ms is not None
            repeat_count = (duration_ms + WRITE_SPACING_MS - 1) // WRITE_SPACING_MS

        loop = asyncio.get_running_loop()
        deadline = asyncio.timeout(None)
        sent = False

        def submitted() -> None:
            nonlocal sent
            now = loop.time()
            limit = context.hold_deadline if lease_count and context else deadline.when()
            if limit is not None and now >= limit:
                note_frame_skipped()
                raise GattWriteDeadlineExpired
            if not sent and finite:
                assert duration_ms is not None
                deadline.reschedule(now + duration_ms / 1000)
            sent = True

        async def release() -> None:
            if sent:
                await self._write_series(
                    stop, 1, asyncio.Event(), track_command_write=False, generation=receipt[0]
                )
                if context is not None:
                    context.cleanup_stop_sent = True
                    context.cleanup_stop_session = receipt

        async with self.releasing(release):
            write_timed_out = False
            try:
                async with deadline:
                    try:
                        await self._write_series(
                            packet,
                            repeat_count,
                            cancel,
                            submitted,
                            settle_write=True,
                            generation=receipt[0],
                        )
                    except TimeoutError:
                        # A submitted write can fail while settling past the travel deadline.
                        write_timed_out = True
                        raise
                    if finite and sent:
                        # The last refresh still owns the remainder of the window.
                        await cancel.wait()
            except GattWriteDeadlineExpired:
                pass
            except TimeoutError:
                if write_timed_out or not deadline.expired():
                    raise


async def _timed_move(motor: str, controller: BedController, up: bool, duration_ms: int) -> None:
    current = require_controller(controller, Rmcontrol2141Controller)
    action = current._lookup(_MOTOR_ACTIONS[motor][0 if up else 1])
    if action is None or action.operate != "sustainPress":
        raise current.not_supported(motor)
    opcode, holds = current._frames(action, False)
    await current._send_gesture(current._action_frame(opcode, action.action), holds, duration_ms)


def build_2141_controller(ctx: BuildContext, selector: str) -> Rmcontrol2141Controller:
    code = selector.removeprefix(RMCONTROL_2141_PREFIX)
    if code not in PRODUCTS_2141:
        raise ValueError("Unknown RMControl 21.4.1 product")
    client = ctx.client
    if client is None or not client.is_connected:
        raise BedNotConnectedError
    transport = select_transport(client)
    if (ctx.variant == RICHMAT_VARIANT_NORDIC and transport.framed) or (
        ctx.variant == RICHMAT_VARIANT_WILINKE and not transport.framed
    ):
        raise ValueError("Configured RMControl transport disagrees with the GATT service")
    return Rmcontrol2141Controller(ctx, product_profile(code), client, transport)
