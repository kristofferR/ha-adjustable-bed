"""KINGKOIL King Care air mattress. One link serves both sleepers."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass
from functools import cache
from typing import TYPE_CHECKING, Any

from bleak.exc import BleakError
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from ...card import CARD_FIRMNESS, CARD_MASSAGE, CARD_MASSAGE_TIMER
from ...codec import king_care as wire
from ...const import CONF_PRODUCT_TYPE
from ...controller_state import AnyStateKey
from ...errors import BedNotConnectedError, invalid
from ...profiles import king_care as app
from ..base import BedController, require_controller
from ..catalog_buttons import Kind, catalog_button, save_button, unique_buttons
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorCommandCallable,
    MotorControlSpec,
)
from . import state
from .link import Link
from .records import KingCareRecords

if TYPE_CHECKING:
    from ..builder import BuildContext
    from ..lifecycle import ControllerSession

_POSTURE_STILL = ("idle", "paused")


@dataclass(frozen=True, slots=True)
class Program:
    """Something that runs on by itself: its state, its query and its stop frame."""

    key: AnyStateKey
    query: wire.Request
    op: str
    side: str
    stop: wire.Request
    still: tuple[object, ...] = ("idle", "finishing", False)


def _live(ctrl: BedController) -> KingCareController:
    return require_controller(ctrl, KingCareController)


def _memory(model: app.Model, side: str, zone: str, save: bool) -> ControllerButtonSpec | None:
    key = state.FIRMNESS[side, zone]
    words = ("" if model.single else app.SIDES[side], app.ZONES.get(zone, ""), "firmness")
    name = " ".join(word for word in words if word)
    if save:

        async def store(ctrl: BedController) -> None:
            await _live(ctrl).save_firmness(side, zone)

        return save_button(
            f"{key}_save",
            f"Save {name}",
            store,
            enforce_confirmation=True,
            confirmed_press_fn=store,
        )
    return catalog_button(
        f"{key}_recall",
        f"Recall {name}",
        lambda ctrl: _live(ctrl).recall_firmness(side, zone),
        kind=Kind.PRESET,
    )


def _confirmed(key: str, name: str, press: MotorCommandCallable) -> ControllerButtonSpec:
    return ControllerButtonSpec(
        key,
        name,
        press,
        translation_key=key,
        requires_confirmation=True,
        enforce_confirmation=True,
        confirmed_press_fn=press,
        config=True,
    )


@cache
def shared_buttons(model: app.Model) -> tuple[ControllerButtonSpec, ...]:
    """Built once a model: every button reads this list on every state change."""
    return unique_buttons(
        (
            *(
                _memory(model, side, zone, save)
                for side in model.sides
                for zone in model.zones
                for save in (True, False)
            ),
            _confirmed(
                "king_care_reset_cells",
                "Reset air cells",
                lambda ctrl: _live(ctrl).reset_cells(),
            ),
            ControllerButtonSpec(
                "king_care_refresh",
                "Refresh mattress settings",
                lambda ctrl: _live(ctrl).refresh(),
                translation_key="king_care_refresh",
                inspection=True,
                diagnostic=True,
                entity_registry_enabled_default=False,
            ),
        )
    )


@cache
def _buttons(model: app.Model) -> tuple[ControllerButtonSpec, ...]:
    *memories, reset, refresh = shared_buttons(model)
    return unique_buttons(
        (
            *memories,
            ControllerButtonSpec(
                "king_care_dismiss_alarm",
                "Dismiss alarm",
                lambda ctrl: _live(ctrl).dismiss_alarm(),
                translation_key="king_care_dismiss_alarm",
                cancel_movement=False,
            ),
            reset,
            _confirmed(
                "king_care_delete_sleep_data",
                "Delete stored sleep data",
                lambda ctrl: _live(ctrl).delete_sleep_data(),
            ),
            refresh,
        )
    )


class KingCareController(KingCareRecords):
    # --- Session ----------------------------------------------------------

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()
        await asyncio.sleep(app.START_DELAY)
        await self._start(self.link)

    async def _start(self, link: Link) -> None:
        await self.send(link, wire.clock(dt_util.now()), track=False)
        if not self.model.single:
            await self.ask(link, wire.MODE, "OS")
        for side in self.model.sleepers if self.model.posture else "":
            if self._coordinator.controller_state.get(state.ROUNDS[side]) is None:
                self.choose_rounds(side, app.CARE_ROUNDS[0])

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        await self.send(self.link, wire.clock(dt_util.now()))

    @property
    def diagnostic_poll_interval(self) -> float:
        return app.POLL_SECONDS

    def _active(self) -> str:
        """The sides the bed controls now: each on its own, or both as one."""
        if self.model.single:
            return "L"
        return "C" if self._coordinator.controller_state.get(state.COMBINED) else "LR"

    def _reported(self) -> str:
        """The app reads the left side for a value that has no combined form."""
        return "LR" if self._active() == "LR" else "L"

    async def async_refresh_diagnostics(self) -> None:
        """Read what the app reads. User commands interrupt this at any query."""
        link = self.link
        if not self.model.single:
            await self.ask(link, wire.MODE, "OS")
        if link.hydrated != self._active():
            await self.refresh()
        if link.busy:
            await self.ask(link, wire.BUSY, "SR")
        await self.ask(link, wire.ZONES, "CZ")
        for side in self._active():
            await self.ask(link, wire.firmness(side), "CP", side)
            await self.ask(link, wire.relaxation(side), "RR", side)
            await self.ask(link, wire.relax_time(side), "RS", side)
        if not self.model.single:
            await self.ask(link, wire.relax_speed("L"), "RX")
        if self.model.posture:
            for side in self.model.sleepers:
                for part, letters in wire.CARE.items():
                    await self.ask(link, wire.care(side, part), letters, side)
                for part, letters in wire.POSTURE.items():
                    if self.now(link, state.MOTION[side, part]) not in _POSTURE_STILL:
                        await self.ask(link, wire.posture(side, part), letters, side)
                await self.ask(link, wire.flat(side), "SF", side)
                await self.ask(link, wire.flat_remaining(side), "PTR")
        await self.ask(link, wire.RESET_PROGRESS, "IN")
        for side in self._reported():
            await self.ask(link, wire.pressure(side), "PR", side)
        for side in self.model.sleepers:
            # The bed announces a ringing alarm itself. Ask only until it ends.
            if self._coordinator.controller_state.get(state.WAKING[side]):
                await self.ask(link, wire.alarm_activity(side), "AM", side)

    async def refresh(self) -> None:
        """Read the settings that do not change on their own."""
        link = self.link
        await self.ask(link, wire.BUSY, "SR", attempts=app.REPLY_ATTEMPTS)
        sides = self._active()
        for side in sides:
            await self.ask(link, wire.saved_firmness(side), "UM", side)
            for zone in app.ZONES:
                await self.ask(link, wire.saved_firmness(side, zone), "U" + zone, side)
            await self.ask(link, wire.relief(side), "BS", side)
        for side in self._reported():
            await self.ask(link, wire.self_check(side), "LT", side)
        if self.model.posture:
            for side in self.model.sleepers:
                for part, letters in wire.POSTURE.items():
                    await self.ask(link, wire.posture(side, part), letters, side)
        # A silent or damaged list blocks alarm changes, not the live readings.
        with suppress(HomeAssistantError):
            await self.list_alarms(link)
        link.hydrated = sides

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        link = self._link
        return {"wrapped_text": link.transport.wrapped if link is not None else None}

    # --- Firmness ---------------------------------------------------------

    async def set_firmness(self, side: str, zone: str, level: int) -> None:
        link = await self.target(side)
        await self._apply_firmness(link, side, zone, level)

    async def _apply_firmness(self, link: Link, side: str, zone: str, level: int) -> None:
        await self.send(
            link, wire.firmness(side, level, zone=zone), changes=state.ADJUSTING[side]
        )
        await self._read_firmness(link, side, zone)

    async def _read_firmness(self, link: Link, side: str, zone: str) -> wire.Reading:
        if zone:
            return await self.ask(link, self._zone_query(side, zone), "C" + zone, side)
        return await self.ask(link, wire.firmness(side), "CP", side)

    def _zone_query(self, side: str, zone: str) -> wire.Request:
        return wire.zone_firmness(side, zone)

    def _saved_query(self, side: str, zone: str) -> wire.Request:
        return wire.saved_firmness(side, zone)

    async def save_firmness(self, side: str, zone: str) -> None:
        """Overwrite My Firmness with the level the bed reports now."""
        link = await self.target(side)
        reading = await self._read_firmness(link, side, zone)
        level, changing = reading[:2] if isinstance(reading, tuple) else (None, None)
        if type(level) is not int or level not in range(1, 10) or changing:
            raise invalid("king_care_firmness_changing")
        await self.send(link, wire.firmness(side, level, zone=zone, save=True))
        await self.ask(link, self._saved_query(side, zone), "U" + (zone or "M"), side)

    async def recall_firmness(self, side: str, zone: str) -> None:
        """The app has no recall frame: it reads the saved level and sets it."""
        link = await self.target(side)
        level = await self.ask(
            link,
            self._saved_query(side, zone),
            "U" + (zone or "M"),
            side,
            attempts=app.REPLY_ATTEMPTS,
        )
        if type(level) is not int:
            raise invalid("king_care_nothing_saved")
        await self._apply_firmness(link, side, zone, level)

    def _programs(self, link: Link) -> Iterator[Program]:
        # Without a mode report from this session, any side's massage may be running.
        relax_sides = self._active() if state.COMBINED in link.reported else self.model.sides
        if self.model.posture:
            for side in self.model.sleepers:
                for part, op in wire.POSTURE.items():
                    yield Program(
                        state.MOTION[side, part],
                        wire.posture(side, part),
                        op,
                        side,
                        wire.posture(side, part, "pause"),
                        _POSTURE_STILL,
                    )
                yield Program(
                    state.FLAT[side], wire.flat(side), "SF", side, wire.flat(side, False)
                )
            for side in self.model.sleepers:
                for part, op in wire.CARE.items():
                    stop = self._stop_care(side, part)
                    yield Program(state.CARE[side, part], wire.care(side, part), op, side, stop)
        for side in relax_sides:
            stop = wire.relaxation(side, False)
            yield Program(state.RELAX[side], wire.relaxation(side), "RR", side, stop)

    async def combine(self, on: bool) -> None:
        """Switch modes, which the app does not do while a program is running."""
        link = await self.ready()
        for program in self._programs(link):
            if self.now(link, program.key) is None:
                await self.ask(link, program.query, program.op, program.side)
            if self.now(link, program.key) not in (None, *program.still):
                raise invalid("king_care_running")
        await self.send(link, wire.mode(on), changes=state.COMBINED)
        await self.ask(link, wire.MODE, "OS", attempts=app.REPLY_ATTEMPTS, required=True)

    # --- Relax, care and pressure relief ----------------------------------

    async def relax(self, side: str, on: bool) -> None:
        link = await self.target(side) if on else self.link
        await self.send(link, wire.relaxation(side, on), changes=state.RELAX[side])
        await self.ask(link, wire.relaxation(side), "RR", side)

    async def relax_time(self, side: str, minutes: str) -> None:
        link = await self.target(side)
        await self.send(link, wire.relax_time(side, int(minutes)))
        await self.ask(link, wire.relax_time(side), "RS", side)

    async def relax_fast(self, side: str, on: bool) -> None:
        link = await self.target(side)
        await self.send(link, wire.speed(side, on))
        await self.ask(link, wire.relax_speed(side), "RX")

    async def relief(self, side: str, setting: str) -> None:
        link = await self.target(side)
        await self.send(link, wire.relief(side, app.RELIEF.index(setting)))
        await self.ask(link, wire.relief(side), "BS", side)

    def check_available(self, side: str) -> bool:
        # With both sides together the app addresses the left side.
        return side == "L" or self.available(side)

    async def self_check(self, side: str, on: bool) -> None:
        # With both sides together the app addresses the left side.
        link = await (self.ready() if side == "L" else self.target(side))
        await self.send(link, wire.self_check(side, on))
        await self.ask(link, wire.self_check(side), "LT", side)

    def choose_rounds(self, side: str, rounds: str) -> None:
        self.forward_controller_state_updates(state.ROUNDS[side](rounds))

    def _stop_care(self, side: str, part: str) -> wire.Request:
        """The app repeats the round count in its stop frame."""
        current = self._coordinator.controller_state
        total = current.get(state.CARE_TOTAL[side, part])
        chosen = current.get(state.ROUNDS[side]) or app.CARE_ROUNDS[0]
        return wire.care(side, part, total or int(chosen), run=False)

    async def care(self, side: str, part: str, on: bool) -> None:
        link = await self.target(side) if on else self.link
        chosen = self._coordinator.controller_state.get(state.ROUNDS[side]) or app.CARE_ROUNDS[0]
        request = wire.care(side, part, int(chosen)) if on else self._stop_care(side, part)
        await self.send(link, request, changes=state.CARE[side, part])
        await self.ask(link, wire.care(side, part), wire.CARE[part], side)

    # --- Posture ----------------------------------------------------------

    async def _posture_target(self, side: str) -> Link:
        """Lifting works on one side whose four zones have the same firmness."""
        link = await self.target(side)
        zones = await self.ask(link, wire.ZONES, "CZ", attempts=app.REPLY_ATTEMPTS, required=True)
        first = wire.SIDES.index(side) * 4
        if not isinstance(zones, tuple) or len(set(zones[first : first + 4])) != 1:
            raise invalid("king_care_zones")
        return link

    async def posture(
        self, side: str, part: str, up: bool, hold_ms: int | None = None
    ) -> None:
        """Start one lift. It runs on by itself, so pause it unless the bed ends it."""
        link = await self._posture_target(side)
        motion = state.MOTION[side, part]
        ended = False
        try:
            with self.sent_state(
                motion("raising" if up else "lowering"), is_current=lambda: self.current(link)
            ):
                request = wire.posture(side, part, "up" if up else "down")
                await self.send(link, request, changes=motion)
            if hold_ms is None:
                ended = await self._until_still(link, side, part)
            else:
                with suppress(TimeoutError):
                    async with asyncio.timeout(hold_ms / 1000):
                        await self._coordinator.cancel_command.wait()
        finally:
            if not ended:
                async with self.releasing(lambda: self.pause(side, part, link)):
                    pass

    async def _until_still(self, link: Link, side: str, part: str) -> bool:
        """Ask until the bed reports that the lift has ended, as the app does.

        A command waiting for another part ends the wait but not the lift: the
        app starts lifts side by side too, and STOP still pauses every one.
        False means the bed stopped answering, so the lift needs a pause.
        """
        loop = asyncio.get_running_loop()
        cancel = self._coordinator.cancel_command
        silent = still = 0
        while True:
            reading = await self.ask(link, wire.posture(side, part), wire.POSTURE[part], side)
            at_rest = isinstance(reading, tuple) and reading[0] in _POSTURE_STILL
            still = still + 1 if at_rest else 0
            # One idle report can predate the start of the lift.
            if still == 2:
                return True
            silent = 0 if reading is not None else silent + 1
            if silent == app.REPLY_ATTEMPTS:
                return False
            asked = loop.time()
            while (left := asked + app.FOLLOW_SECONDS - loop.time()) > 0:
                if self._coordinator.command_scheduler.has_pending:
                    link.reported.discard(state.MOTION[side, part])
                    return True
                with suppress(TimeoutError):
                    await asyncio.wait_for(cancel.wait(), min(left, app.FOLLOW_STEP))
                    raise asyncio.CancelledError

    async def pause(self, side: str, part: str, link: Link | None = None) -> None:
        link = link or self.link
        motion = state.MOTION[side, part]
        request = wire.posture(side, part, "pause")
        await self.send(link, request, cancel=asyncio.Event(), changes=motion)
        # Shown, not reported: the bed has not confirmed it. A release is not one of
        # the command's own frames, so sent_state would skip it.
        if motion not in link.reported:
            self.forward_controller_state_updates(motion("paused"))

    async def flat(self, side: str, on: bool) -> None:
        if not on:
            link = self.link
            request, stopped = wire.flat(side, False), state.FLAT[side]
            await self.send(link, request, cancel=asyncio.Event(), changes=stopped)
        else:
            link = await self._posture_target(side)
            levels = [
                await self.ask(
                    link,
                    wire.posture(side, part),
                    letters,
                    side,
                    attempts=app.REPLY_ATTEMPTS,
                    required=True,
                )
                for part, letters in wire.POSTURE.items()
            ]
            if all(isinstance(reading, tuple) and reading[1] == 0 for reading in levels):
                raise invalid("king_care_already_flat")
            await self.send(link, wire.flat(side, True), changes=state.FLAT[side])
        await self.ask(link, wire.flat(side), "SF", side)

    async def stop_all(self) -> None:
        """Send the stop frame of every program this session has not seen end."""
        link = self.link
        failure: Exception | None = None
        for program in tuple(self._programs(link)):
            if self.now(link, program.key) in program.still:
                continue
            try:
                await self.send(link, program.stop, cancel=asyncio.Event(), changes=program.key)
            except (BleakError, TimeoutError) as err:
                failure = failure or err
        if failure is not None:
            raise failure

    @property
    def supports_stop_all(self) -> bool:
        return True

    # --- Maintenance ------------------------------------------------------

    async def reset_cells(self) -> None:
        link = await self.ready()
        progress = await self.ask(link, wire.RESET_PROGRESS, "IN")
        if isinstance(progress, tuple) and progress[1]:
            raise invalid("king_care_resetting")
        await self.send(link, wire.RESET_CELLS)
        await self.ask(link, wire.RESET_PROGRESS, "IN")

    async def delete_sleep_data(self) -> None:
        """Erase the bed's sleep store for good, then set the clock as the app does."""
        link = await self.ready()
        await self.send(link, wire.DELETE_SLEEP_DATA)
        await asyncio.sleep(app.CLOCK_DELAY)
        await self.send(link, wire.clock(dt_util.now()), track=False)

    async def dismiss_alarm(self) -> None:
        await self.send(self.link, wire.DISMISS_ALARM)

    # --- Entities ---------------------------------------------------------

    @property
    def supports_motor_control(self) -> bool:
        return self.model.posture

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        if not self.model.posture:
            return ()
        return tuple(
            self._lift(side, part) for side in self.model.sleepers for part in app.PARTS
        )

    def _lift(self, side: str, part: str) -> MotorControlSpec:
        name = part if self.model.single else f"{app.SIDES[side]}_{part}"
        return MotorControlSpec(
            key=f"king_care_{app.SIDES[side]}_{part}",
            translation_key=name,
            open_fn=lambda ctrl: _live(ctrl).posture(side, part, True),
            close_fn=lambda ctrl: _live(ctrl).posture(side, part, False),
            stop_fn=lambda ctrl: _live(ctrl).pause(side, part),
            available_fn=lambda ctrl: _live(ctrl).available(side),
            timed_move_fn=lambda ctrl, up, ms: _live(ctrl).posture(side, part, up, ms),
        )

    @property
    def unavailable_controller_entity_keys(self) -> tuple[str, ...]:
        return tuple(
            f"controller_number_{key}"
            for (side, _zone), key in state.FIRMNESS.items()
            if side in self.model.sides and not self.available(side)
        )

    def controller_button_available(self, key: str) -> bool:
        return all(
            self.available(side)
            for side, name in app.SIDES.items()
            if key.startswith(f"king_care_{name}_")
        )

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        def spec(side: str, zone: str) -> ControllerNumberSpec:
            key = state.FIRMNESS[side, zone]
            return ControllerNumberSpec(
                key,
                state.name(key, self.model),
                key,
                1,
                9,
                1,
                lambda ctrl, level: _live(ctrl).set_firmness(side, zone, int(level)),
                card=CARD_FIRMNESS,
            )

        return tuple(spec(side, zone) for side in self.model.sides for zone in self.model.zones)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        def minutes(side: str) -> ControllerSelectSpec:
            key = state.MINUTES[side]
            return ControllerSelectSpec(
                key,
                state.name(key, self.model),
                key,
                app.RELAX_MINUTES,
                lambda ctrl, value: _live(ctrl).relax_time(side, value),
                available_fn=lambda ctrl: _live(ctrl).available(side),
                card=CARD_MASSAGE_TIMER,
            )

        def relief(side: str) -> ControllerSelectSpec:
            key = state.RELIEF[side]
            return ControllerSelectSpec(
                key,
                state.name(key, self.model),
                key,
                app.RELIEF,
                lambda ctrl, value: _live(ctrl).relief(side, value),
                available_fn=lambda ctrl: _live(ctrl).available(side),
            )

        def rounds(side: str) -> ControllerSelectSpec:
            key = state.ROUNDS[side]

            async def choose(ctrl: BedController, value: str) -> None:
                _live(ctrl).choose_rounds(side, value)

            return ControllerSelectSpec(
                key,
                state.name(key, self.model),
                key,
                app.CARE_ROUNDS,
                choose,
                local_select_fn=lambda value: self.choose_rounds(side, value),
            )

        sides = self.model.sides if self.model.comfort else ""
        specs = [build(side) for side in sides for build in (minutes, relief)]
        if self.model.posture:
            specs.extend(rounds(side) for side in self.model.sleepers)
        return tuple(specs)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        def relax(side: str) -> ControllerSwitchSpec:
            key = state.RELAX[side]
            return ControllerSwitchSpec(
                key,
                state.name(key, self.model),
                lambda ctrl, on: _live(ctrl).relax(side, on),
                key,
                "running",
                available_fn=lambda ctrl: _live(ctrl).available(side),
                card=CARD_MASSAGE,
            )

        def fast(side: str) -> ControllerSwitchSpec:
            key = state.FAST[side]
            return ControllerSwitchSpec(
                key,
                state.name(key, self.model),
                lambda ctrl, on: _live(ctrl).relax_fast(side, on),
                key,
                available_fn=lambda ctrl: _live(ctrl).available(side),
                card=CARD_MASSAGE,
            )

        def check(side: str) -> ControllerSwitchSpec:
            key = state.CHECK[side]
            return ControllerSwitchSpec(
                key,
                state.name(key, self.model),
                lambda ctrl, on: _live(ctrl).self_check(side, on),
                key,
                available_fn=lambda ctrl: _live(ctrl).check_available(side),
            )

        def care(side: str, part: str) -> ControllerSwitchSpec:
            key = state.CARE[side, part]
            return ControllerSwitchSpec(
                key,
                state.name(key, self.model),
                lambda ctrl, on: _live(ctrl).care(side, part, on),
                key,
                "running",
                available_fn=lambda ctrl: _live(ctrl).available(side),
                card=CARD_MASSAGE,
            )

        def flat(side: str) -> ControllerSwitchSpec:
            key = state.FLAT[side]
            return ControllerSwitchSpec(
                key,
                state.name(key, self.model),
                lambda ctrl, on: _live(ctrl).flat(side, on),
                key,
                available_fn=lambda ctrl: _live(ctrl).available(side),
            )

        both = self.model.comfort and not self.model.single
        specs = [relax(side) for side in self.model.sides if self.model.comfort]
        # A BEREX Standard mattress has one switch, also with two sleepers.
        specs.extend(check(side) for side in self.model.sleepers if side == "L" or both)
        if both:
            specs.extend(fast(side) for side in self.model.sleepers)
        if self.model.posture:
            for side in self.model.sleepers:
                specs.extend(care(side, part) for part in app.PARTS)
                specs.append(flat(side))
        if both:
            specs.append(
                ControllerSwitchSpec(
                    state.COMBINED,
                    state.COMBINED,
                    lambda ctrl, on: _live(ctrl).combine(on),
                    state.COMBINED,
                )
            )
        return tuple(specs)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return _buttons(self.model)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return state.sensors(self.model)

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return state.flags(self.model)


async def build_controller(ctx: BuildContext) -> KingCareController:
    model = app.MODELS.get(str(ctx.data.get(CONF_PRODUCT_TYPE)))
    if model is None:
        raise BedNotConnectedError("king_care_model")
    return KingCareController(ctx.coordinator, model, ctx.live_device_name)
