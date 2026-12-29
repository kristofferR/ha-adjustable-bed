"""Sleep Assist Pro's session-local FF02 readings and display cadence."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from ...card import CARD_UTILITY
from ...codec.sleep_assist_pro import RealtimeReading, RealtimeStream
from ...controller_state import StateKey, StateUpdate
from ..entity_specs import (
    ControllerStateSensorSpec,
    SleepSide,
    sleep_rate_sensor_spec,
    sleep_rate_value,
)

STALE_SECONDS: Final = 10


@dataclass(frozen=True, slots=True)
class _ReadingKeys:
    heart: StateKey[int | None]
    breath: StateKey[int | None]
    movement: StateKey[int | None]


_KEYS: Final[dict[SleepSide, _ReadingKeys]] = {
    side: _ReadingKeys(
        StateKey(f"sleep_assist_pro_{prefix}heart_rate"),
        StateKey(f"sleep_assist_pro_{prefix}breathing_rate"),
        StateKey(f"sleep_assist_pro_{prefix}body_movement_count"),
    )
    for side, prefix in ((None, ""), ("left", "left_"), ("right", "right_"))
}


@dataclass(slots=True)
class _Side:
    movement: int = 0
    pending: tuple[RealtimeReading, int] | None = None
    tick: asyncio.TimerHandle | None = None
    stale: asyncio.TimerHandle | None = None


class Realtime:
    def __init__(
        self,
        *,
        split: bool,
        publish: Callable[[StateUpdate, StateUpdate, StateUpdate], None],
    ) -> None:
        self._split = split
        self._publish = publish
        self._stream = RealtimeStream()
        self._fragment_expiry: asyncio.TimerHandle | None = None
        self._sides: dict[SleepSide, _Side] = (
            {"left": _Side(), "right": _Side()} if split else {None: _Side()}
        )

    @property
    def sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return tuple(
            spec
            for side in self._sides
            for keys in (_KEYS[side],)
            for spec in (
                sleep_rate_sensor_spec("heart_rate", keys.heart, keys.heart, side, has_unit=False),
                sleep_rate_sensor_spec("breathing_rate", keys.breath, keys.breath, side, has_unit=False),
                ControllerStateSensorSpec(
                    keys.movement,
                    "body_movement_count" if side is None else f"body_movement_count_{side}",
                    keys.movement,
                    "mdi:run",
                    entity_registry_enabled_default=True,
                    card=CARD_UTILITY,
                    entity_category=None,
                ),
            )
        )

    def receive(self, data: bytes) -> None:
        loop = asyncio.get_running_loop()
        readings = self._stream.feed(data, split=self._split, now=loop.time())
        deadline = self._stream.pending_until
        if self._fragment_expiry is not None and self._fragment_expiry.when() != deadline:
            self._fragment_expiry.cancel()
            self._fragment_expiry = None
        if deadline is not None and self._fragment_expiry is None:
            self._fragment_expiry = loop.call_at(deadline, self._expire_fragment)
        for reading in readings:
            state = self._sides[reading.side]
            # A faster stream replaces the sample, never the next display deadline.
            state.pending = (reading, 0) if reading.status else None
            if state.pending is not None and state.tick is None:
                state.tick = loop.call_later(1, self._tick, reading.side)
            elif state.pending is None and state.tick is not None:
                state.tick.cancel()
                state.tick = None

    def _expire_fragment(self) -> None:
        self._fragment_expiry = None
        self._stream.clear()

    def _tick(self, side: SleepSide) -> None:
        keys, state = _KEYS[side], self._sides[side]
        state.tick = None
        if state.pending is None:
            return
        reading, index = state.pending
        state.pending = None
        status = reading.status[index]
        loop = asyncio.get_running_loop()
        if state.stale is not None:
            state.stale.cancel()
        state.stale = loop.call_later(STALE_SECONDS, self._clear, reading.side)
        if index + 1 < len(reading.status):
            state.pending = (reading, index + 1)
            state.tick = loop.call_later(1, self._tick, side)
        if status == 1:
            self._publish(keys.heart(None), keys.breath(None), keys.movement(None))
            return
        state.movement += status == 2
        self._publish(
            keys.heart(sleep_rate_value(reading.heart)),
            keys.breath(sleep_rate_value(reading.breath)),
            keys.movement(state.movement),
        )

    def _clear(self, side: SleepSide) -> None:
        self._sides[side].stale = None
        keys = _KEYS[side]
        self._publish(keys.heart(None), keys.breath(None), keys.movement(None))

    def disconnect(self) -> None:
        if self._fragment_expiry is not None:
            self._fragment_expiry.cancel()
        self._expire_fragment()
        for side, state in self._sides.items():
            if state.tick is not None:
                state.tick.cancel()
                state.tick = None
            if state.stale is not None:
                state.stale.cancel()
            state.pending = None
            state.movement = 0
            self._clear(side)
