"""Soft alarms and the hourly toss-and-turn history the bed stores.

Both are private. They leave the controller only in an action's response.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import date, time

from homeassistant.util.json import JsonArrayType, JsonObjectType

from ...alarm import ALARM_WRITE_ADMISSION, WEEKDAYS, AlarmCapability, AlarmRequest
from ...codec import king_care as wire
from ...codec.smartlife import Alarm
from ...command_scheduler import note_frame_skipped
from ...errors import BedCommandTimedOutError, invalid
from ...profiles import king_care as app
from . import state
from .link import KingCareLink, Link

SIDES = {"left": "L", "right": "R", "both": "C"}


class KingCareRecords(KingCareLink):
    async def ready(self) -> Link:
        """The live link, unless the bed says that it is busy. Stops never wait for this."""
        link = self.link
        if link.busy:
            await self.ask(link, wire.BUSY, "SR", attempts=app.REPLY_ATTEMPTS)
            if link.busy:
                note_frame_skipped()
                raise invalid("king_care_busy")
        return link

    async def target(self, side: str) -> Link:
        """The live link, once the bed reports that this side can be controlled now."""
        link = await self.ready()
        if not self.model.single:
            await self.ask(link, wire.MODE, "OS", attempts=app.REPLY_ATTEMPTS, required=True)
        if side not in tuple(self.model.sides) or not self.available(side):
            note_frame_skipped()
            raise invalid("king_care_side")
        return link

    def available(self, side: str) -> bool:
        """Both sides together and each side alone exclude each other."""
        if self.model.single:
            return side == "L"
        combined = self._coordinator.controller_state.get(state.COMBINED)
        return combined is None or combined == (side == "C")

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        return AlarmCapability(
            weekdays=True, mattress_sides=() if self.model.single else tuple(SIDES)
        )

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        # set_alarm only adds a row. Changing or deleting one names its number.
        if not alarm.enabled or not alarm.time_provided:
            raise invalid("king_care_alarm_add")
        if not self.model.single and alarm.mattress_side not in SIDES:
            raise invalid("king_care_alarm_side")
        self._check_schedule(time(alarm.hour, alarm.minute), alarm.weekdays)

    @staticmethod
    def _check_schedule(at: time, days: tuple[int, ...]) -> None:
        if not days or at.minute % app.ALARM_MINUTE_STEP:
            raise invalid("king_care_alarm_schedule", step=app.ALARM_MINUTE_STEP)

    @staticmethod
    def _check_overlap(alarm: Alarm, alarms: dict[int, Alarm]) -> None:
        if any(
            other.index != alarm.index
            and other.side == alarm.side
            and other.at == alarm.at
            and set(other.days) & set(alarm.days)
            for other in alarms.values()
        ):
            raise invalid("king_care_alarm_overlap")

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        side = "L" if self.model.single else SIDES[str(alarm.mattress_side)]
        link = await self.target(side)
        alarms = await self.list_alarms(link)
        slot = next((i for i in range(1, app.ALARM_SLOTS + 1) if i not in alarms), None)
        if slot is None:
            raise invalid("king_care_alarm_full", slots=app.ALARM_SLOTS)
        added = Alarm(side, slot, True, time(alarm.hour, alarm.minute), alarm.weekdays)
        self._check_overlap(added, alarms)
        await self._write_alarm(link, alarms, wire.write_alarm(added))

    async def alarm_list(self) -> JsonObjectType:
        names = {letter: name for name, letter in SIDES.items()}
        rows: JsonArrayType = []
        for _slot, alarm in sorted((await self.list_alarms(self.link)).items()):
            row: JsonObjectType = {
                "slot": alarm.index,
                "enabled": alarm.enabled,
                "time": alarm.at.strftime("%H:%M"),
                "weekdays": [WEEKDAYS[day] for day in alarm.days],
            }
            if not self.model.single:
                row["mattress_side"] = names[alarm.side]
            rows.append(row)
        return {"alarms": rows}

    async def change_alarm(
        self,
        action: str,
        slot: int,
        *,
        enabled: bool | None = None,
        at: time | None = None,
        days: tuple[int, ...] | None = None,
    ) -> None:
        link = self.link
        alarms = await self.list_alarms(link)
        alarm = alarms.get(slot)
        if alarm is None:
            raise invalid("king_care_alarm_missing", slot=slot)
        if self.model.single:
            alarm = replace(alarm, side="L")
        if action == "delete":
            await self._write_alarm(link, alarms, self._delete_request(alarm))
            return
        if action == "toggle":
            if enabled is None or at is not None or days is not None:
                raise invalid("king_care_alarm_enabled")
            if enabled == alarm.enabled:
                note_frame_skipped()
                return
        elif at is None and days is None and enabled is None:
            raise invalid("king_care_alarm_nothing")
        changed = replace(
            alarm,
            enabled=alarm.enabled if enabled is None else enabled,
            at=alarm.at if at is None else at,
            days=alarm.days if days is None else days,
        )
        if action == "edit":
            self._check_schedule(changed.at, changed.days)
            self._check_overlap(changed, alarms)
        await self._write_alarm(link, alarms, wire.write_alarm(changed))

    @staticmethod
    def _delete_request(alarm: Alarm) -> wire.Request:
        return wire.delete_alarm(alarm)

    async def _write_alarm(
        self, link: Link, alarms: dict[int, Alarm], request: wire.Request
    ) -> None:
        def check() -> None:
            if (admit := ALARM_WRITE_ADMISSION.get()) is not None:
                admit()
            # A newer list may hold another alarm in this slot.
            if link.alarms is not alarms or link.incoming is not None:
                note_frame_skipped()
                raise invalid("king_care_alarm_list")

        await self.send(link, request, before_write=check)
        await self.list_alarms(link)

    async def sleep_history(
        self, start: date | None = None, end: date | None = None
    ) -> JsonObjectType:
        """Read the stored days. Never erase the store, whatever dates it reports."""
        link = self.link
        stored = await self.ask(
            link, wire.DATES, "DS", attempts=app.REPLY_ATTEMPTS, required=False
        )
        if (
            not isinstance(stored, tuple)
            or not isinstance(stored[0], date)
            or not isinstance(stored[1], date)
        ):
            raise invalid("king_care_history_empty")
        first, last = stored[0], stored[1]
        start, end = max(start or first, first), min(end or last, last)
        if start > end:
            raise invalid(
                "king_care_history_range", first=first.isoformat(), last=last.isoformat()
            )
        result: JsonObjectType = {"first": first.isoformat(), "last": last.isoformat()}
        for side in self.model.sleepers:
            days = await self._turns(link, side, start, end)
            result["days" if self.model.single else app.SIDES[side]] = days
        return result

    async def _turns(self, link: Link, side: str, start: date, end: date) -> JsonArrayType:
        turns = link.turns = wire.TurnStream(side, start, end)
        link.finished.clear()
        try:
            await self.send(link, wire.turns(side, start, end), track=False)
            async with asyncio.timeout(app.HISTORY_SECONDS):
                await link.finished.wait()
            self._check(link)
        except TimeoutError:
            raise BedCommandTimedOutError from None
        finally:
            link.turns = None
        return [
            {
                "date": day.isoformat(),
                "hours": list(samples),
                "total": sum(samples) if day in turns.complete else None,
            }
            for day, samples in sorted(turns.records.items())
        ]
