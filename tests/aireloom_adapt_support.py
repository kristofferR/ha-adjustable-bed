"""Exercise a selected Aireloom layout through the registered Home Assistant action."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow
from custom_components.adjustable_bed.beds.aireloom_adapt.controller import AireloomAdaptController
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.runtime_data import entry_runtime
from scripts.wire_beds.aireloom_adapt import Mattress
from scripts.wire_inputs import case
from scripts.wire_snapshot import FakeServices

ADDRESS = "AA:BB:CC:DD:EE:FF"


async def attach(hass, client, monkeypatch, key="4"):
    real_sleep = asyncio.sleep

    async def quick(delay, *args, **kwargs):
        return await real_sleep(0 if delay in (0.2, 0.5, 1, 1.5, 5) else delay, *args, **kwargs)

    monkeypatch.setattr(asyncio, "sleep", quick)
    receiver = Mattress(key)
    callbacks = {}
    client.services = FakeServices(case("aireloom_adapt")[1])

    def notify(uuid, data):
        char, callback = callbacks[uuid]
        callback(char, bytearray(data))

    async def subscribe(char, callback):
        callbacks[char.uuid] = char, callback
        receiver.respond("subscribe", char.uuid, b"", 0, notify)

    async def write(char, data, *, response):
        receiver.respond("write", char.uuid, data, 0, notify)

    client.start_notify = AsyncMock(side_effect=subscribe)
    client.stop_notify = AsyncMock()
    client.read_gatt_char = AsyncMock(
        side_effect=lambda char: bytearray(receiver.respond("read", char.uuid, b"", 0, notify))
    )
    client.write_gatt_char = AsyncMock(side_effect=write)
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    flow._manual_data = {"address": ADDRESS, "bed_type": "aireloom_adapt"}
    form = await flow.async_step_profile_questions()
    assert form["step_id"] == "profile_questions"
    assert form["data_schema"] is not None
    answers = form["data_schema"]({"product_type": key})
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Mattress",
        unique_id=ADDRESS,
        data={
            **flow._manual_data,
            **answers,
            "name": "Mattress",
            "connection_mode": "idle",
            "preferred_adapter": "auto",
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry_runtime(hass, entry.entry_id)
    assert await coordinator.async_connect()
    assert isinstance(coordinator.controller, AireloomAdaptController)
    rows = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert not any(row.domain == "cover" for row in rows)
    assert not client.write_gatt_char.called
    device = next(row.device_id for row in rows if row.device_id)

    async def run(operation, **options):
        client.write_gatt_char.reset_mock()
        return await hass.services.async_call(
            DOMAIN,
            "aireloom_adapt",
            {"device_id": device, "operation": operation, **options},
            blocking=True,
            return_response=True,
        )

    return run, receiver, coordinator, notify


def writes(client):
    return [c.args[1].hex() for c in client.write_gatt_char.await_args_list]
