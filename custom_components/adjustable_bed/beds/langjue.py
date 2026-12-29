"""Direct BLE controls for the Langjue and Rondure bed apps."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Callable, Collection, Generator
from contextlib import asynccontextmanager, contextmanager, suppress
from dataclasses import dataclass, field, replace
from functools import partial
from typing import TYPE_CHECKING, Final, cast

from homeassistant.util import dt as dt_util

from ..alarm import WEEKDAYS, AlarmCapability, AlarmRequest
from ..card import CARD_MASSAGE, CARD_PRESETS
from ..codec import langjue as codec
from ..codec.langjue import Op
from ..command_scheduler import (
    CommandContext,
    CommandOutcome,
    StreamMember,
    StreamReleaseRequired,
    admit_frame,
    capture_caller_cancellation,
    current_command_context,
    note_frame_skipped,
    note_frame_written,
    recheck_next_frame,
)
from ..const import CONF_BLE_DEVICE_NAME, CONF_HAS_LIGHT, CONF_HAS_MASSAGE, CONF_PRODUCT_TYPE
from ..controller_state import StateKey
from ..errors import invalid, rejected
from ..execution import NO_EXECUTION_CAPABILITIES, STREAM_HOLD, ExecutionCapabilities
from ..profiles import langjue as app
from ..runtime_data import DomainKey, domain_registry
from ..state_keys import (
    ALARM_WAKE_ACTION,
    ALARM_WEEKDAYS,
    MASSAGE_ACTIVE,
    MASSAGE_TIMER_MINUTES,
    UNDER_BED_LIGHTS_ON,
    massage_intensity,
)
from .cancellation import cancellable, settled
from .catalog_buttons import PRESET_KEY, massage_button
from .entity_specs import (
    ControllerButtonSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
)
from .running_position import RunningPosition

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from homeassistant.core import HomeAssistant

    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext

_REPLY_TIMEOUT: Final = 2.0
_COMFORT_INFO_REPLIES: Final = {
    Op.VERSION: "control_box_version_payload",
    Op.RELEASE_DATE: "release_date_payload",
}
ALARM_ENABLED: Final = StateKey[bool | None]("langjue_alarm_enabled")
ALARM_TIME: Final = StateKey[str | None]("langjue_alarm_time")
MASSAGE_MODE: Final = StateKey[str | None]("langjue_massage_mode")
_ALARM_RECEIVERS = DomainKey[set[str]]("langjue_alarm_receivers")


@contextmanager
def reserve_alarm_receivers(hass: HomeAssistant, addresses: Collection[str]) -> Generator[None]:
    """Claim every Langjue receiver before any check can read its alarm record."""
    receivers = {address.upper() for address in addresses}
    active = domain_registry(hass, _ALARM_RECEIVERS, set)
    if not active.isdisjoint(receivers):
        raise invalid("langjue_alarm_busy")
    active.update(receivers)
    try:
        yield
    finally:
        active.difference_update(receivers)


class _ReplyMissing(TimeoutError):
    """A P1 request was sent without a matching notification."""


@dataclass(slots=True)
class _Link:
    client: BleakClient
    writer: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic
    motor_count: int = 0
    ready: bool = False
    reply: tuple[Op, asyncio.Future[codec.Notification]] | None = None
    cleanup_context: CommandContext | None = None
    alarm_payload: bytes | None = None
    checked_alarm: AlarmRequest | None = None
    quick_taps: dict[str, float] = field(default_factory=dict)
    diagnostics: dict[str, str | int] = field(default_factory=dict)


def resolve_gatt(
    client: BleakClient, profile: app.Profile = app.COMFORT,
) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic]:
    """Find the app's property roles inside the exact P1 service."""
    services = [service for service in client.services if service.uuid.lower() == app.SERVICE]
    if len(services) != 1:
        raise ConnectionError("Expected one Langjue bed service")
    chars = services[0].characteristics
    writers = [char for char in chars if "write" in char.properties]
    notifiers = [
        char for char in chars if "write" not in char.properties and "notify" in char.properties
    ]
    if profile is app.REST_ASSIST and writers and notifiers:
        writers, notifiers = writers[-1:], notifiers[-1:]
    if len(writers) != 1 or "write-without-response" not in writers[0].properties:
        raise ConnectionError("Expected one Langjue characteristic with both write modes")
    if len(notifiers) != 1:
        raise ConnectionError("Expected one Langjue notification characteristic")
    return writers[0], notifiers[0]


