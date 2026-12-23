"""Run a SleepyQ bed through setup and Home Assistant's own services."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow
from custom_components.adjustable_bed.beds import base
from custom_components.adjustable_bed.beds.sleepyq.controller import SleepyQController
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.profiles import sleepyq as app
from custom_components.adjustable_bed.runtime_data import entry_runtime
from scripts.wire_beds.sleepyq import Bed, decrypt
from scripts.wire_inputs import case
from scripts.wire_snapshot import FakeServices

ADDRESS = "AA:BB:CC:DD:EE:FF"
ACCOUNT = "13800000000"


class Home:
    """One configured bed, its receiver and its entities by key."""

    def __init__(self, hass, coordinator, bed, client, entries, entry) -> None:
        self.hass, self.coordinator, self.bed = hass, coordinator, bed
        self.client, self.entries, self.entry = client, entries, entry
        self.device = next(iter(entries.values())).device_id

    @property
    def raw(self) -> list[bytes]:
        return [call.args[1] for call in self.client.write_gatt_char.await_args_list]

    @property
    def writes(self) -> list[str]:
        """Complete commands in hex: plain frames, or the text of encrypted ones."""
        if self.bed.plain:
            return [frame.hex() for frame in self.raw]
        found, pending = [], b""
        for part in self.raw:
            if part.startswith(b"\xaa\x10"):
                pending = part
            else:
                found.append(decrypt(pending + part).hex())
        return found

    def clear(self) -> None:
        self.client.write_gatt_char.reset_mock()

    def push(self, *records: bytes) -> None:
        sender, callback = self.client.start_notify.await_args.args
        self.bed.send(lambda _uuid, data: callback(sender, bytearray(data)), *records)

    def state(self, platform: str, key: str):
        return self.hass.states.get(self.entries[platform, key].entity_id)

    async def run(self, method: str, *args) -> list[str]:
        self.clear()
        await self.coordinator.async_execute_controller_command(
            lambda controller: getattr(controller, method)(*args)
        )
        return self.writes

    async def call(self, platform: str, key: str, service: str, **data) -> list[str]:
        self.clear()
        await self.hass.services.async_call(
            platform,
            service,
            {"entity_id": self.entries[platform, key].entity_id, **data},
            blocking=True,
        )
        return self.writes

    async def press(self, key: str) -> list[str]:
        return await self.call("button", key, "press")

    async def act_confirmed(self, key: str) -> list[str]:
        self.clear()
        await self.hass.services.async_call(
            DOMAIN,
            "press_confirmed",
            {"entity_id": self.entries["button", key].entity_id, "confirmed": True},
            blocking=True,
        )
        return self.writes

    async def number(self, key: str, value: float) -> list[str]:
        return await self.call("number", key, "set_value", value=value)

    async def select(self, key: str, option: str) -> list[str]:
        return await self.call("select", key, "select_option", option=option)

    async def switch(self, key: str, on: bool) -> list[str]:
        return await self.call("switch", key, "turn_on" if on else "turn_off")

    async def act(self, service: str, **data) -> list[str]:
        self.clear()
        await self.hass.services.async_call(
            DOMAIN, service, {"device_id": self.device, **data}, blocking=True
        )
        return self.writes


def fast(monkeypatch) -> None:
    """Keep the order of the app's pauses without their length."""
    for name in ("TAIL_DELAY", "QUERY_TAIL_DELAY"):
        monkeypatch.setattr(app, name, 0)
    for name in ("ANSWER_SECONDS", "REPORT_WAIT", "MODE_WAIT"):
        monkeypatch.setattr(app, name, 0.03)
    for name in ("_FOLLOW_QUIET_SECONDS", "_FOLLOW_REPLY_SECONDS", "_FOLLOW_STEP_SECONDS"):
        monkeypatch.setattr(base, name, 0.001)


async def attach(
    hass, client, monkeypatch, lift="split", *, name="XG0B12-34-0001", account="", bed=None
) -> Home:
    """Set the bed up as the user does, then connect to a fake receiver."""
    fast(monkeypatch)
    monkeypatch.setattr(SleepyQController, "diagnostic_poll_interval", None)
    plain = not app.encrypted(name)
    bed = bed or Bed(lift, plain=plain, short=app.short_zones(name))
    client.services = FakeServices(case("sleepyq:plain_whole" if plain else "sleepyq")[1])
    client.name = name
    clock = SimpleNamespace(ms=0)

    def notify(_uuid, value):
        sender, callback = client.start_notify.await_args.args
        callback(sender, bytearray(value))

    async def write(char, data, *, response):
        assert char.uuid == bed.write_uuid and response is plain
        clock.ms += 100
        bed.respond("write", char.uuid, bytes(data), clock.ms, notify)
        await asyncio.sleep(0)

    client.start_notify = AsyncMock()
    client.stop_notify = AsyncMock()
    client.write_gatt_char = AsyncMock(side_effect=write)

    info = SimpleNamespace(
        name=name,
        address=ADDRESS,
        device=SimpleNamespace(name=name),
        service_uuids=[],
        manufacturer_data={},
    )
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    flow._manual_data = {"address": ADDRESS, "bed_type": "sleepyq", "name": "Bed"}
    with monkeypatch.context() as seen:
        seen.setattr(config_flow.bluetooth, "async_last_service_info", lambda *a, **kw: info)
        form = await flow.async_step_profile_questions()
    assert form["step_id"] == "profile_questions"
    schema = form["data_schema"]
    assert schema is not None
    submitted = {"product_type": lift, **({"sleepyq_account": account} if account else {})}
    assert schema(submitted) == submitted
    saved = flow._manual_data
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Bed",
        unique_id=ADDRESS,
        data={
            **saved,
            **submitted,
            "disable_angle_sensing": lift == "none",
            "motor_count": 3 if lift == "split" else 2,
            "connection_mode": "idle",
            "preferred_adapter": "auto",
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry_runtime(hass, entry.entry_id)
    assert await coordinator.async_connect()
    assert isinstance(coordinator.controller, SleepyQController)
    if bed.subscribed is False:
        bed.respond("subscribe", bed.notify_uuid, b"", clock.ms, notify)
    await hass.async_block_till_done()
    entries = {}
    for row in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id):
        key = row.unique_id.removeprefix(f"{ADDRESS}_")
        entries[row.domain, key.removeprefix(f"controller_{row.domain}_")] = row
    home = Home(hass, coordinator, bed, client, entries, entry)
    home.clear()
    return home
