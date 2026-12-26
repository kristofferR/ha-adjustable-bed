"""Explicit Minamoto Bed P1/P2 control and alarm actions."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable, Coroutine, Mapping
from dataclasses import asdict, dataclass, field, replace
from typing import TYPE_CHECKING, Any

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ..alarm import AlarmCapability, AlarmRequest
from ..bluetooth_freshness import (
    fresh_raw_advertisement_from_source,
    raw_has_complete_local_name_matching,
)
from ..bluetooth_transport import client_source
from ..card import CARD_PRESETS
from ..command_scheduler import (
    capture_caller_cancellation,
    current_command_context,
    note_frame_skipped,
)
from ..const import MINAMOTO_VARIANTS
from ..errors import BedNotConnectedError, failed, invalid
from ..execution import HOLD_CEILING_MS, ExecutionCapabilities
from ..profiles import minamoto as app
from .base import BedController, require_controller
from .bluez_write import native_bluez_backend, write_bluez_with_admission
from .entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    MotorCommandCallable,
    MotorControlSpec,
)
from .okin_dual_route import (
    FFE4_NOTIFY,
    FFE9_WRITE,
    NUS_NOTIFY,
    NUS_WRITE,
    timed_release,
    uart_candidates,
    uart_roles,
)
from .running_position import RunningPosition

WRITE_TIMEOUT = 5.0
ALARM_REPLY_TIMEOUT = 2.0
EXECUTION = ExecutionCapabilities(hold="stream", hold_controls=frozenset(app.HOLD_CONTROLS))
ALARM = AlarmCapability(
    weekdays=True,
    slots=2,
    requires_slot=True,
    wake_actions=tuple(app.P2_ALARM_MODES),
    requires_wake_action=True,
    confirm_actions=frozenset(app.P2_ALARM_MODES),
)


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


@dataclass(slots=True)
class _AlarmQuery:
    link: Link
    generation: int
    required_slots: tuple[int, ...]
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    reports: dict[int, app.AlarmReport] = field(default_factory=dict)

    def receive(self, report: app.AlarmReport) -> None:
        if report.slot not in self.required_slots:
            return
        self.reports[report.slot] = report
        if len(self.reports) == len(self.required_slots):
            self.ready.set()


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


class MinamotoController(RunningPosition):
    """Run finite press-and-release controls on the selected physical session."""

    def __init__(self, coordinator: AdjustableBedCoordinator, route: str) -> None:
        super().__init__(coordinator)
        self._route = route
        self.position_frames = frozenset(
            app.control_frame(route, key) for key in (*app.PRESET_HOLDS, "memory_1", "memory_2")
        )
        self.motor_frames = frozenset(
            app.control_frame(route, key) for directions in app.MOTOR_HOLDS.values() for key in directions
        )
        self._link: Link | None = None
        self._subscription: object | None = None
        self._notifications: deque[tuple[str, str]] = deque(maxlen=16)
        self._alarm_reports: dict[int, app.AlarmReport] = {}
        self._saved_alarms: dict[int, app.AlarmReport] = {}
        self._alarm_lock = asyncio.Lock()
        self._alarm_query: _AlarmQuery | None = None
        self._alarm_pending: set[int] = set()
        self._alarm_fenced: set[int] = set()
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
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 2

    @property
    def memory_slots_recalled_by_presets(self) -> frozenset[int]:
        return frozenset({1, 2})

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
            *(
                ControllerButtonSpec(
                    f"minamoto_enable_alarm_{slot}",
                    f"Enable saved alarm {slot}",
                    lambda ctrl, selected=slot: require_controller(ctrl, MinamotoController)._enable_saved_alarm(selected),
                    "mdi:alarm-check",
                    translation_key="minamoto_enable_alarm",
                    translation_placeholders={"slot": str(slot)},
                    requires_confirmation=True,
                    enforce_confirmation=True,
                    combine_sides=False,
                )
                for slot in (1, 2)
            ),
        )

    @property
    def persisted_app_state(self) -> Mapping[str, Any]:
        return {"alarms": {
            str(slot): [report.hour, report.minute, report.weekdays, report.mode]
            for slot, report in self._saved_alarms.items()
        }}

    def restore_persisted_app_state(self, state: Mapping[str, Any]) -> None:
        saved = state.get("alarms")
        self._saved_alarms.clear()
        if not isinstance(saved, dict):
            return
        modes = app.P1_ALARM_MODES if self._route == "p1" else app.P2_ALARM_MODES
        for slot in (1, 2):
            fields = saved.get(str(slot))
            if not isinstance(fields, list) or len(fields) != 4:
                continue
            hour, minute, weekdays, mode = fields
            if (
                all(type(value) is int for value in fields)
                and 0 <= hour < 24 and 0 <= minute < 60 and 0 < weekdays <= 0xFF
                and mode in modes.values()
            ):
                self._saved_alarms[slot] = app.AlarmReport(slot, hour, minute, weekdays, mode, True)

    async def _enable_saved_alarm(self, slot: int) -> None:
        saved = self._saved_alarms.get(slot)
        if saved is None:
            raise invalid("minamoto_alarm_not_saved", slot=slot)
        modes = app.P1_ALARM_MODES if self._route == "p1" else app.P2_ALARM_MODES
        weekdays = (
            tuple(day for day in range(7) if saved.weekdays & (1 << ((day + 1) % 7)))
            if saved.weekdays > 0x80 else ()
        )
        await self.configure_alarm(AlarmRequest(
            enabled=True, slot=slot, hour=saved.hour, minute=saved.minute, weekdays=weekdays,
            wake_action=next(action for action, mode in modes.items() if mode == saved.mode),
            confirm_custom_position=True, reference_time=dt_util.now(),
        ))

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
        # Resubscribing to a retained link cannot rule out a reply still in flight.
        # A physical reconnect creates a new controller with empty alarm state.
        self._alarm_fenced.update(self._alarm_pending)
        self._alarm_pending.clear()
        if self._alarm_query is not None:
            self._alarm_query.ready.set()
            self._alarm_query = None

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

            def receive(sender: object, data: bytearray) -> None:
                if self._subscription is token and self._is_live(link):
                    self._receive(link, bytes(data), sender)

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

    def _receive(self, link: Link, raw: bytes, sender: object) -> None:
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
                if sender is link.notify:
                    self._settle_alarm_reply(link, report)

    def _settle_alarm_reply(self, link: Link, report: app.AlarmReport) -> None:
        if report.slot not in self._alarm_pending or report.slot in self._alarm_fenced:
            return
        if report.enabled and (
            report.hour > 23 or report.minute > 59 or not report.weekdays & 0x7F
        ):
            return
        self._alarm_pending.remove(report.slot)
        query = self._alarm_query
        if query is not None and query.link is link and (
            query.generation == self._coordinator.connection_generation
        ):
            query.receive(report)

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
        track_command_write: bool = True,
        retry_in_progress: bool = True,
    ) -> None:
        def verify() -> None:
            if not self._is_live(link):
                raise BedNotConnectedError()
            if before_write is not None:
                before_write()

        backend = None if retry_in_progress else native_bluez_backend(link.client)

        def submitted() -> None:
            self._frame_submitted(frame)
            if on_submit is not None:
                on_submit()

        async def write_once(outbound: bytes) -> None:
            assert backend is not None
            await write_bluez_with_admission(
                link.client, backend, link.write, outbound,
                response=self._route == "p1", admit=verify,
                on_submit=submitted, retry_in_progress=False,
            )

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
            on_submit=on_submit if backend is None else None,
            write_operation=write_once if backend is not None else None,
            on_settled_write_cancel=on_cancel,
            track_command_write=track_command_write,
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
        await self._hold(control, duration_ms)

    async def _hold(self, control: str, duration_ms: int) -> None:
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
            with self._save_hold(app.MEMORY_SAVE_MS if control in ("memory_1", "memory_2") else None):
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
                if (
                    control in ("memory_1", "memory_2")
                    and next_refresh is not None
                    and loop.time() >= deadline
                    and duration_ms >= app.MEMORY_SAVE_MS
                ):
                    self._position_saved(cancel)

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
        link = self._require_link()
        direction = app.control_frame(self._route, "head_up")
        await self._press_then_stop(
            lambda: self._send(link, direction, asyncio.Event()),
            lambda: self._release(link),
            repeat=True,
            interval_s=app.REFRESH_INTERVAL,
        )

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
        self.validate_memory_recall(memory_num)
        await self._press(f"memory_{memory_num}")

    async def program_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self._hold(f"memory_{memory_num}", app.MEMORY_SAVE_MS)

    async def sync_clock(self) -> None:
        await self._send(self._require_link(), app.clock_frame(self._route, dt_util.now()))

    async def refresh_alarms(self) -> None:
        async with self._alarm_lock:
            await self._send_alarm_queries(self._require_link(), (1, 2))

    @property
    def alarm_capability(self) -> AlarmCapability:
        return ALARM

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if alarm.slot not in (1, 2):
            raise invalid(
                "alarm_value_out_of_range", device_name=self._coordinator.name, option="slot", min=1, max=2
            )
        if not alarm.enabled:
            return
        if not alarm.time_provided:
            raise invalid("alarm_time_required")
        if alarm.wake_action not in app.P2_ALARM_MODES:
            raise invalid("alarm_wake_action_required", device_name=self._coordinator.name)
        if not alarm.confirm_custom_position:
            raise invalid("alarm_confirmation_required", device_name=self._coordinator.name)

    async def _receiver_matches_alarm_route(self, link: Link) -> bool:
        prefix = "okin" if self._route == "p1" else "smartbed"
        if backend := native_bluez_backend(link.client):
            from bleak.backends.bluezdbus import manager as bluez

            path = backend._device_path
            if not path:
                return False
            try:
                name = (await bluez.get_global_bluez_manager()).get_device_name(path)
            except (BleakError, OSError):
                return False
            return (
                native_bluez_backend(link.client) is backend
                and backend._device_path == path
                and isinstance(name, str)
                and name.lower().startswith(prefix)
            )

        # The selected scanner's packet is evidence on proxy and native HCI paths.
        # A HA display name or any other scanner's latest sighting cannot qualify.
        address = self._coordinator.address
        if link.client.address.casefold() != address.casefold():
            return False
        raw = fresh_raw_advertisement_from_source(
            self._coordinator.hass, address.upper(), client_source(link.client),
        )
        return raw is not None and raw_has_complete_local_name_matching(
            raw, lambda name: name.lower().startswith(prefix.encode()),
        )

    def _require_alarm_gatt(self, link: Link) -> None:
        writes, notifications = uart_candidates(link.client.services)
        route = link.write.uuid.lower(), link.notify.uuid.lower()
        uart_pair = route == (NUS_WRITE, NUS_NOTIFY) and (
            link.write.service_handle == link.notify.service_handle
        )
        if (
            writes != [link.write]
            or notifications != [link.notify]
            or not (uart_pair or route == (FFE9_WRITE, FFE4_NOTIFY))
            or ("write" if self._route == "p1" else "write-without-response") not in link.write.properties
            or not {"notify", "indicate"}.intersection(link.notify.properties)
        ):
            raise invalid("minamoto_alarm_gatt")

    async def _send_alarm_queries(
        self,
        link: Link,
        slots: tuple[int, ...],
        *,
        verify: Callable[[], None] | None = None,
        track_command_write: bool = True,
    ) -> None:
        frames = app.query_frames(self._route)
        queries = ((slots, frames[0]),) if self._route == "p1" else tuple(
            ((slot,), frames[slot - 1]) for slot in slots
        )
        for index, (query_slots, frame) in enumerate(queries):
            if index:
                await asyncio.sleep(app.QUERY_GAP)

            def submitted(query_slots: tuple[int, ...] = query_slots) -> None:
                # Repeated diagnostic reads still show reports. Once requests
                # overlap, their untagged replies cannot qualify this slot.
                self._alarm_fenced.update(self._alarm_pending.intersection(query_slots))
                self._alarm_pending.update(query_slots)

            await self._send(
                link, frame, before_write=verify, on_submit=submitted,
                track_command_write=track_command_write,
            )

    async def _query_alarm_slots(
        self,
        link: Link,
        generation: int,
        required: tuple[int, ...],
        verify: Callable[[], None],
    ) -> dict[int, app.AlarmReport]:
        blocked = self._alarm_pending | self._alarm_fenced
        if blocked.intersection(required):
            raise failed("minamoto_alarm_reconnect")
        query = _AlarmQuery(link, generation, required)
        self._alarm_query = query

        def verify_query() -> None:
            verify()
            if self._alarm_query is not query:
                raise BedNotConnectedError()

        try:
            # Keep the app's paired refresh when both slots are available.
            # A pending sibling cannot stop a disable or the selected slot's readback.
            slots = tuple(slot for slot in (1, 2) if slot not in blocked)
            await self._send_alarm_queries(
                link, slots, verify=verify_query, track_command_write=False,
            )
            verify_query()
            async with asyncio.timeout(ALARM_REPLY_TIMEOUT):
                await query.ready.wait()
            verify_query()
            return query.reports
        finally:
            self._alarm_query = None

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        target = app.alarm_target(self._route, alarm)
        async with self._alarm_lock:
            link = self._require_link()
            generation = self._coordinator.connection_generation
            subscription = self._subscription
            backend = getattr(link.client, "_backend", None)
            bluez_backend = native_bluez_backend(link.client)
            bluez_path = bluez_backend._device_path if bluez_backend is not None else None
            source = client_source(link.client)
            cancel = self._coordinator.cancel_command

            def verify() -> None:
                if cancel.is_set():
                    raise asyncio.CancelledError
                if (
                    not self._is_live(link)
                    or self._coordinator.connection_generation != generation
                    or self._subscription is not subscription
                    or getattr(link.client, "_backend", None) is not backend
                    or (bluez_backend is not None and bluez_backend._device_path != bluez_path)
                    or client_source(link.client) != source
                ):
                    raise BedNotConnectedError()

            matches = await self._receiver_matches_alarm_route(link)
            verify()
            if not matches:
                raise invalid("minamoto_alarm_receiver")
            self._require_alarm_gatt(link)
            if subscription is None:
                raise failed("minamoto_alarm_no_reply")

            selected = (alarm.slot,)
            regular = self._route == "p1"
            required = (1, 2) if regular or alarm.enabled else selected
            try:
                before = await self._query_alarm_slots(link, generation, required, verify)
            except TimeoutError as err:
                raise failed("minamoto_alarm_no_reply") from err
            sibling = before.get(3 - alarm.slot)
            if alarm.enabled and sibling is not None and sibling.enabled:
                if not regular and sibling.mode not in app.P2_ALARM_MODES.values():
                    raise failed("minamoto_alarm_sibling_mode", slot=sibling.slot)
                if (sibling.hour, sibling.minute) == (target.hour, target.minute) or sibling.mode == target.mode:
                    raise invalid("minamoto_alarm_duplicate", slot=sibling.slot)
            if not alarm.enabled and not before[alarm.slot].enabled:
                note_frame_skipped()
                return

            frame = app.p2_alarm_frame(target)
            if regular:
                assert sibling is not None
                if not alarm.enabled:
                    prior = before[alarm.slot]
                    target = replace(target, hour=prior.hour, minute=prior.minute)
                frame = app.p1_alarm_frame(target, sibling)

            submitted = False

            def mark_submitted() -> None:
                nonlocal submitted
                submitted = True

            try:
                await self._send(
                    link, frame, cancel,
                    before_write=verify, on_submit=mark_submitted, retry_in_progress=False,
                )
                verify()
                await asyncio.sleep(app.ALARM_REQUERY_DELAY)
                after = await self._query_alarm_slots(link, generation, required if regular else selected, verify)
            except asyncio.CancelledError as err:
                if submitted and cancel.is_set():
                    raise failed("minamoto_alarm_unconfirmed") from err
                raise
            except (BleakError, ConnectionError, TimeoutError) as err:
                if not submitted:
                    raise
                raise failed("minamoto_alarm_unconfirmed") from err
            observed = after[alarm.slot]
            if (target.enabled and observed != target) or (not target.enabled and observed.enabled):
                raise failed("minamoto_alarm_unconfirmed")
            if regular and sibling is not None:
                expected = sibling if sibling.enabled else replace(sibling, weekdays=0)
                peer = after[sibling.slot]
                if not peer.enabled:
                    peer = replace(peer, weekdays=0)
                if peer != expected:
                    raise failed("minamoto_alarm_unconfirmed")

            remembered = observed if alarm.enabled else before[alarm.slot]
            modes = app.P1_ALARM_MODES if regular else app.P2_ALARM_MODES
            if remembered.mode in modes.values():
                self._saved_alarms[alarm.slot] = remembered
                self._coordinator.save_app_state(self)


async def build_controller(ctx: BuildContext) -> MinamotoController:
    """Require a saved explicit route, irrespective of BLE name or services."""
    if ctx.variant not in MINAMOTO_VARIANTS:
        raise invalid("minamoto_route")
    return MinamotoController(ctx.coordinator, ctx.variant)
