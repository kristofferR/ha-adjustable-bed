"""One-shot target commands and edits of the receiver's reported settings."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import time

from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...controller_state import StateUpdate
from ...errors import invalid
from ...profiles import sensai as app
from . import protocol, state
from .state import Feedback


class Commands(Feedback):
    clock_after_alarm = True

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        await self.write_command(protocol.clock(dt_util.now()))

    async def _change(
        self,
        frame: bytes,
        *updates: StateUpdate,
        pending: int | None = None,
        remember: Callable[[], None] | None = None,
        check: Callable[[], None] | None = None,
    ) -> None:
        link = self._live()
        previous: float | None = None
        deadline: float | None = None

        def submitted() -> None:
            nonlocal previous, deadline
            if check is not None:
                check()
            if pending is not None and deadline is None:
                # An echo can release feedback sooner. Keep a missed echo from
                # hiding all future settings on a persistent connection.
                duration = app.PAD_PENDING if pending == 0xE7 else app.SETTING_PENDING
                previous = self.pending.get(pending)
                deadline = asyncio.get_running_loop().time() + duration
                self.pending[pending] = deadline

        def written() -> None:
            nonlocal deadline
            deadline = None
            if remember is not None:
                remember()

        with self.sent_state(*updates, is_current=lambda: self._owns(link)):
            try:
                await self._send(frame, on_submit=submitted, on_write=written)
            except BaseException:
                # Rejection, cancellation or an echo must not remove a different write's guard.
                if (
                    pending is not None
                    and deadline is not None
                    and self.pending.get(pending) is deadline
                ):
                    if previous is None:
                        self.pending.pop(pending)
                    else:
                        self.pending[pending] = previous
                raise

    async def motor(self, side: app.Side, axis: str, level: float) -> None:
        if side not in self.motor_sides or not app.MOTOR_LEVEL.in_range(level):
            raise invalid("option_unavailable")
        await self._change(protocol.motor(side, axis, round(level)), pending=0x18)

    async def recall(self, side: app.Side, preset: int) -> None:
        if side not in self.motor_sides:
            raise invalid("option_unavailable")
        await self._change(protocol.paired(0x53, side, preset), pending=0x53)

    async def lock(self, enabled: bool) -> None:
        await self._change(protocol.child_lock(enabled), state.LOCK(enabled), pending=0x8D)

    async def air(self, side: app.Side, field: int, value: int, update: StateUpdate) -> None:
        await self._change(
            protocol.air(side, field, value), update, pending=0x68 + app.SIDES.index(side)
        )

    def selected_zones(self, zones: list[str]) -> set[int]:
        if self.volume_format is None:
            raise invalid("sensai_volume")
        available = [f"{side}_{zone}" for side in self.profile.sides for zone in self.profile.zones]
        if not zones or not set(zones).issubset(available):
            raise invalid("sensai_zones")
        return {available.index(zone) for zone in zones}

    async def firmness(self, zones: list[str], value: float) -> None:
        indices = self.selected_zones(zones)
        if self.volume_format is None or value not in app.FIRMNESS.values:
            raise invalid("sensai_zones")
        frame = protocol.firmness(self.volume_format, len(self.profile.zones), indices, int(value))
        await self.write_command(frame)

    async def heat(self, side: app.Side, zone: int, timer: bool, value: float) -> None:
        tile = app.HEAT_ZONES[app.SIDES.index(side)][zone]
        current = self.warmth.get(tile)
        if current is None:
            raise invalid("sensai_warmth")
        temp, minutes = (current[0], round(value)) if timer else (round(value), current[1])
        if not app.TILE_TEMPERATURE.in_range(temp) or not app.TIMER_MINUTES.in_range(minutes):
            raise invalid("option_unavailable")
        link = self._live()
        updated = (temp, minutes)

        def check_settings() -> None:
            # Both fields travel in one write, even when editing only one.
            nonlocal current
            latest = self.warmth.get(tile)
            if latest != current:
                raise invalid("sensai_warmth")
            current = latest

        def remember() -> None:
            if self.warmth.get(tile) is current:
                self.warmth[tile] = updated

        with self.sent_state(
            state.HEAT[zone][side](temp),
            state.MINUTES[zone][side](minutes),
            is_current=lambda: self._owns(link) and self.warmth.get(tile) is updated,
        ):
            await self._send(
                protocol.warmth(tile, temp, minutes),
                on_submit=check_settings,
                on_write=remember,
            )

    async def knead(self, side: app.Side, offset: int, value: int, update: StateUpdate) -> None:
        if offset == 10 and not app.VIBRATION_LEVEL.in_range(value):
            raise invalid("option_unavailable")
        await self._change(
            protocol.knead(side, offset, value, self.gear[side]),
            update,
            pending=0x7E,
            remember=(lambda: self.gear.__setitem__(side, value)) if offset == 10 else None,
        )

    async def pad_climate(self, side: app.Side, power: bool | None, target: float | None) -> None:
        if power is not None and (not power or target is None or not self.pad_enabled.get(side)):
            await self._change(
                protocol.paired(0xE0, side, int(power)),
                state.POWER[side](power),
                pending=0xE7,
                remember=lambda: self.pad_enabled.__setitem__(side, power),
            )
            # Enabling a disabled side sends only E0, with no deferred target.
            return
        if target is None or not app.PAD_TEMPERATURE.in_range(target):
            raise invalid("option_unavailable")
        await self.pad(side, 0xE1, round(target), state.TARGET[side](round(target)))

    async def pad(self, side: app.Side, op: int, value: int, update: StateUpdate) -> None:
        if not self.pad_enabled.get(side):
            raise invalid("sensai_pad_disabled")
        if op == 0xE3 and not app.TIMER_MINUTES.in_range(value):
            raise invalid("option_unavailable")
        frame = protocol.paired(op, side, value) if op == 0xE5 else protocol.pad(op, side, value)
        await self._change(frame, update, pending=0xE7)

    async def intensity(self, side: app.Side, option: str) -> None:
        await self._change(
            protocol.paired(0x75, side, app.INTENSITY.index(option)),
            state.INTENSITY[side](option),
            pending=0x75,
        )

    async def sleep_window(self, side: app.Side, start: time, end: time) -> None:
        if (
            side not in self.profile.sides
            or start.second
            or end.second
            or start.microsecond
            or end.microsecond
        ):
            raise invalid("option_unavailable")
        await self.write_command(protocol.sleep_window(side, start, end))

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if not self.profile.alarms:
            return None
        return AlarmCapability(
            weekdays=True, slots=3, mattress_sides=self.profile.sides, live_check=True
        )

    def _alarm_side(self, alarm: AlarmRequest) -> app.Side:
        for side in self.profile.sides:
            if (
                side == (alarm.mattress_side or "left")
                and self.profile.alarms
                and 1 <= alarm.slot <= 3
            ):
                return side
        raise invalid("option_unavailable")

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        if self._alarm_side(alarm) not in self.slots:
            raise invalid("sensai_alarms")

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        await self.check_alarm(alarm)
        fields = None
        if alarm.time_provided:
            fields = bytes((alarm.hour, alarm.minute, sum(1 << day for day in alarm.weekdays)))
        await self.set_alarm_slot(self._alarm_side(alarm), alarm.slot - 1, alarm.enabled, fields)

    async def set_alarm_slot(
        self, side: app.Side, slot: int, enabled: bool, fields: bytes | None = None
    ) -> None:
        if side not in self.slots:
            raise invalid("sensai_alarms")
        original = self.slots[side]
        offset = slot * 4
        data = bytearray(original)
        data[offset] = enabled
        if fields is not None:
            data[offset + 1 : offset + 4] = fields

        def check_slots() -> None:
            # The write replaces all three slots, including any changed while queued.
            if self.slots.get(side) != original:
                raise invalid("sensai_alarms")

        def remember() -> None:
            # A synchronous notification during the write supersedes our local copy.
            if self.slots.get(side) is original:
                self._alarms(side, bytes(data))
            if self.clock_after_alarm and enabled and original[offset] != 1:
                self._send_later(lambda: protocol.clock(dt_util.now()), app.CLOCK_DELAY)

        await self._send(
            protocol.alarms(side, bytes(data)), on_submit=check_slots, on_write=remember
        )
