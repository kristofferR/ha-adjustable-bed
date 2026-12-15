"""Private, per-connection mobile sleep records and the two history waiters."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import date, timedelta

from homeassistant.util.json import JsonObjectType

from ...errors import invalid


def stamp(day: date, unit: str) -> int:
    return int(day.strftime({"D": "%Y%m%d", "M": "%Y%m", "Y": "%Y"}[unit]))


def keys(today: date, unit: str, first: int) -> list[int]:
    """Newest first, through the inclusive DS boundary (at most two count digits)."""
    result = []
    current = today
    for _ in range(100):
        key = stamp(current, unit)
        if key < first or len(str(key)) != len(str(first)):
            break
        result.append(key)
        if key == first:
            return result
        if unit != "D":
            current = current.replace(day=1, month=1 if unit == "Y" else current.month)
        current -= timedelta(days=1)
    return []


@dataclass(slots=True)
class Row:
    values: tuple[int, ...] | None = None
    average: int = 0
    updated: date | None = None


@dataclass(slots=True)
class History:
    """Worker receipt and completion of a selected list row are distinct events."""

    side: str = "L"
    unit: str = "D"
    listening: bool = False
    rows: dict[int, Row] = field(default_factory=dict)
    cache: dict[tuple[str, int], Row] = field(default_factory=dict)
    pending: int | None = None
    received: asyncio.Event = field(default_factory=asyncio.Event)
    extra: list[int] = field(default_factory=list)

    def select(self, side: str, unit: str, today: date) -> bool:
        if (self.side, self.unit) == (side, unit) and self.rows:
            self._populate(today, next(reversed(self.rows)))
            if self.rows:
                return False
        self.deselect()
        self.side, self.unit = side, unit
        self.listening = True
        return True

    def deselect(self) -> None:
        self.listening = False
        self.rows.clear()
        self.extra.clear()
        self.pending = None

    def first(self, side: str, first: int, today: date) -> None:
        if self.listening:
            self.listening = False
            if self.side == side:
                self._populate(today, first)

    def _populate(self, today: date, first: int) -> None:
        self.rows = {
            k: self.cache.setdefault((self.side, k), Row()) for k in keys(today, self.unit, first)
        }

    def batch(self, today: date, *, use_updated: bool) -> list[int]:
        parents = dict.fromkeys(
            k // 100 for k, r in self.rows.items() if k > 100000 and not r.average
        )
        requests = []
        for i, (key, row) in enumerate(self.rows.items()):
            # Auto Pilot compares the saved timestamp, even after the date rolls over.
            if (
                i == 0
                or row.updated is None
                or stamp(row.updated if use_updated else today, self.unit) <= key
            ):
                requests.append(key)
        return [*requests, *parents]

    def accept(self, side: str, data: tuple[int, ...], today: date) -> None:
        if side != self.side:
            return
        key = data[0]
        if row := self.rows.get(key):
            row.values, row.updated = data[1:], today
            if self.pending == key:
                self.pending = None
                self.received.set()
            elif key > 100000 and not row.average and key // 100 not in self.extra:
                self.extra.append(key // 100)
        elif self.unit != "Y":
            for child, row in self.rows.items():
                if child // 100 == key:
                    row.average = data[1]

    def response(self, target: date | None, *, rate_sleep: bool = False) -> JsonObjectType:
        if not self.rows:
            raise invalid("smartlife_history")
        chosen = stamp(target, self.unit) if target else None
        if chosen is not None and chosen not in self.rows:
            raise invalid("smartlife_history")
        return {
            "first": next(reversed(self.rows)),
            "records": [
                {
                    "date": k,
                    "quality": row.values[0],
                    "deep": row.values[1],
                    "light": row.values[2],
                    "toss": row.values[3],
                    "average": row.average,
                    **(
                        {
                            "rating": "good"
                            if row.values[0] >= 60
                            else "poor"
                            if any(v > 0 for v in row.values)
                            else "no_data"
                        }
                        if rate_sleep
                        else {}
                    ),
                }
                for k, row in self.rows.items()
                if row.values and (chosen is None or k == chosen)
            ],
        }
