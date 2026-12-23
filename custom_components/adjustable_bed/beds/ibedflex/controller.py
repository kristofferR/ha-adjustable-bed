"""iBedFLEX, BlueTec, Rezet and NGmatt mattresses: firmness a mattress works on by itself, and live readings.

One firmness frame starts up to 750 seconds of inflation that no frame stops. The
command ends once the mattress accepts it, and its reports show the rest.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextvars import Context
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Final
from weakref import WeakKeyDictionary, WeakSet

from bleak.exc import BleakGATTProtocolError
from homeassistant.const import PERCENTAGE

from ...card import CARD_FIRMNESS, CARD_UTILITY
from ...codec import aireloom_adapt as wire
from ...const import CONF_PRODUCT_TYPE
from ...controller_state import StateKey, StateUpdate
from ...errors import BedNotConnectedError, failed, invalid
from ...profiles import ibedflex as app
from ..aireloom_adapt.link import (
    MOVEMENT,
    PRESENCE,
    PRESSURES,
    RECORDING,
    STATES,
    Link,
    MattressLink,
)
from ..base import BedController, require_controller
from ..cancellation import cancellable
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    SleepSide,
    sleep_flag_binary_sensor_spec,
)
from .code import CodeStatus, clear_code_issue, raise_code_issue, status

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext
    from ..lifecycle import ControllerSession

FIRMNESS: Final = {
    side: StateKey[str | None](f"ibedflex_firmness{suffix}")
    for side, suffix in (("both", ""), ("left", "_left"), ("right", "_right"))
}
ACTIVITY: Final = StateKey[str]("ibedflex_activity")
PROGRESS: Final = StateKey[int | None]("ibedflex_progress")
PROBLEM: Final = StateKey[str | None]("ibedflex_problem")
ZONE_PROBLEMS: Final = StateKey[list[list[str]] | None]("ibedflex_zone_problems")
LEAK_TEST: Final = StateKey[str | None]("ibedflex_leak_test")
# Zones the test found a problem in, counted from the left side's head end.
LEAK_ZONES: Final = StateKey[list[int] | None]("ibedflex_leak_zones")
FIRMWARE: Final = StateKey[str | None]("ibedflex_firmware")
MOVING: Final = (MOVEMENT, StateKey[bool | None]("aireloom_adapt_body_movement_right"))
IDLE, ADJUSTING, TESTING, FAILED = "idle", "adjusting", "testing", "failed"


@dataclass(slots=True)
class Work:
    """One firmness change or leak test the mattress carries out by itself."""

    kind: str
    deadline: float
    # Runs only while connected.
    expiry: asyncio.TimerHandle | None = None
    # What the selects show once the mattress accepts the change.
    wanted: tuple[StateUpdate, ...] = ()
    reply: wire.ProfileReply = field(default_factory=wire.ProfileReply)
    progress: int = 0
    leaks: bytes = b""
    problem: str | None = None
    answered: asyncio.Event = field(default_factory=asyncio.Event)


# The mattress goes on working through a reconnect, which builds a new controller.
_WORK: WeakKeyDictionary[AdjustableBedCoordinator, Work] = WeakKeyDictionary()
# Mattresses with an open repair for a refused code.
_REFUSED: WeakSet[AdjustableBedCoordinator] = WeakSet()


async def build_controller(ctx: BuildContext) -> IBedFlex:
    chosen = app.app_for(ctx.variant)
    model = chosen.models.get(str(ctx.data.get(CONF_PRODUCT_TYPE)))
    layout = app.LAYOUTS.get(str(ctx.data.get(app.CONF_LAYOUT)))
    if model is None or layout is None:
        raise BedNotConnectedError("aireloom_adapt_options")
    code = ctx.data.get(app.CONF_USER_CODE)
    return IBedFlex(
        ctx.coordinator,
        app.Mattress(model, layout, chosen.leak_test),
        code if app.valid_code(code) else None,
    )


class IBedFlex(MattressLink[app.Mattress]):
    def __init__(
        self, coordinator: AdjustableBedCoordinator, profile: app.Mattress, code: str | None
    ) -> None:
        super().__init__(coordinator, profile)
        self.code = code
        self.refused = False

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        link = self._link
        return {
            "code_refused": self.refused,
            "valve": link.extra if link else None,
            "radio": link.firmware if link else None,
        }

    # Session

    @property
    def requests_connection_recovery(self) -> bool:
        """Reconnect by itself to follow a change the mattress is still making."""
        work = _WORK.get(self._coordinator)
        return work is not None and asyncio.get_running_loop().time() < work.deadline

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()
        link = self.live()
        payload = await self.ask(
            link,
            wire.user_code(wire.CHECK_CODE, self.code or app.default_code(session.address)),
            track=False,
        )
        if not payload:
            raise BedNotConnectedError("aireloom_adapt_reply")
        self.refused = status(payload) is CodeStatus.REFUSED
        if self.refused:
            _REFUSED.add(self._coordinator)
            raise_code_issue(session.hass, session.address, session.name, session.entry_id)
        else:
            if self._coordinator in _REFUSED:
                _REFUSED.discard(self._coordinator)
                clear_code_issue(session.hass, session.address)
            await self.set_clock(track=False)
        self._show_firmness(link)
        if work := _WORK.get(self._coordinator):
            self._watch(work)
        self._show_work()

    async def ask(self, link: Link, frame: bytes, *, track: bool = True) -> bytes:
        """Send one serial frame and return its reply, empty when it was rejected."""
        return await self.exchange(
            link, wire.SERIAL, frame, lambda data: wire.reply_data(frame[4], data), track=track
        )

    def allowed(self) -> Link:
        """The live link, once the mattress has accepted the user code."""
        link = self.live()
        if self.refused:
            raise invalid("ibedflex_code")
        return link

    async def pause(self, seconds: float) -> None:
        await cancellable(asyncio.sleep(seconds), self._coordinator.cancel_command)

    # Reports

    def readings(self, link: Link, sample: wire.Status) -> tuple[StateUpdate, ...]:
        # The shared parser returns the second presence bit first. This app's first is left.
        right, left = sample.presence
        return (
            *(PRESSURES[i](sample.pressures[i]) for i in self.profile.live),
            *(key(STATES[s]) for key, s in zip(RECORDING, sample.states, strict=True)),
            PRESENCE[0](left),
            PRESENCE[1](right),
            *(
                key(((sample.movement >> shift) & 63).bit_count() >= 4)
                for key, shift in zip(MOVING, (0, app.ZONES), strict=True)
            ),
        )

    def _receive(self, link: Link, uuid: str, data: bytes) -> None:
        model = self.profile.model
        if uuid == wire.STATUS and not model.tube_status:
            link.latest = sample = app.motion_status(data)
            if sample is not None:
                self.forward_controller_state_updates(*self.readings(link, sample))
            return
        super()._receive(link, uuid, data)
        if len(data) < 2:
            return
        if uuid == wire.PROFILE:
            if data[:2] == b"\xff\0" and len(data) == 28:
                link.targets = wire.stored_profile(data)
            elif data[0] == 0xFF and model.firmness:
                self._firmness_report(link, data)
            elif data[0] == 0xFF:
                self._short_report(data[1])
        elif uuid == wire.SERIAL:
            self._leak_report(data)
        elif uuid == wire.SOFTWARE:
            main, link.extra = app.firmware(data)
            self.forward_controller_state_update(FIRMWARE, main)

    def _firmness_report(self, link: Link, data: bytes) -> None:
        tag, work = data[1], _WORK.get(self._coordinator)
        if work is None:
            # Home Assistant restarted, or another app started this change.
            if tag not in app.PROGRESS_REPORTS:
                return
            work = self._begin(ADJUSTING)
        elif work.kind != ADJUSTING:
            return
        try:
            result = work.reply.feed(data)
        except ValueError:
            result = None
        if tag in app.WORKING_REPORTS:
            work.progress = app.progress(data, work.progress)
            if not work.answered.is_set():
                work.answered.set()
                self.forward_controller_state_updates(*work.wanted)
            self._show_work()
        elif result == "reported":
            self._finish(work, link=link)
        elif result is not None or tag == app.FAILED:
            self._finish(work, result or "errors", link)

    def _short_report(self, tag: int) -> None:
        """The short frame has one reply, and 00 means failed there."""
        work = _WORK.get(self._coordinator)
        if work is None or work.kind != ADJUSTING:
            return
        if tag == 1:
            self._finish(work)
        elif tag == 0 or tag in wire.FAILURES:
            self._finish(work, wire.FAILURES.get(tag, "refused"))

    def _leak_report(self, data: bytes) -> None:
        work = _WORK.get(self._coordinator)
        if work is None or work.kind != TESTING:
            return
        try:
            payload = wire.reply_data(wire.LEAK_TEST, data)
        except ValueError:
            return
        if payload is None:
            return
        tag = payload[0] if payload else app.TEST_FAILED
        if tag == app.TEST_PROGRESS and len(payload) > 1:
            work.progress = min(payload[1], 100)
        elif tag == app.TEST_ZONES:
            work.leaks = payload[3:15]
        elif tag == app.TEST_FAILED:
            self._finish(work, "test")
            return
        elif tag == app.TEST_ENDED:
            self._finish(work)
            return
        work.answered.set()
        self._show_work()

    def _begin(self, kind: str, wanted: tuple[StateUpdate, ...] = ()) -> Work:
        short = kind == ADJUSTING and not self.profile.model.firmness
        limit = app.WORKING_SHORT if short else app.WORKING
        deadline = asyncio.get_running_loop().time() + limit
        work = _WORK[self._coordinator] = Work(kind, deadline, wanted=wanted)
        self._watch(work)
        self._show_work()
        return work

    def _watch(self, work: Work) -> None:
        # Work started by one command ends outside it, on the mattress's own schedule.
        work.expiry = asyncio.get_running_loop().call_at(
            work.deadline, self._finish, work, "timeout", context=Context()
        )

    def on_disconnect(self) -> None:
        super().on_disconnect()
        if (work := _WORK.get(self._coordinator)) and work.expiry:
            work.expiry.cancel()

    def _finish(self, work: Work, problem: str | None = None, link: Link | None = None) -> None:
        if _WORK.get(self._coordinator) is not work:
            return
        del _WORK[self._coordinator]
        if work.expiry:
            work.expiry.cancel()
        work.problem = problem
        self._coordinator.handle_controller_state_updates(
            ACTIVITY(FAILED if problem else IDLE),
            PROGRESS(None),
            PROBLEM(problem),
            ZONE_PROBLEMS(work.reply.faults() if problem == "errors" else None),
        )
        if work.kind == TESTING:
            self._coordinator.handle_controller_state_updates(
                LEAK_TEST(FAILED if problem else app.leak_result(work.leaks)),
                LEAK_ZONES([i for i, zone in enumerate(work.leaks, 1) if zone] or None),
            )
        elif link is not None:
            self._show_firmness(link)
        work.answered.set()

    def _show_work(self) -> None:
        work = _WORK.get(self._coordinator)
        self.forward_controller_state_updates(
            ACTIVITY(work.kind if work else IDLE), PROGRESS(work.progress if work else None)
        )

    def _show_firmness(self, link: Link) -> None:
        if not self.profile.model.firmness:
            return
        self.forward_controller_state_updates(
            *(
                FIRMNESS[side](self.profile.level(side, link.targets))
                for side in self.profile.layout.sides
            )
        )

    # Work the mattress carries out by itself

    def idle(self) -> None:
        if _WORK.get(self._coordinator) is not None:
            raise invalid("ibedflex_busy")

    async def start(
        self,
        link: Link,
        uuid: str,
        frame: bytes,
        kind: str,
        wanted: tuple[StateUpdate, ...] = (),
    ) -> None:
        """Send one frame and wait until the mattress accepts or refuses it."""
        self.require(link, uuid)
        char = link.channels[uuid]
        response = "write" in char.properties
        if not response and len(frame) > char.max_write_without_response_size:
            # Only an acknowledged write can carry a frame longer than the packet size.
            raise failed("ibedflex_long_write")
        work: Work | None = None

        def admit() -> None:
            self.live(link)
            self.idle()

        def submitted() -> None:
            nonlocal work
            work = self._begin(kind, wanted)

        try:
            await self._write_gatt_with_retry(
                uuid,
                frame,
                characteristic=char,
                response=response,
                expected_client=link.client,
                before_write=admit,
                on_submit=submitted,
                settle_write=True,
                write_timeout=10,
            )
            if work is None:
                return  # Cancelled before anything was sent.
            answered = work.answered

            async def reply() -> None:
                await cancellable(answered.wait(), link.closed)

            async with asyncio.timeout(app.FIRST_REPLY):
                # A STOP ends this wait only. The mattress goes on working.
                await cancellable(reply(), self._coordinator.cancel_command)
        except asyncio.CancelledError:
            if link.closed.is_set():
                raise BedNotConnectedError from None
            raise
        except Exception as err:
            if work is not None and isinstance(err, BleakGATTProtocolError):
                # The mattress refused the write itself. After any other failure it may
                # be working on the change, so nothing else is sent until it reports.
                self._finish(work, "not_sent", link)
            if isinstance(err, TimeoutError):
                raise failed("aireloom_adapt_reply") from err
            raise
        if work.problem == "busy":
            raise invalid("ibedflex_busy")
        if work.problem == "timeout":
            raise failed("aireloom_adapt_reply")
        if work.problem:
            raise failed("ibedflex_refused")

    async def set_firmness(
        self,
        side: str,
        levels: tuple[int, ...],
        body: tuple[int, int] | None = None,
    ) -> None:
        """Set each zone of ``side``. ``body`` is a weight in kg and a height in cm."""
        if not self.profile.model.firmness:
            raise invalid("ibedflex_no_firmness")
        if side not in self.profile.layout.sides:
            raise invalid("aireloom_adapt_options")
        link = self.allowed()
        self.idle()
        if body is not None:
            # The app sends the firmness whether or not the mattress stores these.
            for half in ("left", "right") if side == "both" else (side,):
                await self.ask(link, wire.calibration(half, *body))
        await self.pause(app.BEFORE_FIRMNESS)
        shown = app.LEVELS[levels[0]] if len(set(levels)) == 1 else None
        updates = [FIRMNESS[side](shown)]
        if side == "both":
            updates += [FIRMNESS[half](shown) for half in self.profile.layout.sides[1:]]
        elif "both" in self.profile.layout.sides:
            other = FIRMNESS["right" if side == "left" else "left"]
            same = shown is not None and self._coordinator.controller_state.get(other) == shown
            updates.append(FIRMNESS["both"](shown if same else None))
        await self.start(
            link, wire.PROFILE, self.profile.firmness(side, levels), ADJUSTING, tuple(updates)
        )

    async def _refreshed(self) -> Link:
        """The link, with the stored firmness and pressures read again."""
        link = self.allowed()
        self.idle()
        await self.read(link, wire.PROFILE)
        await self.read(link, wire.STATUS)
        return self.live(link)

    def _empty(self, link: Link) -> None:
        if link.latest is None or link.latest.occupied or any(link.latest.presence):
            raise invalid("ibedflex_occupied")

    async def refill(self) -> None:
        """Refill the zones that lost air. The app asks for an empty mattress first."""
        link = await self._refreshed()
        self._empty(link)
        assert link.latest is not None
        if (frame := self.profile.refill(link.targets, link.latest.pressures)) is None:
            raise invalid("ibedflex_refill")
        await self.start(link, wire.PROFILE, frame, ADJUSTING)

    async def send_layout(self) -> None:
        """Tell the mattress who sleeps where, without changing its firmness."""
        await self.start(
            self.allowed(), wire.PROFILE, self.profile.arrangement, ADJUSTING
        )

    @property
    def copies_sides(self) -> bool:
        return self.profile.model.copies and self.profile.layout.mode == 0xBF

    async def copy_side(self, side: str) -> None:
        """Give the other half this side's firmness, for one sleeper across both."""
        link = await self._refreshed()
        if (frame := self.profile.copied(side, link.targets)) is None:
            raise invalid("ibedflex_copy")
        await self.pause(app.BEFORE_FIRMNESS)
        await self.start(link, wire.PROFILE, frame, ADJUSTING)

    async def test_leaks(self) -> None:
        link = await self._refreshed()
        self._empty(link)
        frame = wire.serial(wire.LEAK_TEST, bytes([self.profile.layout.two_sided_test]))
        await self.start(link, wire.SERIAL, frame, TESTING)

    # Short commands

    async def sync_clock(self) -> None:
        self.allowed()
        await super().sync_clock()

    async def end_session(self, side: str) -> None:
        frame = wire.STOPS[side]
        payload = await self.ask(self.allowed(), frame)
        if not payload or payload[0] == 0xFF:
            raise failed("aireloom_adapt_reply")

    async def set_code(self, code: str) -> None:
        """Store a new code. The app refuses the one it derives from the address."""
        if not app.valid_code(code) or code == app.default_code(self._coordinator.address):
            raise invalid("ibedflex_code_format")
        if (await self.ask(self.allowed(), wire.user_code(wire.SET_CODE, code)))[:1] != b"\1":
            raise failed("aireloom_adapt_reply")

    async def reset_code(self) -> None:
        """Remove the code. This works without knowing it, as in the app."""
        if (await self.ask(self.live(), wire.serial(wire.RESET_CODE)))[:1] != b"\1":
            raise failed("aireloom_adapt_reply")

    # Entities

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        async def choose(controller: BedController, value: str, *, side: str) -> None:
            levels = (app.LEVELS.index(value),) * app.ZONES
            await require_controller(controller, IBedFlex).set_firmness(side, levels)

        def spec(side: str, key: str) -> ControllerSelectSpec:
            return ControllerSelectSpec(
                key,
                key,
                FIRMNESS[side],
                app.LEVELS,
                partial(choose, side=side),
                # A second change waits, and is refused while the mattress is working.
                cancel_running=False,
                card=CARD_FIRMNESS,
            )

        if not self.profile.model.firmness:
            return ()
        sides = self.profile.layout.sides
        if len(sides) == 1:
            return (spec(sides[0], FIRMNESS["both"]),)
        return tuple(spec(side, FIRMNESS[side]) for side in sides)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        def button(
            key: str,
            name: str,
            icon: str,
            press: Callable[[IBedFlex], Awaitable[None]],
            *,
            confirm: bool = False,
            config: bool = False,
        ) -> ControllerButtonSpec:
            async def run(controller: BedController) -> None:
                await press(require_controller(controller, IBedFlex))

            return ControllerButtonSpec(
                key,
                name,
                run,
                icon,
                key,
                cancel_movement=False,
                requires_confirmation=confirm,
                enforce_confirmation=confirm,
                config=config,
                card=CARD_UTILITY if config else CARD_FIRMNESS,
            )

        sessions = self.profile.layout.sessions
        specs = [
            button(
                "ibedflex_end_session" + (f"_{side}" if side != "both" and len(sessions) > 1 else ""),
                "End sleep session" if side == "both" or len(sessions) == 1 else f"End {side} sleep session",
                "mdi:sleep-off",
                partial(IBedFlex.end_session, side=side),
            )
            for side in sessions
        ]
        if self.profile.model.refills:
            specs.append(
                button("ibedflex_refill", "Refill soft zones", "mdi:pump", IBedFlex.refill, confirm=True)
            )
        if self.profile.leak_test:
            specs.append(
                button(
                    "ibedflex_leak_test",
                    "Test for air leaks",
                    "mdi:clipboard-check-outline",
                    IBedFlex.test_leaks,
                    confirm=True,
                    config=True,
                )
            )
        specs.append(
            button(
                "ibedflex_send_layout",
                "Send sleeping arrangement",
                "mdi:bed-king-outline",
                IBedFlex.send_layout,
                config=True,
            )
        )
        return tuple(specs)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        halves = [i for i, side in enumerate(("left", "right")) if side in self.profile.layout.reports]
        return (
            ControllerStateSensorSpec(
                ACTIVITY,
                ACTIVITY,
                ACTIVITY,
                "mdi:arrow-expand-vertical",
                attribute_keys=(PROBLEM, ZONE_PROBLEMS),
                entity_registry_enabled_default=True,
                entity_category=None,
                card=CARD_FIRMNESS,
            ),
            ControllerStateSensorSpec(
                PROGRESS,
                PROGRESS,
                PROGRESS,
                "mdi:progress-clock",
                PERCENTAGE,
                entity_registry_enabled_default=True,
                entity_category=None,
                card=CARD_FIRMNESS,
            ),
            *(
                ControllerStateSensorSpec(key, key, key, "mdi:gauge", "mbar")
                for key in (PRESSURES[i] for i in self.profile.live)
            ),
            *(
                ControllerStateSensorSpec(key, key, key, "mdi:bed-clock")
                for key in (RECORDING[i] for i in halves)
            ),
            *(
                (
                    ControllerStateSensorSpec(
                        LEAK_TEST,
                        LEAK_TEST,
                        LEAK_TEST,
                        "mdi:clipboard-check-outline",
                        attribute_keys=(LEAK_ZONES,),
                    ),
                )
                if self.profile.leak_test
                else ()
            ),
            ControllerStateSensorSpec(FIRMWARE, FIRMWARE, FIRMWARE, "mdi:chip"),
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        reports = self.profile.layout.reports
        sides: tuple[SleepSide, SleepSide] = ("left", "right")
        return tuple(
            sleep_flag_binary_sensor_spec(
                kind, keys[i], keys[i], side if len(reports) > 1 else None
            )
            for kind, keys in (("bed_presence", PRESENCE), ("body_movement", MOVING))
            for i, side in enumerate(sides)
            if side in reports
        )
