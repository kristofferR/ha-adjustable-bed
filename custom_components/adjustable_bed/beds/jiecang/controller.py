"""Controllers over the Jiecang codec.

``JiecangProfileController`` is the glue every Jiecang profile shares: it
drives held movement, stop, presets and memory from a ``JiecangProfile``.
``JiecangController`` is the legacy route of the ``jiecang`` bed type, from
smartbed-mqtt reverse engineering.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Callable
from contextvars import ContextVar
from functools import partial
from typing import TYPE_CHECKING

from bleak.exc import BleakError
from homeassistant.exceptions import ServiceValidationError

from ...codec import jiecang as codec
from ...command_scheduler import (
    admit_frame,
    note_frame_skipped,
    note_frame_submitted,
    note_frame_written,
)
from ...const import JIECANG_CHAR_UUID
from ...errors import BedNotConnectedError, failed
from ...profiles.jiecang import (
    DREAMOTION_108,
    LEGACY,
    JiecangProfile,
    Layout,
    NameRule,
    Schedule,
    Tap,
    light_toggle_command,
    memory_command,
    motion_command,
    preset_command,
)
from ..base import BedController, ProfileExecution
from ..cancellation import attempt_all, settled
from ..entity_specs import MotorControlSpec
from ..running_position import RunningPosition

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...codec.jiecang import Axis, Preset
    from ...coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)
RELEASE_TIMEOUT_S = 5.0  # Bound cleanup I/O without changing the app's frame cadence.
_CHECKED_STOP_DEADLINE: ContextVar[float | None] = ContextVar("jiecang_checked_stop_deadline", default=None)

type _NotificationHandler = Callable[[BleakGATTCharacteristic, bytearray], None]


class JiecangProfileController(ProfileExecution[JiecangProfile], RunningPosition):
    """Drive the Jiecang codec from a profile; subclasses select the transport."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        profile: JiecangProfile,
        layout: Layout | None = None,
        *,
        stop_recalled_positions: bool = False,
    ) -> None:
        super().__init__(coordinator)
        if profile.layouts and layout not in profile.layouts:
            raise ValueError(f"Layout {layout} is unavailable for the {profile.key} profile")
        self.profile = profile
        self.layout: Layout | None = layout
        self._write_uuid = ""
        self._wire_session: tuple[BleakClient, int] | None = None
        self._wire_retired = False
        self._notification_token: object | None = None
        self._recall_stop_frame: bytes | None = None
        if stop_recalled_positions and layout is not None:
            axes = profile.layouts[layout]
            self.position_frames = frozenset((
                *(preset_command(layout, key) for key in ("flat", "zero_g", "anti_snore", "yoga")),
                *(memory_command(profile, slot) for slot in range(1, profile.memory_slots + 1)),
            ))
            self.motor_frames = frozenset(
                motion_command(profile, layout, axis, up) for axis in axes for up in (True, False)
            )
            axis = "both_backs" if "both_backs" in axes else "back"
            self._recall_stop_frame = motion_command(profile, layout, axis, True)

    def _select_transport(self) -> None:
        """Set ``_write_uuid`` and the write mode from the discovered GATT roles."""
        raise NotImplementedError

    def validate_wake_massage(self, head_level: int, foot_level: int) -> None:
        """Check profile-specific wake massage restrictions before starting a batch."""

    @property
    def control_characteristic_uuid(self) -> str:
        return self._write_uuid

    def _write_client(self) -> BleakClient | None:
        return self.client

    @property
    def _write_characteristic(self) -> BleakGATTCharacteristic | None:
        """The exact GATT role, when a profile selects it on connection."""
        return None

    def _tracks_write(self, command: bytes) -> bool:
        return True

    def _check_write(self, command: bytes) -> None:
        """Check report-dependent commands immediately before submitting a frame."""

    @property
    def _name_rule(self) -> NameRule:
        if self.profile.name_rule is None:
            raise ValueError("This profile cannot rename the bed")
        return self.profile.name_rule

    def _wire_is_current(self) -> bool:
        if self._wire_session is None or self._wire_retired:
            return False
        client, generation = self._wire_session
        return (
            self.client is client
            and client.is_connected
            and self._coordinator.connection_generation == generation
        )

    def _bind_wire_client(self) -> BleakClient:
        """Pin this controller's writes to the link on which it began operating."""
        client = self._write_client()
        if client is None or client is not self.client or not client.is_connected:
            if self.profile is DREAMOTION_108:
                note_frame_skipped()
                raise BedNotConnectedError
            raise ConnectionError("Not connected to bed")
        if self._wire_session is None:
            self._wire_session = (client, self._coordinator.connection_generation)
        self._require_wire_session()
        return client

    def _require_wire_session(self) -> None:
        if not self._wire_is_current():
            note_frame_skipped()
            raise BedNotConnectedError

    async def stop_on_checked_link(self, session: object, generation: int) -> None:
        """Run paired abort STOP on the link that admitted the preset."""
        if (
            self._coordinator.controller is not self
            or self._coordinator.ready_connection_generation != generation
            or self.command_capability_session is not session
        ):
            raise BedNotConnectedError(receiver_address=self._coordinator.address)
        scope = _CHECKED_STOP_DEADLINE.set(asyncio.get_running_loop().time() + RELEASE_TIMEOUT_S)
        try:
            await self.stop_all()
        finally:
            _CHECKED_STOP_DEADLINE.reset(scope)

    def _guard_notifications(self, receive: _NotificationHandler) -> _NotificationHandler:
        token = self._notification_token = object()

        def guard(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if self._notification_token is token and self._wire_is_current():
                receive(sender, data)

        return guard

    def _retire_notifications(self) -> BleakClient | None:
        self._notification_token = None
        return self.client if self._wire_is_current() else None

    def on_disconnect(self) -> None:
        self._wire_retired = True

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        # Keep the action that requested the write in the support trace.
        frame = inspect.currentframe()
        origin = frame.f_back.f_code.co_name if frame and frame.f_back else None
        del frame
        await self._write_profile_command(
            command, repeat_count, repeat_delay_ms, cancel_event, command_origin=origin,
        )

    async def _write_profile_command(
        self,
        command: bytes,
        repeat_count: int,
        repeat_delay_ms: int,
        cancel_event: asyncio.Event | None = None,
        *,
        deadline: float | None = None,
        command_origin: str | None = None,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        """Write once per application action, without inventing ACK or retry packets."""
        client = self._bind_wire_client()
        if not self._write_uuid:
            self._select_transport()
        cancel = cancel_event if cancel_event is not None else self._coordinator.cancel_command
        characteristic = self._write_characteristic
        uuid = self._write_uuid
        response = self._write_with_response
        tracked = self._tracks_write(command)
        self._record_command_trace(
            uuid,
            command,
            response=response,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            characteristic=characteristic,
            command_origin=command_origin,
        )
        loop = asyncio.get_running_loop()
        started = loop.time()
        stop_deadline = _CHECKED_STOP_DEADLINE.get()
        for index in range(repeat_count):
            if index:
                delay: float = repeat_delay_ms
                if self.profile.fixed_rate:
                    delay = index * repeat_delay_ms - (loop.time() - started) * 1000
                if await self._pause(delay, cancel):
                    if tracked:
                        note_frame_skipped()
                    return
            elif cancel.is_set():
                if tracked:
                    note_frame_skipped()
                return
            async with asyncio.timeout_at(stop_deadline), self._ble_lock:
                if stop_deadline is not None and loop.time() >= stop_deadline:
                    raise TimeoutError
                try:
                    if (
                        not self._wire_is_current() or client is not self._write_client()
                        or self._tap_client is not None and client is not self._tap_client
                    ):
                        raise BedNotConnectedError
                except BedNotConnectedError:
                    if tracked:
                        note_frame_skipped()
                    raise
                if cancel.is_set() or (deadline is not None and loop.time() >= deadline):
                    if tracked:
                        note_frame_skipped()
                    return
                if tracked:
                    admit_frame(cancel)
                    try:
                        self._check_write(command)
                    except ServiceValidationError:
                        note_frame_skipped()
                        raise
                self._frame_submitted(command)
                if on_submit is not None:
                    on_submit()
                if tracked:
                    note_frame_submitted(cancel)
                try:
                    await client.write_gatt_char(characteristic or uuid, command, response=response)
                except (ConnectionError, asyncio.CancelledError) as err:
                    if self.profile is not DREAMOTION_108:
                        raise
                    cancelled = isinstance(err, asyncio.CancelledError)
                    task = asyncio.current_task()
                    if cancelled and (cancel.is_set() or (task is not None and task.cancelling())):
                        raise
                    # A Bluetooth write can fail or be cancelled while the link stays up.
                    # Report it to the caller and allow cleanup on that same link only.
                    self._require_wire_session()
                    if command in (codec.LONG_RELEASE, codec.SHORT_RELEASE):
                        raise failed("bed_stop_unconfirmed") from err
                    raise BleakError("Write cancelled" if cancelled else "Write failed") from err
                if not self._wire_is_current():
                    if tracked:
                        note_frame_skipped()
                    raise BedNotConnectedError
                self._frame_written(command)
                if tracked:
                    note_frame_written(cancel)

    @staticmethod
    async def _pause(milliseconds: float, cancel: asyncio.Event) -> bool:
        """Wait, returning True early when the running action is stopped."""
        if cancel.is_set():
            return True
        if milliseconds <= 0:
            return False
        try:
            await asyncio.wait_for(cancel.wait(), milliseconds / 1000)
        except TimeoutError:
            return False
        return True

    async def _schedule(
        self, schedule: Schedule, *,
        write_frame: Callable[[bytes, asyncio.Event], Awaitable[None]] | None = None,
    ) -> bool:
        """Send frames at absolute offsets until the command is cancelled."""
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        started = loop.time()
        for offset, command in schedule:
            if await self._pause(offset - (loop.time() - started) * 1000, cancel):
                return False
            if write_frame is None:
                await self.write_command(command, cancel_event=cancel)
            else:
                await write_frame(command, cancel)
        return not cancel.is_set()

    async def _send_releases(
        self, releases: Schedule, interrupted: asyncio.Event, *, elapsed_ms: float = 0,
    ) -> None:
        """Send every delayed release, also when cancelled. ``interrupted`` ends the pauses."""
        loop = asyncio.get_running_loop()
        started = loop.time() - elapsed_ms / 1000

        async def send(offset: float, command: bytes) -> None:
            await self._pause(offset - (loop.time() - started) * 1000, interrupted)
            if self.profile is not DREAMOTION_108:
                await self.write_command(command, cancel_event=asyncio.Event())
                return
            # Reserve time for the second release even when the first one stalls.
            async with asyncio.timeout(RELEASE_TIMEOUT_S / len(releases)) as limit:
                await self.write_command(command, cancel_event=asyncio.Event())
            if limit.expired():  # A Bluetooth backend may consume cancellation.
                raise TimeoutError

        await settled(attempt_all(partial(send, *frame) for frame in releases))

    async def _tap(self, command: bytes, tap: Tap) -> None:
        try:
            await self.write_command(command, tap.repeats, tap.repeat_ms)
            if tap.release is not None:
                await self._pause(tap.release_after_ms, self._coordinator.cancel_command)
        finally:
            if tap.release is not None:
                await self.write_command(tap.release, cancel_event=asyncio.Event())

    # Movement

    @property
    def supports_motor_control(self) -> bool:
        return True

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        if self.layout is None:
            return super().motor_control_specs

        def spec(axis: Axis) -> MotorControlSpec:
            return MotorControlSpec(
                key=axis,
                translation_key="back_legs" if axis == "both" else axis,
                open_fn=lambda ctrl: JiecangProfileController._dispatch_axis(ctrl, axis, True),
                close_fn=lambda ctrl: JiecangProfileController._dispatch_axis(ctrl, axis, False),
                stop_fn=lambda ctrl: ctrl.stop_all(),
                timed_move_fn=partial(self._timed_axis, axis) if self.profile is DREAMOTION_108 else None,
            )

        return tuple(spec(axis) for axis in self.profile.layouts[self.layout])

    @staticmethod
    async def _dispatch_axis(controller: BedController, axis: Axis, up: bool) -> None:
        """A retained entity spec must operate on the newly connected controller."""
        if not isinstance(controller, JiecangProfileController):
            raise ValueError("Motor controls require the configured Jiecang profile")
        await controller._move_axis(axis, up)

    async def _move_axis(self, axis: Axis, up: bool) -> None:
        if self.layout is not None:
            command = motion_command(self.profile, self.layout, axis, up)
        elif axis in ("back", "legs"):
            # The motor-count layout drives only the back and legs motors.
            command = codec.motion(axis, up)
        else:
            raise NotImplementedError(f"{axis} motor not supported on this bed")
        hold = self.profile.hold
        cancel = self._coordinator.cancel_command
        # A leased hold refreshes at the app's interval until its lease ends.
        leased = self.leased_hold_refreshes(hold.repeat_ms)
        try:
            await self.write_command(
                command,
                leased or hold.repeats or self._coordinator.motor_pulse_count,
                hold.repeat_ms,
            )
            # A cancelled action never restarts movement to imitate the app,
            # and neither does a leased hold that reached its ceiling.
            if hold.final_frame and not cancel.is_set() and leased is None:
                await self.write_command(command)
        finally:
            await self._send_releases(hold.releases, self._hold_interrupted())

    @staticmethod
    async def _timed_axis(axis: Axis, controller: BedController, up: bool, duration_ms: int) -> None:
        if (
            not isinstance(controller, JiecangProfileController)
            or controller.profile is not DREAMOTION_108
            or controller.layout is None
        ):
            raise BedNotConnectedError("bed_changed")
        hold = controller.profile.hold
        if controller.leased_hold_refreshes(hold.repeat_ms) is not None:
            await controller._move_axis(axis, up)
            return

        command = motion_command(controller.profile, controller.layout, axis, up)
        cancel = controller._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        deadline = loop.time() + duration_ms / 1000
        count = (duration_ms + hold.repeat_ms - 1) // hold.repeat_ms
        try:
            # No new direction frame after the movement deadline. A submitted
            # frame can finish until the first release is due.
            async with asyncio.timeout_at(deadline + hold.releases[0][0] / 1000) as limit:
                await controller._write_profile_command(command, count, hold.repeat_ms, cancel, deadline=deadline)
            if limit.expired():
                raise TimeoutError
            await controller._pause((deadline - loop.time()) * 1000, cancel)
        finally:
            await controller._send_releases(
                hold.releases, controller._hold_interrupted(), elapsed_ms=max(0, (loop.time() - deadline) * 1000),
            )

    async def stop_all(self) -> None:
        tap = self._recall_stop_frame
        if tap is None:
            await self._stop_motion()
            return
        await self._press_then_stop(
            lambda: self.write_command(tap, cancel_event=asyncio.Event()),
            self._stop_motion,
            repeat=True,
            interval_s=self.profile.hold.repeat_ms / 1000,
        )

    async def _stop_motion(self) -> None:
        # An explicit stop has no release delay before its first frame.
        releases = self.profile.hold.releases
        await self._send_releases(
            tuple((offset - releases[0][0], command) for offset, command in releases),
            asyncio.Event(),
        )

    async def move_back_up(self) -> None:
        await self._move_axis("back", True)

    async def move_back_down(self) -> None:
        await self._move_axis("back", False)

    async def move_back_stop(self) -> None:
        await self.stop_all()

    async def move_head_up(self) -> None:
        await self._move_axis("head", True)

    async def move_head_down(self) -> None:
        await self._move_axis("head", False)

    async def move_head_stop(self) -> None:
        await self.stop_all()

    async def move_legs_up(self) -> None:
        await self._move_axis("legs", True)

    async def move_legs_down(self) -> None:
        await self._move_axis("legs", False)

    async def move_legs_stop(self) -> None:
        await self.stop_all()

    async def move_feet_up(self) -> None:
        await self.move_legs_up()

    async def move_feet_down(self) -> None:
        await self.move_legs_down()

    async def move_feet_stop(self) -> None:
        await self.stop_all()

    # Presets and memory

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
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return self.profile.memory_slots

    async def _preset(self, preset: Preset) -> None:
        await self._tap(preset_command(self.layout, preset), self.profile.recall)

    async def preset_flat(self) -> None:
        await self._preset("flat")

    async def preset_zero_g(self) -> None:
        await self._preset("zero_g")

    async def preset_anti_snore(self) -> None:
        await self._preset("anti_snore")

    async def preset_memory(self, memory_num: int) -> None:
        await self._tap(memory_command(self.profile, memory_num), self.profile.recall)

    async def program_memory(self, memory_num: int) -> None:
        await self._tap(
            memory_command(self.profile, memory_num, save=True), self.profile.memory_save
        )


class JiecangController(JiecangProfileController):
    """Legacy route: fixed back/legs axes, three memory slots and 0-10 massage."""

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator, LEGACY)
        self._select_transport()
        self._massage_back_level = 0
        self._massage_leg_level = 0
        _LOGGER.debug(
            "JiecangController initialized with control characteristic %s", self._write_uuid
        )

    def _select_transport(self) -> None:
        """Prefer G3, then G1, else the generic write characteristic. Always with response."""
        self._write_uuid = JIECANG_CHAR_UUID
        services = self.client.services if self.client is not None else None
        if services is None:
            return
        for key in self.profile.transports:
            transport = codec.TRANSPORTS[key]
            service = services.get_service(transport.service_uuid)
            if service is not None and service.get_characteristic(transport.write_uuid):
                self._write_uuid = transport.write_uuid
                return

    # The legacy head and feet controls drive the back and legs motors.
    async def move_head_up(self) -> None:
        await self._move_axis("back", True)

    async def move_head_down(self) -> None:
        await self._move_axis("back", False)

    async def preset_memory(self, memory_num: int) -> None:
        if 1 <= memory_num <= self.profile.memory_slots:
            await super().preset_memory(memory_num)
        else:
            _LOGGER.warning("Jiecang beds support memory presets 1-3 only")

    async def program_memory(self, memory_num: int) -> None:
        if 1 <= memory_num <= self.profile.memory_slots:
            await super().program_memory(memory_num)
        else:
            _LOGGER.warning("Jiecang beds support memory presets 1-3 only")

    @property
    def supports_lights(self) -> bool:
        return True

    async def lights_toggle(self) -> None:
        await self.write_command(light_toggle_command(self.profile))

    async def massage_toggle(self) -> None:
        if self._massage_back_level > 0 or self._massage_leg_level > 0:
            await self.write_command(codec.massage_stop())
            self._massage_back_level = 0
            self._massage_leg_level = 0
        else:
            await self.write_command(codec.massage_start())

    async def massage_mode_step(self) -> None:
        await self.write_command(codec.massage_mode())

    async def massage_off(self) -> None:
        self._massage_back_level = 0
        self._massage_leg_level = 0
        await self.write_command(codec.massage("back", 0))
        await self.write_command(codec.massage("legs", 0))

    async def massage_head_up(self) -> None:
        self._massage_back_level = min(10, self._massage_back_level + 1)
        await self.write_command(codec.massage("back", self._massage_back_level))

    async def massage_head_down(self) -> None:
        self._massage_back_level = max(0, self._massage_back_level - 1)
        await self.write_command(codec.massage("back", self._massage_back_level))

    async def massage_foot_up(self) -> None:
        self._massage_leg_level = min(10, self._massage_leg_level + 1)
        await self.write_command(codec.massage("legs", self._massage_leg_level))

    async def massage_foot_down(self) -> None:
        self._massage_leg_level = max(0, self._massage_leg_level - 1)
        await self.write_command(codec.massage("legs", self._massage_leg_level))
