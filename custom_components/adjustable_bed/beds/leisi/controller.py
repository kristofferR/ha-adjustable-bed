"""Beds of the app 蕾丝智慧睡眠V8 (com.leisi)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import time
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...alarm import ALARM_WRITE_ADMISSION, AlarmCapability, AlarmRequest
from ...card import CARD_MASSAGE
from ...codec import leisi as codec
from ...const import CONF_PRODUCT_TYPE
from ...controller_state import AnyStateKey, StateKey, StateUpdate, sided
from ...errors import BedNotConnectedError, invalid
from ...execution import LATCHED_HOLD_CEILING_MS, ExecutionCapabilities
from ...profiles import leisi as app
from ...state_keys import UNDER_BED_LIGHTS_ON
from ..base import BedController, require_controller
from ..catalog_buttons import Kind, catalog_button, unique_buttons
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerNumberSpec,
    MotorControlSpec,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession

MASSAGE_LEVEL: Final = {
    "back": StateKey[int | None]("leisi_back_massage"),
    "legs": StateKey[int | None]("leisi_legs_massage"),
}

_LOGGER = logging.getLogger(__name__)
_WRITE_TIMEOUT: Final = 5.0
# Sides whose movement got no STOP, by Bluetooth address. A reconnect or reload rebuilds the
# controller, and the bed keeps moving.
_UNSTOPPED: Final[dict[str, set[str]]] = {}


async def _press(controller: BedController, *, opcode: int) -> None:
    await require_controller(controller, LeisiController).preset(opcode)


async def _massage(controller: BedController, value: float, *, zone: str) -> None:
    await require_controller(controller, LeisiController).set_massage_level(zone, int(value))


class LeisiController(BedController):
    """One frame per press, and no reports from the bed.

    On the layout with sides the bed remembers the last side it was told, and no other
    frame names one. Home Assistant cannot read that side, and the app's own choice, the
    left one after every connection, would move a side nobody asked for. So every command
    first names its side: the one it is for, or the whole bed.
    """

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        layout = app.LAYOUTS.get(str(coordinator.entry.data.get(CONF_PRODUCT_TYPE, "")))
        if layout is None:
            raise invalid("leisi_layout_required")
        self._layout = layout
        # Set once. Each connection has its own controller.
        self._link_lost = asyncio.Event()

    @property
    def control_characteristic_uuid(self) -> str:
        writer = self._writer(self.client)
        return writer.uuid if writer is not None else ""

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    @property
    def side_stop_ends_other_hold(self) -> bool:
        # The other side may still be moving to a preset.
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return self._layout.two_sided

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {"layout": self._coordinator.entry.data.get(CONF_PRODUCT_TYPE)}

    # Connection

    @staticmethod
    def _writer(client: BleakClient | None) -> BleakGATTCharacteristic | None:
        """The app writes to the service's first characteristic that accepts a write with response."""
        if client is None or not client.is_connected:
            return None
        return next(
            (
                char
                for service in client.services
                if service.uuid.lower() == app.SERVICE
                for char in sorted(service.characteristics, key=lambda char: char.handle)
                if "write" in char.properties
            ),
            None,
        )

    async def async_on_connect(self, session: ControllerSession) -> None:
        if self._writer(self.client) is None:
            raise BedNotConnectedError("leisi_gatt_roles")
        await self._stop_unstopped()

    def on_disconnect(self) -> None:
        self._link_lost.set()

    # Writes

    async def _write(
        self,
        client: BleakClient | None,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        counted: bool = True,
        before_write: Callable[[], None] | None = None,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        writer = self._writer(client)
        if writer is None or self.client is not client:
            raise BedNotConnectedError
        await self._write_gatt_with_retry(
            writer.uuid, frame, characteristic=writer, expected_client=client,
            cancel_event=cancel, before_write=before_write, on_submit=on_submit,
            settle_write=True, write_timeout=_WRITE_TIMEOUT, track_command_write=counted,
        )

    async def _select_side(
        self,
        client: BleakClient | None,
        cancel: asyncio.Event,
        *,
        before_write: Callable[[], None] | None = None,
    ) -> None:
        """Name the side the next frame is for. Not one of the command's own frames."""
        if self._layout.two_sided:
            frame = codec.control(app.SELECT_SIDE[self.command_side or "both"])
            await self._write(client, frame, cancel, counted=False, before_write=before_write)

    async def _send(
        self,
        frame: bytes,
        *,
        before_write: Callable[[], None] | None = None,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        """Send one frame to the side it is for, on one link. A failed selection sends nothing else."""
        await self._stop_unstopped()
        client, cancel = self.client, self._coordinator.cancel_command
        await self._select_side(client, cancel, before_write=before_write)
        await self._write(client, frame, cancel, before_write=before_write, on_submit=on_submit)

    async def _stop(self, *, counted: bool) -> None:
        """Select the side and stop it. STOP goes out even when the selection fails."""
        client, cancel = self.client, asyncio.Event()
        try:
            await self._select_side(client, cancel)
        finally:
            await self._write(client, codec.STOP, cancel, counted=counted)
        side = self.command_side or "both"
        left = _UNSTOPPED.pop(self._coordinator.address, set()) - {side}
        if left and side != "both":
            _UNSTOPPED[self._coordinator.address] = left

    async def _stop_unstopped(self) -> None:
        """Stop what an earlier failure left moving, before anything else is sent."""
        for side in tuple(_UNSTOPPED.get(self._coordinator.address, ())):
            with self.side_scope(side):
                await self._stop(counted=False)

    async def _release(self, client: BleakClient | None) -> None:
        """Stop a movement, on a new link if its own was lost.

        The bed moves until STOP, and nothing shows that a lost link ends it. The app gives
        up here. A STOP that cannot be sent now is the first thing the next link sends.
        """
        try:
            # Nothing else wrote to this link, so the bed still has this side selected.
            await self._write(client, codec.STOP, asyncio.Event(), counted=False)
            return
        except (BleakError, OSError):
            _LOGGER.debug("Could not stop on the original link, reconnecting", exc_info=True)
        side = self.command_side or "both"
        _UNSTOPPED.setdefault(self._coordinator.address, set()).add(side)
        try:
            if client is not None and client.is_connected:
                # This link no longer answers, and a stalled one would only be reused.
                await self._coordinator.async_disconnect(
                    "stop_unconfirmed", expected_session=lambda: self.client is client
                )
            if not await self._coordinator.async_ensure_connected(reset_timer=False):
                raise BedNotConnectedError
            controller = self._coordinator.controller
            if controller is None:
                raise BedNotConnectedError
            # A new link already sent it while connecting.
            await require_controller(controller, LeisiController)._stop_unstopped()
        except (BleakError, OSError) as err:
            raise BedNotConnectedError("bed_stop_unconfirmed") from err

    async def _move(self, frame: bytes, duration_ms: int | None = None) -> None:
        """Send one movement. A press ends in STOP, whatever ends it.

        Without a duration the bed finishes the move itself, and STOP follows only a frame
        whose delivery is in doubt.
        """
        client, cancel = self.client, self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        started: float | None = None
        finished = False

        def submitted() -> None:
            nonlocal started
            started = loop.time()

        async def release() -> None:
            if started is not None and not finished:
                await self._release(client)

        async with self.releasing(release):
            await self._send(frame, on_submit=submitted)
            if started is None:
                return
            if duration_ms is None:
                finished = not cancel.is_set()
                return
            await self._hold(cancel, started + duration_ms / 1000 - loop.time())
            if self._link_lost.is_set():
                raise BedNotConnectedError

    async def _hold(self, cancel: asyncio.Event, seconds: float) -> None:
        """Wait for the end of a press. A lost link ends it at once, to send STOP on a new one."""
        endings = [asyncio.create_task(event.wait()) for event in (cancel, self._link_lost)]
        try:
            await asyncio.wait(
                endings, timeout=max(0, seconds), return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            for ending in endings:
                ending.cancel()

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        raise self.not_supported("raw writes")

    # Movement

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(
            f"{motor}_{direction}" for motor in self._layout.motors for direction in ("up", "down")
        )

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported(control)
        if type(duration_ms) is not int or not 1 <= duration_ms <= LATCHED_HOLD_CEILING_MS:
            raise invalid("hold_lease_duration", min=1, max=LATCHED_HOLD_CEILING_MS)

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        await self._move(app.MOVEMENTS[control], self.leased_hold_ms(duration_ms))

    async def stop_all(self) -> None:
        await self._stop(counted=True)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        def spec(motor: str) -> MotorControlSpec:
            up, down = f"{motor}_up", f"{motor}_down"
            return MotorControlSpec(
                motor, motor,
                lambda ctrl: ctrl.hold_control(up, app.TAP_MS),
                lambda ctrl: ctrl.hold_control(down, app.TAP_MS),
                lambda ctrl: ctrl.stop_all(),
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec(up, down, stop_scope="side", press_hold_ms=app.TAP_MS),
            )

        return tuple(spec(motor) for motor in self._layout.motors)

    async def move_back_up(self) -> None:
        await self.hold_control("back_up", app.TAP_MS)

    async def move_back_down(self) -> None:
        await self.hold_control("back_down", app.TAP_MS)

    async def move_legs_up(self) -> None:
        await self.hold_control("legs_up", app.TAP_MS)

    async def move_legs_down(self) -> None:
        await self.hold_control("legs_down", app.TAP_MS)

    async def move_lumbar_up(self) -> None:
        await self.hold_control("lumbar_up", app.TAP_MS)

    async def move_lumbar_down(self) -> None:
        await self.hold_control("lumbar_down", app.TAP_MS)

    async def move_head_up(self) -> None:
        raise self.not_supported("independent head movement")

    async def move_feet_up(self) -> None:
        raise self.not_supported("independent foot movement")

    move_head_down = move_head_up
    move_feet_down = move_feet_up
    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all
    move_lumbar_stop = stop_all

    # Presets

    async def preset(self, opcode: int) -> None:
        await self._move(codec.control(opcode))

    async def preset_flat(self) -> None:
        await self.preset(app.FLAT)

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    async def preset_zero_g(self) -> None:
        await self.preset(app.ZERO_GRAVITY)

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    async def preset_anti_snore(self) -> None:
        await self.preset(app.ANTI_SNORE)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return unique_buttons(
            catalog_button(
                f"leisi_{preset.key}", preset.label, partial(_press, opcode=preset.opcode),
                kind=Kind.PRESET, invalidates_position=True,
            )
            for preset in app.PRESETS
        )

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported(f"memory {memory_num}")

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported(f"memory {memory_num}")

    # Massage and light. The bed reports neither, so both show what was last sent.

    def _state[T](self, key: StateKey[T]) -> StateKey[T]:
        """The key of the side this command or entity is for."""
        return sided(key, self.command_side if self.command_side in app.SIDES else None)

    def _updates[T](self, key: StateKey[T], value: T) -> tuple[StateUpdate, ...]:
        """A command for the whole bed sets both sides too."""
        keys: tuple[AnyStateKey, ...] = (self._state(key),)
        if self._layout.two_sided and self.command_side not in app.SIDES:
            keys += tuple(sided(key, side) for side in app.SIDES)
        return tuple(StateUpdate(item, value) for item in keys)

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        # The app says that massage depends on the bed, and cannot tell.
        if not self._coordinator.has_massage:
            return ()
        return tuple(
            ControllerNumberSpec(
                f"leisi_{zone}_massage", f"leisi_{zone}_massage", self._state(state),
                0, len(app.MASSAGE[zone]) - 1, 1, partial(_massage, zone=zone),
                cancel_running=False, assumed_state=True, card=CARD_MASSAGE,
            )
            for zone, state in MASSAGE_LEVEL.items()
        )

    async def set_massage_level(self, zone: str, level: int) -> None:
        with self.sent_state(*self._updates(MASSAGE_LEVEL[zone], level)):
            await self._send(codec.control(app.MASSAGE[zone][level]))

    @property
    def supports_lights(self) -> bool:
        return True

    @property
    def supports_discrete_light_control(self) -> bool:
        return True

    @property
    def light_state_is_assumed(self) -> bool:
        return True

    async def _light(self, on: bool) -> None:
        with self.sent_state(*self._updates(UNDER_BED_LIGHTS_ON, on)):
            await self._send(codec.control(app.LIGHT[on]))

    async def lights_on(self) -> None:
        await self._light(True)

    async def lights_off(self) -> None:
        await self._light(False)

    # Times saved on the bed

    @property
    def alarm_capability(self) -> AlarmCapability:
        return AlarmCapability(wake_actions=tuple(app.TIMERS), writes_disabled_schedule=True)

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        """Save the time to wake up, or the time to lie flat. The bed keeps one of each."""
        await self._send(
            codec.timer(
                app.TIMERS[alarm.wake_action], dt_util.now().time(),
                time(alarm.hour, alarm.minute), enabled=alarm.enabled,
            ),
            before_write=ALARM_WRITE_ADMISSION.get(),
        )

    async def set_snore_response(
        self, start: time, end: time, *, enabled: bool, sensitivity: str
    ) -> None:
        await self._send(codec.snore_response(
            start, end, enabled=enabled, sensitivity=app.SNORE_SENSITIVITY[sensitivity]
        ))
