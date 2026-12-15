"""iCtrl X1 receiver selection, held controls and per-device local positions."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from contextlib import nullcontext, suppress
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Final

from bleak import BleakClient, BleakError
from bleak.backends.characteristic import BleakGATTCharacteristic
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.util import dt as dt_util

from ..app_session import app_session
from ..card import CARD_PRESETS
from ..codec import ictrl_x1 as codec
from ..const import BED_TYPE_ICTRL_X1
from ..controller_state import StateKey
from ..errors import BedNotConnectedError, failed, invalid
from ..profiles.ictrl_x1 import X1, Layout, X1Profile, select_layout
from .base import BedController, ProfileExecution, require_controller
from .cancellation import cancellable, settled
from .catalog_buttons import save_button
from .entity_specs import (
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
)
from .gatt_write import GattWriteDeadlineExpired, gatt_write_deadline
from .lifecycle import ControllerSession

if TYPE_CHECKING:
    from ..coordinator import AdjustableBedCoordinator

RECEIVED: Final = StateKey[datetime]("ictrl_position_received")
PENDING: Final = StateKey[bool | None]("ictrl_preset_pending")
# Bound HA's wait for a notification. The app has no effective reply timeout.
_REPLY_TIMEOUT: Final = 5.0


@dataclass(slots=True)
class _Session:
    layout: Layout | None = None
    slots: dict[int, bytes] = field(default_factory=dict)


class ICtrlX1Controller(ProfileExecution[X1Profile], BedController):
    """One device, with a layout selected at entry and one global release."""

    profile = X1

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self.session = app_session(coordinator.hass, coordinator.address, BED_TYPE_ICTRL_X1, _Session)
        self._link: BleakClient | None = None
        self._subscribed: BleakGATTCharacteristic | None = None
        self._entry: asyncio.Event | None = None
        self._capture: asyncio.Future[bytes | None] | None = None
        self._unanswered = False
        self._target_pending = False
        self._manual_disconnect = False

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.WRITE

    @property
    def requires_connection_reset(self) -> bool:
        # No request identifier distinguishes a late snapshot from the next one.
        return self._unanswered

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def has_dynamic_controller_entities(self) -> bool:
        return True

    @property
    def has_dynamic_buttons(self) -> bool:
        return True

    @property
    def controller_entity_discovery_complete(self) -> bool:
        return self.session.layout is not None

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "layout": self.session.layout.number if self.session.layout else None,
            "saved_slots": sorted(self.session.slots),
        }

    def _characteristic(self, uuid: str) -> BleakGATTCharacteristic:
        link = self._link
        if link is None or link is not self.client or not link.is_connected:
            raise BedNotConnectedError
        service = link.services.get_service(codec.SERVICE)
        char = service.get_characteristic(uuid) if service else None
        if char is None or (
            uuid == codec.WRITE and not {"write", "write-without-response"}.intersection(char.properties)
        ):
            raise BedNotConnectedError("ictrl_gatt_missing")
        return char

    async def write_command(
        self, command: bytes, repeat_count: int = 1, repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
        *, on_submit: Callable[[], None] | None = None,
    ) -> None:
        char = self._characteristic(codec.WRITE)
        await self._write_gatt_with_retry(
            codec.WRITE, command, repeat_count, repeat_delay_ms, cancel_event,
            characteristic=char, response="write" in char.properties,
            expected_client=self._link, settle_write=True,
            track_command_write=self._entry is None, on_submit=on_submit,
        )

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._link = session.client
        self._unanswered = False
        self._manual_disconnect = False
        self._entry = asyncio.Event()
        try:
            self._characteristic(codec.NOTIFY)
            await self.write_command(codec.QUERY, cancel_event=asyncio.Event())
            await session.async_start_notify()
            async with asyncio.timeout(_REPLY_TIMEOUT):
                await self._entry.wait()
        except TimeoutError as exc:
            raise BedNotConnectedError("ictrl_no_reply") from exc
        finally:
            self._entry = None
        self.forward_controller_state_updates(PENDING(False))

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if self._subscribed is not None:
            return
        char = self._characteristic(codec.NOTIFY)
        link = self._link
        assert link is not None
        self._subscribed = char

        def receive(_sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if self._subscribed is char and self.client is link and link.is_connected:
                self._notification(bytes(data))

        async with self._ble_lock:
            await link.start_notify(char, receive)

    def _notification(self, data: bytes) -> None:
        self.forward_raw_notification(codec.NOTIFY, data)
        if self._entry is not None:
            layout = select_layout(data, self.session.layout)
            if layout is not None:
                self.session.layout = layout
                self._entry.set()
            return
        if codec.restores_controls(data):
            self._target_pending = False
            self.forward_controller_state_updates(PENDING(False))
        if self._capture is not None and not self._capture.done():
            if (position := codec.snapshot(data)) is not None:
                self._capture.set_result(position)
                self.forward_controller_state_updates(RECEIVED(dt_util.utcnow()))

    def on_connection_release(self, reason: str) -> None:
        self._manual_disconnect = reason == "intentional"

    def on_disconnect(self) -> None:
        self._link = self._subscribed = None
        if self._target_pending:
            self._target_pending = False
            self.forward_controller_state_updates(PENDING(None))
        if self._capture is not None and not self._capture.done():
            self._capture.set_result(None)

    async def stop_notify(self) -> None:
        link, char = self._link, self._subscribed
        if char is not None and link is not None and link is self.client and link.is_connected:
            try:
                if self._manual_disconnect:
                    await self.stop_all()
            finally:
                self._subscribed = None
                await link.stop_notify(char)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec(
                "ictrl_position_received", "ictrl_position_received", RECEIVED,
                "mdi:clock-outline", device_class=SensorDeviceClass.TIMESTAMP,
            ),
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (
            ControllerStateBinarySensorSpec(
                "ictrl_preset_pending", "ictrl_preset_pending", PENDING, "mdi:timer-sand",
                entity_registry_enabled_default=True, entity_category=None,
            ),
        )

    @property
    def position_number_specs(self) -> tuple[()]:
        return ()

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        layout = self.session.layout
        if layout is None:
            return ()
        return tuple(
            MotorControlSpec(
                key, label, up, down, lambda c: c.stop_all(),
                available_fn=lambda ctrl, motor=key: f"{motor}_up" in ctrl.held_control_options,
                hold=ControllerMotorHoldSpec(
                    f"{key}_up", f"{key}_down", stop_scope="side", press_hold_ms=None,
                ),
            )
            for key, label, up, down in (
                ("back", "ictrl_reclining", lambda c: c.move_back_up(), lambda c: c.move_back_down()),
                ("head", "ictrl_headrest", lambda c: c.move_head_up(), lambda c: c.move_head_down()),
                ("lumbar", "lumbar", lambda c: c.move_lumbar_up(), lambda c: c.move_lumbar_down()),
            )
            if key in layout.motors
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        layout = self.session.layout
        if layout is None:
            return ()
        return tuple(k for k in codec.DIRECTIONS if k.split("_")[0] in layout.motors)

    async def _move(self, control: str, duration_ms: int | None = None) -> None:
        if control not in self.held_control_options:
            raise NotImplementedError
        interval = self.profile.interval_ms
        count = self.leased_hold_refreshes(interval)
        if count is None and duration_ms is not None:
            # A timed press includes BLE latency. A submitted write settles before STOP.
            window = gatt_write_deadline(asyncio.get_running_loop().time() + duration_ms / 1000)
            count = (duration_ms + interval - 1) // interval
        else:
            window = nullcontext()
            count = count or self._coordinator.motor_pulse_count
        async with self.releasing(self._stop):
            with suppress(GattWriteDeadlineExpired):
                async with window:
                    await self.write_command(codec.movement(control), count, interval)
                    if not self._coordinator.cancel_command.is_set():
                        await asyncio.sleep(interval / 1000)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        await self._move(control, duration_ms)

    async def move_back_up(self) -> None:
        await self._move("back_up")

    async def move_back_down(self) -> None:
        await self._move("back_down")

    async def move_head_up(self) -> None:
        await self._move("head_up")

    async def move_head_down(self) -> None:
        await self._move("head_down")

    async def move_lumbar_up(self) -> None:
        await self._move("lumbar_up")

    async def move_lumbar_down(self) -> None:
        await self._move("lumbar_down")

    async def move_legs_up(self) -> None:
        raise NotImplementedError

    move_legs_down = move_feet_up = move_feet_down = move_legs_up
    move_legs_stop = move_feet_stop = move_legs_up

    async def _stop(self) -> None:
        error = None
        cancel = asyncio.Event()
        for _ in range(self.profile.stop_count):
            try:
                await self.write_command(codec.STOP, cancel_event=cancel)
            except BleakError as exc:
                # One rejected attempt must not suppress the remaining releases.
                error = exc
            await asyncio.sleep(self.profile.interval_ms / 1000)
        if error:
            raise error
        self._target_pending = False
        self.forward_controller_state_updates(PENDING(False))

    async def stop_all(self) -> None:
        await settled(self._stop())

    move_head_stop = move_back_stop = move_lumbar_stop = stop_all

    @property
    def supports_preset_flat(self) -> bool:
        return False

    async def preset_flat(self) -> None:
        raise NotImplementedError

    async def _target(self, position: bytes) -> None:
        # Completion or disconnect can arrive before the submitted write returns.
        def submitted() -> None:
            self._target_pending = True

        with self.sent_state(PENDING(True), is_current=lambda: self._target_pending):
            await self.write_command(codec.target(position), on_submit=submitted)

    async def home(self) -> None:
        layout = self.session.layout
        if layout is None or layout.home is None:
            raise self.not_supported("Home")
        await self._target(layout.home)

    @property
    def memory_slot_count(self) -> int:
        return self.session.layout.slots if self.session.layout else 0

    @property
    def supports_memory_presets(self) -> bool:
        return bool(self.memory_slot_count)

    @property
    def supports_memory_programming(self) -> bool:
        return self.supports_memory_presets

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.memory_slot_count + 1))

    @property
    def explicit_app_state_writes(self) -> bool:
        return True

    @property
    def persisted_app_state(self) -> dict[str, object]:
        return {str(k): v.hex() for k, v in self.session.slots.items()}

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        slots = {}
        for key, value in state.items():
            if key not in ("1", "2", "3", "4") or not isinstance(value, str) or len(value) != 12:
                raise ValueError("Invalid iCtrl X1 memory")
            position = bytes.fromhex(value)
            if len(position) != 6:
                raise ValueError("Invalid iCtrl X1 position")
            slots[int(key)] = position
        self.session.slots = slots

    async def _snapshot(self, *, stop: bool) -> bytes:
        if self._unanswered:
            raise BedNotConnectedError("ictrl_no_reply")
        if stop:
            await self.stop_all()
        reply: asyncio.Future[bytes | None] = asyncio.get_running_loop().create_future()

        def submitted() -> None:
            self._capture = reply
            self._unanswered = True

        try:
            await self.write_command(codec.QUERY, on_submit=submitted)
            position = await cancellable(
                asyncio.wait_for(reply, _REPLY_TIMEOUT), self._coordinator.cancel_command
            )
            if position is None:
                raise BedNotConnectedError
            self._unanswered = False
            return position
        except TimeoutError as exc:
            raise failed("ictrl_no_reply") from exc
        finally:
            self._capture = None

    async def refresh(self) -> None:
        await self._snapshot(stop=True)

    def _check_slot(self, slot: int) -> None:
        if type(slot) is not int or not 1 <= slot <= self.memory_slot_count:
            raise self.not_supported("Memory position")

    def validate_memory_recall(self, memory_num: int) -> None:
        self._check_slot(memory_num)
        if memory_num not in self.session.slots:
            raise invalid("memory_slot_empty", preset=memory_num, device_name=self._coordinator.name)

    async def preset_memory(self, memory_num: int) -> None:
        if not self.memory_slot_count:
            raise NotImplementedError
        self._check_slot(memory_num)
        if (position := self.session.slots.get(memory_num)) is None:
            # An empty memory opens capture only. Only an explicit save commits.
            await self._snapshot(stop=False)
            return
        await self._target(position)

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        if not self.memory_slot_count:
            raise NotImplementedError
        self._check_slot(memory_num)
        position = await self._snapshot(stop=True)
        candidate = {**self.persisted_app_state, str(memory_num): position.hex()}

        async def save() -> None:
            try:
                await self._coordinator.async_write_app_state(self, candidate)
            except OSError as exc:
                raise failed("ictrl_save_failed", preset=memory_num) from exc
            self.session.slots[memory_num] = position

        await settled(save())

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons = [
            ControllerButtonSpec(
                "ictrl_snapshot", "Stop and refresh position",
                lambda c: require_controller(c, ICtrlX1Controller).refresh(),
                translation_key="ictrl_snapshot", diagnostic=True,
            )
        ]
        if self.session.layout and self.session.layout.home is not None:
            buttons.append(ControllerButtonSpec(
                "ictrl_home", "Home", lambda c: require_controller(c, ICtrlX1Controller).home(),
                translation_key="ictrl_home", card=CARD_PRESETS, invalidates_position=True,
            ))
        for slot in sorted(self.memory_slots_programmed_by_presets):
            buttons.append(save_button(
                f"program_memory_{slot}", f"Save to memory {slot}",
                lambda c, n=slot: c.program_memory(n),
                confirmed_press_fn=lambda c, n=slot: c.program_memory_confirmed(n),
                icon="mdi:content-save", requires_confirmation=True, enforce_confirmation=True,
            ))
        return tuple(buttons)
