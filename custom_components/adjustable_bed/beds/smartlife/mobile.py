"""iOBED Remote, Adaptive Sleep and Auto Pilot mobile sessions."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import date, time
from typing import TYPE_CHECKING

from homeassistant.util import dt as dt_util
from homeassistant.util.json import JsonObjectType

from ...codec import smartlife as wire
from ...command_scheduler import CommandOutcome, note_frame_skipped
from ...errors import invalid
from ...profiles import smartlife as app
from . import state
from .controller import SmartlifeController
from .history import History
from .link import Link

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession


@dataclass(slots=True)
class MobileSession:
    ready: bool = False
    selected: str = "L"
    history: History = field(default_factory=History)
    initial_batch: bool = True
    reports: dict[tuple[str, str], wire.MobileReply] = field(default_factory=dict)


class MobileController(SmartlifeController):
    def __init__(self, coordinator: AdjustableBedCoordinator, profile: app.Profile) -> None:
        super().__init__(coordinator, profile)
        self.mobile = MobileSession()

    def on_disconnect(self) -> None:
        # Startup can retry. Work admitted on a ready link ends with that link.
        if (
            self.mobile.ready
            and self._link is not None
            and self._link.generation == self._coordinator.connection_generation
        ):
            self._coordinator.command_scheduler.request_cancel(outcome=CommandOutcome.DISCONNECTED)
        self.mobile.history.received.set()
        self.mobile = MobileSession()
        super().on_disconnect()

    def _receive(self, link: Link, frame: str) -> None:
        today = dt_util.now().date()
        try:
            reply = wire.parse_mobile(frame, today)
        except ValueError:
            reply = None
        if reply is None:
            # An unrecognized frame inside a list could be a damaged slot.
            link.incoming = None
            return
        signal, side, value = reply
        # Any occurrence of the named worker signal wakes its sender. State
        # changes and list completion still belong to the reported side/key.
        if future := link.pending.pop(signal, None):
            if not future.done():
                future.set_result(True)
        if signal == "AR":
            # Even a discarded frame between markers could hide an occupied slot.
            if value == "S":
                link.stream.damaged = False
            elif value == "E" and link.stream.damaged:
                link.incoming = None
            if isinstance(value, wire.Alarm) and not wire.complete_mobile_alarm(frame):
                value = None
            count = link.alarm_event(value if isinstance(value, (str, wire.Alarm)) else None)
            if count is not None:
                self.forward_controller_state_updates(state.ALARMS(count))
            return
        if signal == "DS" and isinstance(value, int):
            self.mobile.history.first(side, value, today)
            return
        if signal == "DR" and isinstance(value, tuple):
            self.mobile.history.accept(side, tuple(n for n in value if isinstance(n, int)), today)
            return
        if (
            value is None
            or isinstance(value, wire.Alarm)
            or (side and side not in self.profile.sides)
        ):
            return
        if signal in ("BS", "LT", "IN", "QR", "PR", "CP", "RR"):
            self.mobile.reports[signal, side] = reply
        if signal == "CP" and isinstance(value, tuple) and isinstance(value[0], int):
            self.forward_controller_state_updates(
                state.FIRMNESS[side, ""](value[0]), state.WORKING[side](bool(value[1]))
            )
        elif signal not in ("QR", "PR", "AK"):
            self.forward_controller_state_updates(
                *state.updates(signal[:2], side, value, self.profile.sides, False)
            )

    @property
    def diagnostic_poll_interval(self) -> float:
        return app.MOBILE_POLL

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()
        link = self.link
        if self.mobile.ready:
            return
        await self.request(link, wire.clock(dt_util.now()), required=False)
        await self.request(link, wire.relaxation("L"), required=False)
        start = asyncio.get_running_loop().time()
        await asyncio.sleep(app.MOBILE_START)
        self._check(link)
        self.mobile.history.select("L", "D", dt_util.now().date())
        await self.request(link, wire.coverage_for("L", "D"), required=False)
        await asyncio.sleep(app.MOBILE_START)
        await self.request(link, wire.ALARMS, required=False)
        await asyncio.sleep(max(0, start + app.MOBILE_STEP - asyncio.get_running_loop().time()))
        await self.request(link, wire.firmness("L"), required=False)
        await asyncio.sleep(app.MOBILE_STEP)
        await self.request(link, wire.CALIBRATING, required=False)
        self._check(link)
        self.mobile.ready = True

    async def async_refresh_diagnostics(self) -> None:
        link = self.link
        if self.mobile.initial_batch:
            # The first diagnostic query runs as soon as startup releases the
            # command lane. Long backfills are interruptible by a user command.
            self.mobile.initial_batch = False
            if self.mobile.history.rows:
                await self._batch(link)
        else:
            await self.status(self.mobile.selected)
        await self._extra(link)

    async def status(self, side: str, gap: float | None = None) -> None:
        gap = app.MOBILE_STEP if gap is None else gap
        link = await self._target(side)
        if self.mobile.selected != side:
            self.mobile.history.deselect()
            self.mobile.selected = side
        for key in (("RR", side), ("CP", side), ("IN", "")):
            self.mobile.reports.pop(key, None)
        await self.request(link, wire.relaxation(side), required=False)
        await asyncio.sleep(gap)
        await self.request(link, wire.firmness(side), required=False)
        await asyncio.sleep(gap)
        await self.request(link, wire.CALIBRATING, required=False)

    def passive_readings(self, side: str) -> JsonObjectType:
        result: JsonObjectType = {}
        for key, label in ((("PR", side), "pressure_samples"), (("QR", ""), "today_samples")):
            report = self.mobile.reports.get(key)
            if report is not None and isinstance(report.value, tuple):
                result[label] = [v for v in report.value if isinstance(v, int)]
        return result

    def _has_status(self, side: str) -> bool:
        return all(key in self.mobile.reports for key in (("CP", side), ("RR", side), ("IN", "")))

    async def _select(self, side: str, *, control: bool = True) -> Link:
        link = await self._target(side)
        # An interruptible poll can leave the current side only partly refreshed.
        if side != self.mobile.selected or (control and not self._has_status(side)):
            await self.status(side)
            self._check(link)
        return link

    async def _extra(self, link: Link) -> None:
        history = self.mobile.history
        # Process a bounded snapshot. Extra replies can themselves report
        # out-of-order rows and must not monopolize the command lane.
        extra, history.extra = history.extra, []
        for key in extra:
            await self.request(link, wire.summary_for(history.side, key), required=False)

    async def _batch(self, link: Link) -> None:
        history = self.mobile.history
        await asyncio.sleep(app.MOBILE_BATCH)
        self._check(link)
        for key in history.batch(
            dt_util.now().date(), use_updated=self.profile.variant == "auto_pilot"
        ):
            self._check(link)
            history.pending = key
            history.received.clear()
            deadline = asyncio.get_running_loop().time() + app.MOBILE_PENDING
            await self.request(link, wire.summary_for(history.side, key), required=False)
            await self._extra(link)
            # A parent may update averages without completing the pending row.
            if not history.received.is_set():
                try:
                    async with asyncio.timeout_at(deadline):
                        await history.received.wait()
                except TimeoutError:
                    pass
                self._check(link)

    async def sleep_history(
        self, side: str, unit: str, target: date | None = None
    ) -> JsonObjectType:
        link = await self._select(side, control=False)
        history = self.mobile.history
        self.mobile.initial_batch = False
        if history.select(side, unit, dt_util.now().date()):
            await self.request(link, wire.coverage_for(side, unit))
        if history.rows:
            await self._batch(link)
        return history.response(target, rate_sleep=self.profile.variant == "iobed_remote")

    async def settings(self) -> None:
        link = self.link
        slots = (
            wire.VERSION,
            wire.self_check("L"),
            None if self.profile.single else wire.self_check("R"),
            wire.relief("L"),
            wire.relief("R"),
            None,
            wire.duration("L"),
            None if self.profile.single else wire.duration("R"),
        )
        for request in slots:
            self._check(link)
            if request is not None:
                await self.request(link, request, required=False)
            await asyncio.sleep(app.MOBILE_STEP)

    def _ready(self, side: str) -> bool:
        current = self._coordinator.controller_state
        return (
            self._has_status(side)
            and current.get(state.RELAX[side]) == "completed"
            and current.get(state.WORKING[side]) is False
            and current.get(state.CALIBRATION) is False
        )

    async def firmness(self, side: str, zone: str, level: int) -> None:
        if zone or level not in range(1, 10):
            raise invalid("smartlife_level")
        await self._set_level(await self._select(side), side, level)

    async def save_firmness(self, side: str) -> None:
        # Auto Pilot copies the reported level, including zero, before opening
        # its picker. Zero is a read on the wire, never a selectable target.
        if self.profile.variant != "auto_pilot":
            raise invalid("smartlife_profile")
        link = await self._select(side)
        level = self._coordinator.controller_state.get(state.FIRMNESS[side, ""])
        if not isinstance(level, int) or level not in range(10):
            raise invalid("smartlife_level")
        await self._set_level(link, side, level)

    async def _set_level(self, link: Link, side: str, level: int) -> None:
        if not self._ready(side):
            raise invalid("smartlife_busy")
        await self.request(link, wire.firmness(side, level), track=True)
        await self._read_back(link, wire.firmness(side))

    async def _read_back(self, link: Link, request: wire.Request) -> None:
        await asyncio.sleep(app.MOBILE_STEP)
        await self.request(link, request)

    async def relaxation(self, side: str, on: bool) -> None:
        link = await self._select(side)
        current = self._coordinator.controller_state.get(state.RELAX[side])
        if current == ("activating" if on else "completed"):
            note_frame_skipped()
            return
        if (on and not self._ready(side)) or (not on and current != "activating"):
            raise invalid("smartlife_busy")
        await self.request(link, wire.relaxation(side, on), track=True)
        if not on:
            await self._read_back(link, wire.relaxation(side))

    async def setting(self, side: str, relief: bool, setting: str) -> None:
        link = await self._target(side)
        if not relief and setting in app.DURATIONS:
            await self.request(link, wire.duration(side, int(setting)), track=True)
            await self._read_back(link, wire.duration(side))
        elif relief and setting in ("automatic", "off"):
            if self._coordinator.controller_state.get(state.RELIEF[side]) == setting:
                note_frame_skipped()
                return
            previous = self.mobile.reports.get(("BS", side))
            with self.sent_state(
                state.RELIEF[side](setting),
                is_current=lambda: (
                    self.current(link) and self.mobile.reports.get(("BS", side)) is previous
                ),
            ):
                await self.request(link, wire.relief(side, app.RELIEF.index(setting)), track=True)
        else:
            raise invalid("smartlife_level")

    async def self_check(self, side: str, value: bool | time) -> None:
        if not isinstance(value, time):
            raise invalid("smartlife_side")
        link = await self._target(side)
        previous = self.mobile.reports.get(("LT", side))
        with self.sent_state(
            state.CHECK_TIME[side](value.strftime("%H:%M")),
            is_current=lambda: (
                self.current(link) and self.mobile.reports.get(("LT", side)) is previous
            ),
        ):
            await self.request(link, wire.self_check(side, value), track=True)

    async def calibrate_pressure(self) -> None:
        link = self.link
        if self._coordinator.controller_state.get(state.CALIBRATION) is not False:
            raise invalid("smartlife_busy")
        previous = self.mobile.reports.get(("IN", ""))
        with self.sent_state(
            state.CALIBRATION(True),
            is_current=lambda: (
                self.current(link) and self.mobile.reports.get(("IN", "")) is previous
            ),
        ):
            await self.request(link, wire.CALIBRATE, track=True)
