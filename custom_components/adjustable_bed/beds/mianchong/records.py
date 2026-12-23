"""What the bed base stores: five wake-up alarms and its nights of sleep data.

Both are private. They leave the controller only in an action's response.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import replace

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util
from homeassistant.util.json import JsonArrayType, JsonObjectType

from ...alarm import ALARM_WRITE_ADMISSION, WEEKDAYS, AlarmCapability, AlarmRequest
from ...codec import mianchong as codec
from ...command_scheduler import note_frame_skipped
from ...errors import failed, invalid
from ...profiles import mianchong as app
from .base_bed import BedBase
from .link import Link

# The date a bed reports before its clock was set. The app reads it as today.
_NO_DATE = "1970-01-01"


class MianchongBed(BedBase):
    """The bed base with its stored records."""

    @property
    def alarm_capability(self) -> AlarmCapability:
        return AlarmCapability(
            weekdays=True, slots=codec.ALARM_SLOTS, requires_slot=True,
            writes_disabled_schedule=True,
        )

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if (alarm.enabled or alarm.time_provided) and not alarm.weekdays:
            raise invalid("mianchong_alarm_days")

    async def _alarms(self, link: Link) -> list[codec.Alarm]:
        """Read the table. Every change rewrites all of it, so an unknown one stops here."""
        reply = await self.ask(
            link, codec.frame(codec.ALARM_READ), (codec.ALARM_READ, None),
            attempts=app.STOP_ATTEMPTS,
        )
        alarms = codec.alarms(reply.payload) if reply else None
        if alarms is None:
            note_frame_skipped()
            raise self.silent()
        return alarms

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        """Set one alarm and send the others back as the bed reported them."""
        self.validate_alarm(alarm)
        link = self.live()
        alarms = await self._alarms(link)
        index = alarm.slot - 1
        if alarm.enabled or alarm.time_provided:
            changed = codec.Alarm(alarm.enabled, alarm.hour, alarm.minute, alarm.weekdays)
            if index > len(alarms):
                note_frame_skipped()
                raise invalid("mianchong_alarm_next", slot=len(alarms) + 1)
            if any(
                (other.hour, other.minute) == (changed.hour, changed.minute)
                for number, other in enumerate(alarms) if number != index
            ):
                note_frame_skipped()
                raise invalid("mianchong_alarm_time")
            alarms[index : index + 1] = [changed]
        else:
            alarms[index] = replace(self._alarm(alarms, alarm.slot), enabled=False)
        await self._save(link, alarms)

    @staticmethod
    def _alarm(alarms: list[codec.Alarm], slot: int) -> codec.Alarm:
        if not 1 <= slot <= len(alarms):
            note_frame_skipped()
            raise invalid("mianchong_alarm_missing", slot=slot)
        return alarms[slot - 1]

    async def switch_alarm(self, slot: int, enabled: bool) -> None:
        link = self.live()
        alarms = await self._alarms(link)
        alarms[slot - 1] = replace(self._alarm(alarms, slot), enabled=enabled)
        await self._save(link, alarms)

    async def delete_alarm(self, slot: int) -> None:
        """Remove one alarm. The ones after it move up a number, as in the app."""
        link = self.live()
        alarms = await self._alarms(link)
        self._alarm(alarms, slot)
        del alarms[slot - 1]
        await self._save(link, alarms)

    async def _save(self, link: Link, alarms: list[codec.Alarm]) -> None:
        admit = ALARM_WRITE_ADMISSION.get()
        reply = await self.ask(
            link, codec.save_alarms(alarms), (codec.ALARM_SAVE, None),
            attempts=app.ALARM_ATTEMPTS, wait=app.ALARM_INTERVAL, track=True, before_write=admit,
        )
        if self._coordinator.cancel_command.is_set():
            return
        if reply is None or reply.payload[:1] != b"\x01":
            raise failed("mianchong_not_saved", device_name=self._coordinator.name)
        await self._alarms(link)
        await self._finish_preset(link)

    async def alarm_list(self) -> JsonObjectType:
        link = self.live()
        rows: JsonArrayType = [
            {
                "slot": slot,
                "enabled": alarm.enabled,
                "time": f"{alarm.hour:02d}:{alarm.minute:02d}",
                "weekdays": [WEEKDAYS[day] for day in alarm.weekdays],
            }
            for slot, alarm in enumerate(await self._alarms(link), 1)
        ]
        await self._finish_preset(link)
        return {"alarms": rows}

    # Stored nights

    async def sleep_history(self) -> JsonObjectType:
        """Read every stored day.

        The app then tells the bed that its server has the data. Home Assistant never
        does, so the app still gets everything.
        """
        link = self.live()
        days: dict[str, JsonObjectType] = {}
        for date, stages, snoring in await self._records(
            link, codec.SLEEP_START, codec.SLEEP_DAY, codec.SLEEP_TODAY
        ):
            days[date] = {
                "date": date, "stage_codes": list(stages), "snoring": list(snoring),
            }
        if app.stores_rates(link.firmware):
            for date, heart, breathing in await self._records(
                link, codec.RATES_START, codec.RATES_DAY, codec.RATES_TODAY
            ):
                if date in days:
                    days[date] |= {
                        "heart_rate": list(heart), "breathing_rate": list(breathing),
                    }
        await self._finish_preset(link)
        nights: JsonArrayType = [days[date] for date in sorted(days)]
        return {"days": nights}

    async def _records(
        self, link: Link, start: int, day: int, today: int
    ) -> list[tuple[str, bytes, bytes]]:
        found = []
        reply = await self._get(link, start, b"")
        if reply.payload[:1] == b"\x00":
            for number in range(256):
                record = await self._record(
                    link, day, lambda part, n=number: bytes((n, part)), codec.day_packet
                )
                if not record:
                    break
                found.append(record)
        found.append(await self._record(link, today, lambda part: bytes((part,)), codec.today_packet))
        now = dt_util.now().date().isoformat()
        return [
            (now if night[0] == _NO_DATE else night[0], *night[1:])
            for record in found if (night := codec.night(record))
        ]

    async def _record(
        self,
        link: Link,
        command: int,
        address: Callable[[int], bytes],
        read: Callable[[bytes], codec.Packet | None],
    ) -> bytes:
        """Collect the parts of one day. No parts means that there is no such day."""
        record = b""
        part, count = 0, 1
        while part < count:
            # Never asked twice: a late first answer would pass for the next part.
            reply = await self._get(link, command, address(part), once=True)
            packet = read(reply.payload)
            if packet is None or packet.part not in (None, part):
                raise failed("mianchong_history", device_name=self._coordinator.name)
            count = packet.count
            record += packet.data
            part += 1
        return record

    async def _get(
        self, link: Link, command: int, payload: bytes, *, once: bool = False
    ) -> codec.Message:
        for _ in range(1 if once else app.ATTEMPTS):
            await self.guard_preset(link)
            limit = asyncio.timeout_at(self.preset_deadline)
            try:
                async with limit:
                    reply = await self.ask(
                        link, codec.frame(command, payload), (command, None),
                        wait=app.PART_REPLY if once else app.REPLY,
                    )
            except (BleakError, OSError):
                if not limit.expired():
                    raise
                reply = None
            if reply is not None:
                return reply
            if self._coordinator.cancel_command.is_set():
                break
        await self.guard_preset(link)
        raise self.silent()
