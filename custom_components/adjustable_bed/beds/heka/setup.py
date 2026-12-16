"""Confirmed mattress configuration on the selected link or both paired links."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from datetime import date
from typing import TYPE_CHECKING, Any

from homeassistant.util import dt as dt_util

from ...codec import heka as wire
from ...errors import invalid
from ...profiles import heka as app

if TYPE_CHECKING:
    from .controller import Mattress
    from .transport import Link

type Options = Mapping[str, Any]


def child_profile(year: int, birth_year: int, gender: str, height: int, weight: int) -> bytes:
    male = gender == "male"
    age = min(year - birth_year, 21 if male else 19)
    if age < 0 or gender not in ("male", "female") or not height:
        raise invalid("heka_settings")
    low, high, minimum, maximum = app.CHILD_RANGES[int(male)][age]
    bmi = int(weight / (height / 100) ** 2 + 0.5)
    if not (low <= height <= high and minimum <= bmi <= maximum):
        raise invalid("heka_settings")
    return wire.frame(wire.CHILD, height, weight, age)


def profile_frame(
    model: app.Mattress, options: Options, *, paired: bool, exchange: bool = False
) -> bytes:
    if model.model == "ac":
        if "child" not in options:
            raise invalid("heka_settings")
        return child_profile(dt_util.now().year, **options["child"])
    right = paired and model.secondary == options.get("_primary_left", model.model == "al")
    if exchange:
        right = not right
    fields = options.get("right" if right and not options.get("same_profile") else "left")
    if not fields:
        raise invalid("heka_settings")
    return wire.frame(wire.PROFILE, 1, *fields)


def validate(bed: Mattress, action: str, options: Options, *, paired: bool, v7: bool) -> None:
    profile, firmware = bed.profile, bed.firmware
    if not profile.ordinary or firmware is None:
        raise invalid("heka_settings")
    if action in ("scene", "activate", "prepare"):
        serial = v7 or options.get("_primary_ac", profile.model == "ac")
        if action == "scene" and not serial:
            raise invalid("heka_settings")
        if serial:
            if "scene" not in options:
                raise invalid("heka_settings")
            if options["scene"] == "home":
                profile_frame(profile, options, paired=paired)
    if action in ("profile", "exchange"):
        if profile.model == "ac" or (
            action == "exchange" and (not paired or profile.model not in ("al", "ar"))
        ):
            raise invalid("heka_settings")
        profile_frame(profile, options, paired=paired, exchange=action == "exchange")
    if action == "study" and (profile.secondary or "study_side" not in options):
        raise invalid("heka_settings")
    if action in ("lock", "unlock") and not firmware.eligible(41):
        raise invalid("heka_settings")
    if action == "lumbar" and (
        profile.secondary or "lumbar" not in options or not 5 <= options["lumbar"][0] <= 7
    ):
        raise invalid("heka_settings")
    if action == "temperature" and (
        profile.secondary
        or not firmware.temperature(profile.model)
        or options.get("production_date", date.min) < date(2022, 11, 1)
    ):
        raise invalid("heka_settings")


async def settings(
    bed: Mattress,
    link: Link,
    operation: str,
    options: Options,
    *,
    paired: bool,
    serial: bool = False,
) -> None:
    child = bed.profile.model == "ac"
    if operation == "exchange":
        await bed.pause(link, 0.4)
        await bed.request(
            link,
            profile_frame(bed.profile, options, paired=paired, exchange=True),
            attempts=3,
            timeout=1,
            accept=lambda d: len(d) > 3,
        )
        return
    home = options.get("scene") == "home"
    frames = [] if operation == "profile" else [wire.frame(wire.SCENE, 1, home)]
    if home or operation == "profile":
        frames.append(profile_frame(bed.profile, options, paired=paired))
    if child and not serial:
        for _ in range(12):
            start = asyncio.get_running_loop().time()
            link.clear()
            await bed.send(link, frames[0])
            try:
                await bed.wait(link, lambda data: data[:3] == frames[0][:3], 1)
            except TimeoutError:
                continue
            frames.pop(0)
            if not frames:
                return
            await bed.pause(link, start + 1 - asyncio.get_running_loop().time())
        raise invalid("heka_reply")
    async with asyncio.timeout(10):
        for frame in frames:
            await bed.request(
                link,
                frame,
                timeout=10,
                accept=lambda data: serial or data[:3] != wire.PROFILE or len(data) >= 6,
            )


async def lock(bed: Mattress, link: Link, locked: bool) -> None:
    # Limit a non-answering home lock loop to the lifetime of this command.
    expected = 3 if locked else 1
    await bed.request(
        link,
        wire.frame(wire.ACTIVATION, expected),
        attempts=10,
        timeout=1,
        accept=lambda data: data[3:4] == bytes([expected]),
    )


async def resume(
    bed: Mattress, link: Link, delay: float, *, guard: Callable[[], None] | None = None
) -> None:
    start = asyncio.get_running_loop().time()
    for side in range(2 if bed.profile.shared else 1):

        def submitted(index: int = side) -> None:
            if guard:
                guard()
            # The shared primary starts side zero (the second tab) first.
            bed.forget_work(1 - index if bed.profile.shared else 0)

        await bed.pause(link, start + delay + side * 0.2 - asyncio.get_running_loop().time())
        await bed.send(link, wire.frame(wire.WORK, 1, 1, side), on_submit=submitted)


async def _initialize(bed: Mattress, link: Link, timeout: float) -> None:
    await bed.request(
        link, wire.frame(wire.INITIALIZE), timeout=timeout, accept=lambda data: data[3:4] == b"\x01"
    )


async def _level(
    bed: Mattress,
    link: Link,
    *,
    calibrate: bool,
    v7: bool,
) -> dict[str, list[int]]:
    """Track command acceptance separately from completion and occupancy pushes."""
    start = asyncio.get_running_loop().time()
    link.clear()
    link.occupied = False
    await bed.pause(link, 0.2)
    await bed.send(link, wire.frame(wire.OCCUPANCY))

    def require_empty() -> None:
        # Recheck at GATT submission, after any wait for the write lane.
        if link.occupied:
            raise invalid("heka_occupied")

    level_due: float | None = None
    sent = ended = started = False
    pressure: dict[str, list[int]] = {}
    next_pump = 0 if v7 and calibrate else 4
    retry = False
    while True:
        elapsed = asyncio.get_running_loop().time() - start
        if (elapsed >= (150 if retry else 15)) and not sent:
            raise invalid("heka_reply")
        if ended and elapsed >= 30 and not link.occupied:
            return pressure
        if elapsed >= 120 and not retry:
            require_empty()
            if not calibrate or not v7:
                return pressure
            sent, retry = False, True
            level_due = elapsed + 0.2
        if level_due is not None and elapsed >= level_due and not link.occupied:
            await bed.send(link, wire.frame(wire.LEVEL, 0), on_submit=require_empty)
            started = True
            level_due = None
            continue
        if next_pump < 4 and elapsed >= (3 + next_pump) / 10:
            await bed.send(link, wire.frame(wire.PUMP, next_pump))
            next_pump += 1
            continue
        deadline = min(
            level_due if level_due is not None else 300,
            (3 + next_pump) / 10 if next_pump < 4 else 300,
            150 if retry and not sent else 15 if not sent else 300,
            30 if ended else 300 if retry else 120,
        )
        try:
            data = await bed.wait(
                link,
                lambda d: (
                    d[:3]
                    in (
                        wire.OCCUPANCY,
                        wire.PRESENCE,
                        wire.LEVEL,
                        wire.LEVEL_DONE,
                        wire.PUMP,
                    )
                ),
                min(1, max(0.001, deadline - elapsed)),
            )
        except TimeoutError:
            bed.check_cancel(link)
            require_empty()
            continue
        head, payload = data[:3], data[3:]
        if head in (wire.OCCUPANCY, wire.PRESENCE) and payload:
            if head == wire.PRESENCE:
                await bed.send(link, wire.frame(wire.PRESENCE, 1))
            if payload[0] == 1:
                raise invalid("heka_occupied")
            if head == wire.OCCUPANCY and not started and level_due is None:
                level_due = asyncio.get_running_loop().time() - start + (0 if calibrate else 0.2)
        elif started and head == wire.LEVEL:
            sent = True
        elif started and head == wire.LEVEL_DONE:
            await bed.send(link, wire.frame(wire.LEVEL_DONE, 1))
            ended = True
        elif head == wire.PUMP and (values := wire.pressure(payload)):
            pressure[("pump", "left", "right", "level")[payload[0]]] = list(values)


async def activate(
    bed: Mattress,
    link: Link,
    operation: str,
    options: Options,
    *,
    paired: bool,
    v7: bool,
    ready: asyncio.Barrier | None = None,
    links: tuple[Link, ...] = (),
) -> dict[str, list[int]]:
    calibrate = operation == "calibrate"
    requested = operation == "activate"
    complete = False

    def require_empty() -> None:
        if link.occupied or any(peer.occupied for peer in links):
            raise invalid("heka_occupied")

    async def close() -> None:
        if requested and not complete and bed.owns(link):
            await bed.send(link, wire.frame(wire.ACTIVATION, 2), cleanup=True, track=False)

    async with bed.releasing(close), asyncio.timeout(300 if calibrate else 180):
        pressure = await _level(bed, link, calibrate=calibrate, v7=v7)
        if ready:
            await ready.wait()
        require_empty()
        if calibrate:
            if v7:
                await bed.pause(link, 0.2)
                await _initialize(bed, link, 4.8)
        else:
            child = options.get("_primary_ac", bed.profile.model == "ac")
            serial = v7 or child
            async with asyncio.timeout(10 if serial else 5):
                if serial:
                    if not child:
                        await _initialize(bed, link, 10)
                    await settings(bed, link, operation, options, paired=paired, serial=True)
                if requested:
                    await bed.request(
                        link,
                        wire.frame(wire.ACTIVATION, 1),
                        delay=0 if serial else 0.1,
                        timeout=10 if serial else 5,
                        before_submit=require_empty,
                        accept=lambda d: d[3:4] in (b"\x01", b"\x03"),
                    )
                    await resume(bed, link, 0 if serial else 0.2, guard=require_empty)
        if ready:
            await ready.wait()
        require_empty()
        complete = True
        return pressure


async def study(bed: Mattress, link: Link, side: int, confirm: bool) -> dict[str, list[int]]:
    async def close() -> None:
        if bed.owns(link):
            await bed.send(link, wire.frame(wire.UPLOAD, 0, side, 1), cleanup=True, track=False)
            await asyncio.sleep(0.5)

    async with bed.releasing(close):
        await bed.request(
            link, wire.frame(wire.UPLOAD, 1, side, 1), delay=0.1, accept=lambda d: d[3:4] == b"\x01"
        )
        await bed.pause(link, 0.5)
        link.clear()
        await bed.send(link, wire.frame(wire.LEVEL, side))
        try:
            await bed.wait(link, lambda d: d[:3] == wire.LEVEL_DONE, 120)
            await bed.send(link, wire.frame(wire.LEVEL_DONE, 1))
        except TimeoutError:
            bed.check_cancel(link)
        for posture in app.POSTURES:
            link.clear()
            await bed.send(link, wire.frame(wire.POSTURE, posture, side))
            async with asyncio.timeout(120):
                while True:
                    data = await bed.wait(link, lambda d: d[:3] in wire.STUDY_EVENTS, 120)
                    event = data[:3]
                    await bed.send(link, wire.frame(event, 1))
                    if event in (wire.LEFT_BED, wire.MISMATCH):
                        raise invalid("heka_posture")
                    if event == wire.ADJUSTING:
                        if posture == 4:
                            break
                        if len(data) >= 9 and not any(data[4:9]):
                            if not confirm:
                                raise invalid("heka_posture")
                            await bed.send(link, wire.frame(wire.CONFIRM, 0))
                    if event == wire.ADJUSTED and posture != 4:
                        break
        link.clear()
        start = asyncio.get_running_loop().time()
        await bed.send(link, wire.frame(wire.LUMBAR, 0))
        for index in range(6):
            if index:
                await bed.pause(link, start + index * 0.2 - asyncio.get_running_loop().time())
            await bed.send(link, wire.frame(wire.WEIGHTS, index))
        results: dict[str, list[int]] = {}
        async with asyncio.timeout(10):
            while len(results) < 7:
                data = await bed.wait(link, lambda d: d[:3] in (wire.WEIGHTS, wire.LUMBAR), 10)
                if data[:3] == wire.LUMBAR and len(data) >= 8:
                    results["lumbar"] = list(data[3:8])
                if data[:3] == wire.WEIGHTS and (weights := wire.weights(data[3:])):
                    results[str(data[3])] = list(weights)
        return results
