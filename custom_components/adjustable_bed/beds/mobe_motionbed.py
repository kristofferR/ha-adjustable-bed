"""The two-motor bed of the MOBE 모션베드 (MOBE motion bed) app."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError

from ..app_session import app_session
from ..command_scheduler import note_frame_skipped
from ..const import BED_TYPE_MOBE_MOTIONBED, NORDIC_UART_WRITE_CHAR_UUID
from ..controller_state import StateKey
from ..errors import BedNotConnectedError, failed, invalid
from ..profiles import mobe_motionbed as app
from .base import BedController, require_controller
from .catalog_buttons import Kind, catalog_button, save_button, save_name
from .entity_specs import (
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerStateBinarySensorSpec,
    MotorControlSpec,
)
from .uart_roles import gatt_roles

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from ..execution import ExecutionCapabilities

_LOGGER = logging.getLogger(__name__)
_WRITE_TIMEOUT_S: Final = 2.0
PRESET_RUNNING: Final = StateKey[bool | None]("mobe_motionbed_preset_running")


@dataclass
class _Session:
    """What the app keeps while it runs, across connections."""

    # When the last preset was sent, on the event loop's clock. None once it is over.
    preset_at: float | None = None


async def _recall(controller: BedController, *, name: str) -> None:
    await require_controller(controller, MobeMotionBedController).recall(name)


async def _save(controller: BedController, *, name: str) -> None:
    await require_controller(controller, MobeMotionBedController).save(name)


class MobeMotionBedController(BedController):
    """Movement repeats while held. Presets run by themselves until they arrive or get STOP."""

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._session = app_session(
            coordinator.hass, str(coordinator.address), (BED_TYPE_MOBE_MOTIONBED,), _Session
        )
        self._link: BleakClient | None = None
        self._writer: BleakGATTCharacteristic | None = None
        self._notifier: BleakGATTCharacteristic | None = None
        self._ready = asyncio.Event()
        self._link_lost = asyncio.Event()
        self._stop_echoed = asyncio.Event()
        self._refused = asyncio.Event()
        self._preset_timeout: asyncio.TimerHandle | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return NORDIC_UART_WRITE_CHAR_UUID

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    # Session

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        """Subscribe and start the session. The bed takes no control before it answers."""
        client = self.client
        if client is None or not client.is_connected:
            raise BedNotConnectedError
        if self._ready.is_set() and self._link is client:
            return
        roles = gatt_roles(client.services)
        if roles is None:
            raise BedNotConnectedError("mobe_motionbed_receiver")
        self._link, (self._writer, self._notifier) = client, roles
        self._link_lost.clear()
        async with self._ble_lock:
            await client.start_notify(self._notifier, partial(self._on_notify, client))
        await self._wait(app.INIT_DELAY_S, self._link_lost)
        loop = asyncio.get_running_loop()
        for _ in range(app.INIT_WRITES):
            due = loop.time() + app.INIT_WAIT_S
            try:
                await self._write(app.INIT, asyncio.Event(), setup=True)
            except (BleakError, OSError):
                _LOGGER.debug("Could not write the session start", exc_info=True)
            await self._wait(due - loop.time(), self._ready, self._link_lost)
            if self._link_lost.is_set():
                raise BedNotConnectedError
            if self._ready.is_set():
                self._show_preset()
                return
        raise BedNotConnectedError("mobe_motionbed_no_answer")

    async def stop_notify(self) -> None:
        client, notifier = self._link, self._notifier
        self._ready.clear()
        if client is not None and notifier is not None and client.is_connected:
            # A stalled link must not hold up the STOP that waits for a new one.
            async with self._ble_lock, asyncio.timeout(_WRITE_TIMEOUT_S):
                await client.stop_notify(notifier)

    def on_disconnect(self) -> None:
        self._ready.clear()
        self._link_lost.set()
        self._cancel_preset_timeout()
        self.forward_controller_state_updates(PRESET_RUNNING(None))

    def _on_notify(
        self, client: BleakClient, char: BleakGATTCharacteristic, data: bytearray
    ) -> None:
        if self._link is not client or self._link_lost.is_set():
            return
        report = bytes(data)
        self.forward_raw_notification(char.uuid, report)
        if not self._ready.is_set():
            if report.startswith(app.INIT_REPLY):
                self._ready.set()
        elif report.startswith(app.STOP):
            self._stop_echoed.set()
            started = self._session.preset_at
            now = asyncio.get_running_loop().time()
            if started is not None and now - started > app.ARRIVAL_MIN_S:
                self._set_preset(None)
        elif app.preset_refused(report):
            self._refused.set()

    async def _wait(self, seconds: float, *events: asyncio.Event) -> None:
        """Wait for the first of these events, at most this long."""
        endings = [asyncio.create_task(event.wait()) for event in events]
        try:
            await asyncio.wait(
                endings, timeout=max(0, seconds), return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            for ending in endings:
                ending.cancel()

    async def _write(
        self,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        setup: bool = False,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        if self._link is None or not setup and not self._ready.is_set():
            note_frame_skipped()
            raise BedNotConnectedError
        await self._write_gatt_with_retry(
            NORDIC_UART_WRITE_CHAR_UUID, frame, cancel_event=cancel, response=False,
            characteristic=self._writer, expected_client=self._link, on_submit=on_submit,
            settle_write=True, write_timeout=_WRITE_TIMEOUT_S, track_command_write=not setup,
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        raise self.not_supported("raw writes")

    # STOP

    async def _stop_on_this_link(self) -> None:
        """Repeat STOP until the bed echoes it, as the app does."""
        loop = asyncio.get_running_loop()
        self._stop_echoed.clear()
        error: Exception | None = None
        written = False
        for _ in range(app.STOP_WRITES):
            due = loop.time() + app.STOP_WAIT_S
            try:
                await self._write(app.STOP, asyncio.Event())
            except TimeoutError:
                raise  # The link stalled, so more writes would only stall too.
            except (BleakError, OSError) as err:
                error = err
            else:
                written = True
                self._set_preset(None)
            await self._wait(due - loop.time(), self._stop_echoed, self._link_lost)
            if self._stop_echoed.is_set():
                return
            if self._link_lost.is_set():
                # A write without response can return although the bed never got it.
                raise BedNotConnectedError
        if not written and error is not None:
            raise error
        _LOGGER.debug("The bed never echoed STOP")

    async def _end(self, *, movement: bool) -> None:
        """Stop the bed, on a new link if its own was lost."""
        try:
            if movement:
                due = asyncio.get_running_loop().time() + app.RELEASE_TO_STOP_S
                try:
                    await self._write(app.RELEASE, asyncio.Event())
                except TimeoutError:
                    raise
                except (BleakError, OSError):
                    _LOGGER.debug("Could not release the motor, sending STOP", exc_info=True)
                await self._wait(due - asyncio.get_running_loop().time(), self._link_lost)
            await self._stop_on_this_link()
            return
        except (BleakError, OSError):
            _LOGGER.debug("Could not stop on the original link, reconnecting", exc_info=True)
        try:
            controller = await self.reconnect_to_stop(self._link)
            await require_controller(controller, MobeMotionBedController)._stop_on_this_link()
        except (BleakError, OSError) as err:
            raise BedNotConnectedError("bed_stop_unconfirmed") from err

    async def stop_all(self) -> None:
        await self._end(movement=False)

    # Movement

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(app.MOVES)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in app.MOVES:
            raise self.not_supported(control)
        if type(duration_ms) is not int or not 1 <= duration_ms <= app.MAX_HOLD_MS:
            raise invalid("hold_lease_duration", min=1, max=app.MAX_HOLD_MS)

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        await self._move(control, self.leased_hold_ms(duration_ms))

    async def _tap(self, control: str) -> None:
        count, _ = self.motor_pulse_settings()
        await self._move(
            control, self.leased_hold_ms(min(count * app.REFRESH_MS, app.MAX_HOLD_MS))
        )

    async def _move(self, control: str, duration_ms: int) -> None:
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        end = loop.time() + duration_ms / 1000
        started = False

        def submitted() -> None:
            nonlocal started
            started = True

        async def release() -> None:
            if started:
                await self._end(movement=True)

        async with self.releasing(release):
            while not cancel.is_set() and (now := loop.time()) + 0.001 < end:
                await self._write(app.MOVES[control], cancel, on_submit=submitted)
                due = min(end, now + app.REFRESH_MS / 1000)
                await self._wait(due - loop.time(), cancel, self._link_lost)
                if self._link_lost.is_set():
                    raise BedNotConnectedError
            if not started:
                note_frame_skipped()

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        def spec(motor: str) -> MotorControlSpec:
            up, down = f"{motor}_up", f"{motor}_down"

            async def tap(ctrl: BedController, control: str) -> None:
                await require_controller(ctrl, MobeMotionBedController)._tap(control)

            return MotorControlSpec(
                motor, motor,
                lambda ctrl: tap(ctrl, up),
                lambda ctrl: tap(ctrl, down),
                lambda ctrl: ctrl.stop_all(),
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec(up, down, stop_scope="side", press_hold_ms=None),
            )

        return (spec("back"), spec("legs"))

    async def move_back_up(self) -> None:
        await self._tap("back_up")

    async def move_back_down(self) -> None:
        await self._tap("back_down")

    async def move_legs_up(self) -> None:
        await self._tap("legs_up")

    async def move_legs_down(self) -> None:
        await self._tap("legs_down")

    # The app calls the two sections head and foot.
    move_head_up = move_back_up
    move_head_down = move_back_down
    move_feet_up = move_legs_up
    move_feet_down = move_legs_down
    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all

    # Presets

    def _cancel_preset_timeout(self) -> None:
        if self._preset_timeout is not None:
            self._preset_timeout.cancel()
            self._preset_timeout = None

    def _set_preset(self, started: float | None) -> None:
        if started is None and self._session.preset_at is None:
            return
        self._session.preset_at = started
        self._show_preset()

    def _show_preset(self) -> None:
        """Show whether a preset still runs, and until when to assume so."""
        self._cancel_preset_timeout()
        loop = asyncio.get_running_loop()
        started = self._session.preset_at
        if started is not None and loop.time() >= started + app.PRESET_MAX_S:
            started = self._session.preset_at = None
        if started is not None:
            self._preset_timeout = loop.call_at(started + app.PRESET_MAX_S, self._set_preset, None)
        self.forward_controller_state_updates(PRESET_RUNNING(started is not None))

    async def recall(self, name: str) -> None:
        """Send a preset, once more if the bed was busy, and stop it only if interrupted.

        The bed runs it alone, so losing the link afterwards does not end it.
        """
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        running = False

        def submitted() -> None:
            nonlocal running
            running = True
            self._set_preset(loop.time())

        async def stop() -> None:
            if running:
                await self._end(movement=False)

        async with self.releasing(stop):
            for last in (False, True):
                self._refused.clear()
                await self._write(app.PRESETS[name], cancel, on_submit=submitted)
                if not running:
                    return
                await self._wait(app.BUSY_REPLY_S, self._refused, cancel, self._link_lost)
                if cancel.is_set():
                    return
                running = False
                if not self._refused.is_set():
                    return
                # Busy can mean an earlier preset still runs, so the bed counts as moving.
                if not last:
                    await self._wait(app.BUSY_RETRY_S, cancel, self._link_lost)
            raise failed("mobe_motionbed_busy")

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    supports_preset_anti_snore = supports_preset_tv = supports_preset_zero_g

    async def preset_flat(self) -> None:
        await self.recall("flat")

    async def preset_zero_g(self) -> None:
        await self.recall("zero_g")

    async def preset_anti_snore(self) -> None:
        await self.recall("anti_snore")

    async def preset_tv(self) -> None:
        await self.recall("tv")

    @property
    def supports_memory_presets(self) -> bool:
        return True

    supports_memory_programming = supports_memory_presets
    memory_programming_requires_confirmation = supports_memory_presets

    @property
    def memory_slot_count(self) -> int:
        return 1

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset({1})

    def is_memory_slot_programmable(self, memory_num: int) -> bool:
        return memory_num == 1

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self.recall("memory_1")

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        if not self.is_memory_slot_programmable(memory_num):
            raise self.not_supported(f"memory {memory_num}")
        await self.save("memory_1")

    async def save(self, name: str) -> None:
        """Overwrite a stored position with the current one."""
        started = self._session.preset_at
        if (
            name in app.FACTORY_POSITIONS and started is not None
            and asyncio.get_running_loop().time() < started + app.PRESET_MAX_S
        ):
            note_frame_skipped()
            raise invalid("mobe_motionbed_moving")
        await self._write(app.SAVES[name], self._coordinator.cancel_command)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        wake_up = catalog_button(
            "mobe_motionbed_wake_up", "Wake up", partial(_recall, name="wake_up"),
            kind=Kind.PRESET, invalidates_position=True,
        )
        assert wake_up is not None
        return (wake_up, *(
            save_button(
                "program_memory_1" if name == "memory_1" else f"mobe_motionbed_save_{name}",
                save_name(name), partial(_save, name=name),
                enforce_confirmation=True, cancel_movement=False,
            )
            for name in app.SAVES
        ))

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (ControllerStateBinarySensorSpec(
            "mobe_motionbed_preset_running", "mobe_motionbed_preset_running", PRESET_RUNNING,
            "mdi:timer-sand", entity_registry_enabled_default=True, entity_category=None,
        ),)
