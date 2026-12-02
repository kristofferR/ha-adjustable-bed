"""Explicit Minamoto Bed P1/P2 control and read-only alarm diagnostics."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable, Coroutine
from dataclasses import asdict, dataclass, replace
from typing import TYPE_CHECKING, Any

from homeassistant.util import dt as dt_util

from ..card import CARD_PRESETS
from ..command_scheduler import (
    capture_caller_cancellation,
    current_command_context,
    note_frame_skipped,
)
from ..const import MINAMOTO_VARIANTS
from ..errors import BedNotConnectedError, invalid
from ..execution import HOLD_CEILING_MS, ExecutionCapabilities
from ..profiles import minamoto as app
from .base import BedController
from .entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    MotorCommandCallable,
    MotorControlSpec,
)
from .okin_dual_route import NUS_WRITE, timed_release, uart_roles

WRITE_TIMEOUT = 5.0
EXECUTION = ExecutionCapabilities(hold="stream", hold_controls=frozenset(app.HOLD_CONTROLS))


if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext


@dataclass(frozen=True, slots=True)
class Link:
    client: BleakClient
    write: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic


class _HoldExpired(Exception):
    """The GATT lock became available after the hold ended."""


def _action(
    method: Callable[[MinamotoController], Coroutine[Any, Any, None]],
) -> MotorCommandCallable:
    async def invoke(controller: BedController) -> None:
        if not isinstance(controller, MinamotoController):
            raise TypeError("Expected a Minamoto Bed controller")
        await method(controller)

    return invoke


class MinamotoController(BedController):
    """Run finite press-and-release controls on the selected physical session."""

    def __init__(self, coordinator: AdjustableBedCoordinator, route: str) -> None:
        super().__init__(coordinator)
        self._route = route
        self._link: Link | None = None
        self._subscription: object | None = None
        self._notifications: deque[tuple[str, str]] = deque(maxlen=16)
        self._alarm_reports: dict[int, app.AlarmReport] = {}
        self._latched = False

    @property
    def control_characteristic_uuid(self) -> str:
        return self._link.write.uuid if self._link else NUS_WRITE

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_tv(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def supports_clock_sync(self) -> bool:
        return True

    @property
    def execution(self) -> ExecutionCapabilities:
        return EXECUTION

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return app.HOLD_CONTROLS

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        # The STOP word releases both axes on this receiver.
        return tuple(
            replace(
                spec,
                scheduler_resource="*",
                stop_scope="side",
                hold=self._motor_hold(spec.key),
            )
            for spec in super().motor_control_specs
        )

    @staticmethod
    def _motor_hold(key: str) -> ControllerMotorHoldSpec | None:
        if (controls := app.MOTOR_HOLDS.get(key)) is None:
            return None
        return ControllerMotorHoldSpec(
            *controls, press_hold_ms=None, stop_scope="side", timed_move=False,
        )

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        control = key.removeprefix("preset_")
        if control in app.PRESET_HOLDS:
            return ControllerHoldSpec(control)
        return None

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            ControllerButtonSpec(
                "minamoto_memory_1",
                "Memory 1",
                _action(MinamotoController.press_memory_1),
                translation_key="minamoto_memory_1",
                card=CARD_PRESETS,
                scheduler_resource="*",
                invalidates_position=True,
            ),
            ControllerButtonSpec(
                "minamoto_memory_2",
                "Memory 2",
                _action(MinamotoController.press_memory_2),
                translation_key="minamoto_memory_2",
                card=CARD_PRESETS,
                scheduler_resource="*",
                invalidates_position=True,
            ),
            ControllerButtonSpec(
                "minamoto_refresh_alarms",
                "Refresh alarms",
                _action(MinamotoController.refresh_alarms),
                translation_key="minamoto_refresh_alarms",
                diagnostic=True,
                cancel_movement=False,
            ),
        )

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "route": self._route,
            "alarm_notifications": list(self._notifications),
            "alarm_reports": [asdict(report) for _, report in sorted(self._alarm_reports.items())],
        }

    def invalidate_diagnostics(self) -> None:
        self._notifications.clear()
        self._alarm_reports.clear()
        self._latched = False

    def on_disconnect(self) -> None:
        self._link = None
        self._subscription = None
        self.invalidate_diagnostics()

    async def async_discover_capabilities(self) -> None:
        self.on_disconnect()
        client = self.client
        if client is None or not client.is_connected:
            raise BedNotConnectedError()
        write, notify = uart_roles(client.services or ())
        write_property = "write" if self._route == "p1" else "write-without-response"
        if (
            write is None
            or write_property not in write.properties
            or notify is None
            or not {"notify", "indicate"}.intersection(notify.properties)
        ):
            raise BedNotConnectedError("minamoto_gatt")
        self._link = Link(client, write, notify)

    def _is_live(self, link: Link) -> bool:
        return self._link is link and self.client is link.client and link.client.is_connected

    def _require_link(self) -> Link:
        link = self._link
        if link is None or not self._is_live(link):
            raise BedNotConnectedError()
        return link

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        async with self._ble_lock:
            link = self._require_link()
            if self._subscription is not None:
                return
            token = object()
            self._subscription = token

            def receive(_: object, data: bytearray) -> None:
                if self._subscription is token and self._is_live(link):
                    self._receive(link, bytes(data))

            try:
                await link.client.start_notify(link.notify, receive)
            except BaseException:
                if self._subscription is token:
                    self._subscription = None
                    self.invalidate_diagnostics()
                raise

    async def stop_notify(self) -> None:
        async with self._ble_lock:
            link = self._link
            subscribed = self._subscription is not None
            self._subscription = None
            self.invalidate_diagnostics()
            if subscribed and link is not None and self._is_live(link):
                await link.client.stop_notify(link.notify)

    def _receive(self, link: Link, raw: bytes) -> None:
        self.forward_raw_notification(link.notify.uuid, raw)
        if len(raw) < 3:
            return
        if len(raw) == 20 and raw[1:3] == b"\xfe\x16":
            self._latched = True
            kind = "latch"
        elif self._latched:
            self._latched = False
            kind = "unresolved_continuation"
        elif raw[:3] == b"\xed\x80\x03":
            kind = "p1_alarm_candidate"
        elif raw[:2] in (b"\xa5\x0c", b"\xa5\x0d"):
            kind = "p2_alarm_candidate"
        else:
            kind = "unclassified"
        self._notifications.append((kind, raw[:512].hex()))
        if kind in ("p1_alarm_candidate", "p2_alarm_candidate"):
            for report in app.alarm_reports(self._route, raw):
                self._alarm_reports[report.slot] = report

    async def _send(
        self,
        link: Link,
        frame: bytes,
        cancel: asyncio.Event | None = None,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        *,
        on_write: Callable[[], None] | None = None,
        on_submit: Callable[[], None] | None = None,
        before_write: Callable[[], None] | None = None,
        on_cancel: Callable[[], None] | None = None,
    ) -> None:
        def verify() -> None:
            if not self._is_live(link):
                raise BedNotConnectedError()
            if before_write is not None:
                before_write()

        await self._write_gatt_with_retry(
            link.write.uuid,
            frame,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel,
            response=self._route == "p1",
            characteristic=link.write,
            expected_client=link.client,
            before_write=verify,
            settle_write=True,
            write_timeout=WRITE_TIMEOUT,
            on_write=on_write,
            on_submit=on_submit,
            on_settled_write_cancel=on_cancel,
            track_command_write=True,
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._send(self._require_link(), command, cancel_event, repeat_count, repeat_delay_ms)

    async def _release(self, link: Link, *, started_at: float | None = None) -> None:
        frame = app.control_frame(self._route, "stop")

        delivered = False

        def mark_delivered() -> None:
            nonlocal delivered
            delivered = True

        async def send_stop() -> None:
            if self._is_live(link):
                await self._send(link, frame, asyncio.Event(), on_write=mark_delivered)
            else:
                note_frame_skipped()

        await timed_release(app.RELEASE_OFFSETS, send_stop, started_at=started_at)
        if not delivered:
            raise BedNotConnectedError()

    async def _press(self, action: str) -> None:
        link = self._require_link()
        async with self.releasing(lambda: self._release(link)):
            await self._send(link, app.control_frame(self._route, action))

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported(control)
        if type(duration_ms) is not int or not 1 <= duration_ms <= HOLD_CEILING_MS:
            raise invalid("hold_lease_duration", min=1, max=HOLD_CEILING_MS)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        link = self._require_link()
        cancel = self._coordinator.cancel_command
        frame = app.control_frame(self._route, control)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + duration_ms / 1000
        context = current_command_context()
        caller_is_cancelling = capture_caller_cancellation()
        scheduler_caller_cancelled = context.caller_is_cancelling if context is not None else None
        next_refresh: float | None = None
        cancelled_at: float | None = None

        def expires_at() -> float:
            if context is not None and context.hold_deadline is not None:
                return min(deadline, context.hold_deadline)
            return deadline

        def verify_hold() -> None:
            if (
                cancel.is_set()
                or caller_is_cancelling()
                or (scheduler_caller_cancelled is not None and scheduler_caller_cancelled())
                or loop.time() >= expires_at()
            ):
                note_frame_skipped()
                raise _HoldExpired

        def submitted() -> None:
            nonlocal next_refresh
            next_refresh = loop.time() + app.REFRESH_INTERVAL

        def mark_cancelled() -> None:
            nonlocal cancelled_at
            cancelled_at = loop.time()

        async def release() -> None:
            if next_refresh is None:
                return
            ended = min(loop.time(), expires_at())
            if cancelled_at is not None:
                ended = min(ended, cancelled_at)
            if context is not None and context.cancellation_started_at is not None:
                ended = min(ended, context.cancellation_started_at)
            await self._release(link, started_at=ended)

        async with self.releasing(release):
            while not cancel.is_set() and loop.time() < expires_at():
                try:
                    await self._send(
                        link, frame, cancel, on_submit=submitted,
                        before_write=verify_hold, on_cancel=mark_cancelled,
                    )
                except _HoldExpired:
                    break
                if next_refresh is None:
                    break
                while not cancel.is_set() and loop.time() < (wake_at := min(next_refresh, expires_at())):
                    try:
                        async with asyncio.timeout_at(wake_at):
                            await cancel.wait()
                    except TimeoutError:
                        # A lease may have been renewed while we were waiting.
                        continue

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        raise invalid("minamoto_timed_movement")

    async def move_head_up(self) -> None:
        await self._press("head_up")

    async def move_head_down(self) -> None:
        await self._press("head_down")

    async def move_back_up(self) -> None:
        await self.move_head_up()

    async def move_back_down(self) -> None:
        await self.move_head_down()

    async def move_feet_up(self) -> None:
        await self._press("foot_up")

    async def move_feet_down(self) -> None:
        await self._press("foot_down")

    async def move_legs_up(self) -> None:
        await self.move_feet_up()

    async def move_legs_down(self) -> None:
        await self.move_feet_down()

    async def stop_all(self) -> None:
        await self._release(self._require_link())

    move_head_stop = move_back_stop = move_feet_stop = move_legs_stop = stop_all

    async def preset_flat(self) -> None:
        await self._press("flat")

    async def preset_zero_g(self) -> None:
        await self._press("zero_g")

    async def preset_tv(self) -> None:
        await self._press("tv")

    async def preset_anti_snore(self) -> None:
        await self._press("anti_snore")

    async def press_memory_1(self) -> None:
        await self._press("memory_1")

    async def press_memory_2(self) -> None:
        await self._press("memory_2")

    async def preset_memory(self, memory_num: int) -> None:
        raise NotImplementedError

    async def program_memory(self, memory_num: int) -> None:
        raise NotImplementedError

    async def sync_clock(self) -> None:
        await self._send(self._require_link(), app.clock_frame(self._route, dt_util.now()))

    async def refresh_alarms(self) -> None:
        link = self._require_link()
        first, *remaining = app.query_frames(self._route)
        await self._send(link, first)
        for frame in remaining:
            await asyncio.sleep(app.QUERY_GAP)
            await self._send(link, frame)


async def build_controller(ctx: BuildContext) -> MinamotoController:
    """Require a saved explicit route, irrespective of BLE name or services."""
    if ctx.variant not in MINAMOTO_VARIANTS:
        raise invalid("minamoto_route")
    return MinamotoController(ctx.coordinator, ctx.variant)
