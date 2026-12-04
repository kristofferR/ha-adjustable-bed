"""Aeroflex Bed over the three fixed Richmat Bluetooth routes."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS

from ...bluetooth_transport import async_last_advertised_local_name
from ...codec import richmat
from ...command_scheduler import current_command_context, note_frame_skipped, note_write_not_counted
from ...const import CONF_AEROFLEX_RECEIVER, CONF_AEROFLEX_TRANSPORT, CONF_PRODUCT_TYPE
from ...errors import BedNotConnectedError, invalid
from ...execution import ExecutionCapabilities
from ...labels import display_label
from ...profiles import aeroflex_bed as app
from ...state_keys import MASSAGE_TIMER_MINUTES
from ..base import CONTROLLER_GESTURE_RELEASE, BedController
from ..cancellation import cancellable, settled
from ..catalog_buttons import Kind, catalog_button, save_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    MotorControlSpec,
)
from ..richmat_classic.protocol import INITIALIZE

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)
_WRITE_SETTLEMENT_SECONDS: Final = 0.2


class _HoldElapsed(Exception):
    """The finite press expired while waiting for the writer."""


@dataclass(frozen=True, slots=True)
class Receiver:
    client: BleakClient
    write: BleakGATTCharacteristic
    receive: BleakGATTCharacteristic
    framing: richmat.Framing
    response: bool

    def frame(self, code: app.Code) -> bytes:
        return richmat.encode(self.framing, code.operand(raw=self.framing == "nordic"))


def select_receiver(
    client: BleakClient, data: Mapping[str, object], local_name: str | None
) -> Receiver:
    """Admit the app's first present fixed service on the explicitly chosen peer."""
    address = data.get(CONF_ADDRESS)
    confirmed = data.get(CONF_AEROFLEX_RECEIVER)
    layout = data.get(CONF_PRODUCT_TYPE)
    if (
        not client.is_connected
        or not isinstance(address, str)
        or not isinstance(confirmed, str)
        or confirmed.casefold() != address.casefold()
        or client.address.casefold() != address.casefold()
        or not isinstance(layout, str)
        or layout not in app.LAYOUTS
        or not app.layout_matches(layout, local_name)
    ):
        raise BedNotConnectedError("aeroflex_peer")

    for route in app.ROUTES:
        transport = richmat.TRANSPORTS[route]
        service = client.services.get_service(transport.service_uuid)
        if service is None:
            continue
        if route != data.get(CONF_AEROFLEX_TRANSPORT):
            break
        writes = [char for char in service.characteristics if char.uuid == transport.write_uuid]
        receives = [char for char in service.characteristics if char.uuid == transport.notify_uuid]
        if len(writes) != 1 or len(receives) != 1:
            break
        write, receive = writes[0], receives[0]
        # Android's default writeType prefers WRITE_NO_RESPONSE when both bits exist.
        no_response = "write-without-response" in write.properties
        if not no_response and "write" not in write.properties:
            break
        return Receiver(
            client, write, receive, "nordic" if transport.single else "wilinke", not no_response
        )
    raise BedNotConnectedError("aeroflex_gatt")


async def _press(controller: BedController, *, action: str) -> None:
    assert isinstance(controller, AeroflexBedController)
    await controller.press_catalog_action(action)


async def _preset_button(controller: BedController, *, key: str, save: bool = False) -> None:
    assert isinstance(controller, AeroflexBedController)
    await controller._preset(key, save=save)


