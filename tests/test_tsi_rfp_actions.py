"""Exercise TSI RFP refresh recovery through Home Assistant's buttons."""

from __future__ import annotations

import asyncio

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds import tsi_rfp as runtime
from custom_components.adjustable_bed.codec import tsi_rfp as codec
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import (
    BED_TYPE_TSI_RFP,
    CONF_BED_TYPE,
    CONF_TSI_RFP_RECEIVER,
    DOMAIN,
)
from custom_components.adjustable_bed.profiles import tsi_rfp as app
from tests.hold_lease_wire import virtual_clock
from tests.test_tsi_rfp import (
    ADDRESS,
    LIGHT_OFF,
    LIGHT_ON,
    _client,
    _coordinator,
    _notify,
    _reply_to_status,
    _writes,
)


async def test_late_followup_cannot_admit_another_toggle_through_ha(
    hass,
    mock_coordinator_connected,
    mock_establish_connection,
    enable_custom_integrations,
    mock_config_entry_data,
):
    bootstrap, original, replacement = _client(), _client(), _client()
    replacement.services = (
        original.services
    )  # Even identical sender objects cannot cross generations.
    for client in (bootstrap, original, replacement):
        client.disconnect.side_effect = lambda client=client: setattr(client, "is_connected", False)
    mock_establish_connection.side_effect = [bootstrap, original, replacement]
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="TSI RFP test receiver",
        unique_id=ADDRESS,
        version=AdjustableBedConfigFlow.VERSION,
        minor_version=AdjustableBedConfigFlow.MINOR_VERSION,
        data={
            **mock_config_entry_data,
            CONF_ADDRESS: ADDRESS,
            CONF_BED_TYPE: BED_TYPE_TSI_RFP,
            CONF_TSI_RFP_RECEIVER: ADDRESS,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    buttons = {
        item.unique_id.removeprefix(f"{ADDRESS}_"): item
        for item in er.async_entries_for_config_entry(registry, entry.entry_id)
        if item.domain == "button"
    }
    refresh = buttons["tsi_rfp_status_refresh"]
    assert refresh.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    registry.async_update_entity(refresh.entity_id, disabled_by=None)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = hass.data[DOMAIN][entry.entry_id]
    generation = coordinator.connection_generation
    assert coordinator.client is original

    async def press(key):
        await hass.services.async_call(
            "button",
            "press",
            {"entity_id": buttons[key].entity_id},
            blocking=True,
        )

    def original_write(_char, frame, *, response):
        if frame[4:] != codec.STATUS:
            return
        # Hold back CSN 05's report past the 2 s window. If another explicit
        # query is submitted on this connection, return that old report and
        # withhold the new query's actual reply.
        if frame[1] in (1, 6, 7):
            _notify(original, LIGHT_OFF)
        elif frame[1] == 8:
            _notify(original, LIGHT_ON)

    original.write_gatt_char.side_effect = original_write
    with virtual_clock():
        await press("tsi_rfp_status_refresh")
        await press("tsi_rfp_light_toggle")
        await asyncio.sleep(app.STATUS_REPLY_SECONDS + 0.1)
        with pytest.raises(ServiceValidationError) as raised:
            await press("tsi_rfp_status_refresh")
        assert raised.value.translation_key == "tsi_rfp_refresh_unavailable"
        _notify(original, LIGHT_ON)
        with pytest.raises(ServiceValidationError):
            await press("tsi_rfp_light_toggle")
        assert _writes(original) == [
            "0801040000000000",
            "0802040000020000",
            "0803040000020000",
            "0804040000020000",
            "0805040000000000",
            "0806040000000000",
            "0807040000000000",
        ]
        replacement.write_gatt_char.assert_not_awaited()

    await press("disconnect")
    assert not coordinator.is_connected
    submitted = asyncio.Event()
    replacement.write_gatt_char.side_effect = lambda *a, **kw: submitted.set()
    with virtual_clock():
        check = asyncio.create_task(press("tsi_rfp_status_refresh"))
        await submitted.wait()
        assert coordinator.client is replacement
        assert coordinator.connection_generation > generation
        _notify(original, LIGHT_ON)
        assert coordinator.controller.protocol_diagnostics == {"app_reported_light_bit": None}
        _notify(replacement, LIGHT_OFF)
        await check
        diagnostics = coordinator.controller.protocol_diagnostics
        assert diagnostics["app_reported_light_bit"] is False
        assert diagnostics["raw_counter_magnitudes"] == (49, 0, 50)
        await press("tsi_rfp_light_toggle")
    assert _writes(replacement) == [
        "0808040000000000",
        "0809040000020000",
        "080a040000020000",
        "080b040000020000",
        "080c040000000000",
        "080d040000000000",
        "080e040000000000",
    ]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_cancelled_submitted_refresh_stays_spent_after_resubscribing():
    client = _client()
    coordinator = _coordinator(client)
    controller = runtime.TsiRfpController(coordinator)
    await controller.start_notify()
    submitted = asyncio.Event()
    settle_write = asyncio.Event()

    async def write(_char, _frame, *, response):
        submitted.set()
        await settle_write.wait()

    client.write_gatt_char.side_effect = write
    pending = asyncio.create_task(controller.refresh_status())
    await submitted.wait()
    pending.cancel()
    settle_write.set()
    with pytest.raises(asyncio.CancelledError):
        await pending

    await controller.stop_notify()
    rebuilt = runtime.TsiRfpController(coordinator)
    await rebuilt.start_notify()
    _notify(client, LIGHT_ON)
    with pytest.raises(ServiceValidationError) as raised:
        await rebuilt.refresh_status()
    assert raised.value.translation_key == "tsi_rfp_refresh_unavailable"
    assert rebuilt.protocol_diagnostics == {"app_reported_light_bit": None}
    assert _writes(client) == ["0801040000000000"]


async def test_cancelled_before_dispatch_preserves_query_opportunity():
    client = _client()
    coordinator = _coordinator(client)
    controller = runtime.TsiRfpController(coordinator)
    await controller.start_notify()
    _reply_to_status(client)

    async with controller.ble_lock:
        pending = asyncio.create_task(controller.refresh_status())
        await asyncio.sleep(0)
        coordinator.cancel_command.set()
    await pending
    client.write_gatt_char.assert_not_awaited()

    coordinator.cancel_command.clear()
    await controller.refresh_status()
    assert _writes(client) == ["0801040000000000"]
