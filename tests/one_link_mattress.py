"""A mattress controller built by the factory on a scripted link, with its real entities."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

from custom_components.adjustable_bed.beds.base import BedController
from custom_components.adjustable_bed.binary_sensor import AdjustableBedControllerStateBinarySensor
from custom_components.adjustable_bed.button import ControllerActionButton
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.controller_state import ControllerState
from custom_components.adjustable_bed.number import AdjustableBedControllerNumber
from custom_components.adjustable_bed.sensor import AdjustableBedControllerStateSensor
from custom_components.adjustable_bed.switch import AdjustableBedControllerSwitch
from scripts.wire_snapshot import FakeServices
from tests.entity_sends import _Runtime, layouts
from tests.test_controller_contract import _FactoryCoordinator


class Bed:
    """``connect`` again builds a new controller, as the coordinator does on every link."""

    def __init__(self, bed_type: str, layout: str, *, name: str | None = None) -> None:
        self.owner: Any = _FactoryCoordinator()
        self.owner.bed_type, self.owner.position_data = bed_type, {}
        self.owner.controller_state = ControllerState()
        self.owner.entry.data = {"bed_type": bed_type}
        self.owner.entry.async_create_background_task = lambda _hass, coro, _name: (
            asyncio.create_task(coro)
        )
        self.owner.record_command_trace = Mock()
        self.owner.save_app_state = Mock()
        self.owner.async_note_control_access_succeeded = AsyncMock()
        self.owner.resume_disconnect_timer = Mock()

        async def inspect(read: Any) -> None:
            await read(self.ctrl)

        self.owner.async_execute_controller_inspection = AsyncMock(side_effect=inspect)
        self.bed_type, self.layout, self.name = bed_type, layout, name

    async def build(self) -> Any:
        services = FakeServices(layouts()[self.layout])
        client = self.client = self.owner.client = SimpleNamespace(
            address=self.owner.address,
            is_connected=True,
            services=services,
            write_gatt_char=AsyncMock(),
            read_gatt_char=AsyncMock(),
            start_notify=AsyncMock(),
            stop_notify=AsyncMock(),
        )
        self.ctrl: Any = await create_controller(
            self.owner, self.bed_type, None, client, device_name=self.name
        )
        assert isinstance(self.ctrl, BedController)
        self.runtime = _Runtime(self.ctrl)
        return self.ctrl

    async def connect(self) -> None:
        client = self.client

        async def notify() -> None:
            await self.ctrl.start_notify()

        await self.ctrl.async_on_connect(
            SimpleNamespace(
                address=self.owner.address,
                client=client,
                is_current=lambda: self.owner.client is client and client.is_connected,
                async_start_notify=notify,
            )
        )

    def lose_link(self) -> None:
        self.client.is_connected = False
        self.owner.controller = None
        self.ctrl.on_disconnect()

    def push(self, uuid: str, data: str) -> None:
        """Deliver a notification to whichever callback the controller subscribed."""
        for call in self.client.start_notify.await_args_list:
            char, callback = call.args
            if char.uuid == uuid:
                callback(char, bytearray.fromhex(data))

    def on_write(self, replies: Mapping[tuple[str, str], tuple[tuple[str, str], ...]]) -> None:
        def write(char: Any, data: bytes, **_: Any) -> None:
            for uuid, reply in replies.get((char.uuid, bytes(data).hex()), ()):
                self.push(uuid, reply)

        self.client.write_gatt_char.side_effect = write

    @property
    def writes(self) -> list[tuple[str, str]]:
        return [
            (call.args[0].uuid, bytes(call.args[1]).hex())
            for call in self.client.write_gatt_char.await_args_list
        ]

    def button(self, key: str) -> ControllerActionButton:
        return ControllerActionButton(self.runtime, self._spec("button", key))

    def number(self, key: str) -> AdjustableBedControllerNumber:
        return AdjustableBedControllerNumber(self.runtime, self._spec("number", key))

    def switch(self, key: str) -> AdjustableBedControllerSwitch:
        return AdjustableBedControllerSwitch(self.runtime, self._spec("switch", key))

    def sensor(self, key: str) -> AdjustableBedControllerStateSensor:
        return AdjustableBedControllerStateSensor(self.runtime, self._spec("state_sensor", key))

    def flag(self, key: str) -> AdjustableBedControllerStateBinarySensor:
        return AdjustableBedControllerStateBinarySensor(
            self.runtime, self._spec("state_binary_sensor", key)
        )

    def _spec(self, kind: str, key: str) -> Any:
        specs = getattr(self.ctrl, f"controller_{kind}_specs")
        return next(spec for spec in specs if spec.key == key)
