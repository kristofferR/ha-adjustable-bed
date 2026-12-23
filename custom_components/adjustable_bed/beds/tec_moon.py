"""TEC MOON and Shindo massage mattresses: one unit, one link, state from STATUS.

Most keys toggle or step, so every control reads the unit's state first, sends
the keys that lead to the wanted state and checks each reply.
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Any, Final

from bleak.exc import BleakError
from homeassistant.exceptions import ServiceValidationError

from ..card import CARD_CLIMATE, CARD_MASSAGE
from ..codec import tec_moon as wire
from ..command_scheduler import note_write_not_counted
from ..controller_state import StateKey, StateUpdate
from ..diagnostic_payloads import format_payload
from ..errors import BedNotConnectedError, failed, invalid
from ..profiles.tec_moon import (
    CONF_TEC_MOON_UNIT_ID,
    PROGRAM_NAMES,
    PROGRAMS,
    TEC_MOON,
    TecMoonProfile,
)
from ..state_keys import HEAT_LEVEL
from .base import BedController, ProfileExecution, require_controller
from .cancellation import cancellable
from .catalog_buttons import massage_button
from .entity_specs import (
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext

MASSAGE: Final = StateKey[bool | None]("tec_moon_massage")
PROGRAM: Final = StateKey[str | None]("tec_moon_program")
INTENSITY: Final = StateKey[int | None]("tec_moon_intensity")
SPEED: Final = StateKey[int | None]("tec_moon_speed")
ZONE_ON: Final = {n: StateKey[bool | None](f"tec_moon_zone_{n}") for n in wire.ZONES}
ZONE_LEVEL: Final = {n: StateKey[int | None](f"tec_moon_zone_{n}_level") for n in wire.ZONES}
_OFF: Final = "off"
_HEAT: Final = (_OFF, "low", "high")
# More presses than any setting needs.
_MAX_PRESSES: Final = 10


class _Replies:
    """Match replies to requests in order.

    The unit answers every frame. A request that stopped waiting keeps its
    place, so the next one never takes the older reply for its own.
    """

    def __init__(self) -> None:
        self._owed: deque[tuple[asyncio.Future[wire.Reply], type]] = deque()

    def expect(self, reply_type: type) -> asyncio.Future[wire.Reply]:
        waiting: asyncio.Future[wire.Reply] = asyncio.get_running_loop().create_future()
        self._owed.append((waiting, reply_type))
        return waiting

    def receive(self, reply: wire.Reply) -> None:
        for owed in self._owed:
            if isinstance(reply, (owed[1], wire.Refused)):
                self._owed.remove(owed)
                if not owed[0].done():
                    owed[0].set_result(reply)
                return

    def close(self) -> None:
        """Fail every wait: the link is gone."""
        while self._owed:
            waiting, _ = self._owed.popleft()
            if not waiting.done():
                waiting.set_exception(BedNotConnectedError())
                # Nobody may be waiting any more.
                waiting.exception()


@dataclass(slots=True)
class _Link:
    client: BleakClient
    writer: BleakGATTCharacteristic
    notifier: BleakGATTCharacteristic
    replies: _Replies = field(default_factory=_Replies)
    ready: bool = False


def select_link(client: BleakClient, address: str) -> _Link:
    """Require the unit's control service on the selected address."""
    if not client.is_connected or client.address.casefold() != address.casefold():
        raise BedNotConnectedError("tec_moon_unit")
    group = client.services.get_service(wire.SERVICE)
    writer = group.get_characteristic(wire.WRITE) if group else None
    notifier = group.get_characteristic(wire.NOTIFY) if group else None
    if (
        writer is None
        or notifier is None
        or "write" not in writer.properties
        or not {"notify", "indicate"}.intersection(notifier.properties)
    ):
        raise BedNotConnectedError("tec_moon_unit")
    return _Link(client, writer, notifier)


async def claim_unit(client: BleakClient, address: str, saved: object = None) -> str:
    """Return the id that opens this unit, asking for it if the saved one does not.

    The unit gives out its id only for a while after it gets power.
    """
    link = select_link(client, address)

    def received(_sender: BleakGATTCharacteristic, data: bytearray) -> None:
        if (reply := wire.parse(bytes(data))) is not None:
            link.replies.receive(reply)

    async def ask(frame: bytes, reply_type: type) -> wire.Reply:
        waiting = link.replies.expect(reply_type)
        await client.write_gatt_char(link.writer, frame, response=True)
        note_write_not_counted()
        async with asyncio.timeout(TEC_MOON.reply_s):
            return await waiting

    async def accepted(unit_id: str) -> bool:
        reply = await ask(wire.check_id(unit_id), wire.IdResult)
        return isinstance(reply, wire.IdResult) and reply.accepted

    await client.start_notify(link.notifier, received)
    try:
        if isinstance(saved, str) and wire.valid_id(saved) and await accepted(saved):
            return saved
        reply = await ask(wire.GET_ID, wire.UnitId)
        if isinstance(reply, wire.UnitId) and await accepted(reply.value):
            return reply.value
    except TimeoutError as err:
        raise BedNotConnectedError("tec_moon_pairing") from err
    finally:
        with suppress(BleakError, TimeoutError):
            await client.stop_notify(link.notifier)
    raise BedNotConnectedError("tec_moon_pairing")


