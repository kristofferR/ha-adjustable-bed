"""Bed records. Expose personal schedules and sleep data only in action responses."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import date, time, timedelta

from homeassistant.util import dt as dt_util
from homeassistant.util.json import JsonArrayType, JsonObjectType

from ...alarm import ALARM_WRITE_ADMISSION, WEEKDAYS, AlarmCapability, AlarmRequest
from ...codec import smartlife as wire
from ...command_scheduler import note_frame_skipped
from ...errors import BedCommandTimedOutError, invalid
from ...profiles import smartlife as app
from .link import Link, SmartlifeLink

SIDES = {"left": "L", "right": "R", "both": "C"}


def _same_alarm(a: wire.Alarm, b: wire.Alarm) -> bool:
    return (a.at, a.days, a.enabled) == (b.at, b.days, b.enabled)


def rows(
    records: dict[int, wire.Alarm], cow: bool, *, mobile: bool = False
) -> list[list[wire.Alarm]]:
    """Match the list's left/right fields, including its aliased combined record."""
    result: list[list[wire.Alarm]] = []
    for a in sorted(records.values(), key=lambda a: (a.at, a.side, a.index)):
        if not cow and not mobile and a.side == "R":
            left = next(
                (g for g in result if len(g) == 1 and g[0].side == "L" and _same_alarm(g[0], a)),
                None,
            )
            if left:
                left.append(a)
                continue
        result.append([a, a] if cow and a.side == "C" else [a])
    return result


