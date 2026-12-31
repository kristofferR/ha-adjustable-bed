"""Connection-bound controller for YZM iPhone apps and LDFY receivers."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from bleak.exc import BleakError

from ...alarm import WEEKDAYS, AlarmCapability, AlarmRequest
from ...codec import ldfy
from ...codec import yzm_p1 as wire
from ...command_scheduler import note_frame_skipped
from ...const import CONF_BLE_DEVICE_NAME, VARIANT_AUTO
from ...controller_state import StateUpdate
from ...errors import BedNotConnectedError, failed, invalid
from ...profiles import yzm_p1 as app
from ..base import BedController, ControllerSession
from ..cancellation import cancellable, settled
from . import targets
from .entities import (
    AIR_FILL,
    ALARM,
    ANTI_SNORE,
    CHILD,
    FIRMNESS,
    FIRMNESS_CURRENT,
    HEAT,
    LIFT,
    MODE,
    PREGNANCY,
    SLEEP,
    SNORE_LEVEL,
    TRACTION,
    WAKE_LEVEL,
    buttons,
    numbers,
    selects,
    state_flags,
    state_sensors,
    switches,
)
from .transport import select_roles

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ...execution import ExecutionCapabilities
    from ..builder import BuildContext
    from ..entity_specs import (
        ControllerButtonSpec,
        ControllerNumberSpec,
        ControllerSelectSpec,
        ControllerStateBinarySensorSpec,
        ControllerStateSensorSpec,
        ControllerSwitchSpec,
    )

AXES = ("head", "foot", "right_head", "right_foot")
ALARM_CAPABILITY = AlarmCapability(weekdays=True, time_to_turn_off=True)
LDFY_ALARM = AlarmCapability(
    weekdays=True, time_to_turn_off=True, wake_actions=tuple(app.WAKE_LEVELS),
    requires_wake_action=True, writes_disabled_schedule=True,
)
FIRMNESS_REARM_DELAY = 1.0
STATUS_TIMEOUT = 2
MODE_CONFIRM_TIMEOUT = 2
TARGET_CONFIRM_TIMEOUT = 5


def _replace(levels: wire.Levels, updates: dict[int, int]) -> wire.Levels:
    left_head, left_foot, right_head, right_foot = (
        updates.get(index, value) for index, value in enumerate(levels)
    )
    return left_head, left_foot, right_head, right_foot


@dataclass(frozen=True, slots=True)
class PendingTarget:
    level: int
    expires_at: float
    # A reversal to the already reported level needs more than a matching echo.
    ambiguous_echo: bool = False


def _reconcile(pending: dict[int, PendingTarget], report: tuple[int, ...], *, offset: int = 0) -> None:
    now = asyncio.get_running_loop().time()
    for index, level in enumerate(report, offset):
        target = pending.get(index)
        if target is not None and (
            now >= target.expires_at or level == target.level and not target.ambiguous_echo
        ):
            pending.pop(index)


def _preserve(reported: wire.Levels, pending: dict[int, PendingTarget]) -> wire.Levels:
    now = asyncio.get_running_loop().time()
    if any(now >= target.expires_at for target in pending.values()):
        # Require a new report for the unresolved axes before composing a full frame.
        raise invalid("yzm_p1_status_needed")
    return _replace(reported, {index: target.level for index, target in pending.items()})


def _forget_replaced(pending: dict[int, PendingTarget], sent: wire.Levels) -> None:
    """After a lost reply, trust fresh feedback for changed axes, not the superseded target."""
    for index, level in enumerate(sent):
        target = pending.get(index)
        if target is not None and target.level != level:
            del pending[index]


def _remember(
    pending: dict[int, PendingTarget], previous: wire.Levels, sent: wire.Levels,
    before_write: wire.Levels, reported: wire.Levels,
) -> None:
    """Preserve successful edits, including a reversal to the old reported level."""
    expires_at = asyncio.get_running_loop().time() + TARGET_CONFIRM_TIMEOUT
    for index, (old, new, before, actual) in enumerate(zip(
        previous, sent, before_write, reported, strict=True
    )):
        if new == old:
            continue
        if new == actual and new != before:
            pending.pop(index, None)
        else:
            pending[index] = PendingTarget(new, expires_at, ambiguous_echo=new == before)


@dataclass(slots=True)
class ModeWrite:
    reported: int | None = None


@dataclass(slots=True)
class Link:
    client: BleakClient
    generation: int
    write: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic
    lift: wire.Lift | None = None
    general: wire.General | None = None
    waist: wire.Waist | None = None
    general_revision: int = 0
    lift_pending: dict[int, PendingTarget] = field(default_factory=dict)
    firmness_pending: dict[int, PendingTarget] = field(default_factory=dict)
    mode: int | None = None
    mode_write: ModeWrite | None = None
    awaiting_mode: tuple[int, float] | None = None
    acknowledged_unlock: int | None = None
    notified: set[type] = field(default_factory=set)
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    index: int = 1
    index_uncertain: bool = False
    screen: targets.Screen = targets.Screen()
    screen_written: bool = False
    screen_uncertain: bool = False
    firmness_screen: wire.Levels | None = None
    firmness_rearm_at: float | None = None

    def advance(self) -> None:
        self.index = ldfy.advance(self.index)

    def invalidate_lift(self) -> None:
        self.lift = None
        self.screen_written = False
        self.screen_uncertain = True

    def invalidate_firmness(self) -> None:
        self.general = self.waist = None
        self.firmness_screen = None
        self.firmness_rearm_at = None


async def build_controller(ctx: BuildContext) -> BedController:
    profile = app.APPS[ctx.bed_type]
    if ctx.client is not None:
        receiver = app.receiver(
            ctx.coordinator.hass,
            ctx.bed_type,
            ctx.coordinator.address,
            device_name=ctx.live_device_name,
            manufacturer_data=ctx.manufacturer_data,
        )
        if receiver is None:
            raise BedNotConnectedError("yzm_p1_receiver")
    else:
        stored = ctx.data.get(CONF_BLE_DEVICE_NAME)
        names = (
            stored if isinstance(stored, str) else None,
            ctx.advertisement_local_name,
            ctx.advertisement_name,
        )
        receiver = profile.receiver(*names) or app.Receiver()
    layout = (
        profile.default_layout if ctx.variant in (None, VARIANT_AUTO) else app.Layout(ctx.variant)
    )
    if profile.ldfy and layout is app.Layout.SPLIT:
        raise invalid("yzm_p1_option")
    limits = []
    for key, default in zip((app.HEAD_LIMIT, app.FOOT_LIMIT), wire.DEFAULT_LIMITS, strict=True):
        value = ctx.data.get(key)
        limits.append(int(str(value)) if str(value) in app.LIMIT_CHOICES else default)
    return YzmP1Controller(
        ctx.coordinator, profile, layout, receiver, (limits[0], limits[1])
    )


class YzmP1Controller(BedController):
    def __init__(
        self, coordinator: AdjustableBedCoordinator, profile: app.App, layout: app.Layout,
        receiver: app.Receiver, limits: tuple[int, int],
    ) -> None:
        super().__init__(coordinator)
        self.profile = profile
        self.layout = layout
        self.version = receiver.version
        self.endpoint = receiver.endpoint
        self.limits = limits
        self._link: Link | None = None
        self._memories: dict[str, tuple[int, int]] = {}
        self._slots: dict[str, wire.Levels] = {}

    @property
    def _lift_inhibited(self) -> bool:
        """Keep a locally submitted mode-4 restriction on the coordinator across reconnects."""
        return self._coordinator.yzm_p1_lift_inhibited

    @_lift_inhibited.setter
    def _lift_inhibited(self, value: bool) -> None:
        self._coordinator.yzm_p1_lift_inhibited = value

    @property
    def control_characteristic_uuid(self) -> str:
        return self.endpoint.write

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def diagnostic_read_exclusions(self) -> frozenset[str]:
        return frozenset({self.endpoint.notify, self.endpoint.write})

    @property
    def supports_single_address_pairing(self) -> bool:
        # The controls already address all axes of one physical receiver.
        return False

    @property
    def supports_motor_control(self) -> bool:
        return False

    @property
    def supports_stop_all(self) -> bool:
        return self.profile.ldfy

    @property
    def supports_preset_flat(self) -> bool:
        return self.profile.cisleep or self.layout is app.Layout.MIRRORED

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if self.profile.yunzhimian or self.endpoint != app.P1:
            return None
        if self.profile.ldfy:
            return LDFY_ALARM
        return ALARM_CAPABILITY

    @property
    def execution(self) -> ExecutionCapabilities:
        return self.profile.execution

    @property
    def held_control_options(self) -> tuple[str, ...]:
        if not self.profile.mindcloud:
            return ()
        return tuple(f"{AXES[index]}_{direction}" for index in self.lift_indices for direction in ("up", "down"))

    @property
    def lift_indices(self) -> tuple[int, ...]:
        match self.layout:
            case app.Layout.MIRRORED:
                return (0, 1)
            case app.Layout.SHARED_FOOT:
                return (0, 1, 2)
            case app.Layout.SPLIT:
                return (0, 1, 2) if self.profile.mindcloud else (0, 1, 2, 3)

    def _current(self, link: Link) -> bool:
        return (
            link is self._link and link.client is self.client and link.client.is_connected
            and link.generation == self._coordinator.connection_generation
        )

    def _check(self, link: Link) -> None:
        if not self._current(link):
            note_frame_skipped()
            raise BedNotConnectedError

    def _ready(self) -> Link:
        if (link := self._link) is None:
            note_frame_skipped()
            raise BedNotConnectedError
        self._check(link)
        return link

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()
        link = self._ready()
        service = next((s for s in link.client.services if link.write in s.characteristics), None)
        if service is not None:
            for char in service.characteristics:
                if "read" in char.properties:
                    with suppress(BleakError, TimeoutError):
                        async with asyncio.timeout(STATUS_TIMEOUT):
                            self._receive(link, bytes(await link.client.read_gatt_char(char)), initial_read=True)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        async with self.ble_lock:
            if self._link is not None and self._current(self._link):
                return
            self.on_disconnect()
            client = self.client
            if client is None or not client.is_connected:
                raise BedNotConnectedError
            write, notify = select_roles(client, self.endpoint)
            link = self._link = Link(client, self._coordinator.connection_generation, write, notify)
            try:
                await client.start_notify(notify, lambda _sender, data: self._receive(link, bytes(data)))
                self._check(link)
            except BaseException:
                self.on_disconnect()
                raise

    async def stop_notify(self) -> None:
        async with self.ble_lock:
            link = self._link
            self.on_disconnect()
            if link is not None and link.client.is_connected:
                await link.client.stop_notify(link.notify)

    def on_disconnect(self) -> None:
        link, self._link = self._link, None
        if link is not None:
            link.changed.set()
            self.forward_controller_state_updates(*(
                StateUpdate(key, None)
                for key in (
                    *LIFT, *FIRMNESS, *FIRMNESS_CURRENT, *TRACTION, HEAT, ANTI_SNORE, CHILD, MODE, PREGNANCY, ALARM, AIR_FILL,
                    SNORE_LEVEL, WAKE_LEVEL,
                    *(key for keys in SLEEP for key in (keys.heart, keys.breath, keys.snore, keys.movement)),
                    *(keys.minute_movement for keys in SLEEP if self.profile.snapshots),
                )
            ))

    def _receive(self, link: Link, data: bytes, *, initial_read: bool = False) -> None:
        if self.endpoint != app.P1 or not self._current(link):
            return
        if not initial_read:
            self.forward_raw_notification(wire.NOTIFY, data, log_payload=False)
        report = wire.parse(data, cisleep=self.profile.cisleep)
        if report is None or (initial_read and type(report) in link.notified):
            return
        if not initial_read:
            link.notified.add(type(report))
        match report:
            case wire.General() as status:
                if self.profile.snapshots:
                    status = replace(status, current=self._firmness_readback(status.current), heat=min(status.heat, 5))
                link.general = status
                link.general_revision += 1
                _reconcile(link.firmness_pending, status.settings)
                left, right = self._firmness_readback(status.settings)
                self.forward_controller_state_updates(
                    HEAT(status.heat if not self.profile.ldfy and 0 <= status.heat <= 5 else None),
                    FIRMNESS[0](left), FIRMNESS[1](right),
                    FIRMNESS_CURRENT[0](status.current[0]), FIRMNESS_CURRENT[1](status.current[1]),
                    *sleep_updates(0, status, minute=self.profile.snapshots),
                )
            case wire.Waist() as status:
                if self.profile.snapshots:
                    status = replace(status, current=self._firmness_readback(status.current))
                    self.forward_controller_state_updates(
                        SNORE_LEVEL(status.snore_level if status.snore_level in app.SNORE_LEVELS else None),
                        WAKE_LEVEL(status.wake_level if status.wake_level in app.SNORE_LEVELS else None),
                    )
                link.waist = status
                _reconcile(link.firmness_pending, status.settings, offset=2)
                left, right = self._firmness_readback(status.settings)
                self.forward_controller_state_updates(
                    FIRMNESS[2](left), FIRMNESS[3](right),
                    FIRMNESS_CURRENT[2](status.current[0]), FIRMNESS_CURRENT[3](status.current[1]),
                )
            case wire.Lift() as status:
                if not self.profile.mindcloud:
                    status = replace(status, levels=_replace(status.levels, {
                        index: min(20, level) for index, level in enumerate(status.levels) if level > 20
                    }))
                link.lift = status
                if self.profile.snapshots and not link.screen_written:
                    link.screen = targets.Screen.reported(status.levels)
                    link.screen_uncertain = False
                _reconcile(link.lift_pending, status.levels)
                if link.mode_write is not None:
                    link.mode_write.reported = status.mode
                else:
                    self._accept_mode(link, status.mode)
                self.forward_controller_state_updates(
                    *(key(level if level <= 20 else None) for key, level in zip(LIFT, status.levels, strict=True)),
                    ALARM(schedule_text(status.wake, time_only=self.profile.cisleep or self.profile.yunzhimian)),
                )
                if not self.profile.cisleep:
                    hour, minute, days = status.air_fill
                    if self.profile.yunzhimian:
                        days &= 127
                    self.forward_controller_state_updates(
                        AIR_FILL(schedule_text((hour, minute, days), time_only=self.profile.ldfy))
                    )
            case wire.RightSleep() as status:
                self.forward_controller_state_updates(*sleep_updates(1, status, minute=self.profile.snapshots))
        # Yunzhimian refreshes the edited settings on one callback after the delay.
        if link.firmness_rearm_at is not None and asyncio.get_running_loop().time() >= link.firmness_rearm_at:
            link.firmness_screen = self._firmness_getters(self._reported_firmness(link))
            link.firmness_rearm_at = None
        link.changed.set()

    def _publish_mode(self, link: Link) -> None:
        mode = 4 if self._lift_inhibited else link.mode
        known = mode in app.PLAIN_MODE_CODES or self.profile.ldfy and mode in (2, 3)
        self.forward_controller_state_updates(
            ANTI_SNORE(mode in (1, 3, 9) if known else None),
            CHILD(mode == 4 if known else None),
            MODE(next((label for label, code in app.MINDCLOUD_MODES.items() if code == mode), None)),
        )
        if self.profile.cisleep or self.profile.ldfy:
            self.forward_controller_state_updates(PREGNANCY(mode in (8, 9) if known else None))

    def _accept_mode(self, link: Link, mode: int) -> None:
        if link.awaiting_mode is not None:
            requested, deadline = link.awaiting_mode
            if mode == requested or asyncio.get_running_loop().time() >= deadline:
                link.awaiting_mode = None
        if link.acknowledged_unlock is not None and mode == link.acknowledged_unlock:
            link.acknowledged_unlock = None
            self._lift_inhibited = False
        link.mode = mode
        self._publish_mode(link)

    async def _wait_for_status(self, link: Link, ready: Callable[[], bool]) -> None:
        """Wait on the admitted link only, even if another link replaces it."""
        cancel = self._coordinator.cancel_command
        try:
            async with asyncio.timeout(STATUS_TIMEOUT):
                while True:
                    self._check(link)
                    if cancel.is_set():
                        raise asyncio.CancelledError
                    if ready():
                        return
                    link.changed.clear()
                    await cancellable(link.changed.wait(), cancel)
        except TimeoutError as err:
            raise invalid("yzm_p1_status_needed") from err

    async def _send(
        self, link: Link, frame: bytes, *, after: Callable[[], None] | None = None,
        validate: Callable[[], None] | None = None, submitted: Callable[[], None] | None = None,
        uncertain: Callable[[], None] | None = None,
        stop: bool = False,
    ) -> None:
        def check() -> None:
            self._check(link)
            if validate is not None:
                validate()

        indexed = self.endpoint == app.ECBED

        async def write(order: bytes, *, prerequisite: bool = False) -> None:
            in_flight = False

            def submit() -> None:
                nonlocal in_flight
                in_flight = True
                if not prerequisite and submitted is not None:
                    submitted()

            def acknowledge() -> None:
                nonlocal in_flight
                in_flight = False
                if indexed:
                    link.advance()
                if prerequisite and self._current(link):
                    self._clear_lift_display()
                if not prerequisite and after is not None:
                    after()

            try:
                await self._write_gatt_with_retry(
                    self.endpoint.write, ldfy.indexed(link.index, order) if indexed else order,
                    response=True, characteristic=link.write, expected_client=link.client,
                    cancel_event=asyncio.Event() if stop else None,
                    before_write=check, track_command_write=not prerequisite,
                    settle_write=True, write_timeout=5, on_write=acknowledge, on_submit=submit,
                )
            finally:
                if in_flight and self._current(link):
                    if indexed:
                        link.index_uncertain = True
                        if not stop:
                            self._clear_lift_display()
                    if uncertain is not None:
                        # Feedback received during the write may predate its submission.
                        uncertain()

        if indexed and not stop:
            if link.index_uncertain:
                raise invalid("yzm_reconnect_needed")
            await write(ldfy.INDEXED_STOP, prerequisite=True)
            try:
                await cancellable(asyncio.sleep(app.INDEXED_DELAY), self._coordinator.cancel_command)
            except asyncio.CancelledError:
                note_frame_skipped()
                raise
            self._check(link)
        await write(frame)
        if stop and link.index_uncertain:
            # Still attempt STOP with the app's last acknowledged index.
            raise failed("yzm_stop_unconfirmed")

    def _position(self, link: Link) -> wire.Lift:
        self._check(link)
        if self._lift_inhibited or link.mode == 4:
            raise invalid("yzm_p1_mindcloud_lift_mode" if self.profile.mindcloud else "yzm_p1_child_mode")
        if (
            link.lift is None or link.mode is None or link.awaiting_mode is not None
            or not self.profile.snapshots and link.mode not in app.PLAIN_MODE_CODES
        ):
            raise invalid("yzm_p1_status_needed")
        if any(level > 20 for level in link.lift.levels):
            raise invalid("yzm_p1_status_needed")
        return link.lift

    def _graphical(self, levels: wire.Levels, foot: int) -> wire.Levels:
        lh, _, rh, _ = levels
        if self.layout is app.Layout.MIRRORED:
            return lh, foot, lh, foot
        if not self.profile.cisleep or self.layout is app.Layout.SHARED_FOOT:
            return lh, foot, rh, foot
        return levels

    async def _lift_link(self) -> Link:
        link = self._ready()
        await self._wait_for_status(link, lambda: link.lift is not None)
        return link

    def _lift_targets(self, link: Link) -> wire.Levels:
        return _preserve(self._position(link).levels, link.lift_pending)

    async def _lift(self, link: Link, levels: wire.Levels, *, voice: bool = False) -> None:
        observed = self._lift_targets(link)
        mode = link.mode
        before_write = self._position(link).levels

        def validate() -> None:
            nonlocal before_write
            if self._lift_targets(link) != observed or link.mode != mode:
                raise invalid("yzm_p1_status_changed")
            before_write = self._position(link).levels

        def remember() -> None:
            if self._current(link) and link.lift is not None:
                _remember(link.lift_pending, observed, levels, before_write, link.lift.levels)

        def require_new_status() -> None:
            _forget_replaced(link.lift_pending, levels)
            link.lift = None

        await self._send(
            link, self.profile.format.lift(levels, self.limits, voice=voice),
            after=remember, validate=validate, uncertain=require_new_status,
        )

    async def _set_level(self, link: Link, index: int, value: int) -> None:
        levels = _replace(self._lift_targets(link), {index: value})
        await self._lift(link, self._graphical(levels, levels[1]))

    async def set_level(self, index: int, value: int) -> None:
        if index not in self.lift_indices or not 0 <= value <= 20:
            raise invalid("yzm_p1_option")
        if self.endpoint == app.ECBED:
            link = self._ready()
            with self.sent_state(LIFT[index](value), is_current=lambda: self._current(link)):
                await self._send(link, ldfy.position(index, value))
            return
        if self.profile.snapshots:
            link = await self._screen_link()
            edited = link.screen.slider(self.layout, index, value, ldfy=self.profile.ldfy)
            await self._commit_screen(link, edited)
            return
        await self._set_level(await self._lift_link(), index, value)

    async def _screen_link(self, *, replace_all: bool = False) -> Link:
        if self.endpoint != app.P1:
            link = self._ready()
            if link.screen_uncertain and not replace_all:
                raise invalid("yzm_reconnect_needed")
            return link
        link = await self._lift_link()
        self._position(link)
        return link

    async def _commit_screen(self, link: Link, edited: targets.Screen) -> None:
        previous = link.screen
        levels = edited.outgoing(self.profile.ldfy and self.layout is app.Layout.MIRRORED)
        frame = ldfy.lift(levels) if self.endpoint == app.OKIN else self.profile.format.lift(levels)

        def validate() -> None:
            if self.endpoint == app.P1:
                self._position(link)
            if link.screen != previous:
                raise invalid("yzm_p1_status_changed")

        def remember() -> None:
            link.screen = edited
            link.screen_written = True
            link.screen_uncertain = False

        def uncertain() -> None:
            link.invalidate_lift()
            self._clear_lift_display()

        updates = tuple(LIFT[i](levels[i]) for i in self.lift_indices) if self.endpoint == app.OKIN else ()
        with self.sent_state(*updates, is_current=lambda: self._current(link)):
            await self._send(link, frame, validate=validate, after=remember, uncertain=uncertain)

    def _clear_lift_display(self) -> None:
        self.forward_controller_state_updates(*(LIFT[i](None) for i in self.lift_indices))

    async def _step_level(self, link: Link, index: int, delta: int) -> None:
        value = self._lift_targets(link)[index]
        await self._set_level(link, index, max(0, min(20, value + delta)))

    async def step(self, index: int, delta: int) -> None:
        if not self.profile.mindcloud:
            raise NotImplementedError("This app exposes absolute targets")
        await self._step_level(await self._lift_link(), index, delta)

    async def move_head_up(self) -> None:
        await self.step(0, 1)

    async def move_head_down(self) -> None:
        await self.step(0, -1)

    async def move_legs_up(self) -> None:
        await self.step(1, 1)

    async def move_legs_down(self) -> None:
        await self.step(1, -1)

    async def stop_all(self) -> None:
        if not self.profile.ldfy:
            return
        link = self._ready()
        order = ldfy.INDEXED_STOP if self.endpoint == app.ECBED else ldfy.STOP
        try:
            await self._send(link, order, stop=True)
        finally:
            # A later adjustment must not resume the interrupted target on another axis.
            if self.endpoint == app.P1 or link.screen_written:
                link.invalidate_lift()
            if self._current(link):
                self._clear_lift_display()

    async def move_head_stop(self) -> None:
        await self.stop_all()

    move_back_stop = move_legs_stop = move_feet_stop = move_head_stop
    move_back_up = move_head_up
    move_back_down = move_head_down
    move_feet_up = move_legs_up
    move_feet_down = move_legs_down

    async def preset_memory(self, memory_num: int) -> None:
        if not self.supports_memory_presets:
            raise NotImplementedError("Use the layout's local memory button")
        if (saved := self._slots.get(str(memory_num))) is None:
            raise invalid("yzm_p1_memory_empty")
        link = await self._screen_link(replace_all=True)
        await self._commit_screen(link, link.screen.recall(saved, self.layout is app.Layout.MIRRORED))

    async def program_memory(self, memory_num: int) -> None:
        if not self.supports_memory_presets or memory_num not in (1, 2):
            raise NotImplementedError("Use the layout's confirmed save button")
        link = await self._screen_link()
        proposed = {**self._slots, str(memory_num): link.screen.outgoing(self.layout is app.Layout.MIRRORED)}

        async def commit() -> None:
            await self._coordinator.async_write_app_state(self, proposed)
            self._slots = proposed

        await settled(commit(), eager_start=True)

    @property
    def supports_memory_presets(self) -> bool:
        return self.profile.ldfy and self.endpoint != app.ECBED

    @property
    def supports_memory_programming(self) -> bool:
        return self.supports_memory_presets

    @property
    def memory_slot_count(self) -> int:
        return 2 if self.supports_memory_presets else 0

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise invalid("yzm_p1_option")
        axis, direction = control.rsplit("_", 1)
        index, delta = AXES.index(axis), 1 if direction == "up" else -1
        cancel = self._coordinator.cancel_command
        link = await self._lift_link()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + duration_ms / 1000
        while not cancel.is_set() and loop.time() < deadline:
            tick = loop.time()
            await self._step_level(link, index, delta)
            wait = min(deadline, tick + app.ARROW_INTERVAL_MS / 1000) - loop.time()
            if wait > 0:
                with suppress(TimeoutError):
                    await asyncio.wait_for(cancel.wait(), wait)

    async def preset_flat(self) -> None:
        await self.graphical_preset("flat", right=False)

    @property
    def persisted_app_state(self) -> Mapping[str, object] | None:
        if self.supports_memory_presets:
            return self._slots
        return self._memories if self.profile.mindcloud else None

    @property
    def persisted_app_state_key(self) -> str:
        return self.layout.value

    @property
    def explicit_app_state_writes(self) -> bool:
        return True

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        if self.supports_memory_presets:
            self._slots = {
                slot: (levels[0], levels[1], levels[2], levels[3])
                for slot in ("1", "2")
                if isinstance(levels := state.get(slot), (list, tuple)) and len(levels) == 4
                and all(type(level) is int and 0 <= level <= 20 for level in levels)
            }
            return
        self._memories = {
            side: (levels[0], levels[1])
            for side in ("left", "right")
            if isinstance(levels := state.get(side), (list, tuple)) and len(levels) == 2
            and all(type(level) is int and 0 <= level <= 20 for level in levels)
        }

    async def graphical_preset(self, name: str, *, right: bool) -> None:
        if right and (self.profile.cisleep or self.layout is app.Layout.MIRRORED):
            raise invalid("yzm_p1_option")
        if self.profile.snapshots:
            if name not in self.profile.graphical_presets:
                raise invalid("yzm_p1_option")
            scope = "all" if self.layout is app.Layout.MIRRORED else "right" if right else "left"
            if self.endpoint == app.ECBED:
                await self._send(self._ready(), ldfy.preset(name, scope))
                return
            link = await self._screen_link(replace_all=scope == "all")
            await self._commit_screen(link, link.screen.preset(scope, name))
            return
        link = await self._lift_link()
        position = self._position(link)
        levels = self._lift_targets(link)
        head_index = 2 if right else 0
        foot_index = head_index + 1 if self.layout is app.Layout.SPLIT else 1
        head, foot = levels[head_index], levels[foot_index]
        if name in self.profile.graphical_presets:
            presets = self.profile.reduced_presets if position.mode in (8, 9) else {}
            head, foot = presets.get(name, self.profile.graphical_presets[name])
        elif not self.profile.cisleep and name in ("all_up", "all_down"):
            delta = 1 if name == "all_up" else -1
            head, foot = max(0, min(20, head + delta)), max(0, min(20, foot + delta))
        elif not self.profile.cisleep and name in ("save_memory", "memory"):
            side = "right" if right else "left"
            if name == "save_memory":
                proposed = {**self._memories, side: (levels[head_index], levels[foot_index])}

                async def commit() -> None:
                    await self._coordinator.async_write_app_state(self, proposed)
                    self._memories = proposed

                await settled(commit(), eager_start=True)
                return
            if (saved := self._memories.get(side)) is None:
                raise invalid("yzm_p1_memory_empty")
            head, foot = saved
        else:
            raise invalid("yzm_p1_option")
        targets = _replace(levels, {head_index: head, foot_index: foot})
        await self._lift(
            link, (head, foot, head, foot) if self.profile.cisleep else self._graphical(targets, foot)
        )

    async def set_heat(self, value: int) -> None:
        if self.profile.ldfy or not 0 <= value <= 5:
            raise invalid("yzm_p1_option")
        link = self._ready()
        with self.sent_state(HEAT(value), is_current=lambda: self._current(link)):
            await self._send(link, self.profile.format.heat(value, self.limits))

    async def set_traction(self, right: bool, enabled: bool) -> None:
        if not self.profile.traction(self.version):
            raise invalid("yzm_p1_option")
        link = self._ready()
        with self.sent_state(TRACTION[int(right)](enabled), is_current=lambda: self._current(link)):
            await self._send(link, self.profile.format.traction(right, enabled, self.limits))

    def _mode(self, link: Link, *, unlocking: bool = False) -> int:
        if unlocking and self._lift_inhibited:
            return 4
        if link.mode is None or link.awaiting_mode is not None:
            raise invalid("yzm_p1_status_needed")
        return 4 if self._lift_inhibited else link.mode

    async def _write_mode(
        self, link: Link, code: int, observed: int, *, unlocking: bool = False,
    ) -> None:
        attempt = ModeWrite()

        def validate() -> None:
            if self._mode(link, unlocking=unlocking) != observed:
                raise invalid("yzm_p1_status_changed")

        def submitted() -> None:
            link.mode_write = attempt
            link.awaiting_mode = None
            link.acknowledged_unlock = None
            if code == 4 or observed == 4:
                self._lift_inhibited = True

        def acknowledged() -> None:
            if not self._current(link):
                return
            link.mode_write = None
            link.awaiting_mode = (code, asyncio.get_running_loop().time() + MODE_CONFIRM_TIMEOUT)
            if code != 4 and self._lift_inhibited:
                link.acknowledged_unlock = code
            if attempt.reported == code:
                # The receiver may report while the acknowledged write is still
                # in flight. Commit that report only if the write succeeds.
                self._accept_mode(link, code)
            else:
                self._publish_mode(link)

        try:
            await self._send(
                link, self.profile.format.mode(code, self.limits),
                validate=validate, submitted=submitted, after=acknowledged,
            )
        finally:
            if self._current(link) and link.mode_write is attempt:
                # A pre-ack report can be stale. Recover on the next report,
                # and keep the lift inhibited through a failed unlock.
                link.mode_write = None
                link.mode = None
                self._publish_mode(link)

    async def set_mode(self, selection: str, enabled: bool) -> None:
        if self.profile.ldfy or self.profile.yunzhimian and selection != "child":
            raise invalid("yzm_p1_option")
        link = await self._lift_link()
        disabling_child = selection == "child" and not enabled
        mode = self._mode(link, unlocking=disabling_child)
        if mode not in app.PLAIN_MODE_CODES:
            raise invalid("yzm_p1_status_needed")
        if selection == "anti_snore":
            if mode == 4:
                raise invalid("yzm_p1_option")
            code = (8 if mode in (8, 9) else 0) + int(enabled)
        elif (self.profile.cisleep or self.profile.yunzhimian) and mode in (0, 4):
            code = 4 if enabled else 0
        else:
            raise invalid("yzm_p1_option")
        await self._write_mode(link, code, mode, unlocking=disabling_child)

    async def set_mindcloud_mode(self, code: int) -> None:
        if not self.profile.mindcloud or code not in app.MINDCLOUD_MODES.values():
            raise invalid("yzm_p1_option")
        link = await self._lift_link()
        unlocking = code != 4
        mode = self._mode(link, unlocking=unlocking)
        if mode not in app.MINDCLOUD_MODES.values():
            raise invalid("yzm_p1_status_needed")
        await self._write_mode(link, code, mode, unlocking=unlocking)

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        if self.alarm_capability is None:
            raise invalid("yzm_p1_option")
        if alarm.enabled and not alarm.weekdays:
            raise invalid("yzm_p1_alarm_days")
        if self.profile.ldfy:
            if (level := app.WAKE_LEVELS.get(alarm.wake_action)) is None:
                raise invalid("yzm_p1_option")
            await self._send(self._ready(), self.profile.format.schedule(
                alarm.hour, alarm.minute, alarm.weekdays if alarm.enabled else (), level=level,
            ))
        else:
            await self.schedule(alarm.hour, alarm.minute, alarm.weekdays if alarm.enabled else ())

    async def schedule(self, hour: int, minute: int, days: tuple[int, ...], *, air_fill: bool = False) -> None:
        if self.profile.ldfy or air_fill and self.profile.cisleep or not air_fill and self.profile.yunzhimian:
            raise invalid("yzm_p1_option")
        await self._send(self._ready(), self.profile.format.schedule(
            hour, minute, days, self.limits, air_fill=air_fill
        ))

    async def mode_time(self, right: bool, start_hour: int, start_minute: int, end_hour: int, end_minute: int) -> None:
        if not self.profile.yunzhimian:
            raise invalid("yzm_p1_option")
        await self._send(self._ready(), wire.mode_time(right, start_hour, start_minute, end_hour, end_minute))

    async def snore_level(self, level: int) -> None:
        if not self.profile.ldfy or self.endpoint != app.P1 or level not in app.SNORE_LEVELS:
            raise invalid("yzm_p1_option")
        link = self._ready()
        with self.sent_state(SNORE_LEVEL(level), is_current=lambda: self._current(link)):
            await self._send(link, ldfy.snore_level(level))

    async def snore_settings(self, left: wire.Snore, right: wire.Snore | None) -> None:
        if not self.profile.yunzhimian and self.endpoint != app.OKIN:
            raise invalid("yzm_p1_option")
        if self.endpoint == app.OKIN:
            if right is not None:
                raise invalid("yzm_p1_option")
            level, sensitivity, seconds = left
            left = level, sensitivity + sensitivity % 2, seconds
        await self._send(self._ready(), wire.snore(left, right))

    async def _firmness_link(self) -> Link:
        link = self._ready()
        await self._wait_for_status(link, lambda: link.general is not None and link.waist is not None)
        return link

    def _reported_firmness(self, link: Link) -> wire.Levels:
        self._check(link)
        if link.general is None or link.waist is None:
            raise invalid("yzm_p1_status_needed")
        return (*link.general.settings, *link.waist.settings)

    def _firmness_readback(self, settings: tuple[int, int]) -> tuple[int, int]:
        if self.profile.snapshots:
            minimum = 15 if self.profile.ldfy else 0
            return max(minimum, app.rounded_firmness(settings[0])), max(minimum, app.rounded_firmness(settings[1]))
        if self.profile.cisleep:
            left, right = settings
            return app.rounded_firmness(left), app.rounded_firmness(right)
        return settings

    def _firmness_getters(self, levels: wire.Levels) -> wire.Levels:
        return (*self._firmness_readback(levels[:2]), *self._firmness_readback(levels[2:]))

    def _firmness(self, link: Link) -> wire.Levels:
        # Normalize receiver reports before overlaying acknowledged targets.
        # A second command must preserve an unconfirmed absolute level as sent.
        return _preserve(self._firmness_getters(self._reported_firmness(link)), link.firmness_pending)

    async def _firmness_targets(
        self, link: Link, updates: dict[int, int], *, submitted: Callable[[], None] | None = None,
    ) -> None:
        observed = self._firmness(link)
        levels = _replace(observed, updates)
        before_write = self._reported_firmness(link)

        def validate() -> None:
            nonlocal before_write
            if self._firmness(link) != observed:
                raise invalid("yzm_p1_status_changed")
            before_write = self._reported_firmness(link)

        def remember() -> None:
            if self._current(link):
                _remember(
                    link.firmness_pending, observed, levels, before_write, self._reported_firmness(link)
                )

        def require_new_status() -> None:
            _forget_replaced(link.firmness_pending, levels)
            link.general = None
            link.waist = None

        await self._send(
            link, self.profile.format.firmness(levels, self.limits),
            validate=validate, after=remember, submitted=submitted, uncertain=require_new_status,
        )

    async def set_firmness(self, index: int, value: int) -> None:
        if index not in self.profile.firmness_indices(self.version) or not 0 <= value <= 100:
            raise invalid("yzm_p1_option")
        link = await self._firmness_link()
        if self.profile.yunzhimian:
            # The first slider interaction opens the app's editing window on this link.
            if link.firmness_screen is None:
                link.firmness_screen = self._firmness_getters(self._reported_firmness(link))
                link.firmness_rearm_at = asyncio.get_running_loop().time() + FIRMNESS_REARM_DELAY
            observed = link.firmness_screen
            levels = _replace(observed, {index: max(15, app.rounded_firmness(value))})

            def remember() -> None:
                link.firmness_screen = levels

            def validate() -> None:
                if link.firmness_screen != observed:
                    raise invalid("yzm_p1_status_changed")

            await self._send(
                link, self.profile.format.firmness(levels), validate=validate, after=remember,
                uncertain=link.invalidate_firmness,
            )
            return
        await self._firmness_targets(link, {index: app.rounded_firmness(value)})

    async def scoped_lift(
        self, action: str, scope: str, amount: float = 0, reference: tuple[int, ...] | None = None,
    ) -> None:
        if self.endpoint == app.OKIN or not targets.accepts_lift(self.profile, action, scope, amount):
            raise invalid("yzm_p1_option")
        if self.endpoint == app.ECBED:
            if action == "set":
                # Each motor has just one unambiguous name for the selected layout.
                axes = ("head", "foot") if self.layout is app.Layout.MIRRORED else ("left_head", "foot", "right_head")
                if scope not in axes:
                    raise invalid("yzm_p1_option")
                await self.set_level(axes.index(scope), int(amount))
            elif scope in ("all", "left", "right") and action in app.LDFY_PRESETS:
                await self._send(self._ready(), ldfy.preset("flat" if action == "sleep" else action, scope))
            else:
                baseline = targets.reference(reference, 20)
                levels = targets.voice_lift(self.profile, action, scope, amount, baseline)
                await self._send(self._ready(), ldfy.lift(levels))
            return
        if reference is not None:
            raise invalid("yzm_p1_option")
        link = await self._lift_link()
        if self.profile.snapshots:
            observed = self._position(link).levels
            updated = targets.voice_lift(self.profile, action, scope, amount, observed)
            tail = (20, 20) if self.profile.yunzhimian and action in app.YUN_LONG_TAIL else None

            def validate() -> None:
                if self._position(link).levels != observed:
                    raise invalid("yzm_p1_status_changed")

            await self._send(
                link, self.profile.format.lift(updated, voice=True, tail=tail),
                validate=validate, uncertain=link.invalidate_lift,
            )
            return
        levels = self._lift_targets(link)
        if (preset := self.profile.voice_presets.get(action)) is not None:
            head, foot = preset
            indices = app.LIFT_SCOPES[scope] if action in app.SIDE_SCOPED_PRESETS else range(4)
            levels = _replace(levels, {
                index: (head, foot)[index % 2] for index in indices
            })
        else:
            indices = app.LIFT_SCOPES[scope]
            if action == "flat" and scope in ("left", "right"):
                indices = (*indices, 1, 3)
            levels = _replace(levels, {
                index: (
                    0 if action == "flat" else int(amount) if action == "set"
                    else max(0, min(20, int(levels[index] + (amount if action == "raise" else -amount))))
                )
                for index in indices
            })
        await self._lift(link, levels, voice=True)

    async def scoped_firmness(
        self, action: str, scope: str, amount: float, reference: tuple[int, ...] | None = None,
    ) -> None:
        if action == "set" and amount < (minimum := self.profile.scoped_firmness_minimum):
            raise invalid("yzm_p1_firmness_minimum", minimum=minimum)
        if self.endpoint == app.OKIN or self.endpoint != app.ECBED and reference is not None:
            raise invalid("yzm_p1_option")
        link = self._ready() if self.endpoint == app.ECBED else await self._firmness_link()
        indices = app.FIRMNESS_SCOPES[scope]
        if self.profile.snapshots:
            baseline = (
                wire.ZERO if self.endpoint == app.ECBED and action == "set" and scope == "all"
                else targets.reference(reference, 100) if self.endpoint == app.ECBED
                else self._reported_firmness(link)
            )
            retained = self._firmness_getters(baseline)
            delta = amount if action == "increase" else -amount
            changes = {
                index: int(amount) if action == "set" else app.rounded_firmness(retained[index] + delta)
                for index in indices
            }
            if self.profile.ldfy:
                changes = {index: max(15, value) for index, value in changes.items()}
            elif min(changes.values()) < 0:
                raise invalid("yzm_p1_firmness_decrease")
            updated = _replace(retained, changes)

            def validate() -> None:
                if self._reported_firmness(link) != baseline:
                    raise invalid("yzm_p1_status_changed")

            if self.endpoint == app.ECBED:
                await self._send(link, ldfy.firmness(updated))
            else:
                await self._send(
                    link, self.profile.format.firmness(updated), validate=validate,
                    uncertain=link.invalidate_firmness,
                )
            return
        if action == "set":
            updates = dict.fromkeys(indices, int(amount))
        else:
            levels = self._firmness_getters(self._firmness(link))
            delta = amount if action == "increase" else -amount
            updates = {index: app.rounded_firmness(levels[index] + delta) for index in indices}
            if self.profile.cisleep:
                # Negative results reach the app's malformed hex formatter.
                if min(updates.values()) < 0:
                    raise invalid("yzm_p1_firmness_decrease")
            else:
                updates = {index: max(self.profile.scoped_firmness_minimum, value) for index, value in updates.items()}
        await self._firmness_targets(link, updates)

    async def fitting(self, right: bool, target: int, cycles: int) -> None:
        link = await self._firmness_link()
        index = int(right)
        cancel = self._coordinator.cancel_command
        finish = (target, target + 20) if self.profile.cisleep else (target - 10, target + 10)
        revision = link.general_revision

        def submitted() -> None:
            nonlocal revision
            revision = link.general_revision

        try:
            async with asyncio.timeout(app.FITTING_TIMEOUT):
                for _ in range(cycles):
                    await self._firmness_targets(link, {index: 110}, submitted=submitted)
                    for low, high, next_level in (*app.FITTING_STAGES, (20, 40, target), (*finish, None)):
                        while not cancel.is_set():
                            self._check(link)
                            if (
                                link.general_revision != revision and link.general is not None
                                and low <= link.general.current[index] <= high
                            ):
                                break
                            link.changed.clear()
                            await cancellable(link.changed.wait(), cancel)
                        if cancel.is_set():
                            return
                        if next_level is not None:
                            await self._firmness_targets(link, {index: next_level}, submitted=submitted)
        except TimeoutError as err:
            raise invalid("yzm_p1_fitting_timeout") from err

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return numbers(self)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return selects(self)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return switches(self)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return buttons(self)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return state_sensors(self)

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return state_flags(self)


def schedule_text(schedule: tuple[int, int, int], *, time_only: bool) -> str | None:
    hour, minute, mask = schedule
    if hour > 23 or minute > 59 or mask > 127:
        return None
    if mask == 0:
        return None
    if time_only:
        return f"{hour:02}:{minute:02}"
    days = ", ".join(
        day[:3].capitalize() for bit, day in enumerate(WEEKDAYS) if mask & (1 << bit)
    )
    return f"{hour:02}:{minute:02} ({days})"


def sleep_updates(side: int, status: wire.General | wire.RightSleep, *, minute: bool) -> tuple[StateUpdate, ...]:
    keys = SLEEP[side]
    updates = (
        keys.heart(status.heart), keys.breath(status.breathing), keys.snore(status.snore), keys.movement(status.movement),
    )
    return (*updates, keys.minute_movement(status.minute_movement)) if minute else updates
