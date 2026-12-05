"""The iloom app's fixed Linak BLE roles and callback-paced controls."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Any

from ...card import CARD_HIDDEN
from ...codec.linak import control_frame, gap_name, global_stop
from ...command_scheduler import current_command_context, note_frame_skipped
from ...const import LINAK_CONTROL_CHAR_UUID, LINAK_CONTROL_SERVICE_UUID, LINAK_DEVICE_NAME_UUID
from ...errors import BedNotConnectedError
from ...profiles.linak import ILOOM, ILOOM_MOTORS
from ...state_keys import UNDER_BED_LIGHTS_ON
from ..base import BedController, ProfileExecution, require_controller
from ..cancellation import settled
from ..catalog_buttons import Kind, catalog_button, unique_buttons
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    MotorControlSpec,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..lifecycle import ControllerSession

_GAP_SERVICE = "00001800-0000-1000-8000-00805f9b34fb"
_RELEASE = "iloom_release"


async def _tap(control: str, controller: BedController) -> None:
    await require_controller(controller, IloomController).tap(control)


class IloomController(ProfileExecution, BedController):
    profile = ILOOM

    @property
    def control_characteristic_uuid(self) -> str:
        return LINAK_CONTROL_CHAR_UUID

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return len(ILOOM.memory_opcodes)

    @property
    def memory_slot_names(self) -> tuple[str, ...]:
        return ILOOM.memory_names

    @property
    def supports_lights(self) -> bool:
        return True

    @property
    def supports_discrete_light_control(self) -> bool:
        return True

    @property
    def supports_device_rename(self) -> bool:
        return True

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return (*ILOOM_MOTORS, *(f"memory_{slot}" for slot in range(1, self.memory_slot_count + 1)))

    @staticmethod
    def _timed_move(axis: str) -> Callable[[BedController, bool, int], Coroutine[Any, Any, None]]:
        async def timed(controller: BedController, up: bool, ms: int) -> None:
            await require_controller(controller, IloomController).hold_control(
                f"{axis}_{'up' if up else 'down'}", ms,
            )
        return timed

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            replace(
                spec,
                translation_key="feet" if spec.key == "legs" else spec.translation_key,
                hold=ControllerMotorHoldSpec(f"{spec.key}_up", f"{spec.key}_down", stop_scope="side"),
                timed_move_fn=self._timed_move(spec.key),
            )
            for spec in super().motor_control_specs
            if spec.key in ("back", "legs")
        )

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        if key.startswith("preset_memory_"):
            control = key.removeprefix("preset_")
            if control in self.held_control_options:
                return ControllerHoldSpec(control, release_button_key=_RELEASE)
        return None

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            *unique_buttons(
                catalog_button(
                    control, label, partial(_tap, control), kind=Kind.MOTOR,
                    hold=ControllerHoldSpec(control, release_button_key=_RELEASE),
                )
                for control, label in (("all_up", "All motors up"), ("all_down", "All motors down"))
            ),
            ControllerButtonSpec(
                _RELEASE, "Release held control", lambda ctrl: ctrl.stop_all(),
                translation_key="aminach_release", release_only=True, card=CARD_HIDDEN,
            ),
        )

    def _live_client(self) -> BleakClient:
        client = self.client
        if client is None or not client.is_connected:
            raise BedNotConnectedError()
        return client

    @staticmethod
    def _role(client: BleakClient, service_uuid: str, char_uuid: str) -> BleakGATTCharacteristic:
        service = client.services.get_service(service_uuid)
        char = service.get_characteristic(char_uuid) if service is not None else None
        if char is None or not {"write", "write-without-response"}.intersection(char.properties):
            raise BedNotConnectedError("bed_missing_service")
        return char

    async def async_discover_capabilities(self) -> None:
        self._role(self._live_client(), LINAK_CONTROL_SERVICE_UUID, LINAK_CONTROL_CHAR_UUID)

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    async def _write(
        self, client: BleakClient, frame: bytes, event: asyncio.Event, *,
        gap_name_write: bool = False, repeats: int = 1, delay_ms: int = 100,
    ) -> None:
        if self.client is not client or not client.is_connected:
            raise BedNotConnectedError()
        service, uuid = (
            (_GAP_SERVICE, LINAK_DEVICE_NAME_UUID) if gap_name_write
            else (LINAK_CONTROL_SERVICE_UUID, LINAK_CONTROL_CHAR_UUID)
        )
        char = self._role(client, service, uuid)
        await self._write_gatt_with_retry(
            uuid, frame, cancel_event=event, characteristic=char,
            response="write-without-response" not in char.properties,
            expected_client=client, repeat_count=repeats, repeat_delay_ms=delay_ms,
            track_command_write=True, settle_write=True,
        )

    async def write_command(
        self, command: bytes, repeat_count: int = 1, repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._write(
            self._live_client(), command,
            cancel_event if cancel_event is not None else self._coordinator.cancel_command,
            repeats=repeat_count, delay_ms=repeat_delay_ms,
        )

    @staticmethod
    async def _wait(event: asyncio.Event, seconds: float) -> bool:
        if seconds > 0:
            try:
                await asyncio.wait_for(event.wait(), seconds)
            except TimeoutError:
                return False
        return event.is_set()

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported("this held control")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        if control in ILOOM_MOTORS:
            opcode = ILOOM_MOTORS[control]
        else:
            opcode = ILOOM.memory_opcodes[int(control.removeprefix("memory_")) - 1]
        event, client = self._coordinator.cancel_command, self._live_client()
        frame = control_frame(opcode)
        interval = ILOOM.refresh_ms / 1000
        loop = asyncio.get_running_loop()
        next_tick = loop.time() + interval
        end = next_tick - interval + self.leased_hold_ms(duration_ms) / 1000
        context = current_command_context()

        async def release() -> None:
            await asyncio.sleep(ILOOM.release_delay_ms / 1000)
            await self._write(client, global_stop(), asyncio.Event())
            if context is not None:
                context.cleanup_stop_sent = True

        async with self.releasing(release):
            if event.is_set():
                note_frame_skipped()
                return
            while next_tick <= end + 1e-9:
                if await self._wait(event, next_tick - loop.time()):
                    note_frame_skipped()
                    return
                await self._write(client, frame, event)
                next_tick += interval
                # Skip elapsed ticks rather than stack overdue movements.
                if next_tick < loop.time():
                    next_tick = loop.time() + interval
            await self._wait(event, end - loop.time())

    async def tap(self, control: str) -> None:
        await self.hold_control(control, self._coordinator.motor_pulse_count * ILOOM.refresh_ms)

    async def move_back_up(self) -> None:
        await self.tap("back_up")

    async def move_back_down(self) -> None:
        await self.tap("back_down")

    async def move_legs_up(self) -> None:
        await self.tap("legs_up")

    async def move_legs_down(self) -> None:
        await self.tap("legs_down")

    async def stop_all(self) -> None:
        await self._write(self._live_client(), global_stop(), asyncio.Event())

    move_back_stop = move_legs_stop = move_head_stop = move_feet_stop = stop_all

    async def _unsupported_motion(self) -> None:
        raise self.not_supported("this movement")

    move_head_up = move_head_down = move_feet_up = move_feet_down = preset_flat = _unsupported_motion

    async def preset_memory(self, memory_num: int) -> None:
        await self.recall_memory(memory_num, hold_ms=30_000)

    async def recall_memory(self, slot: int, *, hold_ms: int) -> None:
        await self.hold_control(f"memory_{slot}", hold_ms)

    async def program_memory(self, memory_num: int) -> None:
        if not 1 <= memory_num <= self.memory_slot_count:
            raise self.not_supported("this memory slot")
        client, event = self._live_client(), self._coordinator.cancel_command
        await self._write(client, global_stop(), event)
        if await self._wait(event, ILOOM.save_gap_ms / 1000):
            note_frame_skipped()
            return

        async def save() -> None:
            await self._write(client, control_frame(ILOOM.save_opcode), asyncio.Event())
            await asyncio.sleep(ILOOM.save_gap_ms / 1000)
            await self._write(client, control_frame(ILOOM.memory_opcodes[memory_num - 1]), asyncio.Event())

        # After arming Store, finish the selected slot on this connection.
        await settled(save(), eager_start=True)

    async def lights_on(self) -> None:
        with self.sent_state(UNDER_BED_LIGHTS_ON(True)):
            await self.write_command(control_frame(ILOOM.light_on))

    async def lights_off(self) -> None:
        with self.sent_state(UNDER_BED_LIGHTS_ON(False)):
            await self.write_command(control_frame(ILOOM.light_off))

    def validate_device_rename(self, name: str) -> None:
        gap_name(name)

    async def rename_device(self, name: str) -> None:
        await self._write(self._live_client(), gap_name(name), self._coordinator.cancel_command, gap_name_write=True)

    def _format_command_trace_payload(self, command: bytes) -> dict[str, Any] | None:
        if command.isascii() and all(0x20 <= value <= 0x7E for value in command):
            return {"redacted": True, "length": len(command), "action": "Rename Bluetooth device"}
        return super()._format_command_trace_payload(command)
