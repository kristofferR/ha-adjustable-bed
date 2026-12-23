"""Run a BEREX mattress through Home Assistant's own setup, entities and services."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.smartlife.berex import BerexController
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.profiles import berex, king_care, smartlife
from custom_components.adjustable_bed.runtime_data import entry_runtime
from scripts.wire_beds._smartlife_berex import CHANNEL, BerexMattress
from scripts.wire_inputs import case
from scripts.wire_snapshot import FakeServices
from tests.king_care_support import ADDRESS, Home

# Model, product ID (synthetic) and advertised name.
LABELS = {
    "berex_standard_single": ("COW1CS234567812345", "COWAY-CS12345"),
    "berex_standard_double": ("COW1CQ234567812345", "COWAY-CQ12345"),
    "berex_deluxe_single": ("COW1BS234567812345", "COWAY-BS12345"),
    "berex_deluxe_double": ("COW1BK234567812345", "COWAY-BK12345"),
    "berex_deluxe_plus_single": ("ABC1DS234567812345", "ABC_D-12345"),
    "berex_deluxe_plus_double": ("COW1DK234567812345", "COWAY-DK12345"),
}


def receiver(model: str, *, combined: bool = False) -> BerexMattress:
    traits = berex.MODELS[model]
    return BerexMattress(
        single=traits.single, comfort=traits.comfort, posture=traits.posture, combined=combined
    )


class BerexHome(Home):
    """The mattress takes plain text and counts time by the frames it gets."""

    clock: SimpleNamespace

    @property
    def writes(self) -> list[bytes]:
        return [call.args[1] for call in self.client.write_gatt_char.await_args_list]

    def push(self, text: str) -> None:
        sender, callback = self.client.start_notify.await_args.args
        callback(sender, bytearray(text.encode()))

    async def press(self, platform: str, key: str, service: str, **data) -> None:
        """Call a service without clearing the frames sent so far."""
        entity = self.entries[platform, key].entity_id
        await self.hass.services.async_call(
            platform, service, {"entity_id": entity, **data}, blocking=True
        )


def connect_receiver(client, bed: BerexMattress, name: str) -> SimpleNamespace:
    clock = SimpleNamespace(ms=0, step=1000)
    client.address = ADDRESS
    client.name = name
    client.services = FakeServices(case("smartlife:berex:deluxe_plus_double")[1])

    async def subscribe(char, _callback):
        bed.respond("subscribe", char.uuid, b"", clock.ms, lambda *_: None)

    async def write(char, data, *, response):
        assert char.uuid == CHANNEL and response is False
        clock.ms += clock.step
        sender, callback = client.start_notify.await_args.args
        bed.respond(
            "write", char.uuid, data, clock.ms, lambda _uuid, value: callback(sender, bytearray(value))
        )
        await asyncio.sleep(0)

    client.start_notify = AsyncMock(side_effect=subscribe)
    client.stop_notify = AsyncMock()
    client.write_gatt_char = AsyncMock(side_effect=write)
    return clock


async def attach(
    hass, client, monkeypatch, model="berex_deluxe_plus_double", *, combined=False
) -> BerexHome:
    for name in ("WRITE_GAP", "FOLLOW_SECONDS"):
        monkeypatch.setattr(king_care, name, 0)
    monkeypatch.setattr(king_care, "REPLY_SECONDS", 0.05)
    monkeypatch.setattr(berex, "SETTLE_SECONDS", 0)
    monkeypatch.setattr(BerexController, "diagnostic_poll_interval", None)
    product_id, name = LABELS[model]
    bed = receiver(model, combined=combined)
    clock = connect_receiver(client, bed, name)
    profile = smartlife.registration(product_id, name, berex.APP)
    assert profile is not None and profile.key == model
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Mattress",
        unique_id=ADDRESS,
        data={
            "address": ADDRESS,
            "bed_type": "smartlife",
            "protocol_variant": berex.APP,
            "product_type": profile.key,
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
    assert isinstance(coordinator.controller, BerexController)
    entries = {}
    for row in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id):
        key = row.unique_id.removeprefix(f"{ADDRESS}_")
        entries[row.domain, key.removeprefix(f"controller_{row.domain}_")] = row
    home = BerexHome(hass, coordinator, bed, client, entries)
    home.clock = clock
    return home
