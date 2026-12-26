"""SIMMONS+ and SIMMONS HK: Keeson keys on FFE5, three stored alarms and a polled status."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator, Callable, Mapping
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from typing import TYPE_CHECKING, Any, Final

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ..alarm import AlarmCapability, AlarmRequest
from ..app_session import app_session
from ..card import CARD_MASSAGE, CARD_MASSAGE_TIMER
from ..codec import keeson as codec
from ..command_scheduler import (
    CommandOutcome,
    Delivery,
    StreamMember,
    StreamReleaseRequired,
    current_command_context,
    delivered,
)
from ..const import CONF_BLE_DEVICE_NAME, CONF_PRODUCT_TYPE
from ..controller_state import StateKey
from ..errors import BedNotConnectedError, invalid
from ..profiles import simmons_plus as app
from ..state_keys import MASSAGE_TIMER_MINUTES, UNDER_BED_LIGHTS_ON, massage_intensity
from .base import BedController, ProfileExecution, require_controller
from .catalog_buttons import Kind, catalog_button, massage_button, unique_buttons
from .entity_specs import ControllerButtonSpec, ControllerStateSensorSpec, MotorControlSpec
from .entity_specs import massage_timer_sensor_spec as timer_sensor
from .running_position import RunningPosition

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext
    from .lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)

MASSAGE_MODE: Final = StateKey[str | None]("simmons_plus_massage_mode")
PROGRAM: Final = StateKey[str | None]("simmons_plus_program")
PROGRAM_PHASE: Final = StateKey[int | None]("program_phase")
PROGRAM_MINUTES: Final = StateKey[int | None]("simmons_plus_program_time_left")
_LEG_LEVEL: Final = massage_intensity("foot")
_STATUS_KEYS: Final = (
    UNDER_BED_LIGHTS_ON, _LEG_LEVEL, MASSAGE_MODE, MASSAGE_TIMER_MINUTES,
    PROGRAM, PROGRAM_PHASE, PROGRAM_MINUTES,
)
_STATUS_SENSORS: Final = (
    ControllerStateSensorSpec(
        "simmons_plus_leg_massage", "simmons_plus_leg_massage", _LEG_LEVEL, "mdi:vibrate",
        entity_registry_enabled_default=True, card=CARD_MASSAGE, entity_category=None,
    ),
    ControllerStateSensorSpec(
        "simmons_plus_massage_mode", "simmons_plus_massage_mode", MASSAGE_MODE, "mdi:waveform",
        entity_registry_enabled_default=True, card=CARD_MASSAGE, entity_category=None,
    ),
    timer_sensor(
        "simmons_plus_massage_timer", "simmons_plus_massage_timer", MASSAGE_TIMER_MINUTES,
        card=CARD_MASSAGE_TIMER,
    ),
    ControllerStateSensorSpec(
        "simmons_plus_program", "simmons_plus_program", PROGRAM, "mdi:playlist-play",
        attribute_keys=(PROGRAM_PHASE,), entity_registry_enabled_default=True,
        entity_category=None,
    ),
    timer_sensor(
        "simmons_plus_program_time_left", "simmons_plus_program_time_left", PROGRAM_MINUTES
    ),
)


def _frame(word: int) -> bytes:
    return codec.p2(word, "p2_padded")


def _minutes(seconds: int) -> int:
    return -(-seconds // 60)


@dataclass(frozen=True, slots=True)
class _Link:
    client: BleakClient
    writer: BleakGATTCharacteristic


@dataclass(frozen=True, slots=True)
class _Alarm:
    """One alarm Home Assistant wrote. ``ends`` is when a one-time alarm goes off."""

    hour: int
    minute: int
    weekdays: tuple[int, ...]
    effect: str
    ends: datetime | None

    def record(self) -> bytes:
        return app.alarm_record(self.hour, self.minute, self.weekdays, self.effect)


@dataclass(slots=True)
class _AlarmSet:
    """The alarms by slot, or None until Home Assistant has written the set."""

    slots: dict[int, _Alarm] | None = None


def _parse_alarm(fields: object) -> _Alarm:
    """Read a stored alarm back; raise ``ValueError`` or ``TypeError`` if it is invalid."""
    if not isinstance(fields, list) or len(fields) != 5:
        raise ValueError("Invalid stored alarm")
    hour, minute, weekdays, effect, ends = fields
    if (
        type(hour) is not int or hour not in range(24)
        or type(minute) is not int or minute not in range(60)
        or not isinstance(weekdays, list)
        or any(type(day) is not int or day not in range(7) for day in weekdays)
        or effect not in app.ALARM_EFFECTS
        or (ends is None) != bool(weekdays)
    ):
        raise ValueError("Invalid stored alarm")
    when = None if ends is None else datetime.fromisoformat(ends)
    if when is not None and when.tzinfo is None:
        raise ValueError("Invalid stored alarm")
    return _Alarm(hour, minute, tuple(weekdays), effect, when)


async def _move(motor: str, up: bool, controller: BedController) -> None:
    await require_controller(controller, SimmonsPlusController).move(motor, up)


async def _tap(word: int, controller: BedController) -> None:
    await require_controller(controller, SimmonsPlusController).tap(word)


class SimmonsPlusController(ProfileExecution[app.Remote], RunningPosition):
    """One of the apps' remotes on one checked FFE5 link."""

    position_frames = frozenset(map(_frame, (
        app.FLAT, app.ZERO_G, app.MEMORY, app.TV, app.READING, app.ANTI_SNORE,
    ))) | {codec.SIMMONS_PLUS_SNORE}
    motor_frames = frozenset(
        _frame(word) for directions in app.MOTORS.values() for word in directions
    )

    def __init__(
        self, coordinator: AdjustableBedCoordinator, remote: app.Remote, *, reports_status: bool
    ) -> None:
        super().__init__(coordinator)
        self.profile = remote
        # The basic remote ignores status, and so does the full one on other names.
        self._reports_status = remote.full and reports_status
        self._subscribes = self._reports_status or remote.polls_every_name
        self._link: _Link | None = None
        self._notify_char: BleakGATTCharacteristic | None = None
        # When the app's write queue lets the next frame out.
        self._next_write_at = 0.0
        self._stream_link: _Link | None = None
        self._stream_submitted = False
        # When each held motor's next refresh is due, and the last tick's start.
        self._stream_due: dict[StreamMember, float] = {}
        self._stream_tick_at = 0.0

    @property
    def control_characteristic_uuid(self) -> str:
        return app.TRANSPORT.write_uuid

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def requires_notification_channel(self) -> bool:
        return self._subscribes

    # Session: the app writes the clock on every connection, then subscribes.
    async def async_on_connect(self, session: ControllerSession) -> None:
        client = session.client
        if client is None or not session.is_current():
            raise BedNotConnectedError
        service = client.services.get_service(app.TRANSPORT.service_uuid)
        writer = service.get_characteristic(app.TRANSPORT.write_uuid) if service else None
        if writer is None or not {"write", "write-without-response"}.intersection(
            writer.properties
        ):
            raise BedNotConnectedError("bed_missing_service")
        self._link = link = _Link(client, writer)
        self._next_write_at = 0.0
        try:
            await self._send(link, codec.clock(dt_util.now()), asyncio.Event(), tracked=False)
        except (BleakError, TimeoutError):
            # No control waits for the clock.
            _LOGGER.debug("Could not set the bed's clock", exc_info=True)
        await session.async_start_notify()

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if not self._subscribes or self._notify_char is not None:
            return
        link = self._live()

        def receive(_sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if self._link is link:
                self._receive(bytes(data))

        service = link.client.services.get_service(app.NOTIFY_SERVICE)
        char = service.get_characteristic(app.TRANSPORT.notify_uuid) if service else None
        if char is None:
            _LOGGER.debug("The bed has no status characteristic")
            return
        try:
            await link.client.start_notify(char, receive)
        except (BleakError, TimeoutError):
            # The controls work without status, as they do in the app.
            _LOGGER.debug("Could not subscribe to the bed's status", exc_info=True)
        else:
            if self._link is link:
                self._notify_char = char

    async def stop_notify(self) -> None:
        link, char, self._notify_char = self._link, self._notify_char, None
        if link is not None and char is not None and link.client.is_connected:
            await link.client.stop_notify(char)

    def on_disconnect(self) -> None:
        self._link = self._notify_char = None

    def _live(self) -> _Link:
        link = self._link
        if link is None or self.client is not link.client or not link.client.is_connected:
            raise BedNotConnectedError
        return link

    async def _send(
        self,
        link: _Link,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        tracked: bool = True,
        skip_if_busy: bool = False,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        loop = asyncio.get_running_loop()
        if (gap := self._next_write_at - loop.time()) > 0:
            with suppress(TimeoutError):
                await asyncio.wait_for(cancel.wait(), gap)

        def submitted() -> None:
            if self.profile.write_gap_ms:
                self._next_write_at = loop.time() + self.profile.write_gap_ms / 1000
            if on_submit is not None:
                on_submit()

        await self._write_gatt_with_retry(
            link.writer.uuid,
            frame,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel,
            # The app sets no write type, and Android then prefers no response.
            response="write-without-response" not in link.writer.properties,
            wall_clock_pacing=True,
            characteristic=link.writer,
            expected_client=link.client,
            settle_write=True,
            track_command_write=tracked,
            skip_if_busy=skip_if_busy,
            on_submit=submitted,
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._send(
            self._live(),
            command,
            cancel_event if cancel_event is not None else self._coordinator.cancel_command,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
        )

    # Status. The query goes out every second while connected.
    @property
    def diagnostic_poll_interval(self) -> float | None:
        return app.STATUS_POLL_S if self._subscribes else None

    async def async_refresh_diagnostics(self) -> None:
        if self._notify_char is not None:
            await self._send(
                self._live(), codec.STATUS_QUERY, self._coordinator.cancel_command,
                tracked=False, skip_if_busy=True,
            )

    def _receive(self, data: bytes) -> None:
        self.forward_raw_notification(app.TRANSPORT.notify_uuid, data)
        if not self._reports_status or (status := codec.parse_simmons_plus_status(data)) is None:
            return
        program = app.PROGRAM_CODES.get(status.program)
        phase, minutes = None, 0
        if program is not None:
            length, starts = app.PROGRAM_PHASES[program]
            phase = sum(status.program_seconds >= start for start in starts)
            minutes = _minutes(max(0, length - status.program_seconds))
        self.forward_controller_state_updates(
            UNDER_BED_LIGHTS_ON(status.light),
            _LEG_LEVEL(status.leg_level),
            MASSAGE_MODE(app.MASSAGE_MODES.get(status.massage_mode, "off")),
            MASSAGE_TIMER_MINUTES(_minutes(status.massage_seconds)),
            PROGRAM(program or "off"),
            PROGRAM_PHASE(phase),
            PROGRAM_MINUTES(minutes),
        )

    def invalidate_diagnostics(self) -> None:
        if self._reports_status:
            self.forward_controller_state_updates(*(key(None) for key in _STATUS_KEYS))

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return _STATUS_SENSORS if self._reports_status else ()

    # Movement
    def motor_pulse_settings(self) -> tuple[int, int]:
        return super().motor_pulse_settings()[0], self.profile.refresh_ms

    async def _release(
        self, link: _Link, count: int | None = None, *, final: bool = True
    ) -> None:
        """Send the zero key on a fresh event, so the STOP that ended a hold cannot stop it."""
        await self._send(
            link, _frame(codec.RELEASE), asyncio.Event(),
            repeat_count=count or self.profile.motor_releases, repeat_delay_ms=0, tracked=False,
        )
        if final and (context := current_command_context()) is not None:
            context.cleanup_stop_sent = True

    async def stop_all(self) -> None:
        link = self._live()
        if self._position_may_run:
            # The HK link can still owe spacing after the recall's release.
            # Start the tap interval when the first write can go out.
            if (gap := self._next_write_at - asyncio.get_running_loop().time()) > 0:
                await asyncio.sleep(gap)
        frame = _frame(app.MOTORS["back"][0])
        await self._press_then_stop(
            lambda: self._send(link, frame, asyncio.Event()),
            lambda: self._release(link),
            repeat=True,
            interval_s=self.profile.refresh_ms / 1000,
        )

    async def move(self, motor: str, up: bool) -> None:
        link = self._live()
        interval_ms = self.profile.refresh_ms
        refreshes = self.leased_hold_refreshes(interval_ms) or self.motor_pulse_settings()[0]
        async with self.releasing(lambda: self._release(link)):
            await self._send(
                link, _frame(app.MOTORS[motor][0 if up else 1]), self._coordinator.cancel_command,
                repeat_count=refreshes, repeat_delay_ms=interval_ms,
            )

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                motor,
                motor,
                partial(_move, motor, True),
                partial(_move, motor, False),
                lambda ctrl: ctrl.stop_all(),
                max_angle=45 if motor == "legs" else 68,
                stop_scope="side",
                # Where the app holds one motor at a time, the next press takes over.
                scheduler_resource=None if self.execution.concurrent else "motor:*",
            )
            for motor in app.MOTORS
        )

    async def move_back_up(self) -> None:
        await self.move("back", True)

    async def move_back_down(self) -> None:
        await self.move("back", False)

    async def move_legs_up(self) -> None:
        await self.move("legs", True)

    async def move_legs_down(self) -> None:
        await self.move("legs", False)

    move_head_up, move_head_down = move_back_up, move_back_down
    move_feet_up, move_feet_down = move_legs_up, move_legs_down
    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all

    # Two motors at once: SIMMONS+ runs a 100 ms timer per held button, so their
    # single-key frames interleave.
    @property
    def stream_press_ms(self) -> int:
        count, interval_ms = self.motor_pulse_settings()
        return count * interval_ms

    @property
    def stream_tick_s(self) -> float:
        """Time from the last tick's start to the next motor's refresh."""
        return max(0.0, min(self._stream_due.values()) - self._stream_tick_at)

    @asynccontextmanager
    async def stream_session(self) -> AsyncGenerator[None]:
        self._stream_link = self._live()
        self._stream_submitted = False
        self._stream_due = {}
        try:
            yield
        finally:
            self._stream_link = None

    async def write_stream_tick(self, members: tuple[StreamMember, ...]) -> None:
        link = self._stream_link
        assert link is not None

        def submitted() -> None:
            self._stream_submitted = True

        loop = asyncio.get_running_loop()
        self._stream_tick_at = loop.time()
        # A tick also follows every change of members; a new one is due at once.
        self._stream_due = {member: self._stream_due.get(member, 0.0) for member in members}
        for member in members:
            now = loop.time()
            if self._stream_due[member] - now > 0.001:
                continue
            self._stream_due[member] = now + self.profile.refresh_ms / 1000
            await self._send(
                link, _frame(app.MOTORS[member.motor][0 if member.action == "up" else 1]),
                self._coordinator.cancel_command, on_submit=submitted,
            )

    async def end_stream_member(
        self, member: StreamMember, remaining: tuple[StreamMember, ...]
    ) -> None:
        if not remaining:
            return  # release_stream follows.
        replaced = member.outcome is CommandOutcome.REPLACED
        if replaced or (member.lease is None and member.outcome is CommandOutcome.EXPIRED):
            # A reversal, or a press that ran its time, is no let-go. The zero key
            # releases every key, and the next tick presses the others again.
            if self._stream_submitted and self._stream_link is not None:
                await self._release(self._stream_link, final=False)
                self._stream_due = {}
        else:
            raise StreamReleaseRequired

    async def release_stream(self) -> None:
        if self._stream_submitted and self._stream_link is not None:
            await self._release(self._stream_link)

    # Every other key is one frame, then the zero key when the finger lifts.
    async def tap(self, word: int) -> None:
        await self._tap_frame(_frame(word))

    async def _tap_frame(self, frame: bytes) -> None:
        link = self._live()
        cancel = self._coordinator.cancel_command
        pressed = False

        def submitted() -> None:
            nonlocal pressed
            pressed = True

        async def release() -> None:
            if pressed:
                await self._release(link, 1)

        async with self.releasing(release):
            await self._send(link, frame, cancel, on_submit=submitted)
            with suppress(TimeoutError):
                await asyncio.wait_for(cancel.wait(), app.TAP_S)

    async def _full_tap(self, word: int, feature: str) -> None:
        if not self.profile.full:
            raise self.not_supported(feature)
        await self.tap(word)

    async def preset_flat(self) -> None:
        await self.tap(app.FLAT)

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    async def preset_zero_g(self) -> None:
        await self.tap(app.ZERO_G)

    @property
    def supports_preset_tv(self) -> bool:
        return self.profile.full

    supports_preset_reading = supports_memory_presets = supports_preset_tv

    async def preset_tv(self) -> None:
        await self._full_tap(app.TV, "the TV preset")

    async def preset_reading(self) -> None:
        await self._full_tap(app.READING, "the Reading preset")

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    async def preset_anti_snore(self) -> None:
        """Press the full remote's key, or send the app's own snore response.

        The basic remote has no such button, but the app sends every bed this
        frame when it hears snoring. No zero key follows it.
        """
        if self.profile.full:
            await self.tap(app.ANTI_SNORE)
        else:
            await self.write_command(codec.SIMMONS_PLUS_SNORE)

    @property
    def memory_slot_count(self) -> int:
        return int(self.profile.full)

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self._full_tap(app.MEMORY, "memory presets")

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported("saving memory presets")

    # Light: one toggle key, switched on or off by the reported state if there is one.
    @property
    def supports_lights(self) -> bool:
        return self.profile.full

    supports_light_toggle_control = supports_lights

    @property
    def supports_light_state_feedback(self) -> bool:
        return self._reports_status

    async def lights_toggle(self) -> None:
        await self._full_tap(app.LIGHT, "a light")

    @property
    def supports_massage(self) -> bool:
        return self.profile.full

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        if not self.profile.full:
            return ()
        return unique_buttons((
            *(
                catalog_button(key, label, partial(_tap, word), kind=Kind.PRESET)
                for key, (label, word) in app.PROGRAMS.items()
            ),
            *(
                massage_button(key, label, partial(_tap, word), cancel_movement=False)
                for key, (label, word) in app.MASSAGE.items()
            ),
        ))

    # Clock and alarms. The bed never reports its alarms, so Home Assistant keeps them.
    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        await self.write_command(codec.clock(dt_util.now()))

    @property
    def alarm_capability(self) -> AlarmCapability:
        return AlarmCapability(
            wake_actions=tuple(app.ALARM_EFFECTS),
            requires_wake_action=True,
            weekdays=True,
            slots=app.ALARM_SLOTS,
            allows_slot_overwrite=True,
        )

    @property
    def _alarms(self) -> _AlarmSet:
        """The alarm set shared by the bed's offline and live controllers."""
        return app_session(
            self._coordinator.hass, self._coordinator.address, ("simmons_plus_alarms",), _AlarmSet,
            exclusive=False,
        )

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        """Ask before the first write, which erases alarms only the app knows."""
        if self._alarms.slots is None and not alarm.confirm_slot_overwrite:
            raise invalid("alarm_set_overwrite", device_name=self._coordinator.name)

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        """Write all three slots, as the app does. A one-time alarm that rang is dropped.

        A slot holds no date, so a one-time alarm whose time passed while the
        command waited would go off a day late. It is refused instead.
        """
        self.validate_alarm(alarm)
        now = dt_util.utcnow()
        once = alarm.occurrence() if alarm.enabled and not alarm.weekdays else None
        if once is not None and once <= now:
            raise invalid("alarm_time_passed", device_name=self._coordinator.name)
        alarms = {
            slot: saved
            for slot, saved in (self._alarms.slots or {}).items()
            if slot != alarm.slot and (saved.ends is None or saved.ends > now)
        }
        if alarm.enabled:
            alarms[alarm.slot] = _Alarm(
                alarm.hour, alarm.minute, alarm.weekdays, alarm.wake_action, once
            )

        def commit(delivery: Delivery) -> None:
            if delivery is Delivery.SENT:
                self._alarms.slots = alarms
                self._coordinator.save_app_state(self)

        slots = range(1, app.ALARM_SLOTS + 1)
        frame = app.alarms([alarms[slot].record() if slot in alarms else None for slot in slots])
        with delivered(commit):
            await self._send(self._live(), frame, self._coordinator.cancel_command)

    @property
    def persisted_app_state(self) -> Mapping[str, Any]:
        alarms = self._alarms.slots
        return {
            "alarms": None if alarms is None else {
                str(slot): [
                    saved.hour, saved.minute, list(saved.weekdays), saved.effect,
                    saved.ends.isoformat() if saved.ends else None,
                ]
                for slot, saved in alarms.items()
            }
        }

    def restore_persisted_app_state(self, state: Mapping[str, Any]) -> None:
        stored = state.get("alarms")
        if stored is None:
            self._alarms.slots = None
            return
        slots = {str(slot): slot for slot in range(1, app.ALARM_SLOTS + 1)}
        if not isinstance(stored, dict) or not stored.keys() <= slots.keys():
            raise ValueError("Invalid stored alarms")
        self._alarms.slots = {slots[slot]: _parse_alarm(fields) for slot, fields in stored.items()}


async def build_controller(ctx: BuildContext) -> SimmonsPlusController:
    name = ctx.data.get(CONF_BLE_DEVICE_NAME) or ctx.live_device_name
    remote = app.selected_remote(ctx.variant, ctx.data.get(CONF_PRODUCT_TYPE), name)
    if remote is None:
        raise invalid("option_unavailable")
    return SimmonsPlusController(
        ctx.coordinator, remote, reports_status=app.reports_status(name)
    )
