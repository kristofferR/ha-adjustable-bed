"""Run a King Care mattress through setup and Home Assistant's own services."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow
from custom_components.adjustable_bed.beds.king_care.controller import KingCareController
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.profiles import king_care as app
from custom_components.adjustable_bed.runtime_data import entry_runtime
from scripts.wire_beds.king_care import PLAIN, WRAPPED, Mattress
from scripts.wire_inputs import case
from scripts.wire_snapshot import FakeServices

ADDRESS = "AA:BB:CC:DD:EE:FF"
NAMES = {
    ("s5_single", False): "King-IS12345",
    ("s5_double", False): "King-IK12345",
    ("s7_single", False): "King-WS12345",
    ("s7_double", False): "COWAY-WK12345",
    ("s5_single", True): "COWAY-BS12345",
    ("s5_double", True): "COWAY-BK12345",
    ("s7_single", True): "COWAY-DS12345",
    ("s7_double", True): "COWAY-DK12345",
}


class Home:
    """One configured mattress, its receiver and its entities by key."""

    def __init__(self, hass, coordinator, receiver, client, entries) -> None:
        self.hass = hass
        self.coordinator = coordinator
        self.receiver = receiver
        self.client = client
        self.entries = entries
        self.device = next(iter(entries.values())).device_id

    @property
    def writes(self) -> list[bytes]:
        frames = [call.args[1] for call in self.client.write_gatt_char.await_args_list]
        return [self.receiver.unwrap(frame).encode() for frame in frames]

    def clear(self) -> None:
        self.client.write_gatt_char.reset_mock()

    def push(self, text: str) -> None:
        sender, callback = self.client.start_notify.await_args.args
        callback(sender, bytearray(self.receiver.wrap(text)))

    def state(self, platform: str, key: str):
        return self.hass.states.get(self.entries[platform, key].entity_id)

    async def poll(self) -> None:
        await self.coordinator.async_execute_controller_command(
            lambda controller: controller.async_refresh_diagnostics()
        )
        await self.hass.async_block_till_done()

    async def call(self, platform: str, key: str, service: str, **data) -> list[bytes]:
        self.clear()
        await self.hass.services.async_call(
            platform,
            service,
            {"entity_id": self.entries[platform, key].entity_id, **data},
            blocking=True,
        )
        return self.writes

    async def confirm(self, key: str) -> list[bytes]:
        self.clear()
        await self.hass.services.async_call(
            DOMAIN,
            "press_confirmed",
            {"entity_id": self.entries["button", key].entity_id, "confirmed": True},
            blocking=True,
        )
        return self.writes

    async def act(self, action: str, **data):
        self.clear()
        return await self.hass.services.async_call(
            DOMAIN,
            "king_care",
            {"device_id": self.device, "action": action, **data},
            blocking=True,
            return_response=True,
        )

    async def set_alarm(self, **data) -> list[bytes]:
        self.clear()
        await self.hass.services.async_call(
            DOMAIN, "set_alarm", {"device_id": self.device, "enabled": True, **data}, blocking=True
        )
        return self.writes


async def attach(hass, client, monkeypatch, model="s7_double", *, wrapped=False) -> Home:
    """Set the mattress up as the user does, then connect to a fake receiver."""
    for name in ("START_DELAY", "WRITE_GAP", "CLOCK_DELAY", "FOLLOW_SECONDS"):
        monkeypatch.setattr(app, name, 0)
    monkeypatch.setattr(app, "REPLY_SECONDS", 0.05)
    monkeypatch.setattr(KingCareController, "diagnostic_poll_interval", None)
    ble_name = NAMES[model, wrapped]
    size, sleepers = model.split("_")
    receiver = Mattress(single=sleepers == "single", posture=size == "s7", wrapped=wrapped)
    client.services = FakeServices(case("king_care:wrapped" if wrapped else "king_care")[1])
    client.name = ble_name
    clock = SimpleNamespace(ms=0)

    async def subscribe(char, _callback):
        receiver.respond("subscribe", char.uuid, b"", clock.ms, lambda *_: None)

    async def write(char, data, *, response):
        assert char.uuid == (WRAPPED[0] if wrapped else PLAIN)
        assert response is wrapped
        clock.ms += 1000
        sender, callback = client.start_notify.await_args.args
        receiver.respond(
            "write", char.uuid, data, clock.ms, lambda _uuid, value: callback(sender, bytearray(value))
        )
        await asyncio.sleep(0)

    client.start_notify = AsyncMock(side_effect=subscribe)
    client.stop_notify = AsyncMock()
    client.write_gatt_char = AsyncMock(side_effect=write)

    info = SimpleNamespace(
        name=ble_name,
        address=ADDRESS,
        device=SimpleNamespace(name=ble_name),
        service_uuids=[],
        manufacturer_data={},
    )
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    flow._manual_data = {"address": ADDRESS, "bed_type": "king_care"}
    with monkeypatch.context() as seen:
        seen.setattr(config_flow.bluetooth, "async_last_service_info", lambda *a, **kw: info)
        form = await flow.async_step_profile_questions()
    assert form["step_id"] == "profile_questions"
    schema = form["data_schema"]
    assert schema is not None
    answers = schema({})
    assert answers == {"product_type": model}
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Mattress",
        # A random entry ID in migration logs can contain the private alarm digits.
        entry_id="king_care_test",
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
    assert isinstance(coordinator.controller, KingCareController)
    entries = {}
    for row in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id):
        key = row.unique_id.removeprefix(f"{ADDRESS}_")
        entries[row.domain, key.removeprefix(f"controller_{row.domain}_")] = row
    return Home(hass, coordinator, receiver, client, entries)
