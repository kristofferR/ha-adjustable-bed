"""KomfyD's supported products through real HA entity and device targets."""

from unittest.mock import AsyncMock

import pytest
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.kaidi.comfy import (
    LOCK_OWNER,
    LOCK_STATUS,
    ComfyController,
)
from custom_components.adjustable_bed.const import CONF_PROFILE_ID, DOMAIN, KAIDI_NOTIFY_CHAR_UUID
from custom_components.adjustable_bed.paired_coordinator import SingleAddressPairedCoordinator
from custom_components.adjustable_bed.paired_devices import side_identifier
from custom_components.adjustable_bed.pairing import build_single_address_pair_entry_data
from custom_components.adjustable_bed.runtime_data import entry_runtime
from scripts.wire_beds import Route
from scripts.wire_beds.kaidi import Kaidi, build
from scripts.wire_inputs import case
from scripts.wire_snapshot import FakeServices
from tests.test_comfy import no_real_timers  # noqa: F401

ADDRESS = "AA:BB:CC:DD:EE:FF"
HEADER = "0378563412204433221101"


@pytest.mark.parametrize("product", (129, 130, 131))
@pytest.mark.usefixtures("enable_custom_integrations", "mock_coordinator_connected")
async def test_komfyd_entry_reaches_bed_controls(hass, mock_bleak_client, product):
    sid = f"komfyd:type{product}"
    scenario, layout = case(sid)
    receiver = build(Route(
        "komfyd", None, sid, layout, scenario.entry_data, {"target": "78563412"}
    ))
    assert receiver is not None
    bed = receiver.bed
    assert isinstance(bed, Kaidi)
    client = mock_bleak_client
    client.services = FakeServices(layout)

    def notify(uuid, frame):
        callback = client.start_notify.await_args.args[1]
        callback(client.services.get_characteristic(uuid), bytearray(frame))

    async def subscribe(uuid, _callback):
        bed.respond("subscribe", uuid, b"", 0, notify)

    async def write(uuid, frame, *, response):
        assert response
        bed.respond("write", uuid, bytes(frame), 0, notify)

    client.start_notify = AsyncMock(side_effect=subscribe)
    client.write_gatt_char = AsyncMock(side_effect=write)
    data = {
        **scenario.entry_data,
        "address": ADDRESS,
        "connection_mode": "always",
        "motor_pulse_count": 1,
        "motor_pulse_delay_ms": 1,
    }
    if product == 130:
        data = build_single_address_pair_entry_data(data, name="KomfyD")
    entry = MockConfigEntry(domain=DOMAIN, title="KomfyD", unique_id=ADDRESS, data=data, version=5)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.data[CONF_PROFILE_ID] == "komfyd"

    def writes():
        frames = [bytes(call.args[1]).hex() for call in client.write_gatt_char.await_args_list]
        client.write_gatt_char.reset_mock()
        return frames

    runtime = entry_runtime(hass, entry.entry_id)
    assert runtime.is_connected
    assert writes()[-1] == HEADER + "460000"
    notify(KAIDI_NOTIFY_CHAR_UUID, bytes.fromhex("01020000000000000200"))
    await hass.async_block_till_done()
    assert writes() == ["03fffffffffe44332211"]

    rows = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    registry = dr.async_get(hass)
    parent = registry.async_get_device_by_identifier((DOMAIN, ADDRESS), entry.entry_id)
    assert parent is not None
    if product == 130:
        assert isinstance(runtime, SingleAddressPairedCoordinator)
        physical = runtime.inner
        for side, zero, release in (("left", "1f", "1c"), ("right", "20", "1d"), ("both", "21", "1e")):
            device = parent if side == "both" else registry.async_get_child_device_by_identifier(
                side_identifier(runtime, side), entry.entry_id
            )
            assert device is not None
            await hass.services.async_call(
                DOMAIN, "comfy_control", {"device_id": device.id, "action": "zero"}, blocking=True
            )
            assert writes() == [HEADER + zero + "0000", HEADER + release + "0000"]
    else:
        physical = runtime
        assert isinstance(runtime.controller, ComfyController)
        assert runtime.controller.profile.raw_type == product
        assert runtime.controller.profile.product == 129
        cover = next(row for row in rows if row.translation_key == "comfy_head")
        assert cover.domain == "cover"
        await hass.services.async_call(
            "cover", "open_cover", {"entity_id": cover.entity_id}, blocking=True
        )
        assert writes() == [HEADER + "010000", HEADER + "030000"]

    async def control(action):
        await hass.services.async_call(
            DOMAIN, "comfy_control", {"device_id": parent.id, "action": action}, blocking=True
        )

    await control("lock")
    assert physical.controller_state[LOCK_OWNER] == 0xAB
    await control("unlock")
    await control("query")
    assert writes() == [HEADER + code + "0000" for code in (
        ("3f", "42", "46") if product == 130 else ("3d", "40", "46")
    )]
    assert physical.controller_state[LOCK_STATUS] == "unlocked"
    assert physical.controller_state[LOCK_OWNER] == 0

    # After reload, the same owner value in a fresh reply belongs to someone else.
    bed.lock_owner = 0xAB
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    physical = runtime.inner if isinstance(runtime, SingleAddressPairedCoordinator) else runtime
    assert physical.controller_state[LOCK_STATUS] == "other"
    assert await hass.config_entries.async_unload(entry.entry_id)
