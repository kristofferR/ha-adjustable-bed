"""Germany Motions GM Bed Control's ordered GATT endpoint and shared send slot."""

from __future__ import annotations

import asyncio
from functools import partial
from time import monotonic
from typing import TYPE_CHECKING

from ...command_scheduler import note_frame_skipped
from ...const import CONF_PROTOCOL_VARIANT
from ...errors import BedNotConnectedError, invalid
from ...profiles.gmcontrol import (
    CHARACTERISTIC_INDEX,
    PERIOD_MS,
    PREFIX_MODE,
    RELEASE,
    SCREENS,
    SERVICE_INDEX,
    WORKER_LIMIT,
    Control,
    Screen,
    batch,
)
from ...profiles.richmat_stop import StopKeys
from ...state_keys import MASSAGE_TIMER_MINUTES
from ..base import BedController, require_controller
from ..catalog_buttons import Kind, catalog_button, unique_buttons
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    MotorControlSpec,
)
from ..richmat_stop import ends_position
from .controller import Link, SingleByteController, _pause
from .protocol import LocalState

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..builder import BuildContext
    from ..lifecycle import ControllerSession


def select_writer(client: BleakClient) -> BleakGATTCharacteristic:
    """Look up the third service by UUID before indexing its characteristics."""
    # BlueZ enumerates sets. Restore ATT discovery order at both levels.
    services = sorted(client.services or (), key=lambda service: service.handle)
    if len(services) > SERVICE_INDEX:
        uuid = services[SERVICE_INDEX].uuid.lower()
        matches = [s for s in services if s.uuid.lower() == uuid]
        if len(matches) == 1 and len(matches[0].characteristics) > CHARACTERISTIC_INDEX:
            writer = sorted(matches[0].characteristics, key=lambda char: char.handle)[
                CHARACTERISTIC_INDEX
            ]
            if {"write", "write-without-response"}.intersection(writer.properties):
                return writer
    raise BedNotConnectedError("gmcontrol_gatt")


async def _press(
    controller: BedController, *, key: str, save: bool = False, confirmed: bool = False
) -> None:
    bed = require_controller(controller, GMControlController)
    control = bed.profile.controls[key]
    if (control.confirm or save) and not confirmed:
        raise invalid("button_confirmation_required")
    await bed.press(control, save=save)


