"""Aeroflex Bed over the three fixed Richmat Bluetooth routes."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...bluetooth_transport import async_last_advertised_local_name
from ...card import CardRole, CardSection, motor_card
from ...codec import richmat
from ...command_scheduler import (
    Delivery,
    current_command_context,
    delivered,
    note_frame_skipped,
    note_write_not_counted,
)
from ...const import CONF_AEROFLEX_RECEIVER, CONF_AEROFLEX_TRANSPORT, CONF_PRODUCT_TYPE
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, invalid
from ...execution import ExecutionCapabilities
from ...labels import display_label
from ...profiles import aeroflex_bed as app
from ...profiles.aeroflex_bed_catalog import ALARM_TAGS, layout_for
from ...profiles.richmat_stop import StopKeys, stop_keys
from ...state_keys import (
    LIGHT_TIMER_OPTION,
    MASSAGE_TIMER_MINUTES,
    UNDER_BED_LIGHTS_ON,
    UNDER_BED_LIGHTS_RGB,
)
from ..base import CONTROLLER_GESTURE_RELEASE, BedController
from ..cancellation import cancellable, settled
from ..catalog_buttons import Kind, catalog_button, save_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerSelectSpec,
    MotorControlSpec,
)
from ..richmat_classic.protocol import ALARM_QUERY, AROMA_QUERY, INITIALIZE, LAMP_QUERY, aroma
from ..richmat_stop import RichmatStop, ends_position
from .labels import drawn_label, resource_label

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)
_WRITE_SETTLEMENT_SECONDS: Final = 0.2
_HEAD_FOOT: Final = StateKey[str | None]("aeroflex_head_foot")
_FLAGS: Final = {
    bytes.fromhex("6e09010078"): "alarm",
    bytes.fromhex("6e0e00017d"): "led_off",
    bytes.fromhex("6e0e00037f"): "led_on",
    bytes.fromhex("6e1a000189"): "aroma",
}
_SETTING_REPLIES: Final = {
    bytes.fromhex("6e07010177"): "alarm_set",
    bytes.fromhex("6e07010278"): "alarm_cancel",
    bytes.fromhex("6e1a00028a"): "aroma_saved",
    bytes.fromhex("6e1a00038b"): "aroma_failed",
}
# AlarmClockActivity recognizes these presets. It ignores OTRM's Memory 1 tag.
_ALARMS: Final = {
    "tv": {None: 0x58, "both": 0x77},
    "anti_snore": {None: 0x46, "both": 0x78, "head": 0x7B, "feet": 0x7E},
    "zero_g": {None: 0x45, "both": 0x79, "head": 0x7C, "feet": 0x7F},
    "none": {"both": 0x5D, "head": 0x4C, "feet": 0x4E},
}


# Held catalog moves with a shared motor row the shared description does not know.
_MOTOR_ROWS: Final = {"motor 3+4 tilt": "motors_3_4_tilt"}
# Catalog labels that move motors: "Motor 1 up 2 down", "Motor 2 up once".
_MOTION_LABEL: Final = re.compile(r"^Motors? .*\b(?:up|down)\b", re.IGNORECASE)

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
        or layout not in app.LAYOUT_LABELS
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


class AeroflexBedController(RichmatStop):
    """One confirmed layout and a writer captured for each admitted operation."""

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        layout = coordinator.entry.data.get(CONF_PRODUCT_TYPE)
        transport = coordinator.entry.data.get(CONF_AEROFLEX_TRANSPORT)
        if not isinstance(layout, str) or layout not in app.LAYOUT_LABELS or transport not in app.ROUTES:
            raise invalid("aeroflex_selection")
        self._layout_name = layout
        self._raw = transport == "n1"
        self.layout = layout_for(layout, raw=self._raw)
        self._receiver: Receiver | None = None
        self._unconfirmed_receiver: Receiver | None = None
        self._subscribed = False
        self._head = True
        self._flags: set[str] = set()
        self._led_discovered = False
        self._led_on: bool | None = None
        self._led_reports = 0
        self._reply: tuple[frozenset[str], asyncio.Future[str]] | None = None

    @property
    def persisted_app_state_key(self) -> str:
        return self._layout_name

    @property
    def persisted_app_state(self) -> Mapping[str, object]:
        return {"led_discovered": self._led_discovered}

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        self._led_discovered = state.get("led_discovered") is True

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
            packet = bytes(data)
            self.forward_raw_notification(receiver.receive.uuid, packet)
            if flag := _FLAGS.get(packet):
                self._flags.add(flag)
                if flag.startswith("led_"):
                    self._led_discovered = True
                    self._led_reports += 1
                    self._led_on = flag == "led_on"
                    self.forward_controller_state_update(UNDER_BED_LIGHTS_ON, self._led_on)
            if self._reply is not None and (reply := _SETTING_REPLIES.get(packet)) in self._reply[0]:
                result = self._reply[1]
                if not result.done():
                    result.set_result(reply)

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
            if self._subscribed and self._led_discovered:
                await self._probe_lamp(receiver)
            if self._layout_name == "GVRM":
                self.forward_controller_state_update(_HEAD_FOOT, "head" if self._head else "foot")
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
        had_led = self._led_on is not None
        self._flags.clear()
        self._led_on = None
        if self._reply is not None and not self._reply[1].done():
            self._reply[1].cancel()
        self._reply = None
        if had_led:
            self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(None), UNDER_BED_LIGHTS_RGB(None), LIGHT_TIMER_OPTION(None))

    @property
    def requires_connection_reset(self) -> bool:
        return (
            self._unconfirmed_receiver is not None
            and self.client is self._unconfirmed_receiver.client
        )

    def _current(self, receiver: Receiver | None, *, release: bool = False) -> Receiver:
        if (
            receiver is None
            or self._receiver is not receiver
            or self.client is not receiver.client
            or not receiver.client.is_connected
        ):
            raise BedNotConnectedError("aeroflex_gatt")
        # An unanswered write bars new commands, never STOP.
        if self._unconfirmed_receiver is receiver and not release:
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
        # Retire this link before unlocking so that no new press can be mistaken
        # for a continuation of the timed-out operation.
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
        release: bool = False,
        on_submit: Callable[[], None] | None = None,
        on_write: Callable[[], None] | None = None,
        repeat_count: int = 1,
        repeat_delay_ms: int = app.REFRESH_MS,
        cancel_event: asyncio.Event | None = None,
        check: Callable[[], None] | None = None,
    ) -> None:
        def require_current() -> None:
            self._current(receiver, release=release)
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
            on_submit=self._submits(frame, on_submit),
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
                and self.client is receiver.client
                and receiver.client.is_connected
            )

        async def cleanup() -> None:
            await asyncio.sleep(max(0, when - asyncio.get_running_loop().time()))
            if not can_release():
                return

            def released() -> None:
                # After an unanswered write this reply may be that write's.
                if self._unconfirmed_receiver is receiver:
                    raise BedNotConnectedError("aeroflex_write_unconfirmed")
                if (context := current_command_context()) is not None:
                    context.cleanup_stop_sent = True

            await self._send(
                receiver, receiver.frame(app.Code(richmat.STOP)), cleanup=True, release=True,
                on_write=released,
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
            if spec.key in ("back", "legs") and all(f"{spec.key}_{direction}" in self.layout.movement for direction in ("up", "down"))
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(action for action in self.layout.movement if self._action_available(action))

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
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

    @property
    def stop_keys(self) -> StopKeys | None:
        presets = (*self.layout.presets.values(), *self.layout.memory)
        codes = (
            *self.layout.movement.values(),
            *(preset.recall for preset in presets if preset is not None),
        )
        return stop_keys(
            {
                code.framed: code.raw if self._raw and code.raw is not None else code.framed
                for code in codes
            },
            # The app's spoken "stop" is 47, whichever remote is open.
            sends_all_off=True, remote=self._layout_name, one_byte=self._raw,
        )

    async def _write_stop_key(self, code: int) -> None:
        receiver = self._current(self._receiver, release=True)
        await self._send(receiver, receiver.frame(app.Code(code)), cleanup=True, release=True)

    @ends_position
    async def stop_all(self) -> None:
        context = current_command_context()
        if CONTROLLER_GESTURE_RELEASE.get() or (
            context is not None and any(c.cleanup_stop_sent for c in context.preempted_contexts)
        ):
            return
        receiver = self._current(self._receiver, release=True)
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
        return any(self.layout.memory)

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
            if preset is not None and preset.save is not None
        )

    @property
    def memory_slot_count(self) -> int:
        return len(self.layout.memory)

    def _memory(self, slot: int) -> app.Preset:
        if not 1 <= slot <= self.memory_slot_count or (preset := self.layout.memory[slot - 1]) is None:
            raise invalid("aeroflex_control")
        return preset

    def is_memory_slot_recallable(self, memory_num: int) -> bool:
        return 1 <= memory_num <= self.memory_slot_count and self.layout.memory[memory_num - 1] is not None

    def is_memory_slot_programmable(self, memory_num: int) -> bool:
        return memory_num in self.memory_slots_programmed_by_presets

    async def preset_memory(self, memory_num: int) -> None:
        await self.send_preset(self._memory(memory_num))

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        await self.send_preset(self._memory(memory_num), save=True)

    @property
    def supports_lights(self) -> bool:
        return self.supports_light_toggle_control or self.supports_light_color_control

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.layout.light is not None and (not self._raw or self.layout.raw_light)

    @property
    def light_state_is_assumed(self) -> bool:
        return not self.supports_light_state_feedback

    async def lights_toggle(self) -> None:
        if not self.supports_light_toggle_control or self.layout.light is None:
            raise invalid("aeroflex_control")
        await self._gesture(
            self.layout.light,
            release_delay=0 if self.layout.light_off else app.REFRESH_MS + app.RELEASE_MS,
        )

    @property
    def has_dynamic_controller_entities(self) -> bool:
        return True

    @property
    def retained_entity_keys(self) -> frozenset[tuple[str, str]]:
        return frozenset({
            ("light", "under_bed_lights"), ("light", "under_bed_lights_assumed"),
            ("select", "light_timer"),
        })

    @property
    def supports_light_state_feedback(self) -> bool:
        return self._led_on is not None

    @property
    def supports_light_color_control(self) -> bool:
        return self._led_discovered

    @property
    def supports_explicit_light_on_control(self) -> bool:
        return self._led_discovered and self.supports_light_toggle_control

    @property
    def supports_explicit_light_off_control(self) -> bool:
        return self.layout.light_off is not None or self.supports_explicit_light_on_control

    @property
    def supported_color_mode(self) -> str | None:
        return "rgb" if self.supports_light_color_control else None

    @property
    def publishes_rgb_light_state(self) -> bool:
        return True

    async def lights_on(self) -> None:
        await self._set_light_power(True)

    async def lights_off(self) -> None:
        await self._set_light_power(False)

    async def _set_light_power(self, on: bool) -> None:
        receiver = self._current(self._receiver)
        off = None if on else self.layout.light_off
        if off is None:
            if not self.supports_light_toggle_control:
                raise NotImplementedError
            await self._require_lamp(receiver)
            if self._led_on is on:
                return
        reports = self._led_reports

        def remember(delivery: Delivery) -> None:
            if (
                delivery is Delivery.SENT and self._receiver is receiver
                and self._led_reports == reports and self._led_on is not None
            ):
                self._led_on = on

        with (
            self.sent_state(
                UNDER_BED_LIGHTS_ON(on),
                is_current=lambda: self._receiver is receiver and self._led_reports == reports,
            ),
            delivered(remember),
        ):
            if off is None:
                await self.lights_toggle()
            else:
                await self._gesture(off, press_ticks=app.LONG_TICKS, release_delay=app.REFRESH_MS)

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        receiver = self._current(self._receiver)
        await self._require_lamp(receiver)
        with self.sent_state(UNDER_BED_LIGHTS_RGB(rgb_color), is_current=lambda: self._receiver is receiver):
            await self._send(receiver, richmat.rgb(*rgb_color))
            await self._setting_delay(150)

    @property
    def supports_light_timer(self) -> bool:
        return self._led_discovered

    @property
    def light_timer_options(self) -> list[str]:
        return list(app.LIGHT_TIMERS)

    async def set_light_timer(self, timer_option: str) -> None:
        if timer_option not in app.LIGHT_TIMERS:
            raise invalid("option_unavailable")
        receiver = self._current(self._receiver)
        await self._require_lamp(receiver)
        seconds = app.LIGHT_TIMERS[timer_option]
        with self.sent_state(LIGHT_TIMER_OPTION(timer_option), is_current=lambda: self._receiver is receiver):
            await self._send(receiver, richmat.light_timer(seconds >> 8, seconds & 255))

    async def _probe_lamp(self, receiver: Receiver) -> None:
        if self._led_on is None:
            await self._send(receiver, LAMP_QUERY, cleanup=True)
            if self._led_on is None:
                await self._setting_delay(500)
            self._current(receiver)

    async def _require_lamp(self, receiver: Receiver) -> None:
        if not self._led_discovered:
            raise NotImplementedError
        await self._probe_lamp(receiver)
        if self._led_on is None:
            raise invalid("aeroflex_settings")

    async def _setting_delay(self, milliseconds: int) -> None:
        await cancellable(asyncio.sleep(milliseconds / 1000), self._coordinator.cancel_command)

    async def async_refresh_diagnostics(self) -> None:
        receiver = self._current(self._receiver)
        packets = (ALARM_QUERY, LAMP_QUERY, AROMA_QUERY) if self.alarm_capability else (LAMP_QUERY, AROMA_QUERY)
        for packet in packets:
            await self._send(receiver, packet)
            await self._setting_delay(500)

    async def _require_setting(self, receiver: Receiver, flag: str, query: bytes) -> None:
        if flag in self._flags:
            return
        await self._send(receiver, query, cleanup=True)
        await self._setting_delay(500)
        self._current(receiver)
        if flag not in self._flags:
            raise invalid("aeroflex_settings")

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        tags = ALARM_TAGS.get(self._layout_name, frozenset())
        zones = tuple(
            zone for zone in ("both", "head", "feet")
            if zone in tags or zone == "both" and {"head", "feet"}.issubset(tags)
        )
        actions = tuple(name for name in _ALARMS if name in tags or name == "none" and zones)
        if not actions:
            return None
        return AlarmCapability(wake_actions=actions, massage=bool(zones), massage_zones=zones, live_check=True)

    def _alarm_operand(self, alarm: AlarmRequest) -> int:
        if not alarm.enabled:
            return 0
        zone = (alarm.massage_zone or "both") if alarm.massage else None
        code = _ALARMS.get(alarm.wake_action, {}).get(zone)
        if code is None:
            raise invalid("aeroflex_settings")
        return code

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        self._alarm_operand(alarm)

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        if self.alarm_capability is None:
            raise invalid("aeroflex_settings")
        await self._require_setting(self._current(self._receiver), "alarm", ALARM_QUERY)

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        receiver = self._current(self._receiver)
        if self.alarm_capability is None or "alarm" not in self._flags:
            raise invalid("aeroflex_settings")
        minutes = alarm.minutes_until(dt_util.now()) if alarm.enabled else 0
        frames = richmat.countdown(minutes, self._alarm_operand(alarm))
        expected = "alarm_set" if alarm.enabled else "alarm_cancel"
        await self._write_settings(receiver, frames, 300, expected)

    @staticmethod
    def validate_aroma(times: tuple[int, int, int]) -> None:
        if any(not 1 <= value <= limit for value, limit in zip(times, (60, 60, 12), strict=True)):
            raise invalid("aeroflex_settings")

    async def set_aroma(self, times: tuple[int, int, int]) -> None:
        self.validate_aroma(times)
        receiver = self._current(self._receiver)
        await self._require_setting(receiver, "aroma", AROMA_QUERY)
        frames = tuple(aroma(code, value) for code, value in zip((0x1B, 0x1C, 0x1D), times, strict=True))
        await self._write_settings(receiver, frames, 150, "aroma_saved", rejected="aroma_failed")

    async def _write_settings(
        self, receiver: Receiver, frames: tuple[bytes, ...], spacing_ms: int, expected: str,
        *, rejected: str | None = None,
    ) -> None:
        for frame in frames[:-1]:
            await self._send(receiver, frame)
            await self._setting_delay(spacing_ms)
        reply: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        self._reply = (frozenset({expected, rejected} if rejected else {expected}), reply)
        try:
            await self._send(receiver, frames[-1])
            result = await cancellable(asyncio.wait_for(reply, 2), self._coordinator.cancel_command)
            self._current(receiver)
            if result != expected:
                raise invalid("aeroflex_settings_reply")
        except TimeoutError as error:
            raise invalid("aeroflex_settings_reply") from error
        finally:
            if not reply.done():
                reply.cancel()
            if self._reply is not None and self._reply[1] is reply:
                self._reply = None

    @property
    def supports_massage(self) -> bool:
        return bool(self.layout.massage or self.layout.timers or self.layout.massage_off)

    @property
    def supports_massage_off_control(self) -> bool:
        return self.layout.massage_off is not None

    async def massage_off(self) -> None:
        if self.layout.massage_off is None:
            raise NotImplementedError
        await self._gesture(
            self.layout.massage_off, press_ticks=app.LONG_TICKS, release_delay=app.REFRESH_MS,
        )

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_timer(self) -> bool:
        return bool(self._massage_timers)

    @property
    def _massage_timers(self) -> dict[int, app.Code]:
        if self._layout_name in app.LAYOUTS:
            return app.MASSAGE_MINUTES if self.supports_massage else {}
        return self.layout.timers

    @property
    def massage_timer_options(self) -> list[int]:
        return list(self._massage_timers)

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False

    async def set_massage_timer(self, minutes: int) -> None:
        if (code := self._massage_timers.get(minutes)) is None:
            raise invalid("aeroflex_control")
        with self.sent_state(MASSAGE_TIMER_MINUTES(minutes)):
            await self._gesture(code)

    async def press_catalog_action(self, action: str) -> None:
        if action in self.layout.movement:
            await self._tap_move(action)
        elif (code := self.layout.massage_for(raw=self._raw).get(action)) is not None:
            await self._gesture(code)
        else:
            raise invalid("aeroflex_control")

    def _action_available(self, key: str) -> bool:
        action = self.layout.actions.get(key)
        return action is None or not action.head_only or self._head

    def controller_button_available(self, key: str) -> bool:
        return self._action_available(key.removeprefix("aeroflex_").removeprefix("save_"))

    async def _press_layout_action(self, key: str, *, save: bool = False) -> None:
        action = self.layout.actions[key]
        if not self._action_available(key):
            raise invalid("aeroflex_control")
        code = action.save if save else action.code
        if code is None:
            raise invalid("aeroflex_control")
        if action.held and not save:
            await self._tap_move(key)
        else:
            await self._gesture(
                code, press_ticks=app.LONG_TICKS if save else 0,
                release_delay=app.REFRESH_MS if save else action.release_delay_ms,
            )

    @staticmethod
    async def _layout_button(controller: BedController, *, key: str, save: bool = False) -> None:
        assert isinstance(controller, AeroflexBedController)
        await controller._press_layout_action(key, save=save)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if self._layout_name != "GVRM":
            return ()
        return (ControllerSelectSpec(
            "aeroflex_head_foot", "richmat_classic_head_foot", _HEAD_FOOT,
            ("head", "foot"), self._select_head_foot,
        ),)

    @staticmethod
    async def _select_head_foot(controller: BedController, value: str) -> None:
        assert isinstance(controller, AeroflexBedController)
        controller._head = value == "head"
        controller.forward_controller_state_update(_HEAD_FOOT, value)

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
        for key, code in self.layout.massage_for(raw=self._raw).items():
            # A3RM's light key was released as "massage_head_up".
            drawn = drawn_label(self._layout_name, code.framed) if self._raw else None
            specs.append(
                catalog_button(
                    "aeroflex_" + key,
                    drawn or massage_labels.get(key, resource_label(key)),
                    partial(_press, action=key),
                    kind=None if drawn else Kind.MASSAGE,
                )
            )
        for key in self.layout.movement:
            if not key.startswith("motor_"):
                continue
            motor, direction = key.removeprefix("motor_").rsplit("_", 1)
            label = "Motors 3 and 4" if motor == "3_motor_4" else f"Motor {motor}"
            specs.append(catalog_button(
                f"aeroflex_{key}", f"{label} {direction}",
                partial(_press, action=key), kind=Kind.MOTOR, hold=ControllerHoldSpec(key),
            ))
        for key, action in self.layout.actions.items():
            if action.code is not None:
                confirm = action.reset or action.label.lower().startswith("save ")
                kind = Kind.PRESET if action.save is not None else None
                if kind is None and _MOTION_LABEL.search(action.label):
                    # A held motor move, or a one-touch move to a position.
                    kind = Kind.MOTOR if action.held else Kind.PRESET
                spec = catalog_button(
                    f"aeroflex_{key}", action.label, partial(self._layout_button, key=key),
                    kind=kind,
                    hold=ControllerHoldSpec(key) if action.held else None,
                    requires_confirmation=confirm, enforce_confirmation=confirm,
                )
                if spec is not None and kind is Kind.MOTOR and spec.card.section is CardSection.UTILITY:
                    part, _, direction = action.label.lower().rpartition(" ")
                    if (motor := _MOTOR_ROWS.get(part)) is not None:
                        # The app's tilt pair has the shared row its labels name.
                        spec = replace(
                            spec, translation_key=f"{motor}_{direction}",
                            translation_placeholders=None,
                            card=motor_card(motor, CardRole(direction)),
                        )
                specs.append(spec)
            if action.save is not None:
                specs.append(save_button(
                    f"aeroflex_save_{key}", f"Save {display_label(action.label, mid_sentence=True)}",
                    partial(self._layout_button, key=key, save=True), enforce_confirmation=True,
                ))
        specs.append(ControllerButtonSpec(
            "aeroflex_refresh_settings", "Refresh bed settings", lambda c: c.async_refresh_diagnostics(),
            translation_key="smart_base_query", diagnostic=True, inspection=True, cancel_movement=False,
        ))
        return tuple(spec for spec in specs if spec is not None)
