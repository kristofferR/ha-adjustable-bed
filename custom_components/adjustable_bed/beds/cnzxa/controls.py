"""Feedback-driven mattress controls and cancellable air holds."""

from __future__ import annotations

import asyncio

from homeassistant.util import dt as dt_util

from ...codec import cnzxa as codec
from ...codec.cnzxa import Command as Op
from ...codec.cnzxa import Path
from ...command_scheduler import note_frame_skipped
from ...errors import invalid
from ...execution import HOLD_CEILING_MS
from ...profiles import cnzxa as app
from ..base import CONTROLLER_GESTURE_RELEASE
from ..cancellation import settled
from . import state as st
from .protocol import Link, Receiver


async def wait(cancel: asyncio.Event, seconds: float) -> bool:
    try:
        async with asyncio.timeout(seconds):
            await cancel.wait()
    except TimeoutError:
        return False
    return True


class Mattress(Receiver):
    def feedback(self, link: Link) -> st.Air | st.Dual:
        value = link.sides.get(self.profile.side) if self.profile.side else link.air
        limit = 31 if self.profile.path == Path.HEATED else 19
        if value is None or asyncio.get_running_loop().time() - link.last_status > limit:
            raise invalid("cnzxa_state")
        return value

    async def delay(self, link: Link, seconds: float) -> None:
        if await wait(self._coordinator.cancel_command, seconds):
            note_frame_skipped()
            raise asyncio.CancelledError
        self.live(link)

    def throttle(self, link: Link, key: str, seconds: float) -> None:
        now = asyncio.get_running_loop().time()
        if now - link.last_press.get(key, float("-inf")) < seconds:
            raise invalid("cnzxa_state")
        link.last_press[key] = now

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return self.profile.manual if self.profile.execution.hold else ()

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options or not 1 <= duration_ms <= HOLD_CEILING_MS:
            raise invalid("cnzxa_state")
        self.manual(self.live(), control, True)

    def manual(self, link: Link, control: str, held: bool) -> tuple[Op, bytes]:
        value = self.feedback(link)
        if not value.occupied or control not in self.profile.manual:
            raise invalid("cnzxa_state")
        if self.profile.double_stop and asyncio.get_running_loop().time() >= link.manual_until:
            raise invalid("cnzxa_consent")
        if self.profile.side:
            if not 1 <= value.waist <= 127:
                raise invalid("cnzxa_state")
            return Op.MANUAL_SIDE, codec.manual(
                control.endswith("up"), value.waist, held=False, side=self.profile.side
            )
        waist = 4 if control.startswith("legs") else value.waist if self.profile.double_stop else 0
        return Op.MANUAL, codec.manual(
            control.endswith("up"), waist, held=held and self.profile.double_stop
        )

    async def release(self, link: Link) -> None:
        try:
            await self.send(link, Op.STOP, cleanup=True)
        finally:
            await asyncio.sleep(1)
            if self.current(link):
                await self.send(link, Op.STOP, cleanup=True)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        link = self.live()
        loop = asyncio.get_running_loop()
        end = loop.time() + self.leased_hold_ms(duration_ms) / 1000
        submitted = False

        def started() -> None:
            nonlocal submitted
            submitted = True

        try:
            # The dashboard has already waited for the two-second threshold.
            period = 17 if self.profile.double_stop else 5
            while loop.time() < end:
                tick = loop.time()
                await self.send(link, *self.manual(link, control, True), on_submit=started)
                if await wait(
                    self._coordinator.cancel_command, min(end, tick + period) - loop.time()
                ):
                    break
                if self.profile.double_stop:
                    period = 16
        finally:
            if submitted and self.profile.double_stop and self.current(link):
                await settled(self.release(link))

    def dual_decision(self, link: Link, action: str | None = None) -> str:
        """ZXAI displays the left queue, even with retained numeric destination 1."""
        side = self.profile.side
        if side is None:
            raise invalid("cnzxa_state")
        now = asyncio.get_running_loop().time()
        target = link.sides.get(side) if now - link.last_status <= 19 else None
        if action and target and target.decision(action) == "stop":
            return "stop"
        displayed = target
        if self.profile.key == "zxai_right":
            displayed = link.sides.get(2)
            if displayed and now - link.left_status > 19:
                if action:
                    raise invalid("cnzxa_state")
                displayed = None
        if action:
            return displayed.decision(action) if displayed else "start"
        if any(v and (v.mode in (2, 3) or v.status == 5) for v in (target, displayed)):
            return "stop"
        return "cancel" if displayed and displayed.queued else "stop"

    async def stop_all(self) -> None:
        if CONTROLLER_GESTURE_RELEASE.get():
            # The held command has already settled the model-specific release.
            return
        link = self.live()
        if self.profile.frame:
            await self.send(link, Op.MOTOR_STOP, bytes(2), cleanup=True)
        elif side := self.profile.side:
            queued = self.dual_decision(link) == "cancel"
            await self.send(link, Op.STOP, bytes((side, queued)), cleanup=True)
        elif self.profile.path in (Path.AIR, Path.HEATED):
            await self.send(link, Op.STOP, cleanup=True)
        else:
            note_frame_skipped()

    async def mattress_action(self, link: Link, action: str) -> None:
        if self.profile.side and action in ("fit", "traction", "flat"):
            decision = self.dual_decision(link, action)
            if decision != "start":
                await self.send(link, Op.STOP, bytes((self.profile.side, decision == "cancel")))
                return
        # A displayed queue can be cancelled without starting a movement.
        value = self.feedback(link)
        key = self.profile.key
        if action in ("fit", "traction", "flat", "quick", "massage", "sore"):
            if isinstance(value, st.Air) and (
                (action == "flat" and value.status == 5)
                or (action in ("fit", "quick") and value.mode in (2, 9))
                or value.mode == {"traction": 3, "massage": 6, "sore": 7}.get(action)
            ):
                await self.send(link, Op.STOP)
                return
            if not value.occupied and action != "flat":
                raise invalid("cnzxa_state")
            if key in app.LEGACY or key == "zxag":
                self.throttle(link, "operation", 1.1)
            elif not self.profile.side or key.startswith("zxae") and action != "fit":
                self.throttle(link, action, 1.1 if action == "flat" or self.profile.side else 1.5)
        if action in self.profile.manual:
            await self.send(link, *self.manual(link, action, False))
            return
        if action == "keep":
            self.throttle(link, "keep", 0.8 if key.startswith("zxae") else 1.1)
            await self.send(link, Op.KEEP, bytes((self.profile.side or 0, 2 if value.keep else 1)))
            return
        if action == "deep":
            self.throttle(link, "deep", 0.8)
            mode = (
                1
                if value.activity and value.interval in ((0, 2) if self.profile.side else (2,))
                else 2
            )
            if not value.activity:
                await self.body(link, True)
                await self.delay(link, 1.5)
            await self.body_time(link, mode)
            return
        if side := self.profile.side:
            op = {"fit": Op.FIT, "flat": Op.FLAT, "traction": Op.TRACTION}[action]
            await self.send(link, op, bytes([side]) if action == "traction" else bytes([side, 1]))
            return
        if not isinstance(value, st.Air):
            raise invalid("cnzxa_state")
        if action.startswith("waist_"):
            bag = value.waist
            if action == "waist_restore":
                if not bag:
                    return
                target = 0
            elif action == "waist_up_setting":
                if bag == 1:
                    return
                target = 1 if bag == 2 else 2
            else:
                if bag == 3:
                    return
                target = 2 if bag == 1 else 4
            await self.send(link, Op.WAIST, bytes([target]))
            if value.occupied and value.status not in (1, 6) and key != "hotel":
                await self.send(link, Op.QUICK)
        elif action == "sore":
            await self.auto(link, value, True)
            await self.delay(link, 0.5)
            await self.send(link, Op.BEFORE_SLEEP, bytes([4]))
            await self.delay(link, 0.2)
            await self.sore_interval(link, self.interval)
            await self.delay(link, 0.2)
            if not self.feedback(link).occupied:
                raise invalid("cnzxa_state")
            await self.send(link, Op.SORE)
        elif action in ("traction", "massage"):
            count = (
                (self.cycles or (value.cycles if value.cycles in (1, 2, 3) else 1))
                if key in app.LEGACY
                else 3
            )
            if action == "traction":
                await self.send(link, Op.TRACTION, bytes((count, 1)))
            else:
                await self.send(link, Op.MASSAGE, bytes([count]))
        else:
            quick = action == "quick" or (
                action == "fit" and value.before == 5 and key in (*app.MODERN, "zxag")
            )
            await self.send(link, Op.FLAT if action == "flat" else Op.QUICK if quick else Op.FIT)

    async def auto(self, link: Link, value: st.Air | st.Dual, enabled: bool) -> None:
        strength = link.explicit_strength if self.profile.side else value.strength
        if strength not in (1, 2, 3, 4):
            raise invalid("cnzxa_state")
        await self.send(link, Op.AUTO, bytes((enabled, strength)))

    async def body(self, link: Link, enabled: bool) -> None:
        if side := self.profile.side:
            await self.send(link, Op.ACTIVITY, bytes((side, 0, 1, enabled)))
        else:
            await self.send(link, Op.BODY, bytes([enabled]))

    async def body_time(self, link: Link, mode: int) -> None:
        if side := self.profile.side:
            await self.send(link, Op.ACTIVITY, bytes((side, 0, 2, mode)))
        else:
            await self.send(link, Op.BODY_TIME, bytes([mode]))

    async def sore_interval(self, link: Link, minutes: int) -> None:
        await self.send(link, Op.SORE_INTERVAL, (minutes * 60).to_bytes(3))
        self.interval = minutes

    async def automatic(self, link: Link, option: str) -> None:
        value = self.feedback(link)
        enabled = option != "off"
        if side := self.profile.side:
            await self.send(link, Op.FIT, bytes((side, 0, 1, enabled)))
            if enabled:
                await self.delay(link, 1)
                await self.send(link, Op.FIT, bytes((side, 0, 3, 1 if option == "fit" else 3)))
            return
        await self.auto(link, value, enabled)
        modern = self.profile.key in app.MODERN
        if enabled:
            await self.delay(link, 0.5 if modern else 1.5)
            await self.send(
                link,
                Op.BEFORE_SLEEP,
                bytes([{"fit": 1, "quick": 5, "traction": 2, "massage": 3, "sore": 4}[option]]),
            )
        if modern and value.activity != enabled:
            await self.delay(link, 0.5)
            await self.body(link, enabled)

    async def flat_timer(self, link: Link, option: str) -> None:
        side = self.profile.side
        value = self.feedback(link)
        enabled = option != "off"
        if enabled:
            seconds = int(option) * 60
            if side:
                await self.send(link, Op.FLAT, bytes((side, 0, 2)) + seconds.to_bytes(2, "little"))
            else:
                await self.send(link, Op.FLAT_TIME, seconds.to_bytes(2))
            if value.flat:
                return
            await self.delay(link, 1.5)
        if side:
            await self.send(link, Op.FLAT, bytes((side, 0, 1, enabled)))
        else:
            await self.send(link, Op.AUTO_FLAT, bytes([enabled]))

    async def strength(self, link: Link, level: int) -> None:
        value = self.feedback(link)
        if (
            level == 4
            and self.profile.path == Path.AIR
            and (
                self.profile.key not in app.MODERN
                or not isinstance(value, st.Air)
                or value.firmware < 2069
            )
        ):
            raise invalid("cnzxa_state")
        if side := self.profile.side:
            await self.send(link, Op.FIT, bytes((side, 0, 2, level)))
            link.explicit_strength = level
            if (
                value.status in (5, 6)
                or value.mode == 3
                or (
                    self.profile.key.startswith("zxai")
                    and (
                        not value.occupied
                        or value.keep
                        or isinstance(value, st.Dual)
                        and value.queued == "traction"
                    )
                )
            ):
                return
            await self.delay(link, 0.5)
            await self.send(link, Op.ACTIVITY, bytes((side, 1)))
        else:
            await self.send(link, Op.AUTO, bytes((value.auto, level)))
            if value.status not in (1, 5, 6) and self.profile.key in app.MODERN and value.occupied:
                await self.delay(link, 0.5)
                await self.send(link, Op.ACTIVITY)

    async def reset(self, link: Link) -> None:
        if self.profile.key in ("classic", "zxah") and self.feedback(link).occupied:
            raise invalid("cnzxa_state")
        if self.profile.frame:
            await self.send(link, Op.FRAME_RESET)
        elif self.profile.path == Path.DUAL:
            await self.send(link, Op.RESET, bytes([3]))
        elif self.profile.path in (Path.MONITOR, Path.HEATED):
            await self.send(link, Op.RESET, path=Path.HEATED)
            await self.delay(link, 1)
            await self.send(link, Op.CALIBRATE, path=Path.HEATED)
            if self.profile.path == Path.MONITOR:
                await self.delay(link, 0.5)
                await self.send(link, Op.PARTITION, bytes([2]), path=Path.HEATED)
                if self.zone is not None:
                    await self.delay(link, 0.5)
                    await self.send(
                        link,
                        *codec.clock(Path.HEATED, int(dt_util.now().timestamp()), self.zone),
                        path=Path.HEATED,
                    )
        else:
            await self.send(link, Op.RESET)
