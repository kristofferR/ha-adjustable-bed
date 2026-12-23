"""One mattress set up as a real config entry on its fake bed from the wire snapshot."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock

from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.runtime_data import entry_runtime
from scripts.wire_inputs import case
from scripts.wire_snapshot import FakeServices

ADDRESS = "AA:BB:CC:DD:EE:FF"
_real_sleep = asyncio.sleep


def skip_waits(monkeypatch, *seconds: float) -> None:
    async def quick(delay, *args, **kwargs):
        return await _real_sleep(0 if delay in seconds else delay, *args, **kwargs)

    monkeypatch.setattr(asyncio, "sleep", quick)


class Setup:
    """The loaded entry, its controls and the frames they send."""

    def __init__(self, hass, client, bed: Any, sid: str, data: dict[str, Any]) -> None:
        self.hass, self.client, self.bed = hass, client, bed
        self.callbacks: dict[str, Any] = {}
        client.services = FakeServices(case(sid)[1])

        async def subscribe(char, callback, **_kwargs):
            self.callbacks[char.uuid] = char, callback
            bed.respond("subscribe", char.uuid, b"", 0, self.notify)

        async def write(char, data, **_kwargs):
            bed.respond("write", char.uuid, bytes(data), 0, self.notify)

        async def read(char, **_kwargs):
            return bytearray(bed.respond("read", char.uuid, b"", 0, self.notify))

        client.start_notify = AsyncMock(side_effect=subscribe)
        client.stop_notify = AsyncMock()
        client.read_gatt_char = AsyncMock(side_effect=read)
        client.write_gatt_char = AsyncMock(side_effect=write)
        self.entry = MockConfigEntry(
            domain=DOMAIN,
            title="Mattress",
            unique_id=ADDRESS,
            data={"address": ADDRESS, "name": "Mattress", "connection_mode": "always", **data},
        )

    def notify(self, uuid: str, data: bytes) -> None:
        if uuid in self.callbacks:
            char, callback = self.callbacks[uuid]
            callback(char, bytearray(data))

    async def start(self) -> Setup:
        self.entry.add_to_hass(self.hass)
        assert await self.hass.config_entries.async_setup(self.entry.entry_id)
        await self.hass.async_block_till_done()
        assert await self.coordinator.async_connect()
        await self.hass.async_block_till_done()
        return self

    @property
    def coordinator(self) -> Any:
        return entry_runtime(self.hass, self.entry.entry_id)

    @property
    def writes(self) -> list[str]:
        return [bytes(c.args[1]).hex() for c in self.client.write_gatt_char.await_args_list]

    def rows(self) -> list[Any]:
        return er.async_entries_for_config_entry(er.async_get(self.hass), self.entry.entry_id)

    def entity(self, domain: str, key: str) -> str:
        return next(
            r.entity_id for r in self.rows() if r.domain == domain and r.translation_key == key
        )

    def keys(self, domain: str) -> set[str]:
        return {r.translation_key for r in self.rows() if r.domain == domain}

    def state(self, domain: str, key: str) -> Any:
        return self.hass.states.get(self.entity(domain, key))

    async def call(self, domain: str, service: str, key: str, **data: Any) -> list[str]:
        """Run an entity's action and return the frames it sent."""
        self.client.write_gatt_char.reset_mock()
        await self.hass.services.async_call(
            domain, service, {"entity_id": self.entity(domain, key), **data}, blocking=True
        )
        await self.hass.async_block_till_done()
        return self.writes

    async def action(self, name: str, **data: Any) -> list[str]:
        self.client.write_gatt_char.reset_mock()
        device = next(r.device_id for r in self.rows() if r.device_id)
        await self.hass.services.async_call(DOMAIN, name, {"device_id": device, **data}, blocking=True)
        return self.writes
