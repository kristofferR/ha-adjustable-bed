"""ErgoBQ BED controls, authentication and replies owned by one GATT session."""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import asdict, dataclass, replace
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from ...codec import ergobq as codec
from ...codec import ergobq_schedule as schedule_codec
from ...command_scheduler import current_command_context, recheck_rejected_first_frame
from ...const import ERGOBQ_VARIANT_1_9
from ...controller_state import StateKey
from ...errors import invalid
from ...profiles import ergobq as app
from ...state_keys import LIGHT_LEVEL, LIGHT_TIMER_OPTION, UNDER_BED_LIGHTS_ON, UNDER_BED_LIGHTS_RGB
from ..base import BedController, ProfileExecution
from ..cancellation import cancellable, settled
from ..entity_specs import MotorControlSpec
from .playback import Playback, PlaybackState, ProgramSelection

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext
    from ..lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)
_POSITION_ROUTES: Final = ("controlA", "controlB", "controlAb")
_SUPERSEDED_SCHEDULE_ECHO_SECONDS: Final = 5.0
POSITIONS: Final = {dp: StateKey[int | None](f"ergobq_position_{dp}") for dp in app.AXES}
CHILD_LOCK: Final = StateKey[bool | None]("ergobq_child_lock")
MASSAGE_SYNC: Final = StateKey[bool | None]("ergobq_massage_sync")
SIDE: Final = StateKey[str | None]("ergobq_side")
IDENTITY: Final = StateKey[str | None]("ergobq_identity")
FAULTS: Final = StateKey[int | None]("ergobq_faults")
FAULT_NAMES: Final = (
    "head_motor",
    "foot_motor",
    "headrest_motor",
    "waist_motor",
    "control_box_overheat",
    "massage",
    "anti_pinch",
    "light",
)
FAULT_FLAGS: Final = {name: StateKey[bool | None](f"ergobq_fault_{name}") for name in FAULT_NAMES}
PARTNER_CONNECTED: Final = StateKey[bool | None]("ergobq_partner_connected")
PARTNER_BROADCAST: Final = StateKey[bool | None]("ergobq_partner_broadcast")
LIGHT_MINUTES: Final = StateKey[int | None]("ergobq_light_minutes")
LIGHT_REMAINING: Final = StateKey[int | None]("ergobq_light_remaining")
DIY_REMAINING: Final = StateKey[int | None]("ergobq_diy_remaining")
DIY_PLAYBACK: Final = StateKey[dict[str, int | None] | None]("ergobq_program")
SCHEDULE_COUNT: Final = StateKey[int | None]("ergobq_schedule_count")
SCHEDULES: Final = StateKey[list[dict[str, object]] | None]("ergobq_reported_schedules")
DEVICE_INFO: Final = tuple(
    StateKey[str | None](f"ergobq_{field}")
    for field in ("product_id", "hardware_version", "firmware_version")
)
_WEEKDAYS: Final = ("sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday")
MASSAGE_FIELDS: Final = {
    (zone, field): StateKey[int | None](f"ergobq_{zone}_{field}")
    for zone in ("head", "legs")
    for field in ("intensity", "minutes", "remaining")
}
MASSAGE_MODE: Final = {
    zone: StateKey[str | None](f"ergobq_{zone}_mode") for zone in ("head", "legs")
}
MASSAGE_TIMER_OPTION: Final = {
    zone: StateKey[str | None](f"ergobq_{zone}_timer_option") for zone in ("head", "legs")
}
MASSAGE_ON: Final = {zone: StateKey[bool | None](f"ergobq_{zone}_on") for zone in ("head", "legs")}


@dataclass(frozen=True, slots=True)
class Link:
    client: BleakClient
    write: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic
    generation: int


@dataclass(slots=True)
class ScheduleEchoGuard:
    until: float
    save: schedule_codec.Schedule | None = None
    confirmation: asyncio.Event | None = None


