"""Local profile setup, pressure measurements and two distinct calibration workflows."""

from __future__ import annotations

import asyncio
from bisect import bisect_right
from contextlib import suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, TypedDict

from bleak.exc import BleakError

from ...codec import auto_pilot_2 as wire
from ...const import CONF_AUTO_PILOT_LAYOUT, CONF_PRODUCT_TYPE
from ...errors import BedNotConnectedError, failed, invalid
from ...profiles import auto_pilot_2 as app
from ..cancellation import settled
from .controls import FIRMNESS, SIDE, Controls
from .events import Waiter, sides
from .link import PROGRESS, Link

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext


class Person(TypedDict, total=False):
    weight: float
    height: float
    age: int
    sex: str
    chambers: list[int]


class Calibration(TypedDict, total=False):
    owned: bool
    calibrated: bool
    identified: bool
    override: bool
    effective: list[int]
    baseline: list[int]
    current: list[int]
    effective_levels: list[int]
    baseline_levels: list[int]
    initial: str


@dataclass(slots=True)
class Change:
    level: str | None = None
    shoulder: int = 0
    lumbar: int = 0

    def changed(self, profile: Calibration) -> bool:
        return bool(
            (self.level and "initial" in profile and self.level != profile["initial"])
            or self.shoulder
            or self.lumbar
            or ("current" in profile and profile["current"] != profile["effective"])
        )


