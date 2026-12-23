"""FitBed's checks, body profile, pressure maps and stored sleep records."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, Final

from homeassistant.util import dt as dt_util
from homeassistant.util.json import JsonObjectType

from ...codec import fitbed as wire
from ...errors import invalid
from ...profiles import fitbed as app
from ..heka.transport import Link

if TYPE_CHECKING:
    from .controller import FitBed

_CHECK_DELAY: Final = 0.5
_CONTINUE_DELAY: Final = 0.1
# The app shows each load warning three times before it stops asking.
_WARNINGS: Final = 3


async def check_empty(bed: FitBed, link: Link, proceed: bool) -> JsonObjectType:
    result = await _temperature(bed, link)
    await bed.pause(link, _CHECK_DELAY)
    reply = await bed.ask(
        link,
        wire.bare(wire.SENSOR_CHECK),
        length=2,
        timeout=app.CHECK_WAIT,
        attempts=app.CHECK_ATTEMPTS,
    )
    result["sensor_fault"] = reply[1] >> 4 == 1
    await bed.pause(link, _CHECK_DELAY)
    reply = await bed.ask(
        link,
        wire.bare(wire.EMPTY_CHECK),
        length=2,
        timeout=app.CHECK_WAIT,
        attempts=app.CHECK_ATTEMPTS,
    )
    result["bed_occupied"] = reply[1] & 15 == 1
    if result["bed_occupied"]:
        if not proceed:
            raise invalid("heka_occupied")
        await bed.pause(link, _CONTINUE_DELAY)
        await bed.send(link, wire.sealed(wire.SENSORS))
    faults = await _result(bed, link, lambda d: d[:3] == wire.EMPTY_RESULT and len(d) >= 6)
    return result | {
        "switch_faults": [
            name
            for name, value in (("first", faults[3] >> 4), ("second", faults[3] & 15))
            if value == 1
        ],
        "motor_drive_fault": faults[5] >> 4 == 1,
    }


async def check_load(bed: FitBed, link: Link, proceed: bool) -> JsonObjectType:
    """Needs a person lying still. A warning ends it unless ``proceed`` is set."""
    result = await _temperature(bed, link)
    result |= {"nobody_on_bed": False, "overweight": False, "moved": False}
    await bed.pause(link, _CONTINUE_DELAY)
    link.clear()
    await bed.send(link, wire.bare(wire.LOAD_CHECK))
    warnings = 0
    heads = (wire.LOAD_CHECK, wire.MOVEMENT, wire.LOAD_RESULT)
    end = asyncio.get_running_loop().time() + app.LOAD_CHECK_WAIT
    while True:
        data = await _result(
            bed,
            link,
            lambda d: d[:3] in heads and len(d) >= 6,
            end - asyncio.get_running_loop().time(),
        )
        if data[:3] == wire.LOAD_RESULT:
            return result | {"torque_fault": data[3] & 15 != 0}
        offset = 4 if data[:3] == wire.LOAD_CHECK else 3
        found = {
            "nobody_on_bed": data[offset] & 15 == 0,
            "overweight": data[offset + 1] & 15 == 1,
            "moved": data[:3] == wire.MOVEMENT and data[5] & 15 == 1,
        }
        if not any(found.values()):
            continue
        result |= {name: True for name, warned in found.items() if warned}
        if not proceed:
            raise invalid("fitbed_load")
        if warnings < _WARNINGS:
            warnings += 1
            await bed.pause(link, _CONTINUE_DELAY)
            await bed.send(link, wire.bare(wire.LOAD_CHECK, 1))


async def _result(
    bed: FitBed, link: Link, match: Callable[[bytes], bool], limit: float = app.EMPTY_CHECK_WAIT
) -> bytes:
    try:
        return await bed.wait(link, match, limit)
    except TimeoutError as err:
        raise invalid("heka_reply") from err


async def _temperature(bed: FitBed, link: Link) -> JsonObjectType:
    """Asked once. The app goes on without a reply."""
    await bed.pause(link, _CONTINUE_DELAY)
    link.clear()
    await bed.send(link, wire.bare(wire.TEMPERATURE))
    try:
        reply = await bed.wait(
            link, lambda d: d[:3] == wire.TEMPERATURE and len(d) > 3, app.CHECK_WAIT
        )
    except TimeoutError:
        return {}
    return {"temperature_warning": reply[3] != 0}


async def _accepted(bed: FitBed, link: Link, data: bytes, timeout: float = 5) -> None:
    if (await bed.ask(link, data, timeout=timeout))[0] != 1:
        raise invalid("fitbed_refused")


async def profile(bed: FitBed, link: Link, options: Mapping[str, Any]) -> None:
    if body := options.get("body"):
        await _accepted(
            bed,
            link,
            wire.sealed(
                wire.BODY, body["sex"] == "male", body["height"], body["weight"], body["age"]
            ),
        )
    if bedding := options.get("bedding"):
        await _accepted(
            bed,
            link,
            wire.bedding(
                app.pillow(bedding["pillow_height"], bedding["pillow_firmness"]),
                app.FEELS.index(bedding["mattress_feel"]),
                app.condition_bits(bedding["conditions"]),
                app.preference(
                    bedding["shoulder_preference"],
                    bedding["waist_preference"],
                    bedding["leg_preference"],
                ),
            ),
        )
    if clothing := options.get("clothing"):
        await _accepted(
            bed,
            link,
            wire.sealed(wire.CLOTHING, app.SHIRTS.index(clothing["shirt"]), clothing["trousers"]),
        )


async def level(bed: FitBed, link: Link) -> JsonObjectType:
    """The app lets the user go on after 60 seconds, also without a reply."""
    await bed.pause(link, app.MODE_DELAY)
    link.clear()
    await bed.send(link, wire.bare(wire.PRESSURE, 8))
    try:
        await bed.wait(link, lambda d: d[:4] == wire.PRESSURE + b"\x05", app.LEVEL_WAIT)
    except TimeoutError:
        return {"level": False}
    return {"level": True}


async def capture(bed: FitBed, link: Link, posture: str) -> JsonObjectType:
    """Rows do not name their position, so an unfinished measurement is waited out."""
    loop = asyncio.get_running_loop()
    await bed.pause(link, bed.capture_ends - loop.time())
    rows: dict[int, bytes] = {}
    link.clear()
    try:
        await bed.send(link, wire.sealed(wire.PRESSURE, app.POSTURES.index(posture)))
    finally:
        # Also after a cancelled write, which the mattress may have received.
        bed.capture_ends = loop.time() + app.CAPTURE_WAIT
    try:
        async with asyncio.timeout(app.CAPTURE_WAIT):
            while len(rows) < 5:
                data = await bed.wait(
                    link,
                    lambda d: d[:3] == wire.PRESSURE and len(d) > 3 and d[3] >> 4 in (1, 2, 3),
                    app.CAPTURE_WAIT + 1,
                )
                if data[3] >> 4 != 1:
                    bed.capture_ends = 0
                    raise invalid("fitbed_capture")
                if (row := wire.pressure_row(data)) is None:
                    raise invalid("fitbed_capture")
                rows[row[0]] = row[1]
            bed.capture_ends = 0
    except TimeoutError as err:
        raise invalid("fitbed_capture") from err
    values = b"".join(rows[number] for number in sorted(rows))
    if len(values) != 60:
        raise invalid("fitbed_capture")
    return {"pressures": [int.from_bytes(values[i : i + 2], "big") for i in range(0, 60, 2)]}


async def upload(
    bed: FitBed,
    link: Link,
    posture: str,
    pressures: Sequence[int],
    levels: Sequence[int] | None,
) -> None:
    number = app.POSTURES.index(posture)
    link.clear()
    for row, data in enumerate(wire.pressure_rows(number, pressures)):
        await bed.pause(link, app.ROW_INTERVAL if row else 0)
        await bed.send(link, data)
    reply = await _result(bed, link, lambda d: d[:3] == wire.MAP and len(d) > 3, app.UPLOAD_WAIT)
    if reply[3] != 1:
        raise invalid("fitbed_refused")
    if levels:
        # The app keeps the pair as decimal text and reads it back as hex digits.
        high, low = (int(str(value), 16) for value in levels)
        await _accepted(bed, link, wire.level_pair(number, high, low), app.UPLOAD_WAIT)


async def records(bed: FitBed, link: Link) -> JsonObjectType:
    async def ask(data: bytes, length: int) -> bytes:
        # Asked once, as the app does. A late reply to a retry would shift the records.
        return data[:3] + await bed.ask(link, data, length=length, timeout=app.RECORD_WAIT)

    await ask(wire.bare(wire.ADDRESSES), 0)
    clock = await ask(wire.bare(wire.CLOCK_READ), 4)
    counts = wire.counts(await ask(wire.bare(wire.COUNTS), 6))
    result: JsonObjectType = {
        "mattress_clock": time.isoformat() if (time := wire.packed_time(clock[3:7])) else None
    }
    for name, head, total in (
        ("occupancy", wire.OCCUPANCY_RECORDS, counts.occupancy),
        ("movement", wire.MOVEMENT_RECORDS, counts.movement),
    ):
        events: list[wire.Event] = []
        for index in range(0, total, app.RECORD_STEP):
            found = wire.events(await ask(wire.record_request(head, index), 7))
            events += found[: total - index]
        result[name] = [
            {"time": event.time.isoformat(), "mode": event.mode, "value": event.value}
            for event in events
        ]
    pressures = [
        record
        for index in range(counts.pressure)
        if (
            record := wire.pressure_record(
                await ask(wire.record_request(wire.PRESSURE_RECORDS, index), 15)
            )
        )
    ]
    result["pressure"] = [
        {"time": record.time.isoformat(), "values": [*record.pressures]} for record in pressures
    ]
    if any(counts):
        await ask(wire.bare(wire.END_RECORDS), 0)
    # The app corrects the clock after every download.
    await bed.send(link, wire.clock(dt_util.now()))
    return result


async def erase(bed: FitBed, link: Link) -> None:
    await bed.ask(link, wire.bare(wire.ERASE_RECORDS), length=0, timeout=app.RECORD_WAIT)
