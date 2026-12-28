"""Moving both sides of a one-address bed whose app has a Both of its own."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.const import DOMAIN
from custom_components.adjustable_bed.paired_coordinator import SingleAddressPairedCoordinator
from custom_components.adjustable_bed.pairing import build_single_address_pair_entry_data
from custom_components.adjustable_bed.runtime_data import entry_runtime
from tests.entity_sends import layouts, scenario, wire_snapshot

ADDRESS = "AA:BB:CC:DD:EE:67"


class Link:
    """A connection that records what is written to it."""

    def __init__(self, services: Any, on_disconnect: Any, writes: list[str]) -> None:
        self.services, self.on_disconnect, self.writes = services, on_disconnect, writes
        self.is_connected, self.address, self.mtu_size = True, ADDRESS, 185

    async def write_gatt_char(self, _char: Any, data: Any, response: bool | None = None) -> None:
        self.writes.append(bytes(data).hex())

    async def read_gatt_char(self, _char: Any, **_kwargs: Any) -> bytearray:
        return bytearray()

    async def start_notify(self, _char: Any, _callback: Any, **_kwargs: Any) -> None:
        return None

    async def stop_notify(self, _char: Any) -> None:
        return None

    async def disconnect(self) -> None:
        if self.is_connected:
            self.is_connected = False
            self.on_disconnect(self)


# Beds of different families, with and without a hold of their own.
@pytest.mark.parametrize(
    ("sid", "motor", "moves_from_button"),
    [
        ("qplus_app", "back", True),
        ("keeson:base", "head", False),
        ("rondure", "back", False),
        ("leisi:sides", "back", True),
    ],
)
async def test_both_moves_from_the_button_and_the_action(
    hass, mock_coordinator_connected, monkeypatch, sid, motor, moves_from_button
) -> None:
    bed = scenario(sid)
    writes: list[str] = []
    services = wire_snapshot().FakeServices(layouts()[bed.layout_id or bed.id])

    async def connect(*_args: Any, disconnected_callback: Any, **_kwargs: Any) -> Link:
        return Link(services, disconnected_callback, writes)

    monkeypatch.setattr(
        "custom_components.adjustable_bed.coordinator_connection.establish_connection",
        AsyncMock(side_effect=connect),
    )
    single = {
        CONF_ADDRESS: ADDRESS, CONF_NAME: "Bed", const.CONF_BED_TYPE: bed.bed_type,
        const.CONF_PROTOCOL_VARIANT: bed.protocol_variant or "auto", const.CONF_MOTOR_COUNT: 2,
        const.CONF_MOTOR_PULSE_COUNT: 1, const.CONF_DISABLE_ANGLE_SENSING: True,
        const.CONF_PREFERRED_ADAPTER: "auto", **bed.entry_data,
    }
    entry = MockConfigEntry(
        domain=DOMAIN, title="Bed", unique_id=ADDRESS,
        data=build_single_address_pair_entry_data(single, name="Bed", transport_proven=True),
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    pair = entry_runtime(hass, entry.entry_id)
    assert isinstance(pair, SingleAddressPairedCoordinator)

    async def sent(call: Any) -> set[str]:
        writes.clear()
        await call
        return set(writes)

    registry = er.async_get(hass)
    row = registry.async_get_entity_id("button", DOMAIN, f"{ADDRESS}_{motor}_up_both")
    assert row is not None and (button := registry.async_get(row)) is not None
    controller = pair.inner.capability_controller
    assert controller is not None
    with controller.side_scope("both"):
        spec = next(item for item in controller.motor_control_specs if item.key == motor)
    # The app's own frames for both sides at once.
    expected = await sent(pair.async_execute_controller_command(spec.open_fn, side="both"))
    assert expected
    target = {"device_id": [button.device_id]}
    assert expected == await sent(hass.services.async_call(DOMAIN, "timed_move", {
        **target, "motor": motor, "direction": "up", "duration_ms": 100,
    }, blocking=True))
    assert expected == await sent(
        hass.services.async_call("button", "press", {"entity_id": row}, blocking=True)
    )
    assert (spec.hold is not None) is moves_from_button