class SmartlifeRecords(SmartlifeLink):
    @property
    def alarm_capability(self) -> AlarmCapability:
        # set_alarm adds a row. Replacing or deleting an existing record requires
        # confirmation and the selected row's current physical side and index.
        if self.profile.mobile:
            return AlarmCapability(
                weekdays=True, mattress_sides=tuple(app.SIDES[s] for s in self.profile.sides)
            )
        return AlarmCapability(
            weekdays=True, mattress_sides=("left", "right", "both"), time_to_turn_off=True
        )

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if self.profile.mobile and (
            not alarm.enabled or alarm.mattress_side not in self.alarm_capability.mattress_sides
        ):
            raise invalid("smartlife_alarm")
        if alarm.mattress_side not in SIDES or not alarm.time_provided or alarm.slot_provided:
            raise invalid("smartlife_alarm")

    async def active_sides(self, link: Link) -> str:
        if self.profile.cow:
            await self.request(link, wire.MODE)
        return self.profile.sides if self.profile.mobile else link.active

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        link = self.link
        active = await self.active_sides(link)
        sides = active if alarm.mattress_side == "both" else SIDES[str(alarm.mattress_side)]
        if any(side not in active for side in sides):
            raise invalid("smartlife_side")
        records = await self.refresh_list(link)
        occupied = set(records)
        changes = []
        for side in sides:
            if self.profile.mobile or self.profile.cow:
                limit = 19 if self.profile.mobile else 5
                index = next((i for i in range(1, limit + 1) if i not in occupied), 0)
            else:
                index = max(occupied, default=0) + 1
            if not 1 <= index <= 99 or (self.profile.cow and len(occupied) >= 5):
                raise invalid("smartlife_alarm")
            occupied.add(index)
            a = wire.Alarm(
                side, index, alarm.enabled, time(alarm.hour, alarm.minute), alarm.weekdays
            )
            changes.append(a)
        await self._change(link, records, changes, "add")

    async def alarm_list(self) -> JsonObjectType:
        groups = rows(
            await self.refresh_list(self.link), self.profile.cow, mobile=self.profile.mobile
        )
        return {
            "alarms": [
                {
                    "slots": [*sorted({r.index for r in group})],
                    "mattress_side": "both" if len(group) == 2 else app.SIDES[group[0].side],
                    "enabled": group[0].enabled,
                    "time": group[0].at.strftime("%H:%M"),
                    "weekdays": [WEEKDAYS[d] for d in group[0].days],
                }
                for group in groups
                if group[0].side in self.profile.sides
            ]
        }

    async def change_alarm(
        self,
        action: str,
        slot: int,
        side: str,
        enabled: bool | None,
        at: time | None,
        days: tuple[int, ...],
        keep_side: str | None = None,
    ) -> None:
        link = self.link
        if self.profile.mobile and (
            side not in tuple(self.profile.sides) or keep_side is not None or not 1 <= slot <= 19
        ):
            raise invalid("smartlife_alarm")
        if keep_side is not None and action != "edit":
            raise invalid("smartlife_alarm")
        if action == "edit":
            await self.active_sides(link)
        records = await self.refresh_list(link)
        group = next(
            (
                g
                for g in rows(records, self.profile.cow, mobile=self.profile.mobile)
                if any(a.index == slot for a in g)
            ),
            None,
        )
        if not group or ("C" if len(group) == 2 else group[0].side) != side:
            raise invalid("smartlife_alarm")
        if action == "toggle":
            if enabled is None:
                raise invalid("smartlife_alarm")
            if enabled == group[0].enabled:
                note_frame_skipped()
                return
            group = [replace(a, enabled=bool(enabled)) for a in group]
        elif action == "edit":
            if self.profile.mobile:
                if enabled is not None and enabled != group[0].enabled:
                    raise invalid("smartlife_alarm")
                enabled = group[0].enabled
            if at is None or enabled is None:
                raise invalid("smartlife_alarm")
            if keep_side is not None and (
                keep_side not in ("L", "R") or {a.side for a in group} != {"L", "R"}
            ):
                raise invalid("smartlife_alarm")
            group = [replace(a, enabled=enabled, at=at, days=days) for a in group]
        elif action != "delete":
            raise invalid("smartlife_alarm")
        await self._change(link, records, group, action, keep_side)

    async def _change(
        self,
        link: Link,
        records: dict[int, wire.Alarm],
        changes: list[wire.Alarm],
        action: str,
        keep_side: str | None = None,
    ) -> None:
        # Validate the whole group before editing or deleting its first slot.
        if not self.profile.mobile and action != "delete":
            for change in changes:
                if keep_side is not None and change.side != keep_side:
                    continue
                if any(
                    other.index != change.index
                    and other.side == change.side
                    and _same_alarm(other, change)
                    for other in records.values()
                ):
                    raise invalid("smartlife_alarm")

        def check() -> None:
            if (admit := ALARM_WRITE_ADMISSION.get()) is not None:
                admit()
            if link.alarms is not records or link.incoming is not None:
                note_frame_skipped()
                raise invalid("smartlife_alarm")

        if self.profile.mobile:
            (record,) = changes
            request = wire.mobile_delete(record.index) if action == "delete" else record.write()
            await self.request(link, request, track=True, before_write=check)
            if action == "toggle":
                if link.alarms is records:
                    records[record.index] = record
            else:
                await self.refresh_list(link)
            return

        deleted: set[int] = set()
        for record in changes:
            if record.index not in deleted:
                remove = action == "delete" or (keep_side is not None and record.side != keep_side)
                if remove:
                    # A removal must echo the slot before the edit, even when its time changes.
                    record = records[record.index]
                    deleted.add(record.index)
                await self.request(
                    link, record.write(delete=remove), track=True, before_write=check
                )
            if action != "edit" or not link.combined:
                await asyncio.sleep(app.ALARM_DELAY)
        await self.refresh_list(link)

    async def overview(self) -> JsonObjectType:
        """The standard app's statistics refresh, without a phone database."""
        link = self.link
        today = dt_util.now().date()
        result: JsonObjectType = {"today": await self._summaries(link, today, False, pace=True)}
        count = await self.request(link, wire.coverage(False))
        if not isinstance(count, int):
            raise invalid("smartlife_history")
        result["week"] = [
            await self._summaries(link, today - timedelta(days=i), False)
            for i in range(1, min(count, 7) + 1)
        ]
        previous = today.replace(day=1) - timedelta(days=1)
        result["month"] = await self._summaries(link, previous, True, pace=True)
        return result

    async def summary(self, day: date, month: bool) -> JsonObjectType:
        link = self.link
        now = dt_util.now()
        count = await self.request(link, wire.coverage(month))
        if not isinstance(count, int):
            raise invalid("smartlife_history")
        result: JsonObjectType = {
            "first": wire.first_date(now, month, count).isoformat(),
            "count": count,
        }
        result.update(await self._summaries(link, day, month))
        return result

    async def _summaries(
        self, link: Link, day: date, month: bool, *, pace: bool = False
    ) -> JsonObjectType:
        result: JsonObjectType = {}
        for side in "LR":
            if pace and (month or side == "R"):
                await asyncio.sleep(app.SETTLE_SECONDS)
            record = await self.request(link, wire.summary(side, day, month))
            if not isinstance(record, wire.Summary):
                raise invalid("smartlife_history")
            result[app.SIDES[side]] = {
                "date": record.day.isoformat(),
                "quality": record.quality,
                "deep": record.deep,
                "light": record.light,
                "toss": record.toss,
            }
        return result

    async def read_turns(
        self,
        start: date | None = None,
        end: date | None = None,
        *,
        bounds: tuple[date, date] | None = None,
    ) -> JsonObjectType:
        link = self.link
        if link.turns is not None:
            raise invalid("smartlife_history")
        response = bounds or await self.request(link, wire.DATES)
        if (
            not isinstance(response, tuple)
            or not isinstance(response[0], date)
            or not isinstance(response[1], date)
        ):
            raise invalid("smartlife_history")
        first, last = response[0], response[1]
        start, end = start or first, end or last
        if not first <= start <= end <= last:
            raise invalid("smartlife_history")
        result: JsonObjectType = {"first": first.isoformat(), "last": last.isoformat()}
        if (
            start == first
            and end == last
            and len(link.history) == 2
            and all(batch.start == first and batch.end == last for batch in link.history.values())
        ):
            for side, batch in link.history.items():
                result[app.SIDES[side]] = self._hours(batch)
            link.history.clear()
            return result
        link.history.clear()
        link.bounds = None
        await asyncio.sleep(app.HISTORY_DELAY)
        for side in "LR":
            batch = link.turns = wire.TurnStream(side, start, end)
            link.finished.clear()
            try:
                await self.request(link, wire.turns(side, start, end))
                async with asyncio.timeout(30):
                    await link.finished.wait()
                self._check(link)
            except TimeoutError:
                raise BedCommandTimedOutError from None
            finally:
                link.turns = None
            if bounds is not None:
                link.history[side] = batch
            result[app.SIDES[side]] = self._hours(batch)
        return result

    @staticmethod
    def _hours(batch: wire.TurnStream) -> JsonArrayType:
        return [
            {
                "date": day.isoformat(),
                "hours": list(samples),
                "total": sum(samples) if day in batch.complete else None,
            }
            for day, samples in sorted(batch.records.items())
        ]
