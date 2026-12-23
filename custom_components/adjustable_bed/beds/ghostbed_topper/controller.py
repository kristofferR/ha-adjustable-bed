"""GhostBed Massage Topper: heat, vibration and massage programs, without motors.

The topper's keys only say "next": it picks the new level itself. Every change
starts from a status read on this link, and each further press waits until the
one before it shows. A press is never repeated on a guess.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Final
from weakref import WeakKeyDictionary

from bleak.exc import BleakError
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import UnitOfTemperature
from homeassistant.util import dt as dt_util

from ...card import CARD_CLIMATE, CARD_MASSAGE
from ...codec import ghostbed_topper as wire
from ...codec.ghostbed_topper import Key, Status
from ...command_scheduler import note_frame_skipped
from ...controller_state import StateKey, StateUpdate
from ...diagnostic_payloads import format_payload
from ...errors import BedCommandTimedOutError, BedNotConnectedError, failed, invalid
from ...profiles import ghostbed_topper as app
from ...state_keys import MASSAGE_TIMER_MINUTES
from ..aireloom_adapt.mattress import MattressController
from ..base import BedController, require_controller
from ..cancellation import cancellable
from ..entity_specs import (
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)

POWER: Final = StateKey[bool | None]("ghostbed_topper_power")
PAUSED: Final = StateKey[bool | None]("ghostbed_topper_paused")
HEATING: Final = StateKey[bool | None]("ghostbed_topper_heating")
VIBRATION: Final = StateKey[int | None]("ghostbed_topper_vibration")
INTENSITY: Final = StateKey[int | None]("ghostbed_topper_intensity")
PROGRAM: Final = StateKey[str | None]("ghostbed_topper_program")
TEMPERATURE: Final = StateKey[float | None]("ghostbed_topper_temperature")
_KEYS: Final = (
    POWER,
    PAUSED,
    HEATING,
    VIBRATION,
    INTENSITY,
    PROGRAM,
    MASSAGE_TIMER_MINUTES,
    TEMPERATURE,
)

# Power commands sent or waiting. Kept by coordinator, since a new connection has a new controller.
_POWER_COMMANDS: Final[WeakKeyDictionary[AdjustableBedCoordinator, int]] = WeakKeyDictionary()


@dataclass(slots=True)
class _Link:
    client: BleakClient
    generation: int
    write: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic
    free_at: float = 0
    # Each status, and whether no query was open after it. None: the link is gone.
    replies: asyncio.Queue[tuple[Status, bool] | None] = field(default_factory=asyncio.Queue)
    # Status queries without a reply yet, such as one from an interrupted refresh.
    unanswered: int = 0
    # A reply is missing for good or still to come, so no toggle can trust this link.
    doubtful: bool = False

    def sent(self, frame: bytes) -> None:
        """Only what comes after a frame can answer it."""
        self.unanswered += frame == wire.STATUS
        while not self.replies.empty():
            self.replies.get_nowait()

    def received(self, status: Status, *, queried: bool) -> None:
        if queried and self.unanswered:
            self.unanswered -= 1
        self.replies.put_nowait((status, not self.unanswered))


def _any(_status: Status) -> bool:
    return True


def _live(controller: BedController) -> GhostBedTopperController:
    return require_controller(controller, GhostBedTopperController)


class GhostBedTopperController(MattressController):
    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._link: _Link | None = None

    # --- Session ----------------------------------------------------------

    @property
    def control_characteristic_uuid(self) -> str:
        return wire.WRITE

    def _format_command_trace_payload(self, command: bytes) -> dict[str, Any] | None:
        return format_payload(command)

    def _current(self, link: _Link) -> bool:
        return (
            self._link is link
            and link.client is self.client
            and link.client.is_connected
            and self._coordinator.connection_generation == link.generation
        )

    def _check(self, link: _Link) -> None:
        if not self._current(link):
            note_frame_skipped()
            raise BedNotConnectedError

    def _ready(self) -> _Link:
        if self._link is None:
            note_frame_skipped()
            raise BedNotConnectedError
        self._check(self._link)
        return self._link

    async def async_on_connect(self, session: ControllerSession) -> None:
        """The app sets the clock on every connection, so the topper's own log stays right."""
        await session.async_start_notify()
        try:
            await self._send(self._ready(), wire.clock(dt_util.utcnow()), track=False)
        except (BleakError, TimeoutError):
            # No control needs the clock, least of all turning the heat off.
            _LOGGER.debug("The topper did not take the clock", exc_info=True)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        async with self.ble_lock:
            if self._link is not None and self._current(self._link):
                return
            self.on_disconnect()
            client = self.client
            if client is None or not client.is_connected:
                raise BedNotConnectedError
            roles = {
                char.uuid: char
                for service in client.services
                if service.uuid == wire.SERVICE
                for char in service.characteristics
            }
            write, notify = roles.get(wire.WRITE), roles.get(wire.NOTIFY)
            if (
                write is None
                or notify is None
                or "notify" not in notify.properties
                or not {"write", "write-without-response"}.intersection(write.properties)
            ):
                raise BedNotConnectedError("ghostbed_topper_receiver")
            link = self._link = _Link(
                client, self._coordinator.connection_generation, write, notify
            )

            def receive(_sender: BleakGATTCharacteristic, data: bytearray) -> None:
                if self._current(link):
                    self._receive(link, bytes(data))

            try:
                await client.start_notify(notify, receive)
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
        """Nothing is known about a heated topper that cannot be asked."""
        link, self._link = self._link, None
        if link is not None:
            link.replies.put_nowait(None)
            self._forget_state()

    def _forget_state(self) -> None:
        self.forward_controller_state_updates(*(StateUpdate(key, None) for key in _KEYS))

    def _receive(self, link: _Link, data: bytes) -> None:
        self.forward_raw_notification(wire.NOTIFY, data)
        status = wire.parse(data)
        if status is None:
            return
        updates = [
            POWER(status.power),
            PAUSED(status.paused),
            HEATING(status.heating),
            VIBRATION(status.vibration if status.vibration in app.VIBRATION else None),
            # Zero while no program runs.
            INTENSITY(status.intensity if status.intensity in app.INTENSITY else None),
            PROGRAM(app.PROGRAM_NAMES.get(status.mode)),
            MASSAGE_TIMER_MINUTES(app.TIMER.get(status.time)),
        ]
        if data[5] != 5:
            # One decimal, as the app shows it: a 32-bit float carries noise beyond that.
            updates.append(
                TEMPERATURE(None if status.celsius is None else round(status.celsius, 1))
            )
        self.forward_controller_state_updates(*updates)
        link.received(status, queried=data[5] == 0)

    async def _send(
        self,
        link: _Link,
        frame: bytes,
        *,
        track: bool = True,
        cancel: asyncio.Event | None = None,
    ) -> None:
        """Write one frame, 200 ms after the one before it."""
        loop = asyncio.get_running_loop()
        self._check(link)
        if (wait := link.free_at - loop.time()) > 0:
            try:
                await asyncio.sleep(wait)
            except asyncio.CancelledError:
                if track:
                    note_frame_skipped()
                raise
        try:
            await self._write_gatt_with_retry(
                wire.WRITE,
                frame,
                cancel_event=cancel,
                # Android's default write type for these properties.
                response="write-without-response" not in link.write.properties,
                characteristic=link.write,
                expected_client=link.client,
                before_write=lambda: self._check(link),
                track_command_write=track,
                settle_write=True,
                write_timeout=app.WRITE_TIMEOUT,
                on_submit=lambda: link.sent(frame),
            )
        finally:
            link.free_at = loop.time() + app.WRITE_GAP
        if (cancel or self._coordinator.cancel_command).is_set():
            raise asyncio.CancelledError

    async def _reply(
        self,
        link: _Link,
        accept: Callable[[Status], bool],
        seconds: float,
        cancel: asyncio.Event | None,
        *,
        current: bool = False,
    ) -> Status | None:
        """Wait for a status that is accepted. None means that none came in time."""

        async def accepted() -> Status:
            while True:
                reply = await link.replies.get()
                self._check(link)
                if reply is not None and (reply[1] or not current) and accept(reply[0]):
                    return reply[0]

        try:
            async with asyncio.timeout(seconds):
                return await cancellable(accepted(), cancel or self._coordinator.cancel_command)
        except TimeoutError:
            self._check(link)
            return None

    async def _ask(
        self,
        link: _Link,
        accept: Callable[[Status], bool] = _any,
        cancel: asyncio.Event | None = None,
    ) -> Status | None:
        for _ in range(app.REPLY_ATTEMPTS):
            await self._send(link, wire.STATUS, track=False, cancel=cancel)
            if status := await self._reply(link, accept, app.REPLY_SECONDS, cancel):
                return status
        return None

    async def _status(self, link: _Link) -> Status:
        status = await self._ask(link)
        if status is None:
            raise BedCommandTimedOutError
        return status

    async def _current_status(self, link: _Link) -> Status:
        """The state a toggle may rely on: the reply to the only open query, or nothing.

        An older reply could turn "heating off" into the press that turns it on. After
        a missing reply only a new connection can tell the two apart.
        """
        seconds = app.REPLY_SECONDS * app.REPLY_ATTEMPTS
        status = None
        if not link.unanswered or await self._reply(link, _any, seconds, None, current=True):
            await self._send(link, wire.STATUS, track=False)
            status = await self._reply(link, _any, seconds, None, current=True)
        if status is None:
            link.doubtful = True
            raise BedCommandTimedOutError
        return status

    @property
    def requires_connection_reset(self) -> bool:
        return (
            self._link is not None
            and self._link.doubtful
            and not _POWER_COMMANDS.get(self._coordinator)
        )

    @contextmanager
    def _keep_link(self) -> Generator[None]:
        """Power needs no trusted reply. Off uses the link there is instead of a new one."""
        _POWER_COMMANDS[self._coordinator] = _POWER_COMMANDS.get(self._coordinator, 0) + 1
        try:
            yield
        finally:
            _POWER_COMMANDS[self._coordinator] -= 1

    async def _change(
        self,
        link: _Link,
        frame: bytes,
        accept: Callable[[Status], bool],
        cancel: asyncio.Event | None = None,
    ) -> Status:
        """Send ``frame`` once, then wait until the topper reports what it does."""
        await self._send(link, frame, cancel=cancel)
        # The topper may answer the key itself. Otherwise its status tells.
        status = await self._reply(link, accept, app.WRITE_GAP, cancel) or await self._ask(
            link, accept, cancel
        )
        if status is None:
            raise failed("ghostbed_topper_unconfirmed")
        return status

    @property
    def diagnostic_poll_interval(self) -> float:
        return app.POLL_SECONDS

    async def async_refresh_diagnostics(self) -> None:
        """A user command interrupts this. Anything else that fails leaves nothing known."""
        link = self._ready()
        try:
            answered = await self._ask(link)
        except (BleakError, TimeoutError):
            self._forget_state()
            raise
        if answered is None:
            self._forget_state()

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        """The topper keeps its clock in UTC."""
        await self._send(self._ready(), wire.clock(dt_util.utcnow()))

    # --- Controls ---------------------------------------------------------

    async def set_power(self, on: bool) -> None:
        link = self._ready()
        if on:
            if not (await self._status(link)).power:
                await self._change(link, wire.key(Key.ON), lambda status: status.power)
            return
        # Turning off needs no status first: this key can only turn off.
        await self._change(link, wire.key(Key.OFF), lambda status: not status.power)

    async def _step(
        self,
        key: Key,
        read: Callable[[Status], int],
        target: int,
        presses: int,
        *,
        program: bool = False,
    ) -> None:
        """Press ``key`` until ``read`` gives ``target``. Only a reported change earns a new press.

        One press is a toggle.
        """
        link = self._ready()
        status = await (self._current_status if presses == 1 else self._status)(link)
        for _ in range(presses):
            before = read(status)
            if before == target:
                return
            self._require_on(status)
            if program and not status.mode:
                raise invalid("ghostbed_topper_no_program")
            status = await self._change(
                link, wire.key(key), lambda reported, before=before: read(reported) != before
            )
        if read(status) != target:
            raise failed("ghostbed_topper_unconfirmed")

    @staticmethod
    def _require_on(status: Status) -> None:
        """The app takes no key but Power while the topper is off."""
        if not status.power:
            raise invalid("ghostbed_topper_off")

    async def set_paused(self, on: bool) -> None:
        await self._step(Key.PAUSE, lambda status: status.paused, on, 1)

    async def set_heating(self, on: bool) -> None:
        """One press at most. A lost press is reported, never made up for."""
        await self._step(Key.HEATING, lambda status: status.heating, on, 1)

    async def set_vibration(self, level: float) -> None:
        await self._step(
            Key.VIBRATION,
            lambda status: status.vibration,
            int(level),
            app.presses(len(app.VIBRATION)),
        )

    async def set_intensity(self, level: float) -> None:
        await self._step(
            Key.INTENSITY,
            lambda status: status.intensity,
            int(level),
            app.presses(len(app.INTENSITY)),
            program=True,
        )

    async def set_program(self, name: str) -> None:
        """Pressing the running program again has no known effect, so nothing is sent."""
        key, mode = app.PROGRAMS[name]
        link = self._ready()
        status = await self._status(link)
        self._require_on(status)
        if status.mode != mode:
            await self._change(link, wire.key(key), lambda reported: reported.mode == mode)

    async def start(
        self, name: str, *, vibration: int, heating: bool, intensity: int, minutes: int
    ) -> None:
        """Turn on and run a program with the settings the user gave, in one frame."""
        settings = (vibration, heating, app.PROGRAMS[name][1], intensity, app.timer_value(minutes))
        wanted = Status(*settings, paused=False, power=True)
        await self._change(
            self._ready(),
            wire.start(*settings),
            lambda status: replace(status, celsius=None) == wanted,
        )

    async def stop_all(self) -> None:
        """End a program as the app's Stop does: with the power, and so with the heat."""
        await self._change(
            self._ready(), wire.key(Key.OFF), lambda status: not status.power, asyncio.Event()
        )

    @property
    def supports_stop_all(self) -> bool:
        return True

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def auto_enable_massage(self) -> bool:
        return True

    @property
    def supports_massage_timer(self) -> bool:
        return True

    @property
    def massage_timer_options(self) -> list[int]:
        return list(app.TIMER.values())

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False

    async def set_massage_timer(self, minutes: int) -> None:
        await self._step(
            Key.TIMER,
            lambda status: status.time,
            app.timer_value(minutes),
            app.presses(len(app.TIMER)),
            program=True,
        )

    # --- Entities ---------------------------------------------------------

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return (
            ControllerSwitchSpec(
                POWER,
                POWER,
                lambda ctrl, on: _live(ctrl).set_power(on),
                POWER,
                icon="mdi:power",
                command_admission=self._keep_link,
                card=CARD_MASSAGE,
            ),
            ControllerSwitchSpec(
                PAUSED,
                PAUSED,
                lambda ctrl, on: _live(ctrl).set_paused(on),
                PAUSED,
                icon="mdi:pause",
                card=CARD_MASSAGE,
            ),
            ControllerSwitchSpec(
                HEATING,
                HEATING,
                lambda ctrl, on: _live(ctrl).set_heating(on),
                HEATING,
                icon="mdi:radiator",
                card=CARD_CLIMATE,
            ),
        )

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return (
            ControllerNumberSpec(
                VIBRATION,
                VIBRATION,
                VIBRATION,
                app.VIBRATION[0],
                app.VIBRATION[-1],
                1,
                lambda ctrl, level: _live(ctrl).set_vibration(level),
                card=CARD_MASSAGE,
            ),
            ControllerNumberSpec(
                INTENSITY,
                INTENSITY,
                INTENSITY,
                app.INTENSITY[0],
                app.INTENSITY[-1],
                1,
                lambda ctrl, level: _live(ctrl).set_intensity(level),
                card=CARD_MASSAGE,
            ),
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return (
            ControllerSelectSpec(
                PROGRAM,
                PROGRAM,
                PROGRAM,
                tuple(app.PROGRAMS),
                lambda ctrl, name: _live(ctrl).set_program(name),
                card=CARD_MASSAGE,
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec(
                TEMPERATURE,
                TEMPERATURE,
                TEMPERATURE,
                "mdi:thermometer",
                native_unit_of_measurement=UnitOfTemperature.CELSIUS,
                entity_registry_enabled_default=True,
                suggested_display_precision=1,
                card=CARD_CLIMATE,
                state_class=SensorStateClass.MEASUREMENT,
                entity_category=None,
                device_class=SensorDeviceClass.TEMPERATURE,
            ),
        )
