"""Reads the latest stored sleep report of each sleeper and publishes the night."""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, Final

from homeassistant.util import dt as dt_util

from ...app_session import app_session
from ...codec import zleep as codec
from ...codec import zleep_sleep as wire
from ...codec.zleep_sleep import Ask, Reply, Request
from ...command_scheduler import current_command_context
from ...controller_state import StateUpdate
from . import state

if TYPE_CHECKING:
    from .controller import ZleepController
    from .link import Link

# A night ends once a day, so an open link looks for a new one this often.
CHECK_EVERY_S: Final = 3600.0
# How long a read that was asked for may take. One in the background has until
# the next live reading.
ASKED_BUDGET_S: Final = 180.0
_TRIES: Final = 3
_KEPT: Final = frozenset(
    source for figure in state.NIGHT for source in (figure.source, *figure.beside.values())
)


@dataclass(slots=True)
class Download:
    """One report on its way, kept over a lost link."""

    number: int
    size: int
    text: str = field(default="", repr=False)
    done: bool = False


@dataclass(slots=True)
class Memory:
    """What is known about one sleeper's reports, whichever controller read it."""

    # The report's figures, without its curves.
    night: Mapping[str, Any] | None = field(default=None, repr=False)
    # When a check last finished, and when the unfinished one began.
    checked: float | None = None
    begun: float = 0.0
    count: int = 0
    downloads: dict[int, Download] = field(default_factory=dict)
    # Requests left unanswered, by report number; 0 is the count.
    silences: Counter[int] = field(default_factory=Counter)

    def start_over(self, count: int = 0) -> None:
        self.count = count
        self.downloads.clear()
        self.silences.clear()

    def given_up(self, number: int) -> bool:
        return self.silences[number] >= _TRIES


class _GiveWay(Exception):
    """A command or Stop waits for the link, or this read's time is up."""


