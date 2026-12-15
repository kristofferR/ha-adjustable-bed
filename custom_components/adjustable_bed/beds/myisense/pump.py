"""myisense two-chamber pump. Only an idle status after startup unlocks a write."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakDBusError

from ...card import CARD_FIRMNESS
from ...codec import myisense as wire
from ...codec.myisense import Chamber
from ...command_scheduler import CommandOutcome, current_command_context, note_frame_skipped
from ...controller_state import StateKey
from ...errors import invalid
from ...profiles.myisense import PUMP
from ..base import BedController, require_controller
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerStateBinarySensorSpec,
    MotorControlSpec,
)
from .session import Session, validate_roles

if TYPE_CHECKING:
    from bleak import BleakClient

    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession

PRESSURES: Final = {side: StateKey[int | None](f"myisense_{side}_firmness") for side in wire.READ}
ACTIVE: Final = StateKey[bool | None]("myisense_adjusting")
WRITE_TIMEOUT: Final = 10


async def _set(ctrl: BedController, value: float, *, side: Chamber, shortcut: bool) -> None:
    pump = require_controller(ctrl, Pump)
    if not value.is_integer() or shortcut and value % 5:
        raise invalid("myisense_pressure")
    if shortcut:
        async with asyncio.timeout(8) as limit:
            await pump.pause(2)
            await pump.set_pressure(side, int(value), shortcut_deadline=limit.when())
    else:
        await pump.set_pressure(side, int(value))


async def _button(ctrl: BedController, *, side: Chamber, action: str, slot: int) -> None:
    await require_controller(ctrl, Pump).press(side, action, slot)


class Pump(Session):
    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._values: dict[Chamber, int] = {}
        self._favorites: dict[str, int] = {}
        self._idle: bool | None = False
        self._sent_at: float | None = None
        self._begun = False
        self._stopping = False
        self._next_poll = 0.0
        self._adjustment: tuple[str, Chamber, int] | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return wire.WRITE["left"]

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
    def memory_slot_count(self) -> int:
        return 0

    @property
    def supports_memory_programming(self) -> bool:
        return False

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return tuple(
            ControllerNumberSpec(
                name,
                name,
                key,
                PUMP.minimum,
                PUMP.maximum,
                5 if shortcut else 1,
                partial(_set, side=side, shortcut=shortcut),
                card=CARD_FIRMNESS,
                entity_registry_enabled_default=not shortcut,
            )
            for side, key in PRESSURES.items()
            for shortcut in (False, True)
            for name in (f"myisense_{side}_firmness" + ("_shortcut" if shortcut else ""),)
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (
            ControllerStateBinarySensorSpec(
                "myisense_adjusting",
                "myisense_adjusting",
                ACTIVE,
                "mdi:air-filter",
                entity_registry_enabled_default=True,
                entity_category=None,
                card=CARD_FIRMNESS,
            ),
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs = []
        for side in wire.WRITE:
            for action, label in (
                ("up", "Firmer"),
                ("down", "Softer"),
                ("save", "Save"),
                ("recall", "Recall"),
            ):
                slots = range(1, PUMP.slots + 1) if action in ("save", "recall") else (0,)
                for slot in slots:
                    name = f"{label} {side} firmness {slot}" if slot else f"{label} on the {side}"
                    specs.append(
                        ControllerButtonSpec(
                            f"myisense_{side}_{action}" + (f"_{slot}" if slot else ""),
                            name,
                            partial(_button, side=side, action=action, slot=slot),
                            translation_key="myisense_firmness_action",
                            translation_placeholders={"action": name},
                            requires_confirmation=action == "save",
                            enforce_confirmation=action == "save",
                        )
                    )
        return tuple(specs)

    @property
    def persisted_app_state(self) -> Mapping[str, object]:
        return dict(self._favorites)

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        self._favorites = {
            key: value
            for key, value in state.items()
            if type(value) is int and PUMP.minimum <= value <= PUMP.maximum
        }

    async def async_on_connect(self, session: ControllerSession) -> None:
        self.bind()
        self._stopping = False
        self._idle = False
        self._sent_at = None
        validate_roles(self.live(), pump=True)
        self._next_poll = asyncio.get_running_loop().time() + PUMP.first_poll
        await self._read_sides()
        await self._poll()

    async def _read_sides(self) -> None:
        for side, uuid in wire.READ.items():
            value = wire.firmness(
                bytes(await self.live().read_gatt_char(self.role(wire.PUMP_SERVICE, uuid, "read")))
            )
            self.live()
            if value is not None:
                self._values[side] = value
                self.forward_controller_state_update(PRESSURES[side], value)

    async def _poll(self) -> None:
        # A command that preempts this read must finish checking status on its own lane.
        self._idle = None
        status = wire.pump_status(
            bytes(
                await self.live().read_gatt_char(
                    self.role(wire.PUMP_SERVICE, wire.PUMP_STATUS, "read")
                )
            )
        )
        self.live()
        if status is None:
            self._idle = False
            return
        if self._sent_at is not None:
            if status:
                self._begun = True
            elif (
                self._begun or asyncio.get_running_loop().time() - self._sent_at >= PUMP.begun_delay
            ):
                self._sent_at = None
        self._idle = status == 0 and self._sent_at is None
        self.forward_controller_state_update(ACTIVE, status > 0)
        await self._read_sides()

    @property
    def diagnostic_poll_interval(self) -> float:
        return PUMP.poll

    async def async_refresh_diagnostics(self) -> None:
        if asyncio.get_running_loop().time() >= self._next_poll:
            await self._poll()

    async def press(self, side: Chamber, action: str, slot: int) -> None:
        key = f"{side}_{slot}"
        if action == "recall":
            if key not in self._favorites:
                raise invalid("myisense_unsaved")
            await self.set_pressure(side, self._favorites[key])
            return
        value = self._values.get(side)
        if value is None or not PUMP.minimum <= value <= PUMP.maximum:
            raise invalid("myisense_status")
        if action == "save":
            self._favorites[key] = value
            self._coordinator.save_app_state(self)
            return
        command = current_command_context()
        start = value
        # A replacement tap can continue only the adjustment it actually interrupted.
        if command is not None and self._adjustment:
            intent, chamber, previous = self._adjustment
            if chamber == side and any(
                old.intent_id == intent and old.cancel_reason == CommandOutcome.REPLACED
                for old in command.preempted_contexts
            ):
                start = previous
        target = min(PUMP.maximum, max(PUMP.minimum, start + (5 if action == "up" else -5)))
        if value != target:
            if command is not None:
                self._adjustment = (command.intent_id, side, target)
            await self.pause(PUMP.adjustment_delay)
            self._adjustment = None
            await self.set_pressure(side, target)

    async def set_pressure(
        self, side: Chamber, value: int, *, shortcut_deadline: float | None = None
    ) -> None:
        if not PUMP.minimum <= value <= PUMP.maximum:
            raise invalid("myisense_pressure")
        client = self.live()
        if self.pending_since is not None:
            await self.after_connect(0.2)
        if self._idle is None or self._sent_at is not None:
            await self._poll()
        if not self._idle or self._stopping:
            raise invalid("myisense_busy")

        def accepted() -> None:
            self._idle = False
            self._begun = False
            self._sent_at = asyncio.get_running_loop().time()

        uuid = wire.WRITE[side]
        # An error can follow delivery. No subsequent command may reuse the old idle reading.
        self._idle = None
        deadline = asyncio.get_running_loop().time() + WRITE_TIMEOUT
        if shortcut_deadline is not None:
            deadline = min(deadline, shortcut_deadline)
        # Retry only explicit refusal to start, never an ambiguous delivery.
        async with asyncio.timeout_at(deadline):
            while True:
                try:
                    await self._write_gatt_with_retry(
                        uuid,
                        wire.pressure(value),
                        response=True,
                        expected_client=client,
                        characteristic=self.role(wire.PUMP_SERVICE, uuid, "write"),
                        settle_write=True,
                        write_deadline=deadline,
                        on_write=accepted,
                    )
                    break
                except BleakDBusError as err:
                    if err.dbus_error != "org.bluez.Error.InProgress":
                        raise
                    await self.pause(PUMP.poll)
        # Keep the command lane until feedback unlocks the pump. Background
        # polling takes over if the operation is cancelled.
        async with asyncio.timeout(120):
            if shortcut_deadline is not None:
                await self.pause(0.4)
                await self._poll()
            while self._sent_at is not None:
                await self.pause(PUMP.poll)
                await self._poll()

    async def _stop(self, client: BleakClient, *, disconnect: bool) -> None:
        if self._idle is None and not disconnect and not self._stopping:
            await self._poll()
        if not self._idle or self._stopping:
            if not disconnect:
                note_frame_skipped()
            return
        await self._write_gatt_with_retry(
            wire.PUMP_STOP,
            wire.stop(disconnect=disconnect),
            response=True,
            expected_client=client,
            characteristic=self.role(wire.PUMP_SERVICE, wire.PUMP_STOP, "write"),
            cancel_event=asyncio.Event(),
            track_command_write=not disconnect,
            settle_write=True,
            write_timeout=WRITE_TIMEOUT,
        )
        self._stopping = True
        if not disconnect:
            await self._coordinator.async_disconnect(
                expected_session=lambda: self._link is client and self.client is client
            )

    async def stop_all(self) -> None:
        await self._stop(self.live(), disconnect=False)

    async def async_prepare_disconnect(self, client: BleakClient) -> None:
        if client is self._link:
            await self._stop(client, disconnect=True)

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._sent_at = None
        self._idle = False
        self._adjustment = None
        self._values.clear()
        self.forward_controller_state_updates(
            ACTIVE(None), *(key(None) for key in PRESSURES.values())
        )

    async def _unsupported(self) -> None:
        raise NotImplementedError

    move_head_up = move_head_down = move_head_stop = _unsupported
    move_back_up = move_back_down = move_back_stop = _unsupported
    move_legs_up = move_legs_down = move_legs_stop = _unsupported
    move_feet_up = move_feet_down = move_feet_stop = _unsupported
    preset_flat = _unsupported

    async def preset_memory(self, memory_num: int) -> None:
        raise NotImplementedError

    program_memory = preset_memory