def _bound(controller: BedController) -> TecMoonController:
    return require_controller(controller, TecMoonController)


async def _set_massage(controller: BedController, on: bool) -> None:
    await _bound(controller).set_massage(on)


async def _set_program(controller: BedController, name: str) -> None:
    await _bound(controller).set_program(name)


async def _set_heat(controller: BedController, name: str) -> None:
    await _bound(controller).set_heat(name)


async def _set_zone(controller: BedController, on: bool, *, number: int) -> None:
    await _bound(controller).set_zone(number, on)


async def _set_zone_level(controller: BedController, value: float, *, number: int) -> None:
    await _bound(controller).set_zone_level(number, int(value))


async def _set_level(controller: BedController, value: float, *, name: str) -> None:
    await _bound(controller).set_level(name, int(value))


async def _step(controller: BedController, *, name: str) -> None:
    await _bound(controller).step(name)


class TecMoonController(ProfileExecution[TecMoonProfile], BedController):
    """One mattress side. Every value shown comes from the unit's own report."""

    profile = TEC_MOON

    def __init__(self, coordinator: AdjustableBedCoordinator, unit_id: object) -> None:
        super().__init__(coordinator)
        self._unit_id = unit_id if isinstance(unit_id, str) and wire.valid_id(unit_id) else None
        self._link: _Link | None = None
        self._status: wire.Status | None = None
        self._version: wire.Version | None = None
        # The heat level last reported and when it first was.
        self._heat: tuple[int, float] | None = None
        self._reset = False

    # Capabilities

    @property
    def control_characteristic_uuid(self) -> str:
        return wire.WRITE

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def requires_connection_reset(self) -> bool:
        return self._reset

    @property
    def supports_motor_control(self) -> bool:
        return False

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return ()

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def supports_stop_all(self) -> bool:
        return False

    @property
    def memory_slot_count(self) -> int:
        return 0

    async def stop_all(self) -> None:
        """Nothing moves the bed. STOP only cancels a running setting."""

    async def _unsupported(self, memory_num: int = 0) -> None:
        raise NotImplementedError

    move_head_up = move_head_down = move_back_up = move_back_down = _unsupported
    move_legs_up = move_legs_down = move_feet_up = move_feet_down = _unsupported
    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = _unsupported
    preset_flat = preset_memory = program_memory = _unsupported

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        def running(controller: BedController) -> bool:
            status = _bound(controller)._status
            return status is None or status.zones is not None

        return (
            ControllerSwitchSpec(
                MASSAGE, MASSAGE, _set_massage, MASSAGE, cancel_running=False, card=CARD_MASSAGE
            ),
            *(
                ControllerSwitchSpec(
                    key,
                    "tec_moon_zone",
                    partial(_set_zone, number=number),
                    key,
                    available_fn=running,
                    cancel_running=False,
                    translation_placeholders={"zone": str(number)},
                    card=CARD_MASSAGE,
                )
                for number, key in ZONE_ON.items()
            ),
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return (
            ControllerSelectSpec(
                PROGRAM,
                PROGRAM,
                PROGRAM,
                (_OFF, *PROGRAMS),
                _set_program,
                cancel_running=False,
                card=CARD_MASSAGE,
            ),
            ControllerSelectSpec(
                HEAT_LEVEL,
                HEAT_LEVEL,
                HEAT_LEVEL,
                _HEAT,
                _set_heat,
                cancel_running=False,
                card=CARD_CLIMATE,
            ),
        )

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return (
            *(
                ControllerNumberSpec(
                    key,
                    key,
                    key,
                    1,
                    highest,
                    1,
                    partial(_set_level, name=name),
                    cancel_running=False,
                    card=CARD_MASSAGE,
                )
                for name, key, highest in (("intensity", INTENSITY, 5), ("speed", SPEED, 3))
            ),
            *(
                ControllerNumberSpec(
                    key,
                    key,
                    key,
                    0,
                    5,
                    1,
                    partial(_set_zone_level, number=number),
                    cancel_running=False,
                    card=CARD_MASSAGE,
                )
                for number, key in ZONE_LEVEL.items()
            ),
        )

    @property
    def unavailable_controller_entity_keys(self) -> tuple[str, ...]:
        """Levels the running program does not have."""
        status = self._status
        if status is None:
            return ()
        missing = [
            key
            for key, value in ((INTENSITY, status.intensity), (SPEED, status.speed))
            if value is None
        ]
        if status.program != wire.SELECT or status.zones is None:
            missing.extend(ZONE_LEVEL.values())
        return tuple(f"controller_number_{key}" for key in missing)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        """The remote's own steps, which also move every Detox zone at once."""
        return tuple(
            massage_button(
                f"tec_moon_{name}",
                label,
                partial(_step, name=key),
                cancel_movement=False,
            )
            for name, label, key in (
                ("intensity_up", "Increase massage intensity", wire.INTENSITY_UP),
                ("intensity_down", "Decrease massage intensity", wire.INTENSITY_DOWN),
            )
        )

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        status, version = self._status, self._version
        return {
            "firmware": f"{version.major}.{version.minor}" if version else None,
            "alarm": status.alarm if status else None,
            "warnings": status.warnings if status else None,
        }

    def _format_command_trace_payload(self, command: bytes) -> dict[str, Any] | None:
        if self._unit_id is not None:
            command = command.replace(self._unit_id.encode(), b"REDACTED")
        return format_payload(command)

    # Connection

    def _ready_link(self) -> _Link:
        link = self._link
        if link is None or self._reset or not self._is_current(link):
            raise BedNotConnectedError()
        return link

    def _is_current(self, link: _Link) -> bool:
        return self._link is link and self.client is link.client and link.client.is_connected

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        """Subscribe and identify, as the apps do before any other command."""
        if (link := self._link) is not None and link.ready and self._is_current(link):
            return
        self.on_disconnect()
        client = self.client
        if client is None:
            raise BedNotConnectedError()
        if self._unit_id is None:
            raise BedNotConnectedError("tec_moon_id_refused")
        link = self._link = select_link(client, self._coordinator.address)
        try:
            async with self.ble_lock:
                await client.start_notify(link.notifier, partial(self._received, link))
            result = await self._ask(wire.check_id(self._unit_id), wire.IdResult)
            if not isinstance(result, wire.IdResult) or not result.accepted:
                raise BedNotConnectedError("tec_moon_id_refused")
            version = await self._ask(wire.VERSION, wire.Version)
            self._version = version if isinstance(version, wire.Version) else None
            await self._read()
        except BaseException:
            if self._link is link:
                self.on_disconnect()
            raise
        link.ready = True

    async def stop_notify(self) -> None:
        link = self._link
        owned = link is not None and self._is_current(link)
        self.on_disconnect()
        if owned and link is not None:
            async with self.ble_lock:
                await link.client.stop_notify(link.notifier)

    def on_disconnect(self) -> None:
        link, self._link = self._link, None
        if link is not None:
            link.replies.close()
        self._version = None
        self._reset = False
        self._forget_state()

    def _received(self, link: _Link, sender: BleakGATTCharacteristic, data: bytearray) -> None:
        if self._reset or not self._is_current(link):
            return
        packet = bytes(data)
        if not wire.private(packet):
            self.forward_raw_notification(sender.uuid, packet, log_payload=False)
        if (reply := wire.parse(packet)) is None:
            return
        if isinstance(reply, wire.Status):
            self._publish(reply)
        link.replies.receive(reply)

    @property
    def diagnostic_poll_interval(self) -> float:
        return TEC_MOON.poll_s

    async def async_refresh_diagnostics(self) -> None:
        await self._read()

    async def _send(
        self,
        frame: bytes,
        reply_type: type,
        *,
        command: bool = False,
        cancel: asyncio.Event | None = None,
        undo: bytes | None = None,
    ) -> asyncio.Future[wire.Reply]:
        """Send one frame and return the reply it is owed.

        A failed write may still have arrived. ``undo`` then goes out before the
        link is dropped.
        """
        link = self._ready_link()
        waiting: asyncio.Future[wire.Reply] | None = None

        def submitted() -> None:
            nonlocal waiting
            waiting = link.replies.expect(reply_type)

        try:
            await self._write_gatt_with_retry(
                wire.WRITE,
                frame,
                response=True,
                characteristic=link.writer,
                expected_client=link.client,
                cancel_event=cancel,
                track_command_write=command,
                settle_write=True,
                write_timeout=TEC_MOON.reply_s,
                on_submit=submitted,
            )
        except (BleakError, TimeoutError) as err:
            if waiting is not None:
                # Even if this is cancelled, nothing may use the session again.
                self._reset = True
                if undo is not None:
                    with suppress(BleakError, ConnectionError, TimeoutError):
                        await self._write_gatt_with_retry(
                            wire.WRITE,
                            undo,
                            characteristic=link.writer,
                            expected_client=link.client,
                            cancel_event=asyncio.Event(),
                            track_command_write=False,
                            settle_write=True,
                            write_timeout=TEC_MOON.reply_s,
                        )
                # Its reply may never come, so no later request may wait behind it.
                error = await self._silent(link)
                if isinstance(err, TimeoutError):
                    raise error from err
            raise
        if waiting is None:
            # STOP came before the frame left.
            raise asyncio.CancelledError
        return waiting

    async def _ask(
        self,
        frame: bytes,
        reply_type: type,
        *,
        command: bool = False,
        cancel: asyncio.Event | None = None,
    ) -> wire.Reply:
        """Send one frame and wait for its reply."""
        link = self._ready_link()
        waiting = await self._send(frame, reply_type, command=command, cancel=cancel)

        async def reply() -> wire.Reply:
            async with asyncio.timeout(TEC_MOON.reply_s):
                return await asyncio.shield(waiting)

        try:
            return await cancellable(reply(), cancel or self._coordinator.cancel_command)
        except TimeoutError as err:
            raise await self._silent(link) from err

    async def _silent(self, link: _Link) -> BedNotConnectedError:
        """Drop a link that stopped answering, as the apps do."""
        self._reset = True
        self._forget_state()
        with suppress(BleakError, TimeoutError):
            await link.client.disconnect()
        return BedNotConnectedError("tec_moon_no_reply")

    # State

    def _publish(self, status: wire.Status) -> None:
        self._status = status
        if self._heat is None or self._heat[0] != status.heat:
            self._heat = status.heat, asyncio.get_running_loop().time()
        zones = status.zones
        detox = status.program == wire.SELECT
        self.forward_controller_state_updates(
            MASSAGE(status.program is not None),
            PROGRAM(_OFF if status.program is None else PROGRAM_NAMES.get(status.program)),
            INTENSITY(status.intensity),
            SPEED(status.speed),
            HEAT_LEVEL(_HEAT[status.heat]),
            *(ZONE_ON[n](bool(zones[n - 1]) if zones else None) for n in wire.ZONES),
            *(ZONE_LEVEL[n](zones[n - 1] if zones and detox else None) for n in wire.ZONES),
        )

    def _forget_state(self) -> None:
        self._status = self._heat = None
        keys = (MASSAGE, PROGRAM, INTENSITY, SPEED, HEAT_LEVEL, *ZONE_ON.values(), *ZONE_LEVEL.values())
        self.forward_controller_state_updates(*(StateUpdate(key, None) for key in keys))

    async def _read(self) -> wire.Status:
        return self._as_status(await self._ask(wire.STATUS, wire.Status))

    @staticmethod
    def _as_status(reply: wire.Reply) -> wire.Status:
        if not isinstance(reply, wire.Status):
            raise failed("tec_moon_refused")
        return reply

    async def press(self, name: str, *, cancel: asyncio.Event | None = None) -> wire.Status:
        """Press one remote key and return the state it led to."""
        return self._as_status(
            await self._ask(wire.key(name), wire.Status, command=True, cancel=cancel)
        )

    async def _press_until(
        self,
        reached: Callable[[wire.Status], bool],
        next_key: Callable[[wire.Status], str],
    ) -> None:
        """Press the key each state calls for until the unit reports the wanted one."""
        status = await self._read()
        for _ in range(_MAX_PRESSES):
            if reached(status):
                return
            before = status
            status = await self.press(next_key(status))
            if status == before:
                break
        if not reached(status):
            raise failed("tec_moon_unconfirmed")

    # Massage

    async def set_massage(self, on: bool) -> None:
        """The power key toggles, so only press it when the state differs."""
        await self._press_until(
            lambda status: (status.program is not None) == on, lambda _status: wire.ONOFF
        )

    async def set_program(self, name: str) -> None:
        if name == _OFF:
            await self.set_massage(False)
            return
        program = PROGRAMS.get(name)
        if program is None:
            raise invalid("option_unavailable")
        await self._press_until(
            lambda status: status.program == program,
            lambda status: wire.program(program, hold=status.program is None),
        )

    @staticmethod
    def _no_level(status: wire.Status) -> ServiceValidationError:
        return invalid("tec_moon_massage_off" if status.program is None else "tec_moon_no_level")

    async def step(self, name: str) -> None:
        if (await self._read()).program is None:
            raise invalid("tec_moon_massage_off")
        await self.press(name)

    async def set_level(self, name: str, target: int) -> None:
        up, down = (
            (wire.INTENSITY_UP, wire.INTENSITY_DOWN)
            if name == "intensity"
            else (wire.SPEED_UP, wire.SPEED_DOWN)
        )

        def level(status: wire.Status) -> int:
            value = status.intensity if name == "intensity" else status.speed
            if value is None:
                raise self._no_level(status)
            return value

        await self._press_until(
            lambda status: level(status) == target,
            lambda status: up if level(status) < target else down,
        )

    async def set_zone(self, number: int, on: bool) -> None:
        def reached(status: wire.Status) -> bool:
            # Switching off the last zone ends the massage.
            return bool(status.zones and status.zones[number - 1]) == on

        def next_key(status: wire.Status) -> str:
            if status.zones is None:
                raise invalid("tec_moon_massage_off")
            return wire.zone(number, hold=not on and status.program == wire.SELECT)

        await self._press_until(reached, next_key)

    async def set_zone_level(self, number: int, target: int) -> None:
        def level(status: wire.Status) -> int:
            if status.program != wire.SELECT or status.zones is None:
                if status.program is None and not target:
                    return 0
                raise self._no_level(status)
            return status.zones[number - 1]

        def next_key(status: wire.Status) -> str:
            current = level(status)
            if current < target:
                return wire.zone(number, hold=False)
            others = [n for n, zone in enumerate(status.zones or (), 1) if zone and n != number]
            if target and not others:
                # At zero the only running zone would end the massage. This key
                # lowers the strongest zone, which is then this one.
                return wire.INTENSITY_DOWN
            return wire.zone(number, hold=True)

        await self._press_until(lambda status: level(status) == target, next_key)

    # Heat

    async def _pause(self, seconds: float) -> None:
        await cancellable(asyncio.sleep(seconds), self._coordinator.cancel_command)

    async def _wait_heat(self) -> None:
        """Let the last heat change finish: a unit starting or stopping ignores keys."""
        if self._heat is None:
            raise BedNotConnectedError()
        since = asyncio.get_running_loop().time() - self._heat[1]
        if since < TEC_MOON.heat_settle_s:
            await self._pause(TEC_MOON.heat_settle_s - since)

    async def _start_heat(self) -> int:
        """Start heat and return its level once the start-up report is over."""
        await self._wait_heat()
        if self._status is None or self._status.heat:
            raise failed("tec_moon_unconfirmed")
        await self.press(wire.HEAT_STEP)
        await self._pause(TEC_MOON.heat_settle_s)
        return (await self._read()).heat

    async def _forget_heat_level(self) -> None:
        """Make low the level heat starts at. Off, the unit takes that only while starting.

        The switch-off must land before the heater does, so it never waits for
        a slow reply to the start.
        """
        # Off already, the unit ignores the key.
        deadline = asyncio.get_running_loop().time() + TEC_MOON.heat_reset_s
        async with self.releasing(lambda: self.press(wire.HEAT_OFF, cancel=asyncio.Event())):
            started = await self._send(
                wire.key(wire.HEAT_STEP),
                wire.Status,
                command=True,
                undo=wire.key(wire.HEAT_OFF),
            )
            with suppress(TimeoutError):
                async with asyncio.timeout_at(deadline):
                    await asyncio.shield(started)

    async def set_heat(self, name: str) -> None:
        """Lead the single heat key to one level.

        It starts heat at a level the unit remembers and reports as low for the
        first second, then steps low, high, off.
        """
        target = _HEAT.index(name)
        heat = (await self._read()).heat
        if heat == 1 and target:
            await self._wait_heat()
            heat = (await self._read()).heat
        if heat == target:
            return
        if not target:
            heat = (await self.press(wire.HEAT_OFF)).heat
        elif target == 1:
            if heat:
                await self.press(wire.HEAT_OFF)
            else:
                await self._wait_heat()
                await self._forget_heat_level()
            heat = await self._start_heat()
        else:
            if not heat:
                heat = await self._start_heat()
            if heat == 1:
                heat = (await self.press(wire.HEAT_STEP)).heat
        if heat != target:
            raise failed("tec_moon_unconfirmed")


async def build_controller(ctx: BuildContext) -> TecMoonController:
    return TecMoonController(ctx.coordinator, ctx.data.get(CONF_TEC_MOON_UNIT_ID))
