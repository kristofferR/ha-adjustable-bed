"""What every product shares: state, reads, clock, alarms and capabilities."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace
from itertools import batched
from math import inf
from typing import TYPE_CHECKING, Any, Final

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.util import dt as dt_util

from ...alarm import ALARM_WRITE_ADMISSION, AlarmCapability, AlarmRequest
from ...card import CARD_UTILITY
from ...codec import zleep as codec
from ...codec.zleep import Property
from ...controller_state import AnyStateKey, StateKey, StateUpdate
from ...errors import BedNotConnectedError, failed, invalid
from ...profiles import zleep as app
from ...profiles.zleep import Family, Feature
from ..base import require_controller
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    sleep_flag_binary_sensor_spec,
    sleep_night_sensor_spec,
    sleep_rate_sensor_spec,
    sleep_rate_value,
    sleep_share_sensor_spec,
)
from ..lifecycle import CapabilitySnapshotPolicy
from . import state
from .link import Link, ZleepLink
from .nights import NightReader

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext
    from ..lifecycle import ControllerSession

_DAYS: Final = ("sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday")


class ZleepController(ZleepLink):
    """Interpret one product's reports and run the actions every product has."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        source: app.App,
        profile: app.Profile,
        stored: Mapping[str, Any] | None,
    ) -> None:
        super().__init__(coordinator, source, profile)
        known = stored is not None and stored.get("model") == profile.key
        # Whether an earlier connection already learned what this bed has.
        self._known = known
        self.features = {
            Feature(name)
            for name in (stored or {}).get("features", ())
            if known and name in Feature
        }
        self._readers: dict[Property, tuple[app.Field, Callable[[Any], None]]] = {}
        # Live readings end with the link; settings keep their last known value.
        self._live_keys: list[AnyStateKey] = []
        # Read messages still to send on this link.
        self._pending: deque[tuple[Property, ...]] = deque()
        self._clock_tries = 0
        self._clock_due = 0.0
        self._session: ControllerSession | None = None
        self._info: dict[str, object] = {}
        self._on(app.FAULT, lambda value: self._info.__setitem__("fault", value))
        for name, target in app.INFO.items():
            self._on(app.Field(target, str), lambda value, n=name: self._show_info(n, value))
        for key, target in profile.alarms.items():
            self._on(app.Field(target, str), lambda value, k=key: self._show_alarm(k, value))
        for side, sleep in profile.sleep.items():
            for field in (
                sleep.present, sleep.in_bed, sleep.heart, sleep.breath,
                sleep.movements, sleep.snores, sleep.monitor,
            ):
                self._on(field, lambda _value, s=side: self._show_sleep(s))
            self._live_keys += [
                state.PRESENT[side], state.HEART[side], state.BREATH[side], state.IN_BED[side],
                state.MOVEMENTS[side], state.SNORES[side],
            ]
        if (field := profile.large_adjustments) is not None:
            self._on(field, self._show_large_adjustments)
        self._nights = NightReader(self) if profile.reports is not None else None

    # --- Reports -----------------------------------------------------------

    def _on(self, field: app.Field, reader: Callable[[Any], None]) -> None:
        """Consume a property's converted reports with ``reader``."""
        self._readers[field.target] = (field, reader)

    def _show[T](self, field: app.Field, key: StateKey[T], *, live: bool = False) -> None:
        """Publish a property's converted reports under ``key``."""
        self._on(field, lambda value: self.forward_controller_state_updates(key(value)))
        if live:
            self._live_keys.append(key)

    def _report(self, link: Link, target: Property, value: object) -> None:
        if self._nights is not None and target == self.profile.reports:
            # A stored night is health data, so it is not kept with the link's values.
            self._nights.receive(value)
            return
        if (known := self._readers.get(target)) is None:
            return
        field, reader = known
        if value == "" and field.empty is not None:
            value = field.empty
        if (converted := codec.convert(value, field.kind, field.low, field.high)) is not None:
            link.values[target] = converted
            reader(converted)

    def _last(self, field: app.Field) -> Any:
        """The property's last report on this link, or None."""
        return None if self._link is None else self._link.values.get(field.target)

    async def _current(self, field: app.Field) -> Any:
        """The property's last report on this link, asked for when there is none."""
        if field.target not in (link := self._live()).values:
            await self._ask(link, (field.target,))
        return link.values.get(field.target)

    def _fits(self, feature: Feature, fitted: bool) -> None:
        """Remember whether the device has a feature the app shows only then."""
        if fitted is (feature in self.features):
            return
        (self.features.add if fitted else self.features.discard)(feature)
        # A report after the first read changes which entities the device has.
        if (session := self._session) is not None and session.is_current():
            session.persist_capability_snapshot(reconcile=True)

    @property
    def _feature_names(self) -> list[str]:
        return sorted(feature.value for feature in self.features)

    def _show_info(self, name: str, value: str) -> None:
        self._info[name] = value

    def _show_large_adjustments(self, value: bool) -> None:
        self._fits(Feature.LARGE_ADJUSTMENTS, True)
        self.forward_controller_state_updates(state.LARGE_ADJUSTMENTS(value))

    def _show_sleep(self, side: state.Sleeper) -> None:
        """Publish a sleeper's readings, which count only while the monitor reports 1."""
        sleep = self.profile.sleep[side]
        monitored = self._last(sleep.monitor) == 1
        present = self._last(sleep.present) if monitored else None

        def reading(field: app.Field) -> Any:
            return self._last(field) if monitored else None

        self.forward_controller_state_updates(
            state.PRESENT[side](present),
            # Zero is the app's "still measuring".
            state.HEART[side]((present and sleep_rate_value(reading(sleep.heart))) or None),
            state.BREATH[side]((present and sleep_rate_value(reading(sleep.breath))) or None),
            state.IN_BED[side](reading(sleep.in_bed)),
            state.MOVEMENTS[side](reading(sleep.movements)),
            state.SNORES[side](reading(sleep.snores)),
        )

    def _forget(self) -> None:
        self._pending.clear()
        self._clock_tries = 0
        if self._live_keys and getattr(self._coordinator, "controller", self) in (self, None):
            self.forward_controller_state_updates(
                *(StateUpdate(key, None) for key in self._live_keys)
            )

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "model": self.profile.label,
            "characteristic": self.control_characteristic_uuid,
            "features": self._feature_names,
            **self._info,
        }

    # --- Capabilities --------------------------------------------------------

    @property
    def capability_snapshot_policy(self) -> CapabilitySnapshotPolicy:
        return CapabilitySnapshotPolicy(
            deferred_reload=True, reconcile_on_persistent_link=True, after_operations=True
        )

    def capability_snapshot(self) -> dict[str, Any] | None:
        if not self._known:
            return None
        return {"model": self.profile.key, "features": self._feature_names}

    async def async_after_connect(self, session: ControllerSession) -> None:
        link = self._live()
        if self._nights is not None:
            self._nights.show()
        if self.app.stale_s is not None:
            self._queue(link, self.profile.sleep_state)
        self._queue(link, self.profile.startup)
        if self.app.tunes:
            self._queue(link, (field.target for field in self.profile.tuning.values()))
        if not self._known:
            # Entities need this once. A device can leave a property out, so one
            # unanswered read settles it too; a later report still adds to it.
            await self._ask(link, self._gates)
            self._known = True
        if session.is_current():
            self._session = session
            session.persist_capability_snapshot()

    @property
    def _gates(self) -> tuple[Property, ...]:
        """What decides which controls the app offers."""
        return self.profile.gates

    # --- Reads and the clock ---------------------------------------------------

    @property
    def diagnostic_poll_interval(self) -> float:
        return self.app.poll_s

    async def async_refresh_diagnostics(self) -> None:
        """Set the clock and read the settings once, then keep live readings current.

        A command goes first: the next run continues where this one stopped.
        """
        end = asyncio.get_running_loop().time() + self.app.poll_s
        await self.async_refresh_auth()
        link = self._live()
        in_passes = self.app.clock_passes is not None
        if (
            in_passes or self.profile.clock.time not in link.seen
        ) and not await self._tell_time(link):
            return
        if not self._pending:
            self._queue_refresh(link)
        while self._pending:
            # Reading a whole page can outlast the wait for the second pass.
            if (
                in_passes
                and asyncio.get_running_loop().time() >= self._clock_due
                and not await self._tell_time(link)
            ):
                return
            before = link.answers
            if not await self._send_behind(link, codec.query(self._pending[0])):
                return
            self._pending.popleft()
            if (
                self.app.one_at_a_time
                and not await self._answered(link, before)
                and link.read_size == 1
            ):
                # The app gives up on a secondary module's page at its first silence.
                self._pending.clear()
        if self._nights is not None:
            await self._nights.read(link, end)

    async def read_nights(self) -> None:
        """Look for a new sleep report now."""
        if self._nights is not None and not await self._nights.read(self._live()):
            raise failed("zleep_no_answer")

    async def exchange(self, link: Link, frame: bytes, done: Callable[[], bool]) -> bool:
        """Send a report request, then wait for ``done``; False without an answer."""
        await self._write(
            link, frame, self._cancel_event, track=False, gap=app.REPORT_GAP_S, yields=True
        )
        try:
            async with asyncio.timeout(app.REPLY_TIMEOUT_S):
                while not done():
                    # Look up now and then for a command that waits.
                    await self._until(link, done, 0.25)
        except TimeoutError:
            return False
        return True

    async def _tell_time(self, link: Link) -> bool:
        """Set the clock while tries are left; False when a command goes first."""
        if self._clock_tries >= self.app.clock_tries:
            return True
        due = asyncio.get_running_loop().time() + self.app.poll_s
        for frame in self._clock_frames():
            if not await self._send_behind(link, frame, self._clock_gap):
                return False
        if not self.app.clock_passes and not await self._send_behind(
            link, codec.query((self.profile.clock.time,))
        ):
            return False
        self._clock_tries += 1
        self._clock_due = due
        return True

    async def _send_behind(self, link: Link, frame: bytes, gap: float | None = None) -> bool:
        """Send a background message unless a command waits; return whether it was sent."""
        sent = False

        def written() -> None:
            nonlocal sent
            sent = True

        await self._write(
            link, frame, self._cancel_event, track=False, gap=gap, yields=True, on_write=written
        )
        return sent

    def _queue(self, link: Link, targets: Iterable[Property]) -> None:
        """Queue one page's reads, as many per message as this module takes."""
        self._pending.extend(batched(targets, link.read_size, strict=False))

    def _queue_refresh(self, link: Link) -> None:
        """Queue what the app reads again while its live page is open."""
        if (stale := self.app.stale_s) is None:
            self._queue(link, self.profile.refresh)
            return
        oldest = asyncio.get_running_loop().time() - stale
        self._queue(
            link, (level for level in self.profile.levels if link.heard.get(level, -inf) < oldest)
        )
        self._queue(
            link, (field.target for field in self.profile.monitors if self._last(field) != 1)
        )

    @property
    def _clock_gap(self) -> float:
        return app.WRITE_GAP_S if self.app.clock_passes else app.CLOCK_GAP_S

    def _clock_frames(self) -> tuple[bytes, ...]:
        """The offset, in tenths of whole hours, and the time; both twice in one pass."""
        clock = self.profile.clock
        now = dt_util.now()
        offset = now.utcoffset()
        hours = int(offset.total_seconds() / 3600) if offset is not None else 0
        frames = (
            codec.control(clock.offset, hours * 10),
            codec.control(clock.time, int(now.timestamp())),
        )
        return frames * 2 if self.app.clock_passes else frames

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        link = self._live()
        for _ in range(app.CLOCK_ATTEMPTS):
            for frame in self._clock_frames():
                await self._write(link, frame, self._cancel_event, gap=self._clock_gap)
            # An app that sends the time in passes never reads it back.
            if self.app.clock_passes or await self._ask(link, (self.profile.clock.time,)):
                return
        raise failed("zleep_no_answer")

    # --- Alarms ----------------------------------------------------------------

    @property
    def wake_actions(self) -> Mapping[str, int]:
        """The wake actions an alarm can store by name. A pillow stores no choice."""
        if self.profile.family is Family.MATTRESS:
            return {name: index for index, name in enumerate(app.YOGA_MODES)}
        return {}

    @property
    def alarm_capability(self) -> AlarmCapability:
        actions = self.wake_actions
        return AlarmCapability(
            weekdays=True, slots=app.ALARM_SLOTS, requires_slot=True,
            mattress_sides=self.profile.sides, wake_actions=tuple(actions),
            requires_wake_action=self.profile.family is Family.BED,
            confirm_actions=frozenset(name for name in actions if name.startswith("memory_")),
            live_check=True,
        )

    def _alarm_key(self, alarm: AlarmRequest) -> tuple[state.Sleeper, int]:
        sides = self.profile.sides or (None,)
        if alarm.mattress_side is None and len(sides) > 1:
            raise invalid("zleep_alarm_side")
        side = next((s for s in sides if alarm.mattress_side in (s, None)), None)
        return side, alarm.slot

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        self._alarm_key(alarm)

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        if not alarm.enabled:
            await self._stored_alarm(alarm, ask=True)

    async def _stored_alarm(self, alarm: AlarmRequest, *, ask: bool = False) -> codec.Alarm:
        """The alarm the device holds, whose time and days turning it off keeps."""
        link = self._live()
        target = self.profile.alarms[self._alarm_key(alarm)]
        if (ask or target not in link.values) and not await self._ask(link, (target,)):
            raise failed("zleep_no_answer")
        if (stored := codec.Alarm.parse(link.values.get(target, ""))) is None:
            raise invalid("zleep_alarm_empty", slot=alarm.slot)
        return stored

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        key = self._alarm_key(alarm)
        if alarm.enabled:
            # A one-time alarm sets only the day it rings on.
            days = alarm.weekdays or (alarm.occurrence().weekday(),)
            record = codec.Alarm(
                True, bool(alarm.weekdays), sum(1 << (day + 1) % 7 for day in set(days)),
                alarm.hour, alarm.minute,
                await self._wake_code(key, alarm.wake_action),
            )
        else:
            record = replace(await self._stored_alarm(alarm), enabled=False)
        link = self._live()
        target = self.profile.alarms[key]
        text = record.encode()
        with self.sent_state(*self._alarm_updates(key, record)):
            await self._write(
                link, codec.control(target, text), self._coordinator.cancel_command,
                on_submit=ALARM_WRITE_ADMISSION.get(),
                on_write=lambda: link.values.__setitem__(target, text),
            )

    async def _wake_code(self, key: tuple[state.Sleeper, int], action: str) -> int:
        """The wake action as the alarm stores it."""
        if self.profile.family is not Family.PILLOW:
            return self.wake_actions.get(action, 0)
        # Every pillow alarm relaxes the neck, but two apps number that differently.
        # One the pillow already holds keeps its number.
        default, *others = self.app.pillow_wakes
        if others:
            stored = await self._current(app.Field(self.profile.alarms[key], str))
            known = codec.Alarm.parse(stored) if stored else None
            if known is not None and known.action in others:
                return known.action
        return default

    def _show_alarm(self, key: tuple[state.Sleeper, int], text: str) -> None:
        self.forward_controller_state_updates(
            *self._alarm_updates(key, codec.Alarm.parse(text))
        )

    def _alarm_updates(
        self, key: tuple[state.Sleeper, int], alarm: codec.Alarm | None
    ) -> tuple[StateUpdate, ...]:
        if alarm is None:
            return (
                state.ALARM[key](None), state.ALARM_ENABLED[key](None),
                state.ALARM_DAYS[key](None), state.ALARM_ACTION[key](None),
            )
        actions = self.wake_actions
        return (
            state.ALARM[key](f"{alarm.hour:02}:{alarm.minute:02}"),
            state.ALARM_ENABLED[key](alarm.enabled),
            state.ALARM_DAYS[key](
                tuple(day for bit, day in enumerate(_DAYS) if alarm.days & 1 << bit)
            ),
            state.ALARM_ACTION[key](
                next((name for name, value in actions.items() if value == alarm.action), None)
            ),
        )

    # --- Entities --------------------------------------------------------------

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        specs = []
        for side in self.profile.sleep:
            specs += [
                sleep_rate_sensor_spec("heart_rate", state.HEART[side], state.HEART[side], side),
                sleep_rate_sensor_spec(
                    "breathing_rate", state.BREATH[side], state.BREATH[side], side
                ),
                *_sleep_counts(side),
            ]
        for key in self.profile.alarms:
            name = state.ALARM[key]
            attributes: tuple[AnyStateKey, ...] = (state.ALARM_ENABLED[key], state.ALARM_DAYS[key])
            if self.wake_actions:
                attributes += (state.ALARM_ACTION[key],)
            specs.append(
                ControllerStateSensorSpec(name, name, name, "mdi:alarm", attribute_keys=attributes)
            )
        if self._nights is not None:
            specs += [_night_spec(side, figure) for side in self.profile.sleep for figure in state.NIGHT]
        return tuple(specs)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        if self._nights is None:
            return ()
        key = "zleep_read_sleep_report"
        return (
            ControllerButtonSpec(
                key, "Read sleep report",
                lambda c: require_controller(c, ZleepController).read_nights(),
                "mdi:refresh", translation_key=key,
                diagnostic=True, inspection=True, cancel_movement=False,
            ),
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return tuple(
            sleep_flag_binary_sensor_spec(
                "bed_presence", state.PRESENT[side], state.PRESENT[side], side
            )
            for side in self.profile.sleep
        )

    # --- Motors ----------------------------------------------------------------
    # Only the motor bed has any; it overrides these.

    @property
    def supports_motor_control(self) -> bool:
        return False

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def supports_stop_all(self) -> bool:
        return False

    async def _no_motor(self) -> None:
        raise self.not_supported("Motor movement")

    move_head_up = move_head_down = move_head_stop = _no_motor
    move_back_up = move_back_down = move_back_stop = _no_motor
    move_legs_up = move_legs_down = move_legs_stop = _no_motor
    move_feet_up = move_feet_down = move_feet_stop = _no_motor
    stop_all = _no_motor

    async def preset_flat(self) -> None:
        raise self.not_supported("Flat")

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("Memory position")

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported("Save memory")


def _night_spec(side: state.Sleeper, figure: state.Figure) -> ControllerStateSensorSpec:
    key = state.night_key(side, figure)
    beside = tuple(state.night_key(side, figure, name) for name in figure.beside)
    if figure.kind != "score":
        return sleep_night_sensor_spec(
            figure.kind, key, key, side, attribute_keys=beside, enabled=figure.enabled
        )
    return replace(
        sleep_share_sensor_spec("sleep_score", key, key, side, attribute_keys=beside),
        # Points, not a share.
        native_unit_of_measurement=None,
    )


def _sleep_counts(side: state.Sleeper) -> tuple[ControllerStateSensorSpec, ...]:
    return (
        ControllerStateSensorSpec(
            state.IN_BED[side], state.IN_BED[side], state.IN_BED[side], "mdi:bed-clock", "s",
            entity_registry_enabled_default=True, card=CARD_UTILITY, entity_category=None,
            device_class=SensorDeviceClass.DURATION,
        ),
        *(
            ControllerStateSensorSpec(
                key, key, key, icon,
                entity_registry_enabled_default=True, card=CARD_UTILITY, entity_category=None,
            )
            for key, icon in (
                (state.MOVEMENTS[side], "mdi:motion-sensor"),
                (state.SNORES[side], "mdi:sleep"),
            )
        ),
    )


async def build_controller(ctx: BuildContext) -> ZleepController:
    """Build the selected product's controller."""
    source = app.APPS[ctx.bed_type]
    if (profile := app.PROFILES.get(ctx.variant or "")) is None:
        raise BedNotConnectedError("zleep_choose_model", app=source.name)
    stored = ctx.stored_capabilities(ctx.bed_type)
    if profile.family is Family.BED:
        await ctx.preload("zleep.bed")
        from .bed import ZleepBedController

        return ZleepBedController(ctx.coordinator, source, profile, stored)
    await ctx.preload("zleep.comfort")
    from .comfort import ZleepMattressController, ZleepPillowController

    if profile.family is Family.MATTRESS:
        return ZleepMattressController(ctx.coordinator, source, profile, stored)
    return ZleepPillowController(ctx.coordinator, source, profile, stored)
