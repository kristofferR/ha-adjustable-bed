"""Aireloom mattress actions. No calibration, clock or pressure writes during setup."""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any
from weakref import WeakKeyDictionary

from ...codec import aireloom_adapt as wire
from ...const import CONF_PRODUCT_TYPE
from ...errors import BedNotConnectedError, failed, invalid
from ...profiles import aireloom_adapt as app
from ..cancellation import cancellable
from .link import Link, MattressLink

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext


@dataclass(slots=True)
class TestRun:
    address: str
    layout: str
    baseline: tuple[int, ...]
    deadline: float | None = None
    compared: bool = False


# Controllers can be rebuilt between interactive steps. Keep no samples on disk.
_TESTS: WeakKeyDictionary[AdjustableBedCoordinator, TestRun] = WeakKeyDictionary()
_DOWNLOADS: WeakKeyDictionary[AdjustableBedCoordinator, str] = WeakKeyDictionary()


class AireloomAdaptController(MattressLink[app.Layout]):
    def _gate(self, link: Link) -> None:
        if not app.eligible(self.live(link).revision):
            raise invalid("aireloom_adapt_revision")

    def _idle(self, link: Link) -> None:
        self._gate(link)
        if not link.latest or any(link.latest.states):
            raise invalid("aireloom_adapt_busy")

    async def _sample(self, link: Link) -> wire.Status:
        queue = link.samples or asyncio.Queue[wire.Status](maxsize=1)
        link.samples = queue
        try:
            if queue.empty():
                await self.read(link, wire.STATUS)
            async with asyncio.timeout(app.SUMMARY_SECONDS):
                value = await cancellable(queue.get(), link.closed)
            self.live(link)
            return value
        finally:
            link.samples = None

    async def status(self) -> dict[str, Any]:
        link = self.live()
        await self.refresh(link)
        self._gate(link)
        if not (sample := link.latest):
            raise failed("aireloom_adapt_reply")
        return {
            **asdict(sample),
            "moving": sample.moving,
            "second_active": sample.second_active,
            "targets": [asdict(v) for v in link.targets],
            "display": app.display(self.profile, sample, link.targets),
            "clock": link.epoch,
            "device_date": link.device_date,
            "hardware": link.hardware,
            "firmware": link.firmware,
            "software": link.revision,
            "additional_revision": link.extra,
        }

    async def configuration(self) -> dict[str, Any]:
        link = self.live()
        result = await self.serial(link, wire.CONFIG)
        if result["result"] != "failed":
            await asyncio.sleep(app.CONFIG_REFRESH_SECONDS)
            await self.refresh(link)
            self._gate(link)
        return result

    def selection(self, side: str | None, source: str | None = None) -> str:
        if side is None and len(self.profile.sides) == 1:
            side = self.profile.sides[0]
        if side not in self.profile.sides or (
            self.profile.key == "4" and side == "both" and source not in (None, "saved")
        ):
            raise invalid("aireloom_adapt_options")
        return side

    async def measure(self, side: str | None) -> dict[str, Any]:
        selected = self.selection(side)
        link = self.live()
        self._gate(link)
        await asyncio.sleep(1)
        zones = {"both": range(12), "left": range(6), "right": range(6, 12)}[selected]
        queue = asyncio.Queue[wire.Status](maxsize=13)
        link.samples = queue
        try:
            async with asyncio.timeout(30):
                for _ in range(3):
                    baseline = await cancellable(queue.get(), link.closed)
                count = 0
                for _ in range(10):
                    sample = await cancellable(queue.get(), link.closed)
                    if sum(bool(sample.occupied & (1 << i)) for i in zones) >= 2:
                        count += 1
                    if count == 5:
                        self._gate(link)
                        delta = [max(0, sample.pressures[i] - baseline.pressures[i]) for i in zones]
                        return {
                            "pressure_change_mb": delta
                            if selected == "both"
                            else [x for d in delta for x in (d, d)]
                        }
        finally:
            link.samples = None
        raise failed("aireloom_adapt_reply")

    async def _profile(
        self, link: Link, mode: int, values: tuple[int, ...], *, test: bool = False
    ) -> dict[str, Any]:
        frame = app.profile_frame(mode, values)

        def guard(current: Link) -> None:
            if test:
                self._eligible_test(current)
            elif mode == 15:
                self._idle(current)
                # The first summary sample proposes the correction. Never send
                # it if the latest readings or targets now call for another one.
                if (
                    current.latest is None
                    or not current.targets
                    or self.profile.correction(current.targets, current.latest) != values
                ):
                    raise invalid("aireloom_adapt_changed")
            else:
                self._gate(current)

        def feed(data: bytes) -> str | None:
            result = reply.feed(data)
            if test and result == "reported":
                # A live sample may follow the response before the write returns.
                link.samples = asyncio.Queue(maxsize=1)
            return result

        for _ in range(app.ATTEMPTS):
            if test:
                await asyncio.sleep(app.TEST_WRITE_SECONDS)
            reply = wire.ProfileReply()
            result = await self.exchange(link, wire.PROFILE, frame, feed, guard=guard)
            # Retry only definite rejection, never ambiguous delivery.
            if result not in ("checksum", "sync"):
                break
        response: dict[str, Any] = {"result": result, "targets": [asdict(v) for v in reply.values]}
        if reply.progress:
            response["progress"] = [(status, asdict(value)) for status, value in reply.progress]
        if result == "errors":
            response["faults"] = reply.faults()
            if reply.flags and reply.sensors and len(reply.sensors) == 13:
                response["sensors"] = list(reply.sensors)
        return response

    async def apply_profile(
        self,
        side: str | None,
        source: str,
        digits: str,
        weight: float | None = None,
        height: float | None = None,
        imperial: bool = False,
        inches: int | None = None,
    ) -> dict[str, Any]:
        selected = self.selection(side, source)
        values = app.levels(source, digits, selected)
        link = self.live()
        self._gate(link)
        metrics = app.metrics(source, imperial, weight, height, inches)
        self.require(link, wire.PROFILE, wire.CLOCK)
        _TESTS.pop(self._coordinator, None)
        calibration = {}
        if metrics:
            for target in ("left", "right") if selected == "both" else (selected,):
                self._gate(link)
                response = await self.serial(
                    link, wire.calibration(target, *metrics), guard=self._gate
                )
                calibration[target] = response["result"]
                if response["result"] != "calibrated":
                    return {"calibration": calibration, "result": "profile_not_sent"}
        self._gate(link)
        report = await self._profile(link, self.profile.mode, values)
        if report["result"] == "reported":
            self.live(link)
            await self.sync_clock()
        return {**report, "calibration": calibration}

    async def stop_session(self, side: str | None) -> dict[str, Any]:
        selected = self.selection(side)
        link = self.live()
        self.require(link, wire.SERIAL, wire.CLOCK)
        await self.sync_clock()
        return await self.serial(link, self.profile.stop(selected))

    async def _summary(self, link: Link) -> dict[str, Any]:
        self._gate(link)
        await self.sync_clock()
        samples = asyncio.Queue[wire.Status](maxsize=1)
        link.samples = samples
        try:
            await self.read(link, wire.PROFILE)
            await self.read(link, wire.STATUS)
            await asyncio.sleep(app.SUMMARY_SECONDS)
        finally:
            link.samples = None
        self._gate(link)
        if not (latest := link.latest):
            raise failed("aireloom_adapt_reply")
        active = self.profile.active(latest)
        choices = [
            side
            for side in self.profile.sides
            if (
                active == 3
                or (active and self.profile.key in ("1", "5"))
                or (active == 1 and side == "left")
                or (active == 2 and side == "right")
            )
        ]
        result: dict[str, Any] = {"recording": bool(active), "stop_choices": choices}
        if not active and link.targets and not samples.empty():
            result["correction_mb"] = self.profile.correction(link.targets, samples.get_nowait())
        return result

    async def download(
        self, *, correct: bool = False, erase_saved: str | None = None
    ) -> dict[str, Any]:
        link = self.live()
        self.require(link, wire.HISTORY, wire.CLOCK)
        previous = _DOWNLOADS.pop(self._coordinator, None)
        if erase_saved is not None and (not previous or previous != erase_saved):
            raise invalid("aireloom_adapt_archive")
        activity = link.activity
        if erase_saved is not None and link.latest and any(link.latest.states):
            raise invalid("aireloom_adapt_archive")
        result = await self._summary(link)
        if correct and (values := result.get("correction_mb")) and any(values):
            _TESTS.pop(self._coordinator, None)
            report = await self._profile(link, 15, values)
            result["correction"] = report
            if report["result"] != "reported":
                return result
        history = wire.History()
        digest = hashlib.sha256(self._coordinator.address.encode())

        def feed(data: bytes) -> bool | None:
            digest.update(data)
            return True if history.feed(data) else None

        await self.exchange(link, wire.HISTORY, wire.DOWNLOAD, feed, guard=self._gate)
        self._gate(link)
        ref = digest.hexdigest()
        if erase_saved is not None:
            if (
                ref != previous
                or not history.even_counts
                or not history.sessions[0].movements
                or result["recording"]
                or any((await self._sample(link)).states)
            ):
                raise invalid("aireloom_adapt_archive")

            def still_idle(current: Link) -> None:
                self._idle(current)
                if current.activity != activity:
                    raise invalid("aireloom_adapt_archive")

            return await self.serial(link, wire.ERASE, guard=still_idle)
        result["sessions"] = [
            {
                **asdict(record),
                "levels": [app.grade(i, v.value, v.value) for i, v in enumerate(record.targets)],
            }
            for record in history.sessions
        ]
        if history.even_counts and history.sessions[0].movements and not result["recording"]:
            _DOWNLOADS[self._coordinator] = ref
            result["archive"] = ref
        return result

    async def release_test_link(self) -> None:
        link = self.live()
        await self._coordinator.async_disconnect(
            "aireloom_test_step", expected_session=lambda: self._current(link)
        )

    def _eligible_test(self, link: Link) -> None:
        latest = self.live(link).latest
        if not link.revision or not latest or not latest.idle_and_empty:
            raise invalid("aireloom_adapt_empty")

    async def _test_sample(self, link: Link) -> tuple[int, ...]:
        sample = await self._sample(link)
        self._eligible_test(link)
        # Another notification may have replaced the queued observation.
        if not sample.idle_and_empty:
            raise invalid("aireloom_adapt_empty")
        return sample.pressures

    async def quality(self, phase: str) -> dict[str, Any]:
        link = self.live()
        if wire.SOFTWARE in link.channels and "read" in link.channels[wire.SOFTWARE].properties:
            await self.read(link, wire.SOFTWARE)
        await self._test_sample(link)
        count = self.profile.test_count
        address = link.client.address.upper().replace(":", "")
        loop = asyncio.get_running_loop()
        if phase == "quality_high":
            _TESTS.pop(self._coordinator, None)
            report = await self._profile(link, 15, self.profile.test_values(True), test=True)
            if report["result"] != "reported":
                return report
            sample = (await self._test_sample(link))[:count]
            _TESTS[self._coordinator] = TestRun(address, self.profile.key, sample)
            return {"result": "SE" if min(sample) < 140 else "S", "baseline_mb": sample}
        test = _TESTS.get(self._coordinator)
        if not test or (test.address, test.layout) != (address, self.profile.key):
            raise invalid("aireloom_adapt_stage")
        if phase == "quality_wait" and test.deadline is None:
            test.deadline = loop.time() + app.COUNTDOWN
            return {"wait_seconds": app.COUNTDOWN}
        if test.deadline is None or loop.time() < test.deadline:
            raise invalid("aireloom_adapt_stage")
        if phase == "quality_compare" and not test.compared:
            current = (await self._test_sample(link))[:count]
            drop = any(x + 10 < b for x, b in zip(current, test.baseline, strict=True))
            test.compared = True
            return {"result": "X" if drop else "E", "pressures_mb": current}
        if phase != "quality_low" or not test.compared:
            raise invalid("aireloom_adapt_stage")
        _TESTS.pop(self._coordinator, None)
        values = self.profile.test_values(False)
        for retry in range(app.QUALITY_RETRIES + 1):
            report = await self._profile(link, 15, values, test=True)
            if report["result"] != "reported":
                return report
            if any(target["value"] != 10 for target in report["targets"][:count]):
                link.samples = None
                return {"result": "return_mismatch"}
            live = await self._test_sample(link)
            values = self.profile.test_values(False, live)
            if not any(values):
                return {"result": "pass", "retries": retry}
        return {"result": "outliers", "retries": app.QUALITY_RETRIES}


async def build_controller(ctx: BuildContext) -> AireloomAdaptController:
    key = ctx.data.get(CONF_PRODUCT_TYPE)
    if not isinstance(key, str) or key not in app.LAYOUTS:
        raise BedNotConnectedError("aireloom_adapt_options")
    return AireloomAdaptController(ctx.coordinator, app.LAYOUTS[key])
