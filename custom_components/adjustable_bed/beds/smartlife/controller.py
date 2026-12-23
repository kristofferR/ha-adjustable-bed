"""KingKoil Smartlife air mattress. Every request stays on the initiating link."""

from __future__ import annotations

import asyncio
from datetime import date, time
from typing import TYPE_CHECKING

from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util

from ...card import CARD_FIRMNESS
from ...codec import smartlife as wire
from ...command_scheduler import note_frame_skipped
from ...const import CONF_PRODUCT_TYPE
from ...errors import BedCommandTimedOutError, BedNotConnectedError, invalid
from ...profiles import berex
from ...profiles import smartlife as app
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
)
from . import state
from .link import Link
from .records import SmartlifeRecords

if TYPE_CHECKING:
    from ..builder import BuildContext
    from ..lifecycle import ControllerSession


def _live(ctrl: BedController) -> SmartlifeController:
    return require_controller(ctrl, SmartlifeController)


def _number(side: str, zone: str) -> ControllerNumberSpec:
    key = state.FIRMNESS[side, zone]

    async def change(ctrl: BedController, level: float) -> None:
        if level not in range(1, 10):
            raise invalid("smartlife_level")
        await _live(ctrl).firmness(side, zone, int(level))

    return ControllerNumberSpec(key, key, key, 1, 9, 1, change, card=CARD_FIRMNESS)


def _memory(side: str, zone: str, save: bool) -> ControllerButtonSpec | None:
    name = app.SIDES[side] + (" " + app.ZONES[zone] if zone else "") + " firmness"
    key = state.FIRMNESS[side, zone]

    async def press(ctrl: BedController) -> None:
        await _live(ctrl).memory(side, zone, save)

    if save:
        return save_button(
            f"{key}_save",
            f"Save {name}",
            press,
            enforce_confirmation=True,
            confirmed_press_fn=press,
        )
    return catalog_button(f"{key}_recall", f"Recall {name}", press, kind=Kind.PRESET)


def _select(side: str, relief: bool) -> ControllerSelectSpec:
    key = (state.RELIEF if relief else state.DURATION)[side]
    return ControllerSelectSpec(
        key,
        key,
        key,
        app.RELIEF if relief else app.DURATIONS,
        lambda ctrl, v: _live(ctrl).setting(side, relief, v),
        available_fn=lambda ctrl: _live(ctrl).available(side),
    )


def _switch(side: str, kind: str) -> ControllerSwitchSpec:
    if kind == "check":
        check = state.CHECK[side]
        return ControllerSwitchSpec(
            check, check, lambda ctrl, on: _live(ctrl).self_check(side, on), check
        )
    key = (state.RELAX if kind == "relax" else state.RELIEF)[side]
    return ControllerSwitchSpec(
        key,
        key,
        lambda ctrl, on: (
            _live(ctrl).relaxation(side, on)
            if kind == "relax"
            else _live(ctrl).setting(side, True, "automatic" if on else "off")
        ),
        key,
        "activating" if kind == "relax" else "automatic",
        available_fn=lambda ctrl: _live(ctrl).available(side),
    )


def _confirmed(key: str, label: str, command: MotorCommandCallable) -> ControllerButtonSpec:
    return ControllerButtonSpec(
        key,
        label,
        command,
        translation_key=key,
        requires_confirmation=True,
        enforce_confirmation=True,
        confirmed_press_fn=command,
        config=True,
    )


