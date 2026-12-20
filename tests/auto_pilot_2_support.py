"""Exercise a selected Diamond model through the registered Home Assistant action."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow
from custom_components.adjustable_bed.beds.auto_pilot_2.controller import AutoPilotController
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.runtime_data import entry_runtime
from scripts.wire_beds.auto_pilot_2 import Diamond
from scripts.wire_inputs import case
from scripts.wire_snapshot import FakeServices

ADDRESS = "AA:BB:CC:DD:EE:FF"


async def attach(hass, client, monkeypatch, key="WTC-XABV", layout="shared", patch=14):
    real_sleep = asyncio.sleep

    async def quick(delay, *args, **kwargs):
        return await real_sleep(0 if delay in (0.1, 2, 22) else delay, *args, **kwargs)

    monkeypatch.setattr(asyncio, "sleep", quick)
    receiver = Diamond(patch)
    callbacks = {}
    client.services = FakeServices(case("auto_pilot_2")[1])

    def notify(uuid, data):
        char, callback = callbacks[uuid]
        callback(char, bytearray(data))

    async def subscribe(char, callback):
        callbacks[char.uuid] = char, callback
        receiver.respond("subscribe", char.uuid, b"", 0, notify)

    async def write(char, data, *, response):
        assert response is True
        receiver.respond("write", char.uuid, data, 0, notify)

    client.start_notify = AsyncMock(side_effect=subscribe)
    client.stop_notify = AsyncMock()
    client.read_gatt_char = AsyncMock(
        side_effect=lambda char: bytearray(receiver.respond("read", char.uuid, b"", 0, notify))
    )
    client.write_gatt_char = AsyncMock(side_effect=write)
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    flow._manual_data = {"address": ADDRESS, "bed_type": "auto_pilot_2"}
    form = await flow.async_step_profile_questions()
    assert form["step_id"] == "profile_questions"
    assert form["data_schema"] is not None
    answers = form["data_schema"]({"product_type": key, "auto_pilot_layout": layout})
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
    assert isinstance(coordinator.controller, AutoPilotController)
    rows = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert not any(row.domain == "cover" for row in rows)
    assert len(writes(client)) == 1 and writes(client)[0].startswith(b"\x0f")
    device = next(row.device_id for row in rows if row.device_id)

    async def run(operation, **options):
        client.write_gatt_char.reset_mock()
        return await hass.services.async_call(
            DOMAIN,
            "auto_pilot_2",
            {"device_id": device, "operation": operation, **options},
            blocking=True,
            return_response=True,
        )

    async def control(domain, key, value):
        row = next(row for row in rows if row.domain == domain and row.unique_id.endswith(key))
        service, options = {
            "select": ("select_option", {"option": value}),
            "number": ("set_value", {"value": value}),
            "switch": ("turn_on" if value else "turn_off", {}),
        }[domain]
        client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            domain, service, {"entity_id": row.entity_id, **options}, blocking=True
        )

    return run, receiver, coordinator, notify, control


def writes(client):
    return [c.args[1] for c in client.write_gatt_char.await_args_list]
