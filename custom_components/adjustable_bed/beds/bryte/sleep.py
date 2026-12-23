"""First-generation Bryte mattress controls: firmness, wave and temperature programs.

The mattress runs every program itself, for the time it was given, and a stop
names the running program. Nothing is sent that the user did not ask for: a
connection only reads, and never starts or repeats a program.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from functools import partial
from typing import TYPE_CHECKING, Any

from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.exceptions import ServiceValidationError

from ...card import CARD_CLIMATE, CARD_FIRMNESS
from ...codec import bryte as wire
from ...codec.bryte import Operation, Side
from ...command_scheduler import Delivery, delivered
from ...controller_state import StateUpdate
from ...errors import BedNotConnectedError, invalid
from ...profiles import bryte_sleep as app
from ...profiles.bryte import RESPONSE_TIMEOUT
from ...profiles.bryte_sleep import Program, Setting
from ..base import BedController, require_controller
from ..catalog_buttons import Kind, catalog_button, unique_buttons
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
)
from .base import BryteMattress, sides
from .services import preview_resource
from .session import Link
from .sleep_state import CHECK, CHECK_COUNT, CHECK_PROBLEMS, SENSORS, SLEEP
from .state import RECOVERY

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession

_LEVEL_NAMES = {code: name for name, code in app.LEVELS.items()}
_BOOST_NAMES = {code: name for name, code in app.BOOSTS.items()}
_MANUAL = (Program.MANUAL, *app.LEVELS.values())
_CLIMATE = (
    Program.BOOST,
    *app.TIMED_CLIMATE,
    *app.OTHER_CLIMATE,
    Program.OVERNIGHT,
    *app.WAKE_PROGRAMS,
)
_CHECKS = {
    "check_sensors": Program.CHECK_SENSORS,
    "check_air": Program.CHECK_AIR,
    "check_temperature": Program.CHECK_CLIMATE,
}
_REPORT_CHECKS = {
    app.SENSOR_RESULTS: Program.CHECK_SENSORS,
    app.AIR_RESULTS: Program.CHECK_AIR,
    app.CLIMATE_RESULTS: Program.CHECK_CLIMATE,
}
_WAVES = (Program.WAVE, Program.WAKE_WAVE)
OFF = "off"
_NOT_STARTED = 1

# A program number is only unique together with its code and side.
type _Key = tuple[int, int, Side]


def _bed(ctrl: BedController) -> BryteSleepController:
    return require_controller(ctrl, BryteSleepController)


def _average(values: Sequence[int]) -> int:
    return round(sum(values) / len(values))


def _contour(values: Sequence[int]) -> str | None:
    return next((name for name, zones in app.FIRMNESS.items() if zones == tuple(values)), None)


class BryteSleepController(BryteMattress):
    """One mattress with a left and a right side.

    The mattress's own list decides what runs. Reports and starts only add to it
    until the next list, and heating is "off" once a list confirmed it. Without an
    answer it stays pending or unknown, and the list is asked for again a few times.
    """

    _paired_reports = app.CHECK_RESULTS

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._running: dict[_Key, Operation] = {}
        # Programs that only a new list can confirm or end.
        self._doubted: set[_Key] = set()
        # Whether the mattress has listed what runs since it connected or was reset.
        self._listed = False
        # Sides on which a heating or cooling program ended since the last list.
        self._ended: set[Side] = set()
        # Programs started here that the mattress has not reported yet: the option
        # shown for each, and when a list without it means that it does not run.
        self._started: dict[tuple[Side, int], tuple[str, float]] = {}
        self._settle_timer: asyncio.TimerHandle | None = None
        self._unanswered = 0
        self._saved: dict[Side, tuple[int, ...]] = {}
        self._firmness: dict[Side, tuple[int, ...]] = {}
        # Sides whose surface may differ from the saved zones.
        self._previewed: set[Side] = set()
        self._coils_off: set[Side] = set()
        self._results: dict[int, dict[str, int]] = {}
        self._checking: set[int] = set()

    @property
    def control_characteristic_uuid(self) -> str:
        return app.V3.writer

    @property
    def _firmware(self) -> tuple[int, ...]:
        """The connected mattress's firmware, or a current one while it is away."""
        return self._link.firmware if self._link and self._link.ready else app.RECOVERY

    async def _open(self, link: Link) -> None:
        await link.open_without_session()

    def _reset_session(self) -> None:
        self._forget_programs()
        self._saved.clear()
        self._firmness.clear()
        self._previewed.clear()
        self._coils_off.clear()

    def _forget_programs(self) -> None:
        self._listed = False
        self._unanswered = 0
        self._ended.clear()
        self._running.clear()
        self._doubted.clear()
        self._started.clear()
        self._results.clear()
        self._checking.clear()
        self._cancel_settle()

    def _settle_later(self) -> None:
        """Ask for the list once what is open can be settled, unless it stays unanswered."""
        if self._unanswered >= app.MAX_UNANSWERED:
            self._cancel_settle()
            return
        now = asyncio.get_running_loop().time()
        waits = [due - now for _, due in self._started.values()]
        if self._doubted:
            waits.append(app.START_REPORT_TIMEOUT)
        if self._ended or not self._listed:
            waits.append(app.CONFIRM_DELAY)
        if self._unanswered:
            waits = [app.START_REPORT_TIMEOUT]
        when = now + max(min(waits), 0)
        if self._settle_timer:
            if self._settle_timer.when() <= when:
                return
            self._settle_timer.cancel()
        link = self._live()

        def due() -> None:
            self._settle_timer = None
            self._queue(link, self._settle)

        self._settle_timer = asyncio.get_running_loop().call_at(when, due)

    def _cancel_settle(self) -> None:
        if self._settle_timer:
            self._settle_timer.cancel()
            self._settle_timer = None

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()
        self._live()
        session.store_device_info("Bryte", "BRYTE Bed")

    async def async_after_connect(self, session: ControllerSession) -> None:
        # Controls work without these reads, and Refresh repeats them.
        try:
            await self.refresh(startup=True)
        except ServiceValidationError:
            self._live()
            self._details["refresh_failed"] = True
            self._publish()  # Asks for the list again if that is what failed.

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    async def refresh(self, *, startup: bool = False) -> None:
        link = self._live()
        cancel = None if startup else self._coordinator.cancel_command
        await self._read_programs(cancel)
        for side in SLEEP:
            data = await link.exchange(wire.read_side_settings(side, *app.READ_BACK), cancel)
            self._read(self._side_settings, data)
        if link.firmware >= app.RECOVERY:
            settings = await link.exchange(wire.read_settings(10), cancel)
            self._read(self._system_settings, settings)
        self._details.pop("refresh_failed", None)

    @staticmethod
    def _read(parse: Callable[[bytes], None], data: bytes) -> None:
        try:
            parse(data)
        except ValueError:
            raise invalid("bryte_reply") from None

    async def _read_programs(
        self, cancel: asyncio.Event | None, *, timeout: float = RESPONSE_TIMEOUT
    ) -> None:
        """Take the mattress's list as complete, but keep what it reported meanwhile."""
        before = dict(self._running)

        def answered(data: bytes) -> None:
            # In the order received: a later end report must not be undone.
            self._update(data)
            for key, op in before.items():
                if self._running.get(key) is op:
                    del self._running[key]
            now = asyncio.get_running_loop().time()
            self._started = {k: start for k, start in self._started.items() if start[1] > now}
            self._listed, self._unanswered = True, 0
            self._ended.clear()
            self._cancel_settle()
            self._doubted = {k for k, op in self._running.items() if op.state == wire.STOPPING}
            self._publish()

        await self._live().exchange(wire.REFRESH, cancel, timeout=timeout, on_ack=answered)

    # Reports

    def _broadcast(self, data: bytes) -> None:
        link = self._live()
        kind = data[0]
        if kind in (15, 16, 20, *app.CHECK_RESULTS):
            if not (reply := self._broadcasts.feed(data)):
                return
            if kind == 15:
                self._side_settings(reply.data)
            elif kind == 16:
                self._system_settings(reply.data)
            elif kind == 20:
                self._update(reply.data, reported=True)
                self._publish()
            else:
                self._check_results(kind, wire.pairs(reply.data))
        elif kind in (2, 5) and len(data) >= 3:
            surface = SLEEP[Side.LEFT if data[1] == 0 else Side.RIGHT]
            if kind == 5:
                self.forward_controller_state_updates(surface.occupancy(wire.surface(data[2])))
            else:
                self.forward_controller_state_updates(
                    *(k(v) for k, v in zip(surface.pressures, wire.pressure(data), strict=True))
                )
        elif kind == 25 and data[1:2] == b"\x01":
            self._forget_programs()
            self._publish()
            self._queue(link, self.refresh)
        elif kind == 22:
            self._results.clear()
            self._forget_reset(link, Side.BOTH)

    def _system_settings(self, data: bytes) -> None:
        settings = wire.fields(data)
        if 10 in settings:
            self.forward_controller_state_updates(RECOVERY(settings[10].lower() == b"yes"))

    def _side_settings(self, data: bytes) -> None:
        updates: list[StateUpdate] = []
        for reported, key, value in wire.side_fields(data):
            if not value:
                continue
            for side in sides(reported):
                surface = SLEEP[side]
                if key == Setting.FIRMNESS and len(value) == 8:
                    before = self._saved.get(side)
                    saved = self._saved[side] = tuple(value)
                    # Reading the saved zones does not end a preview. Saving others does.
                    if side not in self._previewed or before not in (None, saved):
                        self._previewed.discard(side)
                        self._firmness[side] = saved
                        updates += self._firmness_updates(side)
                elif key == Setting.DYNAMIC_COILS:
                    (self._coils_off.discard if value[0] == 1 else self._coils_off.add)(side)
                elif key == Setting.BEFORE_BED:
                    updates.append(surface.before_bed(self._named(app.BEFORE_BED, value[0])))
                elif key == Setting.OVERNIGHT_LEVEL:
                    level = self._named(app.OVERNIGHT_LEVELS, value[0])
                    updates.append(surface.overnight_level(level))
                elif key in app.SWITCHES:
                    on, off = app.SWITCHES[Setting(key)]
                    # Only an explicit private setting turns tracking off.
                    enabled = value[0] != off if key == Setting.PRIVACY else value[0] == on
                    updates.append(surface.switches[key](enabled))
        self.forward_controller_state_updates(*updates)

    @staticmethod
    def _named(names: Mapping[str, int], value: int) -> str | None:
        return next((name for name, code in names.items() if code == value), None)

    def _update(self, data: bytes, *, reported: bool = False) -> None:
        """Follow the programs that a report or the mattress's list names.

        Only an end takes a program away. Anything else that is unclear keeps it
        until the next list.
        """
        if reported:
            self._unanswered = 0
        for op in wire.operations(data):
            key = (*op.key, op.side)
            if op.state == wire.ENDED:
                if self._running.pop(key, None) and op.code in _CLIMATE:
                    self._ended.update(sides(op.side))
                self._checking.discard(op.code)
                for other in self._running:
                    if other[:2] == op.key and set(sides(other[2])) & set(sides(op.side)):
                        self._doubted.add(other)
                continue
            if op.state == _NOT_STARTED and op.code in app.PLANNED_CLIMATE:
                continue
            clear = op.state in (wire.STARTING, wire.RUNNING) and not any(
                other != key and other[1:] == key[1:] for other in self._running
            )
            if reported and not clear:
                self._doubted.add(key)
            self._running[key] = op
            family = _MANUAL if op.code in _MANUAL else (op.code,)
            for started in [k for k in self._started if k[1] in family]:
                if set(sides(started[0])) <= set(sides(op.side)):
                    del self._started[started]
            if op.code in app.CHECK_SECONDS and op.code not in self._checking:
                self._checking.add(op.code)
                self._results.pop(op.code, None)

    def _find(self, side: Side, *codes: int) -> list[Operation]:
        """Programs that touch any of the selected sides, by code and then newest first."""
        chosen = set(sides(side))
        return [
            op
            for code in dict.fromkeys(codes)
            for op in reversed(self._running.values())
            if op.code == code and chosen & set(sides(op.side))
        ]

    def _active(self, side: Side, *codes: int) -> list[Operation]:
        return [op for op in self._find(side, *codes) if op.state != wire.STOPPING]

    def _pending(self, side: Side, *codes: int) -> str | None:
        chosen = set(sides(side))
        return next(
            (
                option
                for (started, code), (option, _) in reversed(self._started.items())
                if code in codes and chosen & set(sides(started))
            ),
            None,
        )

    def _publish(self) -> None:
        self._doubted &= self._running.keys()
        if self._started or self._doubted or self._ended or not self._listed:
            self._settle_later()
        else:
            self._cancel_settle()
        idle = "idle" if self._listed else None
        updates: list[StateUpdate] = []
        for side, surface in SLEEP.items():
            wave = next(iter(self._find(side, Program.WAVE)), None)
            wake_wave = next(iter(self._find(side, Program.WAKE_WAVE)), None)
            motion = wave or wake_wave
            updates += (
                surface.motion("wave" if wave else "wake_wave" if wake_wave else idle),
                surface.remaining(motion.remaining if motion else None),
                surface.duration(motion.duration if motion else None),
                surface.wave(self._wave_option(side, wave, wake_wave)),
            )
            program = next(iter(self._find(side, Program.POOR_AIR, *_CLIMATE)), None)
            boost = next(iter(self._find(side, Program.BOOST)), None)
            updates += (
                surface.program(self._program_name(side, program)),
                surface.program_remaining(program.remaining if program else None),
                surface.temperature(self._temperature_option(side)),
                surface.boost(
                    _BOOST_NAMES.get(next(iter(boost.extra), 0))
                    if boost
                    else self._pending(side, Program.BOOST) or self._confirmed_off(side)
                ),
            )
        self.forward_controller_state_updates(*updates, *self._check_updates())

    def _wave_option(
        self, side: Side, wave: Operation | None, wake_wave: Operation | None
    ) -> str | None:
        if wave:
            return str(wave.duration // 60)
        # Off then stops the wake program.
        return self._pending(side, Program.WAVE) or (
            None if wake_wave or not self._listed else OFF
        )

    def _confirmed_off(self, side: Side) -> str | None:
        return OFF if self._listed and side not in self._ended else None

    def _temperature_option(self, side: Side) -> str | None:
        """Unknown while another program heats or cools, so that Off can stop it."""
        levels = self._active(side, *_MANUAL) or self._find(side, *_MANUAL)
        if levels:
            order = list(self._running.values())
            newest = max(levels, key=order.index)
            return _LEVEL_NAMES.get(Program(newest.code), "automatic")
        if option := self._pending(side, *_MANUAL):
            return option
        return None if self._find(side, *_CLIMATE) else self._confirmed_off(side)

    def _program_name(self, side: Side, op: Operation | None) -> str | None:
        if op is None:
            if self._pending(side, *_MANUAL):
                return "manual"
            return self._confirmed_off(side)
        if op.code == Program.BOOST:
            return f"overnight_{_BOOST_NAMES.get(next(iter(op.extra), 0), 'adjusted')}"
        if op.code in app.OTHER_CLIMATE:
            return "other"
        return {
            Program.POOR_AIR: "poor_air",
            Program.BEFORE_BED: "before_bed",
            Program.OVERNIGHT: "overnight",
            Program.WAKE_CLIMATE: "wake",
            Program.WAKE_ASSIST: "wake",
        }.get(Program(op.code), "manual")

    # Programs

    async def _start(
        self, side: Side, code: Program, option: str, seconds: int, extra: bytes = b""
    ) -> None:
        link = self._live()
        # Kept and shown when the answer is lost: the program may run.
        due = asyncio.get_running_loop().time() + app.START_REPORT_TIMEOUT
        self._started[side, code] = option, due
        self._unanswered = 0

        def refused() -> None:
            self._started.pop((side, code), None)

        try:
            await link.exchange(
                wire.run(side, code, seconds, extra),
                self._coordinator.cancel_command,
                on_refused=refused,
            )
        finally:
            if self._link is link and link.ready:
                self._publish()

    async def _settle(self) -> None:
        try:
            await self._read_programs(None, timeout=app.STOP_REPLY_TIMEOUT)
        except ServiceValidationError:
            self._unanswered += 1
            self._publish()

    async def _stop(self, op: Operation) -> None:
        """Ask one program to stop. A report or the next list shows whether it did."""

        def current() -> bool:
            # The mattress reuses the number of a program that ended.
            return (*op.key, op.side) in self._running

        # As in the app, a stop names every timed program as the before-bed one.
        timed = op.code in (Program.BOOST, *app.TIMED_CLIMATE)
        await self._live().exchange(
            wire.stop(
                op.identifier,
                Program.BEFORE_BED if timed else op.code,
                cancel=op.code != Program.WAVE,
            ),
            asyncio.Event(),
            timeout=app.STOP_REPLY_TIMEOUT,
            admit=current,
        )

    async def _skip_wake(self, side: Side) -> None:
        await self._live().exchange(
            wire.cancel_wake(side), asyncio.Event(), timeout=app.STOP_REPLY_TIMEOUT
        )

    async def _stop_programs(
        self, side: Side, *codes: Program, tried: set[_Key] | None = None
    ) -> None:
        """Stop programs by number, until a new list from the mattress names none.

        A program that was started but not reported has no number yet, so this
        waits for it as long as the app does. ``tried`` collects what was stopped,
        also when another program's stop fails.
        """
        link = self._live()
        failed: ServiceValidationError | None = None
        tried = set() if tried is None else tried

        def same_link() -> None:
            # The numbers belong to this connection. The next one lists again.
            if self._live() is not link:
                raise BedNotConnectedError()

        async def attempt(step: Awaitable[None]) -> bool:
            # A refused or unanswered stop must not leave the other programs running.
            nonlocal failed
            try:
                await step
            except ServiceValidationError as err:
                failed = failed or err
                return False
            return True

        async def stop_listed() -> None:
            woken: set[Side] = set()
            for op in self._find(side, *codes):
                same_link()
                tried.add((*op.key, op.side))
                if op.state == wire.STOPPING:
                    continue
                if op.code not in (*app.WAKE_PROGRAMS, Program.WAKE_WAVE):
                    await attempt(self._stop(op))
                elif op.side not in woken:
                    woken.add(op.side)
                    await attempt(self._skip_wake(op.side))

        await stop_listed()
        clock = asyncio.get_running_loop().time
        deadline = clock() + app.STOP_DEADLINE
        while True:
            same_link()
            read = await attempt(
                self._read_programs(asyncio.Event(), timeout=app.STOP_REPLY_TIMEOUT)
            )
            if read and Program.WAVE in codes:
                await attempt(self._stop_unreported_wave(side))
            listed = {(*op.key, op.side) for op in self._find(side, *codes)}
            if read and not listed and not self._pending(side, *codes):
                return
            if clock() >= deadline and listed <= tried:
                raise failed or invalid("bryte_program_unreported")
            await stop_listed()
            await asyncio.sleep(app.STOP_POLL)

    async def _stop_unreported_wave(self, side: Side) -> None:
        """As in the app, a placeholder number stops a wave that was not reported.

        It names no side, so it must not be sent while another wave runs.
        """
        if self._pending(side, Program.WAVE) and not self._find(Side.BOTH, Program.WAVE):
            waves = [k for k in self._started if k[1] == Program.WAVE]
            if len(waves) == 1:
                await self._live().exchange(
                    wire.stop(app.UNREPORTED, Program.WAVE),
                    asyncio.Event(),
                    timeout=app.STOP_REPLY_TIMEOUT,
                )
                self._started.pop(waves[0], None)
                self._publish()

    async def set_temperature(self, side: Side, option: str) -> None:
        if option == OFF:
            await self._stop_programs(side, *_CLIMATE)
            return
        firmware = self._live().firmware
        if (option == "automatic") is (firmware >= app.CLIMATE_LEVELS):
            raise invalid("bryte_feature")
        self._check_air(side)
        if option == "automatic":
            await self._start(side, Program.MANUAL, option, 0)
        else:
            await self._start(side, app.LEVELS[option], option, app.LEVEL_SECONDS)

    async def set_boost(self, side: Side, option: str) -> None:
        if option != OFF:
            if self._live().firmware < app.CLIMATE_LEVELS:
                raise invalid("bryte_feature")
            self._check_air(side)
            if not self._active(side, Program.OVERNIGHT):
                await self._read_programs(self._coordinator.cancel_command)
            if not self._active(side, Program.OVERNIGHT):
                raise invalid("bryte_overnight_only")
        if option == OFF or self._find(side, Program.BOOST) or self._pending(side, Program.BOOST):
            await self._stop_programs(side, Program.BOOST)
        if option != OFF:
            await self._start(side, Program.BOOST, option, 0, bytes([app.BOOSTS[option]]))

    def _check_air(self, side: Side) -> None:
        if self._active(side, Program.POOR_AIR):
            raise invalid("bryte_poor_air")

    async def resume_temperature(self) -> None:
        if self._live().firmware < app.AIR_QUALITY:
            raise invalid("bryte_feature")
        if not self._active(Side.BOTH, Program.POOR_AIR):
            await self._read_programs(asyncio.Event())
        if not (paused := self._active(Side.BOTH, Program.POOR_AIR)):
            raise invalid("bryte_air_clear")
        for op in paused:
            await self._stop(op)
        await self._read_programs(asyncio.Event())

    async def set_wave(self, side: Side, option: str) -> None:
        if option == OFF:
            await self._stop_programs(side, *_WAVES)
            return
        minutes = int(option)
        if minutes not in app.WAVE_MINUTES:
            raise invalid("bryte_wave_minutes")
        if self._find(side, Program.WAVE) or self._pending(side, Program.WAVE):
            await self._stop_programs(side, *_WAVES)
        await self._start(side, Program.WAVE, option, minutes * 60, app.WAVE_SHAPE)

    async def stop_all(self) -> None:
        """Stop the waves, the bed checks and every heating or cooling program."""
        await self._stop_programs(Side.BOTH, *_WAVES, *_CLIMATE, *app.CHECK_SECONDS)

    async def stop_motion(
        self, side: Side, *, wake_only: bool = False, device: str | None = None
    ) -> None:
        if device is not None:  # A Bryte Balance playback timeline.
            raise invalid("bryte_feature")
        if wake_only:
            await self._skip_wake(side)
        else:
            await self._stop_programs(side, *_WAVES)

    # Bed checks

    async def check(self, code: Program) -> None:
        self._results.pop(code, None)
        self._checking.add(code)
        await self._start(Side.BOTH, code, "running", app.CHECK_SECONDS[code])

    async def stop_checks(self) -> None:
        tried: set[_Key] = set()
        try:
            await self._stop_programs(Side.BOTH, *app.CHECK_SECONDS, tried=tried)
        finally:
            for key in tried - self._running.keys():
                self._results.pop(key[1], None)
            if self._link:
                self._publish()

    def _check_results(self, kind: int, rows: list[tuple[int, int]]) -> None:
        names = app.TESTS[kind]
        results = self._results.setdefault(_REPORT_CHECKS[kind], {})
        results.update({names[test]: value for test, value in rows if test in names})
        self.forward_controller_state_updates(*self._check_updates())

    def _check_updates(self) -> tuple[StateUpdate, ...]:
        results = [row for rows in self._results.values() for row in rows.items()]
        problems = sorted(name for name, value in results if value != app.PASSED)
        checks = tuple(app.CHECK_SECONDS)
        if self._find(Side.BOTH, *checks) or self._pending(Side.BOTH, *checks):
            state = "running"
        else:
            state = "problem" if problems else "passed" if results else "idle"
        return CHECK(state), CHECK_PROBLEMS(problems if results else None), CHECK_COUNT(
            len(results) or None
        )

    # Firmness

    def _firmness_updates(self, side: Side) -> tuple[StateUpdate, ...]:
        values = self._firmness.get(side)
        surface = SLEEP[side]
        if values is None:
            return surface.firmness(None), surface.contour(None)
        return surface.firmness(_average(values)), surface.contour(_contour(values))

    async def adjust(self, side: Side, values: Sequence[int], *, save: bool = False) -> None:
        link = self._live()
        if len(values) != 8 or not all(type(v) is int and 0 <= v <= 100 for v in values):
            raise invalid("bryte_firmness")
        # The app refuses while either side moves, or with the coils turned off.
        if self._find(Side.BOTH, *_WAVES) or self._pending(Side.BOTH, *_WAVES):
            raise invalid("bryte_busy")
        if self._coils_off.intersection(sides(side)):
            raise invalid("bryte_coils_off")

        def show(delivery: Delivery) -> None:
            if delivery is Delivery.NONE or self._link is not link:
                return
            for target in sides(side):
                for zones in (self._firmness, self._saved) if save else (self._firmness,):
                    zones.pop(target, None)
                    if delivery is Delivery.SENT:
                        zones[target] = tuple(values)
                if not save:
                    self._previewed.add(target)
                elif delivery is Delivery.SENT:
                    self._previewed.discard(target)
                self.forward_controller_state_updates(*self._firmness_updates(target))

        # The next step builds on these zones, so they follow the state shown.
        with delivered(show):
            await link.exchange(
                wire.zones(side, values, preview=not save), self._coordinator.cancel_command
            )

    async def set_level(self, side: Side, value: float) -> None:
        current = self._firmness.get(side) or self._saved.get(side, app.FIRMNESS["medium"])
        change = min(100 - max(current), max(-min(current), int(value) - _average(current)))
        await self.adjust(side, [zone + change for zone in current])

    async def firmness(
        self,
        side: Side,
        mode: str,
        values: Sequence[int] = (),
        *,
        target: int = 50,
        level: float | None = None,
        code: str = "default",
    ) -> None:
        if mode not in ("preview", "restore", "save") or code != "default":
            raise invalid("bryte_feature")
        if mode == "restore" and not values:
            saved = {self._saved.get(key) for key in sides(side)}
            if len(saved) != 1 or None in saved:
                raise invalid("bryte_no_saved")
            values = self._saved[sides(side)[0]]
        await self.adjust(side, values, save=mode == "save")

    # Settings

    async def _set_side(self, side: Side, key: Setting, value: int, *updates: StateUpdate) -> None:
        link = self._live()
        with self.sent_state(*updates, is_current=lambda: self._link is link):
            await link.exchange(
                wire.side_settings(side, [wire.setting(key, value)]),
                self._coordinator.cancel_command,
            )

    async def set_switch(self, side: Side, key: Setting, enabled: bool) -> None:
        on, off = app.SWITCHES[key]
        await self._set_side(
            side,
            key,
            on if enabled else off,
            *(SLEEP[target].switches[key](enabled) for target in sides(side)),
        )

    async def set_before_bed(self, side: Side, option: str) -> None:
        if option not in app.before_bed_options(self._live().firmware):
            raise invalid("bryte_feature")
        await self._set_side(
            side, Setting.BEFORE_BED, app.BEFORE_BED[option], SLEEP[side].before_bed(option)
        )

    async def set_overnight_level(self, side: Side, option: str) -> None:
        if option not in app.overnight_options(self._live().firmware):
            raise invalid("bryte_feature")
        await self._set_side(
            side,
            Setting.OVERNIGHT_LEVEL,
            app.OVERNIGHT_LEVELS[option],
            SLEEP[side].overnight_level(option),
        )

    async def preferences(self, side: Side, settings: Mapping[str, Any]) -> None:
        link = self._live()
        cancel = self._coordinator.cancel_command
        if set(settings) - {
            "bed_name", "time_zone", "privacy", "wake_assist", "wake_surface", "days",
        }:
            raise invalid("bryte_feature")
        system = [
            wire.setting(key, settings[name])
            for key, name in ((4, "bed_name"), (2, "time_zone"))
            if name in settings
        ]
        rows = []
        for key, name in ((Setting.WAKE_TIME, "wake"), (Setting.BED_TIME, "bed")):
            times = {
                row["day"]: row[name] for row in settings.get("days", ()) if row[name] != 65535
            }
            if times:
                rows.append(wire.setting(key, wire.day_times(sorted(times.items()))))
        switches = {
            key: enabled
            for key, name, enabled in (
                (Setting.PRIVACY, "privacy", not settings.get("privacy")),
                (Setting.WAKE_ASSIST, "wake_assist", bool(settings.get("wake_assist"))),
                (Setting.WAKE_WAVE, "wake_surface", settings.get("wake_surface") == "wave"),
            )
            if name in settings
        }
        rows += [wire.setting(k, app.SWITCHES[k][not enabled]) for k, enabled in switches.items()]
        if not system and not rows:
            raise invalid("bryte_preferences")
        if system:
            await link.exchange(
                wire.Request(wire.Command.SYSTEM_SETTINGS, b"".join(system)), cancel
            )
        if rows:
            updates = (
                SLEEP[target].switches[key](enabled)
                for target in sides(side)
                for key, enabled in switches.items()
            )
            with self.sent_state(*updates, is_current=lambda: self._link is link):
                await link.exchange(wire.side_settings(side, rows), cancel)

    def _forget_reset(self, link: Link, side: Side) -> None:
        """Drop the settings a reset erased, and ask again for those and the programs."""
        self._listed = False
        for target in sides(side):
            self._saved.pop(target, None)
            self._firmness.pop(target, None)
            self._previewed.discard(target)
            self._coils_off.discard(target)
            surface = SLEEP[target]
            self.forward_controller_state_updates(
                surface.firmness(None),
                surface.contour(None),
                surface.before_bed(None),
                surface.overnight_level(None),
                *(key(None) for key in surface.switches.values()),
            )
        self._publish()
        self._queue(link, self.refresh)

    async def control(self, side: Side, action: str, *, minutes: int = 0) -> None:
        link = self._live()
        cancel = self._coordinator.cancel_command
        if action == "refresh":
            await self.refresh()
        elif action in ("temperature_off", "automatic", *app.LEVELS):
            await self.set_temperature(side, OFF if action == "temperature_off" else action)
        elif action in ("adjustment_off", *app.BOOSTS):
            await self.set_boost(side, OFF if action == "adjustment_off" else action)
        elif action == "resume_temperature":
            await self.resume_temperature()
        elif action == "wave":
            await self.set_wave(side, str(minutes))
        elif action in ("stop_motion", "stop_wake"):
            await self.stop_motion(side, wake_only=action == "stop_wake")
        elif action in _CHECKS:
            await self.check(_CHECKS[action])
        elif action == "stop_checks":
            await self.stop_checks()
        elif action == "restart":
            await link.exchange(wire.DELAYED_RESTART, cancel)
        elif action in ("reset_side", "reset"):
            whole = action == "reset"

            def show(delivery: Delivery) -> None:
                if delivery is not Delivery.NONE and self._link is link:
                    self._forget_reset(link, Side.BOTH if whole else side)

            with delivered(show):
                await link.exchange(wire.RESET if whole else wire.reset_side(side), cancel)
        else:
            raise invalid("bryte_feature")

    # Entities

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return SENSORS

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        async def level(side: Side, ctrl: BedController, value: float) -> None:
            await _bed(ctrl).set_level(side, value)

        return tuple(
            ControllerNumberSpec(
                s.firmness,
                s.firmness,
                s.firmness,
                0,
                100,
                1,
                partial(level, side),
                PERCENTAGE,
                assumed_state=True,
                scheduler_resource=preview_resource(side),
                card=CARD_FIRMNESS,
            )
            for side, s in SLEEP.items()
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        async def temperature(side: Side, ctrl: BedController, option: str) -> None:
            await _bed(ctrl).set_temperature(side, option)

        async def boost(side: Side, ctrl: BedController, option: str) -> None:
            await _bed(ctrl).set_boost(side, option)

        async def wave(side: Side, ctrl: BedController, option: str) -> None:
            await _bed(ctrl).set_wave(side, option)

        async def contour(side: Side, ctrl: BedController, option: str) -> None:
            await _bed(ctrl).adjust(side, app.FIRMNESS[option])

        async def before_bed(side: Side, ctrl: BedController, option: str) -> None:
            await _bed(ctrl).set_before_bed(side, option)

        async def overnight(side: Side, ctrl: BedController, option: str) -> None:
            await _bed(ctrl).set_overnight_level(side, option)

        firmware = self._firmware
        levels = tuple(app.LEVELS) if firmware >= app.CLIMATE_LEVELS else ("automatic",)
        specs: list[ControllerSelectSpec] = []
        for side, s in SLEEP.items():
            name = side.name.lower()
            specs += (
                ControllerSelectSpec(
                    s.temperature,
                    s.temperature,
                    s.temperature,
                    (OFF, *levels),
                    partial(temperature, side),
                    scheduler_resource=f"bryte_temperature:{name}",
                    card=CARD_CLIMATE,
                ),
                ControllerSelectSpec(
                    s.boost,
                    s.boost,
                    s.boost,
                    (OFF, *app.BOOSTS),
                    partial(boost, side),
                    scheduler_resource=f"bryte_temperature:{name}",
                    available_fn=lambda ctrl: _bed(ctrl)._firmware >= app.CLIMATE_LEVELS,
                    card=CARD_CLIMATE,
                ),
                ControllerSelectSpec(
                    s.wave,
                    s.wave,
                    s.wave,
                    (OFF, *map(str, app.WAVE_MINUTES)),
                    partial(wave, side),
                    scheduler_resource=f"bryte_wave:{name}",
                ),
                ControllerSelectSpec(
                    s.contour,
                    s.contour,
                    s.contour,
                    tuple(app.FIRMNESS),
                    partial(contour, side),
                    scheduler_resource=preview_resource(side),
                    card=CARD_FIRMNESS,
                ),
                ControllerSelectSpec(
                    s.before_bed,
                    s.before_bed,
                    s.before_bed,
                    app.before_bed_options(firmware),
                    partial(before_bed, side),
                    cancel_running=False,
                    scheduler_resource="configuration",
                    entity_category=EntityCategory.CONFIG,
                    card=CARD_CLIMATE,
                ),
                ControllerSelectSpec(
                    s.overnight_level,
                    s.overnight_level,
                    s.overnight_level,
                    app.overnight_options(firmware),
                    partial(overnight, side),
                    cancel_running=False,
                    scheduler_resource="configuration",
                    entity_category=EntityCategory.CONFIG,
                    card=CARD_CLIMATE,
                ),
            )
        return tuple(specs)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        async def switch(side: Side, key: Setting, ctrl: BedController, enabled: bool) -> None:
            await _bed(ctrl).set_switch(side, key, enabled)

        return tuple(
            ControllerSwitchSpec(
                s.switches[key],
                s.switches[key],
                partial(switch, side, key),
                s.switches[key],
                # The app never reads this one back.
                assumed_state=key == Setting.OVERNIGHT,
                cancel_running=False,
                scheduler_resource="configuration",
                entity_category=EntityCategory.CONFIG,
            )
            for side, s in SLEEP.items()
            for key in app.SWITCHES
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        async def skip(side: Side, ctrl: BedController) -> None:
            await _bed(ctrl).stop_motion(side, wake_only=True)

        return (
            *(
                ControllerButtonSpec(
                    f"bryte_{side.name.lower()}_skip_wake",
                    f"Skip {side.name.lower()} wake program today",
                    partial(skip, side),
                    "mdi:alarm-off",
                    f"bryte_{side.name.lower()}_skip_wake",
                    cancel_movement=False,
                    scheduler_resource="configuration",
                )
                for side in SLEEP
            ),
            ControllerButtonSpec(
                "bryte_resume_temperature",
                "Resume bed temperature after poor air quality",
                lambda ctrl: _bed(ctrl).resume_temperature(),
                "mdi:air-filter",
                "bryte_resume_temperature",
                cancel_movement=False,
                scheduler_resource="configuration",
                card=CARD_CLIMATE,
            ),
            *unique_buttons(
                (
                    catalog_button(
                        "bryte_refresh",
                        "Refresh mattress activity",
                        lambda ctrl: _bed(ctrl).refresh(),
                        kind=Kind.EXTRA,
                        diagnostic=True,
                        inspection=True,
                    ),
                )
            ),
        )
