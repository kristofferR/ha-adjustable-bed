"""Session-bound Hugel Motion Plus controls over Keeson E6."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

from bleak.exc import BleakError, BleakGATTProtocolError

from ...address_lock import async_get_connect_lock
from ...card import CARD_MASSAGE, CARD_MASSAGE_TIMER, memory_card
from ...codec import keeson
from ...command_scheduler import (
    capture_caller_cancellation,
    current_command_context,
    note_frame_skipped,
)
from ...errors import BedNotConnectedError, invalid
from ...profiles import hugel as app
from ...profiles.hugel import Action
from ...profiles.keeson_qualified import HUGEL_RECEIVER, HugelRoles
from ...state_keys import MASSAGE_ACTIVE, MASSAGE_PATTERN, MASSAGE_TIMER_MINUTES, massage_intensity
from ..base import require_controller
from ..bluez_write import native_bluez_backend, write_bluez_with_admission
from ..catalog_buttons import Kind, catalog_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
    massage_timer_sensor_spec,
)
from ..proxy_write import esphome_peer, write_proxy_response
from ..running_position import RunningPosition
from .hugel_status import MassageStatus, MassageStatusAssembler

if TYPE_CHECKING:
    from collections.abc import Callable

    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...command_scheduler import CommandContext
    from ...execution import ExecutionCapabilities
    from ..lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)
_IO_TIMEOUT_S = 3.0
_HEAD_INTENSITY = massage_intensity("head")


@dataclass(slots=True)
class _Link:
    session: ControllerSession
    client: BleakClient
    roles: HugelRoles
    subscription: MassageStatusAssembler | None = None
    ready: bool = False
    retired: bool = False


class _GestureEnded(Exception):
    """The action lost admission before the next write or retry."""


async def _wait_until(at: float, cancel: asyncio.Event) -> bool:
    """Return whether cancellation won the wait."""
    try:
        async with asyncio.timeout_at(at):
            await cancel.wait()
    except TimeoutError:
        return False
    return True


class HugelController(RunningPosition):
    """Run finite Plus gestures and accept status on the admitted connection."""

    position_frames = frozenset(
        app.encode(action) for action in (Action.FLAT, Action.ZERO_GRAVITY, Action.ANTI_SNORE, *app.MEMORY)
    )
    motor_frames = frozenset(app.encode(action) for action in app.HOLD_CONTROLS.values())

    _link: _Link | None = None
    _status: MassageStatus | None = None
    _released: tuple[_Link, CommandContext] | None = None

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    @property
    def control_characteristic_uuid(self) -> str:
        return keeson.JALON_WRITE

    @property
    def diagnostic_read_exclusions(self) -> frozenset[str]:
        return frozenset({keeson.JALON_WRITE, keeson.JALON_NOTIFY})

    @property
    def requires_notification_channel(self) -> bool:
        return True

    def _is_current(self, link: _Link) -> bool:
        return (
            self._link is link
            and link.session.is_current()
            and link.client.address.casefold() == link.session.address.casefold()
            and native_bluez_backend(link.client) is link.roles.backend
            and esphome_peer(link.client, link.session.address) is link.roles.proxy
        )

    def _live(
        self, link: _Link | None = None, *, require_ready: bool = True, release: bool = False,
    ) -> _Link:
        if link is None:
            link = self._link
        if (
            link is None or not self._is_current(link)
            # An unanswered write through a proxy bars new keys, never a release or Stop.
            or (link.retired and not (release and link.roles.proxy is not None))
            or (require_ready and (not link.ready or link.subscription is None))
        ):
            raise BedNotConnectedError
        return link

    async def async_on_connect(self, session: ControllerSession) -> None:
        client = session.client
        if client is None or not session.is_current():
            raise BedNotConnectedError
        if not HUGEL_RECEIVER.is_confirmed(self._coordinator.entry.data, session.address):
            raise BedNotConnectedError("hugel_receiver_confirmation")
        self.on_disconnect()
        link = self._link = _Link(session, client, HUGEL_RECEIVER.resolve_roles(client, session.address))
        await session.async_start_notify()
        loop = asyncio.get_running_loop()
        next_confirmation = loop.time()

        def submitted() -> None:
            nonlocal next_confirmation
            next_confirmation = loop.time() + app.CONFIRMATION_INTERVAL_S

        cancel = asyncio.Event()
        for index in range(app.CONFIRMATION_COUNT):
            if index:
                await asyncio.sleep(max(0, next_confirmation - loop.time()))
            await self._send(link, app.CONFIRMATION, cancel, setup=True, on_submit=submitted)
        self._live(link, require_ready=False)
        if link.subscription is None:
            raise BedNotConnectedError
        link.ready = True

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._live(require_ready=False)
        async with self._ble_lock:
            self._live(link, require_ready=False)
            if link.subscription is not None:
                return
            for attempt in range(2):
                subscription = link.subscription = MassageStatusAssembler()

                def receive(
                    sender: BleakGATTCharacteristic,
                    data: bytearray,
                    owner: MassageStatusAssembler = subscription,
                ) -> None:
                    if (
                        not self._is_current(link) or link.retired
                        or link.subscription is not owner or sender is not link.roles.notifier
                    ):
                        return
                    packet = bytes(data)
                    self.forward_raw_notification(sender.uuid, packet)
                    if (status := owner.receive(packet)) is not None:
                        self._status = status
                        self.forward_controller_state_updates(
                            MASSAGE_TIMER_MINUTES(status.timer_minutes),
                            MASSAGE_PATTERN(status.wave),
                            _HEAD_INTENSITY(status.head_strength),
                            MASSAGE_ACTIVE(status.total_strength > 0),
                        )

                try:
                    async with asyncio.timeout(_IO_TIMEOUT_S):
                        await link.client.start_notify(link.roles.notifier, receive)
                    self._live(link, require_ready=False)
                    return
                except BaseException as error:
                    link.subscription = None
                    if self._is_current(link):
                        self._clear_status()
                    if attempt or not isinstance(error, BleakError):
                        raise
                    await asyncio.sleep(app.CONFIRMATION_INTERVAL_S)
                    self._live(link, require_ready=False)

    async def stop_notify(self) -> None:
        async with self._ble_lock:
            link = self._link
            if link is not None and link.subscription is not None and self._is_current(link):
                link.subscription = None
                self._clear_status()
                await link.client.stop_notify(link.roles.notifier)

    def _clear_status(self) -> None:
        self._status = None
        self.forward_controller_state_updates(
            MASSAGE_TIMER_MINUTES(None),
            MASSAGE_PATTERN(None),
            _HEAD_INTENSITY(None),
            MASSAGE_ACTIVE(None),
        )

    def on_disconnect(self) -> None:
        self._link = None
        self._released = None
        self._clear_status()

    async def _retire_uncertain_link(self, link: _Link) -> None:
        if not self._is_current(link):
            return
        # No completion came back for the submitted request. Keep this link
        # ineligible even if BlueZ cannot immediately close it.
        link.retired = True
        link.subscription = None
        self._clear_status()
        try:
            async with asyncio.timeout(_IO_TIMEOUT_S):
                await link.client.disconnect()
        except Exception:
            _LOGGER.debug("Failed to disconnect Hugel after an unsettled GATT write", exc_info=True)

    async def _send(
        self,
        link: _Link,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        setup: bool = False,
        cleanup: bool = False,
        deadline: float | None = None,
        on_submit: Callable[[], None] | None = None,
        on_cancel: Callable[[], None] | None = None,
    ) -> None:
        loop = asyncio.get_running_loop()
        owner = asyncio.current_task()
        context = None if setup or cleanup else current_command_context()
        caller_is_cancelling = capture_caller_cancellation()

        def admit() -> None:
            self._live(link, require_ready=not setup, release=cleanup)
            if link.subscription is None:
                raise BedNotConnectedError
            if (
                cancel.is_set()
                or (not cleanup and caller_is_cancelling())
                or (deadline is not None and loop.time() >= deadline)
                or (
                    context is not None and context.hold_deadline is not None
                    and loop.time() >= context.hold_deadline
                )
                or (
                    context is not None
                    and context.caller_is_cancelling is not None
                    and context.caller_is_cancelling()
                )
            ):
                note_frame_skipped()
                raise _GestureEnded

        def mark_submitted() -> None:
            self._frame_submitted(frame)
            if on_submit is not None:
                on_submit()

        async def write(outbound: bytes) -> None:
            if (proxy := link.roles.proxy) is not None:
                lock = async_get_connect_lock(link.session.hass, link.session.address)
                try:
                    await write_proxy_response(
                        link.client, proxy, lock, link.roles.writer, outbound,
                        loop.time() + _IO_TIMEOUT_S, admit=admit, on_submit=mark_submitted, owner=owner,
                        release=cleanup,
                    )
                except BedNotConnectedError:
                    if lock.proxy_disconnect_pending:
                        link.retired = True
                    raise
                self._live(link, require_ready=not setup)
                return

            backend = link.roles.backend
            assert backend is not None
            unsettled = False

            def submitted() -> None:
                nonlocal unsettled
                unsettled = True
                mark_submitted()

            def rejected() -> None:
                nonlocal unsettled
                unsettled = False

            try:
                async with asyncio.timeout(_IO_TIMEOUT_S):
                    await write_bluez_with_admission(
                        link.client, backend, link.roles.writer, outbound,
                        response=True, admit=admit, on_submit=submitted, on_rejected=rejected,
                        track_command_write=not (setup or cleanup),
                    )
                    unsettled = False
                    self._live(link, require_ready=not setup)
            except (_GestureEnded, BleakGATTProtocolError):
                raise
            except Exception:
                if unsettled:
                    await self._retire_uncertain_link(link)
                raise

        try:
            await self._write_gatt_with_retry(
                link.roles.writer.uuid, frame, cancel_event=cancel, response=True,
                characteristic=link.roles.writer, expected_client=link.client, before_write=admit,
                settle_write=True, on_settled_write_cancel=on_cancel, write_operation=write,
                track_command_write=not (setup or cleanup),
            )
        except _GestureEnded:
            if caller_is_cancelling():
                raise asyncio.CancelledError from None
            raise

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        raise self.not_supported("unscoped Bluetooth writes")

    async def _hold(self, action: Action, duration_ms: int = app.PRESS_MS) -> None:
        link = self._live()
        frame, release_frame = app.encode(action), app.encode(Action.RELEASE)
        context = current_command_context()
        cancel = self._coordinator.cancel_command
        if cancel.is_set():
            note_frame_skipped()
            return
        self._released = None
        if context is not None:
            context.hold_owns_release = True
            context.cleanup_stop_sent = False
            context.hold_cleanup_error = None
        loop = asyncio.get_running_loop()
        interval = app.REFRESH_MS / 1000
        started = loop.time()
        deadline = started + duration_ms / 1000
        next_tick = started + interval
        ended_at: float | None = None

        def submitted() -> None:
            nonlocal next_tick
            next_tick = loop.time() + interval

        def cancelled() -> None:
            nonlocal ended_at
            if ended_at is None:
                ended_at = loop.time()

        async def release() -> None:
            times = [deadline, loop.time()]
            if ended_at is not None:
                times.append(ended_at)
            if context is not None and context.cancellation_started_at is not None:
                times.append(context.cancellation_started_at)
            due = min(times) + app.RELEASE_MS / 1000
            await asyncio.sleep(max(0, due - loop.time()))
            try:
                if not self._is_current(link) or (link.retired and link.roles.proxy is None):
                    note_frame_skipped()
                    raise BedNotConnectedError
                await self._send(link, release_frame, asyncio.Event(), cleanup=True)
            except Exception as error:
                if context is not None:
                    context.hold_cleanup_error = error
                raise
            if context is not None:
                context.cleanup_stop_sent = True
                self._released = (link, context)

        async with self.releasing(release):
            try:
                # The app counts from the press, one refresh before the first key is out.
                save_ms = app.MEMORY_SAVE_MS - app.REFRESH_MS
                with self._save_hold(save_ms if action in app.MEMORY else None):
                    while next_tick < deadline and not await _wait_until(next_tick, cancel):
                        await self._send(
                            link, frame, cancel, deadline=deadline, on_submit=submitted,
                            on_cancel=cancelled,
                        )
                        if cancel.is_set():
                            break
                    if not cancel.is_set() and loop.time() < deadline:
                        await _wait_until(deadline, cancel)
            except _GestureEnded:
                pass
            except asyncio.CancelledError:
                cancelled()
                raise

    async def stop_all(self) -> None:
        link = self._live(release=True)
        if self._position_may_run:
            self._released = None
            await self._press_then_stop(
                lambda: self._send(link, app.encode(Action.BACK_UP), asyncio.Event()),
                lambda: self._send(link, app.encode(Action.RELEASE), asyncio.Event(), cleanup=True),
                repeat=True,
                interval_s=app.REFRESH_MS / 1000,
            )
            return
        context = current_command_context()
        if self._released is not None and context is not None:
            owner_link, owner = self._released
            if owner_link is link and any(old is owner for old in context.preempted_contexts):
                self._released = None
                return
        await self._send(link, app.encode(Action.RELEASE), asyncio.Event(), cleanup=True)

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return (
            MotorControlSpec(
                "back", "back", lambda c: c.move_back_up(), lambda c: c.move_back_down(),
                lambda c: c.stop_all(), hold=self._motor_hold("back"),
            ),
            MotorControlSpec(
                "legs", "legs", lambda c: c.move_legs_up(), lambda c: c.move_legs_down(),
                lambda c: c.stop_all(), hold=self._motor_hold("legs"),
            ),
            MotorControlSpec(
                "neck", "neck", lambda c: c.move_neck_up(), lambda c: c.move_neck_down(),
                lambda c: c.stop_all(), hold=self._motor_hold("neck"),
            ),
        )

    @staticmethod
    def _motor_hold(axis: str) -> ControllerMotorHoldSpec:
        return ControllerMotorHoldSpec(
            f"{axis}_up", f"{axis}_down", stop_scope="side", press_hold_ms=app.PRESS_MS,
            press_is_native=True, timed_move=False,
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(app.HOLD_CONTROLS)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in app.HOLD_CONTROLS:
            raise self.not_supported(control)
        if not 1 <= duration_ms <= app.MAX_HOLD_MS:
            raise invalid("hugel_hold_duration", limit=app.MAX_HOLD_MS)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        await self._hold(app.HOLD_CONTROLS[control], duration_ms)

    async def move_back_up(self) -> None:
        await self._hold(Action.BACK_UP)

    async def move_back_down(self) -> None:
        await self._hold(Action.BACK_DOWN)

    async def move_legs_up(self) -> None:
        await self._hold(Action.LEGS_UP)

    async def move_legs_down(self) -> None:
        await self._hold(Action.LEGS_DOWN)

    async def move_neck_up(self) -> None:
        await self._hold(Action.NECK_UP)

    async def move_neck_down(self) -> None:
        await self._hold(Action.NECK_DOWN)

    move_head_up = move_back_up
    move_head_down = move_back_down
    move_feet_up = move_legs_up
    move_feet_down = move_legs_down
    move_back_stop = move_head_stop = move_legs_stop = move_feet_stop = move_neck_stop = stop_all

    @property
    def has_neck_support(self) -> bool:
        return True

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return len(app.MEMORY)

    async def preset_flat(self) -> None:
        await self._hold(Action.FLAT)

    async def preset_zero_g(self) -> None:
        await self._hold(Action.ZERO_GRAVITY)

    async def preset_anti_snore(self) -> None:
        await self._hold(Action.ANTI_SNORE)

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self._hold(app.MEMORY[memory_num - 1])

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.memory_slot_count + 1))

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self._hold(app.MEMORY[memory_num - 1], app.MEMORY_SAVE_MS)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        light = catalog_button(
            "hugel_under_bed_light", "Under-bed light",
            lambda c: require_controller(c, HugelController)._hold(Action.UNDER_BED_LIGHT),
            kind=Kind.LIGHT, icon="mdi:lightbulb", cancel_movement=False,
        )
        assert light is not None
        return (
            light,
            *(
                ControllerButtonSpec(
                    key=f"program_memory_{slot}", name=f"Save memory {slot}",
                    press_fn=lambda c, n=slot: c.program_memory_confirmed(n),
                    translation_key=f"program_memory_{slot}",
                    requires_confirmation=True, enforce_confirmation=True,
                    scheduler_resource="configuration", combine_sides=False,
                    card=memory_card(slot, save=True),
                )
                for slot in sorted(self.memory_slots_programmed_by_presets)
            ),
        )

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def auto_enable_massage(self) -> bool:
        return True

    @property
    def supports_massage_wave_direction_control(self) -> bool:
        return True

    @property
    def massage_mode_step_is_timer(self) -> bool:
        return True

    async def massage_head_up(self) -> None:
        await self._hold(Action.MASSAGE_HEAD_UP)

    async def massage_head_down(self) -> None:
        await self._hold(Action.MASSAGE_HEAD_DOWN)

    async def massage_wave_next(self) -> None:
        await self._hold(Action.MASSAGE_WAVE_UP)

    async def massage_wave_previous(self) -> None:
        await self._hold(Action.MASSAGE_WAVE_DOWN)

    async def _tap(self, action: Action) -> None:
        try:
            await self._send(self._live(), app.encode(action), self._coordinator.cancel_command)
        except _GestureEnded:
            pass

    async def massage_toggle(self) -> None:
        await self._tap(Action.MASSAGE_TOGGLE)

    async def massage_off(self) -> None:
        await self._tap(Action.MASSAGE_OFF)

    async def massage_mode_step(self) -> None:
        await self._tap(Action.MASSAGE_TIMER)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            massage_timer_sensor_spec(
                "hugel_massage_timer", "hugel_massage_timer", MASSAGE_TIMER_MINUTES,
                card=CARD_MASSAGE_TIMER,
            ),
            ControllerStateSensorSpec(
                "hugel_massage_wave", "hugel_massage_wave", MASSAGE_PATTERN,
                "mdi:waves", entity_registry_enabled_default=True,
                card=CARD_MASSAGE, entity_category=None,
            ),
            ControllerStateSensorSpec(
                "hugel_head_massage_intensity", "hugel_head_massage_intensity", _HEAD_INTENSITY,
                "mdi:vibrate", entity_registry_enabled_default=True,
                card=CARD_MASSAGE, entity_category=None,
            ),
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (
            ControllerStateBinarySensorSpec(
                "hugel_massage_active", "hugel_massage_active", MASSAGE_ACTIVE,
                "mdi:vibrate", entity_registry_enabled_default=True,
                card=CARD_MASSAGE, entity_category=None,
            ),
        )

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        if self._status is None:
            return {}
        return {
            **asdict(self._status),
            "total_strength": self._status.total_strength,
        }
