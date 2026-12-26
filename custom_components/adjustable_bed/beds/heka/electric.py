"""HEKA absolute angle sequences and the two-zone massage timer."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Final

from ...card import CARD_MASSAGE
from ...codec import aidi
from ...command_scheduler import current_command_context
from ...controller_state import StateKey
from ...errors import invalid
from ...profiles import heka as app
from ...state_keys import MASSAGE_TIMER_MINUTES
from ..base import require_controller
from ..catalog_buttons import Kind, catalog_button
from ..entity_specs import (
    POSITION_UNIT_DEGREES,
    ControllerButtonSpec,
    ControllerNumberSpec,
    PositionNumberSpec,
    build_position_number_spec,
)
from .transport import Link, Receiver

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

_DEFAULT_LEVELS: Final = {"back": 1, "legs": 1, "frequency": 2}
_LEVELS: Final = {k: StateKey[int | None](f"heka_{k}") for k in _DEFAULT_LEVELS}


class Electric(Receiver):
    def __init__(self, coordinator: AdjustableBedCoordinator, model: str) -> None:
        super().__init__(coordinator)
        self.offsets = app.BASES[model]
        # The app saves the levels, so they outlive the connection.
        self.levels = {
            zone: default if (level := coordinator.controller_state.get(_LEVELS[zone])) is None else level
            for zone, default in _DEFAULT_LEVELS.items()
        }
        self.timer = -1
        self._program_massage = False
        self._expiry: asyncio.TimerHandle | None = None
        self._stopping = False
        self._settled: set[str] = set()

    @property
    def supports_direct_position_control(self) -> bool:
        return True

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        return tuple(
            build_position_number_spec(
                axis, max_value=app.AXES[axis][1], unit=POSITION_UNIT_DEGREES, step=5
            )
            for axis in self.offsets
        )

    @property
    def supports_stop_all(self) -> bool:
        return True

    @property
    def supports_preset_flat(self) -> bool:
        return True

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 1

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return tuple(
            spec
            for name in ("Sleep", *app.PROGRAMS)
            if (
                spec := catalog_button(
                    "heka_" + name.lower().replace(" ", "_").replace("-", "_"),
                    name,
                    lambda controller, label=name: require_controller(controller, Electric).program(
                        label
                    ),
                    kind=Kind.PRESET,
                )
            )
            is not None
        )

    async def startup(self, link: Link) -> None:
        await self.pause(link, 0.2)
        await self.send(link, aidi.query(), track=False)
        if self.supports_massage:
            self._publish_levels()

    def receive(self, link: Link, data: bytes) -> None:
        if self._stopping and aidi.massage_stopped(data):
            self._massage_ended()
        for axis, (degrees, stopped) in aidi.heka_positions(data, self.offsets).items():
            if stopped:
                self._settled.add(axis)
            else:
                self._settled.discard(axis)
            if self._notify_callback:
                self._notify_callback(axis, float(degrees))

    async def read_positions(self, motor_count: int = 2) -> None:
        await self.send(self.live(), aidi.query(), track=False)

    @property
    def _app_timer(self) -> int:
        """The timer as the app keeps it, which has none for a program's own massage."""
        return -1 if self._program_massage else self.timer

    async def _stop(
        self, link: Link, *, cleanup: bool, timer: int | None = None, track: bool = False
    ) -> None:
        start = asyncio.get_running_loop().time()
        await self.send(link, aidi.fixed("stop"), cleanup=cleanup, track=track)
        if self.supports_massage:
            await asyncio.sleep(max(0, start + 0.2 - asyncio.get_running_loop().time()))

            def stopped() -> None:
                if not self.owns(link):
                    return
                # A program clears the timer but keeps the chosen levels.
                # A new timed start only pauses massage between its writes.
                if timer == -1:
                    self._set_timer(-1)
                    self.forward_controller_state_update(MASSAGE_TIMER_MINUTES, 0)
                elif timer is None and self.timer >= 0:
                    self._massage_ended()

            await self.send(
                link,
                aidi.massage(
                    0, 0, self.levels["frequency"], self._app_timer if timer is None else timer
                ),
                cleanup=cleanup,
                track=track,
                on_write=stopped,
            )

    async def stop_all(self) -> None:
        ctx = current_command_context()
        if ctx and any(c.cleanup_stop_sent for c in ctx.preempted_contexts):
            return
        await self._stop(self.live(), cleanup=True, track=True)

    async def _move(
        self,
        link: Link,
        frames: list[tuple[int, bytes]],
        axis: str | None = None,
        *,
        stop_timer: int | None = None,
        program_frequency: int | None = None,
    ) -> None:
        start = asyncio.get_running_loop().time()
        submitted = False
        finished = False

        def moving() -> None:
            nonlocal submitted
            submitted = True

        async def release() -> None:
            if submitted and not finished and self.owns(link):
                await self._stop(link, cleanup=True)
                if ctx := current_command_context():
                    ctx.cleanup_stop_sent = True

        async with self.releasing(release):
            if axis is None or self._app_timer < 0:
                await self._stop(link, cleanup=False, timer=stop_timer)
            if program_frequency is not None:
                await self.pause(link, start + 0.4 - asyncio.get_running_loop().time())

                def started() -> None:
                    if self.owns(link):
                        self._stopping = False
                        self._set_timer(0, program=True)

                with self.sent_state(
                    MASSAGE_TIMER_MINUTES(app.TIMERS[0]), is_current=lambda: self.owns(link)
                ):
                    await self.send(
                        link,
                        aidi.massage(1, 1, program_frequency, 0),
                        on_submit=moving,
                        on_write=started,
                    )
            for at, frame in frames:
                await self.pause(link, start + at / 1000 - asyncio.get_running_loop().time())
                await self.send(link, frame, on_submit=moving)
            if axis is not None:
                self._settled.discard(axis)
                await self.pause(link, start + 0.5 - asyncio.get_running_loop().time())
                # The app polls until the selected motor's stop flag. Bound a silent link.
                for tick in range(90):
                    if axis in self._settled:
                        break
                    await self.send(link, aidi.query(), track=False)
                    if axis not in self._settled:
                        await self.pause(
                            link, start + 1.5 + tick - asyncio.get_running_loop().time()
                        )
                if axis not in self._settled:
                    raise invalid("heka_reply")
            finished = True

    async def set_motor_position(self, motor: str, position: int) -> None:
        if motor not in self.offsets or not 0 <= position <= app.AXES[motor][1]:
            raise invalid("heka_settings")
        angle = (position + 2) // 5 * 5
        angle = app.SHORT_OF_END.get((motor, angle), angle)
        with self.finish_on_stop():
            await self._move(
                self.live(), [(400, aidi.target(app.AXES[motor][0], app.SPEED, angle))], motor
            )

    async def program(self, name: str) -> None:
        link = self.live()
        if name in app.FIXED:
            key, at = app.FIXED[name]
            frames = [(at, aidi.fixed(key))]
        else:
            frames = [
                (at, aidi.target(axis, app.SPEED, angle)) for at, axis, angle in app.steps(name)
            ]
        await self._move(
            link,
            frames,
            stop_timer=None if name == "Flat" else -1,
            program_frequency=app.PROGRAM_FREQUENCY.get(name) if self.supports_massage else None,
        )

    async def preset_flat(self) -> None:
        await self.program("Flat")

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self.program("Memory")

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self.write_command(aidi.fixed("save_1"))

    @property
    def supports_massage(self) -> bool:
        return "lumbar" in self.offsets

    @property
    def supports_massage_off_control(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_timer(self) -> bool:
        return self.supports_massage

    @property
    def massage_timer_options(self) -> list[int]:
        return list(app.TIMERS) if self.supports_massage else []

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return True

    @property
    def massage_timer_is_assumed(self) -> bool:
        return True

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        if not self.supports_massage:
            return ()
        return tuple(
            ControllerNumberSpec(
                str(key),
                str(key),
                key,
                1 if zone == "frequency" else 0,
                4 if zone == "frequency" else 3,
                1,
                lambda ctrl, value, part=zone: require_controller(ctrl, Electric).set_level(
                    part, int(value)
                ),
                assumed_state=True,
                card=CARD_MASSAGE,
            )
            for zone, key in _LEVELS.items()
        )

    def _publish_levels(self) -> None:
        self.forward_controller_state_updates(*(_LEVELS[k](v) for k, v in self.levels.items()))

    def _set_timer(self, timer: int, *, program: bool = False) -> None:
        self._program_massage = program
        if self._expiry:
            self._expiry.cancel()
            self._expiry = None
        self.timer = timer
        if timer >= 0:
            self._expiry = asyncio.get_running_loop().call_later(
                app.TIMERS[timer] * 60, self._expired
            )

    def _massage_ended(self) -> None:
        """The app keeps the chosen levels for the next start."""
        self._stopping = False
        self._set_timer(-1)
        self.forward_controller_state_update(MASSAGE_TIMER_MINUTES, 0)

    def _expired(self) -> None:
        """Only a timer that the owner set and that runs out puts the levels back."""
        program = self._program_massage
        self._massage_ended()
        if program:
            return
        self.levels.update(_DEFAULT_LEVELS)
        self._publish_levels()

    def on_disconnect(self) -> None:
        super().on_disconnect()
        if self.timer >= 0:
            self._set_timer(-1)
            self.forward_controller_state_update(MASSAGE_TIMER_MINUTES, 0)
        self._stopping = False
        self._settled.clear()

    async def set_level(self, zone: str, value: int) -> None:
        if (
            not self.supports_massage
            or zone not in self.levels
            or value not in (range(1, 5) if zone == "frequency" else range(4))
        ):
            raise invalid("heka_settings")
        link = self.live()

        def sent() -> None:
            if not self.owns(link):
                return
            self.levels[zone] = value
            if self.timer == 0 and zone != "frequency":
                self._set_timer(0, program=self._program_massage)

        if self.timer >= 0 and value != 4:
            with self.sent_state(_LEVELS[zone](value), is_current=lambda: self.owns(link)):
                await self.send(link, aidi.massage_level(zone, value), on_write=sent)
        else:
            # Preferences are local until the timed packet. Level four has no instant key.
            self.levels[zone] = value
            self.forward_controller_state_update(_LEVELS[zone], value)

    async def massage_off(self) -> None:
        if not self.supports_massage:
            raise self.not_supported("Massage")
        self._stopping = True
        await self.write_command(aidi.massage(0, 0, 0, 0))

    async def set_massage_timer(self, minutes: int) -> None:
        if minutes == 0:
            await self.massage_off()
            return
        if minutes not in self.massage_timer_options:
            raise invalid("heka_settings")
        link = self.live()
        self._stopping = False
        start = asyncio.get_running_loop().time()
        timer = app.TIMERS.index(minutes)

        def started() -> None:
            # Stop can end this command right after the bed started its timer.
            if self.owns(link):
                self._set_timer(timer)

        await self._stop(link, cleanup=False, timer=timer)
        await self.pause(link, start + 0.4 - asyncio.get_running_loop().time())
        with self.sent_state(MASSAGE_TIMER_MINUTES(minutes), is_current=lambda: self.owns(link)):
            await self.send(
                link,
                aidi.massage(
                    self.levels["back"], self.levels["legs"], self.levels["frequency"], timer
                ),
                on_write=started,
            )
