"""Connection-owned SHUS comfort controls."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Sequence
from contextvars import Context
from dataclasses import asdict, dataclass, field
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
from ...codec import shus as codec
from ...command_scheduler import note_frame_skipped
from ...const import CONF_PRODUCT_TYPE
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, invalid
from ...profiles import shus as app
from ..base import BedController, require_controller
from ..cancellation import cancellable
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    MotorControlSpec,
)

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
    status: dict[int, int] = field(default_factory=dict)
    traction_end: list[int] = field(default_factory=lambda: [0, 0])
    gauge_cancel: asyncio.Event | None = None
    task: asyncio.Task[None] | None = None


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


async def _heat(controller: BedController, value: float) -> None:
    await require_controller(controller, ShusController).set_heat(value)


async def _mode(controller: BedController, value: str) -> None:
    await require_controller(controller, ShusController).set_mode(value)


async def _firmness(index: int, controller: BedController, value: float) -> None:
    await require_controller(controller, ShusController).set_firmness(index, value)


async def _traction(side: int, start: bool, controller: BedController) -> None:
    await require_controller(controller, ShusController).set_traction(side, start=start)


class ShusController(BedController):
    """Comfort controls on one explicitly selected SHUS receiver."""

    def __init__(self, coordinator: AdjustableBedCoordinator, layout: app.Layout) -> None:
        super().__init__(coordinator)
        self.layout = layout
        self._link: _Link | None = None
        self._clock_client: BleakClient | None = None
        self._clock_attempted = False
        self._clock_sent = False

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.WRITE_UUID

    @property
    def supports_motor_control(self) -> bool:
        return False

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return ()

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def supports_stop_all(self) -> bool:
        return False

    @property
    def memory_slot_count(self) -> int:
        return 0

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

    async def _unsupported(self, memory_num: int = 0) -> None:
        raise invalid("shus_motion_unavailable")

    move_head_up = move_head_down = move_head_stop = _unsupported
    move_back_up = move_back_down = move_back_stop = _unsupported
    move_legs_up = move_legs_down = move_legs_stop = _unsupported
    move_feet_up = move_feet_down = move_feet_stop = _unsupported
    stop_all = preset_flat = preset_memory = program_memory = _unsupported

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
                updates = [HEAT(event.heat if event.heat in app.HEAT_LEVELS else None)]
                if self.layout is not app.Layout.HEAT:
                    updates.extend(
                        key(level if level in app.BODY_LEVELS else None)
                        for key, level in zip(BODY, event.firmness.setpoints, strict=True)
                    )
                self.forward_controller_state_updates(*updates)
            elif isinstance(event, codec.Waist):
                link.waist = _Sample(event)
                self._accept_firmness(link, 2, event.firmness)
                if self.layout is app.Layout.TWO:
                    self.forward_controller_state_updates(
                        *(
                            key(level if level in app.WAIST_LEVELS else None)
                            for key, level in zip(WAIST, event.firmness.setpoints, strict=True)
                        )
                    )
            elif isinstance(event, codec.Settings):
                link.settings = _Sample(event)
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
    ) -> None:
        def check() -> None:
            self._live(link)
            if session_write and not self._command_lane_idle():
                raise _SessionBusy

        def submitted() -> None:
            # The lock can open before the gauge's timer or cancellation waiter runs.
            if gauge_cancel is not None and gauge_cancel.is_set():
                note_frame_skipped()
                raise asyncio.CancelledError
            if deadline is not None and asyncio.get_running_loop().time() >= deadline:
                note_frame_skipped()
                raise TimeoutError
            if not heartbeat:
                link.heartbeat_armed = False
            if on_submit is not None:
                on_submit()

        await self._write_gatt_with_retry(
            codec.WRITE_UUID,
            frame,
            cancel_event=link.cancel if session_write else self._coordinator.cancel_command,
            response=link.response,
            characteristic=link.writer,
            expected_client=link.client,
            before_write=check,
            command_factory=build,
            on_submit=submitted,
            on_write=on_write,
            track_command_write=not session_write,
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
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        if self.layout is not app.Layout.THREE:
            return ()
        buttons = []
        for index, side in enumerate(("left", "right")):
            for action, start in (("Start", True), ("End", False)):
                key = f"shus_{side}_traction_{action.lower()}"
                buttons.append(
                    ControllerButtonSpec(
                        key,
                        f"{action} {side} traction",
                        partial(_traction, index, start),
                        translation_key=key,
                        cancel_movement=False,
                        combine_sides=False,
                    )
                )
        return tuple(buttons)


async def build_controller(ctx: BuildContext) -> BedController:
    value = ctx.data.get(CONF_PRODUCT_TYPE)
    layout = (
        app.Layout(value) if isinstance(value, str) and value in app.LAYOUTS else app.Layout.HEAT
    )
    return ShusController(ctx.coordinator, layout)
