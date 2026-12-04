"""Taly temperature operations that span multiple addressed replies."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ...codec import taly as wire
from ...errors import invalid
from ...profiles import taly

if TYPE_CHECKING:
    from collections.abc import Callable

    from .controller import TalyController, Target
    from .transport import Link

FAMILY = wire.Family.TEMPERATURE
GEARS = {1: range(28, 46), 2: range(10, 23)}


class _TemperatureStopped(ConnectionError):
    """The unit no longer needs its previous execution resumed."""


def _state(reply: wire.Reply) -> bool:
    return wire.temperature_state(reply) is not None


def _info(reply: wire.Reply) -> bool:
    return reply.is_kind(FAMILY, 0, 0) and _state(reply)


def _schedule_event(reply: wire.Reply) -> bool:
    return wire.temperature_schedule(reply) is not None or (
        reply.is_kind(FAMILY, 0, 0x13) and len(reply.raw) >= 11
    )


async def _schedule(
    controller: TalyController,
    link: Link,
    target: Target,
) -> wire.TemperatureSchedule:
    reply = await controller.request_target(
        link,
        target,
        wire.temperature(0x11, length=20),
        lambda value: wire.temperature_schedule(value) is not None,
        timeout=0.5,
        attempts=6,
    )
    schedule = wire.temperature_schedule(reply)
    assert schedule is not None
    return schedule


@dataclass(frozen=True, slots=True)
class TemperatureAction:
    operation: str
    side: str = ""
    mode: int = 2
    gear: int | None = None
    duration: int = 1
    enabled: bool = True
    subordinate: bool = False
    hour: int = 0
    minute: int = 0
    cold_gear: int = 10
    hot_gear: int = 28
    cold_slave: int = 0
    hot_slave: int = 0
    cold_duration: int = 1
    hot_duration: int = 1

    def validate(self, controller: TalyController) -> None:
        controller.target(FAMILY, self.side)
        v1 = controller.profile.key == taly.MONO_V1
        stereo = controller.profile.key == taly.STEREO
        if (
            (self.operation in ("save_schedule", "subordinate") and v1)
            or (self.operation in ("run", "save_alarm") and not v1)
            or (
                not stereo
                and (
                    self.subordinate
                    or self.cold_slave
                    or self.hot_slave
                    or self.operation == "subordinate"
                )
            )
            or (self.gear is not None and self.gear not in GEARS[self.mode])
            or self.cold_gear not in GEARS[2]
            or self.hot_gear not in GEARS[1]
        ):
            raise invalid("taly_invalid_setting")

    async def execute(self, controller: TalyController) -> None:
        self.validate(controller)
        target = controller.target(FAMILY, self.side)
        v1 = controller.profile.key == taly.MONO_V1
        async with controller.transaction() as link:

            async def send(frame: bytes) -> None:
                await controller.send_target(link, target, frame)

            async def execution(
                mode: int,
                gear: int,
                duration: int,
                *,
                boost: bool = False,
                on_admit: Callable[[], None] | None = None,
            ) -> None:
                await controller.request_target(
                    link,
                    target,
                    wire.temperature_execution(mode, gear, duration, boost=boost),
                    lambda reply: (
                        (
                            reply.is_kind(FAMILY, 0, {0: 6, 1: 4, 2: 5}[mode])
                            and len(reply.raw) >= 11
                            and reply.raw[10] == gear
                        )
                        or wire.temperature_state(reply) == (3 if boost else mode)
                    ),
                    timeout=0.5,
                    attempts=6,
                    on_admit=on_admit,
                )

            match self.operation:
                case "refresh":
                    await controller.request_target(
                        link, target, wire.temperature(0), _info, timeout=0.5, attempts=6
                    )
                    if v1:
                        await self._read_history(controller, link, target)
                    else:
                        if controller.profile.key == taly.STEREO:
                            await controller.request_target(
                                link,
                                target,
                                wire.temperature(0x10),
                                lambda reply: (
                                    (reply.is_kind(FAMILY, 0, 0x10) and len(reply.raw) >= 12)
                                    or (reply.is_kind(FAMILY, 0, 0x0D) and len(reply.raw) >= 11)
                                ),
                                timeout=0.5,
                                attempts=6,
                            )
                        await _schedule(controller, link, target)
                case "save_schedule":
                    flags = int(self.enabled) | (0x10 if self.subordinate else 0)
                    schedule = wire.TemperatureSchedule(
                        self.mode,
                        flags,
                        self.cold_gear,
                        self.cold_slave,
                        self.hot_gear,
                        self.hot_slave,
                        self.cold_duration,
                        self.hot_duration,
                    )
                    await controller.request_target(
                        link, target, schedule.encode(), _schedule_event, timeout=0.5, attempts=6
                    )
                    await asyncio.sleep(0.15)
                    gear = schedule.hot if self.mode == 1 else schedule.cold
                    slave = schedule.hot_slave if self.mode == 1 else schedule.cold_slave
                    await send(
                        wire.temperature_alarm(self.hour, self.minute, self.mode, gear, slave)
                    )
                    await asyncio.sleep(0.1)
                    await send(wire.temperature(0))
                case "save_alarm":

                    def require_running() -> None:
                        if not controller.temperature_running(link, target):
                            raise _TemperatureStopped

                    await controller.request_target(
                        link,
                        target,
                        wire.temperature(0),
                        _state,
                        timeout=0.5,
                        attempts=6,
                    )
                    active = controller.temperature_running(link, target)
                    settings = None
                    if self.enabled or active:
                        if self.gear is not None:
                            settings = (self.mode, self.gear, self.duration)
                        elif self.enabled:
                            settings = await self._last_execution(controller, link, target)
                        else:
                            with suppress(_TemperatureStopped):
                                settings = await self._last_execution(
                                    controller, link, target, on_admit=require_running
                                )
                    if self.enabled and settings is not None:
                        await send(
                            wire.temperature_alarm(
                                self.hour,
                                self.minute,
                                settings[0],
                                settings[1],
                                0,
                            )
                        )
                        await asyncio.sleep(0.1)
                    await controller.request_target(
                        link,
                        target,
                        wire.temperature(3, bytes((0, 0, self.enabled))),
                        lambda reply: (
                            reply.is_kind(FAMILY, 0, 3)
                            and len(reply.raw) >= 11
                            and bool(reply.raw[10]) == self.enabled
                        ),
                        timeout=0.5,
                        attempts=6,
                    )
                    if (
                        active
                        and settings is not None
                        and controller.temperature_running(link, target)
                    ):
                        await asyncio.sleep(0.1)
                        with suppress(_TemperatureStopped):
                            try:
                                await execution(
                                    settings[0], settings[1], 1, on_admit=require_running
                                )
                            except TimeoutError:
                                require_running()
                                raise
                case "run" if v1:
                    if self.gear is None:
                        mode, gear, duration = await self._last_execution(controller, link, target)
                    else:
                        mode, gear, duration = self.mode, self.gear, self.duration
                    await execution(mode, gear, duration)
                case "super_cool" if v1:
                    gear = self.gear
                    if gear is None:
                        history = await self._read_history(controller, link, target)
                        gear = history.cold_gear
                    if gear not in GEARS[2]:
                        raise invalid("taly_invalid_setting")
                    await execution(2, gear, 1, boost=True)
                case "super_cool":
                    schedule = await _schedule(controller, link, target)
                    if schedule.cold not in GEARS[2]:
                        raise invalid("taly_invalid_setting")
                    await asyncio.sleep(0.1)
                    await execution(2, schedule.cold, 1, boost=True)
                case "stop" if v1:
                    await execution(0, 0, 1)
                case "start" | "stop" | "subordinate" if not v1:
                    flags = 0
                    if self.operation == "start":
                        flags = 1
                        if controller.profile.key == taly.STEREO and (
                            self.subordinate or controller.feedback(target).get("subordinate_gear")
                        ):
                            flags = 0x11
                    if self.operation == "subordinate":
                        reply = await controller.request_target(
                            link,
                            target,
                            wire.temperature(0),
                            _state,
                            timeout=0.5,
                            attempts=6,
                        )
                        if wire.temperature_state(reply) not in (1, 2, 3):
                            raise invalid("taly_target_unavailable")
                        flags = 0x11 if self.enabled else 1
                    await send(wire.temperature(0x13, bytes((0, 0, flags)), length=20))
                    await asyncio.sleep(0.1)
                    await send(wire.temperature(0))
                case _:
                    raise invalid("taly_invalid_setting")

    @staticmethod
    async def _read_history(
        controller: TalyController,
        link: Link,
        target: Target,
        *,
        on_admit: Callable[[], None] | None = None,
    ) -> wire.TemperatureHistory:
        reply = await controller.request_target(
            link,
            target,
            wire.temperature(0x0A),
            lambda value: wire.temperature_history(value) is not None,
            timeout=0.5,
            attempts=6,
            on_admit=on_admit,
        )
        history = wire.temperature_history(reply)
        assert history is not None
        return history

    async def _last_execution(
        self,
        controller: TalyController,
        link: Link,
        target: Target,
        *,
        on_admit: Callable[[], None] | None = None,
    ) -> tuple[int, int, int]:
        try:
            history = await self._read_history(controller, link, target, on_admit=on_admit)
        except TimeoutError:
            if on_admit is not None:
                on_admit()
            raise
        if on_admit is not None:
            on_admit()
        mode = history.mode
        gear, duration = (
            (history.hot_gear, history.hot_duration)
            if mode == 1
            else (history.cold_gear, history.cold_duration)
        )
        if mode not in GEARS or gear not in GEARS[mode] or duration not in range(3):
            raise invalid("taly_invalid_setting")
        return mode, gear, duration
