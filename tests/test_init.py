"""Tests for Adjustable Bed integration setup and unload."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, MagicMock, PropertyMock, call, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS, CONF_NAME, EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

# Import enable_custom_integrations fixture
from custom_components.adjustable_bed import (
    SERVICE_GENERATE_SUPPORT_BUNDLE,
    SERVICE_GOTO_PRESET,
    SERVICE_SAVE_PRESET,
    SERVICE_SET_POSITION,
    SERVICE_SET_POSITIONS,
    SERVICE_STOP_ALL,
    SERVICE_TIMED_MOVE,
    async_migrate_entry,
)
from custom_components.adjustable_bed.bed_traits import reads_positions
from custom_components.adjustable_bed.beds.linak.services import SERVICE_LINAK_MOVE_SIMULTANEOUS
from custom_components.adjustable_bed.bluetooth_freshness import (
    AdvertisementEvidence,
    FreshnessStatus,
)
from custom_components.adjustable_bed.const import (
    BED_TYPE_BEDTECH,
    BED_TYPE_DIAGNOSTIC,
    BED_TYPE_KAIDI,
    BED_TYPE_KEESON,
    BED_TYPE_LEGGETT_GEN2,
    BED_TYPE_LEGGETT_OKIN,
    BED_TYPE_LINAK,
    BED_TYPE_MALOUF_LEGACY_OKIN,
    BED_TYPE_OCTO,
    BED_TYPE_OKIN_CST,
    BED_TYPE_OKIN_RF_ECO_BT,
    BED_TYPE_REVERIE,
    BED_TYPE_RICHMAT,
    BED_TYPE_SLEEPYS_BOX25,
    BED_TYPE_VIBRADORM,
    BEDTECH_MANUFACTURER_ID,
    BEDTECH_SERVICE_UUID,
    CONF_BACK_MAX_ANGLE,
    CONF_BED_TYPE,
    CONF_BLE_BOND_ESTABLISHED,
    CONF_CONNECTION_MODE,
    CONF_DISABLE_ANGLE_SENSING,
    CONF_HAS_MASSAGE,
    CONF_KAIDI_PRODUCT_ID,
    CONF_MALOUF_LAYOUT,
    CONF_MOTOR_COUNT,
    CONF_MOTOR_PULSE_COUNT,
    CONF_MOTOR_PULSE_DELAY_MS,
    CONF_OCTO_MOTOR_COUNT_OVERRIDE,
    CONF_PAIR_CHILDREN,
    CONF_PAIR_ID,
    CONF_PAIR_MODE,
    CONF_PREFERRED_ADAPTER,
    CONF_PROFILE_ID,
    CONF_PROFILE_MIGRATION,
    CONF_PROFILE_REVIEW_PENDING,
    CONF_PROTOCOL_VARIANT,
    CONF_RICHMAT_REMOTE,
    CONNECTION_MODE_IDLE,
    DOMAIN,
    KAIDI_VARIANT_SEAT_1,
    KEESON_KSBT_CHAR_UUID,
    KEESON_VARIANT_KSBT,
    LINAK_CONFIG_CHAR_UUID,
    LINAK_CONTROL_CHAR_UUID,
    LINAK_DEVICE_NAME_UUID,
    LINAK_POSITION_MASK_UUID,
    LINAK_POSITION_SERVICE_UUID,
    LINAK_TIMER_CHAR_UUID,
    LINAK_TIMER_SERVICE_UUID,
    LINAK_VARIANT_AA_CONTROL_MY_BED,
    MALOUF_LAYOUT_HILO,
    OCTO_VARIANT_STANDARD,
    PAIR_MODE_SEPARATE_ADDRESS,
    PAIR_MODE_SINGLE_ADDRESS,
)
from custom_components.adjustable_bed.pairing import is_paired
from custom_components.adjustable_bed.services import SERVICE_RENAME, SERVICE_SET_ALARM
from tests.error_helpers import raises_key


def _configure_linak_advanced(
    client: MagicMock,
    *,
    actuator_mask: int = 0xC0,
    with_timer: bool = False,
) -> None:
    """Expose the services and mask of a modern Advanced Linak controller."""
    position_service = SimpleNamespace(
        uuid=LINAK_POSITION_SERVICE_UUID,
        characteristics=[],
    )
    services = {LINAK_POSITION_SERVICE_UUID: position_service}
    if with_timer:
        services[LINAK_TIMER_SERVICE_UUID] = SimpleNamespace(
            uuid=LINAK_TIMER_SERVICE_UUID,
            characteristics=[],
        )
    client.services.__iter__ = lambda self: iter(services.values())
    client.services.__len__ = lambda self: len(services)
    client.services.get_service = MagicMock(
        side_effect=lambda uuid: services.get(str(uuid).lower())
    )
    original_read = client.read_gatt_char.side_effect

    async def read_gatt_char(target: object) -> bytes:
        if str(target).lower() == LINAK_POSITION_MASK_UUID:
            return bytes((actuator_mask,))
        if callable(original_read):
            read = cast(Callable[[object], Awaitable[bytes]], original_read)
            return await read(target)
        return b""

    client.read_gatt_char.side_effect = read_gatt_char


@pytest.fixture
def aa_linak_pair(hass):
    from custom_components.adjustable_bed.beds.linak.controller import LinakController
    from custom_components.adjustable_bed.beds.linak.protocol import (
        LinakCapabilitySnapshot,
        LinakModelVariant,
        LinakProfile,
    )
    from custom_components.adjustable_bed.const import (
        PAIR_CONNECTION_MODE_CONCURRENT,
        SIDE_LEFT,
        SIDE_RIGHT,
    )
    from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
    from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator

    def receiver(side: str, suffix: str, mask: int) -> AdjustableBedCoordinator:
        snapshot = LinakCapabilitySnapshot(
            profile=LinakProfile.AA_CONTROL_MY_BED, model_variant=LinakModelVariant.ADVANCED,
            actuator_mask=mask, discovery_complete=True,
        )
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_ADDRESS: f"AA:BB:CC:DD:EE:{suffix}",
                CONF_NAME: f"Bed {side}", CONF_BED_TYPE: BED_TYPE_LINAK,
                CONF_PROTOCOL_VARIANT: LINAK_VARIANT_AA_CONTROL_MY_BED,
                "capabilities": {"linak": snapshot.as_dict()},
            },
        )
        entry.add_to_hass(hass)
        child = AdjustableBedCoordinator(hass, entry)
        client = MagicMock(is_connected=True, write_gatt_char=AsyncMock())
        controller = LinakController(child, profile=snapshot.profile, capability_snapshot=snapshot.as_dict())
        child._client = client
        child._controller = controller
        child._link_ready = True
        controller._mask_client = client
        controller._session_ready = True
        return child

    left, right = receiver(SIDE_LEFT, "01", 0xE0), receiver(SIDE_RIGHT, "02", 0xC0)
    return PairedBedCoordinator(
        hass, MockConfigEntry(domain=DOMAIN, data={CONF_PAIR_ID: "aa_pair"}),
        {SIDE_LEFT: left, SIDE_RIGHT: right}, connection_mode=PAIR_CONNECTION_MODE_CONCURRENT,
    ), left, right


class TestIntegrationSetup:
    """Test integration setup."""

    async def test_setup_entry_success(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Test successful setup of config entry."""
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        assert mock_config_entry.state == ConfigEntryState.LOADED
        assert DOMAIN in hass.data
        assert mock_config_entry.entry_id in hass.data[DOMAIN]

    async def test_setup_waits_for_home_assistant_to_start(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        mock_establish_connection: AsyncMock,
        enable_custom_integrations,
    ):
        """Startup never waits on a bed's first connection (#1666)."""
        hass.set_state(CoreState.not_running)
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        assert mock_config_entry.state == ConfigEntryState.SETUP_RETRY
        assert mock_config_entry.reason == "Test Bed connects once Home Assistant has finished starting."
        mock_establish_connection.assert_not_awaited()
        assert hass.services.has_service(DOMAIN, SERVICE_STOP_ALL)

        hass.set_state(CoreState.running)
        hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
        # Home Assistant runs the retried setup as a background task.
        await hass.async_block_till_done(wait_background_tasks=True)

        assert mock_config_entry.state == ConfigEntryState.LOADED
        mock_establish_connection.assert_awaited()

    async def test_setup_entry_registers_services(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Test setup registers services."""
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        assert hass.services.has_service(DOMAIN, SERVICE_GOTO_PRESET)
        assert hass.services.has_service(DOMAIN, SERVICE_SAVE_PRESET)
        assert hass.services.has_service(DOMAIN, SERVICE_STOP_ALL)
        assert hass.services.has_service(DOMAIN, SERVICE_GENERATE_SUPPORT_BUNDLE)
        assert hass.services.has_service(DOMAIN, SERVICE_SET_POSITIONS)
        assert hass.services.has_service(DOMAIN, SERVICE_LINAK_MOVE_SIMULTANEOUS)
        assert hass.services.has_service(DOMAIN, SERVICE_RENAME)
        assert hass.services.has_service(DOMAIN, SERVICE_SET_ALARM)

    async def test_setup_entry_connection_timeout(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_async_ble_device_from_address,
        mock_bluetooth_api,
        enable_custom_integrations,
    ):
        """Test setup fails on connection timeout."""
        with patch(
            "custom_components.adjustable_bed.coordinator_connection.establish_connection",
            new_callable=AsyncMock,
            side_effect=TimeoutError("Connection timed out"),
        ):
            await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

        assert mock_config_entry.state == ConfigEntryState.SETUP_RETRY
        assert hass.services.has_service(DOMAIN, SERVICE_GOTO_PRESET)
        assert hass.services.has_service(DOMAIN, SERVICE_GENERATE_SUPPORT_BUNDLE)

    async def test_setup_entry_timeout_disconnects_cleanly(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_async_ble_device_from_address,
        mock_bluetooth_api,
        enable_custom_integrations,
    ):
        """A setup timeout must tear down the half-open connection."""

        async def _hangs(*args, **kwargs):
            await asyncio.Event().wait()

        with (
            patch("custom_components.adjustable_bed.SETUP_TIMEOUT", 0.1),
            patch(
                "custom_components.adjustable_bed.coordinator.AdjustableBedCoordinator.async_connect",
                new=_hangs,
            ),
            patch(
                "custom_components.adjustable_bed.coordinator.AdjustableBedCoordinator.async_disconnect",
                new_callable=AsyncMock,
            ) as mock_disconnect,
        ):
            await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

        assert mock_config_entry.state == ConfigEntryState.SETUP_RETRY
        mock_disconnect.assert_any_await(reason="setup timeout cleanup")

    async def test_setup_entry_timeout_bounds_disconnect_cleanup(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_async_ble_device_from_address,
        mock_bluetooth_api,
        enable_custom_integrations,
    ):
        """A stalled cleanup disconnect must not block the setup retry."""

        async def _hangs(*args, **kwargs):
            await asyncio.Event().wait()

        with (
            patch("custom_components.adjustable_bed.SETUP_TIMEOUT", 0.05),
            patch("custom_components.adjustable_bed.SETUP_CLEANUP_TIMEOUT", 0.05),
            patch(
                "custom_components.adjustable_bed.coordinator.AdjustableBedCoordinator.async_connect",
                new=_hangs,
            ),
            patch(
                "custom_components.adjustable_bed.coordinator.AdjustableBedCoordinator.async_disconnect",
                new_callable=AsyncMock,
                side_effect=_hangs,
            ) as mock_disconnect,
        ):
            async with asyncio.timeout(5):
                await hass.config_entries.async_setup(mock_config_entry.entry_id)
                await hass.async_block_till_done()

        assert mock_config_entry.state == ConfigEntryState.SETUP_RETRY
        mock_disconnect.assert_any_await(reason="setup timeout cleanup")

    @pytest.mark.parametrize(
        "attempts,expected",
        [
            (
                [{"connect_elapsed_seconds": 1.2, "error": "processor rejected the request"}],
                "but its startup failed: processor rejected the request.",
            ),
            (
                [{"connect_elapsed_seconds": 0.0, "error": "processor rejected the request"}],
                "but its startup failed: processor rejected the request.",
            ),
            (
                [{"connect_elapsed_seconds": None, "error": "connection timed out"}],
                "powered on and in range",
            ),
            ([{"result": "device_not_found"}], "powered on and in range"),
            # The default bed is a Linak: advertising, attempted, no link came up.
            (
                [{"result": "failed", "error_type": "BleakAbortedError"}],
                "pairs only during the first 3 minutes after power-on",
            ),
        ],
    )
    async def test_setup_retry_reason_distinguishes_startup_from_reachability(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_bluetooth_api,
        enable_custom_integrations,
        attempts,
        expected,
    ):
        """A link that came up must not be reported as out of range."""
        with (
            patch(
                "custom_components.adjustable_bed.coordinator.AdjustableBedCoordinator.async_connect",
                new_callable=AsyncMock,
                return_value=False,
            ),
            patch(
                "custom_components.adjustable_bed.coordinator.AdjustableBedCoordinator.connection_attempt_details",
                new_callable=PropertyMock,
                return_value=attempts,
            ),
            patch(
                "custom_components.adjustable_bed.coordinator_connection.async_check_advertisement",
                return_value=AdvertisementEvidence(FreshnessStatus.FRESH),
            ),
        ):
            await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

        assert mock_config_entry.state == ConfigEntryState.SETUP_RETRY
        assert expected in mock_config_entry.reason

    async def test_setup_entry_connection_failed(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_bluetooth_api,
        enable_custom_integrations,
    ):
        """Test setup fails when connection fails."""
        with patch(
            "custom_components.adjustable_bed.coordinator.bluetooth.async_ble_device_from_address",
            return_value=None,
        ):
            await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

        assert mock_config_entry.state == ConfigEntryState.SETUP_RETRY
        assert hass.services.has_service(DOMAIN, SERVICE_GOTO_PRESET)
        assert hass.services.has_service(DOMAIN, SERVICE_GENERATE_SUPPORT_BUNDLE)

    async def test_failed_setup_stops_its_coordinator(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_bluetooth_api,
        enable_custom_integrations,
    ):
        """A link that came up and dropped must not leave its recovery running.

        Otherwise the setup retry's new coordinator competes with the abandoned
        one for the bed's single connection.
        """
        coordinators = []

        async def _connect_then_drop(coordinator) -> bool:
            coordinators.append(coordinator)
            coordinator._reconnect_timer = hass.loop.call_later(
                5.0, coordinator._schedule_auto_reconnect
            )
            return False

        with patch(
            "custom_components.adjustable_bed.coordinator.AdjustableBedCoordinator.async_connect",
            new=_connect_then_drop,
        ):
            await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

        assert mock_config_entry.state == ConfigEntryState.SETUP_RETRY
        assert len(coordinators) == 1
        assert coordinators[0]._shutting_down is True
        assert coordinators[0]._reconnect_timer is None
        assert mock_config_entry.entry_id not in hass.data.get(DOMAIN, {})

    async def test_setup_entry_connection_failed_still_creates_device(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_bluetooth_api,
        enable_custom_integrations,
    ):
        """Setup-retry entries should still have a device registry target for diagnostics."""
        from homeassistant.helpers import device_registry as dr

        with patch(
            "custom_components.adjustable_bed.coordinator.bluetooth.async_ble_device_from_address",
            return_value=None,
        ):
            await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

        assert mock_config_entry.state == ConfigEntryState.SETUP_RETRY
        device_registry = dr.async_get(hass)
        devices = dr.async_entries_for_config_entry(device_registry, mock_config_entry.entry_id)
        assert len(devices) == 1
        assert devices[0].name == mock_config_entry.title

    async def test_setup_gen2_connect_failure_creates_pairing_repair(
        self,
        hass: HomeAssistant,
        mock_bluetooth_api,
        enable_custom_integrations,
    ):
        """An unbonded Gen2 timeout gets the guided pairing repair from #385."""
        from homeassistant.helpers import issue_registry as ir

        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Smart Bed 22D8",
            data={
                CONF_ADDRESS: "08:3A:F2:1E:4B:7E",
                CONF_NAME: "Smart Bed 22D8",
                CONF_BED_TYPE: BED_TYPE_LEGGETT_GEN2,
                CONF_MOTOR_COUNT: 4,
                CONF_HAS_MASSAGE: True,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="08:3A:F2:1E:4B:7E",
            entry_id="leggett_gen2_pairing_repair_entry",
        )
        entry.add_to_hass(hass)

        with patch(
            "custom_components.adjustable_bed.coordinator.bluetooth.async_ble_device_from_address",
            return_value=None,
        ):
            await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

        assert entry.state == ConfigEntryState.SETUP_RETRY
        issue_registry = ir.async_get(hass)
        issue = issue_registry.async_get_issue(DOMAIN, "pairing_required_08_3a_f2_1e_4b_7e")
        assert issue is not None
        assert issue.translation_key == "pairing_required"

    async def test_setup_gen2_connect_failure_with_bond_skips_pairing_repair(
        self,
        hass: HomeAssistant,
        mock_bluetooth_api,
        enable_custom_integrations,
    ):
        """A bonded Gen2 entry that cannot connect is a transient failure, not
        a pairing problem — no repair issue."""
        from homeassistant.helpers import issue_registry as ir

        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Smart Bed 22D8",
            data={
                CONF_ADDRESS: "08:3A:F2:1E:4B:7F",
                CONF_NAME: "Smart Bed 22D8",
                CONF_BED_TYPE: BED_TYPE_LEGGETT_GEN2,
                CONF_MOTOR_COUNT: 4,
                CONF_HAS_MASSAGE: True,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
                CONF_BLE_BOND_ESTABLISHED: True,
            },
            unique_id="08:3A:F2:1E:4B:7F",
            entry_id="leggett_gen2_bonded_no_repair_entry",
        )
        entry.add_to_hass(hass)

        with patch(
            "custom_components.adjustable_bed.coordinator.bluetooth.async_ble_device_from_address",
            return_value=None,
        ):
            await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

        assert entry.state == ConfigEntryState.SETUP_RETRY
        issue_registry = ir.async_get(hass)
        assert issue_registry.async_get_issue(DOMAIN, "pairing_required_08_3a_f2_1e_4b_7f") is None

    async def test_setup_gen2_failure_after_bond_skips_pairing_repair(
        self,
        hass: HomeAssistant,
        mock_bluetooth_api,
        enable_custom_integrations,
    ):
        """A bond established during this setup attempt must be observed dynamically."""
        from homeassistant.helpers import issue_registry as ir

        address = "08:3A:F2:1E:4B:80"
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Smart Bed 22D8",
            data={
                CONF_ADDRESS: address,
                CONF_NAME: "Smart Bed 22D8",
                CONF_BED_TYPE: BED_TYPE_LEGGETT_GEN2,
                CONF_MOTOR_COUNT: 4,
                CONF_HAS_MASSAGE: True,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id=address,
            entry_id="leggett_gen2_bonded_during_setup_entry",
        )
        entry.add_to_hass(hass)

        async def _connect_then_fail(_coordinator) -> bool:
            hass.config_entries.async_update_entry(
                entry,
                data={**entry.data, CONF_BLE_BOND_ESTABLISHED: True},
            )
            return False

        with (
            patch(
                "custom_components.adjustable_bed.AdjustableBedCoordinator.async_connect",
                autospec=True,
                side_effect=_connect_then_fail,
            ),
            patch(
                "custom_components.adjustable_bed.bluetooth.async_ble_device_from_address",
                return_value=None,
            ),
        ):
            await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

        assert entry.state == ConfigEntryState.SETUP_RETRY
        assert entry.data[CONF_BLE_BOND_ESTABLISHED] is True
        issue_registry = ir.async_get(hass)
        assert issue_registry.async_get_issue(DOMAIN, "pairing_required_08_3a_f2_1e_4b_80") is None

    async def test_setup_non_gated_pairing_bed_connect_failure_skips_repair(
        self,
        hass: HomeAssistant,
        mock_bluetooth_api,
        enable_custom_integrations,
    ):
        """Ordinary pairing-required beds (e.g. Okin CST) keep the existing
        behaviour: a plain connect failure before pairing creates no repair."""
        from homeassistant.helpers import issue_registry as ir

        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Okin CST Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:20",
                CONF_NAME: "Okin CST Bed",
                CONF_BED_TYPE: BED_TYPE_OKIN_CST,
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:20",
            entry_id="okin_cst_no_repair_entry",
        )
        entry.add_to_hass(hass)

        with patch(
            "custom_components.adjustable_bed.coordinator.bluetooth.async_ble_device_from_address",
            return_value=None,
        ):
            await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

        assert entry.state == ConfigEntryState.SETUP_RETRY
        issue_registry = ir.async_get(hass)
        assert issue_registry.async_get_issue(DOMAIN, "pairing_required_aa_bb_cc_dd_ee_20") is None

    async def test_setup_entry_loads_diagnostic_device_without_connection(
        self,
        hass: HomeAssistant,
        mock_bluetooth_api,
        enable_custom_integrations,
    ):
        """Diagnostic entries should still load so they can be targeted by actions."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Diagnostic Device",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:10",
                CONF_NAME: "Diagnostic Device",
                CONF_BED_TYPE: BED_TYPE_DIAGNOSTIC,
                CONF_MOTOR_COUNT: 0,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:10",
            entry_id="diagnostic_entry_id",
        )
        entry.add_to_hass(hass)

        with patch(
            "custom_components.adjustable_bed.coordinator.bluetooth.async_ble_device_from_address",
            return_value=None,
        ):
            await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

        assert entry.state == ConfigEntryState.LOADED
        coordinator = hass.data[DOMAIN][entry.entry_id]
        assert coordinator.controller is not None
        assert coordinator.controller.__class__.__name__ == "DiagnosticBedController"

        from homeassistant.helpers import device_registry as dr

        device_registry = dr.async_get(hass)
        devices = dr.async_entries_for_config_entry(device_registry, entry.entry_id)
        assert len(devices) == 1

        # Options saved while it is still offline reload it like any other entry.
        with (
            patch(
                "custom_components.adjustable_bed.coordinator.bluetooth.async_ble_device_from_address",
                return_value=None,
            ),
            patch.object(
                hass.config_entries, "async_reload", AsyncMock(return_value=True)
            ) as reload,
        ):
            hass.config_entries.async_update_entry(entry, options={"motor_pulse_count": 5})
            await hass.async_block_till_done()

        reload.assert_awaited_once_with(entry.entry_id)

    async def test_setup_entry_reclassifies_bedtech_qrrm_richmat_entry(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        mock_async_ble_device_from_address: MagicMock,
        enable_custom_integrations,
    ):
        """A BedTech manufacturer advert should correct a persisted Richmat QRRM entry."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="QRRM157738",
            data={
                CONF_ADDRESS: "57:4C:54:30:76:51",
                CONF_NAME: "QRRM157738",
                CONF_BED_TYPE: BED_TYPE_RICHMAT,
                CONF_RICHMAT_REMOTE: "qrrm",
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: True,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="57:4C:54:30:76:51",
            entry_id="bedtech_qrrm_as_richmat",
        )
        entry.add_to_hass(hass)

        service_info = MagicMock()
        service_info.name = "QRRM157738"
        service_info.address = "57:4C:54:30:76:51"
        service_info.service_uuids = [BEDTECH_SERVICE_UUID]
        service_info.manufacturer_data = {BEDTECH_MANUFACTURER_ID: bytes.fromhex("54307651")}

        mock_async_ble_device_from_address.return_value.name = "QRRM157738"

        with (
            patch(
                "custom_components.adjustable_bed.bluetooth.async_last_service_info",
                return_value=service_info,
            ),
            patch(
                "custom_components.adjustable_bed.coordinator.bluetooth.async_last_service_info",
                return_value=service_info,
            ),
        ):
            await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

        assert entry.state == ConfigEntryState.LOADED
        assert entry.data[CONF_BED_TYPE] == BED_TYPE_BEDTECH
        assert CONF_RICHMAT_REMOTE not in entry.data
        coordinator = hass.data[DOMAIN][entry.entry_id]
        assert coordinator._bed_type == BED_TYPE_BEDTECH
        assert coordinator.controller.__class__.__name__ == "BedTechController"

    async def test_setup_entry_keeps_casper_qrrm_as_richmat_without_bedtech_manufacturer(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        mock_async_ble_device_from_address: MagicMock,
        enable_custom_integrations,
    ):
        """A QRRM entry without the BedTech field should retain Casper RGB behavior."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Casper Adjustable Base Max",
            data={
                CONF_ADDRESS: "57:4C:62:C3:39:05",
                CONF_NAME: "Casper Adjustable Base Max",
                CONF_BED_TYPE: BED_TYPE_RICHMAT,
                CONF_RICHMAT_REMOTE: "qrrm",
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: True,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="57:4C:62:C3:39:05",
            entry_id="casper_qrrm",
        )
        entry.add_to_hass(hass)

        service_info = MagicMock()
        service_info.name = "QRRM105550"
        service_info.address = "57:4C:62:C3:39:05"
        service_info.service_uuids = [BEDTECH_SERVICE_UUID]
        service_info.manufacturer_data = {}
        mock_async_ble_device_from_address.return_value.name = "QRRM105550"

        with (
            patch(
                "custom_components.adjustable_bed.bluetooth.async_last_service_info",
                return_value=service_info,
            ),
            patch(
                "custom_components.adjustable_bed.coordinator.bluetooth.async_last_service_info",
                return_value=service_info,
            ),
        ):
            await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

        assert entry.data[CONF_BED_TYPE] == BED_TYPE_RICHMAT
        coordinator = hass.data[DOMAIN][entry.entry_id]
        assert coordinator.controller.__class__.__name__ == "RichmatController"

    async def test_setup_entry_keeps_bedtech_qrrm_when_advertisement_data_is_missing(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        mock_async_ble_device_from_address: MagicMock,
        enable_custom_integrations,
    ):
        """A missing manufacturer field is inconclusive and must not downgrade BedTech."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Legacy BedTech QRRM",
            data={
                CONF_ADDRESS: "57:4C:54:30:77:FA",
                CONF_NAME: "Legacy Bed",
                CONF_BED_TYPE: BED_TYPE_BEDTECH,
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: True,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="57:4C:54:30:77:FA",
            entry_id="legacy_bedtech_qrrm",
        )
        entry.add_to_hass(hass)

        service_info = MagicMock()
        service_info.name = "QRRM138330"
        service_info.address = "57:4C:54:30:77:FA"
        service_info.service_uuids = [BEDTECH_SERVICE_UUID]
        service_info.manufacturer_data = {}

        mock_async_ble_device_from_address.return_value.name = "QRRM138330"

        with (
            patch(
                "custom_components.adjustable_bed.bluetooth.async_last_service_info",
                return_value=service_info,
            ),
            patch(
                "custom_components.adjustable_bed.coordinator.bluetooth.async_last_service_info",
                return_value=service_info,
            ),
        ):
            await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

        assert entry.state == ConfigEntryState.LOADED
        assert entry.data[CONF_BED_TYPE] == BED_TYPE_BEDTECH
        assert CONF_RICHMAT_REMOTE not in entry.data
        coordinator = hass.data[DOMAIN][entry.entry_id]
        assert coordinator._bed_type == BED_TYPE_BEDTECH
        assert coordinator.controller.__class__.__name__ == "BedTechController"

    async def test_setup_entry_keeps_bedtech_qrrm_entry_with_bedtech_manufacturer(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        mock_async_ble_device_from_address: MagicMock,
        enable_custom_integrations,
    ):
        """A BedTech entry whose advert carries the manufacturer field stays BedTech."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="QRRM157738",
            data={
                CONF_ADDRESS: "57:4C:54:30:76:51",
                CONF_NAME: "QRRM157738",
                CONF_BED_TYPE: BED_TYPE_BEDTECH,
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: True,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="57:4C:54:30:76:51",
            entry_id="bedtech_qrrm_confirmed",
        )
        entry.add_to_hass(hass)

        service_info = MagicMock()
        service_info.name = "QRRM157738"
        service_info.address = "57:4C:54:30:76:51"
        service_info.service_uuids = [BEDTECH_SERVICE_UUID]
        service_info.manufacturer_data = {BEDTECH_MANUFACTURER_ID: bytes.fromhex("54307651")}

        mock_async_ble_device_from_address.return_value.name = "QRRM157738"

        with (
            patch(
                "custom_components.adjustable_bed.bluetooth.async_last_service_info",
                return_value=service_info,
            ),
            patch(
                "custom_components.adjustable_bed.coordinator.bluetooth.async_last_service_info",
                return_value=service_info,
            ),
        ):
            await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

        assert entry.state == ConfigEntryState.LOADED
        assert entry.data[CONF_BED_TYPE] == BED_TYPE_BEDTECH
        coordinator = hass.data[DOMAIN][entry.entry_id]
        assert coordinator.controller.__class__.__name__ == "BedTechController"

    async def test_paired_entry_without_sides_fails_permanently(
        self,
        hass: HomeAssistant,
        enable_custom_integrations,
    ):
        """A pair with no saved sides cannot recover, so setup does not retry."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Empty pair",
            data={
                CONF_PAIR_ID: "pair_empty",
                CONF_PAIR_MODE: PAIR_MODE_SEPARATE_ADDRESS,
                CONF_PAIR_CHILDREN: [],
            },
            version=5,
            minor_version=1,
        )
        entry.add_to_hass(hass)

        assert not await hass.config_entries.async_setup(entry.entry_id)

        assert entry.state is ConfigEntryState.SETUP_ERROR
        assert entry.error_reason_translation_key == "paired_entry_has_no_sides"

    async def test_single_address_pair_without_side_selector_fails_permanently(
        self,
        hass: HomeAssistant,
        mock_config_entry_data: dict,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """A protocol without a side selector cannot expose sides on any retry."""
        from custom_components.adjustable_bed.beds.linak.controller import LinakController

        entry = MockConfigEntry(
            domain=DOMAIN,
            title="One-address pair",
            data={
                **mock_config_entry_data,
                CONF_PAIR_ID: "pair_one_address",
                CONF_PAIR_MODE: PAIR_MODE_SINGLE_ADDRESS,
            },
            version=5,
            minor_version=1,
        )
        entry.add_to_hass(hass)

        with patch.object(
            LinakController,
            "supports_single_address_pairing",
            new_callable=PropertyMock,
            return_value=False,
        ):
            assert not await hass.config_entries.async_setup(entry.entry_id)

        assert entry.state is ConfigEntryState.SETUP_ERROR
        assert entry.error_reason_translation_key == "single_address_pair_unsupported"
        assert entry.entry_id not in hass.data[DOMAIN]


class TestIntegrationUnload:
    """Test integration unload."""

    async def test_unload_entry_success(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ):
        """Test successful unload of config entry."""
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        result = await hass.config_entries.async_unload(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        assert result is True
        assert mock_config_entry.state == ConfigEntryState.NOT_LOADED
        mock_bleak_client.disconnect.assert_called()

    async def test_failed_platform_unload_keeps_the_bed(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ):
        """A platform that fails to unload leaves the coordinator in charge of the bed."""
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
        mock_bleak_client.disconnect.reset_mock()

        with patch.object(hass.config_entries, "async_unload_platforms", return_value=False):
            assert not await hass.config_entries.async_unload(mock_config_entry.entry_id)

        assert mock_config_entry.state is ConfigEntryState.FAILED_UNLOAD
        assert mock_config_entry.entry_id in hass.data[DOMAIN]
        mock_bleak_client.disconnect.assert_not_called()

    async def test_unload_last_entry_keeps_services_available(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Test unloading last entry keeps services available for diagnostics."""
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        # Verify services exist
        assert hass.services.has_service(DOMAIN, SERVICE_GOTO_PRESET)

        await hass.config_entries.async_unload(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        # Services remain available so diagnostics can still be run without a loaded bed
        assert hass.services.has_service(DOMAIN, SERVICE_GOTO_PRESET)
        assert hass.services.has_service(DOMAIN, SERVICE_SAVE_PRESET)
        assert hass.services.has_service(DOMAIN, SERVICE_STOP_ALL)
        assert hass.services.has_service(DOMAIN, SERVICE_GENERATE_SUPPORT_BUNDLE)

    async def test_unload_keeps_services_with_remaining_entries(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_config_entry_data: dict,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Test services are kept when other entries remain."""
        from pytest_homeassistant.common import MockConfigEntry

        # Set up first entry
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        # Verify services exist
        assert hass.services.has_service(DOMAIN, SERVICE_GOTO_PRESET)

        # Create and set up a second entry
        second_entry = MockConfigEntry(
            domain=DOMAIN,
            title="Second Bed",
            data={**mock_config_entry_data, "address": "11:22:33:44:55:66"},
            unique_id="11:22:33:44:55:66",
            entry_id="second_entry_id",
        )
        second_entry.add_to_hass(hass)
        await hass.config_entries.async_setup(second_entry.entry_id)
        await hass.async_block_till_done()

        # Unload first entry
        await hass.config_entries.async_unload(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        # Services should still exist because second entry is still loaded
        assert hass.services.has_service(DOMAIN, SERVICE_GOTO_PRESET)

        # Clean up second entry
        await hass.config_entries.async_unload(second_entry.entry_id)
        await hass.async_block_till_done()

        # Services remain available after the final entry unload
        assert hass.services.has_service(DOMAIN, SERVICE_GOTO_PRESET)
        assert hass.services.has_service(DOMAIN, SERVICE_GENERATE_SUPPORT_BUNDLE)


class TestMigration:
    """Test config entry migrations."""

    async def test_migrate_v1_vibradorm_enables_angle_sensing(
        self,
        hass: HomeAssistant,
        mock_config_entry_data: dict,
    ):
        """V1 legacy Vibradorm entries should enable angle sensing when setting is missing."""
        legacy_data = {**mock_config_entry_data, CONF_BED_TYPE: BED_TYPE_VIBRADORM}
        legacy_data.pop(CONF_DISABLE_ANGLE_SENSING, None)

        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Vibradorm Migration Test",
            data=legacy_data,
            unique_id="AA:BB:CC:DD:EE:01",
            entry_id="migration_vibradorm_v1",
            version=1,
        )
        entry.add_to_hass(hass)

        await async_migrate_entry(hass, entry)

        assert entry.version == 5
        assert reads_positions(entry.data)

    async def test_migrate_v1_non_vibradorm_keeps_existing_setting(
        self,
        hass: HomeAssistant,
        mock_config_entry_data: dict,
    ):
        """V1 non-Vibradorm entries should keep disable_angle_sensing unchanged."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Linak Migration Test",
            data={
                **mock_config_entry_data,
                CONF_BED_TYPE: BED_TYPE_LINAK,
                CONF_DISABLE_ANGLE_SENSING: True,
            },
            unique_id="AA:BB:CC:DD:EE:02",
            entry_id="migration_linak_v1",
            version=1,
        )
        entry.add_to_hass(hass)

        await async_migrate_entry(hass, entry)

        assert entry.version == 5
        assert entry.data[CONF_DISABLE_ANGLE_SENSING] is True

    async def test_migrate_v2_vibradorm_enables_angle_sensing(
        self,
        hass: HomeAssistant,
        mock_config_entry_data: dict,
    ):
        """V2 legacy Vibradorm entries should enable angle sensing when setting is missing."""
        legacy_data = {**mock_config_entry_data, CONF_BED_TYPE: BED_TYPE_VIBRADORM}
        legacy_data.pop(CONF_DISABLE_ANGLE_SENSING, None)

        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Vibradorm Migration V2 Test",
            data=legacy_data,
            unique_id="AA:BB:CC:DD:EE:03",
            entry_id="migration_vibradorm_v2",
            version=2,
        )
        entry.add_to_hass(hass)

        await async_migrate_entry(hass, entry)

        assert entry.version == 5
        assert reads_positions(entry.data)

    async def test_migrate_v1_vibradorm_keeps_existing_enabled_angle_setting(
        self,
        hass: HomeAssistant,
        mock_config_entry_data: dict,
    ):
        """V1 Vibradorm entries should keep explicit disable_angle_sensing=False unchanged."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Vibradorm Migration Explicit False Test",
            data={
                **mock_config_entry_data,
                CONF_BED_TYPE: BED_TYPE_VIBRADORM,
                CONF_DISABLE_ANGLE_SENSING: False,
            },
            unique_id="AA:BB:CC:DD:EE:05",
            entry_id="migration_vibradorm_v1_explicit_false",
            version=1,
        )
        entry.add_to_hass(hass)

        await async_migrate_entry(hass, entry)

        assert entry.version == 5
        assert reads_positions(entry.data)

    async def test_migrate_v2_non_vibradorm_keeps_existing_setting(
        self,
        hass: HomeAssistant,
        mock_config_entry_data: dict,
    ):
        """V2 non-Vibradorm entries keep disable_angle_sensing unchanged."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Linak Migration V2 Test",
            data={
                **mock_config_entry_data,
                CONF_BED_TYPE: BED_TYPE_LINAK,
                CONF_DISABLE_ANGLE_SENSING: True,
            },
            unique_id="AA:BB:CC:DD:EE:04",
            entry_id="migration_linak_v2",
            version=2,
        )
        entry.add_to_hass(hass)

        await async_migrate_entry(hass, entry)

        assert entry.version == 5
        assert entry.data[CONF_DISABLE_ANGLE_SENSING] is True

    @pytest.mark.parametrize(
        "bed_type",
        [
            BED_TYPE_LINAK,
            BED_TYPE_VIBRADORM,
            BED_TYPE_RICHMAT,
            BED_TYPE_KAIDI,
            BED_TYPE_OKIN_CST,
            BED_TYPE_REVERIE,
            BED_TYPE_SLEEPYS_BOX25,
        ],
    )
    async def test_migrate_v3_to_v4_is_byte_identical(
        self,
        hass: HomeAssistant,
        mock_config_entry_data: dict,
        bed_type: str,
    ):
        """v3 -> v4 must be a strict no-op for every (non-paired) bed type.

        This migration runs for EVERY entry on upgrade, so a defect here would
        brick every user's bed — assert the data is byte-identical afterward.
        """
        data = {**mock_config_entry_data, CONF_BED_TYPE: bed_type}
        before = dict(data)

        entry = MockConfigEntry(
            domain=DOMAIN,
            title=f"{bed_type} v3->v4",
            data=data,
            unique_id=f"migration_v3v4_{bed_type}",
            entry_id=f"migration_v3v4_{bed_type}",
            version=3,
        )
        entry.add_to_hass(hass)

        await async_migrate_entry(hass, entry)

        assert entry.version == 5
        # Byte-identical apart from the later minor-version review mark, which
        # only routes that gained app profiles receive, and the schema 5 profile
        # id and migration record.
        migrated = dict(entry.data)
        migrated.pop(CONF_PROFILE_REVIEW_PENDING, None)
        assert migrated.pop(CONF_PROFILE_ID) == bed_type
        assert migrated.pop(CONF_PROFILE_MIGRATION)["from_version"] == 3
        # The connection 4.x ran the entry with, which it had not saved.
        assert migrated.pop(CONF_CONNECTION_MODE) == CONNECTION_MODE_IDLE
        # Schema 5.6 drops an angle-sensing value equal to the bed type's default.
        if CONF_DISABLE_ANGLE_SENSING not in migrated:
            before.pop(CONF_DISABLE_ANGLE_SENSING)
        assert migrated == before
        assert is_paired(entry.data) is False

    async def test_migrate_rejects_future_version(
        self,
        hass: HomeAssistant,
        mock_config_entry_data: dict,
    ):
        """An entry from a newer (v6) schema is refused before migration runs."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Future version",
            data={**mock_config_entry_data},
            unique_id="AA:BB:CC:DD:E5:01",
            entry_id="migration_future_v6",
            version=6,
        )
        entry.add_to_hass(hass)

        with patch("custom_components.adjustable_bed.async_migrate_entry") as migrate:
            assert not await hass.config_entries.async_setup(entry.entry_id)

        migrate.assert_not_called()
        assert entry.state is ConfigEntryState.MIGRATION_ERROR
        assert (entry.version, dict(entry.data)) == (6, mock_config_entry_data)


class TestServices:
    """Test integration services."""

    async def test_generate_support_bundle_service(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        enable_custom_integrations,
        tmp_path: Path,
    ):
        """Test generate_support_bundle service delegates to the bundle generator."""
        del enable_custom_integrations
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import device_registry as dr

        device_registry = dr.async_get(hass)
        devices = dr.async_entries_for_config_entry(device_registry, mock_config_entry.entry_id)
        assert len(devices) == 1
        device_id = devices[0].id

        with (
            patch(
                "custom_components.adjustable_bed.support_bundle.generate_support_bundle",
                new=AsyncMock(return_value={"notifications": [], "errors": []}),
            ) as mock_generate_support_bundle,
            patch(
                "custom_components.adjustable_bed.support_bundle.save_support_bundle",
                return_value=tmp_path / "support_bundle.json",
            ) as mock_save_support_bundle,
        ):
            await hass.services.async_call(
                DOMAIN,
                SERVICE_GENERATE_SUPPORT_BUNDLE,
                {"device_id": [device_id]},
                blocking=True,
            )

        mock_generate_support_bundle.assert_awaited_once()
        kwargs = mock_generate_support_bundle.await_args.kwargs
        assert kwargs["device_id"] == device_id
        assert kwargs["entry"] == mock_config_entry
        assert kwargs["coordinator"] == hass.data[DOMAIN][mock_config_entry.entry_id]
        mock_save_support_bundle.assert_called_once()

    async def test_generate_support_bundle_service_rejects_invalid_target_address(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Test generate_support_bundle validates raw MAC addresses."""
        from homeassistant.exceptions import ServiceValidationError

        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        with raises_key("invalid_mac_address", ServiceValidationError):
            await hass.services.async_call(
                DOMAIN,
                SERVICE_GENERATE_SUPPORT_BUNDLE,
                {"target_address": "not-a-mac"},
                blocking=True,
            )

    async def test_generate_support_bundle_service_accepts_setup_retry_device(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_bluetooth_api,
        enable_custom_integrations,
        tmp_path: Path,
    ):
        """Support bundles should still target devices whose entry is in SETUP_RETRY."""
        del mock_bluetooth_api, enable_custom_integrations
        from homeassistant.helpers import device_registry as dr

        with patch(
            "custom_components.adjustable_bed.coordinator.bluetooth.async_ble_device_from_address",
            return_value=None,
        ):
            await hass.config_entries.async_setup(mock_config_entry.entry_id)
            await hass.async_block_till_done()

        assert mock_config_entry.state == ConfigEntryState.SETUP_RETRY

        device_registry = dr.async_get(hass)
        devices = dr.async_entries_for_config_entry(device_registry, mock_config_entry.entry_id)
        assert len(devices) == 1
        device_id = devices[0].id

        with (
            patch(
                "custom_components.adjustable_bed.support_bundle.generate_support_bundle",
                new=AsyncMock(return_value={"notifications": [], "errors": []}),
            ) as mock_generate_support_bundle,
            patch(
                "custom_components.adjustable_bed.support_bundle.save_support_bundle",
                return_value=tmp_path / "support_bundle_retry.json",
            ) as mock_save_support_bundle,
        ):
            await hass.services.async_call(
                DOMAIN,
                SERVICE_GENERATE_SUPPORT_BUNDLE,
                {"device_id": [device_id]},
                blocking=True,
            )

        mock_generate_support_bundle.assert_awaited_once()
        kwargs = mock_generate_support_bundle.await_args.kwargs
        assert kwargs["address"] == mock_config_entry.data[CONF_ADDRESS]
        assert kwargs["device_id"] == device_id
        assert kwargs["entry"] == mock_config_entry
        assert kwargs["coordinator"] is None
        mock_save_support_bundle.assert_called_once()

    async def test_generate_support_bundle_service_rejects_multiple_device_targets(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Support bundle generation should fail fast instead of silently ignoring extra devices."""
        del mock_coordinator_connected, enable_custom_integrations
        import pytest
        from homeassistant.exceptions import ServiceValidationError

        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import device_registry as dr

        device_registry = dr.async_get(hass)
        devices = dr.async_entries_for_config_entry(device_registry, mock_config_entry.entry_id)
        assert len(devices) == 1
        device_id = devices[0].id

        with pytest.raises(
            ServiceValidationError, match="only supports one configured device"
        ) as err:
            await hass.services.async_call(
                DOMAIN,
                SERVICE_GENERATE_SUPPORT_BUNDLE,
                {"device_id": [device_id, "other-device-id"]},
                blocking=True,
            )

        assert err.value.translation_domain == DOMAIN
        assert err.value.translation_key == "multiple_device_targets_not_supported"

    async def test_goto_preset_service(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ):
        """Test goto_preset service calls controller."""
        hass.config_entries.async_update_entry(
            mock_config_entry,
            data={**mock_config_entry.data, CONF_BED_TYPE: BED_TYPE_OKIN_CST},
        )
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        # Get the device ID from the device registry
        from homeassistant.helpers import device_registry as dr

        device_registry = dr.async_get(hass)

        # Find the device created by the integration
        devices = dr.async_entries_for_config_entry(device_registry, mock_config_entry.entry_id)
        assert len(devices) == 1
        device_id = devices[0].id

        # Call the service
        await hass.services.async_call(
            DOMAIN,
            SERVICE_GOTO_PRESET,
            {"device_id": [device_id], "preset": 1},
            blocking=True,
        )

        # Verify write_gatt_char was called (preset command)
        assert mock_bleak_client.write_gatt_char.call_count >= 1

    async def test_goto_preset_service_reconnects_before_capability_check(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Test goto_preset reconnects when controller is temporarily unavailable."""
        hass.config_entries.async_update_entry(
            mock_config_entry,
            data={**mock_config_entry.data, CONF_BED_TYPE: BED_TYPE_OKIN_CST},
        )
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import device_registry as dr

        device_registry = dr.async_get(hass)
        devices = dr.async_entries_for_config_entry(device_registry, mock_config_entry.entry_id)
        assert len(devices) == 1
        device_id = devices[0].id

        coordinator = hass.data[DOMAIN][mock_config_entry.entry_id]
        original_controller = coordinator.controller
        assert original_controller is not None
        coordinator._controller = None
        coordinator._offline_controller = None

        async def _restore_controller(reset_timer: bool = True) -> bool:
            coordinator._controller = original_controller
            return True

        with (
            patch.object(
                coordinator,
                "async_ensure_connected",
                new=AsyncMock(side_effect=_restore_controller),
            ) as mock_ensure_connected,
            patch.object(
                coordinator,
                "async_execute_controller_command",
                new=AsyncMock(),
            ) as mock_execute,
        ):
            await hass.services.async_call(
                DOMAIN,
                SERVICE_GOTO_PRESET,
                {"device_id": [device_id], "preset": 1},
                blocking=True,
            )

        mock_ensure_connected.assert_awaited_once_with(reset_timer=False)
        mock_execute.assert_awaited_once()

    async def test_goto_preset_service_rejects_invalid_slot_number(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Test goto_preset raises error when preset exceeds memory_slot_count."""
        from homeassistant.exceptions import ServiceValidationError

        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import device_registry as dr

        device_registry = dr.async_get(hass)
        devices = dr.async_entries_for_config_entry(device_registry, mock_config_entry.entry_id)
        assert len(devices) == 1
        device_id = devices[0].id

        coordinator = hass.data[DOMAIN][mock_config_entry.entry_id]
        controller = coordinator.controller

        # Patch the controller to support presets but only 3 slots
        with (
            patch.object(
                type(controller),
                "supports_memory_presets",
                new_callable=lambda: property(lambda self: True),
            ),
            patch.object(
                type(controller), "memory_slot_count", new_callable=lambda: property(lambda self: 3)
            ),
            raises_key("invalid_preset_number", ServiceValidationError),
        ):
            await hass.services.async_call(
                DOMAIN,
                SERVICE_GOTO_PRESET,
                {"device_id": [device_id], "preset": 4},
                blocking=True,
            )

    async def test_stop_all_service(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ):
        """Test stop_all service calls controller."""
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import device_registry as dr

        device_registry = dr.async_get(hass)
        devices = dr.async_entries_for_config_entry(device_registry, mock_config_entry.entry_id)
        device_id = devices[0].id

        await hass.services.async_call(
            DOMAIN,
            SERVICE_STOP_ALL,
            {"device_id": [device_id]},
            blocking=True,
        )

        # Verify command was sent
        mock_bleak_client.write_gatt_char.assert_called()

    async def test_stop_all_stops_a_loaded_bed_when_another_is_not_loaded(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """A bed in setup retry is reported only after every other bed got its STOP."""
        from homeassistant.exceptions import ServiceValidationError

        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
        device_registry = dr.async_get(hass)
        loaded_id = dr.async_entries_for_config_entry(
            device_registry, mock_config_entry.entry_id
        )[0].id
        retrying = MockConfigEntry(
            domain=DOMAIN, data=dict(mock_config_entry.data), unique_id="AA:BB:CC:DD:EE:01"
        )
        retrying.add_to_hass(hass)
        retrying_id = device_registry.async_get_or_create(
            config_entry_id=retrying.entry_id, identifiers={(DOMAIN, "AA:BB:CC:DD:EE:01")}
        ).id
        coordinator = hass.data[DOMAIN][mock_config_entry.entry_id]

        with (
            patch.object(coordinator, "async_stop_command", new=AsyncMock()) as stop,
            pytest.raises(ServiceValidationError),
        ):
            await hass.services.async_call(
                DOMAIN,
                SERVICE_STOP_ALL,
                {"device_id": [retrying_id, loaded_id]},
                blocking=True,
            )

        stop.assert_awaited_once_with()

    async def test_scoped_stop_releases_a_valid_bed_when_another_device_is_stale(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        from homeassistant.exceptions import ServiceValidationError

        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
        device_id = dr.async_entries_for_config_entry(
            dr.async_get(hass), mock_config_entry.entry_id
        )[0].id
        coordinator = hass.data[DOMAIN][mock_config_entry.entry_id]

        with (
            patch.object(coordinator, "async_release_hold", new=AsyncMock()) as release,
            pytest.raises(ServiceValidationError, match="stale-device-id"),
        ):
            await hass.services.async_call(
                DOMAIN,
                SERVICE_STOP_ALL,
                {
                    "device_id": ["stale-device-id", device_id],
                    "hold_owner": "card",
                    "hold_generation": 1,
                },
                blocking=True,
            )

        release.assert_awaited_once_with("card", 1, cancelled=False)

    async def test_stop_all_rejects_an_empty_device_list(
        self, hass: HomeAssistant, mock_config_entry, enable_custom_integrations
    ):
        """A template that renders no beds is an error, never a silent success."""
        import voluptuous as vol

        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        with pytest.raises(vol.Invalid):
            await hass.services.async_call(
                DOMAIN, SERVICE_STOP_ALL, {"device_id": []}, blocking=True
            )

    async def test_stop_all_with_a_side_stops_a_single_bed_whole(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """A side a single bed lacks stops the whole bed, then reports the side."""
        from homeassistant.exceptions import ServiceValidationError

        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
        device_id = dr.async_entries_for_config_entry(
            dr.async_get(hass), mock_config_entry.entry_id
        )[0].id
        coordinator = hass.data[DOMAIN][mock_config_entry.entry_id]

        with (
            patch.object(coordinator, "async_stop_command", new=AsyncMock()) as stop,
            raises_key("side_not_supported", ServiceValidationError),
        ):
            await hass.services.async_call(
                DOMAIN,
                SERVICE_STOP_ALL,
                {"device_id": [device_id], "side": "left"},
                blocking=True,
            )

        stop.assert_awaited_once_with()

    async def test_linak_simultaneous_move_service_uses_combined_opcode_and_release(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ):
        """The service reaches the app's combined table and always releases."""
        _configure_linak_advanced(mock_bleak_client)
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        device_registry = dr.async_get(hass)
        device_id = dr.async_entries_for_config_entry(device_registry, mock_config_entry.entry_id)[
            0
        ].id
        mock_bleak_client.write_gatt_char.reset_mock()
        coordinator = hass.data[DOMAIN][mock_config_entry.entry_id]
        execute = AsyncMock(wraps=coordinator.async_execute_controller_command)

        with (
            patch(
                "custom_components.adjustable_bed.beds.base.asyncio.sleep",
                new=AsyncMock(),
            ),
            patch.object(
                coordinator,
                "async_execute_controller_command",
                new=execute,
            ),
        ):
            await hass.services.async_call(
                DOMAIN,
                SERVICE_LINAK_MOVE_SIMULTANEOUS,
                {
                    "device_id": [device_id],
                    "first_motor": "back",
                    "first_direction": "down",
                    "second_motor": "legs",
                    "second_direction": "up",
                    "duration_ms": 100,
                },
                blocking=True,
            )

        assert execute.await_args.kwargs["resources"] == ("motor:back", "motor:legs")
        assert execute.await_args.kwargs["resource"] is None
        assert mock_bleak_client.write_gatt_char.await_args_list == [
            call(LINAK_CONTROL_CHAR_UUID, bytes.fromhex("36 00"), response=True),
            call(LINAK_CONTROL_CHAR_UUID, bytes.fromhex("36 00"), response=True),
            call(LINAK_CONTROL_CHAR_UUID, bytes.fromhex("FF 00"), response=True),
        ]

    @pytest.mark.parametrize(
        ("aa_control", "replace_link"), [(False, False), (True, False), (True, True)]
    )
    async def test_linak_rename_service_writes_utf8_name_then_disconnects(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
        aa_control: bool,
        replace_link: bool,
    ):
        """Rename writes raw UTF-8 bytes and releases the BLE connection."""
        if aa_control:
            hass.config_entries.async_update_entry(
                mock_config_entry,
                data={
                    **mock_config_entry.data,
                    CONF_PROTOCOL_VARIANT: LINAK_VARIANT_AA_CONTROL_MY_BED,
                },
            )
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        device_registry = dr.async_get(hass)
        device_id = dr.async_entries_for_config_entry(device_registry, mock_config_entry.entry_id)[
            0
        ].id
        mock_bleak_client.write_gatt_char.reset_mock()
        mock_bleak_client.read_gatt_char.reset_mock()
        mock_bleak_client.disconnect.reset_mock()

        name = "Å" * 15 + "😀" if aa_control else "Seng Å"
        if aa_control:
            from homeassistant.exceptions import ServiceValidationError

            with pytest.raises(ServiceValidationError, match="17 UTF-16 code units"):
                await hass.services.async_call(
                    DOMAIN,
                    SERVICE_RENAME,
                    {"device_id": [device_id], "name": name + "x"},
                    blocking=True,
                )
            mock_bleak_client.write_gatt_char.assert_not_awaited()
            mock_bleak_client.read_gatt_char.assert_not_awaited()

        coordinator = hass.data[DOMAIN][mock_config_entry.entry_id]
        original_write = mock_bleak_client.write_gatt_char.side_effect
        replacement = MagicMock(is_connected=True, read_gatt_char=AsyncMock(), disconnect=AsyncMock())

        async def write(uuid, data, **kwargs):
            await original_write(uuid, data, **kwargs)
            if replace_link and uuid == LINAK_DEVICE_NAME_UUID:
                coordinator._client = replacement

        try:
            with patch.object(mock_bleak_client.write_gatt_char, "side_effect", write):
                await hass.services.async_call(
                    DOMAIN,
                    SERVICE_RENAME,
                    {"device_id": [device_id], "name": name},
                    blocking=True,
                )
        finally:
            if replace_link:
                coordinator._client = mock_bleak_client

        readiness = [call(LINAK_CONTROL_CHAR_UUID, b"\xff\x00", response=True)] if aa_control else []
        assert mock_bleak_client.write_gatt_char.await_args_list == [
            *readiness,
            call(LINAK_DEVICE_NAME_UUID, name.encode(), response=True),
        ]
        if replace_link:
            mock_bleak_client.read_gatt_char.assert_not_awaited()
            mock_bleak_client.disconnect.assert_not_awaited()
            replacement.read_gatt_char.assert_not_awaited()
            replacement.disconnect.assert_not_awaited()
            return
        if aa_control:
            mock_bleak_client.read_gatt_char.assert_awaited_once_with(LINAK_DEVICE_NAME_UUID)
        else:
            mock_bleak_client.read_gatt_char.assert_not_awaited()
        mock_bleak_client.disconnect.assert_awaited_once()

    @pytest.mark.parametrize("aa_control", [False, True])
    async def test_linak_simultaneous_move_rejects_axis_missing_from_model(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
        aa_control: bool,
    ):
        """Preflight rejects an actuator absent from the discovered mask."""
        from homeassistant.exceptions import ServiceValidationError

        if aa_control:
            hass.config_entries.async_update_entry(
                mock_config_entry,
                data={
                    **mock_config_entry.data,
                    CONF_PROTOCOL_VARIANT: LINAK_VARIANT_AA_CONTROL_MY_BED,
                },
            )
        _configure_linak_advanced(mock_bleak_client, actuator_mask=0xC0)
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        device_registry = dr.async_get(hass)
        device_id = dr.async_entries_for_config_entry(device_registry, mock_config_entry.entry_id)[
            0
        ].id
        mock_bleak_client.write_gatt_char.reset_mock()

        with raises_key("feature_not_supported", ServiceValidationError):
            await hass.services.async_call(
                DOMAIN,
                SERVICE_LINAK_MOVE_SIMULTANEOUS,
                {
                    "device_id": [device_id],
                    "first_motor": "base",
                    "first_direction": "down",
                    "second_motor": "back",
                    "second_direction": "up",
                    "duration_ms": 100,
                },
                blocking=True,
            )

        mock_bleak_client.write_gatt_char.assert_not_called()

    async def test_linak_simultaneous_move_maps_base_to_bed_height_resource(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ) -> None:
        """BASE must overlap the bed-height cover's scheduler reservation."""
        _configure_linak_advanced(mock_bleak_client, actuator_mask=0x88)
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        device_registry = dr.async_get(hass)
        device_id = dr.async_entries_for_config_entry(device_registry, mock_config_entry.entry_id)[
            0
        ].id
        coordinator = hass.data[DOMAIN][mock_config_entry.entry_id]
        execute = AsyncMock()

        with patch.object(
            coordinator,
            "async_execute_controller_command",
            new=execute,
        ):
            await hass.services.async_call(
                DOMAIN,
                SERVICE_LINAK_MOVE_SIMULTANEOUS,
                {
                    "device_id": [device_id],
                    "first_motor": "base",
                    "first_direction": "down",
                    "second_motor": "back",
                    "second_direction": "up",
                    "duration_ms": 100,
                },
                blocking=True,
            )

        assert execute.await_args.kwargs["resources"] == (
            "motor:bed_height",
            "motor:back",
        )

    @pytest.mark.parametrize("cancel_first_command", [False, True])
    async def test_aa_grouped_move_resolves_auth_deferred_discovery_on_first_command(
        self, hass, mock_config_entry, mock_coordinator_connected, mock_bleak_client,
        enable_custom_integrations, cancel_first_command,
    ) -> None:
        from bleak.exc import BleakError

        hass.config_entries.async_update_entry(
            mock_config_entry,
            data={**mock_config_entry.data, CONF_PROTOCOL_VARIANT: LINAK_VARIANT_AA_CONTROL_MY_BED},
        )
        _configure_linak_advanced(mock_bleak_client)
        original_read = mock_bleak_client.read_gatt_char.side_effect
        mask_reads = 0

        async def read(uuid):
            nonlocal mask_reads
            if uuid == LINAK_POSITION_MASK_UUID:
                mask_reads += 1
                if mask_reads == 1:
                    raise BleakError("Insufficient authentication")
                if mask_reads == 2 and cancel_first_command:
                    raise asyncio.CancelledError
            return await original_read(uuid)

        mock_bleak_client.read_gatt_char.side_effect = read
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
        device_id = dr.async_entries_for_config_entry(
            dr.async_get(hass), mock_config_entry.entry_id
        )[0].id
        assert mask_reads == 1
        mock_bleak_client.write_gatt_char.assert_not_awaited()

        request = {
            "device_id": device_id, "duration_ms": 100,
            "first_motor": "back", "first_direction": "up",
            "second_motor": "legs", "second_direction": "up",
        }
        if cancel_first_command:
            with pytest.raises(asyncio.CancelledError):
                await hass.services.async_call(
                    DOMAIN, SERVICE_LINAK_MOVE_SIMULTANEOUS, request, blocking=True,
                )
            assert mask_reads == 2
            assert all(
                write.args[1] == b"\xff\x00"
                for write in mock_bleak_client.write_gatt_char.await_args_list
            )
        await hass.services.async_call(
            DOMAIN, SERVICE_LINAK_MOVE_SIMULTANEOUS, request, blocking=True,
        )

        assert mask_reads == (3 if cancel_first_command else 2)
        commands = [write.args[1] for write in mock_bleak_client.write_gatt_char.await_args_list]
        assert commands[0] == b"\xff\x00"
        assert b"\x37\x00" in commands
        assert commands[-1] == b"\xff\x00"
        assert set(commands) == {b"\xff\x00", b"\x37\x00"}

    async def test_aa_grouped_readiness_waits_for_the_active_command_lane(
        self, hass, mock_config_entry, mock_coordinator_connected, mock_bleak_client,
        enable_custom_integrations, monkeypatch,
    ) -> None:
        from custom_components.adjustable_bed.beds.linak.controller import LinakController

        hass.config_entries.async_update_entry(
            mock_config_entry,
            data={**mock_config_entry.data, CONF_PROTOCOL_VARIANT: LINAK_VARIANT_AA_CONTROL_MY_BED},
        )
        _configure_linak_advanced(mock_bleak_client)
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
        device_id = dr.async_entries_for_config_entry(
            dr.async_get(hass), mock_config_entry.entry_id
        )[0].id
        coordinator = hass.data[DOMAIN][mock_config_entry.entry_id]
        controller = coordinator.controller
        controller._capability_discovery_deferred = True
        controller._session_ready = False
        occupied, release, preparing = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def active_command(_controller):
            occupied.set()
            await release.wait()

        original_prepare = LinakController.prepare_simultaneous_movement

        async def prepare(current):
            preparing.set()
            await original_prepare(current)

        monkeypatch.setattr(LinakController, "prepare_simultaneous_movement", prepare)
        mock_bleak_client.write_gatt_char.reset_mock()
        active = asyncio.create_task(coordinator.async_execute_controller_command(
            active_command, cancel_running=False,
        ))
        await occupied.wait()
        move = asyncio.create_task(hass.services.async_call(
            DOMAIN, SERVICE_LINAK_MOVE_SIMULTANEOUS,
            {
                "device_id": device_id, "duration_ms": 100,
                "first_motor": "back", "first_direction": "up",
                "second_motor": "legs", "second_direction": "up",
            }, blocking=True,
        ))
        try:
            await preparing.wait()
            writes_while_occupied = mock_bleak_client.write_gatt_char.await_count
        finally:
            release.set()
            await active
            await move

        assert writes_while_occupied == 0
        commands = [write.args[1] for write in mock_bleak_client.write_gatt_char.await_args_list]
        assert commands[0] == b"\xff\x00"
        assert b"\x37\x00" in commands

    @pytest.mark.parametrize("change", ["stop", "mixed", "missing_axis"])
    async def test_aa_grouped_move_checks_admission_and_live_mask(
        self, hass, mock_config_entry, mock_coordinator_connected, mock_bleak_client,
        enable_custom_integrations, monkeypatch, change,
    ) -> None:
        from homeassistant.exceptions import ServiceValidationError

        from custom_components.adjustable_bed.beds.linak import services as linak_services

        hass.config_entries.async_update_entry(
            mock_config_entry,
            data={**mock_config_entry.data, CONF_PROTOCOL_VARIANT: LINAK_VARIANT_AA_CONTROL_MY_BED},
        )
        _configure_linak_advanced(mock_bleak_client, actuator_mask=0xE0)
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
        device_id = dr.async_entries_for_config_entry(
            dr.async_get(hass), mock_config_entry.entry_id
        )[0].id
        coordinator = hass.data[DOMAIN][mock_config_entry.entry_id]
        original_preflight = linak_services._preflight_each

        async def after_preflight(*args):
            checked = await original_preflight(*args)
            if change == "stop":
                await hass.services.async_call(
                    DOMAIN, SERVICE_STOP_ALL, {"device_id": device_id}, blocking=True
                )
            elif change == "missing_axis":
                _configure_linak_advanced(mock_bleak_client, actuator_mask=0x80)
                await coordinator.controller.async_discover_capabilities()
            return checked

        monkeypatch.setattr(linak_services, "_preflight_each", after_preflight)
        mock_bleak_client.write_gatt_char.reset_mock()
        move = hass.services.async_call(
            DOMAIN, SERVICE_LINAK_MOVE_SIMULTANEOUS,
            {
                "device_id": device_id, "duration_ms": 100,
                "first_motor": "back", "first_direction": "up",
                "second_motor": "head", "second_direction": "down" if change == "mixed" else "up",
            },
            blocking=True,
        )
        if change == "stop":
            await move
        else:
            error = "linak_aa_same_direction" if change == "mixed" else "feature_not_supported"
            with raises_key(error, ServiceValidationError):
                await move
        commands = [write.args[1] for write in mock_bleak_client.write_gatt_char.await_args_list]
        assert all(command == b"\xff\x00" for command in commands)
        if change == "stop":
            assert commands
        elif change == "mixed":
            assert not commands

    @pytest.mark.parametrize(
        ("service", "replace_after_first_write"), [(True, False), (False, False), (True, True)]
    )
    async def test_aa_grouped_move_never_crosses_ble_links(
        self, hass, mock_config_entry, mock_coordinator_connected, mock_bleak_client,
        enable_custom_integrations, service, replace_after_first_write,
    ) -> None:
        from custom_components.adjustable_bed.errors import BedNotConnectedError

        hass.config_entries.async_update_entry(
            mock_config_entry,
            data={**mock_config_entry.data, CONF_PROTOCOL_VARIANT: LINAK_VARIANT_AA_CONTROL_MY_BED},
        )
        _configure_linak_advanced(mock_bleak_client)
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
        device_id = dr.async_entries_for_config_entry(
            dr.async_get(hass), mock_config_entry.entry_id
        )[0].id
        coordinator = hass.data[DOMAIN][mock_config_entry.entry_id]
        controller = coordinator.controller
        await controller._await_control_ready()
        mock_bleak_client.write_gatt_char.reset_mock()
        replacement = MagicMock(is_connected=True, write_gatt_char=AsyncMock())
        queued = asyncio.Event()

        class ObservedLock(asyncio.Lock):
            async def acquire(self):
                if self.locked():
                    queued.set()
                return await super().acquire()

        lock = controller._ble_lock = ObservedLock()

        async def swap_after_write(_char, data, **_kwargs):
            assert data == b"\x37\x00"
            coordinator._client = replacement

        if replace_after_first_write:
            mock_bleak_client.write_gatt_char.side_effect = swap_after_write
        else:
            await lock.acquire()

        if service:
            command = hass.services.async_call(
                DOMAIN, SERVICE_LINAK_MOVE_SIMULTANEOUS,
                {
                    "device_id": device_id, "duration_ms": 500,
                    "first_motor": "back", "first_direction": "up",
                    "second_motor": "legs", "second_direction": "up",
                },
                blocking=True,
            )
        else:
            command = controller.move_simultaneously("back", True, "legs", True)
        move = asyncio.create_task(command)
        try:
            if not replace_after_first_write:
                await asyncio.wait_for(queued.wait(), 1)
                coordinator._client = replacement
                lock.release()
            with pytest.raises(BedNotConnectedError):
                await asyncio.wait_for(move, 1)
        finally:
            if not replace_after_first_write and not queued.is_set() and lock.locked():
                lock.release()
            coordinator._client = mock_bleak_client
            await asyncio.gather(move, return_exceptions=True)
        assert mock_bleak_client.write_gatt_char.await_count == int(replace_after_first_write)
        replacement.write_gatt_char.assert_not_awaited()

    @pytest.mark.parametrize("secondary_ready_delay", [0, 0.2])
    async def test_aa_both_grouped_move_uses_primary_picker_and_write_order(
        self, hass, monkeypatch, aa_linak_pair, secondary_ready_delay,
    ) -> None:
        from homeassistant.exceptions import ServiceValidationError

        from custom_components.adjustable_bed import services
        from custom_components.adjustable_bed.const import SIDE_BOTH, SIDE_LEFT, SIDE_RIGHT

        pair, left, right = aa_linak_pair
        monkeypatch.setattr(
            services, "_resolve_sided_targets",
            lambda _hass, _devices, side: ([(pair, side or SIDE_BOTH)], []),
        )
        await services.async_register_services(hass)
        frames = []
        secondary_ready = asyncio.Event()
        early_moves = []

        def record(side):
            async def write(uuid, payload, *, response):
                assert uuid == LINAK_CONTROL_CHAR_UUID
                frames.append((side, payload))
                if payload == b"\x33\x00" and not secondary_ready.is_set():
                    early_moves.append(side)

            return write

        left._client.write_gatt_char.side_effect = record(SIDE_LEFT)
        right._client.write_gatt_char.side_effect = record(SIDE_RIGHT)
        target = {
            "device_id": "bed", "duration_ms": 100,
            "first_motor": "head", "first_direction": "up",
            "second_motor": "back", "second_direction": "up",
        }
        with raises_key("feature_not_supported", ServiceValidationError):
            await hass.services.async_call(
                DOMAIN, SERVICE_LINAK_MOVE_SIMULTANEOUS, {**target, "side": SIDE_RIGHT}, blocking=True,
            )
        assert frames == []
        original_ready = right._controller._await_control_ready

        async def wait_for_secondary(*, expected_client):
            await asyncio.sleep(secondary_ready_delay)
            await original_ready(expected_client=expected_client)
            secondary_ready.set()

        with monkeypatch.context() as patch_ready:
            patch_ready.setattr(right._controller, "_await_control_ready", wait_for_secondary)
            await hass.services.async_call(
                DOMAIN, SERVICE_LINAK_MOVE_SIMULTANEOUS, target, blocking=True,
            )
        assert not early_moves
        moves = [(side, payload) for side, payload in frames if payload != b"\xff\x00"]
        assert moves == [(SIDE_LEFT, b"\x33\x00"), (SIDE_RIGHT, b"\x33\x00")]
        assert {side for side, payload in frames if payload == b"\xff\x00"} == {SIDE_LEFT, SIDE_RIGHT}

        frames.clear()
        await pair.async_execute_controller_command(lambda controller: controller.lights_toggle())
        assert frames == [(SIDE_LEFT, b"\x94\x00"), (SIDE_RIGHT, b"\x94\x00")]

    async def test_aa_both_aux_primary_error_sends_nothing_to_the_secondary(
        self, aa_linak_pair,
    ) -> None:
        from custom_components.adjustable_bed.paired_topology import PairedSideError

        pair, left, right = aa_linak_pair
        left._client.write_gatt_char.side_effect = RuntimeError("primary AUX write failed")
        with pytest.raises(PairedSideError, match="primary AUX write failed"):
            await pair.async_execute_controller_command(lambda controller: controller.lights_toggle())
        left._client.write_gatt_char.assert_awaited_once_with(
            LINAK_CONTROL_CHAR_UUID, b"\x94\x00", response=True,
        )
        right._client.write_gatt_char.assert_not_awaited()

    async def test_aa_paired_abort_never_sends_stop_to_a_preparing_receiver(
        self, hass, monkeypatch, aa_linak_pair,
    ) -> None:
        from homeassistant.exceptions import ServiceValidationError

        from custom_components.adjustable_bed import services
        from custom_components.adjustable_bed.const import SIDE_BOTH

        pair, left, right = aa_linak_pair
        monkeypatch.setattr(services, "_resolve_sided_targets", lambda *_args: ([(pair, SIDE_BOTH)], []))
        await services.async_register_services(hass)
        preparing = asyncio.Event()
        abort_admitted = asyncio.Event()
        original_client = left._client
        replacement = MagicMock(is_connected=True, write_gatt_char=AsyncMock())
        left_admit_stop = left.admit_stop_command

        async def prepare_left(_operation):
            preparing.set()
            await abort_admitted.wait()
            return left._controller

        async def prepare_right(_operation):
            await preparing.wait()
            left._client = replacement
            return right._controller

        def admit_left_abort(**kwargs):
            stop = left_admit_stop(**kwargs)
            abort_admitted.set()
            return stop

        monkeypatch.setattr(left, "_async_prepare_controller_operation", prepare_left)
        monkeypatch.setattr(right, "_async_prepare_controller_operation", prepare_right)
        monkeypatch.setattr(left, "admit_stop_command", admit_left_abort)
        connect = AsyncMock(return_value=True)
        monkeypatch.setattr(left, "async_ensure_connected", connect)

        with raises_key("feature_not_supported", ServiceValidationError):
            async with asyncio.timeout(2):
                await hass.services.async_call(
                    DOMAIN, SERVICE_LINAK_MOVE_SIMULTANEOUS,
                    {
                        "device_id": "bed", "duration_ms": 100,
                        "first_motor": "back", "first_direction": "up",
                        "second_motor": "legs", "second_direction": "up",
                    },
                    blocking=True,
                )
        assert abort_admitted.is_set()
        assert original_client is not None
        original_client.write_gatt_char.assert_not_awaited()
        replacement.write_gatt_char.assert_not_awaited()
        connect.assert_not_awaited()
        await left.async_stop_command()
        replacement.write_gatt_char.assert_awaited_once_with(
            LINAK_CONTROL_CHAR_UUID, b"\xff\x00", response=True
        )

    async def test_linak_set_position_rejects_axis_missing_from_model(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ) -> None:
        """Position services must follow the resolved Advanced actuator mask."""
        from homeassistant.exceptions import ServiceValidationError

        _configure_linak_advanced(mock_bleak_client, actuator_mask=0x80)
        hass.config_entries.async_update_entry(
            mock_config_entry,
            data={
                **mock_config_entry.data,
                CONF_DISABLE_ANGLE_SENSING: False,
            },
        )
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        device_registry = dr.async_get(hass)
        device_id = dr.async_entries_for_config_entry(device_registry, mock_config_entry.entry_id)[
            0
        ].id

        with raises_key("invalid_motor_for_bed_type", ServiceValidationError):
            await hass.services.async_call(
                DOMAIN,
                SERVICE_SET_POSITION,
                {
                    "device_id": [device_id],
                    "motor": "legs",
                    "position": 20,
                },
                blocking=True,
            )

    async def test_linak_set_position_accepts_mask_axis_beyond_motor_count(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ) -> None:
        """The live actuator mask supersedes the legacy motor-count setting."""
        _configure_linak_advanced(mock_bleak_client, actuator_mask=0xA0)
        hass.config_entries.async_update_entry(
            mock_config_entry,
            data={
                **mock_config_entry.data,
                CONF_DISABLE_ANGLE_SENSING: False,
            },
        )
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        device_id = dr.async_entries_for_config_entry(
            dr.async_get(hass), mock_config_entry.entry_id
        )[0].id
        coordinator = hass.data[DOMAIN][mock_config_entry.entry_id]
        coordinator.async_seek_position = AsyncMock()

        async def run_group(operations, **_kwargs):
            for operation in operations:
                await operation()

        coordinator.async_execute_command_group = AsyncMock(side_effect=run_group)

        await hass.services.async_call(
            DOMAIN,
            SERVICE_SET_POSITION,
            {
                "device_id": [device_id],
                "motor": "head",
                "position": 20,
            },
            blocking=True,
        )

        coordinator.async_seek_position.assert_awaited_once()
        assert coordinator.async_seek_position.await_args.kwargs["position_key"] == "head"

    async def test_linak_alarm_service_writes_configuration_event_recurrence_and_commit(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ):
        """Alarm programming follows the full four-write Bed Control sequence."""
        _configure_linak_advanced(mock_bleak_client, with_timer=True)
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        device_registry = dr.async_get(hass)
        device_id = dr.async_entries_for_config_entry(device_registry, mock_config_entry.entry_id)[
            0
        ].id
        mock_bleak_client.write_gatt_char.reset_mock()

        now = datetime(2026, 11, 18, 6, 0, tzinfo=UTC)
        with (
            patch("custom_components.adjustable_bed.services.dt_util.now", return_value=now),
            patch(
                "custom_components.adjustable_bed.beds.linak.controller.dt_util.now",
                return_value=now,
            ),
        ):
            await hass.services.async_call(
                DOMAIN,
                SERVICE_SET_ALARM,
                {"device_id": [device_id], "enabled": True, "time": "07:00:00", "wake_action": "memory_1"},
                blocking=True,
            )

        assert mock_bleak_client.write_gatt_char.await_args_list == [
            call(LINAK_CONFIG_CHAR_UUID, bytes.fromhex("89 3B 80 00 01"), response=True),
            call(
                LINAK_TIMER_CHAR_UUID,
                bytes.fromhex("00 10 0E 01 0E 00 01 00"),
                response=True,
            ),
            call(LINAK_TIMER_CHAR_UUID, bytes.fromhex("10 00 00"), response=True),
            call(LINAK_TIMER_CHAR_UUID, bytes.fromhex("20"), response=True),
        ]

    @pytest.mark.parametrize("clear_reports", [False, True])
    async def test_aa_control_alarm_service_uses_app_frames_and_explicit_daily_repeat(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
        clear_reports: bool,
    ):
        """The named app route sends its own timer payloads and clear sequence."""
        from homeassistant.exceptions import ServiceValidationError

        from custom_components.adjustable_bed.alarm import WEEKDAYS
        from custom_components.adjustable_bed.beds.linak.controller import (
            ALARM_ENABLED,
            ALARM_STATUS,
        )

        hass.config_entries.async_update_entry(
            mock_config_entry,
            data={
                **mock_config_entry.data,
                CONF_PROTOCOL_VARIANT: LINAK_VARIANT_AA_CONTROL_MY_BED,
            },
        )
        _configure_linak_advanced(mock_bleak_client, with_timer=True)
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        device_id = dr.async_entries_for_config_entry(
            dr.async_get(hass), mock_config_entry.entry_id
        )[0].id
        target = {"device_id": [device_id]}
        enabled = {**target, "enabled": True, "time": "06:01:00", "wake_action": "memory_1"}
        mock_bleak_client.write_gatt_char.reset_mock()
        mock_bleak_client.read_gatt_char.reset_mock()
        now = datetime(2026, 11, 27, 6, 0, tzinfo=UTC)
        coordinator = hass.data[DOMAIN][mock_config_entry.entry_id]
        controller = coordinator.controller
        report = bytes.fromhex("20 3C 00 01 0E 00 05 00")
        controller._handle_timer_data(report)
        assert coordinator.controller_state.get(ALARM_STATUS) == "scheduled"
        original_write = mock_bleak_client.write_gatt_char.side_effect

        async def write(uuid, data, **kwargs):
            if clear_reports and uuid == LINAK_TIMER_CHAR_UUID and data == b"\x40":
                controller._handle_timer_data(report)
            await original_write(uuid, data, **kwargs)

        with (
            patch("custom_components.adjustable_bed.services.dt_util.now", return_value=now),
            patch.object(mock_bleak_client.write_gatt_char, "side_effect", write),
        ):
            with raises_key("linak_alarm_once_or_daily", ServiceValidationError):
                await hass.services.async_call(
                    DOMAIN, SERVICE_SET_ALARM, {**enabled, "weekdays": ["monday"]}, blocking=True
                )
            mock_bleak_client.write_gatt_char.assert_not_awaited()
            for repeat in ([], list(WEEKDAYS)):
                await hass.services.async_call(
                    DOMAIN, SERVICE_SET_ALARM, {**enabled, "weekdays": repeat}, blocking=True
                )
            await hass.services.async_call(
                DOMAIN, SERVICE_SET_ALARM, {**target, "enabled": False}, blocking=True
            )

        assert mock_bleak_client.write_gatt_char.await_args_list == [
            call(LINAK_CONTROL_CHAR_UUID, b"\xff\x00", response=True),
            call(LINAK_CONFIG_CHAR_UUID, bytes.fromhex("89 3B 80 01"), response=True),
            call(LINAK_TIMER_CHAR_UUID, bytes.fromhex("00 3C 00 01 0E 00 05 00"), response=True),
            call(LINAK_TIMER_CHAR_UUID, bytes.fromhex("10 00 00"), response=True),
            call(LINAK_TIMER_CHAR_UUID, b"\x20", response=True),
            call(LINAK_CONFIG_CHAR_UUID, bytes.fromhex("89 3B 80 01"), response=True),
            call(LINAK_TIMER_CHAR_UUID, bytes.fromhex("00 3C 00 01 0E 00 05 00"), response=True),
            call(LINAK_TIMER_CHAR_UUID, bytes.fromhex("10 A0 FD"), response=True),
            call(LINAK_TIMER_CHAR_UUID, b"\x20", response=True),
            call(LINAK_CONFIG_CHAR_UUID, bytes.fromhex("89 3B 80 00"), response=True),
            call(LINAK_TIMER_CHAR_UUID, b"\x40", response=True),
        ]
        mock_bleak_client.read_gatt_char.assert_not_awaited()
        assert coordinator.controller_state.get(ALARM_STATUS) == ("scheduled" if clear_reports else None)
        assert coordinator.controller_state.get(ALARM_ENABLED) is (True if clear_reports else None)

    @pytest.mark.parametrize("route", ["mask_failed", "notify_failed", "auth_pending", "auth_ready"])
    async def test_aa_alarm_requires_current_mask_and_timer_subscription(
        self, hass, mock_config_entry, mock_coordinator_connected, mock_bleak_client,
        enable_custom_integrations, route,
    ) -> None:
        from bleak.exc import BleakError
        from homeassistant.exceptions import ServiceValidationError

        from custom_components.adjustable_bed.beds.linak.protocol import (
            LinakCapabilitySnapshot,
            LinakModelVariant,
            LinakProfile,
        )

        cached = LinakCapabilitySnapshot(
            profile=LinakProfile.AA_CONTROL_MY_BED,
            model_variant=LinakModelVariant.ADVANCED_WITH_ALARM,
            actuator_mask=0xC0, timer_supported=True, discovery_complete=True,
        )
        hass.config_entries.async_update_entry(
            mock_config_entry,
            data={
                **mock_config_entry.data,
                CONF_PROTOCOL_VARIANT: LINAK_VARIANT_AA_CONTROL_MY_BED,
                **({"capabilities": {"linak": cached.as_dict()}} if route != "auth_ready" else {}),
            },
        )
        _configure_linak_advanced(mock_bleak_client, with_timer=True)
        original_read = mock_bleak_client.read_gatt_char.side_effect
        original_notify = mock_bleak_client.start_notify.side_effect
        mask_reads = 0

        async def read(uuid):
            nonlocal mask_reads
            if uuid == LINAK_POSITION_MASK_UUID:
                mask_reads += 1
                if route == "mask_failed":
                    return b""
                if route == "auth_pending" or (route == "auth_ready" and mask_reads == 1):
                    raise BleakError("Insufficient authentication")
            return await original_read(uuid)

        async def subscribe(uuid, callback):
            if route == "notify_failed" and uuid == LINAK_TIMER_CHAR_UUID:
                raise BleakError("Timer subscription denied")
            await original_notify(uuid, callback)

        mock_bleak_client.read_gatt_char.side_effect = read
        mock_bleak_client.start_notify.side_effect = subscribe
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
        device_id = dr.async_entries_for_config_entry(
            dr.async_get(hass), mock_config_entry.entry_id
        )[0].id
        mock_bleak_client.write_gatt_char.reset_mock()
        alarm = hass.services.async_call(
            DOMAIN, SERVICE_SET_ALARM, {"device_id": device_id, "enabled": False}, blocking=True
        )
        if route == "auth_ready":
            await alarm
        else:
            with raises_key("alarm_not_supported", ServiceValidationError):
                await alarm
        mutations = [
            (write.args[0], write.args[1])
            for write in mock_bleak_client.write_gatt_char.await_args_list
            if write.args[0] in (LINAK_CONFIG_CHAR_UUID, LINAK_TIMER_CHAR_UUID)
        ]
        assert mutations == (
            [(LINAK_CONFIG_CHAR_UUID, bytes.fromhex("89 3B 80 00")), (LINAK_TIMER_CHAR_UUID, b"\x40")]
            if route == "auth_ready" else []
        )

    async def test_timed_move_service_accepts_malouf_bed_height(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ):
        """Timed move should accept the Hi-Lo bed_height motor for Malouf layouts."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Malouf Timed Move Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:10",
                CONF_NAME: "Malouf Timed Move Bed",
                CONF_BED_TYPE: BED_TYPE_MALOUF_LEGACY_OKIN,
                CONF_MOTOR_COUNT: 4,
                CONF_MALOUF_LAYOUT: MALOUF_LAYOUT_HILO,
                CONF_HAS_MASSAGE: True,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:10",
            entry_id="malouf_timed_move_entry",
        )
        entry.add_to_hass(hass)

        with patch(
            "custom_components.adjustable_bed.coordinator."
            "AdjustableBedCoordinator.async_read_initial_positions",
            new=AsyncMock(),
        ):
            await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

        from homeassistant.helpers import device_registry as dr

        device_registry = dr.async_get(hass)
        devices = dr.async_entries_for_config_entry(device_registry, entry.entry_id)
        assert len(devices) == 1
        device_id = devices[0].id

        await hass.services.async_call(
            DOMAIN,
            SERVICE_TIMED_MOVE,
            {
                "device_id": [device_id],
                "motor": "bed_height",
                "direction": "up",
                "duration_ms": 1000,
            },
            blocking=True,
        )

        assert mock_bleak_client.write_gatt_char.call_count >= 1

    async def test_timed_move_uses_controller_effective_pulse_delay(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        mock_async_ble_device_from_address: MagicMock,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ):
        """Timed moves should retain the detected KSBT03C 300 ms cadence."""
        mock_async_ble_device_from_address.return_value.name = "KSBT03C300039050"
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="KSBT03C Timed Move Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:11",
                CONF_NAME: "KSBT03C Timed Move Bed",
                CONF_BED_TYPE: BED_TYPE_KEESON,
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
                CONF_PROTOCOL_VARIANT: KEESON_VARIANT_KSBT,
            },
            unique_id="AA:BB:CC:DD:EE:11",
            entry_id="ksbt03c_timed_move_entry",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import device_registry as dr

        device_registry = dr.async_get(hass)
        devices = dr.async_entries_for_config_entry(device_registry, entry.entry_id)
        assert len(devices) == 1
        device_id = devices[0].id
        mock_bleak_client.write_gatt_char.reset_mock()

        await hass.services.async_call(
            DOMAIN,
            SERVICE_TIMED_MOVE,
            {
                "device_id": [device_id],
                "motor": "head",
                "direction": "up",
                "duration_ms": 900,
            },
            blocking=True,
        )

        writes = mock_bleak_client.write_gatt_char.await_args_list
        # At 300ms cadence, the elapsed 900ms ceiling allows at most three
        # writes. The old count-only limit sent a fourth at/after the deadline.
        assert 1 <= len(writes) <= 3
        assert writes == [
            call(
                KEESON_KSBT_CHAR_UUID,
                bytes.fromhex("040200000001"),
                response=True,
            )
        ] * len(writes)
        coordinator = hass.data[DOMAIN][entry.entry_id]
        assert {tuple(item["resources"]) for item in coordinator.command_trace} == {("motor:back",)}
        timed_move_record = coordinator._command_scheduler.recent_records[-1]
        assert timed_move_record.kind.value == "command"
        assert timed_move_record.resources == ("motor:back",)
        assert timed_move_record.outcome.value == "completed"

    async def test_timed_move_service_accepts_okin_rf_eco_bt_stair(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ):
        """Timed move should accept the Stair motor for OKIN RF ECO BT."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Elda Stair",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:44",
                CONF_NAME: "Elda Stair",
                CONF_BED_TYPE: BED_TYPE_OKIN_RF_ECO_BT,
                CONF_MOTOR_COUNT: 1,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
                CONF_MOTOR_PULSE_COUNT: 1,
                CONF_MOTOR_PULSE_DELAY_MS: 100,
            },
            unique_id="AA:BB:CC:DD:EE:44",
            entry_id="okin_rf_eco_bt_timed_move_entry",
        )
        entry.add_to_hass(hass)

        with patch(
            "custom_components.adjustable_bed.coordinator."
            "AdjustableBedCoordinator.async_read_initial_positions",
            new=AsyncMock(),
        ):
            await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

        from homeassistant.helpers import device_registry as dr

        device_registry = dr.async_get(hass)
        devices = dr.async_entries_for_config_entry(device_registry, entry.entry_id)
        assert len(devices) == 1
        device_id = devices[0].id
        mock_bleak_client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            DOMAIN,
            SERVICE_TIMED_MOVE,
            {
                "device_id": [device_id],
                "motor": "stair",
                "direction": "up",
                "duration_ms": 200,
            },
            blocking=True,
        )

        payloads = [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list]
        assert 1 <= len(payloads) <= 2
        assert payloads == [bytes.fromhex("040200000001")] * len(payloads)

    async def test_timed_move_service_accepts_octo_tv_lift(
        self,
        hass: HomeAssistant,
        mock_octo_ready_transport,
        mock_bleak_client: MagicMock,
        enable_custom_integrations,
    ):
        """Timed move should accept the one-motor OCTO TV Lift surface."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="RTV",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:98",
                CONF_NAME: "RTV",
                CONF_BED_TYPE: BED_TYPE_OCTO,
                CONF_MOTOR_COUNT: 1,
                CONF_OCTO_MOTOR_COUNT_OVERRIDE: "1",
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
                CONF_PROTOCOL_VARIANT: OCTO_VARIANT_STANDARD,
                CONF_MOTOR_PULSE_COUNT: 1,
                CONF_MOTOR_PULSE_DELAY_MS: 100,
            },
            unique_id="AA:BB:CC:DD:EE:98",
            entry_id="octo_rtv_timed_move_entry",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import device_registry as dr

        device_registry = dr.async_get(hass)
        devices = dr.async_entries_for_config_entry(device_registry, entry.entry_id)
        assert len(devices) == 1
        device_id = devices[0].id
        controller = hass.data[DOMAIN][entry.entry_id].controller
        mock_bleak_client.write_gatt_char.reset_mock()

        await hass.services.async_call(
            DOMAIN,
            SERVICE_TIMED_MOVE,
            {
                "device_id": [device_id],
                "motor": "tv_lift",
                "direction": "up",
                "duration_ms": 200,
            },
            blocking=True,
        )

        move_packet = controller._build_packet([0x02, 0x70], [0x02])
        stop_packet = controller._build_packet([0x02, 0x73])
        payloads = [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list]
        # The declared held route owns its fresh STOP cleanup.
        assert 1 <= len(payloads[:-1]) <= 2
        assert payloads[:-1] == [move_packet] * len(payloads[:-1])
        assert payloads[-1:] == [stop_packet]

    async def test_timed_move_service_rejects_bed_height_for_standard_layout(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Timed move should reject bed_height for beds that do not expose it."""
        from homeassistant.exceptions import ServiceValidationError

        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import device_registry as dr

        device_registry = dr.async_get(hass)
        devices = dr.async_entries_for_config_entry(device_registry, mock_config_entry.entry_id)
        assert len(devices) == 1
        device_id = devices[0].id

        with raises_key("invalid_motor_for_bed_type", ServiceValidationError):
            await hass.services.async_call(
                DOMAIN,
                SERVICE_TIMED_MOVE,
                {
                    "device_id": [device_id],
                    "motor": "bed_height",
                    "direction": "up",
                    "duration_ms": 1000,
                },
                blocking=True,
            )

    async def test_set_position_service_accepts_box25_head_feet_and_lumbar(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """BOX25 set_position should accept head, feet, and lumbar."""
        from homeassistant.exceptions import ServiceValidationError

        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Sleepy's BOX25 Service Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:30",
                CONF_NAME: "Sleepy's BOX25 Service Bed",
                CONF_BED_TYPE: BED_TYPE_SLEEPYS_BOX25,
                CONF_MOTOR_COUNT: 4,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: False,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:30",
            entry_id="sleepys_box25_service_entry",
        )
        entry.add_to_hass(hass)

        with patch(
            "custom_components.adjustable_bed.coordinator."
            "AdjustableBedCoordinator.async_read_initial_positions",
            new=AsyncMock(),
        ):
            await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

        from homeassistant.helpers import device_registry as dr

        device_registry = dr.async_get(hass)
        devices = dr.async_entries_for_config_entry(device_registry, entry.entry_id)
        assert len(devices) == 1
        device_id = devices[0].id

        coordinator = hass.data[DOMAIN][entry.entry_id]
        coordinator.async_seek_position = AsyncMock()

        await hass.services.async_call(
            DOMAIN,
            SERVICE_SET_POSITION,
            {
                "device_id": [device_id],
                "motor": "head",
                "position": 50,
            },
            blocking=True,
        )
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SET_POSITION,
            {
                "device_id": [device_id],
                "motor": "feet",
                "position": 40,
            },
            blocking=True,
        )
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SET_POSITION,
            {
                "device_id": [device_id],
                "motor": "lumbar",
                "position": 30,
            },
            blocking=True,
        )

        await hass.services.async_call(
            DOMAIN,
            SERVICE_SET_POSITIONS,
            {
                "device_id": [device_id],
                "positions": [
                    {"motor": "head", "position": 25},
                    {"motor": "feet", "position": 15},
                    {"motor": "lumbar", "position": 30},
                ],
            },
            blocking=True,
        )

        assert coordinator.async_seek_position.await_count == 6
        position_records = coordinator._command_scheduler.recent_records[-3:]
        assert [record.kind.value for record in position_records] == [
            "group",
            "group",
            "group",
        ]
        assert all(record.group_id is not None for record in position_records)
        assert position_records[-1].resources == ("motor:feet", "motor:head", "motor:lumbar")

        coordinator.async_seek_position.reset_mock()
        with pytest.raises(ServiceValidationError, match="out of range"):
            await hass.services.async_call(
                DOMAIN,
                SERVICE_SET_POSITIONS,
                {
                    "device_id": [device_id],
                    "positions": [
                        {"motor": "head", "position": 25},
                        {"motor": "feet", "position": 999},
                    ],
                },
                blocking=True,
            )
        coordinator.async_seek_position.assert_not_awaited()

    async def test_set_position_service_rejects_box25_back_and_legs(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """BOX25 set_position should reject legacy back/legs motors."""
        from homeassistant.exceptions import ServiceValidationError

        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Sleepy's BOX25 Invalid Service Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:31",
                CONF_NAME: "Sleepy's BOX25 Invalid Service Bed",
                CONF_BED_TYPE: BED_TYPE_SLEEPYS_BOX25,
                CONF_MOTOR_COUNT: 4,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: False,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:31",
            entry_id="sleepys_box25_invalid_service_entry",
        )
        entry.add_to_hass(hass)

        with patch(
            "custom_components.adjustable_bed.AdjustableBedCoordinator.async_read_initial_positions",
            new=AsyncMock(),
        ):
            await hass.config_entries.async_setup(entry.entry_id)

        from homeassistant.helpers import device_registry as dr

        device_registry = dr.async_get(hass)
        devices = dr.async_entries_for_config_entry(device_registry, entry.entry_id)
        assert len(devices) == 1
        device_id = devices[0].id

        with raises_key("invalid_motor_for_bed_type", ServiceValidationError):
            await hass.services.async_call(
                DOMAIN,
                SERVICE_SET_POSITION,
                {
                    "device_id": [device_id],
                    "motor": "back",
                    "position": 20,
                },
                blocking=True,
            )

    async def test_set_position_service_rejects_okin_cst_without_position_feedback(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """CST should reject position seeking because it reports no motor positions."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="OKIN CST Service Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:35",
                CONF_NAME: "OKIN CST Service Bed",
                CONF_BED_TYPE: BED_TYPE_OKIN_CST,
                CONF_MOTOR_COUNT: 3,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: False,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:35",
            entry_id="okin_cst_service_entry",
        )
        entry.add_to_hass(hass)

        with patch(
            "custom_components.adjustable_bed.coordinator."
            "AdjustableBedCoordinator.async_read_initial_positions",
            new=AsyncMock(),
        ):
            await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

        from homeassistant.helpers import device_registry as dr

        device_registry = dr.async_get(hass)
        devices = dr.async_entries_for_config_entry(device_registry, entry.entry_id)
        assert len(devices) == 1
        device_id = devices[0].id

        from homeassistant.exceptions import ServiceValidationError

        with raises_key("position_feedback_not_supported", ServiceValidationError):
            await hass.services.async_call(
                DOMAIN,
                SERVICE_SET_POSITION,
                {
                    "device_id": [device_id],
                    "motor": "back",
                    "position": 50,
                },
                blocking=True,
            )

    async def test_set_position_service_accepts_kaidi_back_and_legs_percentages(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Kaidi direct-position support should accept back/legs percentage targets."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Kaidi Service Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:41",
                CONF_NAME: "Kaidi Service Bed",
                CONF_BED_TYPE: BED_TYPE_KAIDI,
                CONF_PROTOCOL_VARIANT: KAIDI_VARIANT_SEAT_1,
                CONF_KAIDI_PRODUCT_ID: 135,
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: True,
                CONF_DISABLE_ANGLE_SENSING: False,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:41",
            entry_id="kaidi_service_entry",
        )
        entry.add_to_hass(hass)

        with patch(
            "custom_components.adjustable_bed.AdjustableBedCoordinator.async_read_initial_positions",
            new=AsyncMock(),
        ):
            await hass.config_entries.async_setup(entry.entry_id)

        from homeassistant.helpers import device_registry as dr

        device_registry = dr.async_get(hass)
        devices = dr.async_entries_for_config_entry(device_registry, entry.entry_id)
        assert len(devices) == 1
        device_id = devices[0].id

        coordinator = hass.data[DOMAIN][entry.entry_id]
        coordinator.async_seek_position = AsyncMock()

        await hass.services.async_call(
            DOMAIN,
            SERVICE_SET_POSITION,
            {
                "device_id": [device_id],
                "motor": "back",
                "position": 75,
            },
            blocking=True,
        )
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SET_POSITION,
            {
                "device_id": [device_id],
                "motor": "legs",
                "position": 40,
            },
            blocking=True,
        )

        assert coordinator.async_seek_position.await_count == 2

    async def test_set_position_service_uses_configured_back_max_angle(
        self,
        hass: HomeAssistant,
    ):
        """Standard set_position validation should honor configured back/head calibration."""
        from homeassistant.helpers import device_registry as dr

        from custom_components.adjustable_bed import async_register_services

        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Calibrated Service Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:32",
                CONF_NAME: "Calibrated Service Bed",
                CONF_BED_TYPE: BED_TYPE_LINAK,
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: False,
                CONF_PREFERRED_ADAPTER: "auto",
                CONF_BACK_MAX_ANGLE: 80.0,
            },
            unique_id="AA:BB:CC:DD:EE:32",
            entry_id="calibrated_service_entry",
        )
        entry.add_to_hass(hass)
        entry.mock_state(hass, ConfigEntryState.LOADED)

        device_registry = dr.async_get(hass)
        device = device_registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, entry.unique_id)},
            name=entry.title,
        )

        coordinator = MagicMock()
        coordinator.entry = entry
        coordinator.controller = MagicMock()
        coordinator.controller.position_number_specs = (
            SimpleNamespace(position_key="back", native_unit_of_measurement="°"),
            SimpleNamespace(position_key="legs", native_unit_of_measurement="°"),
        )
        coordinator.capability_controller = coordinator.controller
        coordinator.name = entry.title
        coordinator.entry = entry
        coordinator.disable_angle_sensing = False
        coordinator.get_max_angle.side_effect = lambda motor: {
            "back": 80.0,
            "head": 80.0,
            "legs": 45.0,
            "feet": 45.0,
        }[motor]
        coordinator.async_seek_position = AsyncMock()

        async def run_group(operations, **_kwargs):
            for operation in operations:
                await operation()

        coordinator.async_execute_command_group = AsyncMock(side_effect=run_group)
        hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

        await async_register_services(hass)

        await hass.services.async_call(
            DOMAIN,
            SERVICE_SET_POSITION,
            {
                "device_id": [device.id],
                "motor": "back",
                "position": 75,
            },
            blocking=True,
        )

        coordinator.async_seek_position.assert_awaited_once()
        assert coordinator.async_seek_position.await_args.kwargs["position_key"] == "back"
        assert coordinator.async_seek_position.await_args.kwargs["target_angle"] == 75

        entry.mock_state(hass, ConfigEntryState.NOT_LOADED)

    async def test_reverie_get_max_angle_uses_protocol_specific_back_limit(
        self,
        hass: HomeAssistant,
    ):
        """Reverie back/head validation should match the 60-degree protocol limit."""
        from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator

        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Reverie Service Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:34",
                CONF_NAME: "Reverie Service Bed",
                CONF_BED_TYPE: BED_TYPE_REVERIE,
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: False,
                CONF_PREFERRED_ADAPTER: "auto",
                CONF_BACK_MAX_ANGLE: 80.0,
            },
            unique_id="AA:BB:CC:DD:EE:34",
            entry_id="reverie_service_entry",
        )

        coordinator = AdjustableBedCoordinator(hass, entry)

        assert coordinator.get_max_angle("back") == 60.0
        assert coordinator.get_max_angle("head") == 60.0
        assert coordinator.get_max_angle("legs") == 45.0

    async def test_set_position_service_rejects_targets_above_configured_back_max_angle(
        self,
        hass: HomeAssistant,
    ):
        """Standard set_position validation should reject targets above configured calibration."""
        from homeassistant.exceptions import ServiceValidationError
        from homeassistant.helpers import device_registry as dr

        from custom_components.adjustable_bed import async_register_services

        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Tight Calibration Service Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:33",
                CONF_NAME: "Tight Calibration Service Bed",
                CONF_BED_TYPE: BED_TYPE_LINAK,
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: False,
                CONF_PREFERRED_ADAPTER: "auto",
                CONF_BACK_MAX_ANGLE: 50.0,
            },
            unique_id="AA:BB:CC:DD:EE:33",
            entry_id="tight_calibration_service_entry",
        )
        entry.add_to_hass(hass)
        entry.mock_state(hass, ConfigEntryState.LOADED)

        device_registry = dr.async_get(hass)
        device = device_registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, entry.unique_id)},
            name=entry.title,
        )

        coordinator = MagicMock()
        coordinator.entry = entry
        coordinator.controller = MagicMock()
        coordinator.controller.position_number_specs = (
            SimpleNamespace(position_key="back", native_unit_of_measurement="°"),
            SimpleNamespace(position_key="legs", native_unit_of_measurement="°"),
        )
        coordinator.capability_controller = coordinator.controller
        coordinator.name = entry.title
        coordinator.entry = entry
        coordinator.disable_angle_sensing = False
        coordinator.is_connected = True
        coordinator.async_ensure_connected = AsyncMock()
        coordinator.get_max_angle.side_effect = lambda motor: {
            "back": 50.0,
            "head": 50.0,
            "legs": 45.0,
            "feet": 45.0,
        }[motor]
        hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

        await async_register_services(hass)

        with raises_key("invalid_position_range", ServiceValidationError) as raised:
            await hass.services.async_call(
                DOMAIN,
                SERVICE_SET_POSITION,
                {
                    "device_id": [device.id],
                    "motor": "back",
                    "position": 60,
                },
                blocking=True,
            )
        assert raised.value.translation_placeholders["max_value"] == "50.0"

        # A failed validation must release the bed it reconnected for the check,
        # so it doesn't sit connected with no idle timer.
        coordinator.async_ensure_connected.assert_awaited_with(reset_timer=True)

        entry.mock_state(hass, ConfigEntryState.NOT_LOADED)

    async def test_set_position_service_rejects_kaidi_head_and_feet(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Kaidi direct-position support should not expose unsupported head/feet service motors."""
        import pytest
        from homeassistant.exceptions import ServiceValidationError

        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Kaidi Invalid Service Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:42",
                CONF_NAME: "Kaidi Invalid Service Bed",
                CONF_BED_TYPE: BED_TYPE_KAIDI,
                CONF_PROTOCOL_VARIANT: KAIDI_VARIANT_SEAT_1,
                CONF_KAIDI_PRODUCT_ID: 135,
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: True,
                CONF_DISABLE_ANGLE_SENSING: False,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:42",
            entry_id="kaidi_invalid_service_entry",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import device_registry as dr

        device_registry = dr.async_get(hass)
        devices = dr.async_entries_for_config_entry(device_registry, entry.entry_id)
        assert len(devices) == 1
        device_id = devices[0].id

        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                DOMAIN,
                SERVICE_SET_POSITION,
                {
                    "device_id": [device_id],
                    "motor": "head",
                    "position": 50,
                },
                blocking=True,
            )

    async def test_timed_move_service_accepts_box25_lumbar_and_tilt(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """BOX25 timed_move should follow the controller's lumbar and tilt surface."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Sleepy's BOX25 Timed Move Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:32",
                CONF_NAME: "Sleepy's BOX25 Timed Move Bed",
                CONF_BED_TYPE: BED_TYPE_SLEEPYS_BOX25,
                CONF_MOTOR_COUNT: 4,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: False,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:32",
            entry_id="sleepys_box25_timed_move_entry",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import device_registry as dr

        device_registry = dr.async_get(hass)
        devices = dr.async_entries_for_config_entry(device_registry, entry.entry_id)
        assert len(devices) == 1
        device_id = devices[0].id

        controller = hass.data[DOMAIN][entry.entry_id].controller
        controller.move_lumbar_up = AsyncMock()
        controller.move_lumbar_stop = AsyncMock()
        controller.move_tilt_up = AsyncMock()
        controller.move_tilt_stop = AsyncMock()

        await hass.services.async_call(
            DOMAIN,
            SERVICE_TIMED_MOVE,
            {
                "device_id": [device_id],
                "motor": "lumbar",
                "direction": "up",
                "duration_ms": 1000,
            },
            blocking=True,
        )
        await hass.services.async_call(
            DOMAIN,
            SERVICE_TIMED_MOVE,
            {
                "device_id": [device_id],
                "motor": "tilt",
                "direction": "up",
                "duration_ms": 1000,
            },
            blocking=True,
        )

        controller.move_lumbar_up.assert_awaited_once()
        controller.move_lumbar_stop.assert_awaited_once()
        controller.move_tilt_up.assert_awaited_once()
        controller.move_tilt_stop.assert_awaited_once()

    async def test_timed_move_service_accepts_leggett_okin_pillow(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """CU170 timed_move should accept its exposed pillow actuator."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Leggett Okin Timed Move Bed",
            data={
                CONF_ADDRESS: "AA:BB:CC:DD:EE:33",
                CONF_NAME: "Leggett Okin Timed Move Bed",
                CONF_BED_TYPE: BED_TYPE_LEGGETT_OKIN,
                CONF_MOTOR_COUNT: 4,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id="AA:BB:CC:DD:EE:33",
            entry_id="leggett_okin_timed_move_entry",
        )
        entry.add_to_hass(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import device_registry as dr

        device_registry = dr.async_get(hass)
        devices = dr.async_entries_for_config_entry(device_registry, entry.entry_id)
        assert len(devices) == 1
        device_id = devices[0].id

        controller = hass.data[DOMAIN][entry.entry_id].controller
        # Prodigy CE motors are concurrent (#516), so the move joins the stream.
        controller.write_stream_tick = AsyncMock()
        controller.release_stream = AsyncMock()

        await hass.services.async_call(
            DOMAIN,
            SERVICE_TIMED_MOVE,
            {
                "device_id": [device_id],
                "motor": "pillow",
                "direction": "up",
                "duration_ms": 200,
            },
            blocking=True,
        )

        (members,) = controller.write_stream_tick.await_args_list[0].args
        assert [(member.motor, member.action) for member in members] == [("pillow", "up")]
        controller.release_stream.assert_awaited_once()
