"""Exercise reply-gated MotionFlex entities through Home Assistant."""

from unittest.mock import AsyncMock

import pytest
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.motionflex import controller as motionflex
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.runtime_data import entry_runtime
from tests.test_casper_base import char, frames
from tests.test_motionflex import make, notify


async def test_series_3_keeps_replied_entity_ids_across_notification_loss_and_reload(
    hass, mock_coordinator_connected, mock_bleak_client, mock_config_entry_data, monkeypatch,
):
    monkeypatch.setattr(motionflex, "MENU_DELAY_S", 0)
    monkeypatch.setattr(motionflex, "LIGHT_DELAY_S", 0)
    monkeypatch.setattr(motionflex, "REFRESH_MS", 0)

    client = mock_bleak_client
    _, stub = make("series_3")
    client.services = stub.client.services
    for service in client.services:
        for characteristic in service.characteristics:
            characteristic.descriptors = []
    client.start_notify = AsyncMock()
    client.write_gatt_char = AsyncMock()
    client.stop_notify = AsyncMock()
    client.disconnect = AsyncMock(side_effect=lambda: setattr(client, "is_connected", False))
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="MotionFlex Series 3",
        version=AdjustableBedConfigFlow.VERSION,
        minor_version=AdjustableBedConfigFlow.MINOR_VERSION,
        unique_id=mock_config_entry_data["address"],
        data={
            **mock_config_entry_data,
            const.CONF_BED_TYPE: "motionflex",
            const.CONF_PROTOCOL_VARIANT: "series_3",
            const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_IDLE,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    try:
        coordinator = entry_runtime(hass, entry.entry_id)
        assert await coordinator.async_connect()
        await hass.async_block_till_done()
        registry = er.async_get(hass)
        accessories = {
            "under_bed_lights": "light",
            "light_timer": "select",
            "motionflex_light_off": "button",
            "motionflex_refresh_alarms": "button",
        }

        def accessory_ids():
            return {
                key: registry.async_get_entity_id(
                    domain, const.DOMAIN, coordinator.entity_unique_id(key)
                )
                for key, domain in accessories.items()
            }

        notify(coordinator, "6e090100796e0e00037e")
        await hass.async_block_till_done()
        assert not any(accessory_ids().values())

        notify(coordinator, "6e090100786e0e00037f")
        await hass.async_block_till_done()
        ids = accessory_ids()
        rows = {}
        for key, entity_id in ids.items():
            assert entity_id is not None
            domain = accessories[key]
            rows[key] = registry.async_update_entity(
                entity_id,
                new_entity_id=f"{domain}.bedroom_{key}",
                name=f"Bedroom {key}",
                disabled_by=None,
            )
        await hass.async_block_till_done()
        previous_callback = client.start_notify.call_args.args[1]
        assert await hass.config_entries.async_reload(entry.entry_id)
        coordinator = entry_runtime(hass, entry.entry_id)
        assert await coordinator.async_connect()
        previous_callback(char("1234", "notify"), bytearray.fromhex("6e090100786e0e00037f"))
        await hass.async_block_till_done()
        ids = {key: row.entity_id for key, row in rows.items()}
        assert accessory_ids() == ids
        controller = coordinator.controller
        assert isinstance(controller, motionflex.MotionFlexController)
        assert not controller.supports_light_color_control
        assert not controller.controller_button_available("motionflex_refresh_alarms")

        notify(coordinator, "6e09010078")
        await hass.async_block_till_done()
        state = hass.states.get(ids["motionflex_refresh_alarms"])
        assert state is not None and state.state != STATE_UNAVAILABLE
        assert not controller.supports_light_color_control
        notify(coordinator, "6e0e00037f")
        await hass.async_block_till_done()

        async def call(key, service, **fields):
            await hass.services.async_call(
                accessories[key], service, {"entity_id": ids[key], **fields}, blocking=True
            )

        client.write_gatt_char.reset_mock()
        await call("under_bed_lights", "turn_on")
        await call("light_timer", "select_option", option="5 min")
        await call("motionflex_light_off", "press")
        await call("motionflex_refresh_alarms", "press")
        assert frames(coordinator) == [
            "6e0cff00796e0dff007a", "6e0b012ca6", "6e010075e4", "6e2008050100009c",
        ]
        await controller.stop_notify()
        await hass.async_block_till_done()
        for row in rows.values():
            current = registry.async_get(row.entity_id)
            assert (current.id, current.name, current.disabled_by) == (row.id, row.name, None)
            state = hass.states.get(row.entity_id)
            assert state is not None and state.state == STATE_UNAVAILABLE
        client.write_gatt_char.reset_mock()
        await call("under_bed_lights", "turn_on")
        await call("light_timer", "select_option", option="5 min")
        await call("motionflex_light_off", "press")
        await call("motionflex_refresh_alarms", "press")
        client.write_gatt_char.assert_not_awaited()
        for command in (
            lambda bed: bed.set_light_color((1, 2, 3)),
            lambda bed: bed.set_light_timer("5 min"),
            lambda bed: bed.lights_off(),
            lambda bed: bed.refresh_alarms(),
        ):
            with pytest.raises(ServiceValidationError):
                await coordinator.async_execute_controller_command(command)
        client.write_gatt_char.assert_not_awaited()
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)
