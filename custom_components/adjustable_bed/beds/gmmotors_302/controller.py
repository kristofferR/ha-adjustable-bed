"""GM Bed Control 3.0.2 remote gestures and local selection state."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from functools import partial
from itertools import chain
from typing import TYPE_CHECKING, cast

from ...codec import richmat as codec
from ...command_scheduler import current_command_context, note_frame_skipped
from ...errors import invalid
from ...execution import NO_EXECUTION_CAPABILITIES, ExecutionCapabilities
from ...profiles import gmmotors_302 as app
from ...profiles.gmcontrol import one_byte_stop_keys
from ...profiles.richmat_stop import OWN_ONE_BYTE_CODES, StopKeys, stop_keys
from ..base import BedController
from ..catalog_buttons import catalog_button, unique_buttons
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    MotorControlSpec,
)
from ..richmat_stop import ends_position
from .receiver import Link, Receiver, wait_for_cancel
from .timeline import Timeline

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext


async def _press(controller: BedController, number: int) -> None:
    await cast("GmBedController", controller).press(number)


async def _select(controller: BedController, bank: int) -> None:
    cast("GmBedController", controller).select(bank)


class GmBedController(Receiver):
    def __init__(self, coordinator: AdjustableBedCoordinator, layout: str) -> None:
        super().__init__(coordinator)
        self.layout = layout
        self.keys = dict(enumerate(app.LAYOUTS[layout], 1))
        self._memories = tuple(key for key in self.keys.values() if key.mode == "memory")
        self._bank = 0
        self._alternate_light = False
        self._armed_until = 0.0
        self._timeline = Timeline()

    @property
    def persisted_app_state(self) -> Mapping[str, object]:
        return {
            "bank": self._bank,
            "alternate_light": self._alternate_light,
            **(self._timeline.snapshot() if self.layout == "TE00" else {}),
        }

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        bank = state.get("bank")
        if type(bank) is int and 0 <= bank <= {"GVRM": 1, "U3RM": 2}.get(self.layout, 0):
            self._bank = bank
        self._alternate_light = state.get("alternate_light") is True
        if self.layout == "TE00":
            self._timeline.restore(state)

    def select(self, bank: int) -> None:
        if self.layout == "GVRM" and bank in (0, 1):
            self._bank = bank
            self._coordinator.save_app_state(self)
        elif self.layout == "T1RM" and self.raw and bank == 2:
            now = asyncio.get_running_loop().time()
            self._armed_until = 0 if self._armed_until > now else now + 4
        else:
            raise invalid("gmmotors_302_key")

    def _token(self, key: app.Key) -> str:
        if len(key.tokens) == 1:
            return key.tokens[0]
        if key.mode == "choice":
            armed = self._armed_until > asyncio.get_running_loop().time()
            self._armed_until = 0
            return key.tokens[int(armed)]
        if key.mode == "tap":
            token = key.tokens[int(self._alternate_light)]
            self._alternate_light = not self._alternate_light
            self._coordinator.save_app_state(self)
            return token
        return key.tokens[self._bank]

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION if self.held_control_options else NO_EXECUTION_CAPABILITIES

    def _available(self, key: app.Key) -> bool:
        return not key.raw_only or self.raw is True

    @property
    def held_control_options_require_live(self) -> bool:
        return self.raw is None and any(key.repeats and key.raw_only for key in self.keys.values())

    def controller_button_available(self, key: str) -> bool:
        if key == "gm_arm":
            return self.raw is True
        if key.startswith("gm_key_"):
            number = int(key.removeprefix("gm_key_"))
            return number in self.keys and self._available(self.keys[number])
        return True

    def validate_key(self, number: int) -> None:
        if number not in self.keys or (
            self.raw is not None and not self._available(self.keys[number])
        ):
            raise invalid("gmmotors_302_key")

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(
            f"key_{i}" for i, key in self.keys.items() if key.repeats and self._available(key)
        )

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options or not 100 <= duration_ms <= 60000:
            raise invalid("gmmotors_302_key")
        await self.press(int(control[4:]), self.leased_hold_ms(duration_ms))

    async def _poll(
        self, link: Link, frame: bytes, cancel: asyncio.Event, deadline: float | None
    ) -> None:
        await self.send(link, frame, cancel, deadline=deadline)
        delay = app.POLL_MS / 1000
        if deadline is not None:
            delay = min(delay, deadline - asyncio.get_running_loop().time())
        if delay > 0:
            await wait_for_cancel(cancel, delay)

    async def _release(self, link: Link) -> None:
        await self.send(
            link, app.frame(app.release(self.layout), raw=link.raw), asyncio.Event(), track=False
        )
        if context := current_command_context():
            context.cleanup_stop_sent = True
            context.cleanup_stop_session = (self._coordinator.connection_generation, link.client)

    @property
    def stop_keys(self) -> StopKeys | None:
        if self.raw and self.layout in OWN_ONE_BYTE_CODES:
            return one_byte_stop_keys(self.layout)
        tokens = (
            (key.recall,) if key.mode == "memory" else key.tokens for key in self.keys.values()
        )
        frames = (
            app.frame(token, raw=self.raw is True)
            for token in (chain(*tokens) if self.keys else app.PLAYBACK.values())
        )
        codes = (frame[0] if self.raw else frame[3] for frame in frames if frame)
        return stop_keys(codes, sends_all_off=False, remote=self.layout)

    async def _write_stop_key(self, code: int) -> None:
        link = self.live()
        if any(key.mode == "prefix" for key in self.keys.values()):
            await self.send(link, app.frame("m", raw=True), asyncio.Event(), track=False)
        frame = codec.encode("nordic", code) if link.raw else codec.command(code, 0)
        await self.send(link, frame, asyncio.Event())

    @ends_position
    async def stop_all(self) -> None:
        link = self.live()
        self._armed_until = 0
        if self.layout == "TE00" and not self._timeline.recording:
            self._timeline.edit("stop", 0, 0)
            self._coordinator.save_app_state(self)
        context = current_command_context()
        if context is not None and any(
            prior.cleanup_stop_matches(self._coordinator.connection_generation, link.client)
            for prior in context.preempted_contexts
        ):
            return
        await self.send(link, app.frame(app.release(self.layout), raw=link.raw), asyncio.Event())

    async def press(self, number: int, duration_ms: int | None = None) -> None:
        self.validate_key(number)
        key = self.keys[number]
        if key.mode == "memory":
            await self._memory(key, 0)
            return
        link = self.live()
        cancel = self._coordinator.cancel_command
        if cancel.is_set():
            note_frame_skipped()
            return
        frame = app.frame(self._token(key), raw=link.raw)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + duration_ms / 1000 if duration_ms is not None else None

        async def end() -> None:
            if key.mode != "double" or link.raw:
                await self._release(link)

        async with self.releasing(end):
            if key.mode == "prefix":
                await self.send(link, app.frame("m", raw=True), cancel, deadline=deadline)
            if deadline is None:
                for _ in range(self._coordinator.motor_pulse_count if key.repeats else 1):
                    if cancel.is_set():
                        break
                    await self._poll(link, frame, cancel, None)
            else:
                while not cancel.is_set() and loop.time() < deadline:
                    await self._poll(link, frame, cancel, deadline)
            if key.mode == "double":
                # UKRM samples F once on down and again on mode-4 up.
                await self.send(link, frame, cancel)

    async def _memory(self, key: app.Key, polls: int) -> None:
        link = self.live()
        cancel = self._coordinator.cancel_command
        if cancel.is_set():
            note_frame_skipped()
            return
        if key.select is not None:
            self._bank = key.select
            self._coordinator.save_app_state(self)

        async def end() -> None:
            if link.raw:
                await self._release(link)

        async with self.releasing(end):
            store = polls >= app.STORE_POLL
            await wait_for_cancel(cancel, min(polls, app.STORE_POLL - 1) * app.POLL_MS / 1000)
            if cancel.is_set() or polls == app.STORE_POLL - 1:
                # Release after increment 31 suppresses recall before store was sampled.
                note_frame_skipped()
                return
            token = key.tokens[0] if store else key.recall
            await self.send(link, app.frame(token, raw=link.raw), cancel)
            if store and link.raw:
                await wait_for_cancel(cancel, app.POLL_MS / 1000)

    @property
    def memory_slot_count(self) -> int:
        return len(self._memories)

    @property
    def supports_memory_presets(self) -> bool:
        return bool(self._memories)

    @property
    def supports_memory_programming(self) -> bool:
        return bool(self._memories)

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def supports_held_memory_recall(self) -> bool:
        return bool(self._memories)

    def is_memory_slot_programmable(self, memory_num: int) -> bool:
        return self.is_memory_slot_recallable(memory_num)

    async def preset_memory(self, memory_num: int) -> None:
        await self.recall_memory(memory_num, hold_ms=0)

    async def recall_memory(self, slot: int, *, hold_ms: int) -> None:
        if not self._memories:
            raise NotImplementedError
        self.validate_memory_recall(slot)
        polls = (hold_ms + app.POLL_MS - 1) // app.POLL_MS
        if hold_ms < 0 or polls >= app.STORE_POLL:
            raise invalid("gmmotors_302_key")
        await self._memory(self._memories[slot - 1], polls)

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        if not self._memories:
            raise NotImplementedError
        self.validate_memory_recall(memory_num)
        await self._memory(self._memories[memory_num - 1], app.STORE_POLL)

    @property
    def replaced_standard_button_keys(self) -> frozenset[str]:
        return frozenset(
            name
            for slot in range(1, self.memory_slot_count + 1)
            for name in (f"preset_memory_{slot}", f"program_memory_{slot}")
        )

    @property
    def _directions(self) -> dict[str, int]:
        return {
            key.label: i
            for i, key in self.keys.items()
            if key.repeats and self._available(key) and key.label
        }

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        directions = self._directions
        result = []
        for part, axis in (
            ("Head", "head"),
            ("Foot", "feet"),
            ("Selected motor", "selected_motor"),
        ):
            up, down = directions.get(f"{part} up"), directions.get(f"{part} down")
            if up and down:
                result.append(
                    MotorControlSpec(
                        axis,
                        axis,
                        partial(_press, number=up),
                        partial(_press, number=down),
                        lambda c: c.stop_all(),
                        scheduler_resource="*",
                        hold=ControllerMotorHoldSpec(
                            f"key_{up}", f"key_{down}", stop_scope="side", press_is_native=True
                        ),
                    )
                )
        return tuple(result)

    @property
    def supports_motor_control(self) -> bool:
        return bool(self.motor_control_specs)

    async def _move(self, name: str) -> None:
        if number := self._directions.get(name):
            await self.press(number)
        else:
            raise NotImplementedError

    async def move_head_up(self) -> None:
        await self._move("Head up")

    async def move_head_down(self) -> None:
        await self._move("Head down")

    async def move_feet_up(self) -> None:
        await self._move("Foot up")

    async def move_feet_down(self) -> None:
        await self._move("Foot down")

    move_back_up = move_head_up
    move_back_down = move_head_down
    move_legs_up = move_feet_up
    move_legs_down = move_feet_down
    move_head_stop = move_back_stop = move_feet_stop = move_legs_stop = stop_all

    @property
    def supports_preset_flat(self) -> bool:
        return False  # Its layout button owns the exact gesture.

    async def preset_flat(self) -> None:
        for i, key in self.keys.items():
            if key.label == "Flat":
                await self.press(i)
                return
        raise NotImplementedError

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        covered = {
            name
            for spec in self.motor_control_specs
            if spec.hold
            for name in (spec.hold.up_control, spec.hold.down_control)
        }
        specs: list[ControllerButtonSpec | None] = []
        if self.layout == "GVRM":
            for bank, name in enumerate(("Select head", "Select legs")):
                specs.append(catalog_button(f"gm_select_{bank}", name, partial(_select, bank=bank)))
        if self.layout == "T1RM" and self.raw:
            specs.append(catalog_button("gm_arm", "Set next choice", partial(_select, bank=2)))
        for slot, key in enumerate(self._memories, 1):
            name = key.label or f"Memory {slot}"
            specs.append(
                catalog_button(
                    f"gm_recall_{slot}",
                    name,
                    lambda c, n=slot: c.preset_memory(n),
                    invalidates_position=True,
                )
            )
            specs.append(
                catalog_button(
                    f"gm_save_{slot}",
                    f"Save {name}",
                    lambda c, n=slot: c.program_memory(n),
                    confirmed_press_fn=lambda c, n=slot: c.program_memory_confirmed(n),
                    requires_confirmation=True,
                    enforce_confirmation=True,
                )
            )
        for i, key in self.keys.items():
            control = f"key_{i}"
            if key.mode == "memory" or control in covered or not self._available(key):
                continue
            if name := key.label:
                specs.append(
                    catalog_button(
                        f"gm_{control}",
                        name,
                        partial(_press, number=i),
                        hold=ControllerHoldSpec(control) if key.repeats else None,
                        invalidates_position=True,
                        scheduler_resource="*",
                    )
                )
        return unique_buttons(specs)

    def validate_recording(self, operation: str, duration: int) -> None:
        if self.layout != "TE00" or operation == "play" and not 1 <= duration <= 30:
            raise invalid("gmmotors_302_key")
        self._timeline.validate(operation)

    async def recording(self, operation: str, duration: int = 0, gap: int = 0) -> None:
        self.validate_recording(operation, duration)
        link = self.live()
        cancel = self._coordinator.cancel_command
        if cancel.is_set():
            note_frame_skipped()
            return
        if operation == "play":
            # Only an explicit bounded request runs the looping worker. On pause
            # the cursor survives, but no command runs in the background.
            loop = asyncio.get_running_loop()
            start = loop.time()
            end = start + duration
            due = start + self._timeline.until_tick

            async def pause() -> None:
                nonlocal due
                context = current_command_context()
                cancelled = context.cancellation_started_at if context else None
                paused = min(end, cancelled if cancelled is not None else loop.time())
                # A slow write may span ticks. Freeze the cursor when playback stopped.
                while due < paused - 1e-9:
                    due += self._timeline.tick()
                self._timeline.until_tick = round(max(0.0, due - paused), 9)
                self._coordinator.save_app_state(self)
                await self._release(link)

            async with self.releasing(pause):
                while not cancel.is_set() and (now := loop.time()) + 1e-9 < end:
                    while due <= now + 1e-9:
                        due += self._timeline.tick()
                    await self._poll(
                        link, app.frame(self._timeline.token, raw=link.raw), cancel, end
                    )
            return
        if operation == "pause":
            # Preemption already released the running worker and saved its cursor.
            return
        if operation in ("record", "stop", "clear"):
            await self.send(link, app.frame("n", raw=link.raw), cancel)
        self._timeline.edit(operation, duration, gap)
        self._coordinator.save_app_state(self)


async def build_controller(ctx: BuildContext) -> BedController:
    if ctx.variant not in app.LAYOUTS or (
        ctx.client is not None and not app.matches_layout(ctx.live_device_name, ctx.variant)
    ):
        raise invalid("gmmotors_302_layout")
    return GmBedController(ctx.coordinator, ctx.variant)
