"""Captured-link production checks for the AI Bed Settings diagnostic."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from typing import Final

from bleak.exc import BleakError
from homeassistant.util.json import JsonObjectType

from ...codec import ai_bed as wire
from ...command_scheduler import current_command_context
from ...errors import invalid
from ..cancellation import settled

type Reading = dict[str, int | None]
type Verdict = JsonObjectType
type Send = Callable[[bytes, asyncio.Event, Callable[[], None] | None], Awaitable[bool]]
type Pause = Callable[..., Awaitable[bool]]

_POLL_INTERVAL: Final = 0.25
_REPLY_TIMEOUT: Final = 0.4
_CLEANUP_INTERVAL: Final = 0.15
_SETTLE_MOVEMENT: Final = 200
_LIFT_REVERSE_JUMP: Final = 150
_STOP: Final = wire.frame(8, (0, 0, 0, 0))
_LOAD_QUERY: Final = wire.frame(0x47)
_LIGHT_DRIVE_HIGH: Final = wire.frame(0x46, (0,))
_HEAT_OFF: Final = wire.heat(0)
_ALL_OFF: Final = (
    _LIGHT_DRIVE_HIGH,
    wire.frame(0x16, (2, 2)),
    wire.frame(0x1C, (0,)),
    _HEAT_OFF,
)


@dataclass(frozen=True, slots=True)
class Signal:
    source: str
    bit: int
    duty: str = ""

    def level(self, reading: Reading) -> bool | None:
        raw = reading.get(self.source)
        return None if raw is None else bool(raw & (1 << self.bit))


@dataclass(frozen=True, slots=True)
class Phase:
    duration: float
    packet: bytes = b""
    signal: Signal | None = None
    level: bool | None = None
    direction: int = 0
    settle: bool = False


@dataclass(frozen=True, slots=True)
class Item:
    phases: tuple[Phase, ...]
    capability: int | None = None
    load: str = ""
    other_load: str = ""
    stroke: str = ""
    finish: bytes = b""


def _lift(axis: int, bit: int, load: str, stroke: str) -> Item:
    down = wire.frame(0x0C, (0 if i == axis else 255 for i in range(4)))
    up = wire.frame(0x0C, (20 if i == axis else 255 for i in range(4)))
    return Item(
        (
            Phase(25, down, Signal("port0", bit + 1), settle=True),
            Phase(3),
            Phase(55, up, Signal("port0", bit), direction=1),
            Phase(2),
            Phase(55, down, Signal("port0", bit + 1), direction=-1),
        ),
        load=load,
        stroke=stroke,
    )


def _vibration(head: bool) -> Item:
    # The stock catalog maps head to VB2_DETECT and foot to VB1_DETECT.
    detector = Signal("espDet", 1, "footDuty") if head else Signal("espDet", 0, "headDuty")
    on = wire.frame(0x16, (1, 0) if head else (0, 1))
    off = wire.frame(0x16, (2, 0) if head else (0, 2))
    return Item(
        (Phase(3, signal=detector, level=False), Phase(8, on, detector), Phase(2, off)),
        capability=2,
    )


def _waist(left: bool) -> Item:
    inflate = wire.waist(80, 0) if left else wire.waist(0, 80)
    deflate = wire.waist(5, 0) if left else wire.waist(0, 5)
    bit = 4 if left else 6
    return Item(
        (
            Phase(25, inflate, Signal("port0", bit), direction=1),
            Phase(15, deflate, Signal("port0", bit + 1), direction=-1),
        ),
        capability=0,
        load="leftPressureAdc" if left else "rightPressureAdc",
        other_load="rightPressureAdc" if left else "leftPressureAdc",
    )


_LAMP: Final = Signal("port1", 0)
ITEMS: Final = {
    "head_lift": _lift(0, 0, "headHeight", "headMax"),
    "foot_lift": _lift(2, 2, "footHeight", "footMax"),
    "head_vibration": _vibration(True),
    "foot_vibration": _vibration(False),
    "left_waist": _waist(True),
    "right_waist": _waist(False),
    "constant_heat": Item(
        (Phase(12, wire.heat(4), Signal("espDet", 2)),), capability=3, finish=_HEAT_OFF
    ),
    "under_bed_light": Item(
        (
            Phase(2.5, wire.frame(0x46, (1,)), _LAMP, False),
            Phase(0.5, _LIGHT_DRIVE_HIGH),
            Phase(3, wire.frame(0x1C, (1,)), _LAMP, True),
            Phase(3, wire.frame(0x1C, (0,)), _LAMP, False),
        ),
        capability=4,
    ),
}


def _batches(items: tuple[str, ...]) -> Iterator[tuple[str, ...]]:
    lifts = tuple(name for name in items if ITEMS[name].stroke)
    for name in items:
        if name not in lifts:
            yield (name,)
        elif name == lifts[0]:
            yield lifts


@dataclass(slots=True)
class Reply:
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    value: Reading | None = None
    revision: int = 0

    def receive(self, value: Reading) -> None:
        self.value = value
        self.revision += 1
        self.ready.set()


@dataclass(slots=True)
class PhaseResult:
    drive: bool = False
    signal_read: bool = False
    progressing: int = 0
    reverse_jump: bool = False
    settled: bool = False
    loads: list[int] = field(default_factory=list)
    opposite: list[int] = field(default_factory=list)


def _pressure(peak: int, baseline: int | None) -> bool:
    return peak >= 300 or baseline is not None and peak - baseline >= 150


def _result(result: str, reason: str = "none", presence: str = "unknown") -> Verdict:
    return {"result": result, "reason": reason, "presence": presence}


class _UnfinishedLift(Exception):
    def __init__(self, phase: PhaseResult) -> None:
        if phase.drive:
            self.verdict = _result("fail", "loadNoResponse", "disconnected")
        else:
            self.verdict = _result("fail", "noDriveOutput" if phase.signal_read else "noResponse")
        super().__init__(self.verdict["reason"])


def _verdict(item: Item, before: Reading, results: list[PhaseResult]) -> Verdict:
    watched = [
        result
        for phase, result in zip(item.phases, results, strict=True)
        if phase.signal and not phase.settle
    ]
    passed = sum(reading.drive for reading in watched)
    if not any(reading.signal_read for reading in watched):
        return _result("untested", "noResponse")
    if passed < len(watched):
        vib_failed = any(
            phase.signal and phase.signal.duty and phase.packet and not result.drive
            for phase, result in zip(item.phases, results, strict=True)
        )
        if vib_failed:
            return _result("fail", "vbNotRunning", "connected" if passed else "unknown")
        if passed:
            return _result("fail", "driveHalfOnly", "connected")
        return _result("fail", "noDriveOutput")
    if not item.load:
        return _result("pass", presence="connected")

    baseline = before.get(item.load)
    if baseline is None:
        return _result("needsManual", "loadUnavailable", "connected")
    active = [result for phase, result in zip(item.phases, results, strict=True) if phase.direction]
    if any(not result.loads for result in active):
        return _result("needsManual", "loadUnavailable", "connected")
    up, down = active
    if item.other_load:
        peak = max(up.loads)
        if not _pressure(peak, baseline):
            if (before.get("flags") or 0) & 1:
                return _result("fail", "noAirbag", "disconnected")
            crossed = bool(up.opposite) and _pressure(max(up.opposite), before.get(item.other_load))
            return _result("fail", "crossWired" if crossed else "pressureTooLow", "connected")
        if all(load == baseline for load in up.loads + down.loads):
            return _result("fail", "loadNoResponse", "connected")
    else:
        if not results[0].loads:
            return _result("needsManual", "loadUnavailable", "connected")
        baseline = results[0].loads[-1]
        raised = max(up.loads) - baseline
        lowered = max(up.loads) - down.loads[-1]
        if max(abs(raised), abs(lowered)) < _SETTLE_MOVEMENT:
            return _result("fail", "loadNoResponse", "disconnected")
        if up.reverse_jump or down.reverse_jump or up.progressing < 3 or down.progressing < 3:
            return _result("fail", "hallAnomaly")
        reference = before.get(item.stroke) or 0
        if (
            raised <= 0
            or lowered <= 0
            or max(raised, lowered) < reference * 85 // 100
            or lowered < raised * 70 // 100
            or abs(down.loads[-1] - baseline) > raised * 15 // 100
        ):
            return _result("fail", "strokeIncomplete", "connected")
    return _result("pass", presence="connected")


class Runner:
    def __init__(self, send: Send, pause: Pause, cancelled: asyncio.Event, dead: asyncio.Event):
        self._send = send
        self._pause = pause
        self.cancelled = cancelled
        self.dead = dead
        self.sample = Reply()
        self.load = Reply()
        self._acted = False
        self._pump_started = False

    def _check(self) -> None:
        if self.dead.is_set():
            raise BleakError("AI Bed QC receiver disconnected")
        if self.cancelled.is_set():
            raise asyncio.CancelledError

    async def _wait(self, seconds: float, *events: asyncio.Event) -> None:
        await self._pause(max(0, seconds), self.dead, self.cancelled, *events)
        self._check()

    def _record_attempt(self, pump: bool) -> None:
        self._acted = True
        self._pump_started |= pump

    async def _write(self, packet: bytes, *, change: bool = False, pump: bool = False) -> None:
        self._check()
        on_attempt = (lambda: self._record_attempt(pump)) if change else None
        if not await self._send(packet, self.cancelled, on_attempt):
            self._check()
            raise BleakError("AI Bed QC write failed")
        self._check()

    async def _query(self, reply: Reply, request: bytes, deadline: float) -> Reading | None:
        revision = reply.revision
        async with reply.lock:
            self._check()
            clock = asyncio.get_running_loop().time
            if clock() >= deadline:
                return None
            if reply.revision != revision and (reply is self.load or request[1] == 4):
                return reply.value
            reply.ready.clear()
            await self._write(request)
            await self._wait(min(_REPLY_TIMEOUT, deadline - clock()), reply.ready)
            return reply.value if reply.ready.is_set() else None

    async def _phase(self, item: Item, phase: Phase, baseline: Reading) -> PhaseResult:
        result = PhaseResult()
        if phase.packet:
            await self._write(phase.packet, change=True, pump=bool(item.other_load))
        if not (phase.signal or phase.settle):
            await self._wait(phase.duration)
            return result

        clock = asyncio.get_running_loop().time
        start = clock()
        deadline = start + phase.duration
        signal = phase.signal
        duty = signal.duty if signal else ""
        request = wire.frame(0x46, (2,) if duty else ())
        expected = phase.level
        if signal and expected is None and (level := signal.level(baseline)) is not None:
            expected = not level
        resent = False
        same_readings = 0
        while clock() < deadline:
            tick = clock()
            sample = await self._query(self.sample, request, deadline)
            active_drive = None
            if signal and sample is not None:
                value = sample.get(duty) if duty else None
                if value is not None:
                    active_drive = value < 8 if phase.level is False else 8 <= value <= 92
                elif (level := signal.level(sample)) is not None and expected is not None:
                    active_drive = level == expected
                if active_drive is not None:
                    result.signal_read = True
                    result.drive |= active_drive

            if item.load:
                reading = await self._query(self.load, _LOAD_QUERY, deadline)
                if reading and (load := reading.get(item.load)) is not None:
                    previous = result.loads[-1] if result.loads else None
                    result.loads.append(load)
                    if previous is not None:
                        step = phase.direction * (load - previous)
                        result.progressing += step > 0
                        result.reverse_jump |= step < -_LIFT_REVERSE_JUMP
                    same_readings = same_readings + 1 if load == previous else 0
                    if item.other_load and (opposite := reading.get(item.other_load)) is not None:
                        result.opposite.append(opposite)
                    if phase.settle and same_readings >= 2 and active_drive is False:
                        result.settled = True
                        return result
                    if phase.direction and result.drive:
                        net = phase.direction * (load - result.loads[0])
                        if (
                            item.stroke
                            and result.progressing >= 3
                            and net >= _SETTLE_MOVEMENT
                            and same_readings >= 2
                            and active_drive is False
                        ):
                            result.settled = True
                            return result
                        if item.stroke and same_readings >= 3 and clock() - start >= 10:
                            break
            elif result.drive and phase.packet:
                break

            if item.stroke and phase.direction and not resent and clock() - start >= 7:
                if not result.drive and len(set(result.loads)) <= 1:
                    await self._write(phase.packet, change=True)
                    resent = True
            await self._wait(min(tick + _POLL_INTERVAL, deadline) - clock())
        return result

    @staticmethod
    def _has_capability(item: Item, reading: Reading) -> bool:
        bit = item.capability
        if bit is None:
            return True
        caps = reading.get("caps")
        if caps is not None:
            return bool(caps & (1 << bit))
        return not item.other_load or bool((reading.get("flags") or 0) & 2)

    async def _item(self, name: str) -> Verdict:
        clock = asyncio.get_running_loop().time
        item = ITEMS[name]
        before = await self._query(self.load, _LOAD_QUERY, clock() + _REPLY_TIMEOUT)
        if before is not None and not self._has_capability(item, before):
            return _result("notEquipped")
        if before is None and (item.capability is not None or item.load):
            return _result("needsManual", "loadUnavailable")
        before = before or {}
        baseline = await self._query(self.sample, wire.frame(0x46), clock() + _REPLY_TIMEOUT)
        if baseline is None:
            return _result("untested", "noResponse")
        results = []
        for phase in item.phases:
            result = await self._phase(item, phase, baseline)
            if item.stroke and phase.packet and not result.settled:
                raise _UnfinishedLift(result)
            results.append(result)
        if item.finish:
            await self._write(item.finish, change=True)
        return _verdict(item, before, results)

    async def _abort(self) -> None:
        packets = (_STOP, *_ALL_OFF)
        if self._pump_started:
            packets += (wire.waist(5, 5),)
        await self._cleanup(packets, abort=True)

    async def _cleanup(self, packets: tuple[bytes, ...], *, abort: bool = False) -> None:
        cleanup_event = asyncio.Event()
        failed = False
        for index, packet in enumerate(packets):
            if self.dead.is_set():
                raise invalid("ai_bed_qc_cleanup")
            if index:
                await self._pause(_CLEANUP_INTERVAL, self.dead)
            try:
                sent = await self._send(packet, cleanup_event, None)
            except BleakError, OSError, TimeoutError:
                sent = False
            if abort and index == 0 and sent and (context := current_command_context()) is not None:
                context.cleanup_stop_sent = True
            failed |= not sent
        if failed:
            raise invalid("ai_bed_qc_cleanup")

    async def _run_batch(self, batch: tuple[str, ...]) -> dict[str, Verdict]:
        tasks = [asyncio.create_task(self._item(name)) for name in batch]
        try:
            await asyncio.gather(*tasks)
        except _UnfinishedLift:
            pass
        finally:
            # Both lifts share the STOP frame. Settle the other worker first
            # so it cannot send another movement after STOP.
            for task in tasks:
                if not task.done():
                    task.cancel()
            outcomes = await settled(self._settle_workers(tasks))

        if any(isinstance(outcome, _UnfinishedLift) for outcome in outcomes):
            await settled(self._cleanup((_STOP,)))
        verdicts = {}
        for name, outcome in zip(batch, outcomes, strict=True):
            if isinstance(outcome, _UnfinishedLift):
                verdicts[name] = outcome.verdict
            elif isinstance(outcome, asyncio.CancelledError):
                verdicts[name] = _result("untested")
            elif isinstance(outcome, BaseException):
                raise outcome
            else:
                verdicts[name] = outcome
        return verdicts

    async def run(self, items: tuple[str, ...]) -> dict[str, Verdict]:
        verdicts = {}
        try:
            for batch in _batches(items):
                verdicts.update(await self._run_batch(batch))
            self._check()
        except BaseException:
            if self._acted:
                await settled(self._abort())
            raise
        return verdicts

    @staticmethod
    async def _settle_workers(tasks: list[asyncio.Task[Verdict]]) -> list[Verdict | BaseException]:
        return await asyncio.gather(*tasks, return_exceptions=True)
