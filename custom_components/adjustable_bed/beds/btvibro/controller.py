"""BTvibro massage mattresses, and the adjustable base of the Therapy BTvibro app."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterator, Mapping
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Any, Final

from bleak.exc import BleakError
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from ...alarm import ALARM_WRITE_ADMISSION, AlarmCapability, AlarmRequest
from ...card import (
    CARD_AUDIO,
    CARD_CLIMATE,
    CARD_LIGHTING,
    CARD_MASSAGE,
    CARD_UTILITY,
    CardPlacement,
)
from ...codec import btvibro as wire
from ...codec.btvibro import Setting
from ...command_scheduler import copy_context_without_command, current_command_context
from ...const import VARIANT_AUTO
from ...errors import BedNotConnectedError, invalid
from ...execution import (
    LATCHED_HOLD_CEILING_MS,
    NO_EXECUTION_CAPABILITIES,
    ExecutionCapabilities,
)
from ...profiles import btvibro as app
from ...state_keys import MASSAGE_ACTIVE, MASSAGE_TIMER_MINUTES, massage_intensity
from ..base import BedController, require_controller
from ..entity_specs import (
    ControllerMotorHoldSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
)
from . import state as keys

if TYPE_CHECKING:
    from bleak import BleakClient, BleakGATTCharacteristic

    from ...controller_state import StateKey, StateUpdate
    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext
    from ..lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)
_INTENSITY: Final = massage_intensity("all")
_WRITE_TIMEOUT: Final = 5.0
_WITHOUT_RESPONSE: Final = "write-without-response"


@dataclass(frozen=True, slots=True, eq=False)
class _Link:
    client: BleakClient
    writer: BleakGATTCharacteristic
    lost: asyncio.Event = field(default_factory=asyncio.Event)


def _characteristics(client: BleakClient) -> Iterator[tuple[str, BleakGATTCharacteristic]]:
    """Every characteristic with its service, in the order of the unit's own table."""
    for service in sorted(client.services, key=lambda item: item.handle):
        for char in sorted(service.characteristics, key=lambda item: item.handle):
            yield service.uuid.lower(), char


def select_writer(client: BleakClient, profile: app.App) -> BleakGATTCharacteristic:
    """The characteristic this build of the app writes to."""
    for service, char in _characteristics(client):
        if (
            (service, char.uuid.lower()) == (wire.SERVICE, wire.WRITE)
            and {"write", _WITHOUT_RESPONSE}.intersection(char.properties)
            if profile.fixed_writer
            else _WITHOUT_RESPONSE in char.properties
        ):
            return char
    raise BedNotConnectedError("bed_missing_service")


async def build_controller(ctx: BuildContext) -> BTvibroController:
    return BTvibroController(ctx.coordinator, app.APPS[ctx.variant or VARIANT_AUTO])


