"""Exclusive mattress clock, stored records and bounded live sessions."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from typing import TYPE_CHECKING

from homeassistant.util import dt as dt_util

from ...codec import heka as wire
from ...codec import heka_report as report
from ...errors import invalid
from ...profiles.heka import binding_address

if TYPE_CHECKING:
    from .controller import Mattress
    from .transport import Link


async def reset_clock(bed: Mattress, link: Link, *, monitoring: bool = False) -> None:
    for _ in range(3):
        link.clear()
        await bed.send(link, report.clock(dt_util.now()))
        try:
            reply = await bed.wait(
                link,
                lambda data: (
                    data.startswith(b"\xea\xea\x02")
                    and report.valid(data, 4)
                    and (not monitoring or len(data) == 5)
                ),
                1,
            )
        except TimeoutError:
            continue
        if len(reply) != 5 or reply[3] != 1:
            break
        bed.clock_anomaly = False
        return
    raise invalid("heka_clock")


async def bind(bed: Mattress, link: Link) -> None:
    """Bind the selected mattress only. No companion IDs or accounts on this link."""
    if binding_address(link.client.address) != binding_address(bed.address):
        raise invalid("heka_binding")
    async with asyncio.timeout(35):
        status = await bed.request(
            link,
            wire.frame(wire.ACTIVATION, 0),
            attempts=3,
            timeout=3,
            accept=lambda d: len(d) >= 4 and d[3] <= 3,
        )
        if status[3] != 1:
            raise invalid("heka_binding")
        if bed.firmware is None:
            await bed.request(
                link,
                wire.frame(wire.VERSION, bed.profile.version_side),
                attempts=3,
                timeout=3,
                accept=lambda d: len(d) >= 6 and d[3] != 0,
            )
        if not bed.supports_clock_sync:
            raise invalid("heka_binding")
        await reset_clock(bed, link)


async def check_clock(bed: Mattress, link: Link) -> bool:
    frame = await bed.request(
        link,
        report.frame(report.READ_CLOCK),
        attempts=3,
        timeout=3,
        delay=0.2,
        accept=lambda d: report.clock_time(d) is not None,
    )
    when = report.clock_time(frame)
    assert when is not None
    bed.clock_anomaly = abs((dt_util.now().replace(tzinfo=None) - when).total_seconds()) >= 3600
    return not bed.clock_anomaly


async def read(bed: Mattress, link: Link, allow_invalid: bool) -> list[report.Record]:
    if not bed.clock_anomaly:
        await check_clock(bed, link)
    if bed.clock_anomaly and not allow_invalid:
        raise invalid("heka_clock")
    bounds = await bed.request(
        link,
        report.frame(report.BOUNDS),
        attempts=3,
        timeout=3,
        delay=0.2,
        accept=lambda d: len(d) >= 4,
    )
    try:
        segments = report.segments(bounds)
    except ValueError as err:
        raise invalid("heka_reply") from err
    seen: set[int] = set()
    result: list[report.Record] = []
    for segment in segments:
        records = report.Records()
        for address in segment:
            if address in seen:
                raise invalid("heka_reply")
            seen.add(address)
            for _ in range(4):
                page = await bed.request(
                    link,
                    report.page(address),
                    attempts=3,
                    timeout=3,
                    accept=lambda d: len(d) >= 4,
                )
                if report.valid(page, 20):
                    break
            else:
                raise invalid("heka_reply")
            size = min(segment.stop - address, 16)
            result.extend(records.decode(page[3 : 3 + size].ljust(16, b"\xff")))
    return result


async def clear(bed: Mattress, link: Link, calibrate: bool) -> None:
    if calibrate:
        await bed.send(link, report.clock(dt_util.now()))
    # The continuation depends only on completion of the previous GATT write.
    await bed.send(link, report.frame(report.ERASE))


async def monitor(bed: Mattress, link: Link, count: int) -> list[report.Sample]:
    await reset_clock(bed, link, monitoring=True)
    enabling = False

    def submitted() -> None:
        nonlocal enabling
        enabling = True

    async def disable() -> None:
        if not enabling or not bed.owns(link):
            return
        link.clear()
        await bed.send(link, report.frame(report.STREAM, 0), cleanup=True, track=False)
        with suppress(TimeoutError):
            await bed.wait(link, lambda d: report.switched(d, False), 2, cleanup=True)

    samples: list[report.Sample] = []
    async with bed.releasing(disable):
        link.clear()
        await bed.send(link, report.frame(report.STREAM, 1), on_submit=submitted)
        incoming = await bed.wait(
            link,
            lambda d: (
                report.switched(d, True) or d == report.LISTEN or report.sample(d) is not None
            ),
            3,
        )
        while len(samples) < count:
            if sample := report.sample(incoming):
                samples.append(sample)
                if len(samples) == count:
                    break
            incoming = await bed.wait(link, lambda d: report.sample(d) is not None, 10)
    return samples
