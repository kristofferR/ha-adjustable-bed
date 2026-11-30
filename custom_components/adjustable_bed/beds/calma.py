"""Calma's periodic single-payload sender over the Okin UART route."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from math import floor
from typing import Any

from ..codec.okin_nframe import frame40
from ..execution import ExecutionCapabilities
from ..profiles import calma
from .base import BedController
from .entity_specs import ControllerMotorHoldSpec, MotorCommandCallable, MotorControlSpec
from .okin_uart import OkinUartController


def _press(control: str) -> MotorCommandCallable:
    async def press(controller: BedController) -> None:
        await controller.hold_control(control, calma.TAP_MS)

    return press


def _timed_move(motor: str) -> Callable[[BedController, bool, int], Coroutine[Any, Any, None]]:
    async def move(controller: BedController, up: bool, duration_ms: int) -> None:
        direction = "out" if up else "in"
        await controller.hold_control(f"{motor}_{direction}", duration_ms)

    return move


class CalmaController(OkinUartController):
    """Two motor branches on a single command lane with a session-local tick."""

    settle_writes = True
    write_timeout = 1.0
    require_movement_write = True
    release_unwritten_hold = True
    stop_frame = frame40(calma.STOP)
    gatt_error_key = "calma_gatt"
    _phase: float = 0

    async def async_discover_capabilities(self) -> None:
        await super().async_discover_capabilities()
        self._phase = asyncio.get_running_loop().time()

    def _tick_delay(self, now: float) -> float:
        interval = calma.TICK_MS / 1000
        tick = floor((now - self._phase) / interval + 1e-8) + 1
        return self._phase + tick * interval - now

    def _refresh_delay(self, now: float, earliest: float) -> float:
        # Busy ticks are dropped. The next eligible tick uses the same phase.
        return self._tick_delay(now)

    def _stop_delay(self, now: float) -> float:
        return self._tick_delay(now)

    @property
    def paired_abort_requires_registered_stop(self) -> bool:
        return True

    @property
    def execution(self) -> ExecutionCapabilities:
        return calma.EXECUTION

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(calma.MOVEMENT)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in calma.MOVEMENT:
            raise self.not_supported(control)
        await self._held(frame40(calma.MOVEMENT[control]), self.leased_hold_ms(duration_ms))

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                motor,
                motor,
                _press(f"{motor}_out"),
                _press(f"{motor}_in"),
                lambda controller: controller.stop_all(),
                scheduler_resource="*",
                timed_move_fn=_timed_move(motor),
                hold=ControllerMotorHoldSpec(f"{motor}_out", f"{motor}_in", stop_scope="side"),
            )
            for motor in ("motor_1", "motor_2")
        )

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def memory_slot_count(self) -> int:
        return 0

    async def move_head_up(self) -> None:
        raise self.not_supported("head movement")

    async def move_head_down(self) -> None:
        raise self.not_supported("head movement")

    async def move_back_up(self) -> None:
        raise self.not_supported("back movement")

    async def move_back_down(self) -> None:
        raise self.not_supported("back movement")

    async def move_legs_up(self) -> None:
        raise self.not_supported("legs movement")

    async def move_legs_down(self) -> None:
        raise self.not_supported("legs movement")

    async def move_feet_up(self) -> None:
        raise self.not_supported("feet movement")

    async def move_feet_down(self) -> None:
        raise self.not_supported("feet movement")

    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = OkinUartController.stop_all

    async def preset_flat(self) -> None:
        raise self.not_supported("flat")

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("memory recall")

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported("memory programming")
