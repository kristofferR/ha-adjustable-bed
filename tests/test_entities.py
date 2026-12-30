"""Tests for Adjustable Bed entities."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, PropertyMock, call, patch

import pytest
from bleak.exc import BleakError
from homeassistant.components.climate.const import HVACMode
from homeassistant.const import CONF_ADDRESS, CONF_NAME, STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.base import BedController
from custom_components.adjustable_bed.beds.leggett.gen2 import LeggettGen2Commands
from custom_components.adjustable_bed.beds.nerum.controller import NerumController
from custom_components.adjustable_bed.button import (
    BUTTON_DESCRIPTIONS,
    _button_translation_key,
)
from custom_components.adjustable_bed.const import (
    BED_TYPE_BEDTECH,
    BED_TYPE_KAIDI,
    BED_TYPE_KEESON,
    BED_TYPE_LEGGETT_GEN2,
    BED_TYPE_MALOUF_LEGACY_OKIN,
    BED_TYPE_MALOUF_NEW_OKIN,
    BED_TYPE_MOTOSLEEP,
    BED_TYPE_OCTO,
    BED_TYPE_OKIN_CST,
    BED_TYPE_OKIN_RF_ECO_BT,
    BED_TYPE_OKIN_UUID,
    BED_TYPE_RICHMAT,
    BED_TYPE_SLEEP_NUMBER,
    BED_TYPE_SLEEP_NUMBER_MCR,
    BED_TYPE_SLEEPSTAR,
    BED_TYPE_SLEEPYS_BOX25,
    CONF_BED_TYPE,
    CONF_DISABLE_ANGLE_SENSING,
    CONF_HAS_MASSAGE,
    CONF_KAIDI_PRODUCT_ID,
    CONF_MALOUF_LAYOUT,
    CONF_MOTOR_COUNT,
    CONF_OCTO_MOTOR_COUNT_OVERRIDE,
    CONF_PREFERRED_ADAPTER,
    CONF_PROTOCOL_VARIANT,
    CONF_RICHMAT_REMOTE,
    DOMAIN,
    KAIDI_VARIANT_SEAT_1,
    KAIDI_VARIANT_SEAT_1_2,
    LEGGETT_GEN2_READ_CHAR_UUID,
    LEGGETT_GEN2_WRITE_CHAR_UUID,
    LINAK_POSITION_MASK_UUID,
    LINAK_POSITION_SERVICE_UUID,
    LINAK_VARIANT_PERFORMANCE,
    MALOUF_LAYOUT_HILO,
    OCTO_VARIANT_STANDARD,
    SLEEP_NUMBER_VARIANT_LEFT,
)
from custom_components.adjustable_bed.pairing import build_single_address_pair_entry_data
from custom_components.adjustable_bed.runtime_data import entry_runtime


def _configure_linak_advanced(client: MagicMock, *, actuator_mask: int = 0xC0) -> None:
    """Model a modern Advanced Linak with mask-selected reference outputs."""
    position_service = SimpleNamespace(
        uuid=LINAK_POSITION_SERVICE_UUID,
        characteristics=[],
    )
    client.services.__iter__ = lambda self: iter((position_service,))
    client.services.__len__ = lambda self: 1
    client.services.get_service = MagicMock(
        side_effect=lambda uuid: (
            position_service if str(uuid).lower() == LINAK_POSITION_SERVICE_UUID else None
        )
    )
    original_read = client.read_gatt_char.side_effect

    async def read_gatt_char(target: object) -> bytes:
        if str(target).lower() == LINAK_POSITION_MASK_UUID:
            return bytes((actuator_mask,))
        return await original_read(target)

    client.read_gatt_char.side_effect = read_gatt_char


class TestCoverEntities:
    """Test cover entities."""

    async def test_cover_entities_created(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Test cover entities are created based on motor count."""
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        # Note: Entity names may be different based on translation
        # Check we have the expected number of cover entities
        cover_states = [
            state for state in hass.states.async_all() if state.entity_id.startswith("cover.")
        ]
        assert len(cover_states) == 2  # back and legs for 2-motor bed

    async def test_malouf_hilo_cover_entities_created(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Malouf Hi-Lo beds should expose back/legs/tilt/lumbar/bed_height only."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Malouf Hi-Lo Bed",
            data={
                "address": "AA:BB:CC:DD:EE:01",
                "name": "Malouf Hi-Lo Bed",
                CONF_BED_TYPE: BED_TYPE_MALOUF_NEW_OKIN,
                CONF_MOTOR_COUNT: 4,
                CONF_MALOUF_LAYOUT: MALOUF_LAYOUT_HILO,
                CONF_HAS_MASSAGE: True,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:01",
            entry_id="malouf_hilo_cover_entry",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        active_keys = ("back", "legs", "tilt", "lumbar", "bed_height")

        for key in active_keys:
            assert (
                registry.async_get_entity_id("cover", DOMAIN, f"AA:BB:CC:DD:EE:01_{key}")
                is not None
            )

        assert registry.async_get_entity_id("cover", DOMAIN, "AA:BB:CC:DD:EE:01_head") is None
        assert registry.async_get_entity_id("cover", DOMAIN, "AA:BB:CC:DD:EE:01_feet") is None

    async def test_okin_cst_uses_fixed_three_motor_layout_and_removes_duplicates(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """CST exposes head/feet/lumbar even when an old entry stored four motors."""
        address = "AA:BB:CC:DD:EE:38"
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Okin CST Bed",
            data={
                CONF_ADDRESS: address,
                CONF_NAME: "Okin CST Bed",
                CONF_BED_TYPE: BED_TYPE_OKIN_CST,
                CONF_MOTOR_COUNT: 4,
                CONF_HAS_MASSAGE: True,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id=address,
            entry_id="okin_cst_cover_entry",
        )
        entry.add_to_hass(hass)

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        for key in ("back", "legs", "tilt"):
            registry.async_get_or_create(
                "cover",
                DOMAIN,
                f"{address}_{key}",
                config_entry=entry,
                suggested_object_id=f"okin_cst_{key}",
            )

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        for key in ("head", "feet", "lumbar"):
            assert registry.async_get_entity_id("cover", DOMAIN, f"{address}_{key}") is not None
        for key in ("back", "legs", "tilt"):
            assert registry.async_get_entity_id("cover", DOMAIN, f"{address}_{key}") is None

    async def test_okin_rf_eco_bt_exposes_only_stair_cover_and_stop(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """OKIN RF ECO BT should expose one stair cover and no bed-only entities."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Elda Stair",
            data={
                "address": "AA:BB:CC:DD:EE:44",
                "name": "Elda Stair",
                CONF_BED_TYPE: BED_TYPE_OKIN_RF_ECO_BT,
                CONF_MOTOR_COUNT: 1,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:44",
            entry_id="okin_rf_eco_bt_entity_entry",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        assert registry.async_get_entity_id("cover", DOMAIN, "AA:BB:CC:DD:EE:44_stair")
        for key in ("back", "legs", "head", "feet"):
            assert registry.async_get_entity_id("cover", DOMAIN, f"AA:BB:CC:DD:EE:44_{key}") is None

        assert registry.async_get_entity_id("button", DOMAIN, "AA:BB:CC:DD:EE:44_stop")
        for key in ("preset_flat", "preset_memory_1", "toggle_light", "massage_all_toggle"):
            assert (
                registry.async_get_entity_id("button", DOMAIN, f"AA:BB:CC:DD:EE:44_{key}") is None
            )

    async def test_octo_rtv_exposes_only_tv_lift_cover_and_stop(
        self,
        hass: HomeAssistant,
        mock_octo_ready_transport,
        enable_custom_integrations,
    ):
        """OCTO RTV should expose a lift, never bed-only entities."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="RTV",
            data={
                "address": "AA:BB:CC:DD:EE:98",
                "name": "RTV",
                CONF_BED_TYPE: BED_TYPE_OCTO,
                CONF_MOTOR_COUNT: 1,
                CONF_OCTO_MOTOR_COUNT_OVERRIDE: "1",
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
                CONF_PROTOCOL_VARIANT: OCTO_VARIANT_STANDARD,
            },
            unique_id="AA:BB:CC:DD:EE:98",
            entry_id="octo_rtv_entity_entry",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        address = "AA:BB:CC:DD:EE:98"
        entry_entities = er.async_entries_for_config_entry(registry, entry.entry_id)
        assert {
            (registered.entity_id.partition(".")[0], registered.unique_id)
            for registered in entry_entities
        } == {
            ("binary_sensor", f"{address}_ble_connection"),
            ("button", f"{address}_connect"),
            ("button", f"{address}_disconnect"),
            ("button", f"{address}_stop"),
            ("cover", f"{address}_tv_lift"),
        }

    async def test_malouf_hilo_cover_setup_removes_stale_head_and_feet(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Malouf Hi-Lo setup should remove stale duplicate head/feet cover entities."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Legacy Malouf Hi-Lo Bed",
            data={
                "address": "AA:BB:CC:DD:EE:02",
                "name": "Legacy Malouf Hi-Lo Bed",
                CONF_BED_TYPE: BED_TYPE_MALOUF_LEGACY_OKIN,
                CONF_MOTOR_COUNT: 4,
                CONF_HAS_MASSAGE: True,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:02",
            entry_id="legacy_malouf_hilo_cover_entry",
        )
        entry.add_to_hass(hass)

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        registry.async_get_or_create(
            "cover",
            DOMAIN,
            "AA:BB:CC:DD:EE:02_head",
            config_entry=entry,
            suggested_object_id="legacy_malouf_hi_lo_bed_head",
        )
        registry.async_get_or_create(
            "cover",
            DOMAIN,
            "AA:BB:CC:DD:EE:02_feet",
            config_entry=entry,
            suggested_object_id="legacy_malouf_hi_lo_bed_feet",
        )

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert registry.async_get_entity_id("cover", DOMAIN, "AA:BB:CC:DD:EE:02_head") is None
        assert registry.async_get_entity_id("cover", DOMAIN, "AA:BB:CC:DD:EE:02_feet") is None

    async def test_okin_uuid_setup_removes_stale_stair_cover(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Recovering an OKIMAT bed removes the orphaned RF ECO BT stair cover (#406)."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Recovered OKIMAT Bed",
            data={
                "address": "AA:BB:CC:DD:EE:46",
                "name": "Recovered OKIMAT Bed",
                CONF_BED_TYPE: BED_TYPE_OKIN_UUID,
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:46",
            entry_id="recovered_okimat_entry",
        )
        entry.add_to_hass(hass)

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        # Seed the orphaned stair cover left behind by the old RF ECO BT profile.
        registry.async_get_or_create(
            "cover",
            DOMAIN,
            "AA:BB:CC:DD:EE:46_stair",
            config_entry=entry,
            suggested_object_id="recovered_okimat_bed_stair",
        )

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert registry.async_get_entity_id("cover", DOMAIN, "AA:BB:CC:DD:EE:46_stair") is None
        for key in ("back", "legs"):
            assert (
                registry.async_get_entity_id("cover", DOMAIN, f"AA:BB:CC:DD:EE:46_{key}")
                is not None
            )

    async def test_box25_cover_entities_use_box25_layout(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """BOX25 should expose head/feet/lumbar/tilt covers, not back/legs."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Sleepy's BOX25 Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:25",
                CONF_NAME: "Sleepy's BOX25 Bed",
                CONF_BED_TYPE: BED_TYPE_SLEEPYS_BOX25,
                CONF_MOTOR_COUNT: 4,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: False,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:25",
            entry_id="sleepys_box25_cover_entry",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        for key in ("head", "feet", "lumbar", "tilt"):
            assert (
                registry.async_get_entity_id("cover", DOMAIN, f"AA:BB:CC:DD:EE:25_{key}")
                is not None
            )

        assert registry.async_get_entity_id("cover", DOMAIN, "AA:BB:CC:DD:EE:25_back") is None
        assert registry.async_get_entity_id("cover", DOMAIN, "AA:BB:CC:DD:EE:25_legs") is None

    async def test_box25_cover_setup_removes_stale_back_and_legs(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """BOX25 setup should remove stale back/legs cover entities."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Legacy Sleepy's BOX25 Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:26",
                CONF_NAME: "Legacy Sleepy's BOX25 Bed",
                CONF_BED_TYPE: BED_TYPE_SLEEPYS_BOX25,
                CONF_MOTOR_COUNT: 4,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: False,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:26",
            entry_id="sleepys_box25_stale_cover_entry",
        )
        entry.add_to_hass(hass)

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        registry.async_get_or_create(
            "cover",
            DOMAIN,
            "AA:BB:CC:DD:EE:26_back",
            config_entry=entry,
            suggested_object_id="legacy_sleepys_box25_back",
        )
        registry.async_get_or_create(
            "cover",
            DOMAIN,
            "AA:BB:CC:DD:EE:26_legs",
            config_entry=entry,
            suggested_object_id="legacy_sleepys_box25_legs",
        )

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert registry.async_get_entity_id("cover", DOMAIN, "AA:BB:CC:DD:EE:26_back") is None
        assert registry.async_get_entity_id("cover", DOMAIN, "AA:BB:CC:DD:EE:26_legs") is None

    async def test_cover_open_close(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ):
        """Test cover open and close commands."""
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        # Get a cover entity
        cover_entities = [
            state.entity_id
            for state in hass.states.async_all()
            if state.entity_id.startswith("cover.")
        ]
        assert len(cover_entities) > 0

        entity_id = cover_entities[0]

        # Test open
        await hass.services.async_call(
            "cover",
            "open_cover",
            {"entity_id": entity_id},
            blocking=True,
        )

        # Verify command was sent
        assert mock_bleak_client.write_gatt_char.call_count >= 1
        mock_bleak_client.write_gatt_char.reset_mock()

        # Test close
        await hass.services.async_call(
            "cover",
            "close_cover",
            {"entity_id": entity_id},
            blocking=True,
        )

        assert mock_bleak_client.write_gatt_char.call_count >= 1

    async def test_cover_stop(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ):
        """Test cover stop command."""
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        cover_entities = [
            state.entity_id
            for state in hass.states.async_all()
            if state.entity_id.startswith("cover.")
        ]
        entity_id = cover_entities[0]

        await hass.services.async_call(
            "cover",
            "stop_cover",
            {"entity_id": entity_id},
            blocking=True,
        )

        mock_bleak_client.write_gatt_char.assert_called()

    async def test_cover_open_propagates_command_errors(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Cover open should surface transport failures to HA callers."""
        del mock_coordinator_connected, enable_custom_integrations
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        cover_entities = [
            state.entity_id
            for state in hass.states.async_all()
            if state.entity_id.startswith("cover.")
        ]
        entity_id = cover_entities[0]

        coordinator = hass.data[DOMAIN][mock_config_entry.entry_id]
        coordinator.async_execute_controller_command = AsyncMock(side_effect=RuntimeError("boom"))

        with pytest.raises(RuntimeError, match="boom"):
            await hass.services.async_call(
                "cover",
                "open_cover",
                {"entity_id": entity_id},
                blocking=True,
            )

    async def test_cover_stop_propagates_command_errors(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Cover stop should surface transport failures to HA callers."""
        del mock_coordinator_connected, enable_custom_integrations
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        cover_entities = [
            state.entity_id
            for state in hass.states.async_all()
            if state.entity_id.startswith("cover.")
        ]
        entity_id = cover_entities[0]

        coordinator = hass.data[DOMAIN][mock_config_entry.entry_id]
        # The Stop is a STOP admission that runs the motor's stop as a command does.
        coordinator._async_execute_controller_operation = AsyncMock(
            side_effect=RuntimeError("boom")
        )

        with pytest.raises(RuntimeError, match="boom"):
            await hass.services.async_call(
                "cover",
                "stop_cover",
                {"entity_id": entity_id},
                blocking=True,
            )


class TestNumberEntities:
    """Test number entities."""

    @pytest.mark.parametrize("paired", [False, True])
    async def test_massage_strength_follows_the_link(
        self, hass, mock_coordinator_connected, enable_custom_integrations, paired
    ):
        from homeassistant.helpers import entity_registry as er

        address = "AA:BB:CC:DD:EE:FF"
        data = {
            CONF_ADDRESS: address,
            CONF_NAME: "Kaidi",
            CONF_BED_TYPE: BED_TYPE_KAIDI,
            CONF_PROTOCOL_VARIANT: KAIDI_VARIANT_SEAT_1_2,
            CONF_KAIDI_PRODUCT_ID: 134,
            CONF_DISABLE_ANGLE_SENSING: False,
            CONF_MOTOR_COUNT: 3,
            CONF_HAS_MASSAGE: True,
        }
        if paired:
            data = build_single_address_pair_entry_data(data, name="Kaidi")
        entry = MockConfigEntry(domain=DOMAIN, unique_id=address, data=data)
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        coordinator = entry_runtime(hass, entry.entry_id)
        levels = [
            er.async_get(hass).async_get_entity_id(
                "number", DOMAIN, f"{address}_massage_head_intensity{suffix}"
            )
            for suffix in (("_left", "_right", "_both") if paired else ("",))
        ]
        assert all(levels)
        assert await coordinator.async_connect()
        assert all(hass.states.is_state(level, "0.0") for level in levels)
        await coordinator.async_disconnect()
        assert all(hass.states.is_state(level, "unknown") for level in levels)
        assert await coordinator.async_connect()
        assert all(hass.states.is_state(level, "0.0") for level in levels)

    async def test_sleepstar_number_entities_follow_custom_motor_specs(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """SLEEPSTAR should expose all five percentage-backed position zones."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="SLEEPSTAR Numbers",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:47",
                CONF_NAME: "SLEEPSTAR Numbers",
                CONF_BED_TYPE: BED_TYPE_SLEEPSTAR,
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: False,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:47",
            entry_id="sleepstar_number_entry",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        expected_keys = (
            "head_position",
            "feet_position",
            "lumbar_position",
            "sleepstar_part4_position",
            "sleepstar_part5_position",
        )
        for key in expected_keys:
            entity_id = registry.async_get_entity_id("number", DOMAIN, f"AA:BB:CC:DD:EE:47_{key}")
            assert entity_id is not None
            state = hass.states.get(entity_id)
            assert state is not None
            assert state.attributes["min"] == 0
            assert state.attributes["max"] == 100
            assert state.attributes["unit_of_measurement"] == "%"

        assert (
            registry.async_get_entity_id("number", DOMAIN, "AA:BB:CC:DD:EE:47_back_position")
            is None
        )
        assert (
            registry.async_get_entity_id("number", DOMAIN, "AA:BB:CC:DD:EE:47_legs_position")
            is None
        )

    async def test_box25_number_entities_include_head_feet_and_lumbar_position(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """BOX25 should create head/feet/lumbar position sliders, but not back/legs."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Sleepy's BOX25 Numbers",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:27",
                CONF_NAME: "Sleepy's BOX25 Numbers",
                CONF_BED_TYPE: BED_TYPE_SLEEPYS_BOX25,
                CONF_MOTOR_COUNT: 4,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: False,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:27",
            entry_id="sleepys_box25_number_entry",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        assert (
            registry.async_get_entity_id("number", DOMAIN, "AA:BB:CC:DD:EE:27_head_position")
            is not None
        )
        assert (
            registry.async_get_entity_id("number", DOMAIN, "AA:BB:CC:DD:EE:27_feet_position")
            is not None
        )
        assert (
            registry.async_get_entity_id("number", DOMAIN, "AA:BB:CC:DD:EE:27_lumbar_position")
            is not None
        )
        assert (
            registry.async_get_entity_id("number", DOMAIN, "AA:BB:CC:DD:EE:27_back_position")
            is None
        )
        assert (
            registry.async_get_entity_id("number", DOMAIN, "AA:BB:CC:DD:EE:27_legs_position")
            is None
        )

    async def test_okin_cst_creates_no_position_number_entities(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """CST notifications do not encode motor positions."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="OKIN CST Numbers",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:28",
                CONF_NAME: "OKIN CST Numbers",
                CONF_BED_TYPE: BED_TYPE_OKIN_CST,
                CONF_MOTOR_COUNT: 3,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: False,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:28",
            entry_id="okin_cst_number_entry",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        for axis in ("back", "legs", "head", "feet"):
            assert (
                registry.async_get_entity_id("number", DOMAIN, f"AA:BB:CC:DD:EE:28_{axis}_position")
                is None
            )


class TestSleepNumberEntities:
    """Test Sleep Number specific entity setup."""

    async def test_sleep_number_entities_include_presence_sleep_number_and_climate_controls(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Sleep Number should expose light, split presence, sleep-number, and climate entities."""
        del mock_coordinator_connected, enable_custom_integrations
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Sleep Number Feature Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:41",
                CONF_NAME: "Sleep Number Feature Bed",
                CONF_BED_TYPE: BED_TYPE_SLEEP_NUMBER,
                CONF_PROTOCOL_VARIANT: SLEEP_NUMBER_VARIANT_LEFT,
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:41",
            entry_id="sleep_number_feature_entry",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)

        assert (
            registry.async_get_entity_id("light", DOMAIN, "AA:BB:CC:DD:EE:41_under_bed_lights")
            is not None
        )
        assert (
            registry.async_get_entity_id("number", DOMAIN, "AA:BB:CC:DD:EE:41_light_level")
            is not None
        )
        assert (
            registry.async_get_entity_id("select", DOMAIN, "AA:BB:CC:DD:EE:41_light_timer")
            is not None
        )
        assert (
            registry.async_get_entity_id(
                "number",
                DOMAIN,
                "AA:BB:CC:DD:EE:41_sleep_number_setting",
            )
            is None
        )
        left_sleep_number_entity_id = registry.async_get_entity_id(
            "number",
            DOMAIN,
            "AA:BB:CC:DD:EE:41_sleep_number_setting_left",
        )
        right_sleep_number_entity_id = registry.async_get_entity_id(
            "number",
            DOMAIN,
            "AA:BB:CC:DD:EE:41_sleep_number_setting_right",
        )
        assert left_sleep_number_entity_id is not None
        assert right_sleep_number_entity_id is not None
        assert hass.states.get(left_sleep_number_entity_id).state == "45.0"
        assert hass.states.get(right_sleep_number_entity_id).state == "65.0"

        left_presence_entity_id = registry.async_get_entity_id(
            "binary_sensor",
            DOMAIN,
            "AA:BB:CC:DD:EE:41_bed_presence_left",
        )
        assert left_presence_entity_id is not None
        # Occupancy is a dashboard value, enabled by default.
        assert hass.states.get(left_presence_entity_id) is not None
        right_presence_entity_id = registry.async_get_entity_id(
            "binary_sensor",
            DOMAIN,
            "AA:BB:CC:DD:EE:41_bed_presence_right",
        )
        assert right_presence_entity_id is not None
        # Occupancy is a dashboard value, enabled by default.
        assert hass.states.get(right_presence_entity_id) is not None
        assert (
            registry.async_get_entity_id(
                "binary_sensor",
                DOMAIN,
                "AA:BB:CC:DD:EE:41_bed_presence",
            )
            is None
        )
        assert (
            registry.async_get_entity_id(
                "select",
                DOMAIN,
                "AA:BB:CC:DD:EE:41_thermal_timer",
            )
            is None
        )
        assert (
            registry.async_get_entity_id(
                "select",
                DOMAIN,
                "AA:BB:CC:DD:EE:41_footwarming_timer",
            )
            is None
        )
        thermal_timer_left_entity_id = registry.async_get_entity_id(
            "select",
            DOMAIN,
            "AA:BB:CC:DD:EE:41_thermal_timer_left",
        )
        thermal_timer_right_entity_id = registry.async_get_entity_id(
            "select",
            DOMAIN,
            "AA:BB:CC:DD:EE:41_thermal_timer_right",
        )
        footwarming_timer_left_entity_id = registry.async_get_entity_id(
            "select",
            DOMAIN,
            "AA:BB:CC:DD:EE:41_footwarming_timer_left",
        )
        footwarming_timer_right_entity_id = registry.async_get_entity_id(
            "select",
            DOMAIN,
            "AA:BB:CC:DD:EE:41_footwarming_timer_right",
        )
        assert thermal_timer_left_entity_id is not None
        assert thermal_timer_right_entity_id is not None
        assert footwarming_timer_left_entity_id is not None
        assert footwarming_timer_right_entity_id is not None
        assert hass.states.get(thermal_timer_left_entity_id).state == "2 hr"
        assert hass.states.get(thermal_timer_right_entity_id).state == "2 hr"
        assert hass.states.get(footwarming_timer_left_entity_id).state == "2 hr"
        assert hass.states.get(footwarming_timer_right_entity_id).state == "2 hr"

        assert (
            registry.async_get_entity_id(
                "climate",
                DOMAIN,
                "AA:BB:CC:DD:EE:41_sleep_number_thermal_climate",
            )
            is None
        )
        assert (
            registry.async_get_entity_id(
                "climate",
                DOMAIN,
                "AA:BB:CC:DD:EE:41_footwarming_climate",
            )
            is None
        )
        thermal_left_entity_id = registry.async_get_entity_id(
            "climate",
            DOMAIN,
            "AA:BB:CC:DD:EE:41_sleep_number_thermal_climate_left",
        )
        thermal_right_entity_id = registry.async_get_entity_id(
            "climate",
            DOMAIN,
            "AA:BB:CC:DD:EE:41_sleep_number_thermal_climate_right",
        )
        footwarming_left_entity_id = registry.async_get_entity_id(
            "climate",
            DOMAIN,
            "AA:BB:CC:DD:EE:41_footwarming_climate_left",
        )
        footwarming_right_entity_id = registry.async_get_entity_id(
            "climate",
            DOMAIN,
            "AA:BB:CC:DD:EE:41_footwarming_climate_right",
        )
        assert thermal_left_entity_id is not None
        assert thermal_right_entity_id is not None
        assert footwarming_left_entity_id is not None
        assert footwarming_right_entity_id is not None
        # The mock bed has Heidi present with heating_push_low active, so the
        # unified thermal entity should report heating.
        thermal_state = hass.states.get(thermal_left_entity_id)
        assert thermal_state.state == "heat"
        assert thermal_state.attributes["backend"] == "heidi"
        assert thermal_state.attributes["side"] == "left"
        assert "cool" in thermal_state.attributes["hvac_modes"]
        assert "heat" in thermal_state.attributes["hvac_modes"]
        # `boost` is cooling-only and must not be advertised while the
        # entity is currently in HEAT mode, so the preset list is the base
        # three presets here.
        assert thermal_state.attributes["preset_modes"] == ["low", "medium", "high"]
        thermal_right_state = hass.states.get(thermal_right_entity_id)
        assert thermal_right_state.state == "off"
        assert thermal_right_state.attributes["backend"] == "heidi"
        assert thermal_right_state.attributes["side"] == "right"
        assert hass.states.get(footwarming_left_entity_id).state == "heat"
        assert hass.states.get(footwarming_right_entity_id).state == "off"

    async def test_single_address_side_names_carry_the_side_once(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ) -> None:
        """A side device named "Bed Left" must not add a second "Left" to its entities."""
        del mock_coordinator_connected, enable_custom_integrations
        from homeassistant.data_entry_flow import FlowResultType
        from homeassistant.helpers import entity_registry as er

        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:43",
                CONF_NAME: "Bed",
                CONF_BED_TYPE: BED_TYPE_SLEEP_NUMBER,
                CONF_PROTOCOL_VARIANT: SLEEP_NUMBER_VARIANT_LEFT,
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:43",
            entry_id="sleep_number_single_address_names",
        )
        entry.add_to_hass(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "pair_sides"}
        )
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"confirm": True}
        )
        assert result["type"] == FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()

        registry = er.async_get(hass)
        expected = {
            ("number", "sleep_number_setting"): "Sleep Number setting",
            ("select", "thermal_timer"): "Climate timer",
            ("select", "footwarming_timer"): "Footwarming timer",
            ("climate", "sleep_number_thermal_climate"): "Climate",
            ("climate", "footwarming_climate"): "Footwarming",
        }
        for side, label in (("left", "Left"), ("right", "Right")):
            for (platform, base), name in expected.items():
                # The unique ID keeps the side the standalone bed gave it.
                entity_id = registry.async_get_entity_id(
                    platform, DOMAIN, f"AA:BB:CC:DD:EE:43_{base}_{side}"
                )
                assert entity_id is not None, (platform, base, side)
                state = hass.states.get(entity_id)
                assert state is not None
                assert state.attributes["friendly_name"] == f"Bed {label} {name}"

    async def test_sleep_number_setup_removes_legacy_single_side_entities(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ) -> None:
        """Sleep Number split entities should remove old generic registry entries."""
        del mock_coordinator_connected, enable_custom_integrations
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Sleep Number Feature Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:42",
                CONF_NAME: "Sleep Number Feature Bed",
                CONF_BED_TYPE: BED_TYPE_SLEEP_NUMBER,
                CONF_PROTOCOL_VARIANT: SLEEP_NUMBER_VARIANT_LEFT,
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:42",
            entry_id="sleep_number_cleanup_entry",
        )
        entry.add_to_hass(hass)

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        registry.async_get_or_create(
            "binary_sensor",
            DOMAIN,
            "AA:BB:CC:DD:EE:42_bed_presence",
            config_entry=entry,
            suggested_object_id="sleep_number_feature_bed_bed_presence",
        )
        registry.async_get_or_create(
            "number",
            DOMAIN,
            "AA:BB:CC:DD:EE:42_sleep_number_setting",
            config_entry=entry,
            suggested_object_id="sleep_number_feature_bed_sleep_number_setting",
        )
        registry.async_get_or_create(
            "select",
            DOMAIN,
            "AA:BB:CC:DD:EE:42_thermal_timer",
            config_entry=entry,
            suggested_object_id="sleep_number_feature_bed_thermal_timer",
        )
        registry.async_get_or_create(
            "select",
            DOMAIN,
            "AA:BB:CC:DD:EE:42_footwarming_timer",
            config_entry=entry,
            suggested_object_id="sleep_number_feature_bed_footwarming_timer",
        )
        registry.async_get_or_create(
            "climate",
            DOMAIN,
            "AA:BB:CC:DD:EE:42_sleep_number_thermal_climate",
            config_entry=entry,
            suggested_object_id="sleep_number_feature_bed_sleep_number_thermal_climate",
        )
        registry.async_get_or_create(
            "climate",
            DOMAIN,
            "AA:BB:CC:DD:EE:42_footwarming_climate",
            config_entry=entry,
            suggested_object_id="sleep_number_feature_bed_footwarming_climate",
        )

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert (
            registry.async_get_entity_id("binary_sensor", DOMAIN, "AA:BB:CC:DD:EE:42_bed_presence")
            is None
        )
        assert (
            registry.async_get_entity_id("number", DOMAIN, "AA:BB:CC:DD:EE:42_sleep_number_setting")
            is None
        )
        assert (
            registry.async_get_entity_id("select", DOMAIN, "AA:BB:CC:DD:EE:42_thermal_timer")
            is None
        )
        assert (
            registry.async_get_entity_id("select", DOMAIN, "AA:BB:CC:DD:EE:42_footwarming_timer")
            is None
        )
        assert (
            registry.async_get_entity_id(
                "climate",
                DOMAIN,
                "AA:BB:CC:DD:EE:42_sleep_number_thermal_climate",
            )
            is None
        )
        assert (
            registry.async_get_entity_id("climate", DOMAIN, "AA:BB:CC:DD:EE:42_footwarming_climate")
            is None
        )

    async def test_sleep_number_thermal_climate_resume_uses_cached_side_preset(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ) -> None:
        """Turning a split thermal climate on should reuse the cached side resume preset."""
        del mock_coordinator_connected, enable_custom_integrations
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Sleep Number Feature Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:41",
                CONF_NAME: "Sleep Number Feature Bed",
                CONF_BED_TYPE: BED_TYPE_SLEEP_NUMBER,
                CONF_PROTOCOL_VARIANT: SLEEP_NUMBER_VARIANT_LEFT,
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:41",
            entry_id="sleep_number_feature_hvac_resume_entry",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        thermal_right_entity_id = registry.async_get_entity_id(
            "climate",
            DOMAIN,
            "AA:BB:CC:DD:EE:41_sleep_number_thermal_climate_right",
        )
        assert thermal_right_entity_id is not None
        assert hass.states.get(thermal_right_entity_id).state == "off"

        await hass.services.async_call(
            "climate",
            "set_hvac_mode",
            {
                "entity_id": thermal_right_entity_id,
                "hvac_mode": HVACMode.COOL,
            },
            blocking=True,
        )
        await hass.async_block_till_done()

        thermal_right_state = hass.states.get(thermal_right_entity_id)
        assert thermal_right_state is not None
        assert thermal_right_state.state == "cool"
        assert thermal_right_state.attributes["preset_mode"] == "low"

    async def test_sleep_number_mcr_entities_include_split_firmness_and_presets(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Older Sleep Number BAM/MCR beds should expose side-specific firmness and preset entities."""
        del mock_coordinator_connected, enable_custom_integrations
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Sleep Number MCR Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:57",
                CONF_NAME: "64:DB:A0:07:DD:08",
                CONF_BED_TYPE: BED_TYPE_SLEEP_NUMBER_MCR,
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:57",
            entry_id="sleep_number_mcr_feature_entry",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)

        under_bed_lights = registry.async_get_entity_id(
            "light",
            DOMAIN,
            "AA:BB:CC:DD:EE:57_under_bed_lights",
        )
        left_sleep_number = registry.async_get_entity_id(
            "number",
            DOMAIN,
            "AA:BB:CC:DD:EE:57_sleep_number_setting_left",
        )
        right_sleep_number = registry.async_get_entity_id(
            "number",
            DOMAIN,
            "AA:BB:CC:DD:EE:57_sleep_number_setting_right",
        )
        left_preset = registry.async_get_entity_id(
            "select",
            DOMAIN,
            "AA:BB:CC:DD:EE:57_foundation_preset_left",
        )
        right_preset = registry.async_get_entity_id(
            "select",
            DOMAIN,
            "AA:BB:CC:DD:EE:57_foundation_preset_right",
        )

        assert under_bed_lights is not None
        assert (
            registry.async_get_entity_id("switch", DOMAIN, "AA:BB:CC:DD:EE:57_under_bed_lights")
            is None
        )
        assert left_sleep_number is not None
        assert right_sleep_number is not None
        assert left_preset is not None
        assert right_preset is not None
        assert hass.states.get(left_sleep_number).state == "35.0"
        assert hass.states.get(right_sleep_number).state == "65.0"
        assert (
            registry.async_get_entity_id("number", DOMAIN, "AA:BB:CC:DD:EE:57_sleep_number_setting")
            is None
        )
        for side in ("left", "right"):
            for axis in ("back", "legs"):
                assert (
                    registry.async_get_entity_id(
                        "cover", DOMAIN, f"AA:BB:CC:DD:EE:57_{axis}_{side}"
                    )
                    is not None
                )
        assert (
            registry.async_get_entity_id(
                "binary_sensor",
                DOMAIN,
                "AA:BB:CC:DD:EE:57_bed_presence_left",
            )
            is None
        )

    async def test_sleep_number_mcr_setup_removes_stale_under_bed_light_switch(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """BAM/MCR should expose an under-bed light entity instead of the legacy switch."""
        del mock_coordinator_connected, enable_custom_integrations
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Sleep Number MCR Light Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:58",
                CONF_NAME: "64:DB:A0:07:DD:09",
                CONF_BED_TYPE: BED_TYPE_SLEEP_NUMBER_MCR,
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:58",
            entry_id="sleep_number_mcr_light_entity_entry",
        )
        entry.add_to_hass(hass)

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        registry.async_get_or_create(
            "switch",
            DOMAIN,
            "AA:BB:CC:DD:EE:58_under_bed_lights",
            config_entry=entry,
            suggested_object_id="sleep_number_mcr_bed_under_bed_lights",
        )

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert (
            registry.async_get_entity_id("light", DOMAIN, "AA:BB:CC:DD:EE:58_under_bed_lights")
            is not None
        )
        assert (
            registry.async_get_entity_id("switch", DOMAIN, "AA:BB:CC:DD:EE:58_under_bed_lights")
            is None
        )

    async def test_sleep_number_mcr_under_bed_light_turn_on_and_off(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ):
        """BAM/MCR under-bed light should behave like a normal on/off light entity."""
        del mock_coordinator_connected, enable_custom_integrations
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Sleep Number MCR Light Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:5A",
                CONF_NAME: "64:DB:A0:07:DD:0B",
                CONF_BED_TYPE: BED_TYPE_SLEEP_NUMBER_MCR,
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:5A",
            entry_id="sleep_number_mcr_light_service_entry",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        entity_id = registry.async_get_entity_id(
            "light", DOMAIN, "AA:BB:CC:DD:EE:5A_under_bed_lights"
        )
        assert entity_id is not None

        mock_bleak_client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            "light",
            "turn_on",
            {"entity_id": entity_id},
            blocking=True,
        )
        assert hass.states.get(entity_id).state == STATE_ON
        assert mock_bleak_client.write_gatt_char.call_count >= 1

        mock_bleak_client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            "light",
            "turn_off",
            {"entity_id": entity_id},
            blocking=True,
        )
        assert hass.states.get(entity_id).state == STATE_OFF
        assert mock_bleak_client.write_gatt_char.call_count >= 1

    async def test_sleep_number_mcr_under_bed_light_restores_last_state(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """BAM/MCR light entities should restore their last known on/off state."""
        del mock_coordinator_connected, enable_custom_integrations
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Sleep Number MCR Light Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:5B",
                CONF_NAME: "64:DB:A0:07:DD:0C",
                CONF_BED_TYPE: BED_TYPE_SLEEP_NUMBER_MCR,
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:5B",
            entry_id="sleep_number_mcr_light_restore_entry",
        )
        entry.add_to_hass(hass)

        def _register_without_initial_state(_coordinator, callback_fn):
            _coordinator._controller_state_callbacks.add(callback_fn)

            def unregister() -> None:
                _coordinator._controller_state_callbacks.discard(callback_fn)

            return unregister

        with (
            patch(
                "custom_components.adjustable_bed.light."
                "AdjustableBedOnOffLight.async_get_last_state",
                new=AsyncMock(return_value=MagicMock(state=STATE_OFF)),
            ),
            patch(
                "custom_components.adjustable_bed.coordinator."
                "AdjustableBedCoordinator.register_controller_state_callback",
                new=_register_without_initial_state,
            ),
        ):
            await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        entity_id = registry.async_get_entity_id(
            "light", DOMAIN, "AA:BB:CC:DD:EE:5B_under_bed_lights"
        )
        assert entity_id is not None
        assert hass.states.get(entity_id).state == STATE_OFF

    async def test_sleep_number_mcr_entities_do_not_include_presence_sensors(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """BAM/MCR should not create presence sensors during normal setup."""
        del mock_coordinator_connected, enable_custom_integrations
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Sleep Number MCR Presence Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:59",
                CONF_NAME: "64:DB:A0:07:DD:0A",
                CONF_BED_TYPE: BED_TYPE_SLEEP_NUMBER_MCR,
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:59",
            entry_id="sleep_number_mcr_presence_entry",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)

        assert (
            registry.async_get_entity_id(
                "binary_sensor",
                DOMAIN,
                "AA:BB:CC:DD:EE:59_bed_presence_left",
            )
            is None
        )
        assert (
            registry.async_get_entity_id(
                "binary_sensor",
                DOMAIN,
                "AA:BB:CC:DD:EE:59_bed_presence_right",
            )
            is None
        )
        assert (
            registry.async_get_entity_id(
                "binary_sensor",
                DOMAIN,
                "AA:BB:CC:DD:EE:59_bed_presence",
            )
            is None
        )


class TestButtonEntities:
    """Test button entities."""

    def test_massage_buttons_cancel_running_commands(self):
        """Massage buttons should preempt long-running movement/preset actions."""
        massage_buttons = [desc for desc in BUTTON_DESCRIPTIONS if desc.key.startswith("massage_")]

        assert len(massage_buttons) > 0
        assert all(desc.cancel_movement for desc in massage_buttons)

    @pytest.mark.parametrize(
        ("left", "right", "name"),
        [("nerum", "nerum", "preset_reading"), ("nerum", "3", "preset_lounge")],
    )
    def test_nerum_names_the_lounge_button_after_its_page(self, left, right, name):
        """A pair shows the app page's own name only if both sides use that page."""
        description = next(d for d in BUTTON_DESCRIPTIONS if d.key == "preset_lounge")

        def side(layout):
            coordinator = MagicMock()
            coordinator.entry.data = {"product_type": layout}
            controller = NerumController(coordinator, "p3")
            return SimpleNamespace(controller_side=None, capability_controller=controller)

        assert _button_translation_key(description, (side(left), side(right))) == name

    def test_massage_timer_label_requires_every_controller_to_report_timer(self):
        """Combined mode actions are timers only when every side agrees."""
        description = next(
            description
            for description in BUTTON_DESCRIPTIONS
            if description.key == "massage_mode_step"
        )
        timer_controller = MagicMock(spec=BedController)
        timer_controller.massage_mode_step_is_timer = True
        mode_controller = MagicMock(spec=BedController)
        mode_controller.massage_mode_step_is_timer = False
        timer_side = SimpleNamespace(controller_side=None, capability_controller=timer_controller)
        mode_side = SimpleNamespace(controller_side=None, capability_controller=mode_controller)

        assert (
            _button_translation_key(
                description,
                (timer_side, timer_side),
            )
            == "massage_timer_step"
        )
        assert (
            _button_translation_key(
                description,
                (timer_side, mode_side),
            )
            == "massage_mode_step"
        )

    async def test_button_entities_created(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Test button entities are created."""
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        button_states = [
            state for state in hass.states.async_all() if state.entity_id.startswith("button.")
        ]

        # The mock has no reference-output service, so it represents the
        # app's Standard model: flat, both-up, stop and connection controls.
        # Lighting has its own light entity. The one-press defaults reset, the
        # destructive factory reset and the diagnostic wake are registered but
        # disabled.
        assert len(button_states) == 5

    async def test_button_entities_with_massage(
        self,
        hass: HomeAssistant,
        mock_config_entry_data: dict,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Test massage button entities are created when has_massage=True."""
        from pytest_homeassistant.common import MockConfigEntry

        # Create entry with massage enabled
        mock_config_entry_data["has_massage"] = True
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Test Bed",
            data=mock_config_entry_data,
            unique_id="AA:BB:CC:DD:EE:FF",
            entry_id="massage_entry_id",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        button_states = [
            state for state in hass.states.async_all() if state.entity_id.startswith("button.")
        ]

        # Five enabled Standard-model base actions plus the modern app's eleven
        # massage actions. Memory controls are absent without the reference
        # service, exactly as they are in Bed Control.
        assert len(button_states) == 16

    async def test_keeson_base_exposes_direct_massage_buttons(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Keeson Base should expose its verified wave and intensity actions."""
        address = "AA:BB:CC:DD:EE:50"
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Keeson Base Massage Bed",
            data={
                CONF_ADDRESS: address,
                CONF_NAME: "Keeson Base Massage Bed",
                CONF_BED_TYPE: BED_TYPE_KEESON,
                CONF_PROTOCOL_VARIANT: "base",
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: True,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id=address,
            entry_id="keeson_base_massage_entry",
        )
        entry.add_to_hass(hass)

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        established_timer = registry.async_get_or_create(
            "button",
            DOMAIN,
            f"{address}_massage_mode_step",
            config_entry=entry,
            suggested_object_id="keeson_base_massage_bed_massage_mode",
        )
        old_level_1 = registry.async_get_or_create(
            "button",
            DOMAIN,
            f"{address}_massage_intensity_1",
            config_entry=entry,
            suggested_object_id="keeson_base_massage_bed_massage_intensity_1",
        )
        old_level_2 = registry.async_get_or_create(
            "button",
            DOMAIN,
            f"{address}_massage_intensity_2",
            config_entry=entry,
            suggested_object_id="keeson_base_massage_bed_massage_intensity_2",
        )
        established_level_2 = registry.async_get_or_create(
            "button",
            DOMAIN,
            f"{address}_massage_intensity_level_2",
            config_entry=entry,
            suggested_object_id="keeson_base_massage_bed_massage_intensity_level_2",
        )

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        for key in (
            "massage_mode_step",
            "massage_wave_next",
            "massage_wave_previous",
            "massage_intensity_level_1",
            "massage_intensity_level_2",
            "massage_intensity_level_3",
        ):
            assert registry.async_get_entity_id("button", DOMAIN, f"{address}_{key}") is not None

        timer_entity_id = registry.async_get_entity_id(
            "button", DOMAIN, f"{address}_massage_mode_step"
        )
        assert timer_entity_id == str(established_timer.entity_id)
        timer_state = hass.states.get(timer_entity_id)
        assert timer_state is not None
        assert timer_state.name.endswith("Massage timer")

        # 3.6 briefly shipped different unique IDs. Migrate them without
        # changing an existing entity ID, and prefer an established pre-3.6
        # entity when both forms are present.
        assert registry.async_get_entity_id(
            "button", DOMAIN, f"{address}_massage_intensity_level_1"
        ) == str(old_level_1.entity_id)
        assert registry.async_get_entity_id(
            "button", DOMAIN, f"{address}_massage_intensity_level_2"
        ) == str(established_level_2.entity_id)
        assert (
            registry.async_get_entity_id("button", DOMAIN, f"{address}_massage_intensity_1") is None
        )
        assert (
            registry.async_get_entity_id("button", DOMAIN, f"{address}_massage_intensity_2") is None
        )
        assert registry.async_get(str(old_level_2.entity_id)) is None

    async def test_intensity_id_migration_removes_unsupported_stale_button(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Migrated 3.6 intensity entities should not linger on other variants."""
        address = "AA:BB:CC:DD:EE:51"
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Keeson KSBT Bed",
            data={
                CONF_ADDRESS: address,
                CONF_NAME: "Keeson KSBT Bed",
                CONF_BED_TYPE: BED_TYPE_KEESON,
                CONF_PROTOCOL_VARIANT: "ksbt",
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: True,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id=address,
            entry_id="keeson_ksbt_stale_intensity_entry",
        )
        entry.add_to_hass(hass)

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        stale = registry.async_get_or_create(
            "button",
            DOMAIN,
            f"{address}_massage_intensity_1",
            config_entry=entry,
            suggested_object_id="keeson_ksbt_bed_massage_intensity_1",
        )

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert registry.async_get(str(stale.entity_id)) is None
        assert (
            registry.async_get_entity_id("button", DOMAIN, f"{address}_massage_intensity_1") is None
        )
        assert (
            registry.async_get_entity_id("button", DOMAIN, f"{address}_massage_intensity_level_1")
            is None
        )

    async def test_kaidi_entities_expose_book_leisure_and_filtered_massage(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Kaidi should expose the newly wired presets and clean light/massage entities."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Kaidi Feature Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:40",
                CONF_NAME: "Kaidi Feature Bed",
                CONF_BED_TYPE: BED_TYPE_KAIDI,
                CONF_PROTOCOL_VARIANT: KAIDI_VARIANT_SEAT_1,
                CONF_KAIDI_PRODUCT_ID: 135,
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: True,
                CONF_DISABLE_ANGLE_SENSING: False,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:40",
            entry_id="kaidi_feature_entry",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)

        assert (
            registry.async_get_entity_id("button", DOMAIN, "AA:BB:CC:DD:EE:40_preset_tv")
            is not None
        )
        assert (
            registry.async_get_entity_id("button", DOMAIN, "AA:BB:CC:DD:EE:40_preset_lounge")
            is not None
        )
        assert (
            registry.async_get_entity_id("light", DOMAIN, "AA:BB:CC:DD:EE:40_under_bed_lights")
            is not None
        )
        assert (
            registry.async_get_entity_id("button", DOMAIN, "AA:BB:CC:DD:EE:40_toggle_light") is None
        )

        for key, offered in (
            ("massage_head_intensity", True), ("massage_foot_intensity", True),
            ("back_position", False), ("legs_position", False),
        ):
            entity_id = registry.async_get_entity_id("number", DOMAIN, f"AA:BB:CC:DD:EE:40_{key}")
            assert (entity_id is not None) is offered, key
        assert registry.async_get_entity_id("cover", DOMAIN, "AA:BB:CC:DD:EE:40_lumbar") is not None
        assert (
            registry.async_get_entity_id("number", DOMAIN, "AA:BB:CC:DD:EE:40_head_position")
            is None
        )

        assert (
            registry.async_get_entity_id("select", DOMAIN, "AA:BB:CC:DD:EE:40_massage_timer")
            is not None
        )
        assert (
            registry.async_get_entity_id("button", DOMAIN, "AA:BB:CC:DD:EE:40_massage_all_toggle")
            is not None
        )
        assert (
            registry.async_get_entity_id("button", DOMAIN, "AA:BB:CC:DD:EE:40_massage_mode_step")
            is None
        )
        assert (
            registry.async_get_entity_id("button", DOMAIN, "AA:BB:CC:DD:EE:40_massage_all_up")
            is None
        )
        assert (
            registry.async_get_entity_id("button", DOMAIN, "AA:BB:CC:DD:EE:40_massage_head_toggle")
            is None
        )
        assert (
            registry.async_get_entity_id("button", DOMAIN, "AA:BB:CC:DD:EE:40_massage_foot_toggle")
            is None
        )

    async def test_preset_button_press(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ):
        """Test pressing a preset button sends command."""
        del mock_coordinator_connected, enable_custom_integrations
        hass.config_entries.async_update_entry(
            mock_config_entry,
            data={**mock_config_entry.data, CONF_BED_TYPE: BED_TYPE_OKIN_CST},
        )
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        # Find a preset button
        button_entities = [
            state.entity_id
            for state in hass.states.async_all()
            if state.entity_id.startswith("button.") and state.entity_id.endswith("_flat")
        ]
        assert len(button_entities) > 0

        entity_id = button_entities[0]

        await hass.services.async_call(
            "button",
            "press",
            {"entity_id": entity_id},
            blocking=True,
        )

        mock_bleak_client.write_gatt_char.assert_called()

    async def test_preset_button_press_propagates_command_errors(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Preset button presses should surface transport failures to HA callers."""
        del mock_coordinator_connected, enable_custom_integrations
        hass.config_entries.async_update_entry(
            mock_config_entry,
            data={**mock_config_entry.data, CONF_BED_TYPE: BED_TYPE_OKIN_CST},
        )
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        button_entities = [
            state.entity_id
            for state in hass.states.async_all()
            if state.entity_id.startswith("button.") and state.entity_id.endswith("_flat")
        ]
        entity_id = button_entities[0]

        coordinator = hass.data[DOMAIN][mock_config_entry.entry_id]
        coordinator.async_execute_controller_command = AsyncMock(side_effect=RuntimeError("boom"))

        with pytest.raises(RuntimeError, match="boom"):
            await hass.services.async_call(
                "button",
                "press",
                {"entity_id": entity_id},
                blocking=True,
            )

    async def test_connect_button_press_raises_when_reconnect_fails(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Connect button should not report success when reconnect fails."""
        del mock_coordinator_connected, enable_custom_integrations
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        button_entities = [
            state.entity_id
            for state in hass.states.async_all()
            if state.entity_id.startswith("button.") and state.entity_id.endswith("_connect")
        ]
        assert len(button_entities) == 1
        entity_id = button_entities[0]

        coordinator = hass.data[DOMAIN][mock_config_entry.entry_id]
        coordinator.async_ensure_connected = AsyncMock(return_value=False)

        with pytest.raises(HomeAssistantError) as raised:
            await hass.services.async_call(
                "button",
                "press",
                {"entity_id": entity_id},
                blocking=True,
            )
        assert raised.value.translation_key == "bed_not_connected"

    @pytest.mark.parametrize(
        ("domain", "service", "suffix"),
        [
            ("button", "press", "_flat"),
            ("button", "press", "_stop_all"),
            ("cover", "open_cover", "_head"),
            ("cover", "stop_cover", "_head"),
            (DOMAIN, "stop_all", None),
        ],
    )
    async def test_unreachable_bed_raises_translated_error_without_traceback(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        enable_custom_integrations,
        caplog: pytest.LogCaptureFixture,
        domain: str,
        service: str,
        suffix: str | None,
    ):
        """A control or action on a bed that is off or out of range says so plainly.

        The error is Home Assistant's own, translated, and nothing logs a traceback.
        """
        del mock_coordinator_connected, enable_custom_integrations
        hass.config_entries.async_update_entry(
            mock_config_entry,
            data={**mock_config_entry.data, CONF_BED_TYPE: BED_TYPE_OKIN_CST},
        )
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
        coordinator = hass.data[DOMAIN][mock_config_entry.entry_id]
        await coordinator.async_disconnect()
        coordinator.async_ensure_connected = AsyncMock(return_value=False)
        if suffix is None:
            [device] = dr.async_entries_for_config_entry(
                dr.async_get(hass), mock_config_entry.entry_id
            )
            data = {"device_id": [device.id]}
        else:
            [entity_id] = [
                state.entity_id
                for state in hass.states.async_all(domain)
                if state.entity_id.endswith(suffix)
            ]
            data = {"entity_id": entity_id}
        caplog.clear()

        with pytest.raises(HomeAssistantError) as raised:
            await hass.services.async_call(domain, service, data, blocking=True)

        assert raised.value.translation_key == "bed_not_connected"
        assert isinstance(raised.value, ConnectionError)
        assert not [record for record in caplog.records if record.exc_info]
        assert not [record for record in caplog.records if record.levelno >= logging.ERROR]


class TestSwitchEntities:
    """Test switch entities."""

    async def test_discrete_light_is_a_light_not_a_switch(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """A bed with on/off light commands gets a light entity and no light switch."""
        hass.config_entries.async_update_entry(
            mock_config_entry,
            data={**mock_config_entry.data, CONF_BED_TYPE: BED_TYPE_OKIN_CST},
        )
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        states = hass.states.async_all()
        assert not [state for state in states if state.entity_id.startswith("switch.")]
        assert len([state for state in states if state.entity_id.startswith("light.")]) == 1

    async def test_failed_light_turn_off_keeps_auto_off_timer(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """A failed turn-off should not drop the hardware auto-off fallback timer."""
        del mock_coordinator_connected, enable_custom_integrations
        hass.config_entries.async_update_entry(
            mock_config_entry,
            data={**mock_config_entry.data, CONF_BED_TYPE: BED_TYPE_OKIN_CST},
        )
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        light_entities = [
            state.entity_id
            for state in hass.states.async_all()
            if state.entity_id.startswith("light.")
        ]
        assert len(light_entities) == 1
        entity_id = light_entities[0]

        coordinator = hass.data[DOMAIN][mock_config_entry.entry_id]
        with patch.object(
            type(coordinator.controller),
            "light_auto_off_seconds",
            new_callable=PropertyMock,
            return_value=0.01,
        ):
            scheduled_auto_off: Callable[[], None] | None = None
            auto_off_handle = MagicMock()
            original_call_later = hass.loop.call_later

            def capture_auto_off(
                delay: float,
                callback: Callable[..., None],
                *args: object,
            ) -> object:
                nonlocal scheduled_auto_off
                if getattr(callback, "__name__", "") == "expire":

                    def invoke_auto_off() -> None:
                        callback(*args)

                    scheduled_auto_off = invoke_auto_off
                    return auto_off_handle
                return original_call_later(delay, callback, *args)

            with patch.object(hass.loop, "call_later", side_effect=capture_auto_off):
                await hass.services.async_call(
                    "light",
                    "turn_on",
                    {"entity_id": entity_id},
                    blocking=True,
                )
                assert hass.states.get(entity_id).state == STATE_ON

                coordinator.async_execute_controller_command = AsyncMock(
                    side_effect=RuntimeError("boom")
                )

                with pytest.raises(RuntimeError, match="boom"):
                    await hass.services.async_call(
                        "light",
                        "turn_off",
                        {"entity_id": entity_id},
                        blocking=True,
                    )

                assert hass.states.get(entity_id).state == STATE_ON

            assert scheduled_auto_off is not None
            scheduled_auto_off()
            await hass.async_block_till_done()

        assert hass.states.get(entity_id).state == STATE_OFF


class TestLightEntities:
    """Test light entities."""

    @pytest.mark.parametrize("restored", [None, "on", "off", "unknown", "unavailable"])
    async def test_linak_initializes_light_off_with_discrete_commands(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
        restored: str | None,
    ):
        """Preserve entity identity and replace stale state with a physical OFF."""
        from homeassistant.core import State
        from homeassistant.helpers import entity_registry as er

        from custom_components.adjustable_bed.const import LINAK_CONTROL_CHAR_UUID

        registry = er.async_get(hass)
        unique_id = f"{mock_config_entry.data[CONF_ADDRESS]}_under_bed_lights"
        old_light = registry.async_get_or_create(
            "light",
            DOMAIN,
            unique_id,
            config_entry=mock_config_entry,
            suggested_object_id="my_existing_bed_light",
        )
        for domain, key in (("switch", "under_bed_lights"), ("button", "toggle_light")):
            registry.async_get_or_create(
                domain,
                DOMAIN,
                f"{mock_config_entry.data[CONF_ADDRESS]}_{key}",
                config_entry=mock_config_entry,
            )
        with patch(
            "custom_components.adjustable_bed.light.AdjustableBedOnOffLight.async_get_last_state",
            return_value=State(old_light.entity_id, restored) if restored else None,
        ):
            await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

        assert registry.async_get_entity_id("light", DOMAIN, unique_id) == old_light.entity_id
        assert registry.async_get_entity_id("switch", DOMAIN, unique_id) is None
        assert (
            registry.async_get_entity_id(
                "button", DOMAIN, f"{mock_config_entry.data[CONF_ADDRESS]}_toggle_light"
            )
            is None
        )
        state = hass.states.get(old_light.entity_id)
        assert state.state == "off"
        assert not state.attributes.get("assumed_state", False)
        mock_bleak_client.write_gatt_char.assert_any_call(
            LINAK_CONTROL_CHAR_UUID, b"\x93\x00", response=True
        )
        coordinator = hass.data[DOMAIN][mock_config_entry.entry_id]
        coordinator.controller._session_ready = True
        mock_bleak_client.write_gatt_char.reset_mock()
        for service, expected_state in (
            ("turn_on", "on"),
            ("turn_on", "on"),
            ("turn_off", "off"),
            ("turn_off", "off"),
        ):
            await hass.services.async_call(
                "light",
                service,
                {"entity_id": old_light.entity_id},
                blocking=True,
            )
            assert hass.states.get(old_light.entity_id).state == expected_state
        assert mock_bleak_client.write_gatt_char.call_args_list == [
            call(LINAK_CONTROL_CHAR_UUID, packet, response=True)
            for packet in (b"\x92\x00", b"\x92\x00", b"\x93\x00", b"\x93\x00")
        ]
        await hass.services.async_call(
            "light",
            "turn_on",
            {"entity_id": old_light.entity_id},
            blocking=True,
        )
        mock_bleak_client.write_gatt_char.reset_mock()
        await coordinator.async_disconnect()
        await coordinator.async_connect()
        assert hass.states.get(old_light.entity_id).state == "on"
        assert all(
            item.args[1] != b"\x93\x00" for item in mock_bleak_client.write_gatt_char.call_args_list
        )

    @pytest.mark.parametrize(
        "initialization_error",
        [ConnectionError("bed unreachable"), RuntimeError("no controller"), None],
        ids=["connection-error", "controller-unavailable", "skipped"],
    )
    async def test_linak_failed_initial_off_keeps_unknown_until_successful_command(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        enable_custom_integrations,
        initialization_error: Exception | None,
    ):
        """Failed or preempted initialization must not report an unexecuted OFF."""
        from homeassistant.helpers import entity_registry as er

        with patch(
            "custom_components.adjustable_bed.coordinator.AdjustableBedCoordinator.async_execute_controller_command",
            side_effect=initialization_error,
        ):
            await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()
        entity_id = er.async_get(hass).async_get_entity_id(
            "light", DOMAIN, f"{mock_config_entry.data[CONF_ADDRESS]}_under_bed_lights"
        )
        assert entity_id is not None
        assert hass.states.get(entity_id).state == "unknown"
        await hass.services.async_call(
            "light",
            "turn_off",
            {"entity_id": entity_id},
            blocking=True,
        )
        assert hass.states.get(entity_id).state == "off"

    async def test_motosleep_panel_eight_restores_toggle_button(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        mock_async_ble_device_from_address,
        enable_custom_integrations,
    ):
        """PanelEight should remove its stale RGB light and restore the toggle button."""
        address = "AA:BB:CC:DD:EE:70"
        device_name = "HHC0120182CDEH"
        mock_async_ble_device_from_address.return_value.name = device_name
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="MotoSleep Panel Eight",
            data={
                CONF_ADDRESS: address,
                CONF_NAME: device_name,
                CONF_BED_TYPE: BED_TYPE_MOTOSLEEP,
                CONF_PROTOCOL_VARIANT: "auto",
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id=address,
            entry_id="motosleep_panel_eight_toggle_light_entry",
        )
        entry.add_to_hass(hass)

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        registry.async_get_or_create(
            "light",
            DOMAIN,
            f"{address}_under_bed_lights",
            config_entry=entry,
            suggested_object_id="motosleep_panel_eight_under_bed_lights",
        )

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        coordinator = hass.data[DOMAIN][entry.entry_id]
        assert coordinator.controller.profile.profile_id == "power_bob_eight"
        assert registry.async_get_entity_id("light", DOMAIN, f"{address}_under_bed_lights") is None
        assert registry.async_get_entity_id("button", DOMAIN, f"{address}_toggle_light") is not None

    async def test_richmat_qrrm_light_entity_created_and_toggle_button_removed(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """QRRM beds should expose a light entity instead of the legacy toggle button."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Casper QRRM Bed",
            data={
                CONF_ADDRESS: "57:4C:62:C3:39:05",
                CONF_NAME: "Casper QRRM Bed",
                CONF_BED_TYPE: BED_TYPE_RICHMAT,
                CONF_PROTOCOL_VARIANT: "wilinke",
                CONF_RICHMAT_REMOTE: "qrrm",
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="57:4C:62:C3:39:05",
            entry_id="richmat_qrrm_light_entity_entry",
        )
        entry.add_to_hass(hass)

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        registry.async_get_or_create(
            "switch",
            DOMAIN,
            "57:4C:62:C3:39:05_under_bed_lights",
            config_entry=entry,
            suggested_object_id="casper_qrrm_bed_under_bed_lights",
        )
        registry.async_get_or_create(
            "button",
            DOMAIN,
            "57:4C:62:C3:39:05_toggle_light",
            config_entry=entry,
            suggested_object_id="casper_qrrm_bed_toggle_light",
        )

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert (
            registry.async_get_entity_id("light", DOMAIN, "57:4C:62:C3:39:05_under_bed_lights")
            is not None
        )
        assert (
            registry.async_get_entity_id("switch", DOMAIN, "57:4C:62:C3:39:05_under_bed_lights")
            is None
        )
        assert (
            registry.async_get_entity_id("button", DOMAIN, "57:4C:62:C3:39:05_toggle_light") is None
        )
        assert (
            registry.async_get_entity_id("select", DOMAIN, "57:4C:62:C3:39:05_light_timer")
            is not None
        )

    async def test_richmat_bt6500_keeps_toggle_button_instead_of_rgb_light(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """BT6500 should expose the plain toggle button, not RGB light entities."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="BedTech BT6500",
            data={
                CONF_ADDRESS: "57:4C:62:B0:EF:3D",
                CONF_NAME: "BedTech BT6500",
                CONF_BED_TYPE: BED_TYPE_RICHMAT,
                CONF_PROTOCOL_VARIANT: "wilinke",
                CONF_RICHMAT_REMOTE: "auto",
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="57:4C:62:B0:EF:3D",
            entry_id="richmat_bt6500_toggle_light_entity_entry",
        )
        entry.add_to_hass(hass)

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        registry.async_get_or_create(
            "light",
            DOMAIN,
            "57:4C:62:B0:EF:3D_under_bed_lights",
            config_entry=entry,
            suggested_object_id="bedtech_bt6500_under_bed_lights",
        )

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        coordinator = hass.data[DOMAIN][entry.entry_id]
        assert coordinator.controller._remote_code == "bt6500"
        assert coordinator.controller.light_protocol_family is None

        assert (
            registry.async_get_entity_id("light", DOMAIN, "57:4C:62:B0:EF:3D_under_bed_lights")
            is None
        )
        assert (
            registry.async_get_entity_id("switch", DOMAIN, "57:4C:62:B0:EF:3D_under_bed_lights")
            is None
        )
        assert (
            registry.async_get_entity_id("button", DOMAIN, "57:4C:62:B0:EF:3D_toggle_light")
            is not None
        )
        assert (
            registry.async_get_entity_id("select", DOMAIN, "57:4C:62:B0:EF:3D_light_timer") is None
        )

    async def test_bedtech_setup_removes_stale_light_switch_and_timer(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """BedTech setup should drop the stale discrete-light switch and light timer (#410).

        Older releases created switch.under_bed_lights (BedTech used to report
        discrete light control) and, for entries reclassified from Richmat QRRM,
        left the Richmat light-timer select behind. Both are dead controls the
        card would still surface.
        """
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="BedTech QRRM",
            data={
                CONF_ADDRESS: "57:4C:54:30:76:51",
                CONF_NAME: "BedTech QRRM",
                CONF_BED_TYPE: BED_TYPE_BEDTECH,
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="57:4C:54:30:76:51",
            entry_id="bedtech_stale_light_entities_entry",
        )
        entry.add_to_hass(hass)

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        registry.async_get_or_create(
            "switch",
            DOMAIN,
            "57:4C:54:30:76:51_under_bed_lights",
            config_entry=entry,
            suggested_object_id="bedtech_qrrm_under_bed_lights",
        )
        registry.async_get_or_create(
            "select",
            DOMAIN,
            "57:4C:54:30:76:51_light_timer",
            config_entry=entry,
            suggested_object_id="bedtech_qrrm_light_timer",
        )

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert (
            registry.async_get_entity_id("switch", DOMAIN, "57:4C:54:30:76:51_under_bed_lights")
            is None
        )
        assert (
            registry.async_get_entity_id("select", DOMAIN, "57:4C:54:30:76:51_light_timer") is None
        )
        assert (
            registry.async_get_entity_id("button", DOMAIN, "57:4C:54:30:76:51_toggle_light")
            is not None
        )

    async def test_richmat_qrrm_light_turn_on_and_off(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ):
        """QRRM light entity should power on, set color, and power off explicitly."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Casper QRRM Bed",
            data={
                CONF_ADDRESS: "57:4C:62:C3:39:05",
                CONF_NAME: "Casper QRRM Bed",
                CONF_BED_TYPE: BED_TYPE_RICHMAT,
                CONF_PROTOCOL_VARIANT: "wilinke",
                CONF_RICHMAT_REMOTE: "qrrm",
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="57:4C:62:C3:39:05",
            entry_id="richmat_qrrm_light_service_entry",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        coordinator = hass.data[DOMAIN][entry.entry_id]
        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        entity_id = registry.async_get_entity_id(
            "light", DOMAIN, "57:4C:62:C3:39:05_under_bed_lights"
        )
        assert entity_id is not None

        mock_bleak_client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            "light",
            "turn_on",
            {
                "entity_id": entity_id,
                "rgb_color": [1, 221, 255],
            },
            blocking=True,
        )

        assert mock_bleak_client.write_gatt_char.call_args_list == [
            call(
                coordinator.controller.control_characteristic_uuid,
                coordinator.controller._build_light_power_command(is_on=True),
                response=True,
            ),
            call(
                coordinator.controller.control_characteristic_uuid,
                coordinator.controller._build_light_color_command((1, 221, 255)),
                response=True,
            ),
        ]
        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == STATE_ON
        assert state.attributes["rgb_color"] == (1, 221, 255)

        mock_bleak_client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            "light",
            "turn_on",
            {
                "entity_id": entity_id,
                "rgb_color": [255, 0, 0],
            },
            blocking=True,
        )

        assert mock_bleak_client.write_gatt_char.call_args_list == [
            call(
                coordinator.controller.control_characteristic_uuid,
                coordinator.controller._build_light_power_command(is_on=True),
                response=True,
            ),
            call(
                coordinator.controller.control_characteristic_uuid,
                coordinator.controller._build_light_color_command((255, 0, 0)),
                response=True,
            ),
        ]
        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == STATE_ON
        assert state.attributes["rgb_color"] == (255, 0, 0)

        mock_bleak_client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            "light",
            "turn_off",
            {"entity_id": entity_id},
            blocking=True,
        )

        assert mock_bleak_client.write_gatt_char.call_args_list == [
            call(
                coordinator.controller.control_characteristic_uuid,
                coordinator.controller._build_light_power_command(is_on=False),
                response=True,
            )
        ]

    async def test_richmat_qrrm_light_timer_select_supports_three_minutes(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ):
        """QRRM timer select should expose minute-granular RGB-strip timers."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Casper QRRM Bed",
            data={
                CONF_ADDRESS: "57:4C:62:C3:39:05",
                CONF_NAME: "Casper QRRM Bed",
                CONF_BED_TYPE: BED_TYPE_RICHMAT,
                CONF_PROTOCOL_VARIANT: "wilinke",
                CONF_RICHMAT_REMOTE: "qrrm",
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="57:4C:62:C3:39:05",
            entry_id="richmat_qrrm_light_timer_service_entry",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        coordinator = hass.data[DOMAIN][entry.entry_id]
        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        entity_id = registry.async_get_entity_id("select", DOMAIN, "57:4C:62:C3:39:05_light_timer")
        assert entity_id is not None

        mock_bleak_client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": entity_id, "option": "3 min"},
            blocking=True,
        )

        mock_bleak_client.write_gatt_char.assert_called_once_with(
            coordinator.controller.control_characteristic_uuid,
            coordinator.controller._build_light_timer_command(3),
            response=True,
        )

    async def test_richmat_legacy_rgb_light_entity_created_and_toggle_button_removed(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Legacy Richmat RGB beds should expose a light entity and timer select."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Forty Winks VIRM Bed",
            data={
                CONF_ADDRESS: "57:4C:62:C3:39:06",
                CONF_NAME: "Forty Winks VIRM Bed",
                CONF_BED_TYPE: BED_TYPE_RICHMAT,
                CONF_PROTOCOL_VARIANT: "wilinke",
                CONF_RICHMAT_REMOTE: "virm",
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="57:4C:62:C3:39:06",
            entry_id="richmat_virm_light_entity_entry",
        )
        entry.add_to_hass(hass)

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        registry.async_get_or_create(
            "button",
            DOMAIN,
            "57:4C:62:C3:39:06_toggle_light",
            config_entry=entry,
            suggested_object_id="forty_winks_virm_bed_toggle_light",
        )

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert (
            registry.async_get_entity_id("light", DOMAIN, "57:4C:62:C3:39:06_under_bed_lights")
            is not None
        )
        assert (
            registry.async_get_entity_id("switch", DOMAIN, "57:4C:62:C3:39:06_under_bed_lights")
            is None
        )
        assert (
            registry.async_get_entity_id("button", DOMAIN, "57:4C:62:C3:39:06_toggle_light") is None
        )
        assert (
            registry.async_get_entity_id("select", DOMAIN, "57:4C:62:C3:39:06_light_timer")
            is not None
        )

    async def test_richmat_legacy_rgb_light_turn_on_and_off(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ):
        """Legacy Richmat RGB lights should use explicit ON and toggle-based OFF."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Forty Winks VIRM Bed",
            data={
                CONF_ADDRESS: "57:4C:62:C3:39:06",
                CONF_NAME: "Forty Winks VIRM Bed",
                CONF_BED_TYPE: BED_TYPE_RICHMAT,
                CONF_PROTOCOL_VARIANT: "wilinke",
                CONF_RICHMAT_REMOTE: "virm",
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="57:4C:62:C3:39:06",
            entry_id="richmat_virm_light_service_entry",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        coordinator = hass.data[DOMAIN][entry.entry_id]
        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        entity_id = registry.async_get_entity_id(
            "light", DOMAIN, "57:4C:62:C3:39:06_under_bed_lights"
        )
        assert entity_id is not None

        mock_bleak_client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            "light",
            "turn_on",
            {
                "entity_id": entity_id,
                "rgb_color": [1, 221, 255],
            },
            blocking=True,
        )

        assert mock_bleak_client.write_gatt_char.call_args_list == [
            call(
                coordinator.controller.control_characteristic_uuid,
                coordinator.controller._build_legacy_light_power_on_command(),
                response=True,
            ),
            call(
                coordinator.controller.control_characteristic_uuid,
                coordinator.controller._build_light_color_command((1, 221, 255)),
                response=True,
            ),
        ]
        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == STATE_ON
        assert state.attributes["rgb_color"] == (1, 221, 255)

        mock_bleak_client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            "light",
            "turn_off",
            {"entity_id": entity_id},
            blocking=True,
        )

        mock_bleak_client.write_gatt_char.assert_called_once_with(
            coordinator.controller.control_characteristic_uuid,
            coordinator.controller._build_command(0x3C),
            response=True,
        )

    async def test_richmat_legacy_rgb_light_timer_select_supports_three_minutes(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ):
        """Legacy Richmat RGB timers should expose minute labels and send seconds."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Forty Winks VIRM Bed",
            data={
                CONF_ADDRESS: "57:4C:62:C3:39:06",
                CONF_NAME: "Forty Winks VIRM Bed",
                CONF_BED_TYPE: BED_TYPE_RICHMAT,
                CONF_PROTOCOL_VARIANT: "wilinke",
                CONF_RICHMAT_REMOTE: "virm",
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="57:4C:62:C3:39:06",
            entry_id="richmat_virm_light_timer_service_entry",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        coordinator = hass.data[DOMAIN][entry.entry_id]
        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        entity_id = registry.async_get_entity_id("select", DOMAIN, "57:4C:62:C3:39:06_light_timer")
        assert entity_id is not None

        mock_bleak_client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": entity_id, "option": "3 min"},
            blocking=True,
        )

        mock_bleak_client.write_gatt_char.assert_called_once_with(
            coordinator.controller.control_characteristic_uuid,
            coordinator.controller._build_light_timer_command(180),
            response=True,
        )

    async def test_leggett_gen2_light_entity_created_and_stale_entities_removed(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Leggett Gen2 should expose a light entity and remove stale switch/button."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Leggett Gen2 Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:10",
                CONF_NAME: "Leggett Gen2 Bed",
                CONF_BED_TYPE: BED_TYPE_LEGGETT_GEN2,
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:10",
            entry_id="leggett_gen2_light_entity_entry",
        )
        entry.add_to_hass(hass)

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        # Pre-create stale switch and button entities that should be removed
        registry.async_get_or_create(
            "switch",
            DOMAIN,
            "AA:BB:CC:DD:EE:10_under_bed_lights",
            config_entry=entry,
            suggested_object_id="leggett_gen2_bed_under_bed_lights",
        )
        registry.async_get_or_create(
            "button",
            DOMAIN,
            "AA:BB:CC:DD:EE:10_toggle_light",
            config_entry=entry,
            suggested_object_id="leggett_gen2_bed_toggle_light",
        )

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        # Light entity should exist
        assert (
            registry.async_get_entity_id("light", DOMAIN, "AA:BB:CC:DD:EE:10_under_bed_lights")
            is not None
        )
        # Stale switch entity should be removed
        assert (
            registry.async_get_entity_id("switch", DOMAIN, "AA:BB:CC:DD:EE:10_under_bed_lights")
            is None
        )
        # Toggle button should not exist (hidden by supports_light_color_control)
        assert (
            registry.async_get_entity_id("button", DOMAIN, "AA:BB:CC:DD:EE:10_toggle_light") is None
        )

    async def test_leggett_gen2_light_turn_on_with_rgb_color(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ):
        """Leggett Gen2 light turn_on with rgb_color sends RGBSET only (no separate on)."""
        del mock_coordinator_connected, enable_custom_integrations
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Leggett Gen2 Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:11",
                CONF_NAME: "Leggett Gen2 Bed",
                CONF_BED_TYPE: BED_TYPE_LEGGETT_GEN2,
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:11",
            entry_id="leggett_gen2_light_turn_on_entry",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        entity_id = registry.async_get_entity_id(
            "light", DOMAIN, "AA:BB:CC:DD:EE:11_under_bed_lights"
        )
        assert entity_id is not None

        mock_bleak_client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            "light",
            "turn_on",
            {
                "entity_id": entity_id,
                "rgb_color": [255, 0, 128],
            },
            blocking=True,
        )

        # Gen2 has no explicit-on command, so turn_on just sets the colour
        # (RGBSET turns an RGB light on); no separate white-on is sent.
        assert mock_bleak_client.write_gatt_char.call_args_list == [
            call(
                LEGGETT_GEN2_WRITE_CHAR_UUID,
                b"RGBSET 0:FF0080FF",
                response=True,
            ),
        ]
        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == STATE_ON
        assert state.attributes["rgb_color"] == (255, 0, 128)

    @pytest.mark.parametrize("repeat_on", [False, True])
    async def test_leggett_gen2_light_turn_off(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
        repeat_on: bool,
    ):
        """An ON report during UBL TOGGLE wins over the entity's assumed OFF."""
        del mock_coordinator_connected, enable_custom_integrations
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Leggett Gen2 Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:12",
                CONF_NAME: "Leggett Gen2 Bed",
                CONF_BED_TYPE: BED_TYPE_LEGGETT_GEN2,
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:12",
            entry_id="leggett_gen2_light_turn_off_entry",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        entity_id = registry.async_get_entity_id(
            "light", DOMAIN, "AA:BB:CC:DD:EE:12_under_bed_lights"
        )
        assert entity_id is not None

        # Turn on first so we can turn off
        await hass.services.async_call(
            "light",
            "turn_on",
            {"entity_id": entity_id},
            blocking=True,
        )

        assert hass.states.get(entity_id).state == STATE_ON
        if repeat_on:
            notify = next(
                args[1] for args, _ in mock_bleak_client.start_notify.await_args_list
                if args[0] == LEGGETT_GEN2_READ_CHAR_UUID
            )
            on = bytearray.fromhex("00000000000001ffffffff")
            notify(None, on)

            async def repeat_during_write(*_args, **_kwargs):
                notify(None, on)

            mock_bleak_client.write_gatt_char.side_effect = repeat_during_write

        mock_bleak_client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            "light",
            "turn_off",
            {"entity_id": entity_id},
            blocking=True,
        )

        # Should send lights_off which is the confirmed toggle (UBL TOGGLE)
        assert mock_bleak_client.write_gatt_char.call_args_list == [
            call(
                LEGGETT_GEN2_WRITE_CHAR_UUID,
                LeggettGen2Commands.LIGHT_TOGGLE,
                response=True,
            )
        ]
        assert hass.states.get(entity_id).state == (STATE_ON if repeat_on else STATE_OFF)

    async def test_leggett_gen2_light_turn_off_reconnects_after_idle_disconnect(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Turn-off should still execute when the coordinator has already idle-disconnected."""
        del mock_coordinator_connected, enable_custom_integrations
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Leggett Gen2 Reconnect Light",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:13",
                CONF_NAME: "Leggett Gen2 Reconnect Light",
                CONF_BED_TYPE: BED_TYPE_LEGGETT_GEN2,
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:13",
            entry_id="leggett_gen2_light_idle_disconnect_entry",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        entity_id = registry.async_get_entity_id(
            "light", DOMAIN, "AA:BB:CC:DD:EE:13_under_bed_lights"
        )
        assert entity_id is not None

        await hass.services.async_call(
            "light",
            "turn_on",
            {"entity_id": entity_id},
            blocking=True,
        )

        coordinator = hass.data[DOMAIN][entry.entry_id]
        fake_controller = MagicMock()
        fake_controller.supports_discrete_light_control = True
        fake_controller.supports_light_toggle_control = False
        fake_controller.lights_off = AsyncMock()

        async def _fake_execute(
            command_fn: Callable[[object], Awaitable[None]],
            **_kwargs: object,
        ) -> None:
            await command_fn(fake_controller)

        coordinator._controller = None
        coordinator.async_execute_controller_command = AsyncMock(side_effect=_fake_execute)

        await hass.services.async_call(
            "light",
            "turn_off",
            {"entity_id": entity_id},
            blocking=True,
        )

        coordinator.async_execute_controller_command.assert_awaited_once()
        fake_controller.lights_off.assert_awaited_once()
        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == STATE_OFF

    async def test_discrete_light_turn_on_off(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ):
        """Test turning the on/off light on and off."""
        hass.config_entries.async_update_entry(
            mock_config_entry,
            data={**mock_config_entry.data, CONF_BED_TYPE: BED_TYPE_OKIN_CST},
        )
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        light_entities = [
            state.entity_id
            for state in hass.states.async_all()
            if state.entity_id.startswith("light.")
        ]
        entity_id = light_entities[0]

        # Turn on
        await hass.services.async_call(
            "light",
            "turn_on",
            {"entity_id": entity_id},
            blocking=True,
        )

        assert mock_bleak_client.write_gatt_char.call_count >= 1
        mock_bleak_client.write_gatt_char.reset_mock()

        # Turn off
        await hass.services.async_call(
            "light",
            "turn_off",
            {"entity_id": entity_id},
            blocking=True,
        )

        assert mock_bleak_client.write_gatt_char.call_count >= 1


class TestSensorEntities:
    """Test sensor entities."""

    async def test_sensor_entities_skipped_when_disabled(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Test sensor entities are not created when angle sensing is disabled."""
        # Default config has disable_angle_sensing=True
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        sensor_states = [
            state
            for state in hass.states.async_all()
            if state.entity_id.startswith("sensor.") and "angle" in state.entity_id
        ]

        assert len(sensor_states) == 0

    async def test_linak_uses_position_numbers_without_duplicate_sensors(
        self,
        hass: HomeAssistant,
        mock_config_entry_data: dict,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ):
        """Linak position numbers replace duplicate angle and model sensors."""
        from pytest_homeassistant.common import MockConfigEntry

        # Create entry with angle sensing enabled
        _configure_linak_advanced(mock_bleak_client)
        mock_config_entry_data["disable_angle_sensing"] = False
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Test Bed",
            data=mock_config_entry_data,
            unique_id="AA:BB:CC:DD:EE:FF",
            entry_id="sensor_entry_id",
        )
        entry.add_to_hass(hass)

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        for key in (
            "back_angle",
            "legs_angle",
            "head_angle",
            "feet_angle",
            "linak_model_variant",
        ):
            registry.async_get_or_create(
                "sensor",
                DOMAIN,
                f"AA:BB:CC:DD:EE:FF_{key}",
                config_entry=entry,
            )

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        sensor_states = [
            state
            for state in hass.states.async_all()
            if state.entity_id.startswith("sensor.") and "angle" in state.entity_id
        ]

        position_states = [
            state
            for state in hass.states.async_all()
            if state.entity_id.startswith("number.") and "position" in state.entity_id
        ]

        assert sensor_states == []
        assert len(position_states) == 2
        for key in (
            "back_angle",
            "legs_angle",
            "head_angle",
            "feet_angle",
            "linak_model_variant",
        ):
            assert (
                registry.async_get_entity_id("sensor", DOMAIN, f"AA:BB:CC:DD:EE:FF_{key}") is None
            )

    async def test_linak_removes_position_numbers_missing_from_capability_mask(
        self,
        hass: HomeAssistant,
        mock_config_entry_data: dict,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ) -> None:
        """A changed Advanced mask must not leave unsupported sliders orphaned."""
        _configure_linak_advanced(mock_bleak_client, actuator_mask=0x80)
        mock_config_entry_data[CONF_DISABLE_ANGLE_SENSING] = False
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Test Bed",
            data=mock_config_entry_data,
            unique_id="AA:BB:CC:DD:EE:FF",
            entry_id="linak_mask_entry_id",
        )
        entry.add_to_hass(hass)

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        for key in ("back_position", "legs_position", "head_position", "feet_position"):
            registry.async_get_or_create(
                "number",
                DOMAIN,
                f"AA:BB:CC:DD:EE:FF_{key}",
                config_entry=entry,
            )
        for key in (
            "linak_back_reported_speed",
            "linak_legs_reported_speed",
            "linak_alarm_status",
        ):
            registry.async_get_or_create(
                "sensor",
                DOMAIN,
                f"AA:BB:CC:DD:EE:FF_{key}",
                config_entry=entry,
            )
        for key in ("back", "legs", "head", "feet", "bed_height"):
            registry.async_get_or_create(
                "cover",
                DOMAIN,
                f"AA:BB:CC:DD:EE:FF_{key}",
                config_entry=entry,
            )

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert (
            registry.async_get_entity_id("number", DOMAIN, "AA:BB:CC:DD:EE:FF_back_position")
            is not None
        )
        for key in ("legs_position", "head_position", "feet_position"):
            assert (
                registry.async_get_entity_id("number", DOMAIN, f"AA:BB:CC:DD:EE:FF_{key}") is None
            )
        assert (
            registry.async_get_entity_id(
                "sensor", DOMAIN, "AA:BB:CC:DD:EE:FF_linak_back_reported_speed"
            )
            is not None
        )
        for key in ("linak_legs_reported_speed", "linak_alarm_status"):
            assert (
                registry.async_get_entity_id("sensor", DOMAIN, f"AA:BB:CC:DD:EE:FF_{key}") is None
            )
        assert registry.async_get_entity_id("cover", DOMAIN, "AA:BB:CC:DD:EE:FF_back") is not None
        for key in ("legs", "head", "feet", "bed_height"):
            assert registry.async_get_entity_id("cover", DOMAIN, f"AA:BB:CC:DD:EE:FF_{key}") is None

    async def test_linak_keeps_upgraded_entities_until_capabilities_resolve(
        self,
        hass: HomeAssistant,
        mock_config_entry_data: dict,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ) -> None:
        """A 3.x entry must not lose sliders or memories while the mask is pending (#714)."""
        _configure_linak_advanced(mock_bleak_client)
        original_read = mock_bleak_client.read_gatt_char.side_effect

        async def read_gatt_char(target: object) -> bytes:
            if str(target).lower() == LINAK_POSITION_MASK_UUID:
                raise BleakError("error=5 description=Insufficient authentication")
            return await original_read(target)

        mock_bleak_client.read_gatt_char.side_effect = read_gatt_char
        mock_config_entry_data[CONF_DISABLE_ANGLE_SENSING] = False
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Test Bed",
            data=mock_config_entry_data,
            unique_id="AA:BB:CC:DD:EE:FF",
            entry_id="linak_upgrade_entry_id",
        )
        entry.add_to_hass(hass)

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        kept = [
            ("number", "back_position"),
            ("number", "legs_position"),
            ("button", "preset_memory_1"),
            ("button", "program_memory_1"),
        ]
        for platform, key in kept:
            registry.async_get_or_create(
                platform, DOMAIN, f"AA:BB:CC:DD:EE:FF_{key}", config_entry=entry
            )

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        for platform, key in kept:
            assert (
                registry.async_get_entity_id(platform, DOMAIN, f"AA:BB:CC:DD:EE:FF_{key}")
                is not None
            )

    async def test_linak_performance_removes_inapplicable_diagnostics(
        self,
        hass: HomeAssistant,
        mock_config_entry_data: dict,
        mock_coordinator_connected,
        enable_custom_integrations,
    ) -> None:
        """A profile change must remove diagnostics that Performance cannot parse."""
        mock_config_entry_data[CONF_PROTOCOL_VARIANT] = LINAK_VARIANT_PERFORMANCE
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Performance Bed",
            data=mock_config_entry_data,
            unique_id="AA:BB:CC:DD:EE:FF",
            entry_id="linak_performance_cleanup_entry_id",
        )
        entry.add_to_hass(hass)

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        for key in (
            "back_angle",
            "linak_protocol_error",
            "linak_back_reported_speed",
            "linak_alarm_status",
        ):
            registry.async_get_or_create(
                "sensor",
                DOMAIN,
                f"AA:BB:CC:DD:EE:FF_{key}",
                config_entry=entry,
            )
        registry.async_get_or_create(
            "binary_sensor",
            DOMAIN,
            "AA:BB:CC:DD:EE:FF_linak_position_feedback_fault",
            config_entry=entry,
        )

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        for key in (
            "back_angle",
            "linak_protocol_error",
            "linak_back_reported_speed",
            "linak_alarm_status",
        ):
            assert (
                registry.async_get_entity_id("sensor", DOMAIN, f"AA:BB:CC:DD:EE:FF_{key}") is None
            )
        assert (
            registry.async_get_entity_id(
                "binary_sensor",
                DOMAIN,
                "AA:BB:CC:DD:EE:FF_linak_position_feedback_fault",
            )
            is None
        )

    async def test_non_feedback_bed_creates_no_angle_sensors_when_enabled(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Protocols without angle feedback must not expose dead angle entities."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Richmat Bed Without Feedback",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:28",
                CONF_NAME: "Richmat Bed Without Feedback",
                CONF_BED_TYPE: BED_TYPE_RICHMAT,
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: False,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:28",
            entry_id="richmat_no_angle_sensor_entry",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        for axis in ("back", "legs"):
            assert (
                registry.async_get_entity_id("sensor", DOMAIN, f"AA:BB:CC:DD:EE:28_{axis}_angle")
                is None
            )

    async def test_okin_cst_creates_no_angle_sensors(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """CST notifications have no decoded degree-angle fields."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="OKIN CST Sensor Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:29",
                CONF_NAME: "OKIN CST Sensor Bed",
                CONF_BED_TYPE: BED_TYPE_OKIN_CST,
                CONF_MOTOR_COUNT: 3,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: False,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:29",
            entry_id="okin_cst_sensor_entry",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        for axis in ("back", "legs", "head", "feet"):
            assert (
                registry.async_get_entity_id("sensor", DOMAIN, f"AA:BB:CC:DD:EE:29_{axis}_angle")
                is None
            )

    async def test_sleep_number_mcr_creates_no_angle_sensors_even_when_enabled(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """MCR/BAM beds report no angles, so no degree angle sensors should be created.

        Regression test for #322: even with angle sensing explicitly enabled (as stored
        on existing installs), MCR must not get the back/legs/head/feet angle sensors
        that would otherwise sit at "unknown" forever.
        """
        del mock_coordinator_connected, enable_custom_integrations
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Sleep Number MCR Angle Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:60",
                CONF_NAME: "Sleep Number MCR Angle Bed",
                CONF_BED_TYPE: BED_TYPE_SLEEP_NUMBER_MCR,
                CONF_MOTOR_COUNT: 4,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: False,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:60",
            entry_id="sleep_number_mcr_angle_entry",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        for axis in ("back", "legs", "head", "feet"):
            assert (
                registry.async_get_entity_id("sensor", DOMAIN, f"AA:BB:CC:DD:EE:60_{axis}_angle")
                is None
            )
        # Foundation positions are native percentages, with independent sides.
        for side in ("left", "right"):
            for axis in ("back", "legs"):
                entity_id = registry.async_get_entity_id(
                    "number", DOMAIN, f"AA:BB:CC:DD:EE:60_{axis}_position_{side}"
                )
                assert entity_id is not None
                state = hass.states.get(entity_id)
                assert state is not None
                assert state.attributes["unit_of_measurement"] == "%"
                assert state.attributes["max"] == 100

    async def test_sleep_number_mcr_removes_pre_existing_stale_angle_entities(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Stale MCR angle entities from older versions must be removed on setup.

        Regression test for #322 (Codex review): existing installs created the
        *_back_angle/*_legs_angle entities before angle sensing was disabled for
        MCR; setting up the entry should clean them out of the registry, not leave
        them as dead "unknown" entities.
        """
        del mock_coordinator_connected, enable_custom_integrations
        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Sleep Number MCR Stale Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:61",
                CONF_NAME: "Sleep Number MCR Stale Bed",
                CONF_BED_TYPE: BED_TYPE_SLEEP_NUMBER_MCR,
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: False,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:61",
            entry_id="sleep_number_mcr_stale_angle_entry",
        )
        entry.add_to_hass(hass)

        # Simulate entities a previous version registered for this MCR bed:
        # both the degree angle sensors and the position number sliders (MCR used
        # to be in BEDS_WITH_POSITION_FEEDBACK).
        for axis in ("back", "legs"):
            registry.async_get_or_create(
                "sensor",
                DOMAIN,
                f"AA:BB:CC:DD:EE:61_{axis}_angle",
                config_entry=entry,
            )
            registry.async_get_or_create(
                "number",
                DOMAIN,
                f"AA:BB:CC:DD:EE:61_{axis}_position",
                config_entry=entry,
            )
        assert (
            registry.async_get_entity_id("sensor", DOMAIN, "AA:BB:CC:DD:EE:61_back_angle")
            is not None
        )
        assert (
            registry.async_get_entity_id("number", DOMAIN, "AA:BB:CC:DD:EE:61_back_position")
            is not None
        )

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        for axis in ("back", "legs"):
            assert (
                registry.async_get_entity_id("sensor", DOMAIN, f"AA:BB:CC:DD:EE:61_{axis}_angle")
                is None
            )
            assert (
                registry.async_get_entity_id("number", DOMAIN, f"AA:BB:CC:DD:EE:61_{axis}_position")
                is None
            )

    async def test_okin_rf_eco_bt_removes_pre_existing_cst_position_entities(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """A CST entry corrected to RF ECO BT must remove stale position entities."""
        del mock_coordinator_connected, enable_custom_integrations
        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="RF ECO BT Stair",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:62",
                CONF_NAME: "RF ECO BT Stair",
                CONF_BED_TYPE: BED_TYPE_OKIN_RF_ECO_BT,
                CONF_MOTOR_COUNT: 1,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: False,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:62",
            entry_id="okin_rf_eco_bt_stale_position_entry",
        )
        entry.add_to_hass(hass)

        # Simulate the back/legs entities registered while this entry used CST.
        for axis in ("back", "legs"):
            registry.async_get_or_create(
                "sensor",
                DOMAIN,
                f"AA:BB:CC:DD:EE:62_{axis}_angle",
                config_entry=entry,
            )
            registry.async_get_or_create(
                "number",
                DOMAIN,
                f"AA:BB:CC:DD:EE:62_{axis}_position",
                config_entry=entry,
            )

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        for axis in ("back", "legs"):
            assert (
                registry.async_get_entity_id("sensor", DOMAIN, f"AA:BB:CC:DD:EE:62_{axis}_angle")
                is None
            )
            assert (
                registry.async_get_entity_id("number", DOMAIN, f"AA:BB:CC:DD:EE:62_{axis}_position")
                is None
            )


class TestEntityAvailability:
    """Test entity availability."""

    async def test_entities_available_when_connected(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ):
        """Test entities are available when coordinator is connected."""
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        # All entities should be available (not STATE_UNAVAILABLE)
        cover_entities = [
            state for state in hass.states.async_all() if state.entity_id.startswith("cover.")
        ]

        for state in cover_entities:
            current_state = hass.states.get(state.entity_id)
            assert current_state.state != STATE_UNAVAILABLE
