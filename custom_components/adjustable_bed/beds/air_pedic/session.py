"""Service-scoped Air-Pedic operations tied to one physical connection."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from typing import TYPE_CHECKING

from ...errors import invalid
from ...profiles.air_pedic import Profile
from ..base import ProfileExecution
from ..personal_comfort.session import Owner, PersonalComfortSession

if TYPE_CHECKING:
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator


class Session(ProfileExecution[Profile], PersonalComfortSession):
    mismatch = "Check the selected Air-Pedic controller"

    def __init__(self, coordinator: AdjustableBedCoordinator, profile: Profile) -> None:
        super().__init__(coordinator)
        self.profile = profile
        self._subscriptions: list[tuple[Owner, BleakGATTCharacteristic]] = []

    @property
    def control_characteristic_uuid(self) -> str:
        return self.profile.write

    def check_owner(self, owner: Owner, *, cleanup: bool = False) -> None:
        super().check_owner(owner, cleanup=cleanup)
        if owner.client.address.upper() != self._coordinator.address.upper():
            raise ConnectionError("Bluetooth destination changed")

    def find(self, owner: Owner, service: str, uuid: str) -> BleakGATTCharacteristic | None:
        group = owner.client.services.get_service(service)
        return group.get_characteristic(uuid) if group else None

    def role(self, owner: Owner, uuid: str, *, read: bool = False) -> BleakGATTCharacteristic:
        char = self.find(owner, self.profile.service, uuid)
        required = {"read"} if read else {"write", "write-without-response"}
        if char is None or required.isdisjoint(char.properties):
            raise invalid("action_rejected", reason=self.mismatch)
        return char

    async def transmit(
        self,
        owner: Owner,
        uuid: str,
        packet: bytes,
        *,
        cleanup: bool = False,
        count: int = 1,
        interval: int = 0,
        command: bool = True,
        on_submit: Callable[[], None] | None = None,
        command_factory: Callable[[], bytes] | None = None,
        delivery: AbstractContextManager[None] | None = None,
    ) -> bool:
        self.check_owner(owner, cleanup=cleanup)
        char = self.role(owner, uuid)
        response = "write-without-response" not in char.properties
        # Settle the write before a dropped link can fail the ownership check.
        with delivery if delivery is not None else nullcontext():
            await self._write_gatt_with_retry(
                uuid,
                packet,
                response=response,
                expected_client=owner.client,
                characteristic=char,
                cancel_event=asyncio.Event() if cleanup else owner.cancel,
                before_write=lambda: self.check_owner(owner, cleanup=cleanup),
                repeat_count=count,
                repeat_delay_ms=interval,
                wall_clock_pacing=True,
                settle_write=True,
                track_command_write=command,
                write_timeout=5,
                on_submit=on_submit,
                command_factory=command_factory,
            )
        self.check_owner(owner, cleanup=cleanup)
        return response

    def receive(self, uuid: str, packet: bytes) -> None:
        """Handle data from this controller's subscribed characteristics."""

    async def subscribe(self, owner: Owner) -> None:
        self.check_owner(owner)
        for service, uuid in self.profile.notifications:
            char = self.find(owner, service, uuid)
            if char is None or "notify" not in char.properties:
                continue

            def notify(
                _sender: BleakGATTCharacteristic, data: bytearray, source: str = uuid
            ) -> None:
                try:
                    self.check_owner(owner, cleanup=True)
                except ConnectionError:
                    return
                self.receive(source, bytes(data))

            await owner.client.start_notify(char, notify)
            self.check_owner(owner)
            self._subscriptions.append((owner, char))
        await self.pause(owner, 0.1)

    async def stop_notify(self) -> None:
        subscriptions, self._subscriptions = self._subscriptions, []
        try:
            for owner, char in subscriptions:
                try:
                    self.check_owner(owner, cleanup=True)
                except ConnectionError:
                    return
                await owner.client.stop_notify(char)
        finally:
            self.on_disconnect()
