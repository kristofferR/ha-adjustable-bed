"""One bounded read of meise.motion's raw local history records."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import timedelta
from typing import Final

from homeassistant.util import dt as dt_util

from ...errors import invalid
from ..mline.history import Record, decoded_records

IDLE_SECONDS: Final = 1.0
TRANSFER_SECONDS: Final = 30.0
RECORD_LIMIT: Final = 8192
AGE_SECONDS: Final = timedelta(days=365).total_seconds()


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