class SmartlifeController(SmartlifeRecords):
    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        await self.request(self.link, wire.clock(dt_util.now()), track=True)

    @property
    def diagnostic_poll_interval(self) -> float:
        return app.POLL_SECONDS

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()
        link = self.link
        await self.request(link, wire.clock(dt_util.now()), wait=self.profile.cow, required=False)
        if self.profile.cow:
            await self.request(link, wire.MODE, required=False)
        for side in link.active:
            await self.request(link, wire.firmness(side), required=False)
        if self.profile.cow:
            bounds = await self.request(link, wire.DATES, required=False)
            if (
                isinstance(bounds, tuple)
                and isinstance(bounds[0], date)
                and isinstance(bounds[1], date)
            ):
                link.bounds = (bounds[0], bounds[1])

    async def _query(
        self, link: Link, request: wire.Request, *, retry: bool = False, pace: bool = False
    ) -> None:
        ok = await self.request(link, request, required=False)
        if ok is None and retry:
            ok = await self.request(link, request, required=False)
        if ok is not None and pace:
            await asyncio.sleep(app.SETTLE_SECONDS)

    def settings_wait(self) -> float:
        cold = self._link is None or all(
            self._coordinator.controller_state.get(state.DURATION[s]) in (None, "0")
            for s in self.profile.sides
        )
        return app.MOBILE_SETTINGS if cold else 0

    async def settings(self) -> None:
        link = self.link
        await self._query(link, wire.VERSION, retry=True)
        for side in "LR":
            await self._query(
                link, wire.self_check(side), retry=not self.profile.cow, pace=not self.profile.cow
            )
        for builder in (wire.relief, wire.duration):
            for side in link.active:
                await self._query(
                    link, builder(side), retry=not self.profile.cow, pace=not self.profile.cow
                )
        await self._query(link, wire.ZONES)
        await self._query(link, wire.MEMORIES)
        link.settings_read = True

    async def async_refresh_diagnostics(self) -> None:
        """The coordinator serializes and preempts polls. Never renew the idle timer."""
        link = self.link
        if link.failures > 5:
            # Disconnect cancels this very poll. Recover after it releases the command lock.
            self._coordinator.entry.async_create_background_task(
                self._coordinator.hass,
                self._coordinator.async_recover_unresponsive_session(
                    lambda: self.current(link) and link.failures > 5
                ),
                name="smartlife_notification_timeout",
            )
            return
        if link.bounds is not None:
            bounds, link.bounds = link.bounds, None
            await self.read_turns(bounds=bounds)
        if not link.settings_read:
            await self.settings()
        if link.updating_alarms():
            return
        if link.alarms is None:
            try:
                await self.refresh_list(link)
            except BedCommandTimedOutError, ServiceValidationError:
                # Incomplete alarm records cannot authorize writes or block live readings.
                pass
        # HA exposes both pressure panels (the tablet view), including in total mode.
        for side in "LR":
            await self._query(link, wire.pressure(side), pace=True)
        if self.profile.cow:
            await self._query(link, wire.MODE, retry=True)
            await self._query(link, wire.SPEED, retry=True)
        else:
            now = dt_util.now()
            if now.timestamp() - link.last_today >= 60 or now.date() != link.today:
                for side in "LR":
                    await self._query(link, wire.summary(side, now.date(), False), pace=side == "L")
                link.last_today, link.today = now.timestamp(), now.date()
        for builder in (wire.relaxation, wire.firmness):
            for side in link.active:
                await self._query(link, builder(side), pace=self.profile.cow)
        await self._query(link, wire.CALIBRATING)
        # A serialized equivalent of the detail tick while normal refresh is busy.
        if self.profile.cow:
            await self._query(link, wire.MEMORIES)
            if link.active == "LR":
                for side in "LR":
                    await self._query(link, wire.pressure(side))
        await self._query(link, wire.ZONES)
        if not self.profile.cow:
            await asyncio.sleep(app.REFRESH_DELAY)

    def available(self, side: str) -> bool:
        return not self.profile.cow or self._link is None or side in self._link.active

    @property
    def unavailable_controller_entity_keys(self) -> tuple[str, ...]:
        return tuple(
            f"controller_number_{key}"
            for (s, _), key in state.FIRMNESS.items()
            if not self.available(s)
        )

    def controller_button_available(self, key: str) -> bool:
        return all(
            self.available(side)
            for side, name in app.SIDES.items()
            if key.startswith(f"smartlife_{name}_")
        )

    async def _target(self, side: str) -> Link:
        link = self.link
        if side not in tuple(await self.active_sides(link)):
            note_frame_skipped()
            raise invalid("smartlife_side")
        return link

    async def firmness(self, side: str, zone: str, level: int) -> None:
        link = await self._target(side)
        await self._apply(link, side, zone, level, False)

    async def _apply(self, link: Link, side: str, zone: str, level: int, recall: bool) -> None:
        request = wire.firmness(side, level, zone=zone)
        if zone and recall:
            # The load callback launches both setters before waiting on the same prefix.
            await self.request(link, request, track=True, wait=False)
        await self.request(link, request, track=True)
        if not zone:
            await asyncio.sleep(app.SETTLE_SECONDS)
            await self.request(link, wire.firmness(side))

    async def memory(self, side: str, zone: str, save: bool) -> None:
        if not zone and not self.profile.cow:
            raise self.not_supported("whole-side firmness memory")
        link = await self._target(side)
        if save:
            await self.request(link, wire.ZONES if zone else wire.firmness(side))
            key = state.FIRMNESS[side, zone]
        else:
            await self.request(link, wire.MEMORIES)
            key = state.SAVED[side, zone]
        level = self._coordinator.controller_state.get(key)
        if not level or not 1 <= level <= 9:
            raise invalid("smartlife_level")
        if save:
            await self.request(link, wire.firmness(side, level, zone=zone, save=True), track=True)
            await self.request(link, wire.MEMORIES)
        else:
            await self._apply(link, side, zone, level, True)

    async def relaxation(self, side: str, on: bool) -> None:
        link = await self._target(side)
        current = await self.request(link, wire.relaxation(side))
        if current == ("activating" if on else "completed"):
            note_frame_skipped()
            return
        if current != ("completed" if on else "activating"):
            raise invalid("smartlife_busy")
        await self._set_relaxation(link, side, on)
        # A stop may replace this command while the mattress settles.
        try:
            await asyncio.wait_for(self._coordinator.cancel_command.wait(), app.RELAX_DELAY)
        except TimeoutError:
            await self.request(link, wire.relaxation(side))

    async def _set_relaxation(self, link: Link, side: str, on: bool) -> None:
        with self.sent_state(
            state.RELAX[side]("activating" if on else "finishing"),
            is_current=lambda: self.current(link) and side in link.active,
        ):
            await self.request(link, wire.relaxation(side, on), track=True)

    async def speed(self, on: bool) -> None:
        link = self.link
        for side in "LR":
            await self.request(link, wire.speed(side, on), track=True)

    async def setting(self, side: str, relief: bool, setting: str) -> None:
        link = await self._target(side)
        if relief and setting in (app.RELIEF if self.profile.cow else ("off", "automatic")):
            change, read = wire.relief(side, app.RELIEF.index(setting)), wire.relief(side)
        elif not relief and setting in app.DURATIONS:
            change, read = wire.duration(side, int(setting)), wire.duration(side)
        else:
            raise invalid("smartlife_level")
        await self.request(link, change, track=True)
        await asyncio.sleep(app.SETTLE_SECONDS)
        await self.request(link, read)

    async def self_check(self, side: str, value: bool | time) -> None:
        if side not in ("L", "R") or self.profile.cow != isinstance(value, bool):
            raise invalid("smartlife_side")
        link = self.link
        await self.request(link, wire.self_check(side, value), track=True)
        if not self.profile.cow:
            await asyncio.sleep(app.SETTLE_SECONDS)
        await self.request(link, wire.self_check(side))

    async def combine(self, on: bool) -> None:
        link = self.link
        if not self.profile.cow:
            raise invalid("smartlife_side")
        await self.request(link, wire.mode(on), track=True)
        link.combined = on
        self.forward_controller_state_updates(state.MODE(on))
        await asyncio.sleep(app.SETTLE_SECONDS)
        for builder in (wire.duration, wire.relief):
            for side in link.active:
                await self.request(link, builder(side))

    async def calibrate_pressure(self) -> None:
        link = self.link
        if await self.request(link, wire.CALIBRATING):
            raise invalid("smartlife_busy")
        await self.request(link, wire.CALIBRATE, track=True)
        await self.request(link, wire.CALIBRATING)

    async def scenario(self, action: str, side: str, level: int | None) -> None:
        """Run one due tablet step. The automation owns scheduling and cancellation."""
        link = self.link
        if await self.request(link, wire.CALIBRATING):
            raise invalid("smartlife_busy")
        if action in ("stop_scenario", "stop_and_calibrate"):
            stopped = False
            for target in "LR":
                if await self.request(link, wire.relaxation(target)) == "activating":
                    await self._set_relaxation(link, target, False)
                    await asyncio.sleep(app.SETTLE_SECONDS)
                    stopped = True
            if action == "stop_and_calibrate":
                if stopped:
                    await asyncio.sleep(app.SETTLE_SECONDS)
                await self.calibrate_pressure()
            return
        status = await self.request(link, wire.firmness(side))
        if not isinstance(status, tuple) or status[1]:
            raise invalid("smartlife_busy")
        current = await self.request(link, wire.relaxation(side))
        if (
            action == "scenario_level"
            and current == "completed"
            and level is not None
            and level in range(1, 10)
        ):
            await self.request(link, wire.firmness(side, int(level)), track=True)
        elif action == "scenario_start" and current != "activating":
            await self._set_relaxation(link, side, True)
        elif action == "scenario_stop" and current == "activating":
            await self._set_relaxation(link, side, False)
        else:
            raise invalid("smartlife_busy")

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        zones = ("",) if self.profile.mobile else ("", *app.ZONES)
        return tuple(_number(s, z) for s in self.profile.sides for z in zones)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return tuple(
            _select(s, r)
            for s in self.profile.sides
            for r in ((False, True) if self.profile.cow else (False,))
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        specs = [_switch(s, "relax") for s in self.profile.sides]
        specs.extend(
            _switch(s, "check" if self.profile.cow else "relief")
            for s in self.profile.sides
            if s != "C"
        )
        if self.profile.cow:
            specs.append(
                ControllerSwitchSpec(
                    state.SPEED, state.SPEED, lambda ctrl, on: _live(ctrl).speed(on), state.SPEED
                )
            )
        return tuple(specs)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons = [
            _memory(side, zone, save)
            for side in self.profile.sides
            for zone in ("", *app.ZONES)
            if not self.profile.mobile and (self.profile.cow or zone)
            for save in (True, False)
        ]
        buttons.extend(
            (
                _confirmed(
                    "smartlife_calibrate",
                    "Calibrate pressure",
                    lambda ctrl: _live(ctrl).calibrate_pressure(),
                ),
                ControllerButtonSpec(
                    "smartlife_refresh",
                    "Refresh mattress settings",
                    lambda ctrl: _live(ctrl).settings(),
                    translation_key="smartlife_refresh",
                    inspection=self.profile.mobile,
                    inspection_wait=self.settings_wait() if self.profile.mobile else None,
                    diagnostic=True,
                    entity_registry_enabled_default=False,
                ),
            )
        )
        if self.profile.cow:
            buttons.extend(
                (
                    _confirmed(
                        "smartlife_combine", "Combine sides", lambda ctrl: _live(ctrl).combine(True)
                    ),
                    _confirmed(
                        "smartlife_split", "Separate sides", lambda ctrl: _live(ctrl).combine(False)
                    ),
                )
            )
        return unique_buttons(buttons)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return state.sensors(self.profile)

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return state.flags(self.profile)


async def build_controller(ctx: BuildContext) -> BedController:
    key = ctx.data.get(CONF_PRODUCT_TYPE)
    if not isinstance(key, str) or key not in app.PROFILES:
        raise BedNotConnectedError("smartlife_receiver")
    profile = app.PROFILES[key]
    if profile.variant != (ctx.variant or "auto"):
        raise BedNotConnectedError("smartlife_receiver")
    if profile.variant == berex.APP:
        await ctx.preload("smartlife.berex")
        from .berex import BerexController

        return BerexController(ctx.coordinator, berex.MODELS[key], ctx.live_device_name)
    if profile.variant == app.IOBED:
        await ctx.preload("smartlife.iobed")
        from .iobed import IobedController

        return IobedController(ctx.coordinator, profile)
    if profile.mobile:
        await ctx.preload("smartlife.mobile")
        from .mobile import MobileController

        return MobileController(ctx.coordinator, profile)
    return SmartlifeController(ctx.coordinator, profile)
