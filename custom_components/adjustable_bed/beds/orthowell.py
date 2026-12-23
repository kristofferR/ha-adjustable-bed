"""Ortho-Well and OrthoWell Smart air mattresses: two chambers, one pump.

The pump moves one chamber at a time and stops by itself at its target. A move
keeps the command until the pump says it is done, so a STOP or a newer command
always ends it with the app's own frames.
"""

from __future__ import annotations

import asyncio
from abc import abstractmethod
from collections.abc import Callable, Mapping
from contextlib import suppress
from functools import partial
from typing import TYPE_CHECKING, Any, Final

from bleak.exc import BleakError
from homeassistant.components.binary_sensor import BinarySensorDeviceClass

from ..card import CARD_FIRMNESS
from ..codec import orthowell as wire
from ..codec.orthowell import SIDES, Report, Side
from ..command_scheduler import (
    current_command_context,
    note_frame_skipped,
)
from ..const import BED_TYPE_ORTHO_WELL
from ..controller_state import StateKey, StateUpdate
from ..errors import BedNotConnectedError, failed, invalid
from ..execution import LATCHED_HOLD_CEILING_MS, ExecutionCapabilities
from ..profiles import orthowell as profiles
from .aireloom_adapt.mattress import MattressController
from .base import BedController, require_controller
from .cancellation import attempt_all
from .catalog_buttons import EXTRA_KEY, Kind, catalog_button, save_button, unique_buttons
from .entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerNumberSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext
    from .lifecycle import ControllerSession

_WRITE_TIMEOUT: Final = 3.0
_ZONES: Final = ("shoulder", "pelvic", "left", "right")
TARGET: Final = {z: StateKey[int | None](f"orthowell_{z}_target") for z in _ZONES}
PRESSURE: Final = {z: StateKey[int | None](f"orthowell_{z}_pressure") for z in _ZONES}
MOVING: Final = StateKey[bool | None]("orthowell_moving")


async def _set(ctrl: BedController, value: float, *, side: Side) -> None:
    await require_controller(ctrl, AirMattress).move({side: int(value)})


async def _recall(ctrl: BedController, *, mode: str) -> None:
    await require_controller(ctrl, AirMattress).recall(mode)


async def _save(ctrl: BedController, *, mode: str) -> None:
    await require_controller(ctrl, AirMattress).save(mode)


async def _refresh(ctrl: BedController) -> None:
    await require_controller(ctrl, AirMattress).read()


async def _press(ctrl: BedController, *, control: str) -> None:
    await ctrl.hold_control(control, profiles.PRESS_MS)