class LangjueController(RunningPosition):
    """Bind every write, reply and release to the session that owns it."""

    def __init__(self, coordinator: AdjustableBedCoordinator, profile: app.Profile) -> None:
        super().__init__(coordinator)
        self._link: _Link | None = None
        data = coordinator.entry.data
        self._profile = profile
        self._rest_assist = profile is app.REST_ASSIST
        self._alarm_query = codec.frame(Op.READ_ALARM, 1, b"\x00")
        self._product = data.get(CONF_PRODUCT_TYPE)
        if profile is app.REST_ASSIST and self._product is None:
            self._product = app.model_from_name(data.get(CONF_BLE_DEVICE_NAME)) or app.HEAD_FOOT
        self._layout = app.CATALOG.get(self._product)
        self._head_foot = self._product == app.HEAD_FOOT
        self._has_light = self._layout.light if self._layout else (
            profile is not app.REST_ASSIST and data.get(CONF_HAS_LIGHT) is True
        )
        self._has_massage = self._layout.massage if self._layout else (
            profile is not app.REST_ASSIST and data.get(CONF_HAS_MASSAGE) is True
        )
        slots = self._layout.slots if self._layout else app.HEAD_FOOT_SLOTS if self._head_foot else ()
        self._axes = {motor: axis for axis, motor in enumerate(slots) if motor is not None}
        self._stream_link: _Link | None = None
        self._stream_submitted = False

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def requires_linked_live_readiness(self) -> bool:
        return True

    async def async_validate_linked_readiness(self) -> None:
        link = self._live(motion=True)
        if self._head_foot and self._profile is not app.REST_ASSIST and link.motor_count != 2:
            raise ValueError("Linked control requires a matching live two-motor layout")
        if self._axes and max(self._axes.values()) >= link.motor_count:
            raise invalid("langjue_motor_slot_unavailable")

    @property
    def control_characteristic_uuid(self) -> str:
        return self._link.writer.uuid if self._link is not None else ""

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        """Report received status and device information for the current connection."""
        link = self._link
        if link is None or not self._is_current(link):
            return {}
        return dict(link.diagnostics)

    def _is_current(self, link: _Link) -> bool:
        return self._link is link and self.client is link.client and link.client.is_connected

    def _live(self, *, motion: bool = False) -> _Link:
        link = self._link
        if link is None or not self._is_current(link):
            raise ConnectionError("Langjue bed is disconnected")
        if self._profile is app.ALYA and not link.ready:
            raise ConnectionError("Alya Smart Bed startup has not completed")
        if self._profile is app.REST_ASSIST and not link.ready:
            raise invalid("langjue_startup_incomplete")
        if motion and (
            not link.motor_count
            or link.motor_count + 6 > link.writer.max_write_without_response_size
        ):
            raise ConnectionError("The bed has not reported a usable motor count for STOP")
        return link

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        client = self.client
        if client is None or not client.is_connected:
            raise ConnectionError("Langjue bed is disconnected")
        if self._profile is app.ALYA and self._product not in (app.PRESETS_ONLY, app.HEAD_FOOT, *app.CATALOG):
            raise ConnectionError("Confirm this receiver in the Alya Smart Bed app first")
        if self._link is not None and self._is_current(self._link):
            return
        writer, notify = resolve_gatt(client, self._profile)
        link = self._link = _Link(client, writer, notify)
        try:
            await client.start_notify(notify, partial(self._notification, link))
        except BaseException:
            if self._link is link:
                self.on_disconnect()
            raise
        try:
            await asyncio.sleep(app.HANDSHAKE_DELAY_MS / 1000)
            await self._startup(link)
        except BaseException:
            if self._profile is not app.COMFORT and self._link is link:
                with suppress(Exception):
                    await self.stop_notify()
            raise

    async def _startup(self, link: _Link) -> None:
        startup = asyncio.Event()
        try:
            handshake = await self._query(
                link, Op.HANDSHAKE, codec.handshake(), startup, setup=True
            )
            count = handshake.decimal_value
            if self._profile is not app.ALYA and count is not None:
                link.diagnostics["reported_motor_count"] = count
            if self._profile is app.REST_ASSIST or self._layout is not None:
                count = count or 2
            if count and count + 6 <= link.writer.max_write_without_response_size:
                link.motor_count = count
            elif self._profile is app.REST_ASSIST:
                raise invalid("langjue_motor_count_unusable")
            elif self._profile is app.ALYA:
                raise ConnectionError("Alya Smart Bed did not report a usable motor count")
            for op in (Op.VERSION, Op.RELEASE_DATE):
                await self._query(link, op, codec.frame(op), startup, setup=True)
            await self._send(
                link, codec.frame(Op.READ_LIGHT, 8), startup,
                response=True, setup=True,
            )
            link.ready = True
        except _ReplyMissing as err:
            if self._profile is app.REST_ASSIST:
                raise invalid("langjue_startup_incomplete") from err
            if self._profile is app.ALYA:
                raise ConnectionError("Alya Smart Bed did not complete startup") from err
            # Comfort can move after a usable 81 reply even if a later query times out.

    async def stop_notify(self) -> None:
        link = self._link
        self.on_disconnect()
        if link is not None and self.client is link.client and link.client.is_connected:
            await link.client.stop_notify(link.notify)

    def on_disconnect(self) -> None:
        self._link = None
        self.forward_controller_state_updates(
            UNDER_BED_LIGHTS_ON(None),
            massage_intensity("head")(None),
            massage_intensity("foot")(None),
            MASSAGE_TIMER_MINUTES(None),
            MASSAGE_MODE(None),
            MASSAGE_ACTIVE(None),
            ALARM_ENABLED(None),
            ALARM_TIME(None),
            ALARM_WEEKDAYS(None),
            ALARM_WAKE_ACTION(None),
        )

    def _notification(self, link: _Link, sender: BleakGATTCharacteristic, data: bytearray) -> None:
        if not self._is_current(link) or sender.handle != link.notify.handle:
            return
        raw = bytes(data)
        self.forward_raw_notification(sender.uuid, raw)
        msg = codec.notification(raw)
        if msg is None:
            return
        if (
            (reply := link.reply) is not None
            and reply[0] is msg.op
            and not reply[1].done()
            and (msg.op is not Op.HANDSHAKE or msg.payload)
        ):
            reply[1].set_result(msg)
        if msg.op in (Op.LIGHT, Op.READ_LIGHT) and msg.payload:
            code = msg.payload[0]
            if self._profile is not app.ALYA:
                link.diagnostics["light_state_code"] = code
            if self._has_light:
                light = {1: True, 2: False}.get(code)
                self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(light))
        elif (
            self._profile is not app.ALYA
            and msg.payload
            and (key := _COMFORT_INFO_REPLIES.get(msg.op)) is not None
        ):
            link.diagnostics[key] = msg.payload.hex()
        elif msg.op is Op.READ_ALARM:
            known = codec.has_alarm(msg.payload, rest_assist=self._rest_assist)
            link.alarm_payload = msg.payload if known else None
            self._publish_alarm(link.alarm_payload)
        elif self._has_massage:
            if (level := msg.massage_level) is not None and level[1] in range(4):
                zone, value = level
                self.forward_controller_state_updates(massage_intensity(zone)(value))
                if self._profile is app.REST_ASSIST:
                    self._publish_massage_power()
            elif msg.op is Op.READ_MASSAGE_TIME:
                timer = msg.decimal_value
                self.forward_controller_state_updates(MASSAGE_TIMER_MINUTES(next(
                    (minutes for minutes, code in app.MASSAGE_TIMERS.items() if code == timer), None
                )))
            elif msg.op is Op.READ_MASSAGE_STATE and msg.payload:
                link.diagnostics["massage_status_code"] = msg.payload[0]
                if self._profile is app.REST_ASSIST:
                    pattern = msg.payload[0]
                    self.forward_controller_state_updates(
                        MASSAGE_MODE(str(pattern) if pattern in app.MASSAGE_PATTERNS else None)
                    )
                if self._profile is app.COMFORT:
                    link.diagnostics["massage_status_payload"] = msg.payload.hex()

    async def _query(
        self,
        link: _Link,
        op: Op,
        command: bytes,
        event: asyncio.Event,
        *,
        setup: bool = False,
    ) -> codec.Notification:
        if link.reply is not None:
            raise RuntimeError("A Langjue reply is already pending")
        reply = asyncio.get_running_loop().create_future()
        link.reply = (op, reply)
        try:
            await self._send(link, command, event, response=True, setup=setup)
            try:
                async with asyncio.timeout(_REPLY_TIMEOUT):
                    return await reply
            except TimeoutError as exc:
                raise _ReplyMissing(f"No Langjue reply for opcode {op:02x}") from exc
        finally:
            link.reply = None
            reply.cancel()

    async def _send(
        self,
        link: _Link,
        command: bytes,
        event: asyncio.Event,
        *,
        response: bool = False,
        setup: bool = False,
        repeat_count: int = 1,
        repeat_delay_ms: int = 0,
        command_factory: Callable[[], bytes] | None = None,
    ) -> None:
        def require_current() -> None:
            if not self._is_current(link):
                raise ConnectionError("Langjue command belongs to a previous connection")
            if not response and len(command) > link.writer.max_write_without_response_size:
                raise ValueError("Langjue quick command exceeds the negotiated write size")

        await self._write_gatt_with_retry(
            link.writer.uuid,
            command,
            characteristic=link.writer,
            expected_client=link.client,
            response=response,
            cancel_event=event,
            before_write=require_current,
            track_command_write=not setup,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            command_factory=command_factory,
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._send(
            self._live(),
            command,
            cancel_event or self._coordinator.cancel_command,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
        )

    @property
    def supports_motor_control(self) -> bool:
        return bool(self._axes)

    @property
    def execution(self) -> ExecutionCapabilities:
        if not self._axes:
            return NO_EXECUTION_CAPABILITIES
        # All three apps keep one direction per motor in a shared vector, so a
        # second press adds its motor to the ones already moving.
        return replace(STREAM_HOLD, concurrent=frozenset(f"motor:{motor}" for motor in self._axes))

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        names = {"back": "head", "legs": "langjue_foot", "pillow": "langjue_head_tilt"}
        if self._head_foot and self._profile is not app.REST_ASSIST:
            names = {}
        return tuple(
            MotorControlSpec(
                motor,
                names.get(motor, motor),
                lambda ctrl, axis=axis: cast(LangjueController, ctrl)._move(axis, up=True),
                lambda ctrl, axis=axis: cast(LangjueController, ctrl)._move(axis, up=False),
                lambda ctrl: ctrl.stop_all(),
                stop_scope="side",
                timed_move_fn=lambda ctrl, up, ms, axis=axis: cast(LangjueController, ctrl)._move(
                    axis, up=up, duration_ms=ms,
                ),
            )
            for motor, axis in self._axes.items()
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        if self._head_foot and self._profile is not app.REST_ASSIST:
            return ("back_up", "back_down", "legs_up", "legs_down")
        return ()

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options or not 1 <= duration_ms <= 30_000:
            raise ValueError(
                "Choose a confirmed Langjue direction and hold it for up to 30 seconds"
            )

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        motor, _, direction = control.rpartition("_")
        await self._move(self._axes[motor], up=direction == "up", duration_ms=self.leased_hold_ms(duration_ms))

    def _validate_axis(self, link: _Link, axis: int) -> None:
        if self._profile is not app.REST_ASSIST and self._layout is None:
            if not self._head_foot or link.motor_count != 2:
                raise ValueError("Directional control requires the confirmed two-motor layout")
        if axis >= link.motor_count:
            raise invalid("langjue_motor_slot_unavailable")

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        super().validate_timed_movement(motor, direction, duration_ms)
        link = self._link
        if link is not None and link.motor_count and self._axes[motor] >= link.motor_count:
            raise invalid("langjue_motor_slot_unavailable")

    async def _send_motion_frame(
        self,
        link: _Link,
        frame: bytes,
        event: asyncio.Event,
        on_submit: Callable[[], None],
        *,
        caller_is_cancelling: Callable[[], bool],
        deadline: float | None = None,
    ) -> bool:
        """Wait cancellably for admission and settle only the submitted write."""
        admitted = False

        async def write() -> None:
            self._record_command_trace(
                link.writer.uuid, frame, response=False, characteristic=link.writer
            )
            await link.client.write_gatt_char(link.writer, frame, response=False)
            note_frame_written(event)
            if frame[4] == Op.MOTION:
                self._position_ended()

        try:
            async with self._ble_lock:
                now = asyncio.get_running_loop().time()
                context = current_command_context()
                lease_deadline = context.hold_deadline if context is not None else None
                scheduler_caller = context.caller_is_cancelling if context is not None else None
                if (
                    event.is_set()
                    or caller_is_cancelling()
                    or (scheduler_caller is not None and scheduler_caller())
                    or (deadline is not None and now >= deadline)
                    or (lease_deadline is not None and now >= lease_deadline)
                ):
                    note_frame_skipped()
                    return False
                if not self._is_current(link):
                    raise ConnectionError("Langjue command belongs to a previous connection")
                if (
                    max(len(frame), link.motor_count + 6)
                    > link.writer.max_write_without_response_size
                ):
                    raise ValueError(
                        "Langjue quick command or STOP exceeds the negotiated write size"
                    )
                admit_frame(event)
                admitted = True
                on_submit()
                await settled(write(), eager_start=True)
        except asyncio.CancelledError:
            if not admitted:
                note_frame_skipped()
            raise
        return True

    async def _move(self, axis: int, *, up: bool, duration_ms: int | None = None) -> None:
        link = self._live(motion=True)
        self._validate_axis(link, axis)
        event = self._coordinator.cancel_command
        if event.is_set():
            note_frame_skipped()
            return
        frame = codec.motion(link.motor_count, axis, up=up)
        interval_ms = app.MOTOR_REFRESH_MS
        loop = asyncio.get_running_loop()
        if duration_ms is None:
            duration_ms = self.motor_pulse_settings()[0] * interval_ms
        deadline = loop.time() + duration_ms / 1000
        caller_is_cancelling = capture_caller_cancellation()
        submitted = False

        def on_submit() -> None:
            nonlocal submitted
            if not submitted:
                self._bind_paired_abort_stop(link)
            submitted = True

        async def release() -> None:
            if submitted:
                await self._release(link)

        async with self.releasing(release):
            timeout = asyncio.timeout_at(deadline)
            try:
                async with timeout:
                    while not event.is_set():
                        until = min(deadline, loop.time() + interval_ms / 1000)
                        if not await cancellable(
                            self._send_motion_frame(
                                link,
                                frame,
                                event,
                                on_submit,
                                deadline=deadline,
                                caller_is_cancelling=caller_is_cancelling,
                            ),
                            event,
                        ):
                            break
                        if (remaining := until - loop.time()) > 0:
                            with suppress(TimeoutError):
                                async with asyncio.timeout(remaining):
                                    await event.wait()
            except TimeoutError:
                if not timeout.expired():
                    raise

    @property
    def stream_press_ms(self) -> int:
        return self.motor_pulse_settings()[0] * app.MOTOR_REFRESH_MS

    @property
    def stream_tick_s(self) -> float:
        return app.MOTOR_REFRESH_MS / 1000

    @asynccontextmanager
    async def stream_session(self) -> AsyncGenerator[None]:
        self._stream_link = self._live(motion=True)
        self._stream_submitted = False
        try:
            yield
        finally:
            self._stream_link = None

    async def write_stream_tick(self, members: tuple[StreamMember, ...]) -> None:
        link = self._stream_link
        assert link is not None
        axes = {self._axes[member.motor]: member.action == "up" for member in members}
        for axis in axes:
            self._validate_axis(link, axis)

        def submitted() -> None:
            self._stream_submitted = True

        await self._send_motion_frame(
            link,
            codec.motion_vector(link.motor_count, axes),
            self._coordinator.cancel_command,
            submitted,
            caller_is_cancelling=capture_caller_cancellation(),
            deadline=min(member.deadline for member in members),
        )

    async def end_stream_member(
        self, member: StreamMember, remaining: tuple[StreamMember, ...],
    ) -> None:
        if not remaining:
            return  # release_stream follows.
        replaced = member.outcome is CommandOutcome.REPLACED
        if member.lease is None and (replaced or member.outcome is CommandOutcome.EXPIRED):
            # A press or timed move that ran its time is no let-go, so the others
            # finish theirs. The apps only drop a motor by releasing them all, so
            # send that release; the next tick presses the others again.
            link = self._stream_link
            if self._stream_submitted and link is not None:
                await self._send(
                    link, codec.motion(link.motor_count), asyncio.Event()
                )
        elif not replaced:
            raise StreamReleaseRequired

    async def release_stream(self) -> None:
        if self._stream_submitted and self._stream_link is not None:
            await self._release(self._stream_link)

    async def _release(self, link: _Link) -> None:
        if not self._is_current(link):
            raise ConnectionError("Langjue disconnected before STOP could be sent")
        await self._send(
            link, codec.motion(link.motor_count), asyncio.Event()
        )
        if (context := current_command_context()) is not None:
            context.cleanup_stop_sent = True
            link.cleanup_context = context

    def _bind_paired_abort_stop(self, link: _Link) -> None:
        context = current_command_context()
        if context is None or context.group_id is None:
            return

        async def stop_on_original(operation: CommandContext) -> None:
            if not operation.cleanup_stop_sent and self._is_current(link):
                await self._release(link)

        context.paired_abort_stop = stop_on_original

    @property
    def reconnect_for_explicit_stop(self) -> bool:
        return True

    async def stop_all(self) -> None:
        link = self._live(motion=True)
        pending = self._position_may_run
        if not pending and (context := current_command_context()) is not None:
            for preempted in context.preempted_contexts:
                if preempted is link.cleanup_context and preempted.cleanup_stop_sent:
                    preempted.cleanup_stop_sent = False
                    return
        axis = self._axes.get("back")
        if (
            not pending or axis is None or axis >= link.motor_count
            or self._layout is None and not self._rest_assist and link.motor_count != 2
        ):
            await settled(self._release(link))
            return
        frame = codec.motion(link.motor_count, axis, up=True)
        await self._press_then_stop(
            lambda: self._send(link, frame, asyncio.Event()),
            lambda: self._release(link),
            repeat=True,
            interval_s=app.MOTOR_REFRESH_MS / 1000,
        )

    async def move_head_up(self) -> None:
        await self._move(0, up=True)

    async def move_head_down(self) -> None:
        await self._move(0, up=False)

    async def move_feet_up(self) -> None:
        await self._move(1, up=True)

    async def move_feet_down(self) -> None:
        await self._move(1, up=False)

    move_back_up = move_head_up
    move_back_down = move_head_down
    move_legs_up = move_feet_up
    move_legs_down = move_feet_down
    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all

    async def _preset(self, mode: int) -> None:
        link = self._live(motion=True)
        event = self._coordinator.cancel_command
        if event.is_set():
            note_frame_skipped()
            return
        submitted = False

        def on_submit() -> None:
            nonlocal submitted
            if mode in app.PRESETS.values():
                self._admit_quick_tap(link, "flat_light" if mode == app.PRESETS["flat"] else "preset")
            self._bind_paired_abort_stop(link)
            submitted = True
            if "back" in self._axes:
                self._position_started()

        completed = False

        async def release() -> None:
            if submitted and not completed:
                await self._release(link)

        # A successful tap is one shot. An interrupted or failed submitted
        # write may already have started the bed.
        async with self.releasing(release):
            await cancellable(
                self._send_motion_frame(
                    link,
                    codec.preset(mode),
                    event,
                    on_submit,
                    caller_is_cancelling=capture_caller_cancellation(),
                ),
                event,
            )
            completed = True

    async def preset_flat(self) -> None:
        await self._preset(app.PRESETS["flat"])

    async def preset_zero_g(self) -> None:
        await self._preset(app.PRESETS["zero_g"])

    async def preset_reading(self) -> None:
        await self._preset(app.PRESETS["reading"])

    async def preset_anti_snore(self) -> None:
        await self._preset(app.PRESETS["anti_snore"])

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self._preset(app.MEMORY_MODES[memory_num - 1])

    async def program_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self.write_command(
            codec.preset(app.MEMORY_MODES[memory_num - 1], save=True)
        )

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_reading(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return len(app.MEMORY_MODES)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        presets = tuple(
            ControllerButtonSpec(
                f"langjue_{key}",
                name,
                lambda ctrl, mode=app.PRESETS[key]: cast(LangjueController, ctrl)._preset(mode),
                translation_key=PRESET_KEY,
                translation_placeholders={"action": name},
                card=CARD_PRESETS,
                invalidates_position=True,
            )
            for key, name in app.EXTRA_PRESETS.items()
        )
        # Every app's clock page reads and shows the stored alarm.
        alarm = ControllerButtonSpec(
            "langjue_alarm_refresh", "Refresh alarm",
            lambda ctrl: cast(LangjueController, ctrl)._refresh_alarm(),
            translation_key="langjue_alarm_refresh", diagnostic=True, inspection=True,
        )
        if self._profile is app.REST_ASSIST:
            if not self._has_massage:
                return (*presets, alarm)
            return (
                *presets, alarm,
                massage_button(
                    "langjue_massage_refresh", "Refresh massage state",
                    lambda ctrl: cast(LangjueController, ctrl)._read_massage(), diagnostic=True,
                ),
            )
        if not self._has_massage:
            return (*presets, alarm)
        return (
            *presets,
            alarm,
            massage_button(
                "langjue_massage_start",
                "Start massage",
                lambda ctrl: cast(LangjueController, ctrl)._start_massage(),
            ),
            *(
                massage_button(
                    f"langjue_massage_pattern_{pattern}",
                    f"Massage Type {pattern}",
                    lambda ctrl, value=pattern: cast(LangjueController, ctrl)._set_massage(
                        "pattern", value
                    ),
                )
                for pattern in app.MASSAGE_PATTERNS
            ),
            massage_button(
                "langjue_massage_refresh",
                "Refresh massage state",
                lambda ctrl: cast(LangjueController, ctrl)._read_massage(),
                diagnostic=True,
            ),
        )

    @property
    def supports_lights(self) -> bool:
        return self._has_light

    @property
    def supports_discrete_light_control(self) -> bool:
        return self._has_light

    @property
    def supports_light_state_feedback(self) -> bool:
        return self._has_light

    @property
    def reads_light_state_on_connect(self) -> bool:
        return self._has_light

    async def lights_on(self) -> None:
        await self._light(True)

    async def lights_off(self) -> None:
        await self._light(False)

    async def _light(self, enabled: bool) -> None:
        if not self._has_light:
            raise ValueError("Enable light controls for this bed in Configure")
        link = self._live()
        self._admit_quick_tap(link, "flat_light")
        await self._send(
            link, codec.light(enabled), self._coordinator.cancel_command,
        )

    def _admit_quick_tap(self, link: _Link, group: str) -> None:
        if self._profile is not app.REST_ASSIST:
            return
        now = asyncio.get_running_loop().time()
        if now < link.quick_taps.get(group, 0):
            raise invalid("langjue_control_cooldown")
        link.quick_taps[group] = now + app.QUICK_TAP_COOLDOWN_MS / 1000

    @property
    def supports_massage(self) -> bool:
        return self._has_massage

    @property
    def supports_massage_intensity_control(self) -> bool:
        return self._has_massage

    @property
    def supports_massage_timer(self) -> bool:
        return self._has_massage

    @property
    def reports_massage_state(self) -> bool:
        return self._has_massage

    @property
    def supports_massage_off_control(self) -> bool:
        return self._has_massage and self._profile is not app.REST_ASSIST

    @property
    def massage_intensity_zones(self) -> list[str]:
        return list(app.MASSAGE_ZONES) if self._has_massage else []

    @property
    def massage_intensity_max(self) -> int:
        return 3

    @property
    def massage_timer_options(self) -> list[int]:
        return list(app.MASSAGE_TIMERS)

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False

    async def _standard(self, frame: bytes) -> None:
        await self._send(self._live(), frame, self._coordinator.cancel_command, response=True)

    def _massage_frame(self, setting: str, value: int) -> bytes:
        if not self._has_massage:
            raise ValueError("Enable massage controls for this bed in Configure")
        if setting in app.MASSAGE_ZONES:
            return codec.massage_level(app.MASSAGE_ZONES[setting], value)
        if setting == "timer" and value in app.MASSAGE_TIMERS:
            return codec.frame(Op.MASSAGE_TIMER, 2, bytes((0, app.MASSAGE_TIMERS[value])))
        if setting == "pattern" and value in app.MASSAGE_PATTERNS:
            return codec.frame(Op.MASSAGE_PATTERN, 2, bytes((0, value)))
        raise ValueError("Unknown Langjue massage setting or value")

    async def _write_massage(
        self, link: _Link, event: asyncio.Event, setting: str, value: int
    ) -> None:
        frame = self._massage_frame(setting, value)
        if event.is_set():
            note_frame_skipped()
            return
        if setting in app.MASSAGE_ZONES:
            updates = (massage_intensity(setting)(value),)
        elif setting == "timer":
            updates = (MASSAGE_TIMER_MINUTES(value),)
        elif setting == "pattern" and self._profile is app.REST_ASSIST:
            updates = (MASSAGE_MODE(str(value)),)
        else:
            updates = ()
        try:
            with self.sent_state(*updates, is_current=lambda: self._is_current(link)):
                await self._send(link, frame, event, response=True)
        finally:
            if self._profile is app.REST_ASSIST and setting in app.MASSAGE_ZONES and self._is_current(link):
                self._publish_massage_power()

    def _publish_massage_power(self) -> None:
        state = self._coordinator.controller_state
        head, foot = state.get(massage_intensity("head")), state.get(massage_intensity("foot"))
        active = True if head or foot else None if head is None or foot is None else False
        self.forward_controller_state_updates(MASSAGE_ACTIVE(active))

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if not self._has_massage or self._profile is not app.REST_ASSIST:
            return ()
        return (ControllerSelectSpec(
            str(MASSAGE_MODE), str(MASSAGE_MODE), MASSAGE_MODE,
            tuple(str(pattern) for pattern in app.MASSAGE_PATTERNS),
            lambda ctrl, value: cast(LangjueController, ctrl)._set_massage("pattern", int(value)),
            card=CARD_MASSAGE,
        ),)

    async def _set_massage(self, setting: str, value: int) -> None:
        await self._write_massage(self._live(), self._coordinator.cancel_command, setting, value)

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if zone not in app.MASSAGE_ZONES:
            raise ValueError("Choose the head or foot massage zone")
        await self._set_massage(zone, level)

    async def set_massage_timer(self, minutes: int) -> None:
        await self._set_massage("timer", minutes)

    async def _massage_sequence(
        self, steps: tuple[tuple[int, app.MassageSetting, int], ...]
    ) -> None:
        link = self._live()
        event = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        start = loop.time()
        for offset_ms, setting, value in steps:
            if (delay := start + offset_ms / 1000 - loop.time()) > 0:
                await asyncio.sleep(delay)
            if event.is_set():
                break
            await self._write_massage(link, event, setting, value)

    async def _start_massage(self) -> None:
        await self._massage_sequence(app.MASSAGE_START)

    async def massage_off(self) -> None:
        await self._massage_sequence(app.MASSAGE_STOP)

    async def _set_massage_power(self, enabled: bool) -> None:
        await self._massage_sequence(app.MASSAGE_START if enabled else app.MASSAGE_STOP)

    async def _read_massage(self) -> None:
        if not self._has_massage:
            raise ValueError("Enable massage controls for this bed in Configure")
        link = self._live()
        event = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        start = loop.time()
        for offset_ms, op, payload in app.MASSAGE_QUERIES:
            if (delay := start + offset_ms / 1000 - loop.time()) > 0:
                await asyncio.sleep(delay)
            if event.is_set():
                break
            frame = codec.frame(op, len(payload), payload)
            await self._send(link, frame, event, response=True)

    @property
    def supports_clock_sync(self) -> bool:
        return True

    @property
    def alarm_capability(self) -> AlarmCapability:
        return AlarmCapability(
            wake_actions=tuple(app.ALARM_ACTIONS),
            weekdays=True,
            requires_wake_action=True,
            live_check=True,
        )

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        link = self._live(motion=alarm.enabled)
        link.checked_alarm = None
        if not alarm.enabled:
            reply = await self._query(
                link, Op.READ_ALARM, self._alarm_query, self._coordinator.cancel_command, setup=True
            )
            try:
                codec.alarm_enabled(reply.payload, False, rest_assist=self._rest_assist)
            except ValueError as err:
                raise rejected(err) from err
        if not self._is_current(link):
            raise invalid("bed_changed")
        link.checked_alarm = alarm

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if alarm.enabled:
            self._alarm_frame(alarm)

    def _alarm_frame(self, alarm: AlarmRequest) -> bytes:
        action = app.ALARM_ACTIONS.get(alarm.wake_action, 0)
        return codec.alarm(action, alarm.weekdays, alarm.hour, alarm.minute)

    def _publish_alarm(self, payload: bytes | None) -> None:
        self.forward_controller_state_updates(ALARM_ENABLED(payload[1] == 1 if payload else None))
        time, days, action = None, None, None
        # A zero recurrence or wake method is no configured alarm.
        if payload is not None and payload[2] and payload[3]:
            recurrence, method, mask, hour, minute = payload[2:7]
            if hour in range(24) and minute in range(60):
                time = f"{hour:02}:{minute:02}"
            if recurrence in (1, 2):
                days = tuple(day for i, day in enumerate(WEEKDAYS) if mask & (1 << i)) if recurrence == 2 else ()
            action = next((name for name, code in app.ALARM_ACTIONS.items() if code == method), None)
        self.forward_controller_state_updates(ALARM_TIME(time), ALARM_WEEKDAYS(days), ALARM_WAKE_ACTION(action))

    async def _refresh_alarm(self) -> None:
        await self._query(self._live(), Op.READ_ALARM, self._alarm_query, self._coordinator.cancel_command)

    async def sync_clock(self) -> None:
        await self._standard(codec.clock(dt_util.now()))

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        link = self._live(motion=alarm.enabled)

        def encode() -> bytes:
            if link.checked_alarm != alarm:
                raise invalid("bed_changed")
            # Use the latest valid record at dispatch on the checked link.
            # A second read here could fail after another target has changed.
            if alarm.enabled:
                self._live(motion=True)
                return self._alarm_frame(alarm)
            try:
                return codec.alarm_enabled(
                    link.alarm_payload or b"", False, rest_assist=self._rest_assist
                )
            except ValueError as err:
                raise rejected(err) from err

        event = self._coordinator.cancel_command
        if alarm.enabled:
            if link.checked_alarm != alarm:
                raise invalid("bed_changed")
            await self._send(link, codec.clock(dt_util.now()), event, response=True)
            recheck_next_frame()
        await self._write_alarm(link, encode, event)

    async def _set_alarm_enabled(self, enabled: bool) -> None:
        link = self._live(motion=enabled)
        event = self._coordinator.cancel_command

        def encode() -> bytes:
            payload = link.alarm_payload or b""
            try:
                frame = codec.alarm_enabled(payload, enabled, rest_assist=self._rest_assist)
                if enabled:
                    self._live(motion=True)
                    mode, action, mask, hour, minute = payload[2:7]
                    if (
                        mode not in (1, 2)
                        or action not in app.ALARM_ACTIONS.values()
                        or hour not in range(24)
                        or minute not in range(60)
                        or (self._profile is not app.REST_ASSIST and (
                            mask != 0 if mode == 1 else not 1 <= mask <= 0x7F
                        ))
                    ):
                        raise ValueError("The bed did not report a programmable alarm")
            except ValueError as err:
                raise rejected(err) from err
            return frame

        await self._query(link, Op.READ_ALARM, self._alarm_query, event)
        await self._write_alarm(link, encode, event)

    async def _write_alarm(
        self, link: _Link, encode: Callable[[], bytes], event: asyncio.Event
    ) -> None:
        def prepare() -> bytes:
            frame = encode()
            link.checked_alarm = None
            link.alarm_payload = None
            self._publish_alarm(None)
            return frame

        await self._send(link, b"", event, response=True, command_factory=prepare)
        if self._is_current(link) and not event.is_set():
            await self._send(link, self._alarm_query, event, response=True)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        alarm = (
            ControllerSwitchSpec(
                "langjue_alarm_enabled",
                "langjue_alarm_enabled",
                lambda ctrl, enabled: cast(LangjueController, ctrl)._set_alarm_enabled(enabled),
                state_key=ALARM_ENABLED,
                command_admission=partial(
                    reserve_alarm_receivers, self._coordinator.hass, (self._coordinator.address,)
                ),
            ),
        )
        if self._profile is not app.REST_ASSIST or not self._has_massage:
            return alarm
        return (*alarm, ControllerSwitchSpec(
            "langjue_massage_power", "langjue_massage_power",
            lambda ctrl, enabled: cast(LangjueController, ctrl)._set_massage_power(enabled),
            state_key=MASSAGE_ACTIVE, card=CARD_MASSAGE,
        ))

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (ControllerStateSensorSpec(
            str(ALARM_TIME), str(ALARM_TIME), ALARM_TIME, "mdi:alarm",
            attribute_keys=(ALARM_WEEKDAYS, ALARM_WAKE_ACTION),
            entity_registry_enabled_default=True, entity_category=None,
        ),)


async def build_controller(ctx: BuildContext) -> LangjueController:
    return LangjueController(ctx.coordinator, app.selected_profile(ctx.variant))
