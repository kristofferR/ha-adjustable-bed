"""Connection-owned SHUS comfort controls."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from contextvars import Context
from dataclasses import asdict, dataclass, field, replace
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak.exc import (
    BleakDBusError,
    BleakError,
    BleakGATTProtocolError,
    BleakGATTProtocolErrorCode,
)
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...card import CARD_CLIMATE, CARD_PRESETS
from ...codec import shus as codec
from ...command_scheduler import note_frame_skipped
from ...const import CONF_PRODUCT_TYPE, CONF_SHUS_LIFT_LAYOUT
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, invalid
from ...execution import NO_EXECUTION_CAPABILITIES, STREAM_HOLD, ExecutionCapabilities
from ...profiles import shus as app
from ..base import BedController, require_controller
from ..cancellation import cancellable
from ..entity_specs import (
    POSITION_UNIT_PERCENT,
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
    PositionNumberSpec,
    build_position_number_spec,
    sleep_rate_sensor_spec,
)
from ..gatt_write import GattWriteDeadlineExpired

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext
    from ..lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)

HEAT: Final = StateKey[int | None]("shus_heat")
MODE: Final = StateKey[str | None]("shus_mode")
BODY: Final = (
    StateKey[int | None]("shus_left_firmness"),
    StateKey[int | None]("shus_right_firmness"),
)
WAIST: Final = (
    StateKey[int | None]("shus_left_waist_firmness"),
    StateKey[int | None]("shus_right_waist_firmness"),
)
# What the app's firmness pages show the bed reporting now, left then right.
CURRENT_BODY: Final = (
    StateKey[int | None]("shus_left_current_firmness"),
    StateKey[int | None]("shus_right_current_firmness"),
)
CURRENT_WAIST: Final = (
    StateKey[int | None]("shus_left_current_waist_firmness"),
    StateKey[int | None]("shus_right_current_waist_firmness"),
)
# The app's data page shows each sleeper's rates from the bed's own reports.
HEART: Final = (StateKey[int | None]("shus_left_heart_rate"), StateKey[int | None]("shus_right_heart_rate"))
BREATH: Final = (
    StateKey[int | None]("shus_left_breathing_rate"),
    StateKey[int | None]("shus_right_breathing_rate"),
)
# The app scales a reported waist value by this for display.
WAIST_DISPLAY_SCALE: Final = 0.625


def _rate(value: int) -> int | None:
    """Zero means nobody to measure."""
    return value or None


@dataclass(frozen=True, slots=True)
class _Sample[T]:
    value: T
    at: float = field(default_factory=lambda: asyncio.get_running_loop().time())

    def fresh(self) -> bool:
        return asyncio.get_running_loop().time() - self.at <= app.FEEDBACK_MAX_AGE


@dataclass(frozen=True, slots=True)
class _PendingMode:
    value: codec.Mode


@dataclass(slots=True)
class _PendingInflation:
    value: codec.Schedule
    previous: codec.Schedule | None = None


@dataclass(slots=True)
class _Link:
    client: BleakClient
    writer: BleakGATTCharacteristic
    notifier: BleakGATTCharacteristic
    response: bool
    stream: codec.Stream = field(default_factory=codec.Stream)
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    cancel: asyncio.Event = field(default_factory=asyncio.Event)
    ready: bool = False
    heartbeat_armed: bool = True
    pending_firmness: tuple[int, int] | None = None
    pending_mode: _PendingMode | None = None
    pending_inflation: _PendingInflation | None = None
    body: _Sample[codec.Body] | None = None
    waist: _Sample[codec.Waist] | None = None
    settings: _Sample[codec.Settings] | None = None
    lift_targets: dict[str, _Sample[int]] = field(default_factory=dict)
    lift_locked: asyncio.Event = field(default_factory=asyncio.Event)
    status: dict[int, int] = field(default_factory=dict)
    traction_end: list[int] = field(default_factory=lambda: [0, 0])
    gauge_cancel: asyncio.Event | None = None
    task: asyncio.Task[None] | None = None

    def check_lift(self, locked: asyncio.Event) -> None:
        if locked.is_set() or (
            self.pending_mode is not None and self.pending_mode.value == codec.Mode.CHILD
        ):
            raise invalid("shus_child_mode")


def select_gatt(
    client: BleakClient,
    address: str,
) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic]:
    """Qualify the selected address and exact characteristic roles without I/O."""
    if not client.is_connected:
        raise BedNotConnectedError()
    if client.address.casefold() != address.casefold():
        raise BedNotConnectedError("shus_address")
    writers, notifiers = [], []
    for service in client.services:
        for characteristic in service.characteristics:
            if characteristic.uuid.lower() == codec.WRITE_UUID:
                writers.append(characteristic)
            elif characteristic.uuid.lower() == codec.NOTIFY_UUID:
                notifiers.append(characteristic)
    if (
        len(writers) != 1
        or len(notifiers) != 1
        or not {"write", "write-without-response"}.intersection(writers[0].properties)
        or "notify" not in notifiers[0].properties
        or writers[0].handle == notifiers[0].handle
    ):
        raise BedNotConnectedError("shus_gatt_unavailable")
    return writers[0], notifiers[0]


def _number(value: float, levels: range) -> int:
    if isinstance(value, bool) or value not in levels:
        raise invalid("shus_invalid_level", minimum=levels[0], maximum=levels[-1], step=levels.step)
    return int(value)


def _write_not_permitted(error: BleakDBusError | BleakGATTProtocolError) -> bool:
    if isinstance(error, BleakGATTProtocolError):
        return error.code == BleakGATTProtocolErrorCode.WRITE_NOT_PERMITTED
    return error.dbus_error == "org.bluez.Error.NotPermitted"


def weekday_mask(weekdays: Sequence[int]) -> int:
    if not weekdays or any(type(day) is not int or day not in range(7) for day in weekdays):
        raise invalid("shus_schedule_weekdays")
    return sum(1 << day for day in set(weekdays))


class _SessionBusy(Exception):
    """A foreground command owns the SHUS lane."""


class _AtLimit(Exception):
    """A held lift key reached its bound before this step."""


async def _heat(controller: BedController, value: float) -> None:
    await require_controller(controller, ShusController).set_heat(value)


async def _mode(controller: BedController, value: str) -> None:
    await require_controller(controller, ShusController).set_mode(value)


async def _firmness(index: int, controller: BedController, value: float) -> None:
    await require_controller(controller, ShusController).set_firmness(index, value)


class ShusController(BedController):
    """Comfort controls on one explicitly selected SHUS receiver."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        layout: app.Layout,
        lift: app.LiftLayout = app.LiftLayout.NONE,
    ) -> None:
        super().__init__(coordinator)
        self.layout = layout
        self.lift = lift
        self._memories: dict[str, tuple[int, int]] = {}
        self._link: _Link | None = None
        self._clock_client: BleakClient | None = None
        self._clock_attempted = False
        self._clock_sent = False

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.WRITE_UUID

    @property
    def supports_motor_control(self) -> bool:
        return self.lift is not app.LiftLayout.NONE

    @property
    def execution(self) -> ExecutionCapabilities:
        return STREAM_HOLD if self.supports_motor_control else NO_EXECUTION_CAPABILITIES

    @property
    def supports_position_feedback(self) -> bool:
        return self.supports_motor_control

    @property
    def supports_direct_position_control(self) -> bool:
        return self.supports_motor_control

    @property
    def supports_combined_position_control(self) -> bool:
        return self.supports_motor_control

    @property
    def _lift_axes(self) -> tuple[str, ...]:
        if self.lift is app.LiftLayout.SPLIT:
            return ("back", "right_back", "legs")
        if self.lift is app.LiftLayout.WHOLE:
            return ("back", "legs")
        return ()

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        def spec(axis: str) -> MotorControlSpec:
            def move(direction: int, controller: BedController):
                return require_controller(controller, ShusController)._move_lift((axis,), direction)

            async def timed(controller: BedController, up: bool, duration_ms: int) -> None:
                await require_controller(controller, ShusController)._move_lift(
                    (axis,), 1 if up else -1, duration_ms
                )

            label = "shus_left_back" if axis == "back" and self.lift is app.LiftLayout.SPLIT else axis
            return MotorControlSpec(
                axis, label, partial(move, 1), partial(move, -1), lambda ctrl: ctrl.stop_all(),
                position_key=axis, max_angle=app.LIFT_LIMITS[axis], timed_move_fn=timed,
                scheduler_resource="*",
            )

        return tuple(spec(axis) for axis in self._lift_axes)

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        return tuple(
            replace(
                build_position_number_spec(
                    "legs" if motor.key == "legs" else "back",
                    max_value=motor.max_angle, unit=POSITION_UNIT_PERCENT,
                    key=f"{motor.translation_key}_position", position_key=motor.key,
                ),
                open_fn=motor.open_fn, close_fn=motor.close_fn,
                stop_fn=motor.stop_fn, motor=motor.translation_key,
            )
            for motor in self.motor_control_specs
        )

    @property
    def supports_preset_flat(self) -> bool:
        return self.supports_motor_control

    @property
    def supports_preset_tv(self) -> bool:
        return self.supports_motor_control

    @property
    def supports_stop_all(self) -> bool:
        return False

    @property
    def memory_slot_count(self) -> int:
        return len(self._lift_axes) - 1 if self.supports_motor_control else 0

    @property
    def supports_memory_presets(self) -> bool:
        return self.supports_motor_control

    @property
    def supports_memory_programming(self) -> bool:
        return self.supports_motor_control

    @property
    def persisted_app_state(self) -> dict[str, object]:
        return {"lift_memories": dict(self._memories)}

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        stored = state.get("lift_memories")
        if not isinstance(stored, dict):
            return
        self._memories = {
            key: (pair[0], pair[1])
            for key, pair in stored.items()
            if key in ("whole", "back", "right_back")
            and isinstance(pair, (list, tuple)) and len(pair) == 2
            and type(pair[0]) is int and 0 <= pair[0] <= app.LIFT_LIMITS["back"]
            and type(pair[1]) is int and 0 <= pair[1] <= app.LIFT_LIMITS["legs"]
        }

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_clock_sync(self) -> bool:
        return True

    @property
    def alarm_capability(self) -> AlarmCapability:
        return AlarmCapability(weekdays=True, time_to_turn_off=True)

    async def move_head_up(self) -> None:
        await self._move_lift(("back",), 1)

    async def move_head_down(self) -> None:
        await self._move_lift(("back",), -1)

    async def move_feet_up(self) -> None:
        await self._move_lift(("legs",), 1)

    async def move_feet_down(self) -> None:
        await self._move_lift(("legs",), -1)

    move_back_up = move_head_up
    move_back_down = move_head_down
    move_legs_up = move_feet_up
    move_legs_down = move_feet_down

    async def stop_all(self) -> None:
        """The motion owner replays the cached target on cancellation."""
        if not self.supports_motor_control:
            raise invalid("shus_motion_unavailable")

    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        """Require the typed actions that validate the session and payload."""
        raise invalid("shus_motion_unavailable")

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        # The app does not read Device Information or probe an auxiliary route.
        return True

    def _current(self, link: _Link) -> bool:
        return (
            self._link is link
            and self.client is link.client
            and link.client.is_connected
            and self._coordinator.controller is self
            and not link.cancel.is_set()
        )

    def _live(self, expected: _Link | None = None) -> _Link:
        link = self._link
        if (
            link is None
            or not link.ready
            or not self._current(link)
            or expected is not None
            and link is not expected
        ):
            raise BedNotConnectedError()
        return link

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        self._notify_callback = callback
        if (active := self._link) is not None and active.ready and self._current(active):
            return
        client = self.client
        if client is None:
            raise BedNotConnectedError()
        writer, notifier = select_gatt(client, self._coordinator.address)
        self._retire_link()
        if client is not self._clock_client:
            self._clock_client = client
            self._clock_attempted = self._clock_sent = False
        link = self._link = _Link(
            client, writer, notifier, "write-without-response" not in writer.properties
        )
        try:
            await client.start_notify(
                notifier, lambda sender, data: self._receive(link, sender, bytes(data))
            )
            if not self._current(link):
                raise BedNotConnectedError()
        except Exception, asyncio.CancelledError:
            if self._link is link:
                self._retire_link()
            raise
        link.ready = True

        def launch() -> asyncio.Task[None]:
            return self._coordinator.entry.async_create_background_task(
                self._coordinator.hass, self._maintain(link), name="SHUS comfort session"
            )

        link.task = Context().run(launch)

    def on_disconnect(self) -> None:
        self._retire_link()
        self._clock_client = None
        self._clock_attempted = self._clock_sent = False

    def _retire_link(self) -> None:
        link, self._link = self._link, None
        if link is None:
            return
        # Live readings mean nothing once the link that reported them is gone.
        self.forward_controller_state_updates(
            *(key(None) for key in (*CURRENT_BODY, *CURRENT_WAIST, *HEART, *BREATH))
        )
        link.cancel.set()
        link.changed.set()
        if link.gauge_cancel is not None:
            link.gauge_cancel.set()
        if link.task is not None and not link.task.done():
            link.task.cancel()

    def on_connection_release(self, reason: str) -> None:
        if (link := self._link) is not None:
            link.cancel.set()
            link.changed.set()
            if link.gauge_cancel is not None:
                link.gauge_cancel.set()

    async def stop_keepalive(self) -> None:
        if (link := self._link) is not None and (task := link.task) is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def stop_notify(self) -> None:
        link = self._link
        self._retire_link()
        if link is None:
            return
        if link.task is not None:
            await asyncio.gather(link.task, return_exceptions=True)
        if link.ready and link.client.is_connected:
            await link.client.stop_notify(link.notifier)

    def _receive(self, link: _Link, sender: BleakGATTCharacteristic, value: bytes) -> None:
        if not self._current(link) or sender.handle != link.notifier.handle:
            return
        if self._raw_notify_callback is not None:
            self._raw_notify_callback(codec.NOTIFY_UUID, value)
        for event in link.stream.feed(value):
            if isinstance(event, codec.Body):
                link.body = _Sample(event)
                self._accept_firmness(link, 0, event.firmness)
                updates = [
                    HEAT(event.heat if event.heat in app.HEAT_LEVELS else None),
                    HEART[0](_rate(event.heart)),
                    BREATH[0](_rate(event.breath)),
                ]
                if self.layout is not app.Layout.HEAT:
                    updates.extend(
                        key(level if level in app.BODY_LEVELS else None)
                        for key, level in zip(BODY, event.firmness.setpoints, strict=True)
                    )
                    updates.extend(
                        key(value & 255)
                        for key, value in zip(CURRENT_BODY, event.firmness.current, strict=True)
                    )
                self.forward_controller_state_updates(*updates)
            elif isinstance(event, codec.Vitals):
                self.forward_controller_state_updates(
                    HEART[1](_rate(event.heart)), BREATH[1](_rate(event.breath))
                )
            elif isinstance(event, codec.Waist):
                link.waist = _Sample(event)
                self._accept_firmness(link, 2, event.firmness)
                if self.layout is app.Layout.TWO:
                    self.forward_controller_state_updates(
                        *(
                            key(level if level in app.WAIST_LEVELS else None)
                            for key, level in zip(WAIST, event.firmness.setpoints, strict=True)
                        ),
                        *(
                            key(int(WAIST_DISPLAY_SCALE * (value & 255)))
                            for key, value in zip(CURRENT_WAIST, event.firmness.current, strict=True)
                        ),
                    )
            elif isinstance(event, codec.Settings):
                link.settings = _Sample(event)
                # An unlock permits a new gesture, never one blocked earlier in this report.
                if event.mode == codec.Mode.CHILD:
                    link.lift_locked.set()
                elif link.lift_locked.is_set():
                    link.lift_locked = asyncio.Event()
                if self.supports_motor_control:
                    for axis, position in self._reported_lift(link).items():
                        if (target := link.lift_targets.get(axis)) is not None and (
                            target.value == position or not target.fresh()
                        ):
                            del link.lift_targets[axis]
                        if self._notify_callback is not None and axis in self._lift_axes:
                            self._notify_callback(axis, position)
                pending = link.pending_mode
                if pending is not None and (
                    event.mode == pending.value or event.mode not in app.MODES.values()
                ):
                    link.pending_mode = None
                if (inflation := link.pending_inflation) is not None:
                    if event.inflation == inflation.value:
                        link.pending_inflation = None
                    elif event.inflation == inflation.previous:
                        inflation.previous = None
                self.forward_controller_state_updates(
                    MODE(next((key for key, mode in app.MODES.items() if mode == event.mode), None))
                )
            else:
                link.status[event.opcode] = event.value
            link.changed.set()

    @staticmethod
    def _accept_firmness(link: _Link, offset: int, report: codec.Firmness) -> None:
        if (pending := link.pending_firmness) is not None:
            index, value = pending
            if offset <= index < offset + 2 and report.setpoints[index - offset] == value:
                link.pending_firmness = None

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        link = self._link
        if link is None or not self._current(link):
            return {"layout": self.layout}
        return {
            "layout": self.layout,
            "write_handle": link.writer.handle,
            "notify_handle": link.notifier.handle,
            "write_with_response": link.response,
            "clock_submitted": self._clock_sent,
            "reply_status": dict(link.status),
            "body": asdict(link.body.value) if link.body is not None else None,
            "waist": asdict(link.waist.value) if link.waist is not None else None,
            "settings": asdict(link.settings.value) if link.settings is not None else None,
        }

    def _command_lane_idle(self) -> bool:
        scheduler = self._coordinator.command_scheduler
        return not (scheduler.active or scheduler.has_pending or scheduler.has_pending_stop)

    async def _maintain(self, link: _Link) -> None:
        loop = asyncio.get_running_loop()
        connected = loop.time()
        heartbeat_at = connected + app.HEARTBEAT_START
        clock_at = connected + app.CLOCK_DELAY
        while self._current(link):
            await asyncio.sleep(max(0, min(heartbeat_at, clock_at) - loop.time()))
            now = loop.time()
            try:
                if heartbeat_at <= now:
                    heartbeat_at = now + app.HEARTBEAT_INTERVAL
                    if not link.heartbeat_armed:
                        link.heartbeat_armed = True
                    elif self._command_lane_idle():
                        await self._send(
                            link, codec.heartbeat(), session_write=True, heartbeat=True
                        )
                if clock_at <= now:
                    if self._clock_attempted:
                        clock_at = float("inf")
                    else:
                        clock_at = now + 0.1
                        if self._command_lane_idle():
                            await self._send_clock(link, session_write=True)
            except _SessionBusy:
                continue
            except (BleakError, ConnectionError, TimeoutError) as error:
                _LOGGER.debug("SHUS session write failed: %s", error)

    async def _send(
        self,
        link: _Link,
        frame: bytes,
        *,
        session_write: bool = False,
        heartbeat: bool = False,
        build: Callable[[], bytes] | None = None,
        on_submit: Callable[[], None] | None = None,
        on_write: Callable[[], None] | None = None,
        deadline: float | None = None,
        gauge_cancel: asyncio.Event | None = None,
        lift_locked: asyncio.Event | None = None,
        cleanup: bool = False,
    ) -> None:
        def check() -> None:
            self._live(link)
            if session_write and not self._command_lane_idle():
                raise _SessionBusy
            if lift_locked is not None:
                link.check_lift(lift_locked)

        def submitted() -> None:
            # The lock can open before the gauge's timer or cancellation waiter runs.
            if gauge_cancel is not None and gauge_cancel.is_set():
                note_frame_skipped()
                raise asyncio.CancelledError
            if deadline is not None and asyncio.get_running_loop().time() >= deadline:
                note_frame_skipped()
                raise GattWriteDeadlineExpired
            if not heartbeat:
                link.heartbeat_armed = False
            if on_submit is not None:
                on_submit()

        cancel = link.cancel if session_write else self._coordinator.cancel_command
        await self._write_gatt_with_retry(
            codec.WRITE_UUID,
            frame,
            cancel_event=lift_locked if cleanup else cancel,
            response=link.response,
            characteristic=link.writer,
            expected_client=link.client,
            before_write=check,
            command_factory=build,
            on_submit=submitted,
            on_write=on_write,
            track_command_write=not (session_write or cleanup),
            settle_write=True,
            write_timeout=app.WRITE_TIMEOUT,
            write_deadline=deadline,
            skip_if_busy=session_write,
        )

    async def _send_clock(self, link: _Link, *, session_write: bool = False) -> None:
        def submitted() -> None:
            self._clock_attempted = True

        def sent() -> None:
            if self._current(link):
                self._clock_sent = True

        await self._send(
            link,
            b"",
            session_write=session_write,
            build=lambda: codec.clock(dt_util.now()),
            on_submit=submitted,
            on_write=sent,
        )

    async def sync_clock(self) -> None:
        await self._send_clock(self._live())

    async def set_heat(self, value: float) -> None:
        level = _number(value, app.HEAT_LEVELS)
        link = self._live()
        before = link.body
        with self.sent_state(
            HEAT(level), is_current=lambda: self._current(link) and link.body is before
        ):
            await self._send(link, codec.heat(level))

    async def _wait(self, link: _Link, ready: Callable[[], bool]) -> None:
        try:
            async with asyncio.timeout(app.FEEDBACK_WAIT):
                while True:
                    self._live(link)
                    if ready():
                        return
                    link.changed.clear()
                    await cancellable(link.changed.wait(), self._coordinator.cancel_command)
        except TimeoutError:
            raise invalid("shus_feedback_required") from None

    def _reported_lift(self, link: _Link) -> dict[str, int]:
        settings = link.settings
        if settings is None or not settings.fresh():
            return {}
        head, right_head, _, foot = settings.value.positions
        if self.lift is not app.LiftLayout.SPLIT:
            # The app's page for one lift reads the head beside the foot, from the
            # second half (DeviceLiftFragment.bindViewData).
            head = right_head
        return {
            axis: raw * 5
            for axis, raw in zip(app.LIFT_LIMITS, (head, right_head, foot), strict=True)
            if raw * 5 <= app.LIFT_LIMITS[axis]
        }

    def _lift_targets(self, link: _Link) -> dict[str, int]:
        return {
            **self._reported_lift(link),
            **{axis: sample.value for axis, sample in link.lift_targets.items() if sample.fresh()},
        }

    def _remember_lift_targets(self, link: _Link, positions: Mapping[str, int]) -> None:
        if not self._current(link):
            return
        reported = self._reported_lift(link)
        for axis, position in positions.items():
            # A periodic report can describe motion toward the target. Keep the
            # accepted target until the receiver reports it or the cache ages out.
            wire_position = position // 5 * 5
            if reported.get(axis) == wire_position:
                link.lift_targets.pop(axis, None)
            else:
                link.lift_targets[axis] = _Sample(wire_position)

    def validate_position_request(self, motor: str, position: float) -> None:
        if motor not in self._lift_axes:
            raise invalid("shus_motion_unavailable")
        _number(position, range(app.LIFT_LIMITS[motor] + 1))

    def _lift_frame(self, positions: Mapping[str, int]) -> bytes:
        head = positions["back"] // 5
        foot = positions["legs"] // 5
        right = positions["right_back"] // 5 if self.lift is app.LiftLayout.SPLIT else head
        return codec.motor_vector(head, foot, right, foot)

    async def set_motor_positions(self, positions: Mapping[str, int]) -> None:
        if not positions:
            return
        for axis, value in positions.items():
            self.validate_position_request(axis, value)
        link = self._live()
        locked = link.lift_locked
        link.check_lift(locked)
        missing = set(self._lift_axes).difference(positions)
        if missing:
            await self._wait(link, lambda: missing <= self._lift_targets(link).keys())

        def build() -> bytes:
            targets = {**self._lift_targets(link), **positions}
            if not set(self._lift_axes).issubset(targets):
                raise invalid("shus_feedback_required")
            return self._lift_frame(targets)

        await self._send(
            link, b"", build=build, lift_locked=locked,
            on_write=partial(self._remember_lift_targets, link, positions),
        )

    async def set_motor_position(self, motor: str, position: int) -> None:
        await self.set_motor_positions({motor: position})

    @property
    def supports_simultaneous_movement(self) -> bool:
        return self.supports_motor_control

    def motor_pulse_settings(self) -> tuple[int, int]:
        if self.supports_motor_control:
            # A finite tap crosses one five-unit wire increment.
            return 5, app.LIFT_STEP_MS
        return super().motor_pulse_settings()

    @property
    def simultaneous_movement_axes(self) -> tuple[str, ...]:
        return self._lift_axes

    async def move_simultaneously(
        self, first_axis: str, first_up: bool, second_axis: str, second_up: bool,
        duration_ms: int | None = None,
    ) -> None:
        if not self.supports_motor_control:
            await super().move_simultaneously(first_axis, first_up, second_axis, second_up, duration_ms)
            return
        if first_up != second_up or "legs" not in (first_axis, second_axis) or first_axis == second_axis:
            raise invalid("shus_motion_unavailable")
        await self._move_lift((first_axis, second_axis), 1 if first_up else -1, duration_ms)

    async def _move_lift(
        self, axes: tuple[str, ...], step: int, duration_ms: int | None = None,
    ) -> None:
        for axis in axes:
            self.validate_position_request(axis, 0)
        link = self._live()
        cancel = self._coordinator.cancel_command
        count, interval_ms = self.motor_pulse_settings()
        if (leased := self.leased_hold_refreshes(interval_ms)) is not None:
            count, duration_ms = leased, None
        elif duration_ms is not None:
            count = self.timed_move_repeat_count(duration_ms, interval_ms)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + duration_ms / 1000 if duration_ms is not None else None
        locked = link.lift_locked
        link.check_lift(locked)
        await self._wait(link, lambda: set(self._lift_axes).issubset(self._lift_targets(link)))
        targets: dict[str, int] = {}
        combined_up = len(axes) == 2 and step > 0
        changed = False
        frame = b""
        new: dict[str, int] = {}
        replay: tuple[bytes, Mapping[str, int]] | None = None

        async def release() -> None:
            if replay is not None:
                sent, positions = replay
                # The release is another lift target, never a physical Stop.
                await self._send(
                    link, sent, cleanup=True, lift_locked=locked,
                    on_write=partial(self._remember_lift_targets, link, positions),
                )

        def advance() -> bytes:
            nonlocal changed, frame, new, replay
            # The first step shares all axes. Sample them when the writer is free,
            # then continue this gesture from its own unrounded target.
            if not targets:
                targets.update(self._lift_targets(link))
                if not set(self._lift_axes).issubset(targets):
                    raise invalid("shus_feedback_required")
            new = {
                axis: min(app.LIFT_LIMITS[axis], max(0, targets[axis] + step))
                for axis in axes
            }
            changed = any(targets[axis] != value for axis, value in new.items())
            targets.update(new)
            frame = self._lift_frame(targets)
            if not changed and not combined_up:
                if replay is None:
                    replay = (frame, new)
                raise _AtLimit
            return frame

        def submitted() -> None:
            nonlocal replay
            replay = (frame, new)

        def remember() -> None:
            self._remember_lift_targets(link, new)

        async with self.releasing(release):
            with suppress(GattWriteDeadlineExpired):
                for index in range(count):
                    now = loop.time()
                    if cancel.is_set() or (deadline is not None and now >= deadline):
                        break
                    next_tick = now + interval_ms / 1000
                    if deadline is not None:
                        next_tick = min(next_tick, deadline)
                    with suppress(_AtLimit):
                        await self._send(
                            link, b"", build=advance, lift_locked=locked,
                            on_submit=submitted, on_write=remember, deadline=deadline,
                        )
                    # Combined UP sends once even at its limit, and twice on a step.
                    if combined_up and changed:
                        await self._send(
                            link, frame, lift_locked=locked, on_write=remember, deadline=deadline,
                        )
                    if index + 1 < count:
                        await cancellable(asyncio.sleep(max(0.0, next_tick - loop.time())), cancel)

    async def _preset(self, key: str, head_axis: str = "back") -> None:
        head, foot = app.LIFT_PRESETS[key]
        await self.set_motor_positions({head_axis: head, "legs": foot})

    async def preset_flat(self) -> None:
        await self._preset("flat")

    async def preset_tv(self) -> None:
        if not self.supports_preset_tv:
            await super().preset_tv()
            return
        await self._preset("tv")

    def _memory_key(self, slot: int) -> str:
        if not 1 <= slot <= self.memory_slot_count:
            raise invalid("shus_motion_unavailable")
        if self.lift is app.LiftLayout.WHOLE:
            return "whole"
        return "back" if slot == 1 else "right_back"

    async def program_memory(self, memory_num: int) -> None:
        key = self._memory_key(memory_num)
        axis = "back" if key == "whole" else key
        link = self._live()
        await self._wait(link, lambda: {axis, "legs"} <= self._reported_lift(link).keys())
        positions = self._reported_lift(link)
        self._memories[key] = (positions[axis], positions["legs"])
        self._coordinator.save_app_state(self)

    async def preset_memory(self, memory_num: int) -> None:
        key = self._memory_key(memory_num)
        head, foot = self._memories.get(key, (0, 0))
        await self.set_motor_positions({"back" if key == "whole" else key: head, "legs": foot})

    def _firmness_ready(self, link: _Link) -> bool:
        return bool(
            link.pending_firmness is None
            and link.body is not None
            and link.body.fresh()
            and (not self.layout.sectional or link.waist is not None and link.waist.fresh())
        )

    async def _write_firmness(
        self,
        link: _Link,
        index: int,
        level: int,
        *,
        deadline: float | None = None,
        gauge_cancel: asyncio.Event | None = None,
        on_write: Callable[[], None] | None = None,
    ) -> None:
        await self._wait(link, lambda: self._firmness_ready(link))
        key = (*BODY, *WAIST)[index]
        before = link.body if index < 2 else link.waist
        pending = (index, level)

        def report() -> _Sample[codec.Body] | _Sample[codec.Waist] | None:
            return link.body if index < 2 else link.waist

        def build() -> bytes:
            if not self._firmness_ready(link) or link.body is None:
                raise invalid("shus_feedback_required")
            left, right = link.body.value.firmness.setpoints
            if self.layout.sectional and link.waist is not None:
                points = [left, right, *link.waist.value.firmness.setpoints]
                points[index] = level
                return codec.sections(points[0], points[1], points[2], points[3])
            return codec.firmness(level, right) if index == 0 else codec.firmness(left, level)

        def submitted() -> None:
            nonlocal before
            before = report()
            # Keep coupled writes blocked until the touched field is reported.
            link.pending_firmness = pending

        updates = (key(level),) if index < 2 or self.layout is app.Layout.TWO else ()
        try:
            with self.sent_state(
                *updates,
                is_current=lambda: self._current(link) and report() is before,
            ):
                await self._send(
                    link,
                    b"",
                    build=build,
                    on_submit=submitted,
                    on_write=on_write,
                    deadline=deadline,
                    gauge_cancel=gauge_cancel,
                )
        except (BleakDBusError, BleakGATTProtocolError) as error:
            # A definite rejection releases only this submission's marker.
            if link.pending_firmness is pending and _write_not_permitted(error):
                link.pending_firmness = None
                link.changed.set()
            raise

    async def set_firmness(self, index: int, value: float) -> None:
        if self.layout is app.Layout.HEAT or not 0 <= index < (
            4 if self.layout is app.Layout.TWO else 2
        ):
            raise invalid("shus_layout_required")
        level = _number(value, app.BODY_LEVELS if index < 2 else app.WAIST_LEVELS)
        await self._write_firmness(self._live(), index, level)

    async def set_traction(self, side: int, *, start: bool) -> None:
        if self.layout is not app.Layout.THREE or side not in (0, 1):
            raise invalid("shus_layout_required")
        link = self._live()
        index = link.traction_end[side]
        level = app.TRACTION_START if start else app.TRACTION_END[index]

        def ended() -> None:
            if not start and self._current(link):
                link.traction_end[side] = 1 - index

        await self._write_firmness(link, 2 + side, level, on_write=ended)

    async def set_mode(self, label: str) -> None:
        if label not in app.MODES:
            raise invalid("shus_mode_invalid")
        link = self._live()

        def known() -> bool:
            return link.pending_mode is None and link.settings is not None and link.settings.fresh()

        await self._wait(link, known)
        before = link.settings
        pending = _PendingMode(app.MODES[label])

        def build() -> bytes:
            if not known() or link.settings is None:
                raise invalid("shus_feedback_required")
            if link.settings.value.mode not in app.MODES.values():
                raise invalid("shus_mode_unavailable")
            return codec.mode(pending.value)

        def submitted() -> None:
            nonlocal before
            before = link.settings
            link.pending_mode = pending

        try:
            with self.sent_state(
                MODE(label),
                is_current=lambda: self._current(link) and link.settings is before,
            ):
                await self._send(link, b"", build=build, on_submit=submitted)
        except (BleakDBusError, BleakGATTProtocolError) as error:
            if link.pending_mode is pending and _write_not_permitted(error):
                link.pending_mode = None
                link.changed.set()
            raise

        if label == "pregnancy" and self.lift is app.LiftLayout.WHOLE:
            positions = self._reported_lift(link)
            head, foot = positions.get("back", 50), positions.get("legs", 50)
            if head != 50 and foot != 50 and (head > 50 or foot > 50):
                self._live(link)
                await self.set_motor_positions({"back": min(head, 50), "legs": min(foot, 50)})

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if alarm.enabled:
            weekday_mask(alarm.weekdays)
        if not alarm.time_provided or alarm.hour not in range(24) or alarm.minute not in range(60):
            raise invalid("shus_schedule_time")

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        days = weekday_mask(alarm.weekdays) if alarm.enabled else 0
        await self._send(
            self._live(),
            codec.schedule(codec.ScheduleKind.AWAKENING, alarm.hour, alarm.minute, days),
        )

    async def set_inflation(
        self,
        *,
        enabled: bool,
        hour: int | None,
        minute: int | None,
        weekdays: tuple[int, ...],
    ) -> None:
        days = weekday_mask(weekdays) if enabled else 0
        link = self._live()

        pending: _PendingInflation | None = None

        def build() -> bytes:
            nonlocal pending
            if hour is not None and minute is not None:
                schedule = codec.Schedule(hour, minute, days)
            else:
                sample = link.settings
                if link.pending_inflation is not None or sample is None or not sample.fresh():
                    raise invalid("shus_feedback_required")
                report = sample.value.inflation
                if report.hour not in range(24) or report.minute not in range(60):
                    raise invalid("shus_schedule_time")
                schedule = codec.Schedule(report.hour, report.minute, 0)
            pending = _PendingInflation(schedule)
            return codec.schedule(
                codec.ScheduleKind.INFLATION, schedule.hour, schedule.minute, schedule.days
            )

        def submitted() -> None:
            assert pending is not None
            if (previous := link.pending_inflation) is not None:
                pending.previous = previous.value
            link.pending_inflation = pending

        if hour is None or minute is None:
            if enabled or hour is not None or minute is not None:
                raise invalid("shus_schedule_time")
            await self._wait(
                link,
                lambda: (
                    link.pending_inflation is None
                    and link.settings is not None
                    and link.settings.fresh()
                ),
            )
        elif hour not in range(24) or minute not in range(60):
            raise invalid("shus_schedule_time")
        try:
            await self._send(link, b"", build=build, on_submit=submitted)
        except (BleakDBusError, BleakGATTProtocolError) as error:
            if pending is not None and link.pending_inflation is pending and _write_not_permitted(error):
                # A report can settle the earlier schedule while this write is pending.
                link.pending_inflation = (
                    _PendingInflation(pending.previous) if pending.previous is not None else None
                )
                link.changed.set()
            raise

    def cancel_gauge(self) -> None:
        if (
            (link := self._link) is not None
            and self._current(link)
            and link.gauge_cancel is not None
        ):
            link.gauge_cancel.set()

    async def run_gauge(self, side: int, target: int) -> None:
        if self.layout is not app.Layout.ONE or side not in (0, 1):
            raise invalid("shus_layout_required")
        _number(target, app.GAUGE_TARGETS)
        link = self._live()
        if link.gauge_cancel is not None:
            raise invalid("shus_gauge_running")
        cancel = link.gauge_cancel = asyncio.Event()
        try:
            await cancellable(self._run_gauge(link, side, target, cancel), cancel)
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if not cancel.is_set() or task is not None and task.cancelling():
                raise
        except TimeoutError:
            raise invalid("shus_gauge_incomplete") from None
        finally:
            link.gauge_cancel = None

    async def _run_gauge(
        self,
        link: _Link,
        side: int,
        target: int,
        cancel: asyncio.Event,
    ) -> None:
        loop = asyncio.get_running_loop()
        start = loop.time()
        deadline = start + app.GAUGE_TICKS * app.GAUGE_INTERVAL
        async with asyncio.timeout_at(deadline):
            await self._write_firmness(
                link,
                side,
                app.GAUGE_START,
                deadline=deadline,
                gauge_cancel=cancel,
            )
            stage = 0
            for tick in range(app.GAUGE_TICKS):
                await asyncio.sleep(max(0, start + tick * app.GAUGE_INTERVAL - loop.time()))
                self._live(link)
                body = link.body
                if not self._firmness_ready(link) or body is None:
                    continue
                current = body.value.firmness.current[side]
                if stage == len(app.GAUGE_STAGES):
                    if current == target:
                        return
                    continue
                low, high, next_level = app.GAUGE_STAGES[stage]
                if low <= current <= high:
                    await self._write_firmness(
                        link,
                        side,
                        target if next_level is None else next_level,
                        deadline=deadline,
                        gauge_cancel=cancel,
                    )
                    stage += 1
        raise invalid("shus_gauge_incomplete")

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        rates = tuple(
            sleep_rate_sensor_spec(kind, str(key), key, side)
            for kind, keys in (("heart_rate", HEART), ("breathing_rate", BREATH))
            for key, side in zip(keys, ("left", "right"), strict=True)
        )
        if self.layout is app.Layout.HEAT:
            return rates
        current = CURRENT_BODY + (CURRENT_WAIST if self.layout is app.Layout.TWO else ())
        return (
            *rates,
            *(
                ControllerStateSensorSpec(
                    str(key), str(key), key, "mdi:gauge",
                    entity_registry_enabled_default=True, entity_category=None,
                )
                for key in current
            ),
        )

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        levels = app.HEAT_LEVELS
        heat = ControllerNumberSpec(
            HEAT,
            HEAT,
            HEAT,
            levels[0],
            levels[-1],
            levels.step,
            _heat,
            card=CARD_CLIMATE,
        )
        if self.layout is app.Layout.HEAT:
            return (heat,)
        keys = (*BODY, *WAIST) if self.layout is app.Layout.TWO else BODY
        numbers = []
        for index, key in enumerate(keys):
            levels = app.BODY_LEVELS if index < 2 else app.WAIST_LEVELS
            numbers.append(
                ControllerNumberSpec(
                    key, key, key, levels[0], levels[-1], levels.step, partial(_firmness, index)
                )
            )
        return (heat, *numbers)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return (ControllerSelectSpec(MODE, MODE, MODE, tuple(app.MODES), _mode),)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        if self.layout is not app.Layout.THREE:
            return ()
        return tuple(
            ControllerSwitchSpec(
                f"shus_{side}_traction",
                f"shus_{side}_traction",
                lambda ctrl, on, index=index: require_controller(
                    ctrl, ShusController
                ).set_traction(index, start=on),
                combine_sides=False,
            )
            for index, side in enumerate(("left", "right"))
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        def preset(key: str, label: str, axis: str = "back", prefix: str = "shus") -> ControllerButtonSpec:
            async def recall(controller: BedController) -> None:
                await require_controller(controller, ShusController)._preset(key, axis)

            identifier = f"{prefix}_{key}"
            return ControllerButtonSpec(
                identifier, label, recall, translation_key=identifier, card=CARD_PRESETS,
            )

        if self.lift is app.LiftLayout.WHOLE:
            return (preset("relax", "Relax"),)
        if self.lift is app.LiftLayout.SPLIT:
            return (
                preset("relax", "Relax left", prefix="shus_left"),
                preset("flat", "Flat right", "right_back", "shus_right"),
                preset("relax", "Relax right", "right_back", "shus_right"),
                preset("tv", "TV right", "right_back", "shus_right"),
            )
        return ()


async def build_controller(ctx: BuildContext) -> BedController:
    value = ctx.data.get(CONF_PRODUCT_TYPE)
    layout = (
        app.Layout(value) if isinstance(value, str) and value in app.LAYOUTS else app.Layout.HEAT
    )
    selected_lift = ctx.data.get(CONF_SHUS_LIFT_LAYOUT)
    lift = (
        app.LiftLayout(selected_lift)
        if isinstance(selected_lift, str) and selected_lift in app.LIFT_LAYOUTS
        else app.LiftLayout.NONE
    )
    return ShusController(ctx.coordinator, layout, lift)