class BTvibroController(BedController):
    """One-way settings, and one held move for the base."""

    def __init__(self, coordinator: AdjustableBedCoordinator, profile: app.App) -> None:
        super().__init__(coordinator)
        self.app = profile
        self._link: _Link | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return self._link.writer.uuid if self._link else wire.WRITE

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    # Connection

    async def async_on_connect(self, session: ControllerSession) -> None:
        client = session.client
        if client is None or not session.is_current():
            raise BedNotConnectedError
        self._link = link = _Link(client, select_writer(client, self.app))
        # A command that is replaced while connecting must not hold back the clock.
        await self._send(
            wire.clock(dt_util.now()), link=link, cancel=asyncio.Event(), command_frame=False
        )

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True  # The app reads nothing.

    def on_disconnect(self) -> None:
        if self._link is not None:
            self._link.lost.set()
        self._link = None

    def _live(self) -> _Link:
        link = self._link
        if link is None or self.client is not link.client or not link.client.is_connected:
            raise BedNotConnectedError
        return link

    async def _send(
        self,
        frame: bytes,
        *,
        link: _Link | None = None,
        cancel: asyncio.Event | None = None,
        command_frame: bool = True,
        before_write: Callable[[], None] | None = None,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        link = link or self._live()
        await self._write_gatt_with_retry(
            link.writer.uuid,
            frame,
            cancel_event=cancel or self._coordinator.cancel_command,
            # The app leaves the write type to Android, which prefers no response.
            response=_WITHOUT_RESPONSE not in link.writer.properties,
            characteristic=link.writer,
            expected_client=link.client,
            settle_write=True,
            write_timeout=_WRITE_TIMEOUT,
            before_write=before_write,
            on_submit=on_submit,
            track_command_write=command_frame,
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        for _ in range(repeat_count):
            await self._send(command, cancel=cancel_event)

    # Settings

    def _require(self, *, massage: bool = False, heat: bool = False) -> None:
        """The app's own rules. Like the app, start from everything off.

        Turning the massage or the heating off is never refused.
        """
        known = self._coordinator.controller_state
        if known.get(keys.SLEEP):
            raise invalid("btvibro_sleep_mode")
        if massage and not known.get(MASSAGE_ACTIVE):
            raise invalid("btvibro_massage_off")
        if heat and known.get(keys.HEAT) in (None, "off"):
            raise invalid("btvibro_heating_off")

    async def _set(self, key: Setting, value: int, *updates: StateUpdate) -> None:
        with self.sent_state(*updates):
            await self._send(wire.setting(key, value))

    async def set_massage(self, on: bool) -> None:
        """The app resets its own settings with the power, without sending them."""
        updates = [
            MASSAGE_ACTIVE(on),
            *(key(on) for key in (*keys.SIDES.values(), *keys.MOTORS.values())),
        ]
        if on:
            self._require()
            minutes = app.MASSAGE_MINUTES[-1]
            updates += [
                keys.AUTOMATIC(True),
                _INTENSITY(1),
                keys.DYNAMIC(1),
                keys.PROGRAM(1),
                MASSAGE_TIMER_MINUTES(minutes),
                keys.MASSAGE_END(_after(minutes)),
            ]
        else:
            updates += [MASSAGE_TIMER_MINUTES(None), keys.MASSAGE_END(None)]
        await self._set(Setting.MASSAGE, on, *updates)

    async def set_automatic(self, on: bool) -> None:
        self._require(massage=True)
        await self._set(Setting.AUTOMATIC, on, keys.AUTOMATIC(on))

    async def set_turbo(self, on: bool) -> None:
        self._require(massage=True)
        await self._set(Setting.TURBO, on, keys.TURBO(on))

    async def set_sleep(self, on: bool) -> None:
        if on and self._coordinator.controller_state.get(MASSAGE_ACTIVE):
            raise invalid("btvibro_massage_on")
        await self._set(Setting.SLEEP, on, keys.SLEEP(on))

    async def set_sound(self, on: bool) -> None:
        await self._set(Setting.SOUND, on, keys.SOUND(on))

    def _switched(
        self, halves: Mapping[str, StateKey[bool | None]], name: str, on: bool
    ) -> dict[str, bool]:
        """Both halves share one frame. An unknown one is on, as after massage starts."""
        known = self._coordinator.controller_state
        return {key: known.get(value) is not False for key, value in halves.items()} | {name: on}

    async def set_side(self, side: str, on: bool) -> None:
        self._require(massage=True)
        values = self._switched(keys.SIDES, side, on)
        with self.sent_state(*(keys.SIDES[key](value) for key, value in values.items())):
            await self._send(wire.sides(left=values["left"], right=values["right"]))

    async def set_motors(self, pair: str, on: bool) -> None:
        values = self._switched(keys.MOTORS, pair, on)
        with self.sent_state(*(keys.MOTORS[key](value) for key, value in values.items())):
            await self._send(wire.motors(upper=values["upper"], lower=values["lower"]))

    async def set_dynamic(self, value: float) -> None:
        self._require()
        await self._set(Setting.DYNAMIC, int(value), keys.DYNAMIC(int(value)))

    async def set_program(self, value: float) -> None:
        self._require()
        await self._set(Setting.PROGRAM, int(value), keys.PROGRAM(int(value)))

    async def set_quantum(self, value: str) -> None:
        await self._set(Setting.QUANTUM, app.QUANTUM.index(value), keys.QUANTUM(value))

    async def set_light(self, value: str) -> None:
        await self._set(Setting.LIGHT, app.LIGHTS.index(value), keys.LIGHT(value))

    async def set_heat(self, value: str) -> None:
        """Heat for this many minutes, or turn it off."""
        minutes = 0 if value == "off" else int(value)
        if minutes:
            self._require()
        await self._set(
            Setting.HEAT_MINUTES,
            minutes,
            keys.HEAT(value),
            keys.HEAT_END(_after(minutes) if minutes else None),
        )

    async def set_heat_side(self, value: str) -> None:
        self._require(heat=True)
        await self._set(
            Setting.HEAT_SIDE, app.HEAT_SIDES.index(value), keys.HEAT_SIDE(value)
        )

    # Shared massage controls

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def auto_enable_massage(self) -> bool:
        return True

    @property
    def supports_massage_intensity_control(self) -> bool:
        return True

    @property
    def massage_intensity_zones(self) -> list[str]:
        return ["all"]

    @property
    def massage_intensity_max(self) -> int:
        return app.LEVELS

    def massage_intensity_min(self, zone: str) -> int:
        return 1

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if zone != "all" or not 1 <= level <= app.LEVELS:
            raise self.not_supported(f"massage intensity {level}")
        self._require()
        await self._set(Setting.INTENSITY, level, _INTENSITY(level))

    @property
    def supports_massage_timer(self) -> bool:
        return True

    @property
    def massage_timer_is_assumed(self) -> bool:
        return True

    @property
    def massage_timer_options(self) -> list[int]:
        return list(app.MASSAGE_MINUTES)

    async def set_massage_timer(self, minutes: int) -> None:
        if minutes == 0:
            await self.set_massage(False)
            return
        if minutes not in app.MASSAGE_MINUTES:
            raise self.not_supported(f"a massage of {minutes} minutes")
        self._require(massage=True)
        await self._set(
            Setting.MASSAGE_MINUTES,
            minutes,
            MASSAGE_TIMER_MINUTES(minutes),
            keys.MASSAGE_END(_after(minutes)),
        )

    # Running sessions survive a restart, so they still end on time.

    @property
    def persisted_app_state(self) -> dict[str, object]:
        known = self._coordinator.controller_state
        return {
            name: [known.get(end), known.get(value)]
            for name, end, value in (
                ("massage", keys.MASSAGE_END, MASSAGE_TIMER_MINUTES),
                ("heat", keys.HEAT_END, keys.HEAT),
            )
            if known.get(end) is not None
        }

    def restore_persisted_app_state(self, state: Mapping[str, Any]) -> None:
        known = self._coordinator.controller_state
        match state.get("massage"):
            case [float(end), int(minutes)] if (
                keys.MASSAGE_END not in known and minutes in app.MASSAGE_MINUTES
            ):
                self.forward_controller_state_updates(
                    MASSAGE_ACTIVE(True), MASSAGE_TIMER_MINUTES(minutes), keys.MASSAGE_END(end)
                )
        match state.get("heat"):
            case [float(end), str(value)] if keys.HEAT_END not in known and value in _HEAT_TIMES:
                self.forward_controller_state_updates(keys.HEAT(value), keys.HEAT_END(end))

    # Clock and alarm

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        await self._send(wire.clock(dt_util.now()))

    @property
    def alarm_capability(self) -> AlarmCapability:
        return AlarmCapability(weekdays=True, writes_disabled_schedule=True)

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if alarm.enabled and not alarm.weekdays:
            raise invalid("alarm_weekdays_required")

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        await self._send(
            wire.alarm(
                enabled=alarm.enabled,
                hour=alarm.hour,
                minute=alarm.minute,
                weekdays=alarm.weekdays,
            ),
            # A stop on another bed of the same action must still hold this alarm back.
            before_write=ALARM_WRITE_ADMISSION.get(),
        )

    # Base movement

    @property
    def supports_motor_control(self) -> bool:
        return self.app.movement

    @property
    def supports_stop_all(self) -> bool:
        return self.app.movement

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION if self.app.movement else NO_EXECUTION_CAPABILITIES

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(app.CONTROLS) if self.app.movement else ()

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported(control)
        if not 1 <= duration_ms <= LATCHED_HOLD_CEILING_MS:
            raise invalid("hold_lease_duration", min=1, max=LATCHED_HOLD_CEILING_MS)

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        """One frame starts the move. The bed keeps moving until it gets STOP."""
        self.validate_hold_control(control, duration_ms)
        link = self._live()
        cancel = self._coordinator.cancel_command
        context = current_command_context()
        submitted = False

        def started() -> None:
            nonlocal submitted
            submitted = True

        async def release() -> None:
            if not submitted:
                return
            try:
                await self._stop()
            except Exception as err:
                if context is not None:
                    context.hold_cleanup_error = err
                self._stop_on_new_link()
                raise
            if context is not None:
                context.cleanup_stop_sent = True

        async with self.releasing(release):
            await self._send(
                wire.move(**app.CONTROLS[control]), link=link, cancel=cancel, on_submit=started
            )
            if submitted:
                await _first_of(cancel, link.lost, timeout=self.leased_hold_ms(duration_ms) / 1000)

    async def _stop(self) -> None:
        await self._send(wire.STOP, cancel=asyncio.Event(), command_frame=False)

    def _stop_on_new_link(self) -> None:
        """A bed that lost the link mid-move still moves, so reconnect to stop it."""
        coordinator = self._coordinator

        async def stop() -> None:
            try:
                await coordinator.async_stop_command()
            except (HomeAssistantError, BleakError, OSError):
                _LOGGER.warning(
                    "%s lost its connection while moving and could not be stopped",
                    coordinator.name,
                    exc_info=True,
                )

        copy_context_without_command().run(
            coordinator.hass.async_create_task, stop(), "adjustable_bed_btvibro_stop"
        )

    async def stop_all(self) -> None:
        if self.app.movement:
            await self._stop()

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        if not self.app.movement:
            return ()

        def press(control: str) -> Callable[[BedController], Any]:
            return lambda ctrl: ctrl.hold_control(control, app.PRESS_MS)

        return tuple(
            MotorControlSpec(
                motor,
                motor,
                press(f"{motor}_up"),
                press(f"{motor}_down"),
                lambda ctrl: ctrl.stop_all(),
                # The one stop frame ends both sections.
                scheduler_resource="motor:*",
                hold=ControllerMotorHoldSpec(
                    f"{motor}_up",
                    f"{motor}_down",
                    stop_scope="side",
                    press_hold_ms=app.PRESS_MS,
                ),
                timed_move_fn=lambda ctrl, up, ms, motor=motor: ctrl.hold_control(
                    f"{motor}_{'up' if up else 'down'}", ms
                ),
            )
            for motor in app.MOVES
        )

    async def move_back_up(self) -> None:
        await self.hold_control("back_up", app.PRESS_MS)

    async def move_back_down(self) -> None:
        await self.hold_control("back_down", app.PRESS_MS)

    async def move_legs_up(self) -> None:
        await self.hold_control("legs_up", app.PRESS_MS)

    async def move_legs_down(self) -> None:
        await self.hold_control("legs_down", app.PRESS_MS)

    move_head_up, move_head_down = move_back_up, move_back_down
    move_feet_up, move_feet_down = move_legs_up, move_legs_down
    move_back_stop = move_legs_stop = move_head_stop = move_feet_stop = stop_all

    @property
    def supports_preset_flat(self) -> bool:
        return False

    async def preset_flat(self) -> None:
        raise self.not_supported("a flat preset")

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("memory presets")

    program_memory = preset_memory

    # Entities

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        def switch(
            key: str,
            state_key: StateKey[bool | None],
            change: Callable[[BTvibroController, bool], Awaitable[None]],
            icon: str,
            card: CardPlacement = CARD_MASSAGE,
        ) -> ControllerSwitchSpec:
            return ControllerSwitchSpec(
                key,
                key,
                lambda ctrl, on: change(_bed(ctrl), on),
                state_key,
                icon=icon,
                assumed_state=True,
                cancel_running=False,
                card=card,
            )

        def side(name: str) -> Callable[[BTvibroController, bool], Awaitable[None]]:
            return lambda bed, on: bed.set_side(name, on)

        def motors(pair: str) -> Callable[[BTvibroController, bool], Awaitable[None]]:
            return lambda bed, on: bed.set_motors(pair, on)

        specs = [
            switch(
                "btvibro_massage", MASSAGE_ACTIVE, BTvibroController.set_massage, "mdi:vibrate"
            ),
            switch(
                keys.AUTOMATIC, keys.AUTOMATIC, BTvibroController.set_automatic, "mdi:autorenew"
            ),
            switch(keys.TURBO, keys.TURBO, BTvibroController.set_turbo, "mdi:rocket-launch"),
            *(
                switch(key, key, side(name), f"mdi:arrow-{name}-bold-box")
                for name, key in keys.SIDES.items()
            ),
            switch(
                keys.MOTORS["upper"], keys.MOTORS["upper"], motors("upper"), "mdi:human-handsup"
            ),
            switch(
                keys.MOTORS["lower"], keys.MOTORS["lower"], motors("lower"), "mdi:human-handsdown"
            ),
            switch(
                keys.SLEEP, keys.SLEEP, BTvibroController.set_sleep, "mdi:sleep", CARD_UTILITY
            ),
        ]
        if self.app.sound:
            specs.append(
                switch(
                    keys.SOUND,
                    keys.SOUND,
                    BTvibroController.set_sound,
                    "mdi:surround-sound",
                    CARD_AUDIO,
                )
            )
        return tuple(specs)

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return tuple(
            ControllerNumberSpec(
                key,
                key,
                key,
                1,
                maximum,
                1,
                partial(_change, change),
                cancel_running=False,
                assumed_state=True,
                card=CARD_MASSAGE,
            )
            for key, maximum, change in (
                (keys.DYNAMIC, app.LEVELS, BTvibroController.set_dynamic),
                (keys.PROGRAM, app.PROGRAMS, BTvibroController.set_program),
            )
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        offered: list[tuple[StateKey[str | None], tuple[str, ...], Any, CardPlacement]] = []
        if self.app.quantum:
            offered.append(
                (keys.QUANTUM, app.QUANTUM, BTvibroController.set_quantum, CARD_UTILITY)
            )
        if self.app.light:
            offered.append((keys.LIGHT, app.LIGHTS, BTvibroController.set_light, CARD_LIGHTING))
        if self.app.heat:
            offered += [
                (keys.HEAT, _HEAT_TIMES, BTvibroController.set_heat, CARD_CLIMATE),
                (keys.HEAT_SIDE, app.HEAT_SIDES, BTvibroController.set_heat_side, CARD_CLIMATE),
            ]
        return tuple(
            ControllerSelectSpec(
                key,
                key,
                key,
                options,
                partial(_change, change),
                cancel_running=False,
                card=card,
            )
            for key, options, change, card in offered
        )


_HEAT_TIMES: Final = ("off", *(str(minutes) for minutes in app.HEAT_MINUTES))


def _bed(controller: BedController) -> BTvibroController:
    return require_controller(controller, BTvibroController)


async def _change[T](
    change: Callable[[BTvibroController, T], Awaitable[None]], controller: BedController, value: T
) -> None:
    await change(_bed(controller), value)


def _after(minutes: int) -> float:
    return dt_util.utcnow().timestamp() + minutes * 60


async def _first_of(*events: asyncio.Event, timeout: float) -> None:
    waits = [asyncio.ensure_future(event.wait()) for event in events]
    try:
        await asyncio.wait(waits, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for wait in waits:
            wait.cancel()