class AutoPilotController(Controls):
    def __init__(
        self, coordinator: AdjustableBedCoordinator, model: app.Model, layout: app.Layout
    ) -> None:
        super().__init__(coordinator, model, layout)
        self.touched: dict[int, Change] = {}
        self.prepared: int | None = None
        self.postures: set[int] = set()
        self.active: Waiter | None = None

    def selection(self, side: str | None) -> int:
        selected = wire.SIDES.index(side) if side is not None else self.settings.side
        if selected not in self.layout.sides:
            raise invalid("auto_pilot_2_options")
        return selected

    def status(self) -> dict[str, Any]:
        status = super().status()
        latest = self.live().status
        angles = latest.angles if latest and latest.angles else (0, 0)
        return {
            **status,
            "side": wire.SIDES[self.settings.side],
            "occupied": [angle > 2 for angle in angles],
            "sensor_percent": [
                20 * bisect_right((2, 5, 7, 11, 15), angle)
                for angle in (angles if self.layout.mode == 0xAF else angles[:1])
            ],
            "touched": [wire.SIDES[i] for i in self.touched],
            "chambers": self.profile.chambers,
            "visible_pressures": latest.pressures[::2]
            if latest and self.profile.chambers == app.FOUR
            else (),
        }

    async def configure(self, side: int, people: dict[str, Person], *, rotate: bool) -> None:
        link = self.live()
        mode = self.layout.mode
        if not self.profile.setup or not people:
            raise invalid("auto_pilot_2_options")
        if any("chambers" in row for row in people.values()) and not self.profile.legacy:
            raise invalid("auto_pilot_2_options")
        metrics = {key: wire.metrics(row["weight"], row["height"]) for key, row in people.items()}
        frames = []
        if rotate:
            if not people.keys() <= {wire.SIDES[i] for i in self.layout.sides if i != wire.BOTH}:
                raise invalid("auto_pilot_2_options")
            left = metrics.get("left", bytes(4))
            if "left" in people:
                frames.append(
                    ("left", wire.paired(mode, left if "right" in people else bytes(4), left))
                )
            if "right" in people:
                frames.append(("right", wire.paired(mode, metrics["right"], left)))
        else:
            key = wire.SIDES[side]
            if set(people) != {key}:
                raise invalid("auto_pilot_2_options")
            row = people[key]
            if link.firmware.at_least(5):
                if "age" not in row or "sex" not in row:
                    raise invalid("auto_pilot_2_options")
                frame = wire.individual(
                    mode, side, metrics[key], row["age"], row["sex"] == "female"
                )
            else:
                frame = wire.paired(mode, metrics[key], metrics[key])
            frames.append((key, frame))

        def progress(data: bytes) -> bool:
            nonlocal previous
            value = wire.legacy_progress(data, previous)
            if value is None:
                return False
            if value >= 0:
                previous = value
                self.forward_controller_state_update(PROGRESS, value)
            return value in (-1, 100)

        if any(row.get("chambers") for row in people.values()):
            channel = link.channels.get(wire.LEGACY)
            if (
                channel is None
                or "write" not in channel.properties
                or not {"notify", "indicate"}.intersection(channel.properties)
            ):
                raise BedNotConnectedError("auto_pilot_2_channel")
        self.clear_changes()
        for key, frame in frames:
            await self.exchange(link, wire.PROFILE, frame, lambda _: True)
            if levels := people[key].get("chambers"):
                previous = 0
                result = await self.exchange(
                    link, wire.LEGACY, wire.chambers(mode, levels), progress, app.LEGACY_SECONDS
                )
                if wire.legacy_progress(result, previous) != 100:
                    raise failed("auto_pilot_2_reply")

    async def calibrate_sensors(self) -> None:
        if not self.profile.sensors:
            raise invalid("auto_pilot_2_options")

        def received(frame: bytes) -> bool:
            return bool(wire.serial_data(frame, 8))

        reply = await self.exchange(self.live(), wire.SERIAL, wire.ACCELEROMETERS, received)
        if (wire.serial_data(reply, 8) or b"")[:1] != b"\x01":
            raise failed("auto_pilot_2_reply")

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self.touched.clear()
        self.prepared = None
        self.postures.clear()

    async def stop_notify(self) -> None:
        if self.link and self.current(self.link) and "pressures" in self.link.timers:
            with suppress(BleakError, BedNotConnectedError, TimeoutError):
                await settled(self.stop_pressures())
        await super().stop_notify()

    async def stop_pressures(self) -> None:
        link = self.live()
        if old := link.timers.pop("pressures", None):
            old.cancel()
        if wire.PRESSURE in link.subscriptions:
            try:
                await self.send(link, wire.PRESSURE, wire.STOP_PRESSURES, cleanup=True)
            finally:
                await self.unsubscribe(link, wire.PRESSURE)

    async def pressures(self, side: int) -> None:
        link = self.live()
        await self.stop_pressures()
        link.live.clear()
        await self.subscribe(link, wire.PRESSURE)
        try:
            await self.send(link, wire.PRESSURE, wire.pressures(side, app.LIVE_SECONDS, 2000))
        except BaseException:
            if self.current(link):
                await settled(self.stop_pressures())
            raise
        self.schedule(link, "pressures", app.LIVE_SECONDS, self.stop_pressures)

    async def measure(self, link: Link, side: int, seconds: int) -> list[float]:
        await self.stop_pressures()
        link.sample = None
        link.sampling = side
        samples: list[tuple[int, ...]] = []

        async def poll(duration: int) -> None:
            for _ in range(duration * 10):
                await self.wait(link, asyncio.sleep(0.1))
                if link.sample is not None:
                    samples.append(link.sample.valves)

        try:
            await self.subscribe(link, wire.PRESSURE)
            try:
                await self.send(link, wire.PRESSURE, wire.pressures(side, seconds))
                await poll(seconds)
            finally:
                if self.current(link):
                    await settled(self.stop_pressures())
            # Both workflows poll the last matching sample through the settling time.
            await poll(2)
        finally:
            link.sampling = None
            link.sample = None
        if not samples:
            raise failed("auto_pilot_2_sample")
        return [sum(values) / len(values) for values in zip(*samples, strict=True)]

    async def _store(self, link: Link, side: int, selector: int) -> bool:
        try:
            await self.exchange(
                link, wire.CALIBRATION, link.firmware.store(side, selector), wire.calibration_reply
            )
        except TimeoutError, BleakError, BedNotConnectedError:
            return False
        return True

    def clear_changes(self) -> None:
        self.touched.clear()
        self.prepared = None
        self.postures.clear()
        self.forward_controller_state_update(FIRMNESS, None)

    def request_stop(self, side: str | None) -> Waiter | None:
        if (waiter := self.active) is None:
            return None
        target = self.selection(side)
        if waiter.stop_side is not None:
            if waiter.stop_side not in (target, wire.BOTH):
                raise failed("auto_pilot_2_stop")
            return waiter
        if side is not None:
            self.choose(SIDE, side)
        waiter.stop_side = target
        waiter.done.set()
        self.live().wake.set()
        return waiter

    async def _levels(
        self, link: Link, side: int, levels: list[int], *, stoppable: bool = False
    ) -> bool:
        waiter = Waiter(side, 8, 7, self.layout.key == "single")
        if stoppable:
            self.active = waiter
        try:
            await self.command(
                link, link.firmware.apply(side, levels), waiter, app.FIRMNESS_SECONDS
            )
            if waiter.stop_side is None:
                self.forward_controller_state_update(PROGRESS, 100)
                return True
            return False
        finally:
            if stoppable:
                self.active = None
                if (
                    waiter.submitted
                    and (waiter.stop_side is not None or not waiter.done.is_set())
                    and self.current(link)
                    and not link.closed.is_set()
                ):
                    self.forward_controller_state_update(FIRMNESS, None)
                    # Only an explicit stop follows the current side selection.
                    target = waiter.stop_side if waiter.stop_side is not None else side
                    await settled(
                        self.send(
                            link,
                            wire.SERIAL,
                            wire.firmness(target, 1, bytes(8)),
                            cleanup=True,
                            admit=lambda: link.events.register(Waiter(target, 8, 1)),
                        )
                    )
                    waiter.stop_sent = True

    async def apply(
        self, side: int, name: str, offsets: dict[str, dict[str, float]] | None = None
    ) -> None:
        if not self.profile.firmness:
            raise invalid("auto_pilot_2_options")
        link = self.live()
        self.prepared = None
        applied = False
        with self.sent_state(
            FIRMNESS(name),
            is_current=lambda: applied and self.current(link) and side == self.settings.side,
        ):
            for target in self.layout.targets(side):
                mapping = (offsets or {}).get(wire.SIDES[target], (offsets or {}).get("default"))
                if not await self._levels(link, target, app.level(name, mapping), stoppable=True):
                    return
                self.touched.setdefault(target, Change()).level = name
            applied = True

    async def fine(self, side: int, shoulder: int, lumbar: int, *, guided: bool = False) -> None:
        link = self.live()
        if not self.profile.firmness or not link.firmware.at_least(5):
            raise invalid("auto_pilot_2_options")
        if not guided:
            self.prepared = None
        for target in self.layout.targets(side):
            change = Change() if guided else self.touched.setdefault(target, Change())
            if not guided and (shoulder, lumbar) == (change.shoulder, change.lumbar):
                continue
            frame = wire.fine(target, shoulder - change.shoulder, lumbar - change.lumbar)
            await self.command(
                link, frame, Waiter(target, 8, 6, self.layout.key == "single"), app.FINE_SECONDS
            )
            change.shoulder, change.lumbar = shoulder, lumbar

    async def guided(
        self,
        side: int,
        step: str,
        levels: list[int] | None = None,
        shoulder: int = 0,
        lumbar: int = 0,
    ) -> dict[str, Any]:
        link = self.live()
        if not self.profile.firmness or self.layout.targets(side) != (side,):
            raise invalid("auto_pilot_2_options")
        sample_side = wire.RIGHT if side == wire.RIGHT else wire.LEFT
        if step == "prepare":
            self.clear_changes()
            await self.stop_pressures()
            await self.send(link, wire.SERIAL, link.firmware.prepare(sample_side))
            await self.wait(link, asyncio.sleep(app.PREPARE_SECONDS))
            values = await self.measure(link, sample_side, app.EMPTY_SECONDS)
            self.prepared = side
            return {"empty": values}
        if self.prepared != side:
            raise invalid("auto_pilot_2_stage")
        if step == "guided_levels":
            await self._levels(link, side, levels or [2] * 4)
            return {"result": "applied"}
        if step == "guided_fine":
            await self.fine(side, shoulder, lumbar, guided=True)
            return {"result": "applied"}
        selector = {"back": 1, "lateral": 2, "finish": 0}[step]
        if not selector and self.postures != {1, 2}:
            raise invalid("auto_pilot_2_stage")
        sample = await self.measure(
            link, sample_side, app.POSTURE_SECONDS if selector else app.EMPTY_SECONDS
        )
        replied = await self._store(link, side, selector)
        if selector:
            await self.wait(link, asyncio.sleep(2))
            self.postures.add(selector)
        else:
            self.clear_changes()
        return {"pressures": sample, "reply_received": replied}

    async def finalize(
        self, side: int, action: str, profiles: dict[str, Calibration]
    ) -> dict[str, Any]:
        link = self.live()
        angles = link.status.angles if link.status and link.status.angles else (0, 0)
        if any(angles[i] > 2 for i in sides(side)):
            raise invalid("auto_pilot_2_empty")
        rows = {i: profiles.get(wire.SIDES[i], Calibration()) for i in self.touched}
        if (
            not rows
            or any(
                not p.get("owned")
                or not p.get("calibrated")
                or not p.get("baseline")
                or not p.get("effective")
                or (action == "save" and not p.get("current"))
                for p in rows.values()
            )
            or not any(change.changed(rows[i]) for i, change in self.touched.items())
            or (action == "restore" and not any(p.get("override") for p in rows.values()))
        ):
            raise invalid("auto_pilot_2_stage")
        results: dict[str, Any] = {}
        for target, row in rows.items():
            key = wire.SIDES[target]
            if action == "save":
                if not row.get("identified"):
                    results[key] = "skipped"
                    continue
                sample_side = wire.RIGHT if target == wire.RIGHT else wire.LEFT
                values = await self.measure(link, sample_side, app.EMPTY_SECONDS)
                replied = await self._store(link, sample_side, 0)
                results[key] = {"pressures": values, "reply_received": replied}
            else:
                levels = (
                    row.get("baseline_levels")
                    if action == "restore"
                    else row.get("effective_levels")
                )
                if not levels:
                    results[key] = "skipped"
                    continue
                await self._levels(link, target, levels)
                results[key] = "applied"
            self.touched.pop(target)
        if action == "save":
            await self.wait(link, asyncio.sleep(2))
        self.forward_controller_state_update(FIRMNESS, None)
        return results


async def build_controller(ctx: BuildContext) -> AutoPilotController:
    model = ctx.data.get(CONF_PRODUCT_TYPE)
    layout = ctx.data.get(CONF_AUTO_PILOT_LAYOUT)
    if (
        not isinstance(model, str)
        or model not in app.MODELS
        or not isinstance(layout, str)
        or layout not in app.LAYOUTS
    ):
        raise BedNotConnectedError("auto_pilot_2_options")
    return AutoPilotController(ctx.coordinator, app.MODELS[model], app.Layout(layout))