class NightReader:
    """Asks for reports between a product's other messages, and gives way to any."""

    def __init__(self, bed: ZleepController) -> None:
        self._bed = bed
        self._target = bed.profile.reports
        coordinator = bed._coordinator
        # A controller lives for one link; what it read has to outlive it.
        self._sleepers: dict[state.Sleeper, Memory] = app_session(
            coordinator.hass, coordinator.address, ("zleep_nights", bed.profile.key),
            lambda: {side: Memory() for side in bed.profile.sleep}, exclusive=False,
        )
        # Reports whose size this link confirmed.
        self._sized: set[tuple[int, int]] = set()
        self._asked: Request | None = None
        self._reply: Reply | None = None
        # Whether the read that runs left a request without an answer.
        self._silent = False

    def receive(self, value: object) -> None:
        """Take the reply that is waited for; any other is late or not ours."""
        if self._asked is None or not isinstance(value, str):
            return
        reply = wire.parse_reply(value)
        if reply is not None and self._asked.answered_by(reply):
            self._reply = reply

    def show(self) -> None:
        """Publish the nights an earlier link read."""
        for side, memory in self._sleepers.items():
            if memory.night is not None:
                self._publish(side, memory.night)

    async def read(self, link: Link, end: float | None = None) -> bool:
        """Look for a new night until ``end``, or at once when it was asked for.

        Unfinished work continues with the next call, on this link or another.
        False when the device left a request without an answer.
        """
        loop = asyncio.get_running_loop()
        asked = end is None
        if end is None:
            end = loop.time() + ASKED_BUDGET_S
        self._silent = False
        # One who stayed silent goes last, so that a pass gets to the others.
        sleepers = sorted(
            enumerate(self._sleepers.items()), key=lambda item: item[1][1].silences.total()
        )
        for bed, (side, memory) in sleepers:
            now = loop.time()
            if not asked and memory.checked is not None and now - memory.checked < CHECK_EVERY_S:
                continue
            if now - memory.begun >= CHECK_EVERY_S:
                # Too old to go on with: the device may have stored another night.
                memory.start_over()
                memory.begun = now
            try:
                finished = await self._check(link, bed, side, memory, end)
            except _GiveWay:
                break
            if finished:
                memory.start_over()
                memory.begun = -CHECK_EVERY_S
                memory.checked = loop.time()
        return not self._silent

    async def _check(
        self, link: Link, bed: int, side: state.Sleeper, memory: Memory, end: float
    ) -> bool:
        """Show one sleeper's latest report unless it is the one already held.

        True once nothing is left to ask. A silent end gets its tries over the next
        passes, and corrects the night shown meanwhile if its own began later.
        """
        reply = await self._ask(link, Request(Ask.COUNT, bed), memory, end)
        if reply is None:
            return memory.given_up(0)
        count = reply.amount or 0
        if count != memory.count:
            memory.start_over(count)
        if count < 1:
            return True
        # No app shows which end is the newest, so the start of both decides.
        ends = dict.fromkeys((count, 1))
        silent = {number for number in ends if memory.given_up(number)}
        found = []
        for number in ends:
            if number in silent:
                continue
            if not await self._load(link, bed, number, memory, end, whole=False):
                silent.add(number)
            elif (load := memory.downloads.get(number)) is not None:
                found.append((wire.in_bed_time(load.text) or 0, load))
        held = None if memory.night is None else wire.number(memory.night["inbedTime"])
        latest = dt_util.utcnow().timestamp() + 86400
        for begun, load in sorted(found, key=lambda item: item[0], reverse=True):
            if held is not None and begun <= held:
                # Known already, or older than it because the newest cannot be read.
                break
            if begun > latest:
                # A night from the future would hide every real one after it.
                continue
            if not await self._load(link, bed, load.number, memory, end, whole=True):
                silent.add(load.number)
                continue
            night = wire.parse_report(
                load.text, bed, load.size, strict=self._bed.app.report_strict
            )
            if night is not None:
                memory.night = {name: night[name] for name in _KEPT if name in night}
                self._publish(side, memory.night)
                break
        return all(memory.given_up(number) for number in silent)

    async def _load(
        self, link: Link, bed: int, number: int, memory: Memory, end: float, *, whole: bool
    ) -> bool:
        """Get a report's start, or all of it; False without an answer.

        A report of no use leaves no download.
        """
        load = memory.downloads.get(number)
        if load is None or (bed, number) not in self._sized:
            reply = await self._ask(link, Request(Ask.SIZE, bed, number), memory, end)
            if reply is None:
                return False
            size = reply.amount or 0
            if not self._bed.app.report_min <= size <= wire.MAX_SIZE:
                memory.downloads.pop(number, None)
                return True
            if load is None or load.size != size:
                load = memory.downloads[number] = Download(number, size)
            self._sized.add((bed, number))
        while not load.done and (whole or wire.in_bed_time(load.text) is None):
            offset = len(load.text)
            size = load.size if offset == 0 and self._bed.app.report_repeats_size else None
            reply = await self._ask(
                link, Request(Ask.DATA, bed, number, offset, size), memory, end
            )
            if reply is None:
                return False
            load.done = not reply.part
            load.text += reply.part
            if len(load.text) > wire.MAX_SIZE:
                memory.downloads.pop(number)
                return True
        return True

    async def _ask(
        self, link: Link, request: Request, memory: Memory, end: float
    ) -> Reply | None:
        """Send one request and wait for its reply; None without one."""
        assert self._target is not None
        if self._gives_way() or asyncio.get_running_loop().time() >= end:
            raise _GiveWay
        self._asked, self._reply = request, None
        try:
            answered = await self._bed.exchange(
                link, codec.control(self._target, request.encode()),
                lambda: self._reply is not None or self._gives_way(),
            )
            reply = self._reply
        finally:
            self._asked = self._reply = None
        if reply is None:
            if answered:
                raise _GiveWay
            memory.silences[request.number or 0] += 1
            self._silent = True
        elif request.ask is not Ask.SIZE:
            # A size may come every time without a single part after it.
            del memory.silences[request.number or 0]
        return reply

    def _gives_way(self) -> bool:
        """Whether a command or Stop waits for the link."""
        scheduler = self._bed._coordinator.command_scheduler
        return bool(
            scheduler.has_pending
            or scheduler.has_pending_stop
            or (scheduler.active and current_command_context() is None)
            or self._bed._cancel_event.is_set()
        )

    def _publish(self, side: state.Sleeper, night: Mapping[str, Any]) -> None:
        updates: list[StateUpdate] = []
        for figure in state.NIGHT:
            value = _figure(figure, night)
            updates.append(state.night_key(side, figure)(value))
            updates += [
                state.night_key(side, figure, name)(_beside(source, night.get(source)))
                for name, source in figure.beside.items()
            ]
        self._bed.forward_controller_state_updates(*updates)


def _figure(figure: state.Figure, night: Mapping[str, Any]) -> datetime | int | None:
    value = wire.number(night.get(figure.source))
    if value is None or value < 0:
        return None
    if figure.source.endswith("Time"):
        # Unix seconds. Zero means it did not happen, such as never falling asleep.
        return _time(value) if value else None
    if figure.source.endswith(("Duration", "Latency")):
        return round(value / 60)
    return _measured(figure.source, value)


def _measured(source: str, value: int) -> int | None:
    """A rate of zero was not measured."""
    return None if source.endswith(("HR", "BR")) and not value else value


def _time(value: int) -> datetime | None:
    try:
        return dt_util.utc_from_timestamp(value)
    except (ValueError, OverflowError, OSError):
        return None


def _beside(source: str, value: object) -> int | str | None:
    if source == "sleepLevel":
        return value[:16] if isinstance(value, str) and value else None
    parsed = wire.number(value)
    return None if parsed is None or parsed < 0 else _measured(source, parsed)
