"""Sofasis motorised sofas, recliners and bars, one motor per unit."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from itertools import count
from typing import TYPE_CHECKING, Any, Final

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.exc import BleakError

from ..app_session import app_session
from ..ble_auth import is_ble_authentication_error
from ..codec import sofasis as codec
from ..command_scheduler import note_frame_skipped
from ..const import BED_TYPE_SOFASIS_HOME
from ..controller_state import StateKey, StateUpdate
from ..diagnostic_payloads import format_payload
from ..errors import BedNotConnectedError, failed, invalid
from ..execution import ExecutionCapabilities
from ..profiles import sofasis as app
from .base import BedController, require_controller
from .builder import BuildContext
from .entity_specs import ControllerMotorHoldSpec, ControllerStateSensorSpec, MotorControlSpec
from .lifecycle import CapabilitySnapshotPolicy

if TYPE_CHECKING:
    from homeassistant.exceptions import HomeAssistantError

    from ..coordinator import AdjustableBedCoordinator
    from .lifecycle import ControllerSession

FIRMWARE: Final = StateKey[str | None]("sofasis_firmware")

_LOGGER = logging.getLogger(__name__)
_WRITE_TIMEOUT: Final = 5.0
_MOTION: Final[dict[object, str]] = {"FWD": "opening", "REV": "closing"}
_CONTROLS: Final[dict[str, codec.Direction]] = {"open": "FWD", "close": "REV"}
# Why the main unit refused a start, and why a motor stopped by itself. The apps
# show the remaining reasons as an ordinary stop.
_BUSY_HANDSET: Final = frozenset({"HANDSET", "LOCKED", "CONSUME"})
_FAULTS: Final = {
    "JAM": "sofasis_jam",
    "LIMIT_STALL": "sofasis_jam",
    "OVER_CURRENT": "sofasis_overcurrent",
    "NO_CURRENT": "sofasis_no_current",
    "DUTY_BUDGET": "sofasis_duty_limit",
    "DRIVER_FAULT": "sofasis_driver_fault",
}


def _online(key: str) -> StateKey[bool | None]:
    return StateKey(f"sofasis_{key}_online")


def _motion(key: str) -> StateKey[str | None]:
    return StateKey(f"sofasis_{key}_motion")


def _closed(key: str) -> StateKey[bool | None]:
    return StateKey(f"sofasis_{key}_closed")


def _is_closed(end: codec.Direction | None) -> bool | None:
    return None if end is None else end == "REV"


@dataclass(slots=True)
class _Shared:
    """What outlives one connection and its controller."""

    # The apps count up for as long as they run, across connections.
    numbers: count[int] = field(default_factory=lambda: count(1))
    # Units started here whose stop is not confirmed. None is the main unit.
    running: set[str | None] = field(default_factory=set)


@dataclass(slots=True)
class _Run:
    """The movement this controller is making."""

    key: str
    direction: codec.Direction
    started: float | None = None
    acknowledged: float | None = None
    # A reply shows that the start reached the unit, however late it came.
    arrived: bool = False
    ended: asyncio.Event = field(default_factory=asyncio.Event)
    # The motor itself reported that it stopped.
    stopped: bool = False
    error: HomeAssistantError | None = None

    def awaits_reply(self, now: float) -> bool:
        return self.acknowledged is None and (
            self.started is None or now - self.started < app.ACK_WINDOW_S
        )

    def is_stale(self, reply: codec.Status, now: float) -> bool:
        """Whether a stop report belongs to the movement before this one.

        No motor ran longer than since its start was sent. The apps count from the
        acknowledgement, which can arrive late and make a movement's own report look old.
        """
        if self.started is None or (self.awaits_reply(now) and reply.end != self.direction):
            return True
        return (
            reply.run_ms is not None
            and reply.run_ms > (now - self.started) * 1000 + app.RUN_TOLERANCE_MS
        )


class SofasisController(BedController):
    """The main unit moves its own motor and relays commands to the additional units."""

    def __init__(
        self, coordinator: AdjustableBedCoordinator, snapshot: Mapping[str, object] | None = None
    ) -> None:
        super().__init__(coordinator)
        # Every additional unit ever listed, so its number and entity never change hands.
        self._units = app.stored_units(snapshot)
        self._keys = {mac: app.unit_key(mac) for mac in self._units}
        self._rows: dict[str, codec.Unit] = {}
        self._main_mac: str | None = None
        self._list = codec.UnitList()
        self._listed = asyncio.Event()
        # Set once. Each connection has its own controller.
        self._link_lost = asyncio.Event()
        self._session: ControllerSession | None = None
        self._subscribed: list[BleakGATTCharacteristic] = []
        self._run: _Run | None = None
        shared = app_session(coordinator.hass, coordinator.address, BED_TYPE_SOFASIS_HOME, _Shared)
        self._numbers, self._running = shared.numbers, shared.running

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.COMMAND

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def has_dynamic_controller_entities(self) -> bool:
        return True

    @property
    def capability_snapshot_policy(self) -> CapabilitySnapshotPolicy:
        return CapabilitySnapshotPolicy(deferred_reload=True)

    def capability_snapshot(self) -> dict[str, object]:
        return {app.CONF_UNITS: list(self._units)} if self._units else {}

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "additional_units": len(self._units),
            "listed_units": len(self._rows),
            "senses_current": [row.senses_current for row in self._rows.values()],
        }

    @property
    def diagnostic_read_exclusions(self) -> frozenset[str]:
        return codec.PRIVATE

    # Startup

    def _characteristic(self, uuid: str) -> BleakGATTCharacteristic | None:
        client = self.client
        service = client.services.get_service(codec.SERVICE) if client and client.services else None
        return service.get_characteristic(uuid) if service else None

    async def async_on_connect(self, session: ControllerSession) -> None:
        """Read the main unit's information, subscribe and ask for the unit list, as the apps do."""
        self._session = session
        if self._characteristic(codec.COMMAND) is None:
            raise BedNotConnectedError("sofasis_service_missing")
        client = self.client
        info = self._characteristic(codec.INFO)
        if client is not None and info is not None and "read" in info.properties:
            try:
                async with self._ble_lock:
                    data = await client.read_gatt_char(info)
            except BleakError:
                # Only the newer app reads it, and it is not needed for control.
                _LOGGER.debug("Could not read the main unit's information", exc_info=True)
            else:
                record = codec.parse_info(bytes(data))
                self._main_mac = record.mac
                self.forward_controller_state_updates(FIRMWARE(record.firmware))
        await session.async_start_notify()
        await self._request_list()

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if self._subscribed:
            return
        client = self.client
        if client is None:
            raise BedNotConnectedError
        for uuid, receive in ((codec.UNITS, self._receive_list), (codec.STATUS, self._receive_status)):
            char = self._characteristic(uuid)
            if char is None:
                raise BedNotConnectedError("sofasis_service_missing")
            async with self._ble_lock:
                await client.start_notify(char, partial(self._received, client, uuid, receive))
            self._subscribed.append(char)

    async def stop_notify(self) -> None:
        client, subscribed = self.client, self._subscribed
        self._subscribed = []
        if client is not None and client.is_connected:
            for char in subscribed:
                async with self._ble_lock:
                    await client.stop_notify(char)

    def on_disconnect(self) -> None:
        self._link_lost.set()
        self._subscribed = []
        updates: list[StateUpdate] = []
        for key in (app.MAIN, *self._keys.values()):
            updates += (_motion(key)(None), _closed(key)(None))
        # A unit that was offline may have come back. One that left the list has not.
        updates += (_online(self._keys[mac])(None) for mac in self._units if mac in self._rows)
        self.forward_controller_state_updates(*updates)

    # Unit list and status

    def _received(
        self, client: BleakClient, uuid: str, receive: Callable[[bytes], None],
        _sender: BleakGATTCharacteristic, data: bytearray,
    ) -> None:
        if client is not self.client or self._link_lost.is_set():
            return
        self.forward_raw_notification(uuid, bytes(data), log_payload=False)
        receive(bytes(data))

    def _receive_list(self, data: bytes) -> None:
        if (units := self._list.feed(data)) is None:
            return
        self._rows = {}
        updates: list[StateUpdate] = []
        for unit in units:
            if unit.main:
                self._main_mac = unit.mac
            elif unit.mac not in self._keys:
                self._units.append(unit.mac)
                self._keys[unit.mac] = app.unit_key(unit.mac)
            self._rows[unit.mac] = unit
            if (key := self._key(unit.mac)) is None:
                continue
            updates += (
                _motion(key)(_MOTION.get(unit.moving, "stopped")),
                _closed(key)(None if unit.moving else _is_closed(unit.end)),
            )
            if not unit.main:
                updates.append(_online(key)(unit.online))
        updates += (
            _online(self._keys[mac])(False) for mac in self._units if mac not in self._rows
        )
        self._listed.set()
        if self._session is not None:
            self._session.persist_capability_snapshot()
        self.forward_controller_state_updates(*updates)

    def _key(self, mac: str) -> str | None:
        if (key := self._keys.get(mac)) is not None:
            return key
        return app.MAIN if self._main_mac in (None, mac) else None

    def _receive_status(self, data: bytes) -> None:
        reply = codec.parse_status(data)
        if reply is None or (key := self._key(reply.mac)) is None:
            return
        run = self._run if self._run is not None and self._run.key == key else None
        now = asyncio.get_running_loop().time()
        if reply.event == "ACK":
            self._acknowledged(key, reply, run, now)
        elif reply.event == "MOTOR_DONE":
            self._stopped(key, reply, run, now)
        elif reply.event == "STATE" and reply.online is not None and (
            key != app.MAIN and reply.mac in self._rows
        ):
            self.forward_controller_state_updates(_online(key)(reply.online))

    def _acknowledged(self, key: str, reply: codec.Status, run: _Run | None, now: float) -> None:
        if reply.status not in (None, "ACCEPTED"):
            if run is not None and run.awaits_reply(now):
                run.error = failed(
                    "sofasis_refused" if reply.status != "REJECTED_BUSY"
                    else "sofasis_handset" if reply.busy in _BUSY_HANDSET
                    else "sofasis_busy"
                )
                run.arrived = True
                run.ended.set()
            return
        if run is not None:
            if reply.relay not in (None, run.direction):
                return  # The late answer to the STOP before this start.
            run.arrived = run.arrived or reply.relay == run.direction or run.awaits_reply(now)
            if run.awaits_reply(now):
                run.acknowledged = now
        if reply.relay is not None:
            motion = _MOTION.get(reply.relay, "stopped")
            updates = [_motion(key)(motion)]
            if motion != "stopped":
                updates.append(_closed(key)(None))
            self.forward_controller_state_updates(*updates)

    def _stopped(self, key: str, reply: codec.Status, run: _Run | None, now: float) -> None:
        if run is not None:
            if run.is_stale(reply, now):
                return
            if (fault := _FAULTS.get(reply.reason or "")) is not None:
                run.error = failed(fault)
            run.stopped = run.arrived = True
            run.ended.set()
        elif reply.end is None and self._coordinator.controller_state.get(_motion(key)) == "stopped":
            return  # A repeated report says nothing new about where the motor rests.
        self._running.discard(None if key == app.MAIN else reply.mac)
        self.forward_controller_state_updates(
            _motion(key)("stopped"), _closed(key)(_is_closed(reply.end))
        )

    async def _request_list(self) -> None:
        self._list.reset()
        await self._write(codec.list_units(next(self._numbers)), asyncio.Event(), track=False)

    @property
    def diagnostic_poll_interval(self) -> float:
        return app.POLL_S

    async def async_refresh_diagnostics(self) -> None:
        await self._request_list()

    # Writes

    def _format_command_trace_payload(self, command: bytes) -> dict[str, Any] | None:
        for number, mac in enumerate(self._units, 2):
            command = command.replace(mac.encode(), f"UNIT {number}".encode())
        return format_payload(command)

    async def _write(
        self, frame: bytes, cancel: asyncio.Event, *,
        track: bool = True, on_submit: Callable[[], None] | None = None, run: _Run | None = None,
    ) -> None:
        """Write one frame on the present link. One failed write is repeated once, as the apps do.

        A start that ``run`` shows arrived is not repeated: it would move the motor again.
        """
        client = self.client
        if (char := self._characteristic(codec.COMMAND)) is None:
            raise BedNotConnectedError
        for last in (False, True):
            try:
                await self._write_gatt_with_retry(
                    codec.COMMAND, frame, cancel_event=cancel, characteristic=char,
                    response="write" in char.properties, expected_client=client,
                    settle_write=True, write_timeout=_WRITE_TIMEOUT,
                    track_command_write=track, on_submit=on_submit,
                )
                return
            except (BleakError, TimeoutError) as err:
                if is_ble_authentication_error(err) or self._link_lost.is_set():
                    raise
                if not last:
                    await asyncio.sleep(app.RETRY_S)
                if run is not None and run.arrived:
                    return
                if last:
                    raise

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        raise self.not_supported("raw writes")

    async def _stop_units(self, macs: Sequence[str | None], *, track: bool) -> None:
        """Send STOP to every unit, even when one of them fails."""
        error: Exception | None = None
        for mac in macs:
            try:
                await self._write(
                    codec.movement(next(self._numbers), "STOP", mac), asyncio.Event(), track=track
                )
            except (BleakError, OSError) as err:
                error = err
            else:
                self._running.discard(mac)
        if error is not None:
            raise error

    async def async_prepare_disconnect(self, client: BleakClient) -> None:
        """Try once more to stop a unit whose STOP failed, while the link is still open."""
        if self._running and client is self.client:
            await self._stop_units(tuple(self._running), track=False)

    async def _release(self, mac: str | None) -> None:
        """Stop a movement, on a new link if its own was lost.

        The motor runs until STOP, and nothing shows that a lost link ends it.
        """
        try:
            await self._stop_units((mac,), track=False)
            return
        except (BleakError, OSError):
            if (client := self.client) is not None and client.is_connected:
                raise
            _LOGGER.debug("Could not stop on the original link, reconnecting", exc_info=True)
        try:
            if not await self._coordinator.async_ensure_connected(reset_timer=False):
                raise BedNotConnectedError
            controller = self._coordinator.controller
            if controller is None:
                raise BedNotConnectedError
            await require_controller(controller, SofasisController)._stop_units((mac,), track=False)
        except (BleakError, OSError) as err:
            raise BedNotConnectedError("bed_stop_unconfirmed") from err

    # Movement

    def _mac_for(self, key: str) -> str | None:
        """The unit's address, or None for the main unit."""
        if key == app.MAIN:
            return None
        for mac, unit in self._keys.items():
            if unit == key:
                return mac
        raise self.not_supported(key)

    def _require_listed(self, key: str) -> None:
        """Refuse a unit the main unit no longer lists or reaches."""
        if not self._available(key):
            raise failed("sofasis_unit_unavailable")

    def _available(self, key: str) -> bool:
        return key == app.MAIN or self._coordinator.controller_state.get(_online(key)) is not False

    async def _wait(self, seconds: float, *events: asyncio.Event) -> None:
        """Wait for the first of these events, or for the time to pass."""
        waiting = [asyncio.create_task(event.wait()) for event in events]
        try:
            await asyncio.wait(
                waiting, timeout=max(0, seconds), return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            for task in waiting:
                task.cancel()

    async def _move(
        self, key: str, direction: codec.Direction, limit_ms: int, *,
        run_ms: int | None = None, held: bool = False,
    ) -> None:
        """Start one motor and end the movement with STOP, whatever ends it.

        The motor's own report of a stop ends it early. As in the apps, a run without
        a held button then needs no STOP. ``run_ms`` tells the unit how long to run.
        """
        self._require_listed(key)
        mac = self._mac_for(key)
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        run = _Run(key, direction)

        def submitted() -> None:
            if run.started is None:
                run.started = loop.time()
                self._running.add(mac)

        async def release() -> None:
            self._run = None
            if run.started is not None and (held or not run.stopped):
                await self._release(mac)

        self._run = run
        async with self.releasing(release):
            await self._write(
                codec.movement(next(self._numbers), direction, mac, run_ms), cancel,
                on_submit=submitted, run=run,
            )
            if run.started is not None:
                await self._wait(
                    run.started + min(limit_ms, app.MAX_RUN_MS) / 1000 - loop.time(),
                    cancel, self._link_lost, run.ended,
                )
                if self._link_lost.is_set():
                    raise BedNotConnectedError
        if run.error is not None:
            raise run.error

    async def _travel(self, key: str, direction: codec.Direction) -> None:
        """Open or close without a hold, as the apps do for a spoken "Open" or "Close"."""
        cancel = self._coordinator.cancel_command
        # The list says whether this unit notices the end of travel.
        await self._wait(app.LIST_REPLY_S, self._listed, cancel, self._link_lost)
        if cancel.is_set():
            note_frame_skipped()
            return
        mac = self._mac_for(key) or self._main_mac
        row = self._rows.get(mac) if mac is not None else None
        if row is not None and row.senses_current:
            await self._move(key, direction, app.MAX_RUN_MS)
        else:
            await self._run_for(key, direction, app.RUN_MS)

    async def _run_for(self, key: str, direction: codec.Direction, duration_ms: int) -> None:
        await self._move(key, direction, duration_ms + app.STOP_MARGIN_MS, run_ms=duration_ms)

    async def _timed_move(self, key: str, opens: bool, duration_ms: int) -> None:
        """Move for a set time. Under a hold lease the movement lasts as long as the lease."""
        direction: codec.Direction = "FWD" if opens else "REV"
        if (held_ms := self.leased_hold_ms(0)) > 0:
            await self._move(key, direction, held_ms, held=True)
        else:
            await self._run_for(key, direction, duration_ms)

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(f"{key}_{end}" for key in (app.MAIN, *self._keys.values()) for end in _CONTROLS)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported(control)
        if type(duration_ms) is not int or not 1 <= duration_ms <= app.MAX_RUN_MS:
            raise invalid("hold_lease_duration", min=1, max=app.MAX_RUN_MS)
        self._require_listed(control.rpartition("_")[0])

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        key, _, end = control.rpartition("_")
        await self._move(key, _CONTROLS[end], self.leased_hold_ms(duration_ms), held=True)

    async def stop_all(self) -> None:
        """Stop every unit the main unit may still have."""
        await self._stop_units(
            (None, *(mac for mac in self._units if not self._listed.is_set() or mac in self._rows)),
            track=True,
        )

    async def _stop_unit(self, key: str) -> None:
        await self._stop_units((self._mac_for(key),), track=True)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        def spec(key: str, number: int | None) -> MotorControlSpec:
            return MotorControlSpec(
                key, "sofasis_main_unit" if number is None else "sofasis_unit",
                lambda ctrl: _sofasis(ctrl)._travel(key, "FWD"),
                lambda ctrl: _sofasis(ctrl)._travel(key, "REV"),
                lambda ctrl: _sofasis(ctrl)._stop_unit(key),
                icon="mdi:sofa",
                translation_placeholders=None if number is None else {"number": str(number)},
                hold=ControllerMotorHoldSpec(f"{key}_open", f"{key}_close", press_hold_ms=None),
                timed_move_fn=lambda ctrl, opens, ms: _sofasis(ctrl)._timed_move(key, opens, ms),
                available_fn=lambda ctrl: _sofasis(ctrl)._available(key),
                motion_state=_motion(key),
                closed_state=_closed(key),
            )

        return (
            spec(app.MAIN, None),
            *(spec(self._keys[mac], number) for number, mac in enumerate(self._units, 2)),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec("sofasis_firmware", "sofasis_firmware", FIRMWARE, "mdi:chip"),
        )

    # The furniture has no bed sections, presets or saved positions.

    async def _no_section(self) -> None:
        raise self.not_supported("bed sections")

    move_head_up = move_head_down = move_head_stop = _no_section
    move_back_up = move_back_down = move_back_stop = _no_section
    move_legs_up = move_legs_down = move_legs_stop = _no_section
    move_feet_up = move_feet_down = move_feet_stop = _no_section

    @property
    def supports_preset_flat(self) -> bool:
        return False

    async def preset_flat(self) -> None:
        raise self.not_supported("a flat position")

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported(f"memory {memory_num}")

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported(f"memory {memory_num}")


def _sofasis(controller: BedController) -> SofasisController:
    return require_controller(controller, SofasisController)


async def build_controller(ctx: BuildContext) -> SofasisController:
    return SofasisController(ctx.coordinator, ctx.stored_capabilities(BED_TYPE_SOFASIS_HOME))
