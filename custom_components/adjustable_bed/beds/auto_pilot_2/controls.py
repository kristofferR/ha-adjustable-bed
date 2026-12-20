"""Local controls and independent timers for the three timed mattress features."""

from __future__ import annotations

import asyncio
import logging
from abc import abstractmethod
from collections.abc import Awaitable, Callable, Hashable
from contextvars import Context
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from weakref import WeakKeyDictionary

from bleak.exc import BleakError
from homeassistant.exceptions import HomeAssistantError

from ...card import CARD_FIRMNESS, CARD_MASSAGE, CARD_UTILITY
from ...codec import auto_pilot_2 as wire
from ...command_scheduler import copy_context_without_command
from ...controller_state import StateKey
from ...errors import failed, invalid
from ...profiles import auto_pilot_2 as app
from ...state_keys import MASSAGE_TIMER_MINUTES
from ..base import BedController
from ..cancellation import settled
from ..entity_specs import ControllerNumberSpec, ControllerSelectSpec, ControllerSwitchSpec
from .events import Waiter
from .link import Link, MattressLink

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)
SIDE = StateKey[str | None]("auto_pilot_2_side")
PROGRAM = StateKey[str | None]("auto_pilot_2_program")
MASSAGE = StateKey[str | None]("auto_pilot_2_massage_program")
FIRMNESS = StateKey[str | None]("auto_pilot_2_firmness")
HEAT = StateKey[int | None]("auto_pilot_2_heat_level")
INTENSITY = StateKey[int | None]("auto_pilot_2_intensity")
DURATION = StateKey[str | None]("auto_pilot_2_duration")
POWER = {
    name: StateKey[bool | None](f"auto_pilot_2_{name}")
    for name in ("heater", "vibration", "massage")
}


@dataclass(slots=True)
class Settings:
    side: int
    level: int = 5
    program: int = 0
    massage: int = 0
    minutes: int = 3
    massage_minutes: int = 3
    ends: dict[str, float] = field(default_factory=dict)


# A reconnect may replace the controller while a timed program is running.
_SETTINGS: WeakKeyDictionary[AdjustableBedCoordinator, Settings] = WeakKeyDictionary()


