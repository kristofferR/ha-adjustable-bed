"""BEREX Smart Mattress: King Care's controls with this app's own rules.

A lift runs until its end or a tap on stop, and the app sends nothing when its
page closes. Here a lift always ends in a report from the mattress or a stop.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, time
from typing import TYPE_CHECKING, Any, Final

from homeassistant.exceptions import HomeAssistantError
from homeassistant.util.json import JsonObjectType

from ...alarm import AlarmCapability
from ...codec import king_care as wire
from ...codec.smartlife import Alarm
from ...command_scheduler import note_frame_skipped
from ...controller_state import StateKey, StateUpdate
from ...errors import invalid
from ...profiles import berex as app
from ...profiles import king_care
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
)
from ..king_care import state
from ..king_care.controller import KingCareController, Program, shared_buttons
from ..king_care.link import Link
from .link import channel

if TYPE_CHECKING:
    from bleak import BleakClient

    from ..lifecycle import ControllerSession

# The app's "completed". Anything else still blocks the side.
_DONE: Final = ("idle", False)
_STILL: Final = (*_DONE, "finishing")
FLAT_STATUS: Final = {
    side: StateKey[str | None](f"{state.FLAT[side]}_status") for side in state.SLEEPERS
}
_BLOCKED: Final = {
    "relax": "berex_relax",
    "firmness": "berex_firmness",
    "care": "berex_care",
    "posture": "berex_posture",
    "flat": "berex_flat",
}
# Values only King Care reports.
_ABSENT: Final = frozenset(
    (*state.FLAT_STEP.values(), *state.FLAT_LEFT.values(), *state.WAKING.values())
)


class BerexController(KingCareController):
    _handed_over: set[tuple[str, str]]

    # --- Session ----------------------------------------------------------

    def _open(self, client: BleakClient) -> Link:
        self._handed_over = set()
        char = channel(client, self._coordinator.address)
        generation = self._coordinator.connection_generation
        return Link(client, generation, king_care.PLAIN, char, char)

    def _receive(self, link: Link, data: bytes) -> None:
        """Join fragments. No raw text is logged: it could be part of a private record."""
        self.forward_raw_notification(link.transport.notify, data, log_payload=False)
        for frame in link.stream.feed(data):
            combined = self._coordinator.controller_state.get(state.COMBINED) is True
            try:
                replies = wire.parse_berex(frame, combined=combined and not self.model.single)
            except ValueError:
                if frame.startswith("<AR"):
                    link.incoming = None
                continue
            for reply in replies:
                self._accept(link, reply)

    def _updates(self, reply: wire.Reply) -> list[StateUpdate]:
        op, side, value = reply
        if op == "BS" and self.model.single:
            # The app shows one sleeper the combined setting.
            return super()._updates(reply._replace(side="L")) if side == "C" else []
        if op == "PR" and isinstance(value, tuple):
            # The app shows 0 to 150 without a unit.
            return [
                state.PRESSURE[side, zone](float(column))
                for zone, column in zip(king_care.ZONES, value, strict=True)
                if side in self.model.sleepers and isinstance(column, int)
            ]
        if op == "SF" and isinstance(value, str):
            if not self.model.posture or side not in self.model.sleepers:
                return []
            return [state.FLAT[side](value == "running"), FLAT_STATUS[side](value)]
        return super()._updates(reply)

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()
        await self._start(self.link)

    async def stop_keepalive(self) -> None:
        """End a lift nobody follows any more before the link closes."""
        link = self._link
        if link is None or not self.current(link):
            return
        for side, part in tuple(self._handed_over):
            if self.now(link, state.MOTION[side, part]) not in _STILL:
                await self.pause(side, part, link)

    @property
    def diagnostic_poll_interval(self) -> float:
        return app.POLL_SECONDS

    async def async_refresh_diagnostics(self) -> None:
        """Read what the app polls. User commands interrupt this at any query."""
        link, model = self.link, self.model
        if not model.single:
            await self.ask(link, wire.MODE, "OS")
        active = self._active()
        if link.hydrated != active:
            await self.refresh()
        if model.comfort:
            await self.ask(link, wire.ZONES, "CS", active[0])
        for side in active:
            await self.ask(link, wire.firmness(side), "CP", side)
            await self.ask(link, wire.relaxation(side), "RR", side)
        if active == "LR" and model.comfort:
            await self.ask(link, wire.relax_speed("L"), "RX")
        if model.posture and active != "C":
            for side in active:
                for program in self._care(side):
                    if self.now(link, program.key) not in _DONE:
                        await self.ask(link, program.query, program.op, side)
                for part, program in zip(wire.POSTURE, self._lifts(side), strict=True):
                    await self._follow(link, side, part, program)
                await self.ask(link, wire.flat(side), "SF", side)
        await self.ask(link, wire.RESET_PROGRESS, "IN")
        if model.comfort and active != "C":
            for side in active:
                await self.ask(link, wire.pressure(side), "PR", side)

    async def _follow(self, link: Link, side: str, part: str, program: Program) -> None:
        """Ask about a moving part. Stop one we left running if the mattress is silent."""
        ours = (side, part) in self._handed_over
        if self.now(link, program.key) not in _DONE:
            attempts = king_care.REPLY_ATTEMPTS if ours else 1
            reading = await self.ask(link, program.query, program.op, side, attempts=attempts)
            if ours and reading is None:
                await self.pause(side, part, link)
        if self.now(link, program.key) in _DONE:
            self._handed_over.discard((side, part))

    async def refresh(self) -> None:
        link, model = self.link, self.model
        await self.ask(link, wire.VERSION, "VER")
        sides = self._active()
        for side in sides:
            await self.ask(link, wire.saved_firmness(side), "UM", side)
        for side in model.sleepers if model.comfort else "L":
            await self.ask(link, wire.self_check(side), "LT", side)
        if model.comfort:
            await self.ask(link, wire.MEMORIES, "US", sides[0])
            for side in sides:
                await self.ask(link, wire.relax_time(side), "RS", side)
            # One sleeper's mattress is asked for both sides, as in the app.
            for side in "LR" if model.single else sides:
                await self.ask(link, wire.relief(side), "BS", side)
        if model.posture and sides != "C":
            for side in sides:
                for program in (*self._care(side), *self._lifts(side)):
                    await self.ask(link, program.query, program.op, side)
        if model.comfort:
            try:
                await self.list_alarms(link)
            except HomeAssistantError:
                # A damaged list blocks alarm changes, not the live readings.
                self._check(link)
        link.hydrated = sides

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        return {}

    # --- What runs --------------------------------------------------------

    def _lifts(self, side: str) -> Iterator[Program]:
        for part, op in wire.POSTURE.items():
            stop = wire.posture(side, part, "pause")
            yield Program(
                state.MOTION[side, part], wire.posture(side, part), op, side, stop, _STILL
            )

    def _care(self, side: str) -> Iterator[Program]:
        for part, op in wire.CARE.items():
            stop = wire.stop_care(side, part)
            yield Program(state.CARE[side, part], wire.care(side, part), op, side, stop, _STILL)

    @staticmethod
    def _flat(side: str) -> Program:
        stop = wire.flat(side, False)
        return Program(FLAT_STATUS[side], wire.flat(side), "SF", side, stop, _STILL)

    @staticmethod
    def _relax(side: str) -> Program:
        stop = wire.relaxation(side, False)
        return Program(state.RELAX[side], wire.relaxation(side), "RR", side, stop, _STILL)

    def _programs(self, link: Link) -> Iterator[Program]:
        if self.model.posture:
            for side in self.model.sleepers:
                yield from self._lifts(side)
                yield self._flat(side)
                yield from self._care(side)
        if self.model.comfort:
            relax_sides = self._active() if state.COMBINED in link.reported else self.model.sides
            for side in relax_sides:
                yield self._relax(side)

    async def _status(self, link: Link, program: Program, *, fresh: bool = False) -> object:
        """What a program does now. Wait a moment for one that is about to end."""
        if not fresh and (known := self.now(link, program.key)) in _DONE:
            return known
        for attempt in range(app.SETTLE_ATTEMPTS):
            if attempt:
                await asyncio.sleep(app.SETTLE_SECONDS)
            await self.ask(
                link,
                program.query,
                program.op,
                program.side,
                attempts=king_care.REPLY_ATTEMPTS,
                required=True,
            )
            if self.now(link, program.key) != "finishing":
                break
        return self.now(link, program.key)

    async def _admit(self, link: Link, side: str, function: str) -> None:
        """Refuse what the app refuses: one function works on a side at a time.

        The mattress ignores such a command, so say what is in the way instead.
        """
        model = self.model
        blockers = [("relax", self._relax(side))]
        # A Standard mattress changes one side at a time.
        both = side != "C" and not model.single and not model.comfort
        blockers.extend(
            (
                "firmness",
                Program(state.ADJUSTING[s], wire.firmness(s), "CP", s, wire.firmness(s)),
            )
            for s in ("LR" if both else side)
        )
        if model.posture and side != "C":
            blockers.extend(("care", program) for program in self._care(side))
            blockers.append(("flat", self._flat(side)))
            blockers.extend(("posture", program) for program in self._lifts(side))
        for name, program in blockers:
            own = name == function or (function == "posture" and name == "flat")
            fresh = own and function in ("care", "posture")
            if await self._status(link, program, fresh=fresh) not in _DONE:
                note_frame_skipped()
                raise invalid(_BLOCKED[name])

    # --- Firmness ---------------------------------------------------------

    def _zone_query(self, side: str, zone: str) -> wire.Request:
        return wire.ZONES

    def _saved_query(self, side: str, zone: str) -> wire.Request:
        return wire.MEMORIES if zone else wire.saved_firmness(side)

    async def _apply_firmness(self, link: Link, side: str, zone: str, level: int) -> None:
        await self._admit(link, side, "firmness")
        await super()._apply_firmness(link, side, zone, level)

    # --- Relax, care and pressure relief ----------------------------------

    async def _check_other_side(self, link: Link, side: str, fast: bool) -> None:
        """Fast relax runs on one side only, and never beside normal relax."""
        if self.model.single or side == "C":
            return
        other = "R" if side == "L" else "L"
        if await self._status(link, self._relax(other)) in _DONE:
            return
        if not fast and not await self._is_fast(link, other):
            return
        note_frame_skipped()
        raise invalid("berex_other_relax" if fast else "berex_other_fast")

    async def _is_fast(self, link: Link, side: str) -> bool:
        speeds = await self.ask(
            link,
            wire.relax_speed("L"),
            "RX",
            attempts=king_care.REPLY_ATTEMPTS,
            required=True,
        )
        return isinstance(speeds, tuple) and speeds[wire.SIDES.index(side)] is True

    async def relax(self, side: str, on: bool) -> None:
        if not on:
            await super().relax(side, False)
            return
        link = await self.target(side)
        if await self._status(link, self._relax(side)) == "running":
            note_frame_skipped()
            return
        fast = not self.model.single and side != "C" and await self._is_fast(link, side)
        await self._check_other_side(link, side, fast)
        await self._admit(link, side, "relax")
        await self._start_relax(link, side)

    async def _start_relax(self, link: Link, side: str) -> None:
        await self.send(link, wire.relaxation(side, True), changes=state.RELAX[side])
        await self.ask(link, wire.relaxation(side), "RR", side)

    async def relax_fast(self, side: str, on: bool) -> None:
        """Choosing the fast massage also starts it, as in the app."""
        link = await self.target(side)
        await self._check_other_side(link, side, on)
        running = await self._status(link, self._relax(side)) == "running"
        if not running:
            await self._admit(link, side, "relax")
        await self.send(link, wire.speed(side, on))
        # The left side's question answers for both.
        await self.ask(link, wire.relax_speed("L"), "RX")
        if on and not running:
            await self._start_relax(link, side)

    async def relief(self, side: str, setting: str) -> None:
        if not self.model.single:
            await super().relief(side, setting)
            return
        # The app sets one sleeper's mattress through the combined side.
        link = await self.target(side)
        with self.sent_state(state.RELIEF[side](setting), is_current=lambda: self.current(link)):
            await self.send(link, wire.relief("C", king_care.RELIEF.index(setting)))

    def check_available(self, side: str) -> bool:
        return True

    async def self_check(self, side: str, on: bool) -> None:
        link = self.link
        await self.send(link, wire.self_check(side, on))
        await self.ask(link, wire.self_check(side), "LT", side)

    def _stop_care(self, side: str, part: str) -> wire.Request:
        return wire.stop_care(side, part)

    async def care(self, side: str, part: str, on: bool) -> None:
        if not on:
            await super().care(side, part, False)
            return
        link = await self.target(side)
        program = next(p for p in self._care(side) if p.op == wire.CARE[part])
        if await self._status(link, program) == "running":
            note_frame_skipped()
            return
        await self._admit(link, side, "care")
        rounds = self._coordinator.controller_state.get(state.ROUNDS[side])
        request = wire.care(side, part, int(rounds or king_care.CARE_ROUNDS[0]))
        await self.send(link, request, changes=program.key)
        await self.ask(link, program.query, program.op, side)

    # --- Posture ----------------------------------------------------------

    async def _posture_target(self, side: str) -> Link:
        link = await self.target(side)
        await self._admit(link, side, "posture")
        return link

    async def _until_still(self, link: Link, side: str, part: str) -> bool:
        ended = await super()._until_still(link, side, part)
        if ended and self.now(link, state.MOTION[side, part]) is None:
            # Another command waits. Remember the lift until the mattress ends it.
            self._handed_over.add((side, part))
        return ended

    async def pause(self, side: str, part: str, link: Link | None = None) -> None:
        link = link or self.link
        if self.now(link, FLAT_STATUS[side]) == "running":
            # The mattress ignores a part's own stop while it flattens.
            await self.flat(side, False)
            return
        await super().pause(side, part, link)
        self._handed_over.discard((side, part))

    async def flat(self, side: str, on: bool) -> None:
        program = self._flat(side)
        if on:
            link = await self.target(side)
            if await self._status(link, program) == "running":
                note_frame_skipped()
                return
            await self._admit(link, side, "posture")
            await self.send(link, wire.flat(side, True), changes=program.key)
        else:
            link = self.link
            await self.send(link, program.stop, cancel=asyncio.Event(), changes=program.key)
        await self.ask(link, program.query, program.op, side)

    # --- Alarms and history -----------------------------------------------

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        return super().alarm_capability if self.model.comfort else None

    @staticmethod
    def _check_schedule(at: time, days: tuple[int, ...]) -> None:
        if not days:
            raise invalid("berex_alarm_days")

    @staticmethod
    def _check_overlap(alarm: Alarm, alarms: dict[int, Alarm]) -> None:
        if any(
            other.index != alarm.index and other.side == alarm.side and other.at == alarm.at
            for other in alarms.values()
        ):
            raise invalid("berex_alarm_overlap")

    @staticmethod
    def _delete_request(alarm: Alarm) -> wire.Request:
        """Echo the stored alarm. Only its keep flag changes."""
        return alarm.write(delete=True)

    async def list_alarms(self, link: Link) -> dict[int, Alarm]:
        if not self.model.comfort:
            raise self.not_supported("alarms")
        return await super().list_alarms(link)

    async def sleep_history(
        self, start: date | None = None, end: date | None = None
    ) -> JsonObjectType:
        if not self.model.comfort:
            raise self.not_supported("sleep history")
        return await super().sleep_history(start, end)

    # --- Entities ---------------------------------------------------------

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return shared_buttons(self.model)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        pressures = state.PRESSURE.values()
        return tuple(
            replace(
                spec,
                attribute_keys=(),
                suggested_display_precision=0
                if spec.key in pressures
                else spec.suggested_display_precision,
            )
            for spec in state.sensors(self.model)
            if spec.key not in _ABSENT
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        flags = [
            replace(spec, attribute_keys=())
            for spec in state.flags(self.model)
            if spec.key not in _ABSENT
        ]
        if not self.model.single and not self.model.comfort:
            # A Standard mattress reports this mode, but its app cannot change it.
            combined = state.COMBINED
            flags.append(ControllerStateBinarySensorSpec(combined, combined, combined, "mdi:bed"))
        return tuple(flags)