class AeroflexBedController(BedController):
    """One confirmed layout and a writer captured for each admitted operation."""

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        layout = coordinator.entry.data.get(CONF_PRODUCT_TYPE)
        transport = coordinator.entry.data.get(CONF_AEROFLEX_TRANSPORT)
        if layout not in app.LAYOUTS or transport not in app.ROUTES:
            raise invalid("aeroflex_selection")
        self.layout = app.LAYOUTS[layout]
        self._raw = transport == "n1"
        self._receiver: Receiver | None = None
        self._unconfirmed_receiver: Receiver | None = None
        self._subscribed = False

    @property
    def control_characteristic_uuid(self) -> str:
        return self._receiver.write.uuid if self._receiver else ""

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    def _receive(self, receiver: Receiver, _char: BleakGATTCharacteristic, data: bytearray) -> None:
        if self._receiver is receiver and self.client is receiver.client:
            self.forward_raw_notification(receiver.receive.uuid, bytes(data))

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if self.client is None:
            raise BedNotConnectedError("aeroflex_peer")
        if self.requires_connection_reset:
            raise BedNotConnectedError("aeroflex_write_unconfirmed")
        if self._receiver is not None and self._receiver.client is self.client:
            return
        data = self._coordinator.entry.data
        name = async_last_advertised_local_name(self._coordinator.hass, self._coordinator.address)
        receiver = select_receiver(self.client, data, name)
        self._receiver = receiver

        async def subscribe() -> None:
            try:
                result = await receiver.client.start_notify(
                    receiver.receive, partial(self._receive, receiver)
                )
                if self._receiver is receiver:
                    self._subscribed = result is not False
            except BleakError:
                # Android tries local registration, and its result does not gate startup.
                _LOGGER.debug("Aeroflex notification registration failed", exc_info=True)

        try:
            if set(receiver.receive.properties) & {"notify", "indicate"}:
                await settled(subscribe())
            if receiver.framing == "wilinke":
                await self._send(receiver, INITIALIZE, cleanup=True)
        except BaseException:
            if self._receiver is receiver:
                try:
                    await settled(self.stop_notify())
                except BleakError:
                    _LOGGER.debug("Failed to stop Aeroflex notifications", exc_info=True)
            raise

    async def stop_notify(self) -> None:
        receiver, subscribed = self._receiver, self._subscribed
        self.on_disconnect()
        if (
            receiver
            and subscribed
            and self.client is receiver.client
            and receiver.client.is_connected
        ):
            await receiver.client.stop_notify(receiver.receive)

    def on_disconnect(self) -> None:
        self._receiver = None
        if (
            self._unconfirmed_receiver is not None
            and not self._unconfirmed_receiver.client.is_connected
        ):
            self._unconfirmed_receiver = None
        self._subscribed = False

    @property
    def requires_connection_reset(self) -> bool:
        return (
            self._unconfirmed_receiver is not None
            and self.client is self._unconfirmed_receiver.client
        )

    def _current(self, receiver: Receiver | None) -> Receiver:
        if (
            receiver is None
            or self._receiver is not receiver
            or self.client is not receiver.client
            or not receiver.client.is_connected
        ):
            raise BedNotConnectedError("aeroflex_gatt")
        if self._unconfirmed_receiver is receiver:
            raise BedNotConnectedError("aeroflex_write_unconfirmed")
        return receiver

    async def _settle_write(self, receiver: Receiver, frame: bytes) -> None:
        write = asyncio.create_task(
            receiver.client.write_gatt_char(receiver.write, frame, response=receiver.response),
            eager_start=True,
        )
        done, _ = await asyncio.wait((write,), timeout=_WRITE_SETTLEMENT_SECONDS)
        if done:
            write.result()
            note_write_not_counted()  # The shared writer records successful command delivery.
            return

        # The backend can still deliver the frame or reply after cancellation.
        # Retire this link before unlocking so neither release nor a new press
        # can be mistaken for a continuation of the timed-out operation.
        if self._receiver is receiver:
            self._unconfirmed_receiver = receiver
        error = BedNotConnectedError("aeroflex_write_unconfirmed")
        if (context := current_command_context()) is not None:
            context.hold_cleanup_error = error
        write.cancel()

        def consume_late_result(task: asyncio.Task[None]) -> None:
            if not task.cancelled():
                task.exception()

        write.add_done_callback(consume_late_result)
        raise error

    async def _send(
        self,
        receiver: Receiver,
        frame: bytes,
        *,
        cleanup: bool = False,
        on_submit: Callable[[], None] | None = None,
        on_write: Callable[[], None] | None = None,
        repeat_count: int = 1,
        repeat_delay_ms: int = app.REFRESH_MS,
        cancel_event: asyncio.Event | None = None,
        check: Callable[[], None] | None = None,
    ) -> None:
        def require_current() -> None:
            self._current(receiver)
            if check is not None:
                check()

        await self._write_gatt_with_retry(
            receiver.write.uuid,
            frame,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=asyncio.Event() if cleanup else cancel_event,
            response=receiver.response,
            characteristic=receiver.write,
            expected_client=receiver.client,
            before_write=require_current,
            write_operation=partial(self._settle_write, receiver),
            settle_write=True,
            track_command_write=not cleanup,
            on_submit=on_submit,
            on_write=on_write,
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = app.REFRESH_MS,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._send(
            self._current(self._receiver),
            command,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel_event,
        )

    async def _release(self, receiver: Receiver, when: float) -> None:
        def can_release() -> bool:
            return (
                self._receiver is receiver
                and self._unconfirmed_receiver is not receiver
                and self.client is receiver.client
                and receiver.client.is_connected
            )

        async def cleanup() -> None:
            await asyncio.sleep(max(0, when - asyncio.get_running_loop().time()))
            if not can_release():
                return

            def released() -> None:
                if (context := current_command_context()) is not None:
                    context.cleanup_stop_sent = True

            await self._send(
                receiver, receiver.frame(app.Code(richmat.STOP)), cleanup=True, on_write=released
            )

        if can_release():
            await settled(cleanup())

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            replace(
                spec,
                hold=ControllerMotorHoldSpec(
                    f"{spec.key}_up",
                    f"{spec.key}_down",
                    stop_scope="side",
                    press_hold_ms=None,
                    press_is_native=True,
                ),
            )
            for spec in super().motor_control_specs
            if spec.key in ("back", "legs")
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(self.layout.movement)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.layout.movement:
            raise invalid("aeroflex_control")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        receiver = self._current(self._receiver)
        frame = receiver.frame(self.layout.movement[control])
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        interval = app.REFRESH_MS / 1000
        deadline = loop.time() + self.leased_hold_ms(duration_ms) / 1000
        next_tick = loop.time()
        submitted = False

        def check_deadline() -> None:
            if loop.time() >= deadline:
                raise _HoldElapsed

        try:
            while not cancel.is_set() and loop.time() < deadline:
                tick_submitted = False

                def on_submit() -> None:
                    nonlocal submitted, tick_submitted
                    submitted = tick_submitted = True

                try:
                    await self._send(receiver, frame, on_submit=on_submit, check=check_deadline)
                finally:
                    if tick_submitted:
                        next_tick = loop.time() + interval
                await cancellable(
                    asyncio.sleep(max(0, min(next_tick, deadline) - loop.time())), cancel
                )
            if not submitted:
                note_frame_skipped()
        except _HoldElapsed:
            note_frame_skipped()
        finally:
            if submitted:
                await self._release(receiver, next_tick + app.RELEASE_MS / 1000)

    async def stop_all(self) -> None:
        context = current_command_context()
        if CONTROLLER_GESTURE_RELEASE.get() or (
            context is not None and any(c.cleanup_stop_sent for c in context.preempted_contexts)
        ):
            return
        receiver = self._current(self._receiver)
        await self._release(receiver, asyncio.get_running_loop().time() + app.RELEASE_MS / 1000)

    async def _tap_move(self, control: str) -> None:
        await self.hold_control(control, self._coordinator.motor_pulse_count * app.REFRESH_MS)

    async def move_back_up(self) -> None:
        await self._tap_move("back_up")

    async def move_back_down(self) -> None:
        await self._tap_move("back_down")

    async def move_legs_up(self) -> None:
        await self._tap_move("legs_up")

    async def move_legs_down(self) -> None:
        await self._tap_move("legs_down")

    move_head_up = move_back_up
    move_head_down = move_back_down
    move_feet_up = move_legs_up
    move_feet_down = move_legs_down
    move_back_stop = move_head_stop = move_legs_stop = move_feet_stop = stop_all

    async def _gesture(
        self,
        code: app.Code,
        *,
        press_ticks: int = 0,
        release_delay: int = app.REFRESH_MS + app.RELEASE_MS,
    ) -> None:
        receiver = self._current(self._receiver)
        cancel = self._coordinator.cancel_command
        submitted = False

        def on_submit() -> None:
            nonlocal submitted
            submitted = True

        try:
            if press_ticks:
                await cancellable(asyncio.sleep(press_ticks * app.REFRESH_MS / 1000), cancel)
            if cancel.is_set():
                note_frame_skipped()
                return
            await self._send(receiver, receiver.frame(code), on_submit=on_submit)
        finally:
            if submitted:
                await self._release(
                    receiver, asyncio.get_running_loop().time() + release_delay / 1000
                )

    async def send_preset(self, preset: app.Preset, *, save: bool = False) -> None:
        if save:
            if preset.save is None:
                raise invalid("aeroflex_control")
            await self._gesture(
                preset.save, press_ticks=app.LONG_TICKS, release_delay=app.REFRESH_MS
            )
        else:
            await self._gesture(
                preset.recall,
                release_delay=0 if preset.save is not None else app.REFRESH_MS + app.RELEASE_MS,
            )

    async def _preset(self, key: str, *, save: bool = False) -> None:
        if (preset := self.layout.presets.get(key)) is None:
            raise invalid("aeroflex_control")
        await self.send_preset(preset, save=save)

    @property
    def supports_preset_flat(self) -> bool:
        return "flat" in self.layout.presets

    async def preset_flat(self) -> None:
        await self._preset("flat")

    @property
    def supports_preset_zero_g(self) -> bool:
        return "zero_gravity" in self.layout.presets

    async def preset_zero_g(self) -> None:
        await self._preset("zero_gravity")

    @property
    def supports_preset_anti_snore(self) -> bool:
        return "anti_snore" in self.layout.presets

    async def preset_anti_snore(self) -> None:
        await self._preset("anti_snore")

    @property
    def supports_preset_tv(self) -> bool:
        return "tv" in self.layout.presets

    async def preset_tv(self) -> None:
        await self._preset("tv")

    @property
    def supports_preset_lounge(self) -> bool:
        return "lounge" in self.layout.presets

    async def preset_lounge(self) -> None:
        await self._preset("lounge")

    @property
    def supports_memory_presets(self) -> bool:
        return bool(self.layout.memory)

    @property
    def supports_memory_programming(self) -> bool:
        return bool(self.memory_slots_programmed_by_presets)

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(
            slot for slot, preset in enumerate(self.layout.memory, start=1)
            if preset.save is not None
        )

    @property
    def memory_slot_count(self) -> int:
        return len(self.layout.memory)

    def _memory(self, slot: int) -> app.Preset:
        if not 1 <= slot <= self.memory_slot_count:
            raise invalid("aeroflex_control")
        return self.layout.memory[slot - 1]

    async def preset_memory(self, memory_num: int) -> None:
        await self.send_preset(self._memory(memory_num))

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        await self.send_preset(self._memory(memory_num), save=True)

    @property
    def supports_lights(self) -> bool:
        return self.layout.light is not None and (not self._raw or self.layout.raw_light)

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.supports_lights

    @property
    def light_state_is_assumed(self) -> bool:
        return True

    async def lights_toggle(self) -> None:
        if not self.supports_lights or self.layout.light is None:
            raise invalid("aeroflex_control")
        await self._gesture(self.layout.light)

    @property
    def supports_massage(self) -> bool:
        return bool(self.layout.massage)

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_timer(self) -> bool:
        return self.supports_massage

    @property
    def massage_timer_options(self) -> list[int]:
        return list(app.MASSAGE_MINUTES)

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False

    async def set_massage_timer(self, minutes: int) -> None:
        if not self.supports_massage or minutes not in app.MASSAGE_MINUTES:
            raise invalid("aeroflex_control")
        with self.sent_state(MASSAGE_TIMER_MINUTES(minutes)):
            await self._gesture(app.MASSAGE_MINUTES[minutes])

    async def press_catalog_action(self, action: str) -> None:
        if action in self.layout.movement:
            await self._tap_move(action)
        elif (code := self.layout.massage_for(raw=self._raw).get(action)) is not None:
            await self._gesture(code)
        else:
            raise invalid("aeroflex_control")

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs = []
        for action, label, meaning in (
            ("both_up", "Raise head and feet", "head and feet up"),
            ("both_down", "Lower head and feet", "head and feet down"),
            ("lumbar_up", "Raise head and lumbar", "lumbar up"),
            ("lumbar_down", "Lower head and lumbar", "lumbar down"),
            ("tilt_up", "Increase tilt", "tilt up"),
            ("tilt_down", "Decrease tilt", "tilt down"),
            ("lounge_up", "Raise lounge position", "lounge up"),
            ("lounge_down", "Lower lounge position", "lounge down"),
        ):
            if action in self.layout.movement:
                specs.append(
                    catalog_button(
                        "aeroflex_" + action,
                        label,
                        partial(_press, action=action),
                        kind=Kind.MOTOR,
                        meaning=meaning,
                        hold=ControllerHoldSpec(action),
                    )
                )
        labels = {
            "zero_gravity": "Zero gravity",
            "lounge": "Lounge",
            "tv": "TV",
            "tilt": "Tilt",
            "anti_snore": "Anti-snore",
            "head_lumbar": "Head and lumbar",
        }
        for key, preset in self.layout.presets.items():
            if key in ("head_lumbar", "tilt"):
                specs.append(
                    catalog_button(
                        "aeroflex_" + key,
                        labels[key],
                        partial(_preset_button, key=key),
                        kind=Kind.PRESET,
                    )
                )
            if preset.save is not None:
                specs.append(
                    save_button(
                        "aeroflex_save_" + key,
                        "Save " + display_label(labels[key], mid_sentence=True),
                        partial(_preset_button, key=key, save=True),
                        enforce_confirmation=True,
                    )
                )
        for slot in sorted(self.memory_slots_programmed_by_presets):
            specs.append(
                save_button(
                    f"program_memory_{slot}",
                    f"Save memory {slot}",
                    lambda ctrl, n=slot: ctrl.program_memory(n),
                    confirmed_press_fn=lambda ctrl, n=slot: ctrl.program_memory_confirmed(n),
                    requires_confirmation=True,
                    enforce_confirmation=True,
                    cancel_movement=False,
                )
            )
        massage_labels = {
            "massage_start": "Start massage",
            "massage_mode": "Cycle massage mode",
            "massage_up": "Increase massage intensity",
            "massage_down": "Decrease massage intensity",
            "massage_head_up": "Increase head massage",
            "massage_feet_up": "Increase foot massage",
            "massage_feet_down": "Decrease foot massage",
        }
        for key in self.layout.massage_for(raw=self._raw):
            specs.append(
                catalog_button(
                    "aeroflex_" + key,
                    massage_labels[key],
                    partial(_press, action=key),
                    kind=Kind.MASSAGE,
                )
            )
        return tuple(spec for spec in specs if spec is not None)