class Controls(MattressLink):
    def __init__(
        self, coordinator: AdjustableBedCoordinator, model: app.Model, layout: app.Layout
    ) -> None:
        super().__init__(coordinator, model, layout)
        self.settings = Settings(layout.sides[0])
        if isinstance(coordinator, Hashable):
            self.settings = _SETTINGS.setdefault(coordinator, self.settings)

    @property
    def supports_massage(self) -> bool:
        return self.profile.massage

    @property
    def auto_enable_massage(self) -> bool:
        return self.profile.massage

    @property
    def supports_massage_timer(self) -> bool:
        return self.profile.massage

    @property
    def massage_timer_is_assumed(self) -> bool:
        return True

    @property
    def massage_timer_options(self) -> list[int]:
        return list(app.DURATIONS) if self.profile.massage else []

    async def set_massage_timer(self, minutes: int) -> None:
        if minutes and minutes not in app.DURATIONS:
            raise invalid("auto_pilot_2_options")
        if minutes:
            self.settings.massage_minutes = minutes
        await self.timed("massage", bool(minutes))

    @property
    def features(self) -> tuple[str, ...]:
        return tuple(name for name in POWER if getattr(self.profile, name))

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        def build(feature: str) -> ControllerSwitchSpec:
            async def change(ctrl: BedController, on: bool) -> None:
                assert isinstance(ctrl, Controls)
                await ctrl.timed(feature, on)

            key = POWER[feature]
            return ControllerSwitchSpec(
                key,
                key,
                change,
                key,
                assumed_state=True,
                cancel_running=False,
                card=CARD_UTILITY if feature == "heater" else CARD_MASSAGE,
            )

        return tuple(map(build, self.features))

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        async def level(ctrl: BedController, value: float) -> None:
            assert isinstance(ctrl, Controls)
            ctrl.settings.level = int(value)
            ctrl.publish_levels()

        return tuple(
            ControllerNumberSpec(
                key,
                key,
                key,
                0,
                limit,
                1,
                level,
                assumed_state=True,
                cancel_running=False,
                card=CARD_UTILITY if key == HEAT else CARD_MASSAGE,
            )
            for key, limit, supported in (
                (HEAT, 5, self.profile.heater),
                (INTENSITY, 6, self.profile.vibration),
            )
            if supported
        )

    def publish_levels(self) -> None:
        if self.profile.heater:
            self.forward_controller_state_update(HEAT, min(5, self.settings.level))
        if self.profile.vibration:
            self.forward_controller_state_update(INTENSITY, self.settings.level)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        def choose(key: StateKey[str | None], options: tuple[str, ...]) -> ControllerSelectSpec:
            async def select(ctrl: BedController, value: str) -> None:
                assert isinstance(ctrl, Controls)
                if key == FIRMNESS:
                    await ctrl.apply(ctrl.settings.side, value)
                else:
                    ctrl.choose(key, value)

            return ControllerSelectSpec(
                key,
                key,
                key,
                options,
                select,
                cancel_running=False,
                local_select_fn=(lambda value: self.choose(key, value))
                if key != FIRMNESS
                else None,
                card=CARD_FIRMNESS
                if key == FIRMNESS
                else CARD_MASSAGE
                if key in (PROGRAM, MASSAGE)
                else CARD_UTILITY,
            )

        result = []
        if len(self.layout.sides) > 1 and (self.features or self.profile.firmness):
            result.append(choose(SIDE, wire.SIDES))
        if self.profile.heater or self.profile.vibration:
            result.append(choose(DURATION, tuple(str(n) for n in app.DURATIONS)))
        if self.profile.vibration:
            result.append(choose(PROGRAM, app.VIBRATION))
        if self.profile.massage:
            result.append(choose(MASSAGE, app.MASSAGE))
        if self.profile.firmness:
            result.append(choose(FIRMNESS, tuple(app.LEVELS)))
        return tuple(result)

    @abstractmethod
    async def apply(
        self, side: int, name: str, offsets: dict[str, dict[str, float]] | None = None
    ) -> None:
        raise NotImplementedError

    def choose(self, key: StateKey[str | None], value: str) -> None:
        if key == SIDE:
            self.settings.side = wire.SIDES.index(value)
            self.forward_controller_state_update(FIRMNESS, None)
        elif key == DURATION:
            self.settings.minutes = int(value)
        elif key == PROGRAM:
            self.settings.program = app.VIBRATION.index(value)
        elif key == MASSAGE:
            self.settings.massage = app.MASSAGE.index(value)
        self.forward_controller_state_update(key, value)

    def schedule(
        self, link: Link, key: str, delay: float, callback: Callable[[], Awaitable[None]]
    ) -> None:
        if old := link.timers.pop(key, None):
            old.cancel()

        async def attempt() -> None:
            # An expiry failure must not replace cancellation of the enclosing command.
            try:
                await callback()
            except BleakError, TimeoutError, HomeAssistantError:
                _LOGGER.warning("Could not stop expired mattress feature %s", key)

        async def expire() -> None:
            if link.timers.get(key) is handle and self.current(link):
                await settled(attempt(), context=copy_context_without_command())

        async def queued(controller: BedController) -> None:
            if controller is self and link.expired.get(key) is expire:
                del link.expired[key]
                await expire()

        def due() -> None:
            if self.current(link) and not link.closed.is_set():
                link.expired[key] = expire
                link.wake.set()
                self._coordinator.entry.async_create_background_task(
                    self._coordinator.hass,
                    self._coordinator.async_execute_controller_command(
                        queued, cancel_running=False, resource="*"
                    ),
                    name="auto_pilot_2_expiry",
                )

        handle = asyncio.get_running_loop().call_later(delay, due, context=Context())
        link.timers[key] = handle

    def _restore(self, link: Link, feature: str, remaining: float) -> None:
        self.schedule(
            link, feature, max(0, remaining), lambda: self.timed(feature, False, expiry=True)
        )

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        await super().start_notify(callback)
        link = self.live()
        s = self.settings
        self.publish_levels()
        self.forward_controller_state_updates(
            SIDE(wire.SIDES[s.side]),
            PROGRAM(app.VIBRATION[s.program]),
            MASSAGE(app.MASSAGE[s.massage]),
            DURATION(str(s.minutes)),
        )
        for feature, end in s.ends.items():
            if feature in self.features:
                self._restore(link, feature, end - asyncio.get_running_loop().time())
                self.forward_controller_state_update(POWER[feature], True)

    async def timed(self, feature: str, on: bool, *, expiry: bool = False) -> None:
        if feature not in self.features:
            raise invalid("auto_pilot_2_options")
        link = self.live()
        s = self.settings
        minutes = (s.massage_minutes if feature == "massage" else s.minutes) if on else 0
        if feature == "heater":
            frame = wire.heater(minutes, s.level)
        elif feature == "vibration":
            frame = wire.vibration(s.side, minutes, s.program, s.level)
        else:
            frame = wire.massage(s.side, minutes, s.massage)

        waiter = Waiter(wire.BOTH, 0, 0) if feature == "massage" and not on else None
        if waiter:
            await self.subscribe(link, wire.SERIAL)

        def admit() -> None:
            if waiter:
                link.events.register(waiter)

        def release_waiter() -> None:
            if waiter and not waiter.done.is_set():
                link.events.remove(waiter)

        def sent() -> None:
            if on:
                s.ends[feature] = asyncio.get_running_loop().time() + minutes * 60
                if self.current(link):
                    self._restore(link, feature, minutes * 60)
            else:
                s.ends.pop(feature, None)
                if old := link.timers.pop(feature, None):
                    old.cancel()

        updates = [POWER[feature](on)]
        if feature == "massage":
            updates.append(MASSAGE_TIMER_MINUTES(minutes))
        try:
            with self.sent_state(*updates, is_current=lambda: self.current(link)):
                await self.send(link, wire.SERIAL, frame, sent=sent, admit=admit, cleanup=expiry)
            if waiter and expiry:
                # Expiring massage must not hold a pending firmness command or its STOP.
                if old := link.timers.pop("massage_reply", None):
                    old.cancel()
                link.timers["massage_reply"] = asyncio.get_running_loop().call_later(
                    app.REPLY_SECONDS, release_waiter, context=Context()
                )
            elif waiter:
                await self.reply(link, waiter.done, app.REPLY_SECONDS)
        except TimeoutError:
            release_waiter()
            raise failed("auto_pilot_2_reply") from None
        except BaseException:
            release_waiter()
            raise
