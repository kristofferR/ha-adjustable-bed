"""Shared motor and preset surface for Luna's frame profiles."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Collection

from ...command_scheduler import (
    capture_caller_cancellation,
    current_command_context,
    note_frame_skipped,
)
from ...errors import invalid
from ..base import require_controller
from ..catalog_buttons import Kind, catalog_button
from ..entity_specs import ControllerButtonSpec, ControllerMotorHoldSpec, MotorControlSpec
from ..running_position import RunningPosition, _both
from .transport import Link, LunaController


class LunaFrameController(LunaController, RunningPosition):
    """Bind movement and cleanup to a single receiver throughout a gesture."""

    presets: Collection[str] = ()
    extra_presets: tuple[tuple[str, str], ...] = ()
    release_only_active_key = False
    tap_interrupts_position = False
    _pending_release: tuple[Link, bytes] | None = None

    def _motor_frames(self, control: str) -> tuple[bytes, bytes | None]:
        raise NotImplementedError

    async def _preset(self, name: str) -> None:
        raise self.not_supported("Preset")

    async def _memory(self, slot: int, *, save: bool) -> None:
        raise self.not_supported("Memory position")

    @property
    def auto_stops_on_idle(self) -> bool:
        return self._motor_frames("back_up")[1] is None

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(f"{axis}_{action}" for axis in self.profile.axes for action in ("up", "down"))

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        limit = self.execution.hold_ceiling_ms
        if limit is None or control not in self.held_control_options:
            raise self.not_supported("Motor movement")
        if type(duration_ms) is not int or not 1 <= duration_ms <= limit:
            raise invalid("luna_hold_duration", limit=limit)

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    def _always_release(self, elapsed_ms: float) -> bool:
        return True

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        duration_ms = self.leased_hold_ms(duration_ms)
        link = self._live()
        await self._finish_pending_release(link)
        command, _ = self._motor_frames(control)
        context = current_command_context()
        cancel = self._coordinator.cancel_command
        caller_cancelled = capture_caller_cancellation()
        loop = asyncio.get_running_loop()
        begin: float | None = None
        self._motion = True

        def dispatched() -> None:
            nonlocal begin
            if begin is None:
                begin = loop.time()
                if (stop := self._motor_frames(control)[1]) is not None:
                    self._pending_release = (link, stop)

        async def release() -> None:
            if begin is None or (stop := self._motor_frames(control)[1]) is None:
                return
            if cancel.is_set() or caller_cancelled() or self._always_release((loop.time() - begin) * 1000):
                await self._send_release(link, stop)
                if context is not None:
                    context.cleanup_stop_sent = True
            self._pending_release = None

        try:
            async with self.releasing(release):
                if cancel.is_set():
                    note_frame_skipped()
                    return
                await self._send(link, command, cancel, on_submit=dispatched)
                if begin is None:
                    return
                end = begin + duration_ms / 1000
                if self.profile.refresh_ms is None:
                    await self._wait(cancel, end - loop.time())
                    return
                interval = self.profile.refresh_ms / 1000
                next_start = begin + interval
                while not cancel.is_set() and next_start < end:
                    await self._wait(cancel, next_start - self.profile.queue_ms / 1000 - loop.time())
                    if cancel.is_set() or loop.time() + self.profile.queue_ms / 1000 >= end:
                        break
                    await self._send(link, self._motor_frames(control)[0], cancel)
                    next_start = loop.time() + interval
                await self._wait(cancel, end - loop.time())
        except asyncio.CancelledError:
            cancel.set()
            raise
        finally:
            self._motion = False

    async def _send_release(self, link: Link, stop: bytes) -> None:
        await self._send(link, stop, asyncio.Event(), track=False)

    async def _finish_pending_release(self, link: Link) -> None:
        if self._pending_release is not None and self._pending_release[0] is link:
            await self._send_release(link, self._pending_release[1])
            self._pending_release = None

    async def _send(
        self,
        link: Link,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        track: bool = True,
        delay_ms: int = 0,
        idle_only: bool = False,
        on_submit: Callable[[], None] | None = None,
        on_written: Callable[[], None] | None = None,
        on_frame_submitted: Callable[[], None] | None = None,
    ) -> None:
        """Send one frame, after a release the previous hold could not deliver."""
        if track and not self._motion:
            await self._finish_pending_release(link)

        def frame_written() -> None:
            self._frame_written(frame)
            if on_written is not None:
                on_written()

        fragmented = self.tap_interrupts_position and self.profile.chunked
        if fragmented:
            # A motor tap must be checked before its first chunk. A position
            # can only start when its last chunk reaches the bed.
            if frame in self.motor_frames:
                on_submit = _both(on_submit, self._frame_submitted, frame)
            else:
                on_frame_submitted = _both(on_frame_submitted, self._frame_submitted, frame)
        await super()._send(
            link, frame, cancel,
            track=track, delay_ms=delay_ms, idle_only=idle_only, on_submit=on_submit,
            on_written=frame_written if fragmented else on_written,
            on_frame_submitted=on_frame_submitted,
        )

    async def _interrupt_running_position(self) -> bool:
        if not self.tap_interrupts_position or not self._position_may_run:
            return False
        link = self._live()
        tap, stop = self._motor_frames("back_up")

        async def release() -> None:
            if stop is not None:
                # The queued gesture has already waited for its release.
                await self._send(link, stop, asyncio.Event(), delay_ms=-self.profile.queue_ms)

        refresh = self.profile.refresh_ms
        await self._press_then_stop(
            lambda: self._send(link, tap, asyncio.Event()),
            release if stop is not None else None,
            repeat=refresh is not None,
            interval_s=refresh / 1000 if refresh is not None else 0.2,
        )
        # The bed may have missed the key, so another Stop soon presses it again. For the
        # rest of a long program it would only raise the back a little each time.
        if (pressed := self._tap_written_at) is not None:
            self._coordinator.position_sides = {
                side: min(started, pressed) for side, started in self._coordinator.position_sides.items()
            }
        return True

    async def stop_all(self) -> None:
        if await self._interrupt_running_position():
            return
        context = current_command_context()
        if context and any(owner.cleanup_stop_sent for owner in context.preempted_contexts):
            return
        link = self._live()
        if self._pending_release is not None and self._pending_release[0] is link:
            await self._finish_pending_release(link)
            return
        if self.release_only_active_key:
            return
        stops = dict.fromkeys(
            stop for control in self.held_control_options if (stop := self._motor_frames(control)[1]) is not None
        )
        for stop in stops:
            await self._send(link, stop, asyncio.Event())

    def on_disconnect(self) -> None:
        self._pending_release = None
        super().on_disconnect()

    async def _tap(self, control: str) -> None:
        await self.hold_control(control, self.profile.refresh_ms or self._coordinator.motor_pulse_delay_ms)

    async def move_back_up(self) -> None:
        await self._tap("back_up")

    async def move_back_down(self) -> None:
        await self._tap("back_down")

    async def move_legs_up(self) -> None:
        await self._tap("legs_up")

    async def move_legs_down(self) -> None:
        await self._tap("legs_down")

    move_head_up = move_back_up
    move_head_down = move_back_down
    move_feet_up = move_legs_up
    move_feet_down = move_legs_down
    move_back_stop = move_head_stop = move_legs_stop = move_feet_stop = stop_all

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        def motor(axis: str) -> MotorControlSpec:
            up, down = f"{axis}_up", f"{axis}_down"
            return MotorControlSpec(
                axis, axis,
                lambda controller: require_controller(controller, LunaFrameController)._tap(up),
                lambda controller: require_controller(controller, LunaFrameController)._tap(down),
                lambda controller: controller.stop_all(),
                timed_move_fn=lambda controller, raising, ms: controller.hold_control(up if raising else down, ms),
                hold=ControllerMotorHoldSpec(up, down, press_hold_ms=None, stop_scope="side"),
            )
        return tuple(motor(axis) for axis in self.profile.axes)

    @property
    def supports_preset_flat(self) -> bool:
        return "flat" in self.presets

    @property
    def supports_preset_zero_g(self) -> bool:
        return "zero_g" in self.presets

    @property
    def supports_preset_reading(self) -> bool:
        return "reading" in self.presets

    @property
    def supports_preset_tv(self) -> bool:
        return "movie" in self.presets

    @property
    def supports_preset_anti_snore(self) -> bool:
        return "anti_snore" in self.presets

    async def preset_flat(self) -> None:
        await self._preset("flat")

    async def preset_zero_g(self) -> None:
        await self._preset("zero_g")

    async def preset_reading(self) -> None:
        await self._preset("reading")

    async def preset_tv(self) -> None:
        await self._preset("movie")

    async def preset_anti_snore(self) -> None:
        await self._preset("anti_snore")

    @property
    def supports_memory_presets(self) -> bool:
        return self.memory_slot_count > 0

    @property
    def supports_memory_programming(self) -> bool:
        return self.supports_memory_presets

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return self.supports_memory_programming

    def _validate_slot(self, slot: int) -> None:
        if type(slot) is not int or not 1 <= slot <= self.memory_slot_count:
            raise self.not_supported("Memory position")

    async def preset_memory(self, memory_num: int) -> None:
        self._validate_slot(memory_num)
        await self._memory(memory_num, save=False)

    async def program_memory(self, memory_num: int) -> None:
        self._validate_slot(memory_num)
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        self._validate_slot(memory_num)
        await self._memory(memory_num, save=True)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return tuple(
            spec
            for key, label in self.extra_presets
            if (spec := catalog_button(
                f"luna_{key}", label,
                lambda ctrl, name=key: require_controller(ctrl, LunaFrameController)._preset(name),
                kind=Kind.PRESET,
            )) is not None
        )