class AirMattress(MattressController):
    """What both apps share: the link, the readings, the targets and the modes."""

    def __init__(self, coordinator: AdjustableBedCoordinator, app: profiles.App) -> None:
        super().__init__(coordinator)
        self.app = app
        self._modes = {key: mode.pressures for key, mode in app.modes.items()}
        self._link: BleakClient | None = None
        self._pressure: dict[Side, int] = {}
        self._moving: bool | None = None
        # Whether a report has arrived since the last query or move, and when.
        self._fresh = False
        self._read_at = 0.0
        # The chamber the pump works on, until it is done with it.
        self._active: Side | None = None
        # A move is running, and whether it has written to the pump.
        self._busy = self._started = False

    # These lines hold nothing private, so support bundles can show them.
    _format_command_trace_payload = BedController._format_command_trace_payload

    @property
    def control_characteristic_uuid(self) -> str:
        return wire.WRITE

    @property
    def report_characteristic(self) -> str:
        return wire.WRITE

    @property
    def supports_stop_all(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 0

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        return {"app": self.app.label, "modes": dict(self._modes)}

    # Modes live on the phone in both apps, and here in Home Assistant.

    @property
    def persisted_app_state(self) -> Mapping[str, object]:
        return {key: list(pair) for key, pair in self._modes.items()}

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        for key, mode in self.app.modes.items():
            pair = state.get(key)
            self._modes[key] = mode.pressures
            if (
                isinstance(pair, list)
                and len(pair) == 2
                and all(type(value) is int and 0 <= value <= wire.MAXIMUM for value in pair)
            ):
                self._modes[key] = (pair[0], pair[1])

    # Entities

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return tuple(
            ControllerNumberSpec(
                TARGET[zone],
                TARGET[zone],
                TARGET[zone],
                0,
                wire.MAXIMUM,
                1,
                partial(_set, side=side),
                # One chamber waits for the other, so a scene can set both.
                cancel_running=False,
                card=CARD_FIRMNESS,
            )
            for side, zone in self.app.zones.items()
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return tuple(
            ControllerStateSensorSpec(
                PRESSURE[zone],
                PRESSURE[zone],
                PRESSURE[zone],
                "mdi:gauge",
                entity_registry_enabled_default=True,
                entity_category=None,
                card=CARD_FIRMNESS,
            )
            for zone in self.app.zones.values()
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (
            ControllerStateBinarySensorSpec(
                MOVING,
                MOVING,
                MOVING,
                None,
                entity_registry_enabled_default=True,
                entity_category=None,
                card=CARD_FIRMNESS,
                device_class=BinarySensorDeviceClass.RUNNING,
            ),
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        modes = [
            button
            for key, mode in self.app.modes.items()
            for button in (
                catalog_button(
                    f"orthowell_{key}", mode.label, partial(_recall, mode=key), kind=Kind.PRESET
                ),
                save_button(
                    f"orthowell_save_{key}",
                    f"Save {mode.label.lower()}",
                    partial(_save, mode=key),
                    enforce_confirmation=True,
                    confirmed_press_fn=partial(_save, mode=key),
                ),
            )
        ]
        return unique_buttons(
            (
                *modes,
                ControllerButtonSpec(
                    "mattress_refresh",
                    "Refresh mattress",
                    _refresh,
                    translation_key="mattress_refresh",
                    diagnostic=True,
                    inspection=True,
                    cancel_movement=False,
                ),
            )
        )

    # The link

    def _is_current(self, link: BleakClient) -> bool:
        return self._link is link and self.client is link and link.is_connected

    def _live(self) -> BleakClient:
        link = self._link
        if link is None or not self._is_current(link):
            raise BedNotConnectedError
        return link

    def _characteristic(self, client: BleakClient, uuid: str) -> BleakGATTCharacteristic:
        service = client.services.get_service(wire.SERVICE)
        char = service.get_characteristic(uuid) if service else None
        if char is None:
            raise BedNotConnectedError("orthowell_receiver")
        return char

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        client = self.client
        if client is None or not client.is_connected:
            raise BedNotConnectedError
        self.on_disconnect()
        self._characteristic(client, wire.WRITE)
        reports = self._characteristic(client, self.report_characteristic)
        self._link, self._read_at = client, asyncio.get_running_loop().time()
        async with self.ble_lock:
            await client.start_notify(reports, partial(self._receive, client))

    async def async_after_connect(self, session: ControllerSession) -> None:
        """Both apps read the pressures as soon as they are connected."""
        await self._ask(self._live(), counted=False)

    async def stop_notify(self) -> None:
        link = self._link
        if link is None or not self._is_current(link):
            return
        self.on_disconnect()
        async with self.ble_lock:
            await link.stop_notify(self._characteristic(link, self.report_characteristic))

    def on_disconnect(self) -> None:
        self._link = None
        self._pressure.clear()
        self._moving = None
        self._fresh = self._busy = self._started = False
        self._active = None
        self.forward_controller_state_updates(
            MOVING(None),
            *(key[zone](None) for zone in self.app.zones.values() for key in (TARGET, PRESSURE)),
        )

    def _receive(self, link: BleakClient, _: BleakGATTCharacteristic, data: bytearray) -> None:
        if not self._is_current(link):
            return
        self.forward_raw_notification(self.report_characteristic, bytes(data))
        for report in self.reports(bytes(data)):
            self._pressure.update(report.pressure)
            self._moving = report.moving
            self._fresh, self._read_at = True, asyncio.get_running_loop().time()
            self._publish()

    @abstractmethod
    def reports(self, data: bytes) -> list[Report]:
        """The reports this notification completes."""

    def _publish(self) -> None:
        """A chamber's target follows its pressure whenever nothing moves."""
        updates: list[StateUpdate] = [MOVING(self._moving)]
        for side, value in self._pressure.items():
            zone = self.app.zones[side]
            updates.append(PRESSURE[zone](value))
            if not self._busy and self._moving is False:
                updates.append(TARGET[zone](wire.limited(value)))
        self.forward_controller_state_updates(*updates)

    async def _send(
        self,
        link: BleakClient,
        frame: bytes,
        *,
        cleanup: bool = False,
        counted: bool = True,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        if not self._is_current(link):
            raise BedNotConnectedError
        char = self._characteristic(link, wire.WRITE)
        await self._write_gatt_with_retry(
            wire.WRITE,
            frame,
            cancel_event=asyncio.Event() if cleanup else None,
            characteristic=char,
            response=self.acknowledged(char),
            expected_client=link,
            settle_write=True,
            write_timeout=_WRITE_TIMEOUT,
            track_command_write=counted,
            on_submit=on_submit,
        )

    def acknowledged(self, char: BleakGATTCharacteristic) -> bool:
        return True

    async def _pause(self, link: BleakClient, seconds: float) -> bool:
        """Wait, and say whether the command may go on. It never outlives its link."""
        cancel = self._coordinator.cancel_command
        with suppress(TimeoutError):
            async with asyncio.timeout(seconds):
                await cancel.wait()
        if not self._is_current(link):
            raise BedNotConnectedError
        return not cancel.is_set()

    # Readings

    @abstractmethod
    async def _ask(self, link: BleakClient, *, counted: bool = True) -> None:
        """Send the app's query for both chambers."""

    async def refresh(self, *, counted: bool = True) -> None:
        """Ask for both pressures until the pump answers that it is still."""
        link = self._live()
        self._fresh = False
        end = asyncio.get_running_loop().time() + profiles.REFRESH_WAIT
        passes = 0
        await self._ask(link, counted=counted)
        while not self._settled():
            if asyncio.get_running_loop().time() >= end:
                break
            passes += 1
            if passes % 2 == 0 and self.asks_again:
                await self._ask(link, counted=counted)
            if not await self._pause(link, profiles.STATUS_INTERVAL):
                return

    # Whether the app repeats its query while the pump does not answer.
    asks_again = False

    def _settled(self) -> bool:
        return self._fresh and self._moving is False

    def _readable(self) -> bool:
        return self._fresh and len(self._pressure) == len(SIDES)

    def _require_pressures(self) -> None:
        if not self._readable():
            raise failed("orthowell_silent", device_name=self._coordinator.name)

    async def read(self) -> None:
        await self.refresh()
        if not self._coordinator.cancel_command.is_set():
            self._require_pressures()

    async def _known(self) -> bool:
        """Both pressures, which every move needs so that it can end safely."""
        # The answer to the first query of a link can still be on its way.
        old = asyncio.get_running_loop().time() - self._read_at > profiles.RECENT
        if old or not await self.await_report(self._readable):
            await self.refresh(counted=False)
        if self._coordinator.cancel_command.is_set():
            note_frame_skipped()
            return False
        self._require_pressures()
        return True

    async def _still(self, link: BleakClient, gap: float) -> bool:
        """Wait for the pump to report, after the last line, that it is still.

        False means the command was cancelled. A pump that says nothing, or never
        finishes, raises, so that no later command runs into its move.
        """
        loop = asyncio.get_running_loop()
        start = loop.time()
        if not await self._pause(link, gap):
            return False
        while not self._settled():
            waited = loop.time() - start
            if waited >= profiles.PATIENCE or not self._fresh and waited >= profiles.REFRESH_WAIT:
                raise failed("orthowell_busy", device_name=self._coordinator.name)
            if not await self._poll(link):
                return False
        return True

    async def _poll(self, link: BleakClient) -> bool:
        """Give a moving pump time for its next report."""
        return await self._pause(link, profiles.IDLE_INTERVAL)

    # Moves

    async def move(self, goal: dict[Side, int]) -> None:
        """Send the chambers to their targets, one at a time."""
        if any(not 0 <= value <= wire.MAXIMUM for value in goal.values()):
            raise invalid("value_out_of_range", min=0, max=wire.MAXIMUM, step=1)
        link = self._live()
        if not await self._known():
            return
        self._busy, self._started, self._active = True, False, None
        try:
            async with self.releasing(partial(self._end, link)):
                await self._run(link, goal)
        finally:
            if self._is_current(link):
                self._busy, self._active = False, None
                self._publish()

    async def recall(self, mode: str) -> None:
        await self.move(dict(zip(SIDES, self._modes[mode], strict=True)))

    async def save(self, mode: str) -> None:
        if await self._known():
            left, right = (wire.limited(self._pressure[side]) for side in SIDES)
            self._modes[mode] = (left, right)
            self._coordinator.save_app_state(self)

    def _begin(self, side: Side) -> None:
        self._active, self._started = side, True
        # A report from before this line says nothing about it.
        self._fresh = False

    async def _target(self, link: BleakClient, frame: bytes, side: Side, goal: int) -> None:
        with self.sent_state(
            TARGET[self.app.zones[side]](goal), is_current=partial(self._is_current, link)
        ):
            await self._send(link, frame, on_submit=partial(self._begin, side))

    @abstractmethod
    async def _run(self, link: BleakClient, goal: dict[Side, int]) -> None:
        """Move to ``goal`` the way the app does."""

    @abstractmethod
    async def _end(self, link: BleakClient) -> None:
        """Finish the move. A chamber still active was cut off and must be stopped."""

    def _stopped(self, link: BleakClient) -> None:
        """Let a STOP that ended this command skip frames already sent."""
        if (context := current_command_context()) is not None:
            context.cleanup_stop_sent = True
            context.cleanup_stop_session = (self._coordinator.connection_generation, link)

    def _just_stopped(self, link: BleakClient) -> bool:
        context = current_command_context()
        return context is not None and any(
            owner.cleanup_stop_matches(self._coordinator.connection_generation, link)
            for owner in context.preempted_contexts
        )


class OrthoWell(AirMattress):
    """Ortho-Well: a shoulder and a pelvic chamber on a ``DG-`` pump."""

    def __init__(self, coordinator: AdjustableBedCoordinator, app: profiles.App) -> None:
        super().__init__(coordinator, app)
        self._holds: dict[str, tuple[Side, bool]] = {
            f"{'raise' if up else 'lower'}_{zone}": (side, up)
            for side, zone in app.zones.items()
            for up in (True, False)
        }

    def acknowledged(self, char: BleakGATTCharacteristic) -> bool:
        # The app leaves the write type at Android's default for the characteristic.
        return "write-without-response" not in char.properties

    def reports(self, data: bytes) -> list[Report]:
        report = wire.parse_zones(data)
        return [report] if report else []

    async def _ask(self, link: BleakClient, *, counted: bool = True) -> None:
        for side in reversed(SIDES):
            await self._send(link, wire.letter_stop(side), counted=counted)
            if not await self._pause(link, self.app.query_gap):
                return

    async def _run(self, link: BleakClient, goal: dict[Side, int]) -> None:
        for side in reversed(SIDES):
            if side not in goal:
                continue
            await self._send(link, wire.letter_stop(side), on_submit=partial(self._begin, side))
            if not await self._still(link, self.app.query_gap):
                note_frame_skipped()
                return
            if self._pressure[side] != goal[side]:
                await self._target(link, wire.letter_target(side, goal[side]), side, goal[side])
                if not await self._still(link, self.app.target_gap):
                    return
            self._active = None

    async def _end(self, link: BleakClient) -> None:
        """Every sequence ends with ``S2``. A cut-off one stops its chamber first."""
        if not self._started:
            return
        if (side := self._active) is None:
            await self._halt(link)
        else:
            await self._halt(link, side)
            self._stopped(link)

    async def _halt(self, link: BleakClient, *sides: Side) -> None:
        """Stop these chambers, then the pump. One lost line holds back none of the rest."""
        failure: Exception | None = None
        for side in sides:
            try:
                await self._send(link, wire.letter_stop(side), cleanup=True)
                await asyncio.sleep(self.app.query_gap)
            except (BleakError, TimeoutError) as err:
                failure = err
        await self._send(link, wire.END, cleanup=True)
        if failure is not None:
            raise failure

    async def save(self, mode: str) -> None:
        await super().save(mode)
        await self._send(self._live(), wire.END)

    async def stop_all(self) -> None:
        link = self._live()
        if not self._just_stopped(link):
            await self._halt(link, *reversed(SIDES))

    # Raise and lower run until the release

    @property
    def execution(self) -> ExecutionCapabilities:
        return ExecutionCapabilities(
            hold="latched",
            hold_controls=frozenset(self._holds),
            max_hold_ms=LATCHED_HOLD_CEILING_MS,
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(self._holds)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self._holds or not 1 <= duration_ms <= LATCHED_HOLD_CEILING_MS:
            raise self.not_supported("this pressure adjustment")

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        holds = (
            ControllerButtonSpec(
                f"orthowell_{control}",
                name := f"{'Raise' if up else 'Lower'} {self.app.zones[side]} pressure",
                partial(_press, control=control),
                "mdi:arrow-up" if up else "mdi:arrow-down",
                EXTRA_KEY,
                translation_placeholders={"action": name},
                hold=ControllerHoldSpec(control),
            )
            for control, (side, up) in self._holds.items()
        )
        return (*holds, *super().controller_button_specs)

    def _at_limit(self, side: Side, up: bool) -> bool:
        """The app holds without a limit, so the end of its own scale ends a hold."""
        pressure = self._pressure[side]
        return pressure >= wire.MAXIMUM if up else pressure <= 0

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        side, up = self._holds[control]
        link = self._live()
        if not await self._known():
            return
        if self._at_limit(side, up):
            raise invalid("fitbed_limit")
        loop = asyncio.get_running_loop()
        context = current_command_context()
        started: float | None = None

        def submitted() -> None:
            nonlocal started
            started = loop.time()
            if context is not None:
                context.hold_owns_release = True

        async def release() -> None:
            if started is not None:
                await self._send(link, wire.letter_stop(side), cleanup=True)
                self._stopped(link)

        async with self.releasing(release):
            await self._send(link, wire.letter_run(side, up=up), on_submit=submitted)
            if started is None:
                return
            end = started + self.leased_hold_ms(duration_ms) / 1000
            while (left := end - loop.time()) > 0 and not self._at_limit(side, up):
                if not await self._pause(link, min(left, profiles.IDLE_INTERVAL)):
                    return


class OrthoWellSmart(AirMattress):
    """OrthoWell Smart: a left and a right side, on either kind of pump.

    The app has no stop frame. It gives the moving side its last reported
    pressure as the new target.
    """

    def __init__(self, coordinator: AdjustableBedCoordinator, app: profiles.App, dialect: str) -> None:
        super().__init__(coordinator, app)
        self.dialect = dialect
        self.asks_again = dialect == profiles.CHANNEL
        self._stream = wire.LineStream()
        # The side the pump was sent to last is read last.
        self._last: Side = "left"

    @property
    def report_characteristic(self) -> str:
        return wire.CHANNEL_NOTIFY if self.dialect == profiles.CHANNEL else wire.WRITE

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        return {**super().protocol_diagnostics, "dialect": self.dialect}

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._stream = wire.LineStream()

    def reports(self, data: bytes) -> list[Report]:
        parse = (
            wire.parse_channel_line
            if self.dialect == profiles.CHANNEL
            else wire.parse_letter_line
        )
        return [report for line in self._stream.feed(data) if (report := parse(line))]

    def _frame(self, side: Side, value: int) -> bytes:
        build = wire.channel_target if self.dialect == profiles.CHANNEL else wire.letter_target
        return build(side, value)

    async def _ask(self, link: BleakClient, *, counted: bool = True) -> None:
        query = wire.channel_query if self.dialect == profiles.CHANNEL else wire.letter_stop
        for side in reversed(SIDES) if self._last == "left" else SIDES:
            await self._send(link, query(side), counted=counted)
            if not await self._pause(link, self.app.query_gap):
                return
        if self.dialect == profiles.CHANNEL:
            await self._send(link, wire.STATUS, counted=counted)

    async def _run(self, link: BleakClient, goal: dict[Side, int]) -> None:
        now = {side: self._pressure[side] for side in SIDES}
        goal = {**now, **goal}
        for side, value in profiles.steps(now, goal):
            if self._coordinator.cancel_command.is_set():
                note_frame_skipped()
                return
            self._last = side
            await self._target(link, self._frame(side, value), side, goal[side])
            if not await self._still(link, self.app.target_gap):
                return
        self._active = None
        # The app reads both sides again after each run.
        await self.refresh(counted=False)

    async def _still(self, link: BleakClient, gap: float) -> bool:
        if self.dialect == profiles.CHANNEL:
            if not await self._pause(link, gap):
                return False
            # It reports only when asked, so what came until now answers an older query.
            self._fresh, gap = False, 0
        return await super()._still(link, gap)

    async def _poll(self, link: BleakClient) -> bool:
        if self.dialect == profiles.LETTER:
            return await super()._poll(link)
        await self._send(link, wire.STATUS, counted=False)
        return await self._pause(link, profiles.STATUS_INTERVAL)

    async def _end(self, link: BleakClient) -> None:
        if (side := self._active) is not None:
            await self._hold(link, side)
            self._stopped(link)

    async def _hold(self, link: BleakClient, side: Side) -> None:
        """Make the reported pressure the target, then let the pump settle."""
        pressure = self._pressure[side]
        self._last = side
        # Only a report after this one says whether the pump is still.
        self._fresh, self._moving = False, None
        self.forward_controller_state_updates(
            TARGET[self.app.zones[side]](wire.limited(pressure)), MOVING(None)
        )
        await self._send(link, self._frame(side, pressure), cleanup=True)
        await asyncio.sleep(self.app.query_gap)
        if self.dialect == profiles.CHANNEL:
            await self._send(link, wire.STATUS, cleanup=True, counted=False)

    async def _found_moving(self, link: BleakClient) -> bool:
        """Ask a pump that was still when it last reported."""
        self._fresh = False
        await self._ask(link)
        await self.await_report(self._readable)
        self._require_pressures()
        return self._moving is True

    async def stop_all(self) -> None:
        """Hold a pump that still moves, then read both sides as the app does."""
        link = self._live()
        if not self._just_stopped(link):
            if not (self._moving or await self._found_moving(link)):
                return
            await attempt_all(partial(self._hold, link, side) for side in SIDES)
        await self.read()


async def build_controller(ctx: BuildContext) -> AirMattress:
    app = profiles.APPS[ctx.bed_type]
    name = profiles.pump_name(
        (ctx.advertisement_local_name, ctx.advertisement_name, ctx.live_device_name)
    )
    if name and name.startswith(profiles.FACTORY_PREFIX):
        raise BedNotConnectedError("orthowell_factory_name")
    # The app picks the dialect by name every time it connects.
    observed = profiles.dialect(name)
    if ctx.bed_type == BED_TYPE_ORTHO_WELL:
        if observed == profiles.CHANNEL:
            raise BedNotConnectedError("orthowell_receiver")
        return OrthoWell(ctx.coordinator, app)
    dialect = observed or ctx.variant
    if dialect not in profiles.DIALECTS:
        raise BedNotConnectedError("orthowell_receiver")
    return OrthoWellSmart(ctx.coordinator, app, dialect)
