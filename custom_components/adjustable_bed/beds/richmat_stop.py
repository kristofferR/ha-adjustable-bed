"""Stop on a Richmat box, which only lets a key go and leaves a position running."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Coroutine
from functools import partial, wraps
from typing import TYPE_CHECKING, Any, ClassVar, Final

from ..codec.richmat import COMPAT_STOP, STOP
from ..command_scheduler import current_command_context
from ..errors import BedNotConnectedError
from ..profiles.richmat_stop import ALL_OFF, PLAIN, StopKeys
from ..state_keys import MASSAGE_TIMER_MINUTES
from .base import BedController
from .cancellation import settled
from .running_position import RunningPosition, _send_both, only_releases

if TYPE_CHECKING:
    from bleak import BleakClient

# By the side byte of a frame.
_SIDES: Final = ("left", "right")
_BOTH_SIDES: Final = 2


class RichmatStop(RunningPosition):
    """Ends a running position with the key ``profiles/richmat_stop.py`` picks.

    A controller gives its remote's keys and a way to write one key. ``ends_position``
    on its Stop does the rest. ``tap_hold_s`` is the pause between the key and that
    Stop: 100 ms in the Flutter apps. The Java apps wait 150 ms, and most of their
    controllers already wait 50 ms of it before a release.
    """

    # How often the app repeats a held motor key.
    tap_repeat_s: ClassVar[float] = 0.1
    _ending_position = False
    # The key of the running Stop that needs a release, and whether it still waits for one.
    _stop_key: int | None = None
    _key_pressed = False

    @property
    def stop_keys(self) -> StopKeys | None:
        """This remote's keys on the box in use. None leaves Stop as it is."""
        return PLAIN

    @property
    def _stopped_side(self) -> int | None:
        """The side byte this Stop is for. None is both, or a bed without sides."""
        return _SIDES.index(self.command_side) if self.command_side in _SIDES else None

    @property
    def _running_sides(self) -> frozenset[int]:
        """The sides of a bed with two on one link whose position may still run."""
        now = asyncio.get_running_loop().time()
        return frozenset(
            side for side, started in self._coordinator.position_sides.items()
            if now - started < self.position_window_s
        )

    async def _write_stop_key(self, code: int) -> None:
        """Write one key on every side this Stop releases, without letting it go."""
        raise NotImplementedError

    async def _repeat_stop_key(self, code: int) -> None:
        """Write a key again that is still held."""
        await self._write_stop_key(code)

    def _submits(
        self, frame: bytes, on_submit: Callable[[], None] | None
    ) -> Callable[[], None]:
        """Note a frame that a controller hands to a transport of its own."""

        def submitted() -> None:
            self._frame_submitted(frame)
            if on_submit is not None:
                on_submit()

        return submitted

    def _frame_side(self, frame: bytes) -> int:
        """Which side of a bed with two on one link a frame is for. A bare byte names none."""
        one_sided = self._stopped_side is None and self.command_side is None
        if one_sided or len(frame) == 1:
            return _BOTH_SIDES
        return frame[2] if len(frame) == 5 and frame[1] == 1 else self._stopped_side or 0

    def _frame_submitted(self, frame: bytes) -> None:
        # Some apps press another key for it, such as the one for both heads.
        if self._stop_key is not None and _key(frame) not in (None, STOP):
            self._key_pressed = True
        keys = self.stop_keys
        if keys is not None and (_key(frame) in keys.positions or _is_motor_target(frame)):
            self._position_started(self._frame_side(frame))

    def _frame_written(self, frame: bytes) -> None:
        if _key(frame) == STOP:
            self._key_pressed = False
        if (keys := self.stop_keys) is not None and _key(frame) in keys.motors:
            self._position_ended(self._frame_side(frame))

    def _position_started(self, side: int = _BOTH_SIDES) -> None:
        super()._position_started()
        started = self._coordinator.position_started_at
        if not self._position_untouched and started is not None:
            self._coordinator.position_sides |= dict.fromkeys(_sides(side), started)

    def _position_ended(self, side: int = _BOTH_SIDES) -> None:
        """A motor key on one side leaves the other side's position running."""
        if self._position_untouched:
            return
        for ended in _sides(side):
            self._coordinator.position_sides.pop(ended, None)
        self._coordinator.position_started_at = max(
            self._coordinator.position_sides.values(), default=None
        )

    def _massage_ended(self) -> None:
        """``47`` ends the massage as well, so the last timer sent no longer runs."""
        if self._coordinator.controller_state.get(MASSAGE_TIMER_MINUTES):
            minutes = 0 if self.massage_timer_can_turn_off else None
            self.forward_controller_state_updates(MASSAGE_TIMER_MINUTES(minutes))

    def _same_link(self, client: BleakClient | None) -> bool:
        return client is not None and self.client is client and client.is_connected

    async def _stop_one_side(self, side: int, release: Callable[[], Awaitable[object]]) -> None:
        with self.side_scope(_SIDES[side]):
            await self._end_position(release)

    async def _end_position(self, release: Callable[[], Awaitable[object]]) -> None:
        # A Stop can call the one it extends. Only the outer one presses a key.
        nested = self._ending_position or only_releases()
        keys = None if nested else self.stop_keys
        if keys is None or not keys.all_off and keys.tap is None:
            await release()
            return
        chosen, running = self._stopped_side, self._running_sides
        if self.command_side is None and chosen in (0, 1) and running - {chosen}:
            # The bed's own Stop, and the side that is not chosen may run as well.
            await _send_both(
                partial(self._stop_one_side, 1 - chosen, release),
                partial(self._stop_one_side, chosen, release),
            )
            return
        if chosen in (0, 1) and chosen not in running and not keys.all_off:
            await release()
            return
        key = ALL_OFF if keys.all_off else keys.tap
        assert key is not None
        both = self.command_side == "both" or chosen == _BOTH_SIDES

        async def press() -> None:
            # A release the interrupted movement already sent does not cover this key.
            if (context := current_command_context()) is not None:
                for owner in context.preempted_contexts:
                    owner.cleanup_stop_sent = False
            self._stop_key = None if key == COMPAT_STOP else key  # Which lets every key go itself.
            await self._write_stop_key(key)

        async def release_key() -> None:
            await release()
            if self._key_pressed:  # Some apps send nothing for their own Stop.
                await self._write_stop_key(STOP)

        async def let_go() -> None:
            client = self.client
            try:
                await release_key()
            except BedNotConnectedError:
                raise
            except Exception:
                # No key may stay down on a link that is still up.
                if self._stop_key is None or not self._same_link(client):
                    raise
                await release_key()

        async def all_off() -> None:
            await press()
            await asyncio.sleep(self.tap_hold_s)

        async def tap() -> None:
            # Nothing confirms a motor key, and the box can miss a single one.
            repeat_at = asyncio.get_running_loop().time() + self.tap_repeat_s

            async def again() -> None:
                if self._stop_key is not None:
                    await asyncio.sleep(repeat_at - asyncio.get_running_loop().time())
                    await self._repeat_stop_key(key)

            # A Stop for both sides presses the key only where a position may run.
            with self.side_scope(_SIDES[min(running)] if both and len(running) == 1 else None):
                await _send_both(press, again)

        self._ending_position = True
        try:
            if keys.all_off:
                await settled(_send_both(all_off, let_go))
                self._massage_ended()
            else:
                await self._press_then_stop(tap, let_go)
        finally:
            self._ending_position = False
            self._stop_key, self._key_pressed = None, False


def ends_position[C: RichmatStop](
    stop: Callable[[C], Awaitable[None]],
) -> Callable[[C], Coroutine[Any, Any, None]]:
    """Let a controller's Stop end a running position before it lets the key go."""

    @wraps(stop)
    async def stop_all(self: C) -> None:
        await self._end_position(lambda: stop(self))

    return stop_all


async def release_held_key(_controller: BedController) -> None:
    """The card's Release ends the held gesture, which sends its own release."""


def _sides(side: int) -> tuple[int, ...]:
    return (side,) if side in (0, 1) else (0, 1)


def _is_motor_target(frame: bytes) -> bool:
    """Whether the frame sends one motor to an angle, which the bed reaches by itself."""
    return len(frame) == 5 and frame[1] == 0x88 and frame[2] >> 4 == 3


def _key(frame: bytes) -> int | None:
    """The key code of an ordinary command frame, framed or as one bare byte."""
    if len(frame) == 1:
        return frame[0]
    return frame[3] if len(frame) == 5 and frame[1] == 1 else None