class GMControlController(SingleByteController[Screen]):
    @property
    def control_characteristic_uuid(self) -> str:
        return self._link.write.uuid if self._link else ""

    async def async_on_connect(self, session: ControllerSession) -> None:
        self.on_disconnect()
        client = session.client
        if client is None or not client.is_connected:
            raise BedNotConnectedError
        writer = select_writer(client)
        self._link = Link(
            client,
            writer,
            self._coordinator,
            LocalState(axis=0),
            {},
            response="write-without-response" not in writer.properties,
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(key for key, control in self.profile.controls.items() if control.move)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options or not 1 <= duration_ms <= 60000:
            raise ValueError(
                "Choose a movement control on this screen and a duration up to 60 seconds"
            )

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        await self.press(self.profile.controls[control], duration_ms=duration_ms)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        # Only pair the labelled back and foot directions. Other symbols keep
        # their own buttons, including the separate left and right heads.
        return tuple(
            MotorControlSpec(
                axis,
                axis,
                partial(_press, key=up),
                partial(_press, key=down),
                lambda c: c.stop_all(),
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec(up, down, press_is_native=True, stop_scope="side"),
            )
            for axis, up, down in (
                ("back", "back_up", "back_down"),
                ("legs", "foot_up", "foot_down"),
            )
            if up in self.profile.controls and down in self.profile.controls
        )

    @property
    def supports_massage_timer(self) -> bool:
        return bool(self.massage_timer_options)

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage_timer

    @property
    def massage_timer_is_assumed(self) -> bool:
        return True

    @property
    def massage_timer_options(self) -> list[int]:
        return sorted(c.minutes for c in self.profile.controls.values() if c.minutes)

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False

    async def set_massage_timer(self, minutes: int) -> None:
        if minutes not in self.massage_timer_options:
            raise ValueError("Choose a timer offered on this screen")
        with self.sent_state(MASSAGE_TIMER_MINUTES(minutes)):
            await self.press(
                next(c for c in self.profile.controls.values() if c.minutes == minutes)
            )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        covered = {
            key
            for motor in self.motor_control_specs
            if motor.hold
            for key in (motor.hold.up_control, motor.hold.down_control)
        }
        buttons = []
        for key, control in self.profile.controls.items():
            if key in covered or control.minutes:
                continue
            for save in (False, True) if control.save else (False,):
                confirm = save or control.confirm
                press = partial(_press, key=key, save=save)
                kind = None
                label = control.name
                if save:
                    memory = key.startswith("memory")
                    kind = Kind.SAVE if memory else Kind.PRESET
                    label = ("Save " if memory else "Long press ") + label
                elif control.move or key == "stop" or key.startswith("select_"):
                    kind = Kind.MOTOR
                elif (
                    control.save
                    and not key.startswith("memory_")
                    or key in {"memory", "memory_a", "memory_b", "set"}
                ):
                    kind = Kind.PRESET
                elif key.startswith("save_memory_"):
                    kind = Kind.SAVE
                buttons.append(
                    catalog_button(
                        "gmcontrol_" + key + ("_save" if save else ""),
                        label,
                        press,
                        confirmed_press_fn=partial(press, confirmed=True) if confirm else None,
                        requires_confirmation=confirm,
                        enforce_confirmation=confirm,
                        kind=kind,
                        hold=ControllerHoldSpec(key) if control.move else None,
                        invalidates_position=control.move
                        or not confirm
                        and (
                            bool(control.save)
                            or key
                            in {
                                "flat",
                                "tv",
                                "zero_gravity",
                                "anti_snore",
                                "relax",
                                "lounge",
                                "memory",
                                "memory_a",
                                "memory_b",
                            }
                            or key.startswith(("position_", "bed_position"))
                        ),
                        scheduler_resource="*",
                    )
                )
        return unique_buttons(buttons)

    async def press(
        self, control: Control, *, save: bool = False, duration_ms: int = 0
    ) -> None:
        """Serialize a full gesture, including any U3 choice, on the starting link."""
        link = self._live()
        cancel = self._coordinator.cancel_command
        if control.selector:
            await self._gesture(link, self.profile.controls[control.selector], cancel)
        await self._gesture(link, control, cancel, save=save, duration_ms=duration_ms)

    async def _gesture(
        self,
        link: Link,
        control: Control,
        cancel: asyncio.Event,
        *,
        save: bool = False,
        duration_ms: int = 0,
    ) -> None:
        if cancel.is_set():
            note_frame_skipped()
            return
        mode, token = control.mode, control.token
        if control.alternate and link.state.led:
            token = control.alternate
        period = PERIOD_MS / 1000
        if save:
            token = control.save
            if mode == 4:
                mode = 3
        # The worker sleeps after every iteration, including release. T1's
        # timer can consume a pending batch before the worker wakes.
        now = monotonic()
        delay = link.epochs.get("worker", now) - now
        timer = False
        if mode == 5 and "timer" in link.epochs:
            until_tick = period - (now - link.epochs["timer"]) % period
            if until_tick < delay:
                timer, delay = True, until_tick
        if delay > 0 and (await _pause(delay, cancel) or cancel.is_set()):
            note_frame_skipped()
            return
        if save and mode == 5:
            # Keep Set's original phase, but only arm the timer once admitted.
            link.epochs.setdefault("timer", now)
        try:
            if mode == 3:
                # The first admitted iteration increments 0 to 1. Only an
                # iteration starting above 30 can write a save.
                for _ in range(WORKER_LIMIT + 1):
                    if await _pause(period, cancel):
                        note_frame_skipped()
                        return
            # A tap runs one worker iteration. Only an explicit or leased hold
            # has a deadline that can shorten the last sleep.
            hold_ms = self.leased_hold_ms(duration_ms) if control.move else 0
            deadline = monotonic() + hold_ms / 1000 if hold_ms else None
            armed = True
            while True:
                writes = batch(
                    mode, token, count=WORKER_LIMIT + 1 if save else 0, armed=armed, timer=timer
                )
                for literal in writes:
                    if literal == RELEASE and mode == 4:
                        break  # the unconditional release below also covers cancellation
                    # A slow prefix can consume the entire hold.
                    if not await self._send(link, literal, cancel, deadline):
                        return
                if control.alternate:
                    link.state.led ^= 1
                if mode == 4:
                    break
                if deadline is None:
                    await _pause(period, cancel)
                    break
                armed = False
                remaining = deadline - monotonic()
                if remaining <= period:
                    if remaining > 0:
                        await _pause(remaining, cancel)
                    break
                if await _pause(period, cancel) or monotonic() >= deadline:
                    break
            self._live(link)
        finally:
            if self._link is link and self.client is link.client and link.client.is_connected:
                await self._release(link)

    async def _release(self, link: Link) -> None:
        try:
            await self._send(link, RELEASE, asyncio.Event())
        finally:
            # _send drains an in-flight write before propagating cancellation.
            link.epochs["worker"] = monotonic() + PERIOD_MS / 1000

    @property
    def stop_keys(self) -> StopKeys | None:
        return self.profile.stop_keys

    @property
    def _stop_key_wakes(self) -> bool:
        return any(c.move and c.mode == PREFIX_MODE for c in self.profile.controls.values())

    @ends_position
    async def stop_all(self) -> None:
        link = self._live()
        if stop := self.profile.controls.get("stop"):
            await self._gesture(link, stop, asyncio.Event())
        else:
            await self._release(link)


async def build_controller(ctx: BuildContext) -> GMControlController:
    code = ctx.variant if ctx.variant not in (None, "auto") else ctx.data.get(CONF_PROTOCOL_VARIANT)
    if not isinstance(code, str) or code not in SCREENS:
        raise ValueError("Choose a GM Bed Control screen")
    controller = GMControlController(ctx.coordinator)
    controller.profile = SCREENS[code]
    return controller
