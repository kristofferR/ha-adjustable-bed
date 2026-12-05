"""Bounded reads and report grouping for meise.motion's local history."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta
from itertools import pairwise
from typing import Final

from homeassistant.util import dt as dt_util
from homeassistant.util.json import JsonValueType

from ...errors import invalid
from ..mline.history import Record, decoded_records, grouped

IDLE_SECONDS: Final = 1.0
TRANSFER_SECONDS: Final = 30.0
RECORD_LIMIT: Final = 8192
AGE_SECONDS: Final = timedelta(days=365).total_seconds()
MIN_REPORT_SECONDS: Final = 600


def _sample(row: Record) -> dict[str, JsonValueType]:
    sleep_state = row.raw[6] & 15
    return {
        "time": row.time.isoformat(),
        "heart": row.raw[3],
        "breath": row.raw[4],
        "state": row.raw[5],
        "sleep_state": sleep_state if sleep_state in (1, 2, 3, 4) else 0,
    }


def _reports(rows: list[Record]) -> list[JsonValueType]:
    reports: list[JsonValueType] = []
    for group in grouped(rows):
        if not group or group[-1].time.timestamp() - group[0].time.timestamp() < MIN_REPORT_SECONDS:
            continue
        samples: list[JsonValueType] = [_sample(group[0])]
        for previous, current in pairwise(group):
            stamp = previous.time.timestamp()
            if current.time.timestamp() - stamp == 120:
                interpolated = _sample(previous)
                interpolated.update(
                    time=datetime.fromtimestamp(stamp + 60, previous.time.tzinfo).isoformat(),
                    heart=(previous.raw[3] + current.raw[3]) // 2,
                    breath=(previous.raw[4] + current.raw[4]) // 2,
                )
                samples.append(interpolated)
            samples.append(_sample(current))
        reports.append({
            "start": group[0].time.isoformat(),
            "end": group[-1].time.isoformat(),
            "records": samples,
        })
    return reports


class HistoryRead:
    def __init__(self) -> None:
        self.activity = asyncio.Event()
        self.rows: list[Record] = []
        self.has_reply = False
        self.overflow = False
        self._accepting = True
        self._now = dt_util.now()
        self._started = asyncio.get_running_loop().time()
        self._idle_at = self._started + IDLE_SECONDS
        self._cutoff = self._now.timestamp() - AGE_SECONDS

    def feed(self, data: bytes) -> None:
        if self.overflow or not self._accepting:
            return
        self.has_reply = True
        self._idle_at = asyncio.get_running_loop().time() + IDLE_SECONDS
        for row in decoded_records(data, self._now.tzinfo):
            if row.time.timestamp() >= self._cutoff:
                if len(self.rows) == RECORD_LIMIT:
                    self.overflow = True
                    break
                self.rows.append(row)
        self.activity.set()

    def response(self) -> dict[str, JsonValueType]:
        return {
            "received": self.has_reply,
            "records": [_sample(row) for row in self.rows],
            "reports": _reports(self.rows),
        }

    async def collect(self, require_link: Callable[[], None], cancel: asyncio.Event) -> None:
        loop = asyncio.get_running_loop()
        deadline = self._started + TRANSFER_SECONDS
        cancelled = asyncio.create_task(cancel.wait())
        try:
            while True:
                require_link()
                if cancel.is_set():
                    raise invalid("meise_motion_history_cancelled")
                if self.overflow:
                    raise invalid("meise_motion_history_overflow")
                now = loop.time()
                if now >= self._idle_at and self._idle_at <= deadline:
                    return
                if now >= deadline:
                    raise invalid("meise_motion_history_timeout")
                self.activity.clear()
                activity = asyncio.create_task(self.activity.wait())
                try:
                    await asyncio.wait(
                        (activity, cancelled),
                        timeout=min(self._idle_at, deadline) - now,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                finally:
                    activity.cancel()
                    await asyncio.gather(activity, return_exceptions=True)
        finally:
            self._accepting = False
            cancelled.cancel()
            await asyncio.gather(cancelled, return_exceptions=True)