class ErgoBQController(ProfileExecution[app.ErgoBQProfile], BedController):
    def __init__(self, coordinator: AdjustableBedCoordinator, *, current: bool = False) -> None:
        super().__init__(coordinator)
        self.profile = app.PROFILE
        self.uses_product_layout = current
        self.axes = app.axes_for(coordinator.entry.data, current=current)
        self._tap_positions: dict[int, int] = {}
        self._reported_positions: dict[int, int] = {}
        self._position_report = asyncio.Event()
        self._position_epoch = 0
        self._position_route: int | None = None
        self._pending_position_route: int | None = None
        self._selected_position_route = False
        self._position_refresh_needed: set[int] = set()
        self._moving_axes: set[int] = set()
        self._link: Link | None = None
        self._authorized = False
        self._receiver = codec.Receiver()
        self._waiters: list[tuple[int, asyncio.Future[codec.Frame]]] = []
        self._write_notification: asyncio.Future[None] | None = None
        self._full_state_reply: tuple[asyncio.Future[bool], asyncio.Event] | None = None
        self._massages: dict[str, codec.Massage] = {}
        self._massage_remaining: dict[str, int] = {}
        self._massage_sync: bool | None = None
        self._sync_revision = 0
        self._private_write = ContextVar("ergobq_private_write", default=False)
        self._schedules: tuple[schedule_codec.Schedule, ...] | None = None
        self._schedule_report_seen = False
        self._schedule_reply = asyncio.Event()
        self._startup_schedule_deadline: float | None = None
        self._pending_schedules: Counter[int] = Counter()
        self._pending_schedule_deletes: dict[int, ScheduleEchoGuard] = {}
        self._superseded_schedule_echoes: dict[int, ScheduleEchoGuard] = {}
        self._schedule_timers: dict[int, asyncio.TimerHandle] = {}
        self._partner: bytes | None = None
        self._diy: tuple[int, tuple[codec.Segment, ...]] | None = None
        self._playback = Playback(self._publish_playback)

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.WRITE

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def commands_share_timer(self) -> bool:
        # A route change during a hold would send its release to another side.
        return True

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def position_number_specs(self):
        # The app values have no proven degrees/percentage mapping. The custom
        # numbers carry their own native targets and never use angle seeking.
        return ()

    @property
    def memory_slot_count(self) -> int:
        return 2

    @property
    def supports_clock_sync(self) -> bool:
        return True

    @property
    def supports_lights(self) -> bool:
        return True

    @property
    def supports_discrete_light_control(self) -> bool:
        return True

    @property
    def supports_light_state_feedback(self) -> bool:
        return True

    @property
    def supports_light_color_control(self) -> bool:
        return True

    @property
    def supported_color_mode(self) -> str:
        return "rgb"

    @property
    def preserves_unknown_rgb_power(self) -> bool:
        return True

    @property
    def publishes_rgb_light_state(self) -> bool:
        return True

    @property
    def supports_light_level_control(self) -> bool:
        return True

    @property
    def light_level_max(self) -> int:
        return 100

    @property
    def supports_light_timer(self) -> bool:
        return True

    @property
    def light_timer_options(self) -> list[str]:
        return list(app.LIGHT_TIMER_OPTIONS)

    async def set_light_timer(self, timer_option: str) -> None:
        if timer_option not in app.LIGHT_TIMER_OPTIONS:
            raise invalid("option_unavailable")
        await self.publish((codec.number(53, int(timer_option.split()[0])),))

    async def set_zone_massage_timer(self, zone: str, option: str) -> None:
        if zone not in MASSAGE_TIMER_OPTION or option not in app.MASSAGE_TIMER_OPTIONS:
            raise invalid("option_unavailable")
        await self.change_massage(zone, "minutes", int(option.split()[0]))

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        from .entities import motor_specs

        return motor_specs(self)

    @property
    def controller_button_specs(self):
        from .entities import buttons

        return buttons(self)

    @property
    def controller_number_specs(self):
        from .entities import numbers

        return numbers(self)

    @property
    def controller_switch_specs(self):
        from .entities import switches

        return switches(self)

    @property
    def controller_select_specs(self):
        from .entities import selects

        return selects(self)

    @property
    def controller_state_sensor_specs(self):
        from .entities import sensors

        return sensors(self)

    @property
    def controller_state_binary_sensor_specs(self):
        from .entities import binary_sensors

        return binary_sensors(self)

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(f"{dp}_{direction}" for dp in self.axes for direction in ("up", "down"))

    def _current(self, link: Link) -> bool:
        return (
            self._link is link
            and self.client is link.client
            and link.client.is_connected
            and getattr(self._coordinator, "controller", self) is self
        )

    def _live(self, *, authorized: bool = True) -> Link:
        link = self._link
        if link is None or not self._current(link) or authorized and not self._authorized:
            raise ConnectionError("ErgoBQ BED session is unavailable or unauthenticated")
        return link

    async def _send(
        self,
        link: Link,
        packet: bytes,
        cancel: asyncio.Event,
        *,
        setup: bool = False,
        on_submit: Callable[[], None] | None = None,
        on_final_submit: Callable[[], None] | None = None,
        on_final_write: Callable[[], None] | None = None,
        on_final_failure: Callable[[], None] | None = None,
        wait_for_notification: bool = False,
    ) -> None:
        chunk_size = max(1, link.client.mtu_size - 3)
        if "write-without-response" in link.write.properties:
            chunk_size = min(chunk_size, link.write.max_write_without_response_size)
        for pos in range(0, len(packet), chunk_size):
            chunk = packet[pos : pos + chunk_size]
            final = pos + chunk_size >= len(packet)

            def before_write(*, final: bool = final) -> None:
                self._before_write(link, on_submit)
                if final and on_final_submit is not None:
                    on_final_submit()

            for attempt in range(self.profile.attempts):
                if cancel.is_set():
                    raise asyncio.CancelledError
                if not self._current(link):
                    raise ConnectionError("ErgoBQ session changed before write")
                reply = None
                if wait_for_notification and final:
                    reply = asyncio.get_running_loop().create_future()
                    self._write_notification = reply
                private = self._private_write.set(packet[:4] == b"\x55\xaa\x00\x03")
                written = False
                try:
                    await self._write_gatt_with_retry(
                        codec.WRITE,
                        chunk,
                        cancel_event=cancel,
                        response="write-without-response" not in link.write.properties,
                        characteristic=link.write,
                        expected_client=link.client,
                        before_write=before_write,
                        on_write=on_final_write if final else None,
                        settle_write=True,
                        write_timeout=self.profile.write_timeout,
                        track_command_write=not setup,
                    )
                    written = True
                    if cancel.is_set():
                        raise asyncio.CancelledError
                    self._check_link(link)
                    if reply is not None:
                        await self._wait(reply, self.profile.response_timeout, cancel)
                    break
                except BaseException as err:
                    if final and on_final_failure is not None:
                        on_final_failure()
                    if not isinstance(err, (BleakError, TimeoutError)) or attempt == self.profile.attempts - 1:
                        raise
                    if pos == 0 and not setup and not written:
                        recheck_rejected_first_frame(cancel)
                    await cancellable(asyncio.sleep(self.profile.retry_delay), cancel)
                finally:
                    self._private_write.reset(private)
                    if reply is not None:
                        if self._write_notification is reply:
                            self._write_notification = None
                        reply.cancel()

    def _check_link(self, link: Link) -> None:
        if not self._current(link):
            raise ConnectionError("ErgoBQ operation belongs to a previous connection")

    def _before_write(self, link: Link, on_submit: Callable[[], None] | None) -> None:
        self._check_link(link)
        if on_submit is not None:
            on_submit()

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        # App actions are single-shot. HA pulse settings never repeat a DP map.
        await self._send(self._live(), command, cancel_event or self._coordinator.cancel_command)

    def diy_reselection(self, mode: int, program: bytes | None) -> Callable[[], None] | None:
        selection = ProgramSelection(mode, program)
        if not self.uses_product_layout or self._playback.active_selection != selection:
            return None
        link, epoch = self._live(), self._playback.selection_epoch

        def require_active() -> None:
            if not self._current(link) or self._playback.selection_epoch != epoch:
                raise invalid("bed_changed")

        return require_active

    async def select_diy(self, mode: int, program: bytes | None, *, reselect: bool | None = None) -> None:
        if not self.uses_product_layout:
            await self.publish(codec.run_diy(mode, program))
            return
        selection = ProgramSelection(mode, program)
        if reselect is None:
            reselect = self._playback.active_selection == selection
        if reselect:
            await self.publish(codec.run_diy(3))
            return
        if program is None and not selection.saved:
            raise ValueError("A custom program needs program data")
        packet = codec.publish(codec.run_diy(mode, program, current=True))

        await self._send(
            self._live(), packet, self._coordinator.cancel_command,
            on_submit=lambda: self._start_motion(self.axes),
            on_final_submit=lambda: self._playback.stage(selection),
            on_final_write=self._playback.commit,
            on_final_failure=self._playback.discard,
        )

    def _publish_playback(self, state: PlaybackState) -> None:
        self.forward_controller_state_updates(
            DIY_REMAINING(state.remaining),
            DIY_PLAYBACK({
                "mode": state.reported_mode,
                "segment": state.segment if state.segment >= 0 else None,
                "total_seconds": state.total,
            }),
        )

    def _find_schedule(self, task: int) -> schedule_codec.Schedule | None:
        return next((item for item in self._schedules or () if item.task == task), None)

    def reported_schedule(self, task: int) -> schedule_codec.Schedule:
        if not self.uses_product_layout:
            raise ValueError("Reported schedule editing requires ErgoBQ 1.9")
        schedule = self._find_schedule(task)
        if schedule is None:
            raise invalid("ergobq_schedule_state_required", task=task)
        return schedule

    def guard_schedule(self, task: int) -> Callable[[], None]:
        schedule = self.reported_schedule(task)
        link = self._live()

        def require_current() -> None:
            if not self._current(link) or self._find_schedule(task) is not schedule:
                raise invalid("bed_changed")

        return require_current

    @property
    def awaiting_startup_schedules(self) -> bool:
        """Whether the current link still expects an authorized startup report."""
        deadline = self._startup_schedule_deadline
        return (
            self._authorized and deadline is not None and not self._schedule_reply.is_set()
            and asyncio.get_running_loop().time() < deadline
        )

    async def wait_for_startup_schedules(self) -> None:
        """Allow the authorized startup CMD02's report to settle on this link."""
        deadline = self._startup_schedule_deadline
        if deadline is None or not self.awaiting_startup_schedules:
            return
        link = self._live()
        remaining = deadline - asyncio.get_running_loop().time()
        try:
            async with asyncio.timeout(min(remaining, self.profile.response_timeout)):
                await cancellable(self._schedule_reply.wait(), self._coordinator.cancel_command)
        except TimeoutError:
            pass
        self._check_link(link)

    async def publish(
        self, entries: tuple[codec.DP, ...], *, wait_for_delete: bool = False,
    ) -> None:
        packet = codec.publish(entries)
        record = next((dp.value for dp in entries if dp.id == 41 and dp.kind is codec.Kind.RAW
                     and len(dp.value) >= 2), None)
        if record is None:
            route = next((dp.value[0] for dp in entries if dp.id == 9 and dp.kind is codec.Kind.ENUM
                          and dp.value), None)
            if self.uses_product_layout and route is not None:
                await self._publish_position_route(packet, route)
            elif self.uses_product_layout and any(dp.id in (6, 61) for dp in entries):
                await self._send(
                    self._live(), packet, self._coordinator.cancel_command,
                    on_submit=lambda: self._start_motion(self.axes),
                )
            else:
                await self.write_command(packet)
            return

        task, status = record[:2]
        link = self._live()
        delete = self.uses_product_layout and status == 0
        previous_delete = self._pending_schedule_deletes.get(task)
        guard: ScheduleEchoGuard | None = None
        registered = False

        def submitted() -> None:
            nonlocal guard, registered
            if not registered:
                if delete:
                    # A save may be submitted before the receiver confirms this delete.
                    self._pending_schedule_deletes[task] = ScheduleEchoGuard(0)
                else:
                    guard = self._pending_schedule_deletes.get(task) or self._superseded_schedule_echoes.get(task)
                    if guard is not None:
                        saved = schedule_codec.parse_schedule(record, current=True).schedules
                        guard.save = saved[0] if saved else None
                    self._pending_schedules[task] += 1
                registered = True

        try:
            await self._send(link, packet, self._coordinator.cancel_command, on_submit=submitted)
        except BaseException:
            if registered and self._link is link:
                if delete:
                    if previous_delete is None:
                        self._pending_schedule_deletes.pop(task, None)
                    elif task in self._pending_schedule_deletes:
                        self._pending_schedule_deletes[task] = previous_delete
                else:
                    self._finish_schedule_write(task)
                    if guard is not None:
                        guard.save = None
            raise
        if not self._current(link):
            return
        if delete:
            if (pending_delete := self._pending_schedule_deletes.get(task)) is None:
                return
            if wait_for_delete:
                await self._wait_for_delete(link, task, pending_delete)
            else:
                self._schedule_refresh(link, task, delete=True)
        elif not self.uses_product_layout and status != 0 and task in self._pending_schedules:
            self._schedule_refresh(link, task)

    def _finish_schedule_write(self, task: int) -> None:
        if self._pending_schedules[task] > 1:
            self._pending_schedules[task] -= 1
        else:
            self._pending_schedules.pop(task, None)
            if not self.uses_product_layout:
                self._cancel_schedule_timer(task)

    def _cancel_schedule_timer(self, task: int) -> None:
        if (timer := self._schedule_timers.pop(task, None)) is not None:
            timer.cancel()

    def _clear_pending_schedules(self) -> None:
        self._pending_schedules.clear()
        for pending in self._pending_schedule_deletes.values():
            if pending.confirmation is not None:
                pending.confirmation.set()
        self._pending_schedule_deletes.clear()
        for timer in self._schedule_timers.values():
            timer.cancel()
        self._schedule_timers.clear()

    def _schedule_refresh(self, link: Link, task: int, *, delete: bool = False) -> None:
        self._cancel_schedule_timer(task)

        def due() -> None:
            self._coordinator.entry.async_create_background_task(
                self._coordinator.hass, self._refresh_pending_schedule(link, task, timer, delete=delete),
                name="ErgoBQ schedule refresh", eager_start=False,
            )

        timer = asyncio.get_running_loop().call_later(self.profile.schedule_refresh_delay, due)
        self._schedule_timers[task] = timer

    async def _refresh_pending_schedule(
        self, link: Link, task: int, timer: asyncio.TimerHandle, *, delete: bool
    ) -> None:
        def pending() -> bool:
            return (
                self._current(link) and self._authorized
                and self._schedule_timers.get(task) is timer
                and task in (self._pending_schedule_deletes if delete else self._pending_schedules)
            )

        async def query(_controller: BedController) -> None:
            await self._refresh_schedule_if_pending(link, task, pending, delete=delete)

        try:
            if pending():
                await self._coordinator.async_execute_controller_query(
                    query, run_if=pending, skip_disconnect=True, preserve_idle_deadline=True,
                )
        except (OSError, BleakError, HomeAssistantError) as err:
            _LOGGER.debug("ErgoBQ schedule refresh ended: %s", err)
        finally:
            if self._schedule_timers.get(task) is timer:
                self._schedule_timers.pop(task)

    async def _wait_for_delete(self, link: Link, task: int, guard: ScheduleEchoGuard) -> None:
        """Finish a sequential delete before its topology releases the link."""
        guard.confirmation = confirmation = asyncio.Event()

        def pending() -> bool:
            return self._current(link) and self._authorized and self._pending_schedule_deletes.get(task) is guard

        try:
            async with asyncio.timeout(self.profile.schedule_refresh_delay):
                await cancellable(confirmation.wait(), self._coordinator.cancel_command)
        except TimeoutError:
            await self._refresh_schedule_if_pending(link, task, pending, delete=True)
        finally:
            guard.confirmation = None

    async def _refresh_schedule_if_pending(
        self, link: Link, task: int, pending: Callable[[], bool], *, delete: bool,
    ) -> None:
        if not pending():
            return
        has_schedules = await self._refresh_status(link, self._coordinator.cancel_command, setup=True)
        if delete and pending():
            if has_schedules:
                self._pending_schedule_deletes.pop(task, None)
            else:
                self._update_schedules(schedule_codec.ScheduleReport(deleted_task=task))

    async def _wait[T](
        self, future: asyncio.Future[T], seconds: float, cancel: asyncio.Event
    ) -> T:
        async with asyncio.timeout(seconds):
            return await cancellable(self._await_future(future), cancel)

    async def _await_future[T](self, future: asyncio.Future[T]) -> T:
        return await future

    async def refresh_state(self) -> None:
        await self._refresh_status(self._live(), self._coordinator.cancel_command)

    async def _refresh_status(
        self, link: Link, cancel: asyncio.Event, *, setup: bool = False,
    ) -> bool:
        """Refresh the bed and report whether schedule data was available."""
        packet = codec.frame(2)
        if not self.uses_product_layout:
            await self._send(link, packet, cancel, setup=setup)
            return False
        reply: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        request = (reply, cancel)

        def submitted() -> None:
            self._full_state_reply = request

        try:
            await self._send(link, packet, cancel, setup=setup, on_submit=submitted)
            try:
                return await self._wait(reply, self.profile.response_timeout, cancel)
            except TimeoutError:
                # Only use the earlier DP41 cache if no full reply arrived.
                return self._schedule_report_seen
        finally:
            if self._full_state_reply is request:
                self._full_state_reply = None
            reply.cancel()

    async def request(
        self,
        command: int,
        payload: bytes,
        *,
        timeout: float,
        response_wait: bool = False,
        cancel: asyncio.Event | None = None,
        setup: bool = False,
    ) -> codec.Frame:
        link = self._live(authorized=not setup)
        event = cancel or self._coordinator.cancel_command
        future = asyncio.get_running_loop().create_future()
        self._waiters.append((command, future))
        try:
            # The sync/controller deadline starts before enqueue. Metadata and
            # unlink also wait for a notification at the last fragment. The
            # protocol response must independently match the command and payload.
            async with asyncio.timeout(timeout):
                await self._send(
                    link,
                    codec.frame(command, payload),
                    event,
                    setup=setup,
                    wait_for_notification=response_wait,
                )
                result = await cancellable(self._await_future(future), event)
            self._check_link(link)
            return result
        finally:
            self._waiters = [
                (cmd, pending) for cmd, pending in self._waiters if pending is not future
            ]
            future.cancel()

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        # Only CMD01 metadata is proven here. No generic DIS reads.
        return True

    async def async_on_connect(self, session: ControllerSession) -> None:
        products = app.CURRENT_PRODUCTS if self.uses_product_layout else app.LEGACY_PRODUCTS
        if self._coordinator.entry.data.get("product_type") not in products:
            raise ValueError("Select an explicit ErgoBQ BED product identity first")
        await session.async_start_notify()

    async def async_after_connect(self, session: ControllerSession) -> None:
        context = current_command_context()
        # Manual startup has no running caller, and must not reuse an old STOP
        # event. A command-owned connection keeps that caller's cancellation.
        cancel = context.cancel_event if context is not None else asyncio.Event()
        link = self._live(authorized=False)
        try:
            await cancellable(asyncio.sleep(self.profile.notify_settle), cancel)
            response = await self.request(
                3,
                b"\x01\x01" + self._coordinator.entry.data.get(app.STAMP, "").strip().encode(),
                timeout=self.profile.auth_timeout,
                cancel=cancel,
                setup=True,
            )
            if response.payload[0] != 1:
                raise ConnectionError("ErgoBQ channel authentication rejected")
            if not session.is_current():
                raise ConnectionError("ErgoBQ setup session changed")
            self._check_link(link)
            self._authorized = True
            loop = asyncio.get_running_loop()
            authorized_at = loop.time()
            await self._clock(link, cancel, setup=True)
            await cancellable(
                asyncio.sleep(max(0, authorized_at + self.profile.feature_delay - loop.time())), cancel,
            )
            await self._send(link, codec.frame(0), cancel, setup=True)
            await cancellable(
                asyncio.sleep(max(0, authorized_at + self.profile.state_delay - loop.time())), cancel,
            )
            await self._send(link, codec.frame(2), cancel, setup=True)
            if self.uses_product_layout:
                self._startup_schedule_deadline = loop.time() + self.profile.response_timeout
        except BaseException:
            self._authorized = False
            raise

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        self._notify_callback = callback
        if self._link is not None:
            self._check_link(self._link)
            return
        client = self.client
        if client is None or not client.is_connected:
            raise ConnectionError("No ErgoBQ BLE client")
        service = client.services.get_service(codec.SERVICE)
        if service is None:
            raise ConnectionError("ErgoBQ BED service is missing")
        write = next((char for char in service.characteristics if char.uuid == codec.WRITE), None)
        notify = next((char for char in service.characteristics if char.uuid == codec.NOTIFY), None)
        if (
            write is None
            or notify is None
            or not {"write", "write-without-response"}.intersection(write.properties)
        ):
            raise ConnectionError("ErgoBQ BED GATT roles are missing")
        link = self._link = Link(client, write, notify, self._coordinator.connection_generation)
        self._receiver = codec.Receiver()

        def receive(_sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if not self._current(link):
                return
            if (notice := self._write_notification) is not None and not notice.done():
                notice.set_result(None)
            # Channel-auth payloads can contain private association data.
            for packet in self._receiver.feed(bytes(data)):
                for command, waiter in tuple(self._waiters):
                    if not waiter.done() and command == packet.command and packet.payload:
                        waiter.set_result(packet)
                if packet.command == 5:
                    self.forward_raw_notification(codec.NOTIFY, packet.wire)
                    try:
                        self._status(codec.parse_dps(packet.payload))
                    except ValueError:
                        continue
                elif packet.command == 1 and self._authorized:
                    self.forward_controller_state_updates(*(
                        key(value) for key, value in zip(DEVICE_INFO, codec.device_info(packet.payload), strict=True)
                    ))
                elif packet.command in {0, 14} and self._authorized:
                    self.forward_raw_notification(codec.NOTIFY, packet.wire)
                elif packet.command == 3 and self._authorized and len(packet.payload) == 1 and packet.payload != b"\x01":
                    # Invalidate this link before any queued control or release
                    # can reach it after the bed removes the association.
                    self.on_disconnect()
                    self._coordinator.entry.async_create_background_task(
                        self._coordinator.hass, self._disconnect_association(link),
                        name="ErgoBQ association removed", eager_start=False,
                    )
                    return

        try:
            await client.start_notify(notify, receive)
            self._check_link(link)
        except BaseException:
            self.on_disconnect()
            raise

    def on_disconnect(self) -> None:
        self._link = None
        self._authorized = False
        self._receiver = codec.Receiver()
        self._massages.clear()
        self._massage_remaining.clear()
        self._massage_sync = None
        self._schedules = None
        self._schedule_report_seen = False
        self._startup_schedule_deadline = None
        self._schedule_reply.set()
        self._schedule_reply = asyncio.Event()
        self._position_route = None
        self._pending_position_route = None
        self._selected_position_route = False
        self._invalidate_motor_positions()
        self._clear_pending_schedules()
        self._superseded_schedule_echoes.clear()
        self._partner = None
        self._diy = None
        self._playback.disconnect()
        for _, waiter in self._waiters:
            waiter.cancel()
        self._waiters.clear()
        if self._write_notification is not None:
            self._write_notification.cancel()
            self._write_notification = None
        if self._full_state_reply is not None:
            self._full_state_reply[0].cancel()
            self._full_state_reply = None
        keys = (
            *POSITIONS.values(),
            CHILD_LOCK,
            MASSAGE_SYNC,
            SIDE,
            IDENTITY,
            FAULTS,
            LIGHT_MINUTES,
            LIGHT_REMAINING,
            DIY_REMAINING,
            *((DIY_PLAYBACK,) if self.uses_product_layout else ()),
            SCHEDULE_COUNT,
            SCHEDULES,
            *DEVICE_INFO,
            *MASSAGE_FIELDS.values(),
            *MASSAGE_ON.values(),
            *MASSAGE_MODE.values(),
            *MASSAGE_TIMER_OPTION.values(),
            *FAULT_FLAGS.values(),
            PARTNER_CONNECTED,
            PARTNER_BROADCAST,
            UNDER_BED_LIGHTS_ON,
            LIGHT_LEVEL,
            LIGHT_TIMER_OPTION,
            UNDER_BED_LIGHTS_RGB,
        )
        if getattr(self._coordinator, "controller", self) in (self, None):
            self.forward_controller_state_updates(*(key(None) for key in keys))

    async def stop_notify(self) -> None:
        link = self._link
        self.on_disconnect()
        self._notify_callback = None
        if link is not None and self.client is link.client and link.client.is_connected:
            await link.client.stop_notify(link.notify)

    def _invalidate_motor_positions(self) -> None:
        self._reported_positions.clear()
        self._tap_positions.clear()
        self._position_refresh_needed.clear()
        self._moving_axes.clear()
        self._position_epoch += 1
        self._position_report.set()

    def _forget_motion_positions(self, axes: tuple[int, ...]) -> None:
        for motor in axes:
            self._reported_positions.pop(motor, None)
            self._tap_positions.pop(motor, None)
        self._position_refresh_needed.update(axes)

    def _start_motion(self, axes: tuple[int, ...]) -> None:
        self._forget_motion_positions(axes)
        self._moving_axes.update(axes)

    async def _publish_position_route(self, packet: bytes, route: int) -> None:
        link = self._live()
        cancel = self._coordinator.cancel_command
        submitted = False

        def select_route() -> None:
            nonlocal submitted
            if not submitted:
                submitted = True
                self._pending_position_route = route
                self._selected_position_route = True
                self._position_route = None
                self._invalidate_motor_positions()
                self.forward_controller_state_updates(*(POSITIONS[dp](None) for dp in self.axes))

        try:
            await self._send(link, packet, cancel, on_submit=select_route)
        except (OSError, BleakError, HomeAssistantError, asyncio.CancelledError) as err:
            if submitted and self._current(link) and self._pending_position_route == route:
                # A failed callback can follow a delivered write. Only a fresh
                # state query may establish which side the receiver selected.
                self._pending_position_route = self._position_route = None
                self._invalidate_motor_positions()
                self.forward_controller_state_updates(SIDE(None), *(POSITIONS[dp](None) for dp in self.axes))
                if not isinstance(err, asyncio.CancelledError) and not cancel.is_set():
                    try:
                        await self._refresh_status(link, cancel, setup=True)
                    except (OSError, BleakError, HomeAssistantError) as refresh_err:
                        _LOGGER.debug("ErgoBQ route recovery ended: %s", refresh_err)
            raise

    def _update_motor_positions(self, values: dict[int, codec.Value], *, full_state: bool) -> bool:
        if self.uses_product_layout:
            if not self._authorized:
                return False
            route = codec.enum_index(values.get(9), _POSITION_ROUTES)
            if self._selected_position_route:
                expected = self._pending_position_route
                if expected is None:
                    expected = self._position_route
                if route is None or (route != expected and not full_state):
                    return False
                self._pending_position_route = None
            elif route is None and (self._position_route is None or 9 in values):
                return False
            if route is not None and route != self._position_route:
                if self._position_route is not None:
                    self._invalidate_motor_positions()
                    self.forward_controller_state_updates(*(POSITIONS[dp](None) for dp in self.axes))
                self._position_route = route
        for dp in self.axes if self.uses_product_layout else POSITIONS:
            value = values.get(dp)
            if type(value) is int:
                if self.uses_product_layout:
                    if not 0 <= value <= app.AXES[dp][1]:
                        self._forget_motion_positions((dp,))
                        self.forward_controller_state_update(POSITIONS[dp], None)
                        self._position_report.set()
                        continue
                    if dp in self._position_refresh_needed and 9 not in values:
                        continue
                self._reported_positions[dp] = value
                self._tap_positions.pop(dp, None)
                self._position_refresh_needed.discard(dp)
                self.forward_controller_state_update(POSITIONS[dp], value)
                self._position_report.set()
        return True

    def _is_full_state_report(self, values: dict[int, codec.Value]) -> bool:
        # CMD05 has no request ID. Require a route, all selected motors and
        # an independent bed setting so a position or schedule edit reply
        # cannot claim a pending CMD02.
        packed_light = values.get(54)
        return (
            codec.enum_index(values.get(9), _POSITION_ROUTES) is not None
            and all(type(values.get(dp)) is int for dp in self.axes)
            and (
                any(type(values.get(dp)) is bool for dp in (18, 30, 50))
                or isinstance(packed_light, bytes) and len(packed_light) >= 6
            )
        )

    def _status(self, values: dict[int, codec.Value]) -> None:
        request = self._full_state_reply
        reply = request[0] if request is not None and not request[1].is_set() else None
        full_state = reply is not None and not reply.done() and self._is_full_state_report(values)
        route_accepted = self._update_motor_positions(values, full_state=full_state)
        for dp, key in ((18, MASSAGE_SYNC), (30, CHILD_LOCK), (50, UNDER_BED_LIGHTS_ON)):
            value = values.get(dp)
            if type(value) is bool:
                self.forward_controller_state_update(key, value)
                if dp == 18:
                    self._massage_sync = value
                    self._sync_revision += 1
        for dp, key in (
            (51, LIGHT_LEVEL),
            (53, LIGHT_MINUTES),
            (55, LIGHT_REMAINING),
            *(() if self.uses_product_layout else (
                (16, MASSAGE_FIELDS["head", "remaining"]),
                (17, MASSAGE_FIELDS["legs", "remaining"]),
            )),
        ):
            value = values.get(dp)
            if type(value) is int:
                self.forward_controller_state_update(key, value)
                if dp == 53:
                    option = f"{value} min"
                    self.forward_controller_state_update(
                        LIGHT_TIMER_OPTION, option if option in app.LIGHT_TIMER_OPTIONS else None
                    )
        for dp, key, names, options in (
            (9, SIDE, _POSITION_ROUTES, ("a", "b", "ab")),
            (32, IDENTITY, ("unset", "a", "b"), ("unset", "a", "b")),
        ):
            value = values.get(dp)
            index = codec.enum_index(value, names)
            if dp == 9 and not route_accepted:
                continue
            if index is not None:
                self.forward_controller_state_update(key, options[index])
            elif type(value) is int:
                self.forward_controller_state_update(key, options[0])
        for dp, zone in ((12, "head"), (14, "legs")):
            value = values.get(dp)
            remaining = values.get(16 if dp == 12 else 17)
            if self.uses_product_layout and type(remaining) is int:
                self._massage_remaining[zone] = remaining
            if isinstance(value, bytes) and len(value) >= 4:
                massage = codec.Massage(value[0] == 1, value[1], value[2], value[3])
                try:
                    massage.encode()
                except ValueError:
                    continue
                self._massages[zone] = massage
                self.forward_controller_state_update(MASSAGE_ON[zone], massage.on)
                self.forward_controller_state_update(MASSAGE_MODE[zone], app.MODES[massage.mode])
                self.forward_controller_state_update(
                    MASSAGE_TIMER_OPTION[zone], f"{massage.minutes} min"
                )
                for field in ("intensity", "minutes"):
                    self.forward_controller_state_update(
                        MASSAGE_FIELDS[zone, field], getattr(massage, field)
                    )
            if self.uses_product_layout and zone in self._massage_remaining:
                if type(remaining) is int or isinstance(value, bytes) and len(value) >= 4:
                    current = self._massages.get(zone, codec.NO_MASSAGE)
                    seconds = min(max(self._massage_remaining[zone], 0), current.minutes * 60)
                    self.forward_controller_state_update(
                        MASSAGE_FIELDS[zone, "remaining"], seconds if current.on else 0,
                    )
        rgb = values.get(52)
        if isinstance(rgb, bytes) and len(rgb) >= 3:
            self.forward_controller_state_update(UNDER_BED_LIGHTS_RGB, (rgb[0], rgb[1], rgb[2]))
        packed = values.get(54)
        if isinstance(packed, bytes) and len(packed) >= 6:
            self.forward_controller_state_updates(
                UNDER_BED_LIGHTS_ON(packed[0] == 1),
                LIGHT_LEVEL(packed[1]),
                UNDER_BED_LIGHTS_RGB((packed[2], packed[3], packed[4])),
                LIGHT_MINUTES(packed[5]),
                LIGHT_TIMER_OPTION(
                    f"{packed[5]} min" if f"{packed[5]} min" in app.LIGHT_TIMER_OPTIONS else None
                ),
            )
        if (bitmap := codec.fault_bitmap(values.get(31))) is not None:
            self.forward_controller_state_update(FAULTS, bitmap)
            self.forward_controller_state_updates(
                *(
                    FAULT_FLAGS[name](bool(bitmap & 1 << bit))
                    for bit, name in enumerate(FAULT_NAMES)
                )
            )
        partner = values.get(33)
        if isinstance(partner, bytes):
            self._partner = partner[:6].ljust(6, b"\x00")
            self.forward_controller_state_updates(
                PARTNER_CONNECTED(any(self._partner)),
                PARTNER_BROADCAST(self._partner == bytes([255] * 6)),
            )
        program = values.get(60)
        if isinstance(program, bytes) and (not self.uses_product_layout or self._authorized):
            self._diy = codec.parse_diy(program, current=self.uses_product_layout)
        diy = values.get(61)
        if isinstance(diy, bytes):
            if self.uses_product_layout and self._authorized:
                self._playback.report(codec.parse_playback(diy))
            elif not self.uses_product_layout and len(diy) >= 4:
                self.forward_controller_state_update(DIY_REMAINING, int.from_bytes(diy[2:4], "big"))
        schedule = values.get(41)
        if self._authorized and (
            isinstance(schedule, bytes) or self.uses_product_layout and type(schedule) is int
        ):
            self._schedule_report_seen = True
            report = schedule_codec.parse_schedule(schedule, current=self.uses_product_layout)
            self._update_schedules(report, full_state=full_state)
            if report.deleted_task is None or report.clear_all:
                self._schedule_reply.set()
        if full_state and reply is not None and not reply.done():
            reply.set_result(41 in values)

    def _update_schedules(self, report: schedule_codec.ScheduleReport, *, full_state: bool = False) -> None:
        current = self._schedules or ()
        previous_by_task = {item.task: item for item in current}
        if not full_state and len(report.schedules) == 1:
            item = report.schedules[0]
            if (guard := self._superseded_schedule_echoes.get(item.task)) is not None:
                if asyncio.get_running_loop().time() >= guard.until:
                    self._superseded_schedule_echoes.pop(item.task)
                elif item == guard.save:
                    guard.save = None
                else:
                    return
        deleted = report.deleted_task
        if report.clear_all:
            superseded = (
                {item.task for item in current} | self._pending_schedules.keys()
                | self._pending_schedule_deletes.keys()
            )
            self._guard_schedule_echoes(superseded)
            current = ()
        elif deleted is not None:
            current = tuple(item for item in current if item.task != deleted)
        elif not full_state and len(report.schedules) == 1 and (
            report.schedules[0].task in self._pending_schedules
            or report.schedules[0].task in self._pending_schedule_deletes
        ):
            updated = report.schedules[0]
            current = (*(item for item in current if item.task != updated.task), updated)
        else:
            current = report.schedules[:5]
        if report.clear_all:
            self._clear_pending_schedules()
        elif deleted is not None:
            self._confirm_schedule_delete(deleted)
        elif full_state:
            reported = {item.task for item in report.schedules}
            for task in self._pending_schedule_deletes.keys() - reported:
                self._confirm_schedule_delete(task)
        else:
            for item in report.schedules:
                self._finish_schedule_write(item.task)
        # Preserve identity for a repeat report. A delete and recreation must
        # invalidate queued edits even when the new task has identical bytes.
        self._schedules = tuple(sorted(
            (previous if (previous := previous_by_task.get(item.task)) == item else item for item in current),
            key=lambda item: item.hour * 60 + item.minute,
        ))
        summary: list[dict[str, object]] = [
            self._schedule_state(item) for item in self._schedules
        ]
        self.forward_controller_state_updates(SCHEDULE_COUNT(len(summary)), SCHEDULES(summary))

    def _schedule_state(self, item: schedule_codec.Schedule) -> dict[str, object]:
        state: dict[str, object] = {
            "task": item.task,
            "enabled": item.enabled,
            "time": f"{item.hour:02d}:{item.minute:02d}",
            "weekdays": [day for index, day in enumerate(_WEEKDAYS, 1) if item.repeat & 1 << index],
        }
        if self.uses_product_layout:
            actions = item.actions
            if isinstance(actions, schedule_codec.DiyAction):
                state.update(kind="diy", mode=actions.mode)
            else:
                fields = asdict(actions)
                fields["scene"] = next((name for name, value in app.SCENES.items()
                                        if value == actions.scene), "none")
                fields["sync_massage"] = fields.pop("sync")
                fields["head"]["mode"] = app.MODES[actions.head.mode]
                fields["legs"]["mode"] = app.MODES[actions.legs.mode]
                state.update(kind="custom", **fields)
        return state

    def _confirm_schedule_delete(self, task: int) -> None:
        guard = self._pending_schedule_deletes.pop(task, None)
        self._cancel_schedule_timer(task)
        if guard is not None and guard.confirmation is not None:
            guard.confirmation.set()
        if guard is not None and guard.save is not None:
            self._pending_schedules[task] = 1
            guard.until = asyncio.get_running_loop().time() + _SUPERSEDED_SCHEDULE_ECHO_SECONDS
            self._superseded_schedule_echoes[task] = guard
        else:
            self._pending_schedules.pop(task, None)
            self._guard_schedule_echoes({task})

    def _guard_schedule_echoes(self, tasks: set[int]) -> None:
        if self.uses_product_layout and tasks:
            # DP41 carries no edit ID. Briefly ignore singleton echoes after
            # confirmation. A matching new save can apply within this window.
            until = asyncio.get_running_loop().time() + _SUPERSEDED_SCHEDULE_ECHO_SECONDS
            self._superseded_schedule_echoes.update(
                {task: ScheduleEchoGuard(until) for task in tasks if 1 <= task <= 5}
            )

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        diagnostics: dict[str, object] = {}
        if self._schedules is not None:
            rows = []
            for item in self._schedules:
                record = asdict(item)
                if isinstance(item.actions, schedule_codec.DiyAction) and item.actions.program is not None:
                    record["actions"]["program"] = item.actions.program.hex()
                rows.append(record)
            diagnostics["schedules"] = rows
        if self.uses_product_layout and self._diy is not None:
            mode, segments = self._diy
            diagnostics["program"] = {"mode": mode, "segments": [asdict(segment) for segment in segments]}
        return diagnostics

    async def target(self, motor: int, value: int) -> None:
        if motor not in self.axes:
            raise ValueError("Motor is not present in this layout")
        packet = codec.publish((codec.number(motor, codec.integer(value, 0, app.AXES[motor][1])),))
        if self.uses_product_layout:
            await self._send(
                self._live(), packet, self._coordinator.cancel_command,
                on_submit=lambda: self._start_motion((motor,)),
            )
        else:
            await self.write_command(packet)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise ValueError("Unknown ErgoBQ motor control")
        codec.integer(duration_ms, 1, 60000)
        axis, direction = control.split("_")
        motor = int(axis)
        link = self._live()
        event = self._coordinator.cancel_command
        started = False

        def sent() -> None:
            nonlocal started
            started = True
            if self.uses_product_layout:
                self._start_motion((motor,))

        async def release() -> None:
            if started and self._current(link):
                await self._stop_motion(link)

        async with self.releasing(release):
            value = app.AXES[motor][1] if direction == "up" else 0
            await self._send(
                link, codec.publish((codec.number(motor, value),)), event, on_submit=sent
            )
            await cancellable(asyncio.sleep(duration_ms / 1000), event)

    async def _move(self, motor: int, up: bool) -> None:
        if not self.uses_product_layout:
            await self.hold_control(f"{motor}_{'up' if up else 'down'}", 1000)
            return
        link = self._live()
        if motor not in self.axes:
            raise ValueError("Motor is not present in this layout")
        cancel = self._coordinator.cancel_command
        needs_refresh = motor in self._position_refresh_needed or (
            self._selected_position_route
            and self._position_route is None
            and self._pending_position_route is None
        )
        if needs_refresh:
            await self._refresh_status(link, cancel, setup=True)
        epoch = self._position_epoch

        def check_position_source() -> None:
            self._check_link(link)
            if self._position_epoch != epoch:
                raise invalid("ergobq_position_required")

        async def wait_for_position() -> int:
            while True:
                check_position_source()
                position = cached_position()
                if position is not None:
                    return position
                self._position_report.clear()
                await self._position_report.wait()

        def cached_position() -> int | None:
            return self._tap_positions.get(motor, self._reported_positions.get(motor))

        try:
            if (position := cached_position()) is None and not needs_refresh:
                async with asyncio.timeout(self.profile.position_timeout):
                    position = await cancellable(wait_for_position(), cancel)
        except TimeoutError as err:
            if not self._selected_position_route and motor not in self._position_refresh_needed:
                raise invalid("ergobq_position_required") from err
            # A completed side write may have no reply, or confirm only DP9.
            await self._refresh_status(link, cancel, setup=True)
            epoch = self._position_epoch
            position = cached_position()
        if position is None:
            raise invalid("ergobq_position_required")
        value = min(app.AXES[motor][1], max(0, position + (1 if up else -1)))
        attempted = False

        def submitted() -> None:
            nonlocal attempted
            check_position_source()
            if attempted:
                if self._tap_positions.get(motor) != value:
                    # Feedback superseded this packet while the write settled.
                    raise invalid("ergobq_position_required")
                return
            if cached_position() != position:
                raise invalid("ergobq_position_required")
            attempted = True
            self._reported_positions.pop(motor, None)
            self._moving_axes.add(motor)
            self._tap_positions[motor] = value

        try:
            await self._send(
                link, codec.publish((codec.number(motor, value),)), cancel,
                on_submit=submitted,
            )
        except BaseException:
            if (
                attempted and self._current(link) and self._position_epoch == epoch
                and self._tap_positions.get(motor) == value
            ):
                self._forget_motion_positions((motor,))
            raise

    async def move_head_up(self) -> None:
        await self._move(1, True)

    async def move_head_down(self) -> None:
        await self._move(1, False)

    move_back_up = move_head_up
    move_back_down = move_head_down

    async def move_legs_up(self) -> None:
        await self._move(2, True)

    async def move_legs_down(self) -> None:
        await self._move(2, False)

    move_feet_up = move_legs_up
    move_feet_down = move_legs_down

    async def stop_all(self) -> None:
        await self._stop_motion(self._live())

    async def _stop_motion(self, link: Link) -> None:
        axes = tuple(self._moving_axes)
        await self._send(
            link, codec.publish((codec.boolean(5, True),)), asyncio.Event(),
            on_submit=lambda: self._forget_motion_positions(axes),
        )
        self._moving_axes.difference_update(axes)

    move_head_stop = stop_all
    move_back_stop = stop_all
    move_legs_stop = stop_all
    move_feet_stop = stop_all

    async def scene(self, name: str, operation: int = 6) -> None:
        codec.integer(operation, 6, 8)
        await self.publish((codec.enumeration(operation, app.SCENES[name]),))

    async def preset_flat(self) -> None:
        await self.scene("flat")

    async def preset_memory(self, memory_num: int) -> None:
        codec.integer(memory_num, 1, 2)
        await self.scene(f"memory_{memory_num}")

    async def program_memory(self, memory_num: int) -> None:
        codec.integer(memory_num, 1, 2)
        await self.scene(f"memory_{memory_num}", 7)

    async def set_massage(self, zone: str, massage: codec.Massage) -> None:
        if zone not in MASSAGE_ON:
            raise ValueError("Unknown massage zone")
        targets = (zone,)
        if (
            self._massage_sync is True
            and len(self._massages) == 2
            and self._massages["head"] == self._massages["legs"]
        ):
            targets = ("head", "legs")
        link = self._live()
        previous = {target: self._massages.get(target) for target in targets}
        try:
            await self.publish(
                tuple(
                    codec.raw(12 if target == "head" else 14, massage.encode())
                    for target in targets
                )
            )
        except BaseException:
            for target in targets:
                if self._massages.get(target) is previous[target]:
                    self._massages.pop(target, None)
            raise
        if self._current(link):
            # Preserve successful intent for the next partial edit, without
            # overwriting a report received during the write. Entities still
            # show only values reported by the bed.
            for target in targets:
                if self._massages.get(target) is previous[target]:
                    self._massages[target] = massage

    async def set_massage_sync(self, enabled: bool) -> None:
        revision = self._sync_revision
        try:
            await self.publish((codec.boolean(18, enabled),))
        except BaseException:
            if revision == self._sync_revision:
                self._massage_sync = None
            raise
        if revision == self._sync_revision:
            self._massage_sync = enabled

    async def change_massage(self, zone: str, field: str, value: bool | int) -> None:
        current = self._massages.get(zone)
        if current is None:
            raise invalid("ergobq_massage_state_required")
        await self.set_massage(zone, replace(current, **{field: value}))

    async def lights_on(self) -> None:
        await self.publish((codec.boolean(50, True),))

    async def lights_off(self) -> None:
        await self.publish((codec.boolean(50, False),))

    async def set_light_level(self, level: int) -> None:
        await self.publish((codec.number(51, codec.integer(level, 0, 100)),))

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        await self.publish((codec.raw(52, bytes(codec.integer(v, 0, 255) for v in rgb_color)),))

    async def _clock(self, link: Link, cancel: asyncio.Event, *, setup: bool = False) -> None:
        now = dt_util.now()
        offset = now.utcoffset()
        await self._send(
            link,
            codec.clock(int(now.timestamp()), int(offset.total_seconds()) if offset else 0),
            cancel,
            setup=setup,
        )

    async def sync_clock(self) -> None:
        await self._clock(self._live(), self._coordinator.cancel_command)

    async def metadata(self) -> None:
        await self.request(1, b"\x00", timeout=self.profile.metadata_timeout, response_wait=True)

    async def unlink(self, phase: int = 2) -> None:
        codec.integer(phase, 2, 3)
        packet = codec.auth(self._coordinator.entry.data.get(app.STAMP, ""), phase=phase)
        link = self._live()
        try:
            response = await self.request(
                3, packet[6:-2], timeout=self.profile.unlink_timeout, response_wait=True
            )
            if response.payload[0] != 1:
                raise ConnectionError("ErgoBQ unlink rejected")
        finally:
            # A timed-out or cancelled request may already have reached the bed.
            if self._link is link:
                self.on_disconnect()
                await settled(self._disconnect_association(link))

    async def _disconnect_association(self, link: Link) -> None:
        def same_generation() -> bool:
            coordinator = self._coordinator
            return coordinator.connection_generation == link.generation and (
                coordinator.client is link.client and coordinator.controller is self
                or coordinator.client is None and coordinator.controller is None
            )

        await self._coordinator.async_disconnect(
            expected_session=same_generation,
        )

    def _format_command_trace_payload(self, command: bytes):
        if self._private_write.get() or command[:4] == b"\x55\xaa\x00\x03":
            return {"hex": "**REDACTED**", "length": len(command), "ascii_preview": None}
        return super()._format_command_trace_payload(command)


async def build_controller(ctx: BuildContext) -> ErgoBQController:
    return ErgoBQController(ctx.coordinator, current=ctx.variant == ERGOBQ_VARIANT_1_9)
