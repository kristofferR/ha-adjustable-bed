"""The apps' self-check: short questions, then three measurements lasting minutes."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Final

from homeassistant.util.json import JsonObjectType

from ...codec import glamour as wire
from ...errors import invalid
from ...profiles import glamour as app
from ..heka.transport import Link

if TYPE_CHECKING:
    from .controller import Mattress

_ZONES: Final = 6
# Request, pushed result and how many payload bytes the app reads from it.
_MEASUREMENTS: Final = (
    (wire.AIRFLOW, wire.AIRFLOW_RESULT, 14),
    (wire.NOISE, wire.NOISE_RESULT, 8),
    (wire.PUMPS, wire.PUMPS_RESULT, 9),
)


async def run(bed: Mattress, *, continue_if_occupied: bool) -> JsonObjectType:
    """Leaving an unfinished check sends the app's exit frame on the same link."""
    link = bed.ready()
    finished = False
    try:
        result = await _run(bed, link, continue_if_occupied)
        finished = True
        return result
    finally:
        if not finished and bed.app.full_check and bed.owns(link):
            await bed.send(link, wire.control(wire.CHECK, 0), cleanup=True)


async def _run(bed: Mattress, link: Link, continue_if_occupied: bool) -> JsonObjectType:
    result: JsonObjectType = {}
    unanswered: list[str] = []
    try:
        async with asyncio.timeout(app.CHECK_START):
            if await _questions(bed, link, continue_if_occupied, result):
                return result
    except TimeoutError as err:
        # MLS Sleep and 瑞梦思Sleep go on to the measurements. Smart Bed waits forever.
        if not bed.app.full_check:
            raise invalid("heka_reply") from err
        unanswered.append("questions")
    for (request, pushed, length), limit in zip(_MEASUREMENTS, app.CHECK_LIMITS, strict=True):
        link.clear()
        await bed.send(link, wire.control(request))
        try:
            reply = await bed.wait(
                link,
                lambda data, head=pushed, size=length: (
                    data[:3] == head and len(data) >= 3 + size
                ),
                limit,
            )
        except TimeoutError:
            unanswered.append(
                {wire.AIRFLOW: "airflow", wire.NOISE: "sensor_noise", wire.PUMPS: "pumps"}[request]
            )
            continue
        payload = reply[3:]
        if request == wire.AIRFLOW:
            result |= {
                "inflate_faults": [*wire.bits(payload[0])],
                "deflate_faults": [*wire.bits(payload[1])],
                "inflate_speeds": [*payload[2:8]],
                "deflate_speeds": [*payload[8:14]],
            }
        elif request == wire.NOISE:
            result |= {
                "sensor_noise_fault": payload[0] > 0,
                "leak_fault": payload[1] > 0,
                "leak_values": [*payload[2:8]],
            }
        else:
            # The app expects at least six pump bits to be set.
            result |= {
                "pump_fault": payload[0].bit_count() < _ZONES,
                "working_pumps": [*wire.bits(payload[0])],
                "pump_values": [*payload[1:9]],
            }
    result["unanswered"] = [*unanswered]
    return result


async def _questions(
    bed: Mattress, link: Link, continue_if_occupied: bool, result: JsonObjectType
) -> bool:
    """Return True when a temperature warning ends the check."""

    async def ask(data: bytes, length: int = 1) -> bytes:
        # The caller's limit covers the whole part, so it always ends first.
        return await bed.ask(link, data, length=length, timeout=app.CHECK_START + 1)

    await ask(wire.control(wire.CHECK, 1), 0)
    occupied = (await ask(wire.control(wire.OCCUPANCY)))[0] == 1
    result["bed_occupied"] = occupied
    if occupied and not continue_if_occupied:
        raise invalid("heka_occupied")
    while (await ask(wire.short(wire.SENSORS)))[0] != 1:
        continue
    temperature = await ask(wire.control(wire.TEMPERATURE), 3)
    result["temperature_warning"] = temperature[0] > 0
    if temperature[0] > 0:
        return True
    result["temperature_value"] = wire.two_bytes(temperature[1:3])
    bed.expect_mode(bed.role.side)
    mode = (await ask(wire.control(wire.MODE_READ, bed.role.side)))[0]
    result["mode"] = app.MODES[mode] if mode < len(app.MODES) else "other"
    result["sides_connected"] = (await ask(wire.control(wire.SIDE_LINK)))[0] != 0
    if bed.app.full_check:
        for head, first, second in (
            (wire.SENSOR_HISTORY, "blockage", "sensor_failure"),
            (wire.AIRFLOW_HISTORY, "inflate_failure", "deflate_failure"),
        ):
            data = await ask(wire.control(head), 14)
            result |= {
                f"{first}_history": [*wire.bits(data[0])],
                f"{second}_history": [*wire.bits(data[1])],
                f"{first}_counts": [*data[2:8]],
                f"{second}_counts": [*data[8:14]],
            }
        locks = await ask(wire.control(wire.LOCK_HISTORY), 12)
        result |= {"lock_values": [*locks[:6]], "lock_times": [*locks[6:12]]}
    return False
