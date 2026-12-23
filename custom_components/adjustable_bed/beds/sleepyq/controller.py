"""星港智能 (SleepyQ) air beds: lift targets, firmness, anti-snore and wake-up alarms."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator, Mapping
from contextlib import suppress
from dataclasses import replace
from functools import cached_property
from typing import TYPE_CHECKING, Any

from ...alarm import AlarmCapability, AlarmRequest
from ...card import CARD_FIRMNESS
from ...codec import shus
from ...codec import sleepyq as wire
from ...command_scheduler import note_frame_skipped
from ...const import CONF_BLE_DEVICE_NAME, CONF_PRODUCT_TYPE
from ...errors import BedCommandTimedOutError, invalid
from ...position_seek import PositionSeekPolicy, SeekSample
from ...profiles import sleepyq as app
from ..base import BedController, require_controller
from ..catalog_buttons import Kind, catalog_button, save_button, unique_buttons
from ..entity_specs import (
    POSITION_UNIT_PERCENT,
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorCommandCallable,
    PositionNumberSpec,
    build_position_number_spec,
)
from . import state
from .link import Link, SleepyQLink, find_route

if TYPE_CHECKING:
    from ..builder import BuildContext
    from ..lifecycle import ControllerSession


def _live(ctrl: BedController) -> SleepyQController:
    return require_controller(ctrl, SleepyQController)


class _TargetPolicy(PositionSeekPolicy):
    """Send every target: the bed may still be on its way to an older one."""

    def accepts_position(self, sample: SeekSample) -> bool:
        return False


class SleepyQController(SleepyQLink):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        # What the app keeps in its own account: one firmness set a side, and the
        # alarms, since the bed only reports how many it has.
        self._saved: dict[str, tuple[int, ...]] = {}
        self._alarms: dict[str, dict[int, wire.Alarm]] = {side: {} for side in app.SIDES}
        self._wake_strength = "low"

    # --- Stored settings ------------------------------------------------------

    @property
    def persisted_app_state(self) -> Mapping[str, object]:
        return {
            "firmness": {side: list(levels) for side, levels in self._saved.items()},
            "alarms": {
                side: {str(slot): list(alarm) for slot, alarm in rows.items()}
                for side, rows in self._alarms.items()
            },
            "wake_strength": self._wake_strength,
        }

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        def bytes_of(value: object, size: int) -> tuple[int, ...] | None:
            if (
                isinstance(value, (list, tuple))
                and len(value) == size
                and all(type(item) is int and 0 <= item <= 255 for item in value)
            ):
                return tuple(value)
            return None

        firmness, alarms = state.get("firmness"), state.get("alarms")
        for side in app.SIDES:
            levels = bytes_of(firmness.get(side), 4) if isinstance(firmness, Mapping) else None
            if levels is not None:
                self._saved[side] = levels
            rows = alarms.get(side) if isinstance(alarms, Mapping) else None
            for slot in range(1, app.ALARM_SLOTS + 1):
                row = bytes_of(rows.get(str(slot)), 4) if isinstance(rows, Mapping) else None
                if row is not None:
                    self._alarms[side][slot] = (row[0], row[1], row[2], row[3])
        strength = state.get("wake_strength")
        if isinstance(strength, str) and strength in app.STRENGTHS:
            self._wake_strength = strength
        self._show_wake_strength()

    def _show_wake_strength(self) -> None:
        self.forward_controller_state_updates(state.WAKE_STRENGTH(self._wake_strength))

    def choose_wake_strength(self, strength: str) -> None:
        self._wake_strength = strength
        self._show_wake_strength()
        self._coordinator.save_app_state(self)

    # --- Session --------------------------------------------------------------

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._show_wake_strength()
        await session.async_start_notify()

    @property
    def diagnostic_poll_interval(self) -> float:
        return app.STARTUP_SECONDS

    async def async_refresh_diagnostics(self) -> None:
        """Send what the app sends after connecting. A command goes first."""
        link = self.link
        # The plain app sets the clock only before a top-up schedule.
        if link.plain:
            return
        if not link.started:
            # A bed that does not answer gets them once, not at every poll.
            with suppress(BedCommandTimedOutError):
                await self.send_clock(link)
        if not link.automatic_read:
            await self.read_automatic(link)
            link.automatic_read = True
        if not link.started:
            with suppress(BedCommandTimedOutError):
                await self.send(link, wire.VERSION_QUERY, track=False)
            link.started = True

    @property
    def supports_clock_sync(self) -> bool:
        return self._account is not None

    async def sync_clock(self) -> None:
        await self.send_clock(self.link, track=True)

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        return {"plain": self.plain, "lift": str(self.lift)}

    # --- Bed modes --------------------------------------------------------------

    async def _unlocked(self) -> Link:
        """The app covers its lift, anti-snore and wake-up screens in child mode."""
        link = self.link
        await self.reported(link, lambda: link.mode is not None, app.MODE_WAIT)
        self._refuse_in_child_mode(link)
        return link

    def _refuse_in_child_mode(self, link: Link) -> None:
        """Also checked before every write, since child mode can start meanwhile.

        A new connection that has no report yet keeps the lock the last one showed.
        """
        locked = self._coordinator.controller_state.get(state.CHILD) is True
        if link.mode == app.Mode.CHILD or link.mode is None and locked:
            note_frame_skipped()
            raise invalid("sleepyq_child_mode")

    async def _mode(self) -> tuple[Link, int]:
        """One value carries every mode, so a change needs the current one."""
        link = self.link
        await self.reported(link, lambda: link.mode is not None, app.REPORT_WAIT)
        if link.mode is None:
            raise invalid("sleepyq_not_reported")
        return link, link.mode

    async def _set_mode(
        self, link: Link, value: int, guard: Callable[[Link], None] | None = None
    ) -> None:
        with self.sent_state(*state.modes(value), is_current=lambda: self.current(link)):
            frame = shus.mode(value) if link.plain else wire.mode(value)
            await self.send(link, frame, guard=guard)
        link.mode = value

    async def set_child(self, on: bool) -> None:
        link, mode = await self._mode()
        if on == (mode == app.Mode.CHILD):
            return
        if on and self._snore_sides and not await self.reported(
            link, lambda: link.alarms is not None, app.REPORT_WAIT
        ):
            raise invalid("sleepyq_not_reported")

        def conflict(link: Link) -> None:
            # Child mode itself is this command's own result, reported before its answer.
            if link.mode not in (app.Mode.NORMAL, app.Mode.CHILD) or any(link.alarms or ()):
                note_frame_skipped()
                raise invalid("sleepyq_child_conflict")

        if on:
            await self._set_mode(link, app.Mode.CHILD, conflict)
        else:
            await self._set_mode(link, app.Mode.NORMAL)

    async def set_privacy(self, on: bool) -> None:
        link, mode = await self._mode()
        if on and mode == app.Mode.CHILD:
            raise invalid("sleepyq_child_mode")
        private = {app.Mode.PRIVACY: app.Mode.NORMAL, app.Mode.ANTI_SNORE_PRIVACY: app.Mode.ANTI_SNORE}
        if on == (mode in private):
            return
        if on:
            snoring = mode == app.Mode.ANTI_SNORE
            await self._set_mode(
                link,
                app.Mode.ANTI_SNORE_PRIVACY if snoring else app.Mode.PRIVACY,
                self._refuse_in_child_mode,
            )
        else:
            await self._set_mode(link, private[mode], self._refuse_in_child_mode)

    # --- Lift -------------------------------------------------------------------

    @cached_property
    def axes(self) -> tuple[str, ...]:
        return tuple(app.ENCRYPTED_REPORT.get(self.lift, ()))

    @property
    def supports_position_feedback(self) -> bool:
        return bool(self.axes)

    @property
    def supports_direct_position_control(self) -> bool:
        return bool(self.axes)

    @property
    def supports_combined_position_control(self) -> bool:
        return bool(self.axes)

    @property
    def reports_percentage_position(self) -> bool:
        return True

    @property
    def position_seek_policy(self) -> PositionSeekPolicy:
        return _TargetPolicy(self)

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        split = self.lift is app.Lift.SPLIT
        names = {"back": "shus_left_back" if split else "back", "right_back": "right_back"}
        return tuple(
            replace(
                build_position_number_spec(
                    "legs" if axis == "legs" else "back",
                    max_value=100,
                    unit=POSITION_UNIT_PERCENT,
                    step=app.LIFT_STEP,
                    key=f"{names.get(axis, axis)}_position",
                    position_key=axis,
                ),
                motor=names.get(axis, axis),
            )
            for axis in self.axes
        )

    def validate_position_request(self, motor: str, position: float) -> None:
        if motor not in self.axes:
            raise self.not_supported(motor)

    async def set_motor_position(self, motor: str, position: int) -> None:
        await self.set_motor_positions({motor: position})

    async def set_motor_positions(self, positions: Mapping[str, int]) -> None:
        """Send one target for every part. The parts not named keep their place."""
        for axis, value in positions.items():
            self.validate_position_request(axis, value)
        link = await self._unlocked()
        missing = set(self.axes) - set(positions)
        if not await self.reported(
            link, lambda: missing <= set(self.lift_values(link)), app.REPORT_WAIT
        ):
            raise invalid("sleepyq_position_unknown")
        steps = {
            axis: min(100, max(0, value)) // app.LIFT_STEP
            for axis, value in {**self.lift_values(link), **positions}.items()
        }
        head, foot = steps["back"], steps["legs"]
        target = (head, foot, steps.get("right_back", head), foot)

        out = False

        def sent() -> None:
            nonlocal out
            out = True
            now = asyncio.get_running_loop().time()
            link.sent = (head * app.LIFT_STEP, foot * app.LIFT_STEP)
            link.targets = {axis: (steps[axis] * app.LIFT_STEP, now) for axis in self.axes}

        frame = shus.motor_vector(*target) if link.plain else wire.lift(*target)
        try:
            await self.send(link, frame, sent=sent, guard=self._refuse_in_child_mode)
        except BaseException:
            if out:
                # Not accepted, or stopped. Another part must not send it again.
                link.targets = {}
            raise
        await self.follow_autonomous_move()

    async def recall(self, name: str, side: str | None = None) -> None:
        """The app's presets move one head and the foot. Without a side, both heads."""
        head, foot, _ = app.PRESETS[name]
        heads = [axis for axis in self.axes if axis != "legs"]
        if side is not None:
            heads = [heads[app.SIDES.index(side)]]
        await self.set_motor_positions({**dict.fromkeys(heads, head), "legs": foot})

    @property
    def supports_preset_flat(self) -> bool:
        return bool(self.axes)

    supports_preset_zero_g = supports_preset_reading = supports_preset_flat

    async def preset_flat(self) -> None:
        await self.recall("flat")

    async def preset_zero_g(self) -> None:
        await self.recall("zero_g")

    async def preset_reading(self) -> None:
        await self.recall("reading")

    # --- Firmness -----------------------------------------------------------------

    @cached_property
    def zones(self) -> tuple[str, ...]:
        return app.zones(self._ble_name)

    def _manual(self, link: Link, side: str) -> None:
        """The app hides manual firmness while the side adjusts itself."""
        if link.automatic and link.automatic[app.SIDES.index(side)] > 1:
            raise invalid("sleepyq_automatic_on")

    async def set_firmness(self, side: str, zone: str, level: int) -> None:
        link = self.link
        self._manual(link, side)
        index = app.SIDES.index(side) * 4 + app.ZONES.index(zone)
        values = [level if i == index else 0 for i in range(8)]
        with self.sent_state(
            state.FIRMNESS[side, zone](level), is_current=lambda: self.current(link)
        ):
            await self.send(link, wire.zones(values, short=app.short_zones(self._ble_name)))

    async def save_firmness(self, side: str) -> None:
        """Remember the side's reported firmness here. The app sends nothing either."""
        link = self.link
        await self.reported(link, lambda: link.firmness is not None, app.REPORT_WAIT)
        if link.firmness is None:
            raise invalid("sleepyq_not_reported")
        first = app.SIDES.index(side) * 4
        self._saved[side] = link.firmness[first : first + 4]
        self._coordinator.save_app_state(self)

    async def recall_firmness(self, side: str) -> None:
        link = self.link
        self._manual(link, side)
        if (saved := self._saved.get(side)) is None:
            raise invalid("sleepyq_nothing_saved")
        levels = [app.round_zone(level) for level in saved]
        values = [*levels, *[0] * 4] if side == "left" else [*[0] * 4, *levels]
        await self.send(
            link, wire.zones(values, recall=True, short=app.short_zones(self._ble_name))
        )

    async def _then_read_automatic(self, link: Link, started: float) -> None:
        """The app asks for the automatic modes 1.5 s after changing one."""
        if self._coordinator.command_scheduler.has_pending:
            # The waiting command goes first. The next poll then reads them.
            link.automatic_read = False
            return
        await self._wait_until(link, asyncio.Event(), started + app.ANSWER_SECONDS)
        await self.read_automatic(link)

    async def set_automatic(
        self, side: str, mode: str, person: tuple[str, int, int, int] | None
    ) -> None:
        """``person`` is sex, age, height and weight. It is used once and never stored."""
        if self.plain:
            raise self.not_supported("automatic firmness")
        link = self.link
        index = app.SIDES.index(side)
        if mode == "off":
            frame = wire.automatic_off(index)
        elif person is None:
            raise invalid("sleepyq_person")
        else:
            sex, age, height, weight = person
            frame = wire.automatic(
                index,
                app.AUTOMATIC[mode],
                age=age,
                height=height,
                weight=weight,
                # The app always sends sleep mode as male.
                sex=1 if mode == "sleep" else app.SEXES[sex],
                levels=app.firmness(sex, weight, height),
            )
        with self.sent_state(state.AUTOMATIC[side](mode), is_current=lambda: self.current(link)):
            started = await self.send(link, frame, private=True)
        await self._then_read_automatic(link, started)

    async def reset_automatic(self, side: str) -> None:
        """The app shows this reset only while the side adjusts itself."""
        link = self.link
        if link.automatic is None:
            await self.read_automatic(link)
            await self.reported(link, lambda: link.automatic is not None, app.REPORT_WAIT)
        index = app.SIDES.index(side)
        if link.automatic is None or link.automatic[index] < 2:
            raise invalid("sleepyq_automatic_off")
        started = await self.send(link, wire.automatic_reset(index))
        await self._then_read_automatic(link, started)

    async def set_experience(self, on: bool) -> None:
        link = self.link
        with self.sent_state(state.EXPERIENCE(on), is_current=lambda: self.current(link)):
            started = await self.send(link, wire.experience(on))
        await self._then_read_automatic(link, started)

    async def set_automatic_hours(
        self, side: str, start: tuple[int, int], end: tuple[int, int]
    ) -> None:
        if self.plain:
            raise self.not_supported("automatic firmness")
        await self.send(
            self.link, wire.automatic_hours(app.SIDES.index(side), start, end), private=True
        )

    async def set_top_up(self, at: tuple[int, int] | None, days: int) -> None:
        """A schedule without days is off. It keeps a time, as in the app."""
        link = self.link
        if at is None:
            at = link.top_up[:2] if link.top_up is not None else app.TOP_UP_TIME
        if link.plain:
            await self.send_clock(link)
            frame = shus.schedule(shus.ScheduleKind.INFLATION, *at, days)
        else:
            frame = wire.top_up(*at, days)
        with self.sent_state(*state.top_up(*at, days), is_current=lambda: self.current(link)):
            await self.send(link, frame)

    # --- Anti-snore and wake-up -----------------------------------------------------

    @property
    def _snore_sides(self) -> tuple[str, ...]:
        if self.plain or not self.axes:
            return ()
        return app.SIDES if self.lift is app.Lift.SPLIT else app.SIDES[:1]

    async def set_snore(
        self,
        side: str,
        *,
        strength: str | None = None,
        sensitivity: int | None = None,
        duration: str | None = None,
    ) -> None:
        """Change one setting. The frame carries all of them, for both sides."""
        link = await self._unlocked()
        await self.reported(link, lambda: link.snore is not None, app.REPORT_WAIT)
        if link.snore is None and self.lift is app.Lift.SPLIT:
            # The other side's settings would be lost.
            raise invalid("sleepyq_not_reported")
        both = list(link.snore or (app.DEFAULT_SNORE, app.DEFAULT_SNORE))
        index = app.SIDES.index(side)
        height, level, seconds = both[index]
        both[index] = (
            height if strength is None else app.snore_strengths(self._ble_name)[strength],
            level if sensitivity is None else sensitivity,
            seconds if duration is None else app.DURATIONS[duration],
        )
        # The app shows Low and 5 minutes for zeros but sends the zeros. Send what is shown.
        both = [
            (height or app.DEFAULT_SNORE[0], level, seconds or app.DEFAULT_SNORE[2])
            for height, level, seconds in both
        ]
        if self.lift is not app.Lift.SPLIT:
            both = [both[index]] * 2
        await self.send(
            link, wire.snore(both[0], both[1]), guard=self._refuse_in_child_mode
        )
        self.show_snore(link, both[0], both[1])

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if not self._snore_sides:
            return None
        return AlarmCapability(
            weekdays=True,
            slots=app.ALARM_SLOTS,
            mattress_sides=app.SIDES if self.lift is app.Lift.SPLIT else (),
            allows_slot_overwrite=True,
        )

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if self.lift is app.Lift.SPLIT and alarm.mattress_side not in app.SIDES:
            raise invalid("sleepyq_alarm_side")
        if alarm.enabled and not alarm.weekdays:
            raise invalid("sleepyq_alarm_weekdays")

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        """Rewrite the complete table. The bed only reports how many alarms it has."""
        self.validate_alarm(alarm)
        link = await self._unlocked()
        await self.reported(link, lambda: link.alarms is not None, app.REPORT_WAIT)
        ours = tuple(len(rows) for rows in self._alarms.values())
        if link.alarms != ours and not alarm.confirm_slot_overwrite:
            raise invalid("sleepyq_alarm_table")
        table = {side: dict(rows) for side, rows in self._alarms.items()}
        rows = table[alarm.mattress_side or "left"]
        rows.pop(alarm.slot, None)
        if alarm.enabled:
            days = sum(1 << day for day in set(alarm.weekdays))
            rows[alarm.slot] = (
                alarm.hour, alarm.minute, days, app.STRENGTHS[self._wake_strength],
            )  # fmt: skip
        left, right = ([rows[slot] for slot in sorted(rows)] for rows in table.values())
        await self.send(
            link, wire.wake(left, right), private=True, guard=self._refuse_in_child_mode
        )
        self._alarms = table
        link.alarms = (len(left), len(right))
        self.forward_controller_state_updates(
            *(state.ALARMS[side](len(rows)) for side, rows in table.items())
        )
        self._coordinator.save_app_state(self)

    # --- Entities -------------------------------------------------------------------

    def _buttons(self) -> Iterator[ControllerButtonSpec | None]:
        def preset(name: str, side: str | None = None) -> MotorCommandCallable:
            return lambda ctrl: _live(ctrl).recall(name, side)

        if self.axes:
            for name, (_, _, label) in app.PRESETS.items():
                if name not in ("flat", "zero_g", "reading"):
                    yield catalog_button(
                        f"sleepyq_{name}", label, preset(name), kind=Kind.PRESET
                    )
        if self.lift is app.Lift.SPLIT:
            for side in app.SIDES:
                for name, (_, _, label) in app.PRESETS.items():
                    yield catalog_button(
                        f"sleepyq_{side}_{name}",
                        f"{label} {side}",
                        preset(name, side),
                        kind=Kind.PRESET,
                    )
        if self.plain:
            return
        for side in app.SIDES:

            async def save(ctrl: BedController, side: str = side) -> None:
                await _live(ctrl).save_firmness(side)

            yield save_button(
                f"sleepyq_{side}_firmness_save",
                f"Save {side} firmness",
                save,
                requires_confirmation=True,
                enforce_confirmation=True,
                confirmed_press_fn=save,
                cancel_movement=False,
            )
            yield catalog_button(
                f"sleepyq_{side}_firmness_recall",
                f"Recall {side} firmness",
                lambda ctrl, side=side: _live(ctrl).recall_firmness(side),
                kind=Kind.PRESET,
                cancel_movement=False,
            )
            yield ControllerButtonSpec(
                f"sleepyq_{side}_automatic_reset",
                f"Reset {side} automatic firmness",
                lambda ctrl, side=side: _live(ctrl).reset_automatic(side),
                translation_key=f"sleepyq_{side}_automatic_reset",
                cancel_movement=False,
                config=True,
            )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return unique_buttons(self._buttons())

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        if self.plain:
            return ()
        firmness = [
            ControllerNumberSpec(
                key,
                key,
                key,
                app.ZONE_LEVELS[0],
                app.ZONE_LEVELS[-1],
                app.ZONE_LEVELS.step,
                lambda ctrl, value, side=side, zone=zone: _live(ctrl).set_firmness(
                    side, zone, int(value)
                ),
                card=CARD_FIRMNESS,
            )
            for (side, zone), key in state.FIRMNESS.items()
            if zone in self.zones
        ]
        snore = [
            ControllerNumberSpec(
                state.SENSITIVITY[side],
                state.unsided(state.SENSITIVITY[side], len(self._snore_sides) > 1),
                state.SENSITIVITY[side],
                0,
                app.SENSITIVITY_MAX,
                1,
                lambda ctrl, value, side=side: _live(ctrl).set_snore(side, sensitivity=int(value)),
            )
            for side in self._snore_sides
        ]
        return (*firmness, *snore)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        specs: list[ControllerSelectSpec] = []
        split = len(self._snore_sides) > 1
        for side in self._snore_sides:
            strength, duration = state.STRENGTH[side], state.DURATION[side]
            specs.append(
                ControllerSelectSpec(
                    strength,
                    state.unsided(strength, split),
                    strength,
                    tuple(app.STRENGTHS),
                    lambda ctrl, value, side=side: _live(ctrl).set_snore(side, strength=value),
                )
            )
            specs.append(
                ControllerSelectSpec(
                    duration,
                    state.unsided(duration, split),
                    duration,
                    tuple(app.DURATIONS),
                    lambda ctrl, value, side=side: _live(ctrl).set_snore(side, duration=value),
                )
            )
        if self._snore_sides:

            async def choose(ctrl: BedController, value: str) -> None:
                _live(ctrl).choose_wake_strength(value)

            specs.append(
                ControllerSelectSpec(
                    state.WAKE_STRENGTH,
                    state.WAKE_STRENGTH,
                    state.WAKE_STRENGTH,
                    tuple(app.STRENGTHS),
                    choose,
                    local_select_fn=self.choose_wake_strength,
                )
            )
        return tuple(specs)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        specs = [
            ControllerSwitchSpec(
                state.CHILD,
                state.CHILD,
                lambda ctrl, on: _live(ctrl).set_child(on),
                state.CHILD,
                icon="mdi:human-child",
            ),
            ControllerSwitchSpec(
                state.PRIVACY,
                state.PRIVACY,
                lambda ctrl, on: _live(ctrl).set_privacy(on),
                state.PRIVACY,
                icon="mdi:eye-off",
            ),
        ]
        if not self.plain:
            specs.append(
                ControllerSwitchSpec(
                    state.EXPERIENCE,
                    state.EXPERIENCE,
                    lambda ctrl, on: _live(ctrl).set_experience(on),
                    state.EXPERIENCE,
                    icon="mdi:gauge-full",
                )
            )
        return tuple(specs)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return tuple(
            state.sensors(
                plain=self.plain,
                split=self.lift is app.Lift.SPLIT,
                lift=bool(self.axes),
                zones=self.zones,
            )
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return tuple(state.flags(plain=self.plain, lift=bool(self.axes)))


async def build_controller(ctx: BuildContext) -> SleepyQController:
    # The name from setup first: it selects the entities, also while disconnected.
    name = ctx.data.get(CONF_BLE_DEVICE_NAME) or ctx.live_device_name
    number = ctx.data.get(app.CONF_ACCOUNT)
    found = find_route(ctx.client, name) if ctx.client is not None else None
    plain = found[0] if found is not None else name is not None and not app.encrypted(name)
    return SleepyQController(
        ctx.coordinator,
        app.Lift(ctx.data.get(CONF_PRODUCT_TYPE, app.Lift.NONE)),
        name,
        wire.account(number) if number else None,
        plain=plain,
    )
