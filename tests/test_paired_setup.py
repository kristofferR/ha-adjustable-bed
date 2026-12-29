"""Integration tests for setting up a paired (Dual Bed 4.0) entry."""

from __future__ import annotations

import asyncio
from copy import copy
from types import SimpleNamespace
from typing import Any
from unittest.mock import ANY, AsyncMock, MagicMock, patch

import pytest
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.auth.models import Group
from homeassistant.auth.permissions.const import CAT_ENTITIES, POLICY_CONTROL
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import Context, HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.exceptions import ConfigEntryNotReady, ServiceValidationError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import label_registry as lr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import (
    _async_ensure_paired_device_registry,
    _async_release_absorbed_singles,
    _async_setup_paired_entry,
    _async_update_listener,
    _build_paired_children,
    _make_child_persist_cb,
    _maybe_create_pairing_issue_for,
    async_unpair_entry,
    paired_topology,
)
from custom_components.adjustable_bed.beds.lifecycle import CapabilitySnapshotPolicy
from custom_components.adjustable_bed.const import (
    BED_TYPE_AIRELOOM_ADAPT,
    BED_TYPE_AMADA,
    BED_TYPE_AUTO_PILOT_2,
    BED_TYPE_BEDTECH,
    BED_TYPE_DAUPHIN,
    BED_TYPE_ESHINE_OKIN,
    BED_TYPE_KAIDI,
    BED_TYPE_KEESON,
    BED_TYPE_LEGGETT_GEN2,
    BED_TYPE_LEGGETT_LP_LEGACY,
    BED_TYPE_LEGGETT_OKIN,
    BED_TYPE_LEGGETT_PLATT,
    BED_TYPE_LEGGETT_WILINKE,
    BED_TYPE_LINAK,
    BED_TYPE_LOGICDATA_APP,
    BED_TYPE_MOTION_BED,
    BED_TYPE_NORDIC_ERGO,
    BED_TYPE_OCTO,
    BED_TYPE_OKIN_REMOTE_BTS,
    BED_TYPE_QMS_TRIMIX,
    BED_TYPE_QPLUS_APP,
    BED_TYPE_RICHMAT,
    BED_TYPE_RIZE_AVIADA,
    BED_TYPE_SLEEPYS_BOX25,
    BED_TYPE_SLEEPYS_ELITE_APP,
    BED_TYPE_SOLACE,
    BED_TYPE_VIBRADORM,
    BED_TYPE_VIBRADORM_APP,
    BED_TYPE_VMATBASIC,
    BED_TYPE_ZERO_G,
    BEYOND_SLEEP_BED_TYPES,
    CONF_AUTO_PILOT_LAYOUT,
    CONF_BED_TYPE,
    CONF_BEYOND_SLEEP_RECEIVER,
    CONF_BLE_BOND_ESTABLISHED,
    CONF_BLE_DEVICE_NAME,
    CONF_CONNECTION_MODE,
    CONF_DISABLE_ANGLE_SENSING,
    CONF_HAS_MASSAGE,
    CONF_KAIDI_RESOLVED_VARIANT,
    CONF_LOGICDATA_APP_FAMILY,
    CONF_LOGICDATA_APP_LAYOUT,
    CONF_LOGICDATA_APP_PROFILE,
    CONF_LOGICDATA_APP_TRANSPORT,
    CONF_LP_LEGACY_MODE,
    CONF_LP_LEGACY_MODEL,
    CONF_LP_LEGACY_WRITE_UUID,
    CONF_MOTOR_COUNT,
    CONF_MOTOR_PULSE_COUNT,
    CONF_OCTO_MOTOR_COUNT_OVERRIDE,
    CONF_OKIN_GATEWAY_RECEIVER,
    CONF_OKIN_REMOTE_BTS_RECEIVER,
    CONF_PAIR_CHILDREN,
    CONF_PAIR_ID,
    CONF_PAIR_MEMBER_ADDRESSES,
    CONF_PAIR_MODE,
    CONF_PREFERRED_ADAPTER,
    CONF_PRODUCT_TYPE,
    CONF_PROFILE_ID,
    CONF_PROFILE_MIGRATION,
    CONF_PROTOCOL_VARIANT,
    CONF_QMS_TRIMIX_RECEIVER,
    CONF_RIZE_AVIADA_RECEIVER,
    CONF_SIDE,
    CONF_SLEEPYS_ELITE_SELECTOR,
    CONF_VIBRADORM_APP_PROFILE,
    CONF_VIBRADORM_CONTROL_TYPE,
    CONF_VMATBASIC_PROFILE,
    CONNECTION_MODE_IDLE,
    DOMAIN,
    ESHINE_OKIN_PROFILES,
    IFLEX_RECEIVER_KEYS,
    KAIDI_VARIANT_SEAT_1,
    KAIDI_VARIANT_SEAT_1_2,
    LEGGETT_VARIANT_GEN2,
    LEGGETT_VARIANT_MLRM,
    LEGGETT_VARIANT_OKIN,
    LINAK_VARIANT_PERFORMANCE,
    OCTO_VARIANT_STAR2,
    OFFLINE_CAPABILITY_SAFE_BED_TYPES,
    OKIN_GATEWAY_APP_TYPES,
    PAIR_CONNECTION_MODE_AUTO,
    PAIR_CONNECTION_MODE_CONCURRENT,
    PAIR_CONNECTION_MODE_SEQUENTIAL,
    PAIR_MODE_SEPARATE_ADDRESS,
    PAIR_MODE_SINGLE_ADDRESS,
    PAIR_SIDES,
    QPLUS_VARIANT_BOTH,
    SIDE_BOTH,
    SIDE_LEFT,
    SIDE_RIGHT,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.paired_coordinator import (
    PairedBedCoordinator,
    SingleAddressPairedCoordinator,
)
from custom_components.adjustable_bed.paired_registry import (
    _device_for_entry_and_identifier,
    async_has_side_controller_entities,
)
from custom_components.adjustable_bed.pairing import (
    KEY_ABSORBED_ENTRY_ID,
    effective_child_data,
    get_child,
    inheritable_child_fields,
    is_paired,
    octo_snapshot_from_descriptor,
    pair_member_addresses,
    with_updated_child,
)
from custom_components.adjustable_bed.pairing_candidates import (
    CONF_PAIR_SELECTION,
    decode_pair_selection,
    encode_pair_selection,
)
from custom_components.adjustable_bed.profile_id import resolve_profile_id
from custom_components.adjustable_bed.profile_recommendations import _watches
from tests.error_helpers import raises_key
from tests.pair_mode import CONF_PAIR_CONNECTION_MODE

LEFT_ADDR = "AA:BB:CC:DD:EE:01"
RIGHT_ADDR = "AA:BB:CC:DD:EE:02"
PAIR_ID = "pair_test123456"

LINAK_ADVANCED_SNAPSHOT = {
    "profile": "bed_control",
    "model_variant": "advanced",
    "actuator_mask": 0xC0,
    "timer_supported": False,
    "discovery_complete": True,
}


def _linak_capabilities(*, motor_count: int = 2) -> dict:
    """Return the persisted layout and live-discovered Linak snapshot."""
    motor_keys = ["back", "legs"] if motor_count == 2 else ["back", "legs", "head"]
    return {
        "motor_count": motor_count,
        "motor_keys": motor_keys,
        "linak": dict(LINAK_ADVANCED_SNAPSHOT),
    }


def _child(side: str, address: str) -> dict:
    return {
        CONF_SIDE: side,
        CONF_ADDRESS: address,
        CONF_NAME: side.capitalize(),
        CONF_BED_TYPE: BED_TYPE_LINAK,
        CONF_MOTOR_COUNT: 2,
        CONF_DISABLE_ANGLE_SENSING: True,
        CONF_PREFERRED_ADAPTER: "auto",
        "capabilities": _linak_capabilities(),
    }


def _paired_entry_data() -> dict:
    return {
        CONF_PAIR_ID: PAIR_ID,
        CONF_PAIR_MODE: PAIR_MODE_SEPARATE_ADDRESS,
        CONF_BED_TYPE: BED_TYPE_LINAK,
        CONF_NAME: "Master Bed",
        CONF_PREFERRED_ADAPTER: "auto",
        CONF_PAIR_MEMBER_ADDRESSES: [LEFT_ADDR, RIGHT_ADDR],
        CONF_PAIR_CHILDREN: [
            _child(SIDE_LEFT, LEFT_ADDR),
            _child(SIDE_RIGHT, RIGHT_ADDR),
        ],
    }


def _paired_entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Master Bed",
        data=_paired_entry_data(),
        unique_id=PAIR_ID,
        entry_id="paired_test_entry",
        version=4,
    )
    entry.add_to_hass(hass)
    return entry


def _record_bond(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Record a bond on one side, so the entry offers to remove it."""
    data = {**entry.data, CONF_PAIR_CHILDREN: [dict(child) for child in entry.data[CONF_PAIR_CHILDREN]]}
    data[CONF_PAIR_CHILDREN][0][CONF_BLE_BOND_ESTABLISHED] = True
    hass.config_entries.async_update_entry(entry, data=data)


class TestPairedSetup:
    async def test_persisted_capabilities_are_primed_before_live_pair_connect(
        self, hass: HomeAssistant
    ) -> None:
        """An incomplete live discovery must retain the saved fallback."""
        entry = _paired_entry(hass)
        primed: set[str] = set()

        async def prime(child: AdjustableBedCoordinator) -> None:
            primed.add(child.address)

        async def connect(_coordinator) -> bool:
            assert primed == {LEFT_ADDR, RIGHT_ADDR}
            return False

        with (
            patch.object(
                AdjustableBedCoordinator,
                "async_prime_offline_controller",
                prime,
            ),
            patch.object(PairedBedCoordinator, "async_connect", connect),
            pytest.raises(ConfigEntryNotReady, match="No side"),
        ):
            await _async_setup_paired_entry(hass, entry)

    async def test_capability_side_retries_before_registry_ownership_moves(
        self, hass: HomeAssistant
    ) -> None:
        """A failed first connect can recover before capability validation."""
        from unittest.mock import MagicMock

        from custom_components.adjustable_bed.beds.sleepys.box25 import SleepysBox25Controller

        data = _paired_entry_data()
        data[CONF_BED_TYPE] = BED_TYPE_SLEEPYS_BOX25
        for descriptor in data[CONF_PAIR_CHILDREN]:
            descriptor[CONF_BED_TYPE] = BED_TYPE_SLEEPYS_BOX25
            descriptor.pop("capabilities", None)
        entry = MockConfigEntry(
            domain=DOMAIN,
            data=data,
            unique_id=PAIR_ID,
            entry_id="capability_retry_pair",
            version=4,
        )
        entry.add_to_hass(hass)
        hass.data.setdefault(DOMAIN, {})
        er.async_get(hass).async_get_or_create(
            "select",
            DOMAIN,
            f"{LEFT_ADDR}_massage_timer",
            config_entry=entry,
        )
        attempts: dict[str, int] = {LEFT_ADDR: 0, RIGHT_ADDR: 0}

        async def connect(child: AdjustableBedCoordinator) -> bool:
            attempts[child.address] += 1
            if child.address == LEFT_ADDR and attempts[child.address] == 1:
                return False
            child._client = MagicMock(is_connected=True)
            child._controller = SleepysBox25Controller(child)
            return True

        with (
            patch.object(AdjustableBedCoordinator, "async_connect", connect),
            patch.object(AdjustableBedCoordinator, "_schedule_position_hydration"),
            patch.object(hass.config_entries, "async_forward_entry_setups", new_callable=AsyncMock),
        ):
            await _async_setup_paired_entry(hass, entry)

        assert attempts == {LEFT_ADDR: 2, RIGHT_ADDR: 1}
        hass.data[DOMAIN].pop(entry.entry_id, None)

    async def test_retained_original_controls_require_capabilities_before_retry(
        self, hass: HomeAssistant
    ) -> None:
        """A rolled-back side is validated before its next absorption attempt."""
        retained = MockConfigEntry(
            domain=DOMAIN,
            data={CONF_ADDRESS: LEFT_ADDR, CONF_BED_TYPE: BED_TYPE_SLEEPYS_BOX25},
            entry_id="retained_left",
        )
        retained.add_to_hass(hass)
        data = _paired_entry_data()
        data[CONF_PAIR_CHILDREN][0][KEY_ABSORBED_ENTRY_ID] = retained.entry_id
        data[CONF_PAIR_CHILDREN][1][KEY_ABSORBED_ENTRY_ID] = "already_absorbed_right"
        pair = MockConfigEntry(
            domain=DOMAIN,
            data=data,
            unique_id=PAIR_ID,
            entry_id="partial_pair",
            version=4,
        )
        pair.add_to_hass(hass)
        er.async_get(hass).async_get_or_create(
            "select",
            DOMAIN,
            f"{LEFT_ADDR}_massage_timer",
            config_entry=retained,
        )

        assert async_has_side_controller_entities(hass, pair, LEFT_ADDR)

    async def test_pair_setup_clears_pending_member_discoveries(
        self,
        hass: HomeAssistant,
        mock_bluetooth_service_info,
        mock_coordinator_connected,
        enable_custom_integrations,
    ) -> None:
        """Existing discovery cards disappear when their addresses join a pair."""
        flows = {}
        for address in (LEFT_ADDR, RIGHT_ADDR, "AA:BB:CC:DD:EE:03"):
            info = copy(mock_bluetooth_service_info)
            info.address = address.lower()
            result = await hass.config_entries.flow.async_init(
                DOMAIN, context={"source": config_entries.SOURCE_BLUETOOTH}, data=info
            )
            assert result["type"] == FlowResultType.FORM
            flows[address] = result["flow_id"]

        entry = _paired_entry(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert entry.state == ConfigEntryState.LOADED
        remaining = {
            flow["flow_id"] for flow in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
        }
        assert remaining == {flows["AA:BB:CC:DD:EE:03"]}

    @pytest.mark.parametrize("address", [LEFT_ADDR, RIGHT_ADDR])
    async def test_pending_discovery_rechecks_pair_membership(
        self,
        hass: HomeAssistant,
        mock_bluetooth_service_info,
        enable_custom_integrations,
        address: str,
    ) -> None:
        """A discovery opened before pairing must not offer a duplicate afterward."""
        info = copy(mock_bluetooth_service_info)
        info.address = address.lower()
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_BLUETOOTH}, data=info
        )
        assert result["type"] == FlowResultType.FORM
        _paired_entry(hass)

        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})

        assert result["type"] == FlowResultType.ABORT
        assert result["reason"] == "already_configured"

    @pytest.mark.parametrize("address", [LEFT_ADDR, RIGHT_ADDR])
    async def test_new_discovery_rejects_pair_members(
        self,
        hass: HomeAssistant,
        mock_bluetooth_service_info,
        enable_custom_integrations,
        address: str,
    ) -> None:
        """Both sides stay suppressed on fresh Bluetooth discovery."""
        _paired_entry(hass)
        info = copy(mock_bluetooth_service_info)
        info.address = address.lower()

        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_BLUETOOTH}, data=info
        )

        assert result["type"] == FlowResultType.ABORT
        assert result["reason"] == "already_configured"

    @pytest.mark.parametrize(
        ("resolved_variant", "offers_pairing"),
        [
            (KAIDI_VARIANT_SEAT_1_2, True),
            (KAIDI_VARIANT_SEAT_1, False),
        ],
    )
    async def test_kaidi_pair_menu_requires_dual_lane_variant(
        self,
        hass: HomeAssistant,
        enable_custom_integrations,
        resolved_variant: str,
        offers_pairing: bool,
    ) -> None:
        """Only an auto-resolved Kaidi Seat 1+2 entry can enter Phase 3."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Kaidi",
            data={
                CONF_ADDRESS: LEFT_ADDR,
                CONF_NAME: "Kaidi",
                CONF_BED_TYPE: BED_TYPE_KAIDI,
                CONF_PROTOCOL_VARIANT: "auto",
                CONF_KAIDI_RESOLVED_VARIANT: resolved_variant,
            },
            unique_id=LEFT_ADDR,
        )
        entry.add_to_hass(hass)

        result = await hass.config_entries.options.async_init(entry.entry_id)

        # The options flow always opens on a menu, so a bed that cannot pair its
        # sides is proven by the absence of the entry, not by skipping the menu.
        assert result["type"] == FlowResultType.MENU
        # A Kaidi bed never pairs, so it has no bond to remove.
        expected = {"settings"}
        if offers_pairing:
            expected.add("pair_sides")
        assert set(result["menu_options"]) == expected

    async def test_single_address_pair_enable_and_revert_in_place(
        self,
        hass: HomeAssistant,
        mock_bleak_client,
        mock_coordinator_connected,
        mock_establish_connection,
        enable_custom_integrations,
    ):
        """Phase 3 keeps the entry/MAC and reversibly adds logical side entities."""
        from custom_components.adjustable_bed.beds.keeson.layout_app import FFE4, FFE9

        class Gatt:
            def __init__(self, **fields) -> None:
                self.__dict__.update(fields)

        write = Gatt(uuid=FFE9, properties=("write",), handle=1, descriptors=[])
        notify = Gatt(uuid=FFE4, properties=("notify",), handle=2, descriptors=[])
        mock_bleak_client.services = [Gatt(uuid="ffe5", characteristics=[write, notify])]
        original_data = {
            CONF_ADDRESS: LEFT_ADDR,
            CONF_NAME: "Q-Plus One Address",
            CONF_BED_TYPE: BED_TYPE_QPLUS_APP,
            CONF_PRODUCT_TYPE: "H",
            CONF_PROTOCOL_VARIANT: QPLUS_VARIANT_BOTH,
            CONF_MOTOR_COUNT: 2,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PREFERRED_ADAPTER: "auto",
        }
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Q-Plus One Address",
            data=original_data,
            unique_id=LEFT_ADDR,
            entry_id="single_address_qplus",
            version=4,
        )
        entry.add_to_hass(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        result = await hass.config_entries.options.async_init(entry.entry_id)
        assert result["type"] == FlowResultType.MENU
        assert set(result["menu_options"]) == {"settings", "pair_sides"}
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "pair_sides"}
        )
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"confirm": True}
        )
        assert result["type"] == FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()

        assert entry.entry_id == "single_address_qplus"
        assert entry.unique_id == LEFT_ADDR
        assert entry.data[CONF_PAIR_MODE] == PAIR_MODE_SINGLE_ADDRESS
        paired = hass.data[DOMAIN][entry.entry_id]
        assert isinstance(paired, SingleAddressPairedCoordinator)
        # Each side reports its own stored profile id, not the shared entry's.
        from custom_components.adjustable_bed.diagnostics import (
            async_get_config_entry_diagnostics,
        )

        diagnostics = await async_get_config_entry_diagnostics(hass, entry)
        assert {side: data["profile_id"] for side, data in diagnostics["sides"].items()} == {
            "left": "qplus_app:side_a",
            "right": "qplus_app:side_b",
        }
        observers = list(_watches(hass).values())
        assert len(observers) == 1
        assert observers[0].side is None
        assert observers[0].coordinator is paired._single_inner
        rows = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        assert any(row.unique_id.endswith("_left") for row in rows)
        assert any(row.unique_id.endswith("_right") for row in rows)
        assert any(row.unique_id.endswith("_both") for row in rows)

        device = _device_for_entry_and_identifier(
            dr.async_get(hass), entry.entry_id, (DOMAIN, LEFT_ADDR)
        )
        assert device is not None
        mock_bleak_client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            DOMAIN,
            "stop_all",
            {"device_id": [device.id]},
            blocking=True,
        )
        # Targeting the one physical device with no side must mean native both,
        # not the first logical side that happens to share its MAC.
        packet = mock_bleak_client.write_gatt_char.await_args.args[1]
        assert packet[0] == 0xE5

        # Reject unconfirmed Reset on a cold link before even its startup release.
        for _ in range(2):
            await paired.async_disconnect(reason="idle_timeout")
            assert not paired.is_connected
            mock_establish_connection.reset_mock()
            mock_bleak_client.write_gatt_char.reset_mock()
            for side in (SIDE_LEFT, SIDE_RIGHT, SIDE_BOTH):
                with raises_key("button_confirmation_required", ServiceValidationError):
                    await hass.services.async_call(
                        DOMAIN, "hold_control",
                        {"device_id": device.id, CONF_SIDE: side, "control": "reset", "duration": 0.1},
                        blocking=True,
                    )
            mock_establish_connection.assert_not_awaited()
            mock_bleak_client.write_gatt_char.assert_not_awaited()
            # A normal side command still reconnects and releases on the same side.
            await hass.services.async_call(
                DOMAIN, "hold_control",
                {"device_id": device.id, CONF_SIDE: SIDE_LEFT, "control": "head_up", "duration": 0.1},
                blocking=True,
            )
            mock_establish_connection.assert_awaited_once()
            assert [call.args[1].hex() for call in mock_bleak_client.write_gatt_char.await_args_list] == [
                "e5fe160000000006", "e6fe16010000000103", "e6fe16000000000104",
            ]

        await async_unpair_entry(hass, entry)
        await hass.async_block_till_done()

        # Only the schema 5 profile id and migration record were added, and the
        # connection 4.x ran this entry with, which it had not saved.
        restored = dict(entry.data)
        assert restored.pop(CONF_PROFILE_ID) == resolve_profile_id(original_data)
        assert restored.pop(CONF_PROFILE_MIGRATION)["from_version"] == 4
        assert restored.pop(CONF_CONNECTION_MODE) == CONNECTION_MODE_IDLE
        assert restored == original_data
        assert entry.unique_id == LEFT_ADDR
        assert not is_paired(entry.data)
        rows = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        assert not any(
            row.unique_id.endswith(("_left", "_right", "_both"))
            for row in rows
            if row.unique_id not in entry.data.get("single_address_origin_entity_unique_ids", [])
        )

    async def test_paired_entry_loads_with_both_sides(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """A paired entry sets up as one device with a PairedBedCoordinator."""
        entry = _paired_entry(hass)

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert entry.state == ConfigEntryState.LOADED
        coordinator = hass.data[DOMAIN][entry.entry_id]
        assert isinstance(coordinator, PairedBedCoordinator)
        assert set(coordinator.sides) == {SIDE_LEFT, SIDE_RIGHT}
        observers = list(_watches(hass).values())
        assert {watch.side for watch in observers} == {SIDE_LEFT, SIDE_RIGHT}
        assert {watch.coordinator.address for watch in observers} == {LEFT_ADDR, RIGHT_ADDR}

    @pytest.mark.parametrize(
        ("connection_mode", "lose_release"),
        [
            (PAIR_CONNECTION_MODE_CONCURRENT, False),
            (PAIR_CONNECTION_MODE_SEQUENTIAL, False),
            (PAIR_CONNECTION_MODE_SEQUENTIAL, True),
        ],
    )
    async def test_qplus_reset_both_preserves_the_registered_entity_and_requires_confirmation(
        self,
        hass: HomeAssistant,
        mock_establish_connection,
        mock_async_ble_device_from_address,
        enable_custom_integrations,
        monkeypatch: pytest.MonkeyPatch,
        connection_mode: str,
        lose_release: bool,
    ) -> None:
        from custom_components.adjustable_bed.beds.keeson.layout_app import FFE4, FFE9
        from custom_components.adjustable_bed.beds.qplus_app import QPlusAppController
        from custom_components.adjustable_bed.errors import BedNotConnectedError
        from custom_components.adjustable_bed.paired_topology import PairedSideError
        from custom_components.adjustable_bed.runtime_data import entry_runtime

        if not lose_release:
            monkeypatch.setattr(QPlusAppController, "_wait", AsyncMock(return_value=False))
        data = {
            **_paired_entry_data(),
            CONF_BED_TYPE: BED_TYPE_QPLUS_APP,
            CONF_PAIR_CONNECTION_MODE: connection_mode,
        }
        clients = {}
        for descriptor, variant in zip(data[CONF_PAIR_CHILDREN], ("side_a", "side_b"), strict=True):
            descriptor.update({
                CONF_BED_TYPE: BED_TYPE_QPLUS_APP,
                CONF_PRODUCT_TYPE: "M2",
                CONF_PROTOCOL_VARIANT: variant,
                CONF_MOTOR_PULSE_COUNT: 1,
            })
            del descriptor["capabilities"]
            address = descriptor[CONF_ADDRESS]
            write = SimpleNamespace(uuid=FFE9, properties=("write",), handle=1, descriptors=[])
            notify = SimpleNamespace(uuid=FFE4, properties=("notify",), handle=2, descriptors=[])
            clients[address] = SimpleNamespace(
                address=address,
                is_connected=True,
                services=[SimpleNamespace(uuid="ffe5", characteristics=[write, notify])],
                start_notify=AsyncMock(),
                stop_notify=AsyncMock(),
                write_gatt_char=AsyncMock(),
                disconnect=AsyncMock(),
            )

        def connect(_client_class, device, *_args, disconnected_callback, **_kwargs):
            client = clients[device.address]
            client.is_connected = True
            client.disconnected_callback = disconnected_callback
            return client

        for client in clients.values():
            client.disconnect.side_effect = lambda client=client: setattr(client, "is_connected", False)
        mock_async_ble_device_from_address.side_effect = lambda _hass, address, **_kwargs: (
            SimpleNamespace(address=address, name="Q-Plus", details={"source": "local"})
        )
        mock_establish_connection.side_effect = connect
        entry = MockConfigEntry(domain=DOMAIN, unique_id=PAIR_ID, data=data, version=5, minor_version=9)
        entry.add_to_hass(hass)
        registry = er.async_get(hass)
        reset = registry.async_get_or_create(
            "button", DOMAIN, f"{PAIR_ID}_reset_both", config_entry=entry,
            suggested_object_id="existing_reset_both", disabled_by=None,
        )
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        pair = entry_runtime(hass, entry.entry_id)
        assert isinstance(pair, PairedBedCoordinator) and pair.connection_mode == connection_mode
        assert reset.entity_id == registry.async_get_entity_id("button", DOMAIN, f"{PAIR_ID}_reset_both")
        state = hass.states.get(reset.entity_id)
        assert state is not None and state.attributes["requires_confirmation"] is True
        assert "held_control" not in state.attributes
        device = _device_for_entry_and_identifier(dr.async_get(hass), entry.entry_id, (DOMAIN, PAIR_ID))
        assert device is not None
        for client in clients.values():
            client.write_gatt_char.reset_mock()

        with raises_key("button_confirmation_required", ServiceValidationError):
            await hass.services.async_call("button", "press", {"entity_id": reset.entity_id}, blocking=True)
        with pytest.raises(vol.Invalid, match="confirmed"):
            await hass.services.async_call(
                DOMAIN, "press_confirmed", {"entity_id": reset.entity_id, "confirmed": False}, blocking=True,
            )
        for side in (SIDE_LEFT, SIDE_RIGHT, SIDE_BOTH):
            expected = (
                "hold_needs_concurrent"
                if side == SIDE_BOTH and connection_mode == PAIR_CONNECTION_MODE_SEQUENTIAL
                else "button_confirmation_required"
            )
            with raises_key(expected, ServiceValidationError):
                await hass.services.async_call(
                    DOMAIN, "hold_control",
                    {"device_id": device.id, CONF_SIDE: side, "control": "reset", "duration": 1},
                    blocking=True,
                )
        for client in clients.values():
            client.write_gatt_char.assert_not_awaited()

        async def confirmed_press() -> None:
            await hass.services.async_call(
                DOMAIN, "press_confirmed", {"entity_id": reset.entity_id, "confirmed": True}, blocking=True,
            )

        if lose_release:
            left = clients[LEFT_ADDR]
            reset_frame = bytes.fromhex("e6fe160010000801ec")

            async def drop_after_reset(_characteristic, frame, *, response):
                if frame == reset_frame:
                    left.is_connected = False
                    left.disconnected_callback(left)

            left.write_gatt_char.side_effect = drop_after_reset
            with pytest.raises(PairedSideError) as error:
                await confirmed_press()
            failure = error.value.side_errors[SIDE_LEFT]
            assert isinstance(failure, BedNotConnectedError)
            assert failure.translation_key == "bed_lost_during_movement"
            assert [call.args[1] for call in left.write_gatt_char.await_args_list] == [
                bytes.fromhex("e6fe16000000000104"), reset_frame,
            ]
            clients[RIGHT_ADDR].write_gatt_char.assert_not_awaited()
            return

        await confirmed_press()
        for address, start, release in (
            (LEFT_ADDR, "e6fe160010000801ec", "e6fe16000000000104"),
            (RIGHT_ADDR, "e6fe160010000802eb", "e6fe16000000000203"),
        ):
            packets = [call.args[1].hex() for call in clients[address].write_gatt_char.await_args_list]
            assert packets in ([start, release], [release, start, release])

    async def test_dauphin_duo_combined_motor_buttons_have_localized_names(
        self,
        hass: HomeAssistant,
        mock_establish_connection,
        mock_async_ble_device_from_address,
        enable_custom_integrations,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from types import SimpleNamespace

        from custom_components.adjustable_bed.profiles import dauphin
        from tests.test_dauphin import _client

        monkeypatch.setattr(dauphin, "CLOCK_DELAY_MS", 0)
        data = _paired_entry_data()
        data[CONF_BED_TYPE] = BED_TYPE_DAUPHIN
        clients = {}
        for child in data[CONF_PAIR_CHILDREN]:
            child.update({
                CONF_BED_TYPE: BED_TYPE_DAUPHIN,
                CONF_PROTOCOL_VARIANT: "p1",
                CONF_PRODUCT_TYPE: "duo",
                CONF_MOTOR_COUNT: 5,
            })
            del child["capabilities"]
            client = _client()
            client.address = child[CONF_ADDRESS]
            clients[client.address] = client

        mock_async_ble_device_from_address.side_effect = lambda _hass, address, **_kwargs: (
            SimpleNamespace(address=address, name="SmartBed", details={"source": "local"})
        )
        mock_establish_connection.side_effect = (
            lambda _client_class, device, *_args, **_kwargs: clients[device.address]
        )
        entry = MockConfigEntry(domain=DOMAIN, unique_id=PAIR_ID, data=data, version=4)
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        buttons = {
            entity.unique_id: entity
            for entity in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
            if entity.domain == "button"
        }
        for motor, name in (
            ("both_heads", "Both heads"),
            ("left_tilt", "Left tilt"),
            ("right_tilt", "Right tilt"),
            ("both_tilts", "Both tilts"),
        ):
            for direction in ("up", "down"):
                key = f"{motor}_{direction}"
                entity = buttons[f"{PAIR_ID}_{key}_both"]
                assert entity.translation_key == key
                assert entity.original_name == f"{name} {direction}"

    async def test_splitting_a_bed_is_not_removing_its_bluetooth_bond(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Two separate features both wanted an options step called "unpair".

        Splitting a combined bed and removing a Bluetooth bond are unrelated and
        both destructive, so they must stay distinct handlers: defining them
        under one name would silently shadow whichever came first.
        """
        from custom_components.adjustable_bed.config_flow import AdjustableBedOptionsFlow

        assert (
            AdjustableBedOptionsFlow.async_step_unpair
            is not AdjustableBedOptionsFlow.async_step_remove_bond
        )

        entry = _paired_entry(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        menu = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            menu["flow_id"], {"next_step_id": "unpair"}
        )

        # The split confirmation asks for a checkbox; the bond confirmation
        # takes no input and names the adapter the bond sits on instead.
        assert result["step_id"] == "unpair"
        assert [str(key) for key in result["data_schema"].schema] == ["confirm"]
        assert not result.get("description_placeholders")

    async def test_options_flow_exposes_confirmed_unpair(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """A paired entry exposes unpair and runs it after the flow closes."""
        entry = _paired_entry(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        result = await hass.config_entries.options.async_init(entry.entry_id)
        assert result["type"] == FlowResultType.MENU
        assert set(result["menu_options"]) == {
            "settings",
            "left_settings",
            "right_settings",
            "swap_sides",
            "unpair",
        }

        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": "unpair"}
        )
        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "unpair"

        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"confirm": True}
        )
        assert result["type"] == FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()

        assert hass.config_entries.async_get_entry(entry.entry_id) is None
        restored = hass.config_entries.async_entries(DOMAIN)
        assert len(restored) == 2
        assert {candidate.data[CONF_ADDRESS] for candidate in restored} == {
            LEFT_ADDR,
            RIGHT_ADDR,
        }

    async def test_combined_bed_selects_a_side_before_bond_removal(
        self,
        hass: HomeAssistant,
        enable_custom_integrations,
    ) -> None:
        """A combined parent never guesses which child address the action means."""
        entry = _paired_entry(hass)
        _record_bond(hass, entry)

        menu = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            menu["flow_id"],
            {"next_step_id": "remove_bond"},
        )

        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "remove_bond_side"
        side_field = next(iter(result["data_schema"].schema))
        choices = result["data_schema"].schema[side_field].container
        assert set(choices) == {SIDE_LEFT, SIDE_RIGHT}
        assert LEFT_ADDR in choices[SIDE_LEFT]
        assert RIGHT_ADDR in choices[SIDE_RIGHT]

    async def test_bond_removal_refuses_a_pair_without_resolvable_sides(
        self,
        hass: HomeAssistant,
        enable_custom_integrations,
    ) -> None:
        """Malformed child data must abort instead of rendering an empty selector."""
        data = _paired_entry_data()
        data[CONF_PAIR_CHILDREN] = [
            {
                CONF_SIDE: "middle",
                CONF_ADDRESS: LEFT_ADDR,
                CONF_NAME: "Unknown side",
                CONF_BED_TYPE: BED_TYPE_LINAK,
            }
        ]
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Malformed pair",
            data=data,
            unique_id=PAIR_ID,
            entry_id="malformed_pair_bond_removal",
            version=4,
        )
        entry.add_to_hass(hass)
        _record_bond(hass, entry)

        menu = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            menu["flow_id"],
            {"next_step_id": "remove_bond"},
        )

        assert result["type"] == FlowResultType.ABORT
        assert result["reason"] == "remove_bond_ambiguous"

    async def test_bond_removal_refuses_children_with_one_shared_address(
        self,
        hass: HomeAssistant,
        enable_custom_integrations,
    ) -> None:
        """One host bond cannot safely be removed for only one child."""
        data = _paired_entry_data()
        data[CONF_PAIR_CHILDREN][1][CONF_ADDRESS] = LEFT_ADDR.lower()
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Ambiguous pair",
            data=data,
            unique_id=PAIR_ID,
            entry_id="ambiguous_pair_bond_removal",
            version=4,
        )
        entry.add_to_hass(hass)
        _record_bond(hass, entry)

        menu = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            menu["flow_id"],
            {"next_step_id": "remove_bond"},
        )

        assert result["type"] == FlowResultType.ABORT
        assert result["reason"] == "remove_bond_ambiguous"

    @pytest.mark.parametrize("invalid_address", [None, 123, "", "   "])
    async def test_bond_removal_refuses_child_without_usable_address(
        self,
        hass: HomeAssistant,
        enable_custom_integrations,
        invalid_address: object,
    ) -> None:
        """Bond removal must not select a child whose address cannot be queried."""
        data = _paired_entry_data()
        data[CONF_PAIR_CHILDREN] = [data[CONF_PAIR_CHILDREN][0]]
        data[CONF_PAIR_CHILDREN][0][CONF_ADDRESS] = invalid_address
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Malformed pair",
            data=data,
            unique_id=PAIR_ID,
            entry_id="malformed_pair_address_bond_removal",
            version=4,
        )
        entry.add_to_hass(hass)
        _record_bond(hass, entry)

        menu = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            menu["flow_id"],
            {"next_step_id": "remove_bond"},
        )

        assert result["type"] == FlowResultType.ABORT
        assert result["reason"] == "remove_bond_ambiguous"

    async def test_bond_removal_auto_selects_the_only_child(
        self,
        hass: HomeAssistant,
        enable_custom_integrations,
    ) -> None:
        """A one-child descriptor does not render a one-option selector."""
        from custom_components.adjustable_bed.config_flow import (
            AdjustableBedOptionsFlow,
        )

        data = _paired_entry_data()
        data[CONF_PAIR_CHILDREN] = [data[CONF_PAIR_CHILDREN][0]]
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Partial pair",
            data=data,
            unique_id=PAIR_ID,
            entry_id="partial_pair_bond_removal",
            version=4,
        )
        entry.add_to_hass(hass)
        _record_bond(hass, entry)
        original_remove_bond = AdjustableBedOptionsFlow.async_step_remove_bond
        selected: list[str | None] = []

        async def stop_after_selection(
            flow: AdjustableBedOptionsFlow,
            user_input: dict[str, Any] | None = None,
        ):
            if flow._bond_removal_side is None:
                return await original_remove_bond(flow, user_input)
            selected.append(flow._bond_removal_side)
            return {"type": FlowResultType.FORM}

        with patch.object(
            AdjustableBedOptionsFlow,
            "async_step_remove_bond",
            new=stop_after_selection,
        ):
            menu = await hass.config_entries.options.async_init(entry.entry_id)
            result = await hass.config_entries.options.async_configure(
                menu["flow_id"],
                {"next_step_id": "remove_bond"},
            )

        assert result["type"] == FlowResultType.FORM
        assert selected == [SIDE_LEFT]

    async def test_unpair_keeps_offline_restored_beds(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Offline sides remain restored and retry setup after the pair is removed."""
        from unittest.mock import patch

        from homeassistant.exceptions import ConfigEntryNotReady

        from custom_components.adjustable_bed.coordinator import (
            AdjustableBedCoordinator,
        )

        entry = _paired_entry(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        async def offline_connect(_coordinator):
            raise ConfigEntryNotReady("bed is offline")

        with patch.object(
            AdjustableBedCoordinator,
            "async_connect",
            new=offline_connect,
        ):
            restored = await async_unpair_entry(hass, entry)

        assert hass.config_entries.async_get_entry(entry.entry_id) is None
        assert {candidate.data[CONF_ADDRESS] for candidate in restored} == {
            LEFT_ADDR,
            RIGHT_ADDR,
        }
        assert all(candidate.disabled_by is None for candidate in restored)
        assert all(candidate.state == ConfigEntryState.SETUP_RETRY for candidate in restored)
        for candidate in restored:
            candidate.async_cancel_retry_setup()

    async def test_unpair_moves_a_first_beta_pair_store_to_each_bed(
        self,
        hass: HomeAssistant,
        hass_storage: dict[str, Any],
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """A pair that has not loaded since the update still hands each bed its estimates."""
        from custom_components.adjustable_bed import position_estimate as pe

        entry = _paired_entry(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        legacy = pe.entry_storage_key(entry.entry_id)
        hass_storage[legacy] = {
            "version": pe.STORAGE_VERSION,
            "key": legacy,
            "data": {
                "beds": {LEFT_ADDR: {"back": {"up_s": 20.0, "down_s": 10.0, "percent": 30.0}}},
                "positions": [
                    {
                        "id": "reading",
                        "name": "Reading",
                        "button": False,
                        "targets": {SIDE_LEFT: {"back": 30.0}},
                    }
                ],
            },
        }

        restored = await async_unpair_entry(hass, entry)
        await hass.async_block_till_done()

        left = next(item for item in restored if item.data[CONF_ADDRESS] == LEFT_ADDR)
        manager = pe.position_estimates(hass, left.entry_id)
        assert manager is not None
        assert manager.beds[LEFT_ADDR].motors["back"].percent == 30.0
        assert [(p.id, p.targets) for p in manager.positions] == [("reading", {"bed": {"back": 30.0}})]
        assert legacy not in hass_storage

    async def test_cancelled_unpair_still_finishes_removing_the_pair(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Past the commit point a cancelled caller leaves no orphaned pair rows."""
        import custom_components.adjustable_bed as integration

        entry = _paired_entry(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        ent_reg = er.async_get(hass)
        assert er.async_entries_for_config_entry(ent_reg, entry.entry_id)
        in_hook = asyncio.Event()
        release = asyncio.Event()
        real_remove = integration.async_remove_entry

        async def slow_remove(hass_: HomeAssistant, removed) -> None:
            in_hook.set()
            await release.wait()
            await real_remove(hass_, removed)

        with patch.object(integration, "async_remove_entry", slow_remove):
            unpair = hass.async_create_task(async_unpair_entry(hass, entry))
            await in_hook.wait()
            # Cancelled twice while the removal is still running.
            for _ in range(2):
                unpair.cancel()
                await asyncio.sleep(0)
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await unpair
        await hass.async_block_till_done()

        assert hass.config_entries.async_get_entry(entry.entry_id) is None
        assert not er.async_entries_for_config_entry(ent_reg, entry.entry_id)

    async def test_unpair_rolls_back_if_second_single_cannot_be_added(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """A partial unpair restores the paired entry and registry ownership."""
        from unittest.mock import patch

        entry = _paired_entry(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        ent_reg = er.async_get(hass)
        row_id = ent_reg.async_get_entity_id("cover", DOMAIN, f"{LEFT_ADDR}_back")
        assert row_id is not None

        real_add = hass.config_entries.async_add
        calls = 0

        async def fail_second(single):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("injected second-side failure")
            await real_add(single)

        with (
            patch.object(hass.config_entries, "async_add", side_effect=fail_second),
            patch(
                "custom_components.adjustable_bed.paired_registry._async_transfer_device_registry_entry"
            ) as transfer_device,
            pytest.raises(RuntimeError, match="injected second-side failure"),
        ):
            await async_unpair_entry(hass, entry)
        await hass.async_block_till_done()

        transfer_device.assert_not_called()
        pair = hass.config_entries.async_get_entry(entry.entry_id)
        assert pair is not None
        assert pair.state == ConfigEntryState.LOADED
        assert len(hass.config_entries.async_entries(DOMAIN)) == 1
        row = ent_reg.async_get(row_id)
        assert row is not None
        assert row.config_entry_id == entry.entry_id
        device = dr.async_get(hass).async_get_child_device_by_identifier(
            (DOMAIN, LEFT_ADDR), entry.entry_id
        )
        assert device is not None
        assert device.config_entry_id == entry.entry_id

    async def test_paired_entry_creates_parent_and_child_devices(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """The synthetic parent device exists with both sides nested via_device."""
        entry = _paired_entry(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        registry = dr.async_get(hass)
        parent = _device_for_entry_and_identifier(registry, entry.entry_id, (DOMAIN, PAIR_ID))
        assert parent is not None

        left = registry.async_get_child_device_by_identifier((DOMAIN, LEFT_ADDR), entry.entry_id)
        right = registry.async_get_child_device_by_identifier((DOMAIN, RIGHT_ADDR), entry.entry_id)
        assert left is not None and right is not None
        assert left.parent_device_id == parent.id
        assert right.parent_device_id == parent.id

    async def test_paired_entry_exposes_per_side_covers_and_combined_stop(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Per-side motor covers + a combined stop button are created."""
        entry = _paired_entry(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        registry = er.async_get(hass)
        entries = [e for e in registry.entities.values() if e.config_entry_id == entry.entry_id]
        covers = [e for e in entries if e.domain == "cover"]
        buttons = [e for e in entries if e.domain == "button"]

        # back + legs per side = 4 covers, one per child address.
        cover_uids = {e.unique_id for e in covers}
        assert f"{LEFT_ADDR}_back" in cover_uids
        assert f"{LEFT_ADDR}_legs" in cover_uids
        assert f"{RIGHT_ADDR}_back" in cover_uids
        assert f"{RIGHT_ADDR}_legs" in cover_uids

        # combined controls on the parent: stop + 'both' movement/preset buttons.
        both_uids = {e.unique_id for e in buttons if e.unique_id.endswith("_both")}
        assert f"{PAIR_ID}_stop_both" in both_uids
        assert both_uids - {f"{PAIR_ID}_stop_both"}, (
            "expected combined movement/preset buttons on the parent"
        )
        # A cover-based pair (Linak) has no combined cover, so the parent gets
        # per-motor "both sides" up/down motion buttons instead.
        for key in ("back_up", "back_down", "legs_up", "legs_down"):
            assert f"{PAIR_ID}_{key}_both" in both_uids

    async def test_performance_profile_auto_enables_combined_massage_buttons(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ) -> None:
        """Protocol-declared massage should apply to paired parent controls."""
        entry = _paired_entry(hass)
        children = [
            {
                **child,
                CONF_PROTOCOL_VARIANT: LINAK_VARIANT_PERFORMANCE,
                CONF_HAS_MASSAGE: False,
            }
            for child in entry.data[CONF_PAIR_CHILDREN]
        ]
        hass.config_entries.async_update_entry(
            entry,
            data={**entry.data, CONF_PAIR_CHILDREN: children},
        )

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        registry = er.async_get(hass)
        assert (
            registry.async_get_entity_id(
                "button",
                DOMAIN,
                f"{PAIR_ID}_massage_all_toggle_both",
            )
            is not None
        )

    @pytest.fixture
    async def motionflex_pair(
        self, hass, request, mock_async_ble_device_from_address, mock_establish_connection,
        mock_bleak_client, enable_custom_integrations,
    ):
        from types import SimpleNamespace

        from bleak import BleakClient

        from custom_components.adjustable_bed.const import SOLACE_CHAR_UUID
        from custom_components.adjustable_bed.runtime_data import entry_runtime

        speakers = {LEFT_ADDR: True, RIGHT_ADDR: False}
        callbacks = {}
        clients = {}
        initial_slots: dict[str, bytes] = {}
        offline: set[str] = set()
        names = dict.fromkeys(speakers, "SealyMF")
        variants = dict.fromkeys(speakers, "motion_flex")
        case = getattr(request, "param", None)
        if case == "legacy":
            names[RIGHT_ADDR] = "S4-Y-192-461000AD"
            variants[RIGHT_ADDR] = "homekobo"
        elif case == "common":
            names[RIGHT_ADDR] = "QMS2"
            variants[RIGHT_ADDR] = "auto"
        elif case in {"cached_common", "uncached_left", "uncached_right"}:
            names = dict.fromkeys(speakers, "QMS2")
            variants = dict.fromkeys(speakers, "auto")
        elif case in {"sophie", "sleep_sophie"}:
            names[RIGHT_ADDR] = "QMS-MQ-1520" if case == "sophie" else "KQ-MQ"
            variants[RIGHT_ADDR] = case

        def report(address):
            payload = "FFFFFFFF0100030B" + ("01" if speakers[address] else "00")
            callbacks[address](SOLACE_CHAR_UUID, bytearray.fromhex(payload))

        for address in speakers:
            client = MagicMock(spec=BleakClient, is_connected=True, services=mock_bleak_client.services)
            client.address = address
            if variants[address] in {"sophie", "sleep_sophie"}:
                service_uuid = "12340000-0000-1000-8000-00805f9b34fb"
                char = MagicMock(
                    uuid=SOLACE_CHAR_UUID, service_uuid=service_uuid, handle=15,
                    properties=["write", "notify"], descriptors=[],
                )
                service = MagicMock(uuid=service_uuid, characteristics=[char])
                client.services = MagicMock()
                client.services.__iter__.side_effect = lambda service=service: iter([service])
                client.services.__len__.return_value = 1
                client.services.get_characteristic.return_value = char

            async def start_notify(char, callback, *, address=address):
                callbacks[address] = callback
                report(address)
                if address in initial_slots:
                    callback(SOLACE_CHAR_UUID, bytearray(initial_slots[address]))

            client.start_notify = AsyncMock(side_effect=start_notify)
            client.stop_notify = AsyncMock()
            client.write_gatt_char = AsyncMock()
            client.read_gatt_char = AsyncMock(return_value=bytearray())
            client.disconnect = AsyncMock(side_effect=lambda client=client: setattr(client, "is_connected", False))
            clients[address] = client

        def device(_hass, address, **kwargs):
            if address in offline:
                return None
            return SimpleNamespace(address=address, name=names[address], details={"source": "local"})

        async def connect(_client_class, device, *args, **kwargs):
            client = clients[device.address]
            client.is_connected = True
            return client

        mock_async_ble_device_from_address.side_effect = device
        mock_establish_connection.side_effect = connect
        entry = _paired_entry(hass)
        children = [
            {
                **child,
                CONF_BED_TYPE: BED_TYPE_SOLACE,
                CONF_PROTOCOL_VARIANT: variants[child[CONF_ADDRESS]],
                CONF_BLE_DEVICE_NAME: names[child[CONF_ADDRESS]],
            }
            for child in entry.data[CONF_PAIR_CHILDREN]
        ]
        data = {**entry.data, CONF_BED_TYPE: BED_TYPE_SOLACE, CONF_PAIR_CHILDREN: children}
        missing = {"uncached_left": SIDE_LEFT, "uncached_right": SIDE_RIGHT}.get(case)
        if missing is not None:
            data[CONF_PAIR_CONNECTION_MODE] = PAIR_CONNECTION_MODE_SEQUENTIAL
            for child in children:
                if child[CONF_SIDE] == missing:
                    child.pop(CONF_BLE_DEVICE_NAME)
                    offline.add(child[CONF_ADDRESS])
        hass.config_entries.async_update_entry(entry, data=data)
        if case is True:
            registry = er.async_get(hass)
            for address in clients:
                registry.async_get_or_create(
                    "button", DOMAIN, f"{address}_solace_save_memory_1", config_entry=entry, disabled_by=None,
                )
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        pair = entry_runtime(hass, entry.entry_id)
        if missing is not None:
            assert pair.children[missing].capability_controller is None
            active = RIGHT_ADDR if missing == SIDE_LEFT else LEFT_ADDR
            offline.clear()
            connect_id = er.async_get(hass).async_get_entity_id("button", DOMAIN, f"{active}_connect")
            await hass.services.async_call("button", "press", {"entity_id": connect_id}, blocking=True)
            await asyncio.sleep(0)

        def memory_writes():
            return {
                address: [
                    call.args[1].hex() for call in client.write_gatt_char.await_args_list
                    if call.args[1].hex() in {"ffffffff050000a00a2f07", "ffffffff050000af0a2af7"}
                ]
                for address, client in clients.items()
            }

        return SimpleNamespace(
            pair=pair, speakers=speakers, callbacks=callbacks, memory_writes=memory_writes,
            clients=clients, initial_slots=initial_slots, report=report, names=names, offline=offline,
        )

    @pytest.mark.parametrize(
        ("motionflex_pair", "path"),
        [("sophie", "button-offline"), ("sophie", "action-offline"),
         ("sophie", "drop-before-write"), ("sophie", "reconnect"), ("sleep_sophie", "reconnect")],
        indirect=["motionflex_pair"],
    )
    async def test_motionflex_mixed_both_requires_sophie_link(
        self, hass, motionflex_pair, monkeypatch, path,
    ):
        from homeassistant.exceptions import HomeAssistantError

        from custom_components.adjustable_bed.beds.solace.sophie import SophieControls
        from custom_components.adjustable_bed.const import SOLACE_CHAR_UUID

        pair = motionflex_pair.pair
        registry = er.async_get(hass)
        button = registry.async_get_entity_id("button", DOMAIN, f"{PAIR_ID}_program_memory_1_both")
        assert button is not None and hass.states.get(button).state != "unavailable"
        left, right = pair.children[SIDE_LEFT], pair.children[SIDE_RIGHT]
        assert left.is_connected and right.is_connected
        motionflex_pair.callbacks[LEFT_ADDR](SOLACE_CHAR_UUID, bytearray.fromhex("FFFFFFFF0306000A"))
        save, clear = "ffffffff050000a00a2f07", "ffffffff050000af0a2af7"
        prepare_static = AsyncMock(side_effect=AssertionError("Sophie needs no slot preflight"))
        monkeypatch.setattr(SophieControls, "prepare_memory_programming", prepare_static)
        dropped = asyncio.Event()
        if path == "drop-before-write":
            write = left.controller._write_gatt_with_retry
            program = right.controller.program_memory

            async def drop_peer(char, frame, **kwargs):
                if frame.hex() == clear:
                    motionflex_pair.clients[RIGHT_ADDR].is_connected = False
                    motionflex_pair.offline.add(RIGHT_ADDR)
                    dropped.set()
                await write(char, frame, **kwargs)

            async def wait_to_save(slot):
                await asyncio.wait_for(dropped.wait(), 1)
                await program(slot)

            monkeypatch.setattr(left.controller, "_write_gatt_with_retry", drop_peer)
            monkeypatch.setattr(right.controller, "program_memory", wait_to_save)
        else:
            await right.async_disconnect(serialize_with_commands=True)
            assert not right.is_connected and hass.states.get(button).state != "unavailable"
            if path.endswith("offline"):
                motionflex_pair.offline.add(RIGHT_ADDR)
        if path == "action-offline":
            press = hass.services.async_call(
                DOMAIN, "save_preset",
                {"device_id": registry.async_get(button).device_id, "preset": 1, "confirmed": True},
                blocking=True,
            )
        else:
            press = hass.services.async_call(
                DOMAIN, "press_confirmed", {"entity_id": button, "confirmed": True}, blocking=True,
            )
        if path != "reconnect":
            with pytest.raises(HomeAssistantError, match="[Rr]ight|connect|reach|changed"):
                await press
        else:
            await press
        if path == "drop-before-write":
            assert dropped.is_set()
        prepare_static.assert_not_awaited()
        written = {
            address: [call.args[1].hex() for call in client.write_gatt_char.await_args_list
                      if call.args[1].hex() in {save, clear}]
            for address, client in motionflex_pair.clients.items()
        }
        expected = {LEFT_ADDR: [clear], RIGHT_ADDR: [save]} if path == "reconnect" else {
            LEFT_ADDR: [], RIGHT_ADDR: [],
        }
        assert written == expected

    @pytest.mark.parametrize(
        ("motionflex_pair", "path"),
        [("legacy", "action"), ("legacy", "button"), ("common", "button"),
         ("common", "reroute"), ("common", "no-status"), ("common", "stop")],
        indirect=["motionflex_pair"],
    )
    async def test_motionflex_mixed_memory_saves(
        self, hass, hass_admin_user, monkeypatch, motionflex_pair, path,
    ):
        from custom_components.adjustable_bed.const import SOLACE_CHAR_UUID

        pair = motionflex_pair.pair
        registry = er.async_get(hass)
        row = registry.async_get_entity_id("button", DOMAIN, f"{PAIR_ID}_program_memory_1_both")
        assert row is not None and hass.states.get(row).state != "unavailable"
        right = pair.children[SIDE_RIGHT]
        if right.controller.profile.key == "legacy_s4_y":
            motionflex_pair.clients[RIGHT_ADDR].start_notify.assert_not_awaited()
        mark = bytes.fromhex("FFFFFFFF0306000A")
        motionflex_pair.callbacks[LEFT_ADDR](SOLACE_CHAR_UUID, bytearray(mark))
        if path in {"reroute", "no-status"}:
            await right.async_disconnect(serialize_with_commands=True)
            motionflex_pair.names[RIGHT_ADDR] = "SealyMF"
            if path == "reroute":
                motionflex_pair.initial_slots[RIGHT_ADDR] = mark
        if path == "stop":
            get_user = hass.auth.async_get_user

            async def stop_during_authorization(user_id):
                await pair.async_stop_command(side=SIDE_RIGHT)
                return await get_user(user_id)

            monkeypatch.setattr(hass.auth, "async_get_user", stop_during_authorization)

        if path == "action":
            await hass.services.async_call(
                DOMAIN, "save_preset",
                {"device_id": registry.async_get(row).device_id, "preset": 1, "confirmed": True},
                blocking=True,
            )
        else:
            press = hass.services.async_call(
                DOMAIN, "press_confirmed", {"entity_id": row, "confirmed": True},
                context=Context(user_id=hass_admin_user.id), blocking=True,
            )
            if path in {"no-status", "stop"}:
                expected = "has not reported whether" if path == "no-status" else "stopped"
                with pytest.raises(ServiceValidationError, match=expected):
                    await press
            else:
                await press
        save, clear = "ffffffff050000a00a2f07", "ffffffff050000af0a2af7"
        sent = {
            address: [call.args[1].hex() for call in client.write_gatt_char.await_args_list
                      if call.args[1].hex() in {save, clear}]
            for address, client in motionflex_pair.clients.items()
        }
        if path in {"no-status", "stop"}:
            assert sent == {LEFT_ADDR: [], RIGHT_ADDR: []}
        else:
            assert sent == {LEFT_ADDR: [clear], RIGHT_ADDR: [clear if path == "reroute" else save]}

    @pytest.mark.parametrize("motionflex_pair", ["cached_common"], indirect=True)
    @pytest.mark.parametrize("reconnected", ["QMS2", "SealyMF"])
    @pytest.mark.parametrize("mode", ["concurrent", "left_active", "right_active"])
    async def test_both_memory_button_rechecks_auto_profile_before_clearing(
        self, hass, motionflex_pair, reconnected, mode,
    ):
        from custom_components.adjustable_bed.const import SOLACE_CHAR_UUID

        row = er.async_get(hass).async_get_entity_id("button", DOMAIN, f"{PAIR_ID}_program_memory_1_both")
        assert row is not None and not hass.states.get(row).attributes.get("requires_confirmation")
        motionflex_pair.callbacks[LEFT_ADDR](SOLACE_CHAR_UUID, bytearray.fromhex("FFFFFFFF0306000A"))
        disconnect = SIDE_LEFT if mode == "right_active" else SIDE_RIGHT
        await motionflex_pair.pair.children[disconnect].async_disconnect(serialize_with_commands=True)
        if mode == "right_active":
            right = motionflex_pair.clients[RIGHT_ADDR]

            def release_right():
                right.is_connected = False
                motionflex_pair.names[RIGHT_ADDR] = reconnected

            right.disconnect.side_effect = release_right
        else:
            motionflex_pair.names[RIGHT_ADDR] = reconnected
        if mode != "concurrent":
            motionflex_pair.pair._adopt_connection_mode(PAIR_CONNECTION_MODE_SEQUENTIAL)

        press = hass.services.async_call("button", "press", {"entity_id": row}, blocking=True)
        save, clear = "ffffffff050000a00a2f07", "ffffffff050000af0a2af7"
        if reconnected == "SealyMF":
            with pytest.raises(ServiceValidationError) as error:
                await press
            assert error.value.translation_key == "button_confirmation_required"
            expected = {LEFT_ADDR: [], RIGHT_ADDR: []}
        else:
            await press
            expected = {LEFT_ADDR: [save if mode == "right_active" else clear], RIGHT_ADDR: [save]}
        assert motionflex_pair.memory_writes() == expected

    @pytest.mark.parametrize("motionflex_pair", ["uncached_right"], indirect=True)
    @pytest.mark.parametrize(
        ("advertised", "right_saved"), [("QMS2", False), ("QMS2", True), ("SealyMF", False)],
    )
    async def test_sequential_save_checks_uncached_peer_without_losing_clear(
        self, hass, motionflex_pair, advertised, right_saved,
    ):
        from custom_components.adjustable_bed.const import SOLACE_CHAR_UUID

        pair = motionflex_pair.pair
        parent = _device_for_entry_and_identifier(dr.async_get(hass), pair.entry.entry_id, (DOMAIN, PAIR_ID))
        motionflex_pair.callbacks[LEFT_ADDR](SOLACE_CHAR_UUID, bytearray.fromhex("FFFFFFFF0306000A"))
        motionflex_pair.names[RIGHT_ADDR] = advertised
        if right_saved:
            motionflex_pair.initial_slots[RIGHT_ADDR] = bytes.fromhex("FFFFFFFF0306000A")
        call = hass.services.async_call(DOMAIN, "save_preset", {"device_id": parent.id, "preset": 1}, blocking=True)
        save, clear = "ffffffff050000a00a2f07", "ffffffff050000af0a2af7"
        if advertised == "SealyMF":
            with raises_key("button_confirmation_required", ServiceValidationError):
                await call
            expected = {LEFT_ADDR: [], RIGHT_ADDR: []}
        else:
            await call
            expected = {LEFT_ADDR: [clear], RIGHT_ADDR: [clear if right_saved else save]}
        assert motionflex_pair.memory_writes() == expected
        await hass.async_block_till_done()

    @pytest.mark.parametrize("pair_first", [False, True])
    @pytest.mark.parametrize("motionflex_pair", ["uncached_right"], indirect=True)
    async def test_confirmed_save_checks_one_sequential_side_alongside_another_bed(
        self, hass, motionflex_pair, mock_bleak_client, pair_first,
    ):
        """A new name for Right must not reload the pair before both writes."""
        from custom_components.adjustable_bed.runtime_data import entry_runtime

        address = "AA:BB:CC:DD:EE:03"
        motionflex_pair.names[address] = "QMS2"
        motionflex_pair.clients[address] = mock_bleak_client
        single = MockConfigEntry(
            domain=DOMAIN, title="Standalone", unique_id=address, version=5,
            data={
                CONF_ADDRESS: address, CONF_BED_TYPE: BED_TYPE_SOLACE,
                CONF_BLE_DEVICE_NAME: "QMS2", CONF_PROTOCOL_VARIANT: "auto",
            },
        )
        single.add_to_hass(hass)
        assert await hass.config_entries.async_setup(single.entry_id)
        await hass.async_block_till_done()
        registry = dr.async_get(hass)
        other = _device_for_entry_and_identifier(registry, single.entry_id, (DOMAIN, address))
        right = registry.async_get_child_device_by_identifier(
            (DOMAIN, RIGHT_ADDR), motionflex_pair.pair.entry.entry_id,
        )
        motionflex_pair.names[RIGHT_ADDR] = "SealyMF"
        motionflex_pair.initial_slots[RIGHT_ADDR] = bytes.fromhex("FFFFFFFF0306000A")
        devices = [right.id, other.id] if pair_first else [other.id, right.id]
        data = {"device_id": devices, "preset": 1, "confirmed": True}
        await hass.services.async_call(DOMAIN, "save_preset", data, blocking=True)
        assert motionflex_pair.memory_writes() == {
            address: ["ffffffff050000a00a2f07"], LEFT_ADDR: [], RIGHT_ADDR: ["ffffffff050000af0a2af7"],
        }
        await hass.async_block_till_done()
        assert entry_runtime(hass, motionflex_pair.pair.entry.entry_id) is not motionflex_pair.pair

    @pytest.mark.parametrize("motionflex_pair", ["cached_common", "uncached_left"], indirect=True)
    async def test_stop_during_sequential_save_handoff_does_not_open_left(
        self, hass, motionflex_pair, mock_establish_connection,
    ):
        pair = motionflex_pair.pair
        if pair.children[SIDE_LEFT].capability_controller is None:
            parent = _device_for_entry_and_identifier(dr.async_get(hass), pair.entry.entry_id, (DOMAIN, PAIR_ID))
            call = hass.services.async_call(DOMAIN, "save_preset", {"device_id": parent.id, "preset": 1}, blocking=True)
        else:
            await pair.children[SIDE_LEFT].async_disconnect(serialize_with_commands=True)
            pair._adopt_connection_mode(PAIR_CONNECTION_MODE_SEQUENTIAL)
            row = er.async_get(hass).async_get_entity_id("button", DOMAIN, f"{PAIR_ID}_program_memory_1_both")
            call = hass.services.async_call("button", "press", {"entity_id": row}, blocking=True)
        mock_establish_connection.reset_mock()
        right = motionflex_pair.clients[RIGHT_ADDR]
        releasing, resume = asyncio.Event(), asyncio.Event()

        async def release_right():
            releasing.set()
            await resume.wait()
            right.is_connected = False

        right.disconnect.side_effect = release_right
        save = asyncio.create_task(call)
        try:
            await asyncio.wait_for(releasing.wait(), 2)
            count = pair.stop_count(SIDE_RIGHT)
            stop = asyncio.create_task(pair.async_stop_command(side=SIDE_RIGHT))
            async with asyncio.timeout(2):
                while pair.stop_count(SIDE_RIGHT) == count:
                    await asyncio.sleep(0)
        finally:
            resume.set()
        await stop
        with pytest.raises(ServiceValidationError) as error:
            await save
        assert error.value.translation_key == "action_stopped"
        assert all(call.args[1].address != LEFT_ADDR for call in mock_establish_connection.await_args_list)

    @pytest.mark.parametrize("motionflex_pair", [True], indirect=True, ids=["explicit-saves"])
    @pytest.mark.parametrize("target", ["mixed-buttons", "label"])
    async def test_motionflex_explicit_save_rejects_multiple_buttons(
        self, hass, hass_admin_user, monkeypatch, motionflex_pair, target,
    ):
        registry = er.async_get(hass)
        saves = [
            registry.async_get_entity_id("button", DOMAIN, f"{address}_solace_save_memory_1")
            for address in (LEFT_ADDR, RIGHT_ADDR)
        ]
        if target == "mixed-buttons":
            flat = registry.async_get_entity_id("button", DOMAIN, f"{RIGHT_ADDR}_preset_flat")
            with pytest.raises(ServiceValidationError, match="Choose one confirmed button"):
                await hass.services.async_call(
                    DOMAIN, "press_confirmed", {"entity_id": [saves[0], flat], "confirmed": True},
                    blocking=True,
                )
        else:
            label_id = lr.async_get(hass).async_create("Save both sides").label_id
            for entity_id in saves:
                registry.async_update_entity(entity_id, labels={label_id})
            reading_permissions, release_permissions = asyncio.Event(), asyncio.Event()
            get_user = hass.auth.async_get_user

            async def wait_for_user(user_id):
                reading_permissions.set()
                await release_permissions.wait()
                return await get_user(user_id)

            monkeypatch.setattr(hass.auth, "async_get_user", wait_for_user)
            press = asyncio.create_task(hass.services.async_call(
                DOMAIN, "press_confirmed", {"label_id": label_id, "confirmed": True},
                context=Context(user_id=hass_admin_user.id), blocking=True,
            ))
            try:
                await asyncio.wait_for(reading_permissions.wait(), 1)
                await motionflex_pair.pair.async_stop_command(side=SIDE_LEFT)
            finally:
                release_permissions.set()
            with pytest.raises(ServiceValidationError, match="Choose one confirmed button"):
                await press
        assert not any(
            call.args[1].hex() == "ffffffff050000a00a2f07"
            for client in motionflex_pair.clients.values()
            for call in client.write_gatt_char.await_args_list
        )

    @pytest.mark.parametrize("motionflex_pair", [True], indirect=True, ids=["explicit-saves"])
    @pytest.mark.parametrize(
        ("selection", "allow_save"),
        [
            ("label", False),
            ("label-added", False),
            ("label-excluded", True),
            ("label-add-disabled", False),
            ("label-disabled-preview", False),
            ("label-exclude-disabled", True),
            ("wildcard", False),
            ("wildcard-restricted", True),
        ],
    )
    async def test_motionflex_explicit_save_rechecks_selected_buttons(
        self, hass, hass_admin_user, monkeypatch, motionflex_pair, selection, allow_save,
    ):
        pair = motionflex_pair.pair
        registry = er.async_get(hass)
        save = registry.async_get_entity_id("button", DOMAIN, f"{LEFT_ADDR}_solace_save_memory_1")
        preview = registry.async_get_entity_id("button", DOMAIN, f"{PAIR_ID}_solace_alarm_preview_5_both")
        assert save is not None and preview is not None
        motionflex_pair.speakers[RIGHT_ADDR] = True
        motionflex_pair.report(RIGHT_ADDR)
        assert hass.states.get(preview).state != "unavailable"

        disabled = registry.async_get_entity_id("button", DOMAIN, f"{RIGHT_ADDR}_solace_save_memory_2")
        assert disabled is not None and registry.async_get(disabled).disabled
        target: dict[str, object]
        label_id = exclusion = None
        if selection.startswith("label"):
            user = hass_admin_user
            label_id = lr.async_get(hass).async_create("Save and preview").label_id
            registry.async_update_entity(save, labels={label_id})
            if selection in ("label", "label-excluded"):
                registry.async_update_entity(preview, labels={label_id})
            if selection == "label-disabled-preview":
                other = registry.async_get_entity_id("button", DOMAIN, f"{PAIR_ID}_solace_alarm_preview_4_both")
                assert other is not None
                registry.async_update_entity(other, labels={label_id}, disabled_by=er.RegistryEntryDisabler.USER)
                await hass.async_block_till_done()
                assert hass.states.get(other) is None
            target = {"label_id": label_id}
            if selection == "label-excluded":
                target["exclude"] = {"entity_id": preview}
            if selection == "label-exclude-disabled":
                registry.async_update_entity(disabled, labels={label_id})
                exclusion = lr.async_get(hass).async_create("Other memory").label_id
                target["exclude"] = {"label_id": exclusion}
        else:
            user = await hass.auth.async_create_user("Memory controls")
            controlled = (save,) if selection == "wildcard-restricted" else (save, preview)
            user.groups = [Group("Memory buttons", {CAT_ENTITIES: {"entity_ids": {
                entity_id: {POLICY_CONTROL: True} for entity_id in controlled
            }}})]
            target = {"entity_id": "all"}

        reading_permissions, release_permissions = asyncio.Event(), asyncio.Event()
        get_user = hass.auth.async_get_user

        async def wait_for_user(user_id):
            reading_permissions.set()
            await release_permissions.wait()
            return await get_user(user_id)

        monkeypatch.setattr(hass.auth, "async_get_user", wait_for_user)
        press = asyncio.create_task(hass.services.async_call(
            DOMAIN, "press_confirmed", {**target, "confirmed": True},
            context=Context(user_id=user.id), blocking=True,
        ))
        try:
            await asyncio.wait_for(reading_permissions.wait(), 1)
            if selection == "label-added":
                assert label_id is not None
                registry.async_update_entity(preview, labels={label_id})
            elif selection == "label-add-disabled":
                assert label_id is not None
                registry.async_update_entity(disabled, labels={label_id})
            elif selection == "label-exclude-disabled":
                assert label_id is not None and exclusion is not None
                registry.async_update_entity(disabled, labels={label_id, exclusion})
            motionflex_pair.speakers[RIGHT_ADDR] = False
            motionflex_pair.report(RIGHT_ADDR)
            assert hass.states.get(preview).state == "unavailable"
            await pair.async_stop_command(side=SIDE_RIGHT)
        finally:
            release_permissions.set()

        if allow_save:
            await press
        else:
            reason = (
                "All selected buttons must be available"
                if selection == "label-add-disabled" else "Choose one confirmed button"
            )
            with pytest.raises(ServiceValidationError, match=reason):
                await press
        saved = {
            address for address, client in motionflex_pair.clients.items()
            if any(call.args[1].hex() == "ffffffff050000a00a2f07" for call in client.write_gatt_char.await_args_list)
        }
        assert saved == ({LEFT_ADDR} if allow_save else set())

    @pytest.mark.parametrize("motionflex_pair", [True], indirect=True, ids=["explicit-saves"])
    @pytest.mark.parametrize("selection", ["restricted", "authorized-unavailable", "excluded"])
    async def test_motionflex_explicit_save_respects_wildcard_control_permissions(
        self, hass, hass_admin_user, motionflex_pair, selection,
    ):
        motionflex_pair.pair._adopt_connection_mode(PAIR_CONNECTION_MODE_SEQUENTIAL)
        registry = er.async_get(hass)
        left = registry.async_get_entity_id("button", DOMAIN, f"{LEFT_ADDR}_solace_save_memory_1")
        both = registry.async_get_entity_id("button", DOMAIN, f"{PAIR_ID}_program_memory_1_both")
        assert left is not None and both is not None
        assert hass.states.get(both).state == "unavailable"
        controlled = {left} if selection == "restricted" else {left, both}
        user = await hass.auth.async_create_user("Memory controls")
        user.groups = [Group("Memory buttons", {CAT_ENTITIES: {"entity_ids": {
            entity_id: {POLICY_CONTROL: True} for entity_id in controlled
        }}})]
        assert not user.is_admin
        target = (
            {"entity_id": "all", "exclude": {"entity_id": both}}
            if selection == "excluded" else {"entity_id": "all"}
        )
        left_write = motionflex_pair.clients[LEFT_ADDR].write_gatt_char
        right_write = motionflex_pair.clients[RIGHT_ADDR].write_gatt_char
        if selection == "authorized-unavailable":
            with pytest.raises(ServiceValidationError, match="All selected buttons must be available"):
                await hass.services.async_call(
                    DOMAIN, "press_confirmed", {**target, "confirmed": True},
                    context=Context(user_id=user.id), blocking=True,
                )
            assert not any(call.args[1].hex() == "ffffffff050000a00a2f07" for call in left_write.await_args_list)
        else:
            await hass.services.async_call(
                DOMAIN, "press_confirmed", {**target, "confirmed": True},
                context=Context(user_id=user.id), blocking=True,
            )
            assert left_write.await_args.args[1].hex() == "ffffffff050000a00a2f07"
        assert not any(call.args[1].hex() == "ffffffff050000a00a2f07" for call in right_write.await_args_list)

    @pytest.mark.parametrize("stopped", [LEFT_ADDR, RIGHT_ADDR])
    async def test_confirmed_motionflex_save_keeps_stop_received_during_dispatch(
        self, hass, motionflex_pair, stopped,
    ):
        pair = motionflex_pair.pair
        left = pair.children[SIDE_LEFT]
        pair._adopt_connection_mode(PAIR_CONNECTION_MODE_SEQUENTIAL)
        await left.async_disconnect()
        motionflex_pair.initial_slots[LEFT_ADDR] = bytes.fromhex("FFFFFFFF0306000A")
        registry = er.async_get(hass)
        memory = registry.async_get_entity_id("button", DOMAIN, f"{LEFT_ADDR}_program_memory_1")
        stop = registry.async_get_entity_id("button", DOMAIN, f"{stopped}_stop")
        assert hass.states.get(memory).state != "unavailable"
        writes = motionflex_pair.clients[LEFT_ADDR].write_gatt_char
        writes.reset_mock()
        old_count = pair.stop_count(SIDE_LEFT)

        await hass.services.async_call(
            DOMAIN, "press_confirmed", {"entity_id": memory, "confirmed": True}, blocking=False,
        )
        stop_task = asyncio.create_task(
            hass.services.async_call("button", "press", {"entity_id": stop}, blocking=True),
            eager_start=True,
        )
        assert pair.stop_count(SIDE_LEFT) == old_count + (stopped == LEFT_ADDR)
        await stop_task
        await hass.async_block_till_done()

        assert any(call.args[1].hex() == "ffffffff050000af0a2af7" for call in writes.await_args_list) == (
            stopped == RIGHT_ADDR
        )
        if stopped == LEFT_ADDR:
            assert not left.is_connected

    @pytest.mark.parametrize("target", ["child", "both", "children"])
    async def test_confirmed_motionflex_save_keeps_stop_received_during_authorization(
        self, hass, hass_admin_user, monkeypatch, motionflex_pair, target,
    ):
        from custom_components.adjustable_bed.const import SOLACE_CHAR_UUID

        pair = motionflex_pair.pair
        for callback in motionflex_pair.callbacks.values():
            callback(SOLACE_CHAR_UUID, bytearray.fromhex("FFFFFFFF0306000A"))
        registry = er.async_get(hass)
        keys = {
            "child": [f"{LEFT_ADDR}_program_memory_1"],
            "both": [f"{PAIR_ID}_program_memory_1_both"],
            "children": [f"{address}_program_memory_1" for address in (LEFT_ADDR, RIGHT_ADDR)],
        }
        entity_ids = [registry.async_get_entity_id("button", DOMAIN, key) for key in keys[target]]
        reading_permissions, release_permissions = asyncio.Event(), asyncio.Event()
        get_user = hass.auth.async_get_user

        async def wait_for_user(user_id):
            reading_permissions.set()
            await release_permissions.wait()
            return await get_user(user_id)

        monkeypatch.setattr(hass.auth, "async_get_user", wait_for_user)
        await hass.services.async_call(
            DOMAIN, "press_confirmed", {"entity_id": entity_ids, "confirmed": True},
            context=Context(user_id=hass_admin_user.id), blocking=False,
        )
        try:
            await asyncio.wait_for(reading_permissions.wait(), 1)
            await pair.async_stop_command(side=SIDE_LEFT)
        finally:
            release_permissions.set()
        await hass.async_block_till_done()
        assert not any(
            call.args[1].hex() == "ffffffff050000af0a2af7"
            for client in motionflex_pair.clients.values()
            for call in client.write_gatt_char.await_args_list
        )

    async def test_motionflex_both_buttons_follow_both_speakers(
        self, hass, monkeypatch, motionflex_pair,
    ):
        from custom_components.adjustable_bed.const import SOLACE_CHAR_UUID
        from custom_components.adjustable_bed.paired_topology import PairedSideError

        pair = motionflex_pair.pair
        speakers, clients = motionflex_pair.speakers, motionflex_pair.clients
        callbacks, report = motionflex_pair.callbacks, motionflex_pair.report
        initial_slots = motionflex_pair.initial_slots
        registry = er.async_get(hass)
        right = pair.children[SIDE_RIGHT]
        entities = [
            registry.async_get_entity_id("button", DOMAIN, f"{PAIR_ID}_{key}_both")
            for key in (
                "preset_relaxing_bedtime", "solace_music_toggle", "solace_music_off",
                "solace_alarm_preview_5",
            )
        ]
        assert all(entities)
        assert all(hass.states.get(entity).state == "unavailable" for entity in entities)
        for client in clients.values():
            client.write_gatt_char.reset_mock()
        for entity in entities:
            await hass.services.async_call("button", "press", {"entity_id": entity}, blocking=True)
        assert all(not client.write_gatt_char.await_count for client in clients.values())

        speakers[RIGHT_ADDR] = True
        report(RIGHT_ADDR)
        assert all(hass.states.get(entity).state != "unavailable" for entity in entities)
        music_on = entities[1]
        await hass.services.async_call("button", "press", {"entity_id": music_on}, blocking=True)
        assert all(
            client.write_gatt_char.await_args.args[1].hex() == "ffffffff0100130bff1a05"
            for client in clients.values()
        )

        await right.async_disconnect()
        assert hass.states.get(music_on).state != "unavailable"  # Cached positive remains before reconnect.
        speakers[RIGHT_ADDR] = False
        for client in clients.values():
            client.write_gatt_char.reset_mock()
        with pytest.raises(PairedSideError, match="speaker"):
            await hass.services.async_call("button", "press", {"entity_id": music_on}, blocking=True)
        assert hass.states.get(music_on).state == "unavailable"
        assert not any(
            call.args[1].hex() == "ffffffff0100130bff1a05"
            for client in clients.values() for call in client.write_gatt_char.await_args_list
        )
        for key in ("program_memory_1", "solace_program_tv"):
            entity = registry.async_get_entity_id("button", DOMAIN, f"{PAIR_ID}_{key}_both")
            assert hass.states.get(entity).attributes["confirmation_key"] == "solace_confirm_save_or_clear"
            if key == "program_memory_1":
                assert registry.async_get(entity).translation_key == "solace_program_memory_1"

        callbacks[LEFT_ADDR](SOLACE_CHAR_UUID, bytearray.fromhex("FFFFFFFF0306000A"))
        memory = registry.async_get_entity_id("button", DOMAIN, f"{PAIR_ID}_program_memory_1_both")
        parent_device = registry.async_get(memory).device_id
        for client in clients.values():
            client.write_gatt_char.reset_mock()
        with pytest.raises(PairedSideError, match="has not reported whether"):
            await hass.services.async_call(
                DOMAIN, "press_confirmed", {"entity_id": memory, "confirmed": True}, blocking=True,
            )
        with pytest.raises(ServiceValidationError, match="has not reported whether"):
            await hass.services.async_call(
                DOMAIN, "save_preset", {"device_id": parent_device, "preset": 1, "confirmed": True},
                blocking=True,
            )
        child_buttons = [
            registry.async_get_entity_id("button", DOMAIN, f"{address}_program_memory_1")
            for address in (LEFT_ADDR, RIGHT_ADDR)
        ]
        with pytest.raises(ServiceValidationError, match="has not reported whether"):
            await hass.services.async_call(
                DOMAIN, "press_confirmed", {"entity_id": child_buttons, "confirmed": True}, blocking=True,
            )
        child_devices = [registry.async_get(button).device_id for button in child_buttons]
        area = ar.async_get(hass).async_create("MotionFlex")
        for device_id in child_devices:
            dr.async_get(hass).async_update_child_device(device_id, area_id=area.id)
        for target in ({"device_id": child_devices}, {"area_id": area.id}):
            with pytest.raises(ServiceValidationError, match="Choose one confirmed button"):
                await hass.services.async_call(
                    DOMAIN, "press_confirmed",
                    {**target, "entity_id": child_buttons[0], "confirmed": True}, blocking=True,
                )
        assert not any(
            call.args[1].hex() in {"ffffffff050000af0a2af7", "ffffffff050000a00a2f07"}
            for client in clients.values() for call in client.write_gatt_char.await_args_list
        )

        callbacks[RIGHT_ADDR](SOLACE_CHAR_UUID, bytearray.fromhex("FFFFFFFF0306000A"))
        receivers = [pair.children[side].controller for side in (SIDE_LEFT, SIDE_RIGHT)]
        queued = [asyncio.Event(), asyncio.Event()]
        settled = [asyncio.Event(), asyncio.Event()]
        for receiver, pending, finished in zip(receivers, queued, settled, strict=True):
            async def mark_queued(
                char, frame, *, write=receiver._write_gatt_with_retry,
                pending=pending, finished=finished, **kwargs,
            ):
                clear = frame.hex() == "ffffffff050000af0a2af7"
                if clear:
                    pending.set()
                try:
                    await write(char, frame, **kwargs)
                finally:
                    if clear:
                        finished.set()

            monkeypatch.setattr(receiver, "_write_gatt_with_retry", mark_queued)
        stop = registry.async_get_entity_id("button", DOMAIN, f"{RIGHT_ADDR}_stop")
        async with receivers[0].ble_lock, receivers[1].ble_lock:
            save = asyncio.create_task(hass.services.async_call(
                DOMAIN, "save_preset", {"device_id": parent_device, "preset": 1, "confirmed": True},
                blocking=True,
            ))
            await asyncio.wait_for(asyncio.gather(*(pending.wait() for pending in queued)), 1)
            epoch = right.stop_epoch
            stop_task = asyncio.create_task(hass.services.async_call("button", "press", {"entity_id": stop}, blocking=True))
            async with asyncio.timeout(1):
                while right.stop_epoch == epoch:
                    await asyncio.sleep(0)
        await stop_task
        await asyncio.gather(save, return_exceptions=True)
        assert not any(
            call.args[1].hex() == "ffffffff050000af0a2af7"
            for client in clients.values() for call in client.write_gatt_char.await_args_list
        )

        left_stop = registry.async_get_entity_id("button", DOMAIN, f"{LEFT_ADDR}_stop")
        both_stop = registry.async_get_entity_id("button", DOMAIN, f"{PAIR_ID}_stop_both")
        stop_targets = pair._async_stop_targets
        for action, target, stop_button, stopped_side in (
            ("press_confirmed", {"entity_id": memory}, stop, SIDE_RIGHT),
            ("press_confirmed", {"entity_id": child_buttons[0]}, left_stop, SIDE_LEFT),
            ("save_preset", {"device_id": child_devices[0], "preset": 1}, both_stop, SIDE_LEFT),
        ):
            for event in queued + settled:
                event.clear()
            stop_accepted = asyncio.Event()
            release_stop = asyncio.Event()

            async def pause_stop(*args, accepted=stop_accepted, release=release_stop, **kwargs):
                accepted.set()
                await release.wait()
                await stop_targets(*args, **kwargs)

            stopped = pair.children[stopped_side]
            epoch, count = stopped.stop_epoch, pair.stop_count(stopped_side)
            with monkeypatch.context() as pause:
                pause.setattr(pair, "_async_stop_targets", pause_stop)
                try:
                    async with receivers[1].ble_lock:
                        async with receivers[0].ble_lock:
                            save = asyncio.create_task(hass.services.async_call(
                                DOMAIN, action, {**target, "confirmed": True}, blocking=True,
                            ))
                            await asyncio.wait_for(queued[0].wait(), 1)
                            if target.get("entity_id") == memory:
                                await asyncio.wait_for(queued[1].wait(), 1)
                            stop_task = asyncio.create_task(hass.services.async_call(
                                "button", "press", {"entity_id": stop_button}, blocking=True,
                            ))
                            await asyncio.wait_for(stop_accepted.wait(), 1)
                            assert pair.stop_count(stopped_side) > count
                        await asyncio.wait_for(settled[0].wait(), 1)
                        assert stopped.stop_epoch == epoch
                        assert not any(
                            call.args[1].hex() == "ffffffff050000af0a2af7"
                            for call in clients[LEFT_ADDR].write_gatt_char.await_args_list
                        )
                finally:
                    release_stop.set()
                await asyncio.gather(save, stop_task, return_exceptions=True)

        callbacks[RIGHT_ADDR](SOLACE_CHAR_UUID, bytearray.fromhex("FFFFFFFF050000AF0A2AF7"))
        await hass.services.async_call(
            DOMAIN, "press_confirmed", {"entity_id": child_buttons, "confirmed": True}, blocking=True,
        )
        assert clients[LEFT_ADDR].write_gatt_char.await_args.args[1].hex() == "ffffffff050000af0a2af7"
        assert clients[RIGHT_ADDR].write_gatt_char.await_args.args[1].hex() == "ffffffff050000a00a2f07"

        speakers[RIGHT_ADDR] = True
        report(RIGHT_ADDR)
        assert all(hass.states.get(entity).state != "unavailable" for entity in entities)
        pair._adopt_connection_mode(PAIR_CONNECTION_MODE_SEQUENTIAL)
        assert all(hass.states.get(entity).state == "unavailable" for entity in entities)

        label_id = lr.async_get(hass).async_create("MotionFlex memory").label_id
        registry.async_update_entity(child_buttons[0], labels={label_id})
        registry.async_update_entity(child_buttons[1], labels={label_id}, disabled_by=er.RegistryEntryDisabler.USER)
        await hass.async_block_till_done()
        assert hass.states.get(child_buttons[1]) is None
        # Sequential writes reconnect the side and get its saved-slot marker again.
        initial_slots[LEFT_ADDR] = bytes.fromhex("FFFFFFFF0306000A")
        for selection in ({"entity_id": child_buttons}, {"label_id": label_id}):
            callbacks[LEFT_ADDR](SOLACE_CHAR_UUID, bytearray(initial_slots[LEFT_ADDR]))
            clients[LEFT_ADDR].write_gatt_char.reset_mock()
            with pytest.raises(ServiceValidationError, match="All selected buttons must be available"):
                await hass.services.async_call(
                    DOMAIN, "press_confirmed", {**selection, "confirmed": True}, blocking=True,
                )
            assert not any(
                call.args[1].hex() == "ffffffff050000af0a2af7"
                for call in clients[LEFT_ADDR].write_gatt_char.await_args_list
            )
            await hass.services.async_call(
                DOMAIN, "press_confirmed",
                {**selection, "exclude": {"entity_id": child_buttons[1]}, "confirmed": True},
                blocking=True,
            )
            assert clients[LEFT_ADDR].write_gatt_char.await_args.args[1].hex() == "ffffffff050000af0a2af7"

    async def test_paired_entry_migrates_combined_massage_intensity_ids(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ) -> None:
        """Briefly shipped combined intensity IDs keep their entity IDs."""
        data = _paired_entry_data()
        data[CONF_BED_TYPE] = BED_TYPE_KEESON
        for child in data[CONF_PAIR_CHILDREN]:
            child.update(
                {
                    CONF_BED_TYPE: BED_TYPE_KEESON,
                    CONF_PROTOCOL_VARIANT: "base",
                    CONF_HAS_MASSAGE: True,
                }
            )
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Paired Keeson Bed",
            data=data,
            unique_id=PAIR_ID,
            entry_id="paired_keeson_migration_entry",
            version=4,
        )
        entry.add_to_hass(hass)

        registry = er.async_get(hass)
        legacy_entries = {
            level: registry.async_get_or_create(
                "button",
                DOMAIN,
                f"{PAIR_ID}_massage_intensity_{level}_both",
                config_entry=entry,
                suggested_object_id=f"paired_keeson_massage_intensity_{level}",
            )
            for level in range(1, 4)
        }

        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        for level, legacy_entry in legacy_entries.items():
            new_unique_id = f"{PAIR_ID}_massage_intensity_level_{level}_both"
            assert registry.async_get_entity_id("button", DOMAIN, new_unique_id) == str(
                legacy_entry.entity_id
            )
            assert (
                registry.async_get_entity_id(
                    "button",
                    DOMAIN,
                    f"{PAIR_ID}_massage_intensity_{level}_both",
                )
                is None
            )

    async def test_diagnostics_for_paired_entry_does_not_crash(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
        monkeypatch,
    ):
        """Diagnostics for a paired entry aggregate per side instead of crashing."""
        from custom_components.adjustable_bed.diagnostics import (
            async_get_config_entry_diagnostics,
        )

        entry = _paired_entry(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        diag = await async_get_config_entry_diagnostics(hass, entry)
        assert diag["paired"] is True
        assert set(diag["sides"]) == {SIDE_LEFT, SIDE_RIGHT}
        for side in (SIDE_LEFT, SIDE_RIGHT):
            assert set(diag["sides"][side]["connection"]) == {
                "mode",
                "idle_seconds",
                "reads_positions",
            }
        from custom_components.adjustable_bed.app_state_store import app_state_store

        child = hass.data[DOMAIN][entry.entry_id].children[SIDE_LEFT]
        await app_state_store(hass, child.address).async_write(
            "profile_recommendations", {"left_dismissal": True}
        )
        diag = await async_get_config_entry_diagnostics(hass, entry)
        assert diag["sides"][SIDE_LEFT]["profile_recommendations"]["legacy_dismissed_rules"] == [
            "left_dismissal"
        ]
        assert diag["sides"][SIDE_RIGHT]["profile_recommendations"]["legacy_dismissed_rules"] == []

        children = hass.data[DOMAIN][entry.entry_id].children
        monkeypatch.setattr(
            type(child.controller),
            "protocol_diagnostics",
            property(
                lambda controller: {"reported_motor_count": 2}
                if controller is children[SIDE_LEFT].controller
                else {"reported_motor_count": 3}
            ),
        )
        diag = await async_get_config_entry_diagnostics(hass, entry)
        assert diag["sides"][SIDE_LEFT]["protocol_state"] == {"reported_motor_count": 2}
        assert diag["sides"][SIDE_RIGHT]["protocol_state"] == {"reported_motor_count": 3}

    async def test_stop_all_on_child_device_infers_that_side(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """stop_all targeting a side's child device acts on only that side."""
        from unittest.mock import AsyncMock, patch

        entry = _paired_entry(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        coordinator = hass.data[DOMAIN][entry.entry_id]

        dev_reg = dr.async_get(hass)
        left_device = next(
            device
            for device in (
                *dr.async_entries_for_config_entry(dev_reg, entry.entry_id),
                *dr.async_child_entries_for_config_entry(dev_reg, entry.entry_id),
            )
            if any(i[0] == DOMAIN and i[1].upper() == LEFT_ADDR.upper() for i in device.identifiers)
        )

        with patch.object(coordinator, "async_stop_command", new=AsyncMock()) as mock_stop:
            await hass.services.async_call(
                DOMAIN, "stop_all", {"device_id": left_device.id}, blocking=True
            )
        mock_stop.assert_awaited_once_with(side=SIDE_LEFT)

    async def test_stop_all_on_both_child_devices_coalesces_to_both(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Targeting both children in one call collapses to a single side=both."""
        from unittest.mock import AsyncMock, patch

        entry = _paired_entry(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        coordinator = hass.data[DOMAIN][entry.entry_id]

        dev_reg = dr.async_get(hass)

        def device_for(addr: str):
            return next(
                device
                for device in (
                    *dr.async_entries_for_config_entry(dev_reg, entry.entry_id),
                    *dr.async_child_entries_for_config_entry(dev_reg, entry.entry_id),
                )
                if any(i[0] == DOMAIN and i[1].upper() == addr.upper() for i in device.identifiers)
            )

        with patch.object(coordinator, "async_stop_command", new=AsyncMock()) as mock_stop:
            await hass.services.async_call(
                DOMAIN,
                "stop_all",
                {"device_id": [device_for(LEFT_ADDR).id, device_for(RIGHT_ADDR).id]},
                blocking=True,
            )
        mock_stop.assert_awaited_once_with(side=SIDE_BOTH)

    async def test_set_position_on_parent_reports_capability_error(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """The paired parent is accepted, then normal capability checks apply."""
        entry = _paired_entry(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        dev_reg = dr.async_get(hass)
        parent = next(
            device
            for device in (
                *dr.async_entries_for_config_entry(dev_reg, entry.entry_id),
                *dr.async_child_entries_for_config_entry(dev_reg, entry.entry_id),
            )
            if (DOMAIN, PAIR_ID) in device.identifiers
        )
        with raises_key("angle_sensing_disabled", ServiceValidationError):
            await hass.services.async_call(
                DOMAIN,
                "set_position",
                {"device_id": parent.id, "motor": "back", "position": 50},
                blocking=True,
            )

    async def test_paired_entry_unloads(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        entry = _paired_entry(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state == ConfigEntryState.LOADED

        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state == ConfigEntryState.NOT_LOADED
        assert entry.entry_id not in hass.data[DOMAIN]


class TestPairedBuilders:
    """Unit tests for the child-construction helpers (no BLE)."""

    def testinheritable_child_fields_excludes_pair_keys(self):
        data = {
            **_paired_entry_data(),
            "ble_bond_established": True,
            "ble_bond_marker_unreliable": True,
            "ble_bond_context": {"transport": "local"},
            "ble_bond_attempted_source": "hci0",
        }
        shared = inheritable_child_fields(data)
        assert CONF_PAIR_ID not in shared
        assert CONF_PAIR_CHILDREN not in shared
        assert CONF_PAIR_MODE not in shared
        assert "ble_bond_established" not in shared
        assert "ble_bond_marker_unreliable" not in shared
        assert "ble_bond_context" not in shared
        assert "ble_bond_attempted_source" not in shared
        # shared, non-pair fields survive
        assert shared[CONF_BED_TYPE] == BED_TYPE_LINAK

    def test_effective_child_data_filters_excluded_options(self):
        data = _paired_entry_data()
        child_data = effective_child_data(
            data,
            SIDE_LEFT,
            {
                CONF_PAIR_MODE: "invalid",
                "ble_bond_established": True,
                CONF_MOTOR_COUNT: 3,
            },
        )

        assert CONF_PAIR_MODE not in child_data
        assert "ble_bond_established" not in child_data
        assert child_data[CONF_MOTOR_COUNT] == 3

    async def test_build_children_reads_per_side_descriptor(self, hass: HomeAssistant):
        entry = _paired_entry(hass)
        children = _build_paired_children(hass, entry)
        assert set(children) == {SIDE_LEFT, SIDE_RIGHT}
        # each child reads its own address from its descriptor
        assert children[SIDE_LEFT].address == LEFT_ADDR
        assert children[SIDE_RIGHT].address == RIGHT_ADDR

    async def test_child_persist_writes_delta_to_correct_descriptor(self, hass: HomeAssistant):
        entry = _paired_entry(hass)
        baseline = {**inheritable_child_fields(entry.data), **_child(SIDE_LEFT, LEFT_ADDR)}
        persist = _make_child_persist_cb(hass, entry, SIDE_LEFT)

        # Persist a change (e.g. a BLE bond marker) for the left side.
        persist({**baseline, "ble_bond_established": True})

        left = get_child(entry.data, SIDE_LEFT)
        right = get_child(entry.data, SIDE_RIGHT)
        assert left["ble_bond_established"] is True
        assert "ble_bond_established" not in right  # right untouched

    async def test_excluded_option_does_not_block_child_bond_persistence(
        self,
        hass: HomeAssistant,
    ) -> None:
        entry = _paired_entry(hass)
        hass.config_entries.async_update_entry(
            entry,
            options={"ble_bond_established": False},
        )
        baseline = {**inheritable_child_fields(entry.data), **_child(SIDE_LEFT, LEFT_ADDR)}
        persist = _make_child_persist_cb(hass, entry, SIDE_LEFT)

        persist({**baseline, "ble_bond_established": True})

        left = get_child(entry.data, SIDE_LEFT)
        assert left is not None
        assert left["ble_bond_established"] is True

    async def test_child_persist_noop_when_unchanged(self, hass: HomeAssistant):
        entry = _paired_entry(hass)
        before = entry.data
        baseline = {**inheritable_child_fields(entry.data), **_child(SIDE_LEFT, LEFT_ADDR)}
        persist = _make_child_persist_cb(hass, entry, SIDE_LEFT)
        persist(dict(baseline))  # no change
        assert entry.data is before  # entry not updated

    async def test_child_persist_can_revert_a_value(self, hass: HomeAssistant):
        # A value set then reverted must still be written (compares against the
        # live descriptor, not a stale build-time baseline).
        entry = _paired_entry(hass)
        baseline = {**inheritable_child_fields(entry.data), **_child(SIDE_LEFT, LEFT_ADDR)}
        persist = _make_child_persist_cb(hass, entry, SIDE_LEFT)

        persist({**baseline, "ble_bond_established": True})
        assert get_child(entry.data, SIDE_LEFT)["ble_bond_established"] is True
        persist({**baseline, "ble_bond_established": False})
        assert get_child(entry.data, SIDE_LEFT)["ble_bond_established"] is False

    async def test_child_persist_removes_runtime_bond_keys(self, hass: HomeAssistant):
        """Confirmed removal must delete markers instead of leaving stale overrides."""
        entry = _paired_entry(hass)
        baseline = {**inheritable_child_fields(entry.data), **_child(SIDE_LEFT, LEFT_ADDR)}
        persist = _make_child_persist_cb(hass, entry, SIDE_LEFT)
        persist(
            {
                **baseline,
                "ble_bond_established": True,
                "ble_bond_context": {
                    "version": 1,
                    "transport": "local",
                    "source": "hci0",
                },
                "ble_bond_attempted_source": "hci0",
            }
        )

        persist(dict(baseline))

        left = get_child(entry.data, SIDE_LEFT)
        right = get_child(entry.data, SIDE_RIGHT)
        assert "ble_bond_established" not in left
        assert "ble_bond_context" not in left
        assert "ble_bond_attempted_source" not in left
        assert "ble_bond_established" not in right

    async def test_child_bond_removal_is_consumed_without_reloading_the_pair(
        self,
        hass: HomeAssistant,
    ) -> None:
        """The parent listener must recognize the child's internal state write."""
        from custom_components.adjustable_bed import _async_update_listener

        entry = _paired_entry(hass)
        hass.config_entries.async_update_entry(
            entry,
            data=with_updated_child(
                {**entry.data, "connection_profile": "performance"},
                SIDE_LEFT,
                {
                    "ble_bond_established": True,
                    "ble_bond_context": {
                        "version": 1,
                        "transport": "local",
                        "source": "hci0",
                    },
                },
            ),
        )
        children = _build_paired_children(hass, entry)
        coordinator = PairedBedCoordinator(hass, entry, children)
        hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
        remove_listener = entry.add_update_listener(_async_update_listener)

        try:
            with patch.object(
                hass.config_entries,
                "async_reload",
                new_callable=AsyncMock,
            ) as reload_entry:
                children[SIDE_LEFT].apply_confirmed_bond_removal()
                await hass.async_block_till_done()

            reload_entry.assert_not_awaited()
        finally:
            remove_listener()
            hass.data[DOMAIN].pop(entry.entry_id, None)

        left = get_child(entry.data, SIDE_LEFT)
        assert left is not None
        assert "ble_bond_established" not in left
        assert "ble_bond_context" not in left
        assert "connection_profile" not in left

    async def test_each_parent_listener_consumes_one_child_bond_update(
        self,
        hass: HomeAssistant,
    ) -> None:
        """Each queued parent write retains one matching child marker."""
        entry = _paired_entry(hass)
        children = _build_paired_children(hass, entry)
        coordinator = PairedBedCoordinator(hass, entry, children)
        hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

        try:
            children[SIDE_LEFT].begin_internal_bond_update(False)
            children[SIDE_RIGHT].begin_internal_bond_update(False)
            assert coordinator.consume_internal_entry_update(entry) is True
            assert coordinator.consume_internal_entry_update(entry) is True
            assert coordinator.consume_internal_entry_update(entry) is False
        finally:
            hass.data[DOMAIN].pop(entry.entry_id, None)


class TestPairBedsConversion:
    """The 'combine two beds' config-flow step."""

    def _single(
        self,
        hass: HomeAssistant,
        address: str,
        name: str,
        bed_type: str = BED_TYPE_LINAK,
    ) -> MockConfigEntry:
        data = {
            CONF_ADDRESS: address,
            CONF_NAME: name,
            CONF_BED_TYPE: bed_type,
            CONF_MOTOR_COUNT: 2,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PREFERRED_ADAPTER: "auto",
        }
        if bed_type == BED_TYPE_LINAK:
            data["capabilities"] = _linak_capabilities()
        entry = MockConfigEntry(
            domain=DOMAIN,
            title=name,
            data=data,
            unique_id=address,
            version=4,
            state=ConfigEntryState.LOADED,
        )
        entry.add_to_hass(hass)
        return entry

    async def _reach_pair_step(self, hass: HomeAssistant):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        assert result["type"] == FlowResultType.FORM
        return await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_ADDRESS: "pair_beds"}
        )

    async def _setup_single(
        self,
        hass: HomeAssistant,
        address: str,
        name: str,
        *,
        bed_type: str = BED_TYPE_LINAK,
        has_massage: bool = False,
    ) -> MockConfigEntry:
        """Set up a single bed so it owns real entity/device rows."""
        entry = MockConfigEntry(
            domain=DOMAIN,
            title=name,
            data={
                CONF_ADDRESS: address,
                CONF_NAME: name,
                CONF_BED_TYPE: bed_type,
                CONF_HAS_MASSAGE: has_massage,
                CONF_MOTOR_COUNT: 2,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
                "capabilities": _linak_capabilities() if bed_type == BED_TYPE_LINAK else {},
            },
            unique_id=address,
            version=4,
        )
        entry.add_to_hass(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state == ConfigEntryState.LOADED
        return entry

    async def test_combine_two_singles_into_one_pair(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        left = self._single(hass, LEFT_ADDR, "Seng")
        right = self._single(hass, RIGHT_ADDR, "Bed 4587")

        result = await self._reach_pair_step(hass)
        assert result["step_id"] == "pair_beds"

        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_PAIR_SELECTION: encode_pair_selection(left.entry_id, right.entry_id),
                CONF_NAME: "Master Bed",
            },
        )
        await hass.async_block_till_done()

        assert result["type"] == FlowResultType.CREATE_ENTRY
        remaining = hass.config_entries.async_entries(DOMAIN)
        ids = {entry.entry_id for entry in remaining}
        assert left.entry_id not in ids  # originals removed
        assert right.entry_id not in ids
        paired = [entry for entry in remaining if is_paired(entry.data)]
        assert len(paired) == 1
        assert set(pair_member_addresses(paired[0].data)) == {LEFT_ADDR, RIGHT_ADDR}

    async def test_vibradorm_combine_after_both_sides_disconnect(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Ref #620: disconnected VMAT beds retain their verified layout."""
        singles = [
            await self._setup_single(hass, address, name, bed_type=BED_TYPE_VIBRADORM)
            for address, name in ((LEFT_ADDR, "Left"), (RIGHT_ADDR, "Right"))
        ]
        for single in singles:
            coordinator = hass.data[DOMAIN][single.entry_id]
            await coordinator.async_disconnect()
            assert coordinator.controller is None
            assert coordinator.capability_controller is not None

        result = await self._reach_pair_step(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_PAIR_SELECTION: encode_pair_selection(*(e.entry_id for e in singles))},
        )
        await hass.async_block_till_done()

        assert result["type"] == FlowResultType.CREATE_ENTRY
        paired = result["result"]
        assert paired.state == ConfigEntryState.LOADED
        assert set(pair_member_addresses(paired.data)) == {LEFT_ADDR, RIGHT_ADDR}
        for single in singles:
            assert hass.config_entries.async_get_entry(single.entry_id) is None

    async def test_pair_form_defaults_to_distinct_beds_and_cannot_select_same_bed(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """The side picker starts valid and only offers distinct assignments."""
        left = self._single(hass, LEFT_ADDR, "Seng")
        right = self._single(hass, RIGHT_ADDR, "Bed 4587")

        result = await self._reach_pair_step(hass)
        schema = result.get("data_schema")
        assert schema is not None
        defaults = schema({})
        assert isinstance(defaults, dict)

        assert decode_pair_selection(defaults[CONF_PAIR_SELECTION]) == (
            left.entry_id,
            right.entry_id,
        )
        reversed_assignment = schema(
            {CONF_PAIR_SELECTION: encode_pair_selection(right.entry_id, left.entry_id)}
        )
        assert isinstance(reversed_assignment, dict)
        assert reversed_assignment[CONF_PAIR_SELECTION] == encode_pair_selection(
            right.entry_id, left.entry_id
        )
        with pytest.raises(vol.Invalid):
            schema({CONF_PAIR_SELECTION: encode_pair_selection(left.entry_id, left.entry_id)})

    async def test_pairing_requires_layout_for_undiscovered_controller(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Allowing live-only controls must not bypass motor-layout validation."""
        from homeassistant.helpers import entity_registry as er

        left = self._single(hass, LEFT_ADDR, "Left", bed_type=BED_TYPE_RICHMAT)
        right = self._single(hass, RIGHT_ADDR, "Right", bed_type=BED_TYPE_RICHMAT)
        er.async_get(hass).async_get_or_create(
            "select", DOMAIN, f"{LEFT_ADDR}_firmness", config_entry=left
        )

        result = await self._reach_pair_step(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_PAIR_SELECTION: encode_pair_selection(left.entry_id, right.entry_id)},
        )
        assert result["type"] == FlowResultType.FORM
        assert result["errors"]["base"] == "pairing_needs_capabilities"

    @pytest.mark.parametrize("right_offline", [False, True])
    @patch(
        "custom_components.adjustable_bed.coordinator_connection.read_ble_device_info",
        new=AsyncMock(return_value=("Star", None)),
    )
    async def test_box25_combine_preserves_controls_and_retries_offline_setup(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
        right_offline: bool,
    ):
        """Ref #617: discovery happens before ownership transfer, also on reload."""
        from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator

        singles = [
            await self._setup_single(
                hass,
                address,
                name,
                bed_type=BED_TYPE_SLEEPYS_BOX25,
                has_massage=True,
            )
            for address, name in ((LEFT_ADDR, "Left"), (RIGHT_ADDR, "Right"))
        ]
        registry = er.async_get(hass)
        rows = [
            row
            for single in singles
            for row in er.async_entries_for_config_entry(registry, single.entry_id)
        ]
        assert any(row.domain == "select" for row in rows)
        # The ordinary idle-disconnect state must still provide the known layout.
        for single in singles:
            await hass.data[DOMAIN][single.entry_id].async_disconnect()

        original_connect = AdjustableBedCoordinator.async_connect

        async def connect(coordinator):
            if right_offline and coordinator.address == RIGHT_ADDR:
                return False
            return await original_connect(coordinator)

        result = await self._reach_pair_step(hass)
        with patch.object(AdjustableBedCoordinator, "async_connect", connect):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {CONF_PAIR_SELECTION: encode_pair_selection(*(e.entry_id for e in singles))},
            )
            await hass.async_block_till_done()
        assert result["type"] == FlowResultType.CREATE_ENTRY
        paired = result["result"]
        if right_offline:
            assert paired.state == ConfigEntryState.SETUP_RETRY
            assert paired.entry_id not in hass.data[DOMAIN]
            for single in singles:
                assert hass.config_entries.async_get_entry(single.entry_id) is single
                assert single.state == ConfigEntryState.LOADED
            for row in rows:
                assert registry.async_get(row.entity_id).config_entry_id == row.config_entry_id
            await hass.config_entries.async_reload(paired.entry_id)
            await hass.async_block_till_done()

        assert paired.state == ConfigEntryState.LOADED
        for row in rows:
            current = registry.async_get(row.entity_id)
            assert current.config_entry_id == paired.entry_id
            assert current.unique_id == row.unique_id
            assert current.device_id == row.device_id
            if row.domain in {"light", "select"} and row.disabled_by is None:
                state = hass.states.get(row.entity_id)
                assert state is not None and state.state != "unavailable"

        # A fresh setup cannot reuse the previous runtime's capability cache.
        right_offline = True
        with patch.object(AdjustableBedCoordinator, "async_connect", connect):
            await hass.config_entries.async_reload(paired.entry_id)
            await hass.async_block_till_done()
        assert paired.state == ConfigEntryState.SETUP_RETRY
        for row in rows:
            assert registry.async_get(row.entity_id).config_entry_id == paired.entry_id
        await hass.config_entries.async_reload(paired.entry_id)
        await hass.async_block_till_done()
        assert paired.state == ConfigEntryState.LOADED
        for row in rows:
            if row.domain == "select" and row.disabled_by is None:
                state = hass.states.get(row.entity_id)
                assert state is not None and state.state != "unavailable"

        # Sequential discovery releases each link before checking capabilities.
        await hass.config_entries.async_unload(paired.entry_id)
        hass.config_entries.async_update_entry(
            paired,
            data={**paired.data, CONF_PAIR_CONNECTION_MODE: PAIR_CONNECTION_MODE_SEQUENTIAL},
        )
        await hass.config_entries.async_setup(paired.entry_id)
        await hass.async_block_till_done()
        assert paired.state == ConfigEntryState.LOADED
        coordinator = hass.data[DOMAIN][paired.entry_id]
        assert all(
            child.capability_controller is not None for child in coordinator.children.values()
        )
        assert all(not child.is_connected for child in coordinator.children.values())

    @pytest.mark.parametrize("has_snapshot", [False, True])
    async def test_linak_light_pairing_requires_saved_capabilities(
        self,
        hass: HomeAssistant,
        has_snapshot: bool,
    ):
        """A saved Linak snapshot lets an offline side keep its light entity."""
        from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator

        entry = MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_ADDRESS: LEFT_ADDR,
                CONF_BED_TYPE: BED_TYPE_LINAK,
                "capabilities": {
                    "linak": {
                        "profile": "bed_control",
                        "model_variant": "standard",
                        "discovery_complete": True,
                    }
                }
                if has_snapshot
                else {},
            },
        )
        entry.add_to_hass(hass)
        er.async_get(hass).async_get_or_create(
            "light",
            DOMAIN,
            f"{LEFT_ADDR}_under_bed_lights",
            config_entry=entry,
        )
        coordinator = AdjustableBedCoordinator(hass, entry)
        await coordinator.async_prime_offline_controller()
        assert (coordinator.capability_controller is not None) is has_snapshot

    async def test_pairing_blocked_for_same_address(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Two distinct entries for the same MAC can't be paired (would collide)."""
        left = self._single(hass, LEFT_ADDR, "Left")
        right = MockConfigEntry(
            domain=DOMAIN,
            title="Left duplicate",
            data={
                CONF_ADDRESS: LEFT_ADDR,
                CONF_NAME: "Left duplicate",
                CONF_BED_TYPE: BED_TYPE_LINAK,
                CONF_MOTOR_COUNT: 2,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PREFERRED_ADAPTER: "auto",
            },
            unique_id=f"{LEFT_ADDR}-dup",
            version=4,
            state=ConfigEntryState.LOADED,
        )
        right.add_to_hass(hass)

        result = await self._reach_pair_step(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_PAIR_SELECTION: encode_pair_selection(left.entry_id, right.entry_id)},
        )
        assert result["type"] == FlowResultType.FORM
        assert result["errors"].get(CONF_PAIR_SELECTION) == "same_address"

    async def test_pairing_preserves_angle_options(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Customized angle limits in entry.options survive into the child."""
        from custom_components.adjustable_bed.const import SIDE_LEFT
        from custom_components.adjustable_bed.pairing import get_child

        left = self._single(hass, LEFT_ADDR, "Left")
        right = self._single(hass, RIGHT_ADDR, "Right")
        hass.config_entries.async_update_entry(left, options={"back_max_angle": 55.0})

        result = await self._reach_pair_step(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_PAIR_SELECTION: encode_pair_selection(left.entry_id, right.entry_id)},
        )
        await hass.async_block_till_done()
        assert result["type"] == FlowResultType.CREATE_ENTRY

        paired = next(
            entry for entry in hass.config_entries.async_entries(DOMAIN) if is_paired(entry.data)
        )
        left_child = get_child(paired.data, SIDE_LEFT)
        assert left_child is not None
        assert left_child[CONF_ADDRESS] == LEFT_ADDR
        assert left_child.get("back_max_angle") == 55.0

    async def test_pairing_blocks_mismatched_motor_layouts(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Matching protocols with different motor layouts cannot be paired."""
        left = self._single(hass, LEFT_ADDR, "Left")
        right = self._single(hass, RIGHT_ADDR, "Right")
        hass.config_entries.async_update_entry(
            right,
            data={
                **right.data,
                CONF_MOTOR_COUNT: 3,
                "capabilities": _linak_capabilities(motor_count=3),
            },
        )

        result = await self._reach_pair_step(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_PAIR_SELECTION: encode_pair_selection(left.entry_id, right.entry_id)},
        )
        assert result["type"] == FlowResultType.FORM
        assert result["errors"]["base"] == "mismatched_motor_layouts"

    async def test_octo_pairing_blocked_without_connection(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Octo pairing is blocked when the beds aren't connected: their offline
        side is minted from a capability snapshot captured here from the live bed,
        which doesn't exist until connected (Phase 2.5)."""
        for addr, name in ((LEFT_ADDR, "Octo L"), (RIGHT_ADDR, "Octo R")):
            MockConfigEntry(
                domain=DOMAIN,
                title=name,
                data={CONF_ADDRESS: addr, CONF_NAME: name, CONF_BED_TYPE: BED_TYPE_OCTO},
                unique_id=addr,
                version=4,
                state=ConfigEntryState.LOADED,
            ).add_to_hass(hass)

        result = await self._reach_pair_step(hass)
        entries = self._pairable_octo_ids(hass)
        assert len(entries) >= 2  # keep the real assertion below diagnostic
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_PAIR_SELECTION: encode_pair_selection(entries[0], entries[1])},
        )
        assert result["type"] == FlowResultType.FORM
        assert result["errors"]["base"] == "octo_pairing_needs_connection"

    async def test_octo_one_motor_lifts_cannot_be_paired_as_bed_sides(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Matching one-motor OCTO lifts remain separate standalone devices."""
        left = self._single(hass, LEFT_ADDR, "RTV Left", bed_type=BED_TYPE_OCTO)
        right = self._single(hass, RIGHT_ADDR, "RTV Right", bed_type=BED_TYPE_OCTO)
        for entry in (left, right):
            hass.config_entries.async_update_entry(
                entry,
                data={
                    **entry.data,
                    CONF_MOTOR_COUNT: 2,
                    CONF_OCTO_MOTOR_COUNT_OVERRIDE: "1",
                },
            )

        result = await self._reach_pair_step(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_PAIR_SELECTION: encode_pair_selection(left.entry_id, right.entry_id)},
        )

        assert result["type"] == FlowResultType.FORM
        assert result["errors"]["base"] == "octo_tv_lift_pairing_unsupported"

    async def test_auto_octo_one_motor_snapshot_lifts_cannot_be_paired(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """The decimal CAP_MOTORCOUNT snapshot key still identifies TV lifts."""
        from types import SimpleNamespace

        snapshot = {
            "has_pin": False,
            "pin_locked": False,
            "has_lights": False,
            "memory_count": 0,
            "discovered_motor_count": 1,
            "capability_records": {
                "1": {
                    "feature_id": 1,
                    "readonly": 0,
                    "characteristic": [1],
                    "value_type": 1,
                    "value": [0],
                }
            },
        }
        entries = []
        for address, name in ((LEFT_ADDR, "Lift Left"), (RIGHT_ADDR, "Lift Right")):
            entry = self._single(hass, address, name, bed_type=BED_TYPE_OCTO)
            hass.config_entries.async_update_entry(
                entry,
                data={
                    **entry.data,
                    CONF_OCTO_MOTOR_COUNT_OVERRIDE: "auto",
                    "capabilities": {"octo": snapshot},
                },
            )
            entries.append(entry)
            hass.data.setdefault(DOMAIN, {})[entry.entry_id] = SimpleNamespace(
                controller=SimpleNamespace(capability_snapshot=lambda: dict(snapshot))
            )

        result = await self._reach_pair_step(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_PAIR_SELECTION: encode_pair_selection(entries[0].entry_id, entries[1].entry_id)},
        )

        assert result["type"] == FlowResultType.FORM
        assert result["errors"]["base"] == "octo_tv_lift_pairing_unsupported"

    async def test_standard_octo_and_star2_pair_when_layouts_match(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """The accepted standard-Octo plus Star2 combination is not rejected."""
        from types import SimpleNamespace

        from custom_components.adjustable_bed.coordinator import (
            AdjustableBedCoordinator,
        )

        snapshot = {
            "has_pin": False,
            "pin_locked": False,
            "has_lights": False,
            "has_rgbwi": False,
            "rgbwi_value_type": None,
            "memory_count": 0,
            "discovered_motor_count": 2,
            "has_synchro": False,
        }
        standard = MockConfigEntry(
            domain=DOMAIN,
            title="Standard Octo",
            data={
                CONF_ADDRESS: LEFT_ADDR,
                CONF_NAME: "Standard Octo",
                CONF_BED_TYPE: BED_TYPE_OCTO,
                CONF_MOTOR_COUNT: 2,
                "capabilities": {"octo": snapshot},
            },
            unique_id=LEFT_ADDR,
            version=4,
            state=ConfigEntryState.LOADED,
        )
        star2 = MockConfigEntry(
            domain=DOMAIN,
            title="Star2",
            data={
                CONF_ADDRESS: RIGHT_ADDR,
                CONF_NAME: "Star2",
                CONF_BED_TYPE: BED_TYPE_OCTO,
                CONF_PROTOCOL_VARIANT: OCTO_VARIANT_STAR2,
                CONF_MOTOR_COUNT: 2,
            },
            unique_id=RIGHT_ADDR,
            version=4,
            state=ConfigEntryState.LOADED,
        )
        standard.add_to_hass(hass)
        star2.add_to_hass(hass)

        hass.data.setdefault(DOMAIN, {})
        for entry in (standard, star2):
            coordinator = AdjustableBedCoordinator(hass, entry)
            await coordinator.async_prime_offline_controller()
            controller = coordinator.capability_controller
            assert controller is not None
            hass.data[DOMAIN][entry.entry_id] = SimpleNamespace(controller_side=None,
                controller=controller,
                capability_controller=controller,
            )

        result = await self._reach_pair_step(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_PAIR_SELECTION: encode_pair_selection(standard.entry_id, star2.entry_id)},
        )
        assert result["type"] == FlowResultType.CREATE_ENTRY

    async def test_octo_gate_allows_and_captures_when_snapshot_present(self, hass: HomeAssistant):
        """With a live capability snapshot, Octo is offline-safe (gate passes) and
        the snapshot is captured into the built pair descriptor."""
        from types import SimpleNamespace

        from custom_components.adjustable_bed.config_flow import (
            AdjustableBedConfigFlow,
        )
        from custom_components.adjustable_bed.pairing import (
            build_pair_entry_data,
            octo_snapshot_from_descriptor,
        )

        snap = {"has_lights": True, "memory_count": 4, "has_rgbwi": False}
        entry = MockConfigEntry(
            domain=DOMAIN,
            data={CONF_ADDRESS: LEFT_ADDR, CONF_BED_TYPE: BED_TYPE_OCTO},
            unique_id=LEFT_ADDR,
            version=4,
        )
        entry.add_to_hass(hass)
        hass.data.setdefault(DOMAIN, {})[entry.entry_id] = SimpleNamespace(
            controller=SimpleNamespace(capability_snapshot=lambda: dict(snap))
        )

        flow = AdjustableBedConfigFlow()
        flow.hass = hass
        # Gate: a live snapshot makes Octo offline-safe AND is cached on the flow,
        # so the side stays safe even after it disconnects (sequential capture).
        assert flow._octo_capability_snapshot(entry) == snap
        hass.data[DOMAIN].pop(entry.entry_id)
        assert flow._octo_capability_snapshot(entry) == snap  # cached, survives drop
        # A FRESH flow that never saw a live snapshot keeps Octo unsafe.
        fresh = AdjustableBedConfigFlow()
        fresh.hass = hass
        assert fresh._octo_capability_snapshot(entry) is None
        # Capture: the snapshot lands in the built descriptor's capabilities['octo'].
        pair = build_pair_entry_data(
            {CONF_ADDRESS: LEFT_ADDR, CONF_BED_TYPE: BED_TYPE_OCTO},
            {CONF_ADDRESS: RIGHT_ADDR, CONF_BED_TYPE: BED_TYPE_OCTO},
            name="Master Octo",
            left_octo_snapshot=snap,
            right_octo_snapshot=snap,
        )
        assert octo_snapshot_from_descriptor(get_child(pair, SIDE_LEFT)) == snap

    async def test_octo_sequential_two_side_capture(self, hass: HomeAssistant):
        """One-link Octo capture: connect LEFT (captured), disconnect it, connect
        RIGHT (captured) — both snapshots are available afterwards though only one
        side was ever live at a time, so the pair gate no longer needs both live."""
        from types import SimpleNamespace

        from custom_components.adjustable_bed.config_flow import (
            AdjustableBedConfigFlow,
        )

        left = MockConfigEntry(
            domain=DOMAIN,
            data={CONF_ADDRESS: LEFT_ADDR, CONF_BED_TYPE: BED_TYPE_OCTO},
            unique_id=LEFT_ADDR,
            version=4,
        )
        right = MockConfigEntry(
            domain=DOMAIN,
            data={CONF_ADDRESS: RIGHT_ADDR, CONF_BED_TYPE: BED_TYPE_OCTO},
            unique_id=RIGHT_ADDR,
            version=4,
        )
        left.add_to_hass(hass)
        right.add_to_hass(hass)
        lsnap = {"has_lights": True, "memory_count": 4}
        rsnap = {"has_lights": False, "memory_count": 2}

        flow = AdjustableBedConfigFlow()
        flow.hass = hass
        store = hass.data.setdefault(DOMAIN, {})

        # Connect LEFT only -> captured.
        store[left.entry_id] = SimpleNamespace(
            controller=SimpleNamespace(capability_snapshot=lambda: dict(lsnap))
        )
        assert flow._octo_capability_snapshot(left) == lsnap

        # Disconnect LEFT, connect RIGHT -> captured; LEFT served from cache.
        store.pop(left.entry_id)
        store[right.entry_id] = SimpleNamespace(
            controller=SimpleNamespace(capability_snapshot=lambda: dict(rsnap))
        )
        assert flow._octo_capability_snapshot(right) == rsnap
        assert flow._octo_capability_snapshot(left) == lsnap

    def test_resolve_explicit_bed_type_pure(self):
        """A Leggett & Platt model resolves to its bed type, as the automatic
        setup's connection finds it; everything else passes through unchanged."""
        from custom_components.adjustable_bed.const import resolve_explicit_bed_type

        assert (
            resolve_explicit_bed_type(BED_TYPE_LEGGETT_PLATT, LEGGETT_VARIANT_GEN2)
            == BED_TYPE_LEGGETT_GEN2
        )
        assert (
            resolve_explicit_bed_type(BED_TYPE_LEGGETT_PLATT, LEGGETT_VARIANT_MLRM)
            == BED_TYPE_LEGGETT_WILINKE
        )
        assert (
            resolve_explicit_bed_type(BED_TYPE_LEGGETT_PLATT, LEGGETT_VARIANT_OKIN)
            == BED_TYPE_LEGGETT_OKIN
        )
        # auto / unset can't be resolved offline -> umbrella unchanged.
        assert resolve_explicit_bed_type(BED_TYPE_LEGGETT_PLATT, "auto") == BED_TYPE_LEGGETT_PLATT
        assert resolve_explicit_bed_type(BED_TYPE_LEGGETT_PLATT, None) == BED_TYPE_LEGGETT_PLATT
        # Non-Leggett beds are never rewritten.
        assert resolve_explicit_bed_type(BED_TYPE_OCTO, "gen2") == BED_TYPE_OCTO
        assert resolve_explicit_bed_type(BED_TYPE_LINAK, None) == BED_TYPE_LINAK

    @staticmethod
    def _pairable_octo_ids(hass: HomeAssistant) -> list[str]:
        return [
            entry.entry_id
            for entry in hass.config_entries.async_entries(DOMAIN)
            if entry.data.get(CONF_BED_TYPE) == BED_TYPE_OCTO
        ]

    async def test_same_entry_twice_is_rejected(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        from custom_components.adjustable_bed.config_flow import (
            AdjustableBedConfigFlow,
        )

        left = self._single(hass, LEFT_ADDR, "Seng")
        self._single(hass, RIGHT_ADDR, "Bed 4587")

        flow = AdjustableBedConfigFlow()
        flow.hass = hass
        result = await flow.async_step_pair_beds(
            {"left_entry": left.entry_id, "right_entry": left.entry_id},
        )
        assert result["type"] == FlowResultType.FORM
        assert result["errors"][CONF_PAIR_SELECTION] == "same_device"

    async def test_conversion_rehomes_rows_preserving_history(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Converting two singles re-homes each side's existing entity AND device
        registry rows onto the pair IN PLACE (Phase 2.6): entity_id, the registry
        row identity, user customizations, and the device all survive — proving
        the conversion is additive and per-side history follows."""
        ent_reg = er.async_get(hass)
        dev_reg = dr.async_get(hass)

        left = await self._setup_single(hass, LEFT_ADDR, "Seng")
        right = await self._setup_single(hass, RIGHT_ADDR, "Bed 4587")
        left_original_data = dict(left.data)
        hass.config_entries.async_update_entry(left, options={"back_max_angle": 55.0})
        await hass.async_block_till_done()

        # Snapshot one real per-side entity's identity and customize it, so we can
        # prove the SAME row survives (not a freshly recreated one).
        cover_uid = f"{LEFT_ADDR}_back"
        cover_id = ent_reg.async_get_entity_id("cover", DOMAIN, cover_uid)
        assert cover_id is not None
        ent_reg.async_update_entity(cover_id, name="Kris head angle")
        before_row = ent_reg.async_get(cover_id)
        assert before_row is not None
        before_row_id = before_row.id
        assert before_row.config_entry_id == left.entry_id

        # Customize the left side's device too.
        left_device = _device_for_entry_and_identifier(dev_reg, left.entry_id, (DOMAIN, LEFT_ADDR))
        assert left_device is not None
        left_device_id = left_device.id
        dev_reg.async_update_device(left_device_id, name_by_user="Left headboard")

        # Convert.
        result = await self._reach_pair_step(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_PAIR_SELECTION: encode_pair_selection(left.entry_id, right.entry_id),
                CONF_NAME: "Master Bed",
            },
        )
        await hass.async_block_till_done()
        assert result["type"] == FlowResultType.CREATE_ENTRY

        # Originals absorbed; exactly one paired entry, now LOADED.
        remaining = hass.config_entries.async_entries(DOMAIN)
        ids = {e.entry_id for e in remaining}
        assert left.entry_id not in ids
        assert right.entry_id not in ids
        paired = [e for e in remaining if is_paired(e.data)]
        assert len(paired) == 1
        pair = paired[0]
        assert pair.state == ConfigEntryState.LOADED

        # The cover row survived IN PLACE: same entity_id, same registry-row id
        # (not recreated), now owned by the pair, customization intact.
        after_id = ent_reg.async_get_entity_id("cover", DOMAIN, cover_uid)
        assert after_id == cover_id  # entity_id unchanged -> recorder history follows
        after_row = ent_reg.async_get(after_id)
        assert after_row is not None
        assert after_row.id == before_row_id  # same row object, not recreated
        assert after_row.config_entry_id == pair.entry_id  # re-homed onto the pair
        assert after_row.name == "Kris head angle"  # user customization preserved

        # No orphaned/duplicate row for that unique_id.
        rows = [e for e in ent_reg.entities.values() if e.unique_id == cover_uid]
        assert len(rows) == 1

        # The device survived in place (same id), keeps its user name, and now
        # nests under the synthetic parent.
        parent = _device_for_entry_and_identifier(
            dev_reg,
            pair.entry_id,
            (DOMAIN, pair.data[CONF_PAIR_ID]),
        )
        assert parent is not None
        left_after = dev_reg.async_get_child_device_by_identifier(
            (DOMAIN, LEFT_ADDR), pair.entry_id
        )
        assert left_after is not None
        assert left_after.id == left_device_id  # same device, not recreated
        assert left_after.config_entry_id == pair.entry_id
        assert left_after.name_by_user == "Left headboard"
        assert left_after.parent_device_id == parent.id

        # Reverse the conversion. The original entry ids and side registry
        # ownership return, while the exact same entity/device rows and user
        # customizations survive in place.
        restored = await async_unpair_entry(hass, pair)
        await hass.async_block_till_done()
        assert {entry.entry_id for entry in restored} == {
            left.entry_id,
            right.entry_id,
        }
        assert hass.config_entries.async_get_entry(pair.entry_id) is None
        left_restored = hass.config_entries.async_get_entry(left.entry_id)
        right_restored = hass.config_entries.async_get_entry(right.entry_id)
        assert left_restored is not None
        assert right_restored is not None
        assert left_restored.title == "Seng"
        assert right_restored.title == "Bed 4587"
        assert left_restored.data == left_original_data
        assert left_restored.options == {"back_max_angle": 55.0}

        final_row = ent_reg.async_get(cover_id)
        assert final_row is not None
        assert final_row.id == before_row_id
        assert final_row.config_entry_id == left.entry_id
        assert final_row.name == "Kris head angle"
        assert len([e for e in ent_reg.entities.values() if e.unique_id == cover_uid]) == 1

        final_device = _device_for_entry_and_identifier(dev_reg, left.entry_id, (DOMAIN, LEFT_ADDR))
        assert final_device is not None
        assert final_device.id == left_device_id
        assert final_device.config_entry_id == left.entry_id
        assert final_device.name_by_user == "Left headboard"
        assert final_device.via_device_id is None

    async def test_combine_and_separate_keep_estimates_and_saved_positions(
        self,
        hass: HomeAssistant,
        hass_storage: dict[str, Any],
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Calibration, estimates and saved positions follow each bed (PLAT-1)."""
        from custom_components.adjustable_bed import position_estimate as pe

        ent_reg = er.async_get(hass)
        left = await self._setup_single(hass, LEFT_ADDR, "Seng")
        right = await self._setup_single(hass, RIGHT_ADDR, "Bed 4587")
        saved: dict[str, dict[str, tuple[str, bool]]] = {}
        for entry, address, positions in (
            (left, LEFT_ADDR, (("Reading", True),)),
            (right, RIGHT_ADDR, (("Reading", True), ("Sleep", False))),
        ):
            manager = pe.position_estimates(hass, entry.entry_id)
            assert manager is not None
            bed = manager.beds[address]
            bed.configure({"back": (20.0, 10.0)})
            bed.set_reference()
            saved[address] = {
                manager.save_position(name, [bed], button=button).id: (name, button)
                for name, button in positions
            }
        await hass.async_block_till_done()
        buttons = {
            position_id: ent_reg.async_get_entity_id(
                "button", DOMAIN, f"{address}_saved_position_{position_id}"
            )
            for address, positions in saved.items()
            for position_id, (_name, button) in positions.items()
            if button
        }
        assert all(buttons.values())
        # A renamed entity ID and a disabled button are registry settings to keep.
        left_reading, right_reading = (
            next(pid for pid, (name, _b) in saved[address].items() if name == "Reading")
            for address in (LEFT_ADDR, RIGHT_ADDR)
        )
        ent_reg.async_update_entity(
            buttons[left_reading], new_entity_id="button.my_reading", name="My reading"
        )
        buttons[left_reading] = "button.my_reading"
        ent_reg.async_update_entity(
            buttons[right_reading], disabled_by=er.RegistryEntryDisabler.USER
        )
        registry_settings = {
            entity_id: (row.name, row.disabled_by, row.hidden_by)
            for entity_id in buttons.values()
            if (row := ent_reg.async_get(entity_id)) is not None
        }

        result = await self._reach_pair_step(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_PAIR_SELECTION: encode_pair_selection(left.entry_id, right.entry_id),
                CONF_NAME: "Master Bed",
            },
        )
        await hass.async_block_till_done()
        assert result["type"] == FlowResultType.CREATE_ENTRY
        pair = next(e for e in hass.config_entries.async_entries(DOMAIN) if is_paired(e.data))

        manager = pe.position_estimates(hass, pair.entry_id)
        assert manager is not None
        for address in (LEFT_ADDR, RIGHT_ADDR):
            # Combining within one run keeps the estimate trusted.
            assert manager.beds[address].tracking(["back"])
            assert ent_reg.async_get_entity_id(
                "number", DOMAIN, f"{address}_back_position_estimated"
            )
        # Each bed's positions become its side's, with their ids and buttons.
        sides = {LEFT_ADDR: SIDE_LEFT, RIGHT_ADDR: SIDE_RIGHT}
        assert {
            (position.id, position.name, position.button, *position.targets)
            for position in manager.positions
        } == {
            (position_id, name, button, sides[address])
            for address, positions in saved.items()
            for position_id, (name, button) in positions.items()
        }
        # Two sides' "Reading" are told apart by side; on their own they are refused.
        with pytest.raises(ServiceValidationError):
            manager.position("Reading")
        assert manager.position("Reading", {SIDE_RIGHT}).targets == {SIDE_RIGHT: {"back": 0.0}}
        # Every button keeps its entity ID on the pair's device.
        for position_id, entity_id in buttons.items():
            row = ent_reg.async_get(entity_id)
            assert row is not None
            assert row.unique_id == f"{pair.data[CONF_PAIR_ID]}_saved_position_{position_id}"
            assert row.config_entry_id == pair.entry_id
            assert (row.name, row.disabled_by, row.hidden_by) == registry_settings[entity_id]
        # Both sides estimate the back, so the pair's device can match one to the other.
        pair_id = pair.data[CONF_PAIR_ID]
        parent_device = _device_for_entry_and_identifier(
            dr.async_get(hass), pair.entry_id, (DOMAIN, pair_id)
        )
        assert parent_device is not None
        match_ids = [
            ent_reg.async_get_entity_id("button", DOMAIN, f"{pair_id}_{key}")
            for key in ("move_left_to_match_right", "move_right_to_match_left")
        ]
        for match_id in match_ids:
            row = ent_reg.async_get(match_id) if match_id else None
            assert row is not None and row.device_id == parent_device.id
            assert hass.states.get(row.entity_id).state != "unavailable"

        await async_unpair_entry(hass, pair)
        await hass.async_block_till_done()
        # Matching needs the pair; no bed keeps its buttons.
        assert all(ent_reg.async_get(match_id) is None for match_id in match_ids)
        for entry, address in ((left, LEFT_ADDR), (right, RIGHT_ADDR)):
            manager = pe.position_estimates(hass, entry.entry_id)
            assert manager is not None
            assert manager.beds[address].tracking(["back"])
            assert {
                position.id: (position.name, position.button) for position in manager.positions
            } == saved[address]
            assert all(position.targets == {"bed": {"back": 0.0}} for position in manager.positions)
        # Each bed's buttons are its own again: the same rows, settings kept.
        for entry, address in ((left, LEFT_ADDR), (right, RIGHT_ADDR)):
            for position_id in saved[address]:
                if position_id not in buttons:
                    continue
                row = ent_reg.async_get(buttons[position_id])
                assert row is not None
                assert row.unique_id == f"{address}_saved_position_{position_id}"
                assert row.config_entry_id == entry.entry_id
                assert (row.name, row.disabled_by, row.hidden_by) == registry_settings[row.entity_id]

        # Removing a bed forgets its store; the other bed keeps its own.
        await hass.config_entries.async_remove(left.entry_id)
        await hass.async_block_till_done()
        assert pe.storage_key(LEFT_ADDR) not in hass_storage
        assert pe.storage_key(RIGHT_ADDR) in hass_storage

    async def test_failed_separate_returns_a_side_button_to_the_pair(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """A split that rolls back leaves the moved button row as it was, and a
        split of a pair that is not loaded still moves it (PLAT-1)."""
        from custom_components.adjustable_bed import position_estimate as pe

        ent_reg = er.async_get(hass)
        left = await self._setup_single(hass, LEFT_ADDR, "Seng")
        right = await self._setup_single(hass, RIGHT_ADDR, "Bed 4587")
        manager = pe.position_estimates(hass, left.entry_id)
        assert manager is not None
        bed = manager.beds[LEFT_ADDR]
        bed.configure({"back": (20.0, 10.0)})
        bed.set_reference()
        position_id = manager.save_position("Reading", [bed], button=True).id
        await hass.async_block_till_done()
        button = ent_reg.async_get_entity_id(
            "button", DOMAIN, f"{LEFT_ADDR}_saved_position_{position_id}"
        )
        assert button is not None
        ent_reg.async_update_entity(
            button, new_entity_id="button.my_reading", disabled_by=er.RegistryEntryDisabler.USER
        )
        result = await self._reach_pair_step(hass)
        await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_PAIR_SELECTION: encode_pair_selection(left.entry_id, right.entry_id),
                CONF_NAME: "Master Bed",
            },
        )
        await hass.async_block_till_done()
        pair = next(e for e in hass.config_entries.async_entries(DOMAIN) if is_paired(e.data))
        before = ent_reg.async_get("button.my_reading")
        assert before is not None and before.config_entry_id == pair.entry_id
        # A position of both sides keeps its pair button until the split commits.
        pair_estimates = pe.position_estimates(hass, pair.entry_id)
        assert pair_estimates is not None
        pair_estimates.beds[RIGHT_ADDR].configure({"back": (20.0, 10.0)})
        pair_estimates.beds[RIGHT_ADDR].set_reference()
        both_id = pair_estimates.save_position(
            "TV", pair_estimates.beds.values(), button=True
        ).id
        await hass.async_block_till_done()
        both = ent_reg.async_get_entity_id(
            "button", DOMAIN, f"{pair.data[CONF_PAIR_ID]}_saved_position_{both_id}"
        )
        assert both is not None
        ent_reg.async_update_entity(
            both, new_entity_id="button.my_tv", disabled_by=er.RegistryEntryDisabler.USER
        )
        both_before = ent_reg.async_get("button.my_tv")
        assert both_before is not None

        with (
            patch.object(
                hass.config_entries,
                "async_set_disabled_by",
                side_effect=RuntimeError("injected load failure"),
            ),
            pytest.raises(RuntimeError, match="injected load failure"),
        ):
            await async_unpair_entry(hass, pair)
        await hass.async_block_till_done()

        after = ent_reg.async_get("button.my_reading")
        assert after is not None
        assert (after.id, after.unique_id, after.config_entry_id, after.disabled_by) == (
            before.id,
            before.unique_id,
            pair.entry_id,
            er.RegistryEntryDisabler.USER,
        )
        assert after.device_id == before.device_id
        # A both-sides position's pair button is untouched until the split commits.
        both_after = ent_reg.async_get("button.my_tv")
        assert both_after is not None
        assert (both_after.id, both_after.unique_id, both_after.disabled_by) == (
            both_before.id,
            both_before.unique_id,
            er.RegistryEntryDisabler.USER,
        )
        assert both_after.modified_at == both_before.modified_at
        restored_pair = hass.config_entries.async_get_entry(pair.entry_id)
        assert restored_pair is not None and restored_pair.state == ConfigEntryState.LOADED

        # As after a failed reload: no estimates are loaded for the pair.
        await hass.config_entries.async_unload(pair.entry_id)
        await async_unpair_entry(hass, pair)
        await hass.async_block_till_done()
        moved = ent_reg.async_get("button.my_reading")
        assert moved is not None
        assert (moved.id, moved.unique_id, moved.config_entry_id, moved.disabled_by) == (
            before.id,
            f"{LEFT_ADDR}_saved_position_{position_id}",
            left.entry_id,
            er.RegistryEntryDisabler.USER,
        )

    async def test_split_keeps_current_connection_preferences(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Splitting a provenance-bearing pair keeps the connection preferences
        chosen while combined and restores the side's original bed settings."""
        from custom_components.adjustable_bed.const import (
            CONF_CONNECTION_MODE,
            CONF_IDLE_DISCONNECT_SECONDS,
            SIDE_LEFT,
        )
        from custom_components.adjustable_bed.pairing import with_updated_child

        left = await self._setup_single(hass, LEFT_ADDR, "Seng")
        right = await self._setup_single(hass, RIGHT_ADDR, "Bed 4587")
        left_original = dict(left.data)
        hass.config_entries.async_update_entry(
            left, options={"back_max_angle": 55.0, CONF_IDLE_DISCONNECT_SECONDS: 40}
        )
        await hass.async_block_till_done()
        result = await self._reach_pair_step(hass)
        await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_PAIR_SELECTION: encode_pair_selection(left.entry_id, right.entry_id),
                CONF_NAME: "Master Bed",
            },
        )
        await hass.async_block_till_done()
        pair = next(e for e in hass.config_entries.async_entries(DOMAIN) if is_paired(e.data))

        # Edit the left receiver through Configure, as a user would.
        adapters = {"auto": "Automatic", "hci1": "hci1 (AA:BB:CC:00:00:01)"}
        with patch(
            "custom_components.adjustable_bed.config_flow.get_available_adapters",
            return_value=adapters,
        ):
            options = hass.config_entries.options
            result = await options.async_init(pair.entry_id)
            result = await options.async_configure(
                result["flow_id"], {"next_step_id": "left_settings"}
            )
            result = await options.async_configure(
                result["flow_id"],
                {
                    CONF_PREFERRED_ADAPTER: "hci1",
                    CONF_IDLE_DISCONNECT_SECONDS: 120,
                    CONF_CONNECTION_MODE: "idle",
                },
            )
            assert result["type"] == FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        # A side setting changed while combined still reverts on split.
        hass.config_entries.async_update_entry(
            pair, data=with_updated_child(pair.data, SIDE_LEFT, {CONF_MOTOR_COUNT: 4})
        )
        await hass.async_block_till_done()

        await async_unpair_entry(hass, pair)
        await hass.async_block_till_done()

        restored = hass.config_entries.async_get_entry(left.entry_id)
        assert restored is not None
        assert dict(restored.data) == {
            **left_original,
            CONF_PREFERRED_ADAPTER: "hci1",
            CONF_IDLE_DISCONNECT_SECONDS: 120,
            CONF_CONNECTION_MODE: "idle",
        }
        assert restored.data[CONF_MOTOR_COUNT] == 2
        # The original idle option no longer shadows the retained value.
        assert restored.options == {"back_max_angle": 55.0}
        untouched = hass.config_entries.async_get_entry(right.entry_id)
        assert untouched is not None
        assert untouched.data[CONF_PREFERRED_ADAPTER] == "auto"
        from custom_components.adjustable_bed.const import CONF_PROFILE_ID
        from custom_components.adjustable_bed.profile_id import resolve_profile_id

        for split_entry in (restored, untouched):
            assert split_entry.data[CONF_PROFILE_ID] == resolve_profile_id(split_entry.data)

    async def test_split_keeps_an_earlier_keep_through_setup(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """A Keep recorded on the pair still covers each bed after the split.

        The restored entries run setup (and its migrations) again, which must
        not re-mark them for the upgrade review.
        """
        from custom_components.adjustable_bed.const import (
            BED_TYPE_RICHMAT,
            CONF_PROFILE_REVIEW_KEPT,
            CONF_PROFILE_REVIEW_PENDING,
        )
        from custom_components.adjustable_bed.profile_review import (
            _review,
            profile_review_mark,
        )

        left = await self._setup_single(hass, LEFT_ADDR, "Seng", bed_type=BED_TYPE_RICHMAT)
        right = await self._setup_single(hass, RIGHT_ADDR, "Bed 4587", bed_type=BED_TYPE_RICHMAT)
        result = await self._reach_pair_step(hass)
        await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_PAIR_SELECTION: encode_pair_selection(left.entry_id, right.entry_id),
                CONF_NAME: "Master Bed",
            },
        )
        await hass.async_block_till_done()
        pair = next(e for e in hass.config_entries.async_entries(DOMAIN) if is_paired(e.data))
        apps = sorted(_review(hass, pair.data).choices)
        assert apps
        hass.config_entries.async_update_entry(
            pair,
            data={
                **pair.data,
                CONF_PROFILE_REVIEW_KEPT: {"route": profile_review_mark(pair.data), "apps": apps},
            },
        )
        await hass.async_block_till_done()

        await async_unpair_entry(hass, pair)
        await hass.async_block_till_done()

        for original in (left, right):
            restored = hass.config_entries.async_get_entry(original.entry_id)
            assert restored is not None
            assert restored.state == ConfigEntryState.LOADED
            assert restored.minor_version == pair.minor_version
            assert CONF_PROFILE_REVIEW_PENDING not in restored.data
            assert restored.data[CONF_PROFILE_REVIEW_KEPT] == {
                "route": "richmat:auto",
                "apps": apps,
            }

    async def test_conversion_connect_failure_preserves_originals(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """If no paired child can connect, the originals are NOT absorbed: re-homing
        only happens after a successful connect, so the two single beds stay loaded
        and controllable (owning their rows) while the pair retries. The user is
        never left with no controllable bed."""
        from unittest.mock import patch

        left = await self._setup_single(hass, LEFT_ADDR, "Seng")
        right = await self._setup_single(hass, RIGHT_ADDR, "Bed 4587")

        ent_reg = er.async_get(hass)
        cover_uid = f"{LEFT_ADDR}_back"
        cover_id = ent_reg.async_get_entity_id("cover", DOMAIN, cover_uid)
        assert cover_id is not None
        assert ent_reg.async_get(cover_id).config_entry_id == left.entry_id

        result = await self._reach_pair_step(hass)
        # Make the pair's setup unable to find the beds, so no child connects.
        with patch(
            "custom_components.adjustable_bed.coordinator.bluetooth.async_ble_device_from_address",
            return_value=None,
        ):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {CONF_PAIR_SELECTION: encode_pair_selection(left.entry_id, right.entry_id)},
            )
            await hass.async_block_till_done()

        assert result["type"] == FlowResultType.CREATE_ENTRY
        remaining = {e.entry_id: e for e in hass.config_entries.async_entries(DOMAIN)}
        paired = [e for e in remaining.values() if is_paired(e.data)]
        assert len(paired) == 1
        # The pair exists but is retrying (no side connected).
        assert paired[0].state == ConfigEntryState.SETUP_RETRY

        # The originals were NOT absorbed: they're still configured and LOADED, and
        # still own their entity rows — the user keeps two working beds.
        assert left.entry_id in remaining
        assert right.entry_id in remaining
        assert remaining[left.entry_id].state == ConfigEntryState.LOADED
        assert remaining[right.entry_id].state == ConfigEntryState.LOADED
        after = ent_reg.async_get(cover_id)
        assert after is not None
        assert after.config_entry_id == left.entry_id  # still on the original
        rows = [e for e in ent_reg.entities.values() if e.unique_id == cover_uid]
        assert len(rows) == 1

    async def test_conversion_rehome_failure_does_not_abort_setup(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """A registry error while absorbing ONE side must not propagate (re-homing
        runs after the live coordinator is in hass.data, so a raised exception would
        fail paired setup and leak its open BLE links) nor abort the OTHER side. The
        pair still loads, the failing side's rows are rolled back so it survives as a
        consistent single for the next reload, and the healthy side is absorbed."""
        from unittest.mock import patch

        left = await self._setup_single(hass, LEFT_ADDR, "Seng")
        right = await self._setup_single(hass, RIGHT_ADDR, "Bed 4587")
        failing_id = left.entry_id  # only the left side's removal blows up

        ent_reg = er.async_get(hass)
        left_cover_id = ent_reg.async_get_entity_id("cover", DOMAIN, f"{LEFT_ADDR}_back")
        assert left_cover_id is not None

        orig_remove = hass.config_entries.async_remove

        async def _failing_remove(entry_id):
            if entry_id == failing_id:
                raise RuntimeError("boom")
            return await orig_remove(entry_id)

        result = await self._reach_pair_step(hass)
        with patch.object(hass.config_entries, "async_remove", _failing_remove):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {CONF_PAIR_SELECTION: encode_pair_selection(left.entry_id, right.entry_id)},
            )
            await hass.async_block_till_done()

        assert result["type"] == FlowResultType.CREATE_ENTRY
        remaining = {e.entry_id: e for e in hass.config_entries.async_entries(DOMAIN)}
        paired = [e for e in remaining.values() if is_paired(e.data)]
        assert len(paired) == 1
        pair = paired[0]
        # Setup completed despite the re-home failure (not SETUP_ERROR), and the
        # coordinator is live in hass.data — not leaked by a propagating exception.
        assert pair.state == ConfigEntryState.LOADED
        assert pair.entry_id in hass.data[DOMAIN]
        # Per-side isolation: the failing side survives for a retry on the next
        # reload, while the healthy side is absorbed normally.
        assert left.entry_id in remaining
        assert right.entry_id not in remaining
        # Rollback: the failing side's rows are restored to the still-loaded single
        # (not left pointing at the pair), so it stays a consistent single.
        rolled_back = ent_reg.async_get(left_cover_id)
        assert rolled_back is not None
        assert rolled_back.config_entry_id == left.entry_id

    async def test_conversion_surfaces_unclean_unload(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
        caplog,
    ):
        """If an absorbed single's platforms don't unload cleanly, async_remove
        still removes the entry and returns require_restart (it does not raise) —
        the rows are already re-homed so the side IS absorbed, but the unclean
        unload is surfaced (a warning), not silently swallowed."""
        import logging
        from unittest.mock import patch

        left = await self._setup_single(hass, LEFT_ADDR, "Seng")
        right = await self._setup_single(hass, RIGHT_ADDR, "Bed 4587")

        orig_remove = hass.config_entries.async_remove

        async def _unclean_remove(entry_id):
            await orig_remove(entry_id)  # actually removes the entry
            return {"require_restart": True}  # ...but reports an unclean unload

        result = await self._reach_pair_step(hass)
        with (
            patch.object(hass.config_entries, "async_remove", _unclean_remove),
            caplog.at_level(logging.WARNING),
        ):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {CONF_PAIR_SELECTION: encode_pair_selection(left.entry_id, right.entry_id)},
            )
            await hass.async_block_till_done()

        assert result["type"] == FlowResultType.CREATE_ENTRY
        ids = {e.entry_id for e in hass.config_entries.async_entries(DOMAIN)}
        # Both originals absorbed (removed) despite the unclean-unload signal...
        assert left.entry_id not in ids
        assert right.entry_id not in ids
        # ...and the unclean unload was surfaced, not silently ignored.
        assert "did not unload cleanly" in caplog.text

    async def test_release_absorbed_singles_disconnects_originals(self, hass: HomeAssistant):
        """A single-connection (Octo) pair must release its absorbed originals' BLE
        links BEFORE it connects — Octo keeps its one link alive via PIN keepalive,
        so a still-loaded original would block the paired child (same MAC) and the
        pair would hang in setup retry. The original entry stays loaded (only its
        link is dropped)."""
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        from custom_components.adjustable_bed.coordinator import (
            AdjustableBedCoordinator,
        )
        from custom_components.adjustable_bed.pairing import build_pair_entry_data

        single = MockConfigEntry(
            domain=DOMAIN,
            data={CONF_ADDRESS: LEFT_ADDR, CONF_BED_TYPE: BED_TYPE_OCTO},
            unique_id=LEFT_ADDR,
            version=4,
        )
        single.add_to_hass(hass)
        coord = AdjustableBedCoordinator(hass, single)
        client = MagicMock(is_connected=True)
        client.disconnect = AsyncMock(side_effect=lambda: setattr(client, "is_connected", False))
        coord._client = client
        coord._controller = SimpleNamespace(
            manual_disconnect_strands_connection=False,
            on_connection_release=MagicMock(),
            invalidate_diagnostics=MagicMock(),
            stop_notify=AsyncMock(),
            on_disconnect=MagicMock(),
        )
        hass.data.setdefault(DOMAIN, {})[single.entry_id] = coord

        pair_data = build_pair_entry_data(
            {CONF_ADDRESS: LEFT_ADDR, CONF_BED_TYPE: BED_TYPE_OCTO},
            {CONF_ADDRESS: RIGHT_ADDR, CONF_BED_TYPE: BED_TYPE_OCTO},
            name="Octo pair",
            left_origin=(single.entry_id, single.unique_id),
        )
        pair = MockConfigEntry(
            domain=DOMAIN,
            data=pair_data,
            unique_id=pair_data[CONF_PAIR_ID],
            version=4,
        )
        pair.add_to_hass(hass)

        transferring = await _async_release_absorbed_singles(hass, pair)

        # The absorbed original's link was dropped...
        client.disconnect.assert_awaited_once_with()
        assert transferring == (coord,)
        # ...and cannot reconnect while pair setup is taking over the address.
        assert not await coord.async_connect()
        coord.finish_pairing_transfer()
        connect_attempts = AsyncMock(return_value=True)
        coord._async_connect_attempts_locked = connect_attempts
        assert await coord.async_connect()
        connect_attempts.assert_awaited_once_with(True)
        # ...but the original entry is still present (released, not removed).
        assert single.entry_id in {e.entry_id for e in hass.config_entries.async_entries(DOMAIN)}

    @pytest.mark.parametrize(("standalone_survives", "reload_count"), [(True, 1), (False, 0)])
    async def test_pairing_transfer_defers_pending_capability_reload(
        self,
        hass: HomeAssistant,
        standalone_survives: bool,
        reload_count: int,
    ) -> None:
        """A learned Solace profile reload waits until ownership is settled."""
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        from custom_components.adjustable_bed.coordinator import (
            AdjustableBedCoordinator,
        )

        single = MockConfigEntry(
            domain=DOMAIN,
            data={CONF_ADDRESS: LEFT_ADDR, CONF_BED_TYPE: BED_TYPE_SOLACE},
            unique_id=LEFT_ADDR,
            version=4,
        )
        single.add_to_hass(hass)
        coord = AdjustableBedCoordinator(hass, single)
        client = MagicMock(is_connected=True)
        client.disconnect = AsyncMock(side_effect=lambda: setattr(client, "is_connected", False))
        coord._client = client
        coord._controller = SimpleNamespace(
            manual_disconnect_strands_connection=False,
            on_connection_release=MagicMock(),
            invalidate_diagnostics=MagicMock(),
            stop_notify=AsyncMock(),
            on_disconnect=MagicMock(),
        )
        coord._pending_capability_reload = True
        hass.data.setdefault(DOMAIN, {})[single.entry_id] = coord

        with patch.object(
            hass.config_entries,
            "async_reload",
            new_callable=AsyncMock,
        ) as reload_entry:
            assert await coord.async_release_for_pairing_transfer()
            await hass.async_block_till_done()

            reload_entry.assert_not_awaited()
            if not standalone_survives:
                hass.data[DOMAIN].pop(single.entry_id)

            coord.finish_pairing_transfer()
            await hass.async_block_till_done()

            assert reload_entry.await_count == reload_count

    async def test_release_refuses_to_strand_pairing_only_original(self, hass: HomeAssistant):
        """A live pairing-window-only receiver must remain under its original entry."""
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        from custom_components.adjustable_bed.coordinator import (
            AdjustableBedCoordinator,
        )
        from custom_components.adjustable_bed.pairing import build_pair_entry_data

        single = MockConfigEntry(
            domain=DOMAIN,
            title="Pairing-only bed",
            data={CONF_ADDRESS: LEFT_ADDR, CONF_BED_TYPE: BED_TYPE_LEGGETT_GEN2},
            unique_id=LEFT_ADDR,
            version=4,
        )
        single.add_to_hass(hass)
        coord = AdjustableBedCoordinator(hass, single)
        coord._client = MagicMock(is_connected=True)
        coord._controller = SimpleNamespace(manual_disconnect_strands_connection=True)
        hass.data.setdefault(DOMAIN, {})[single.entry_id] = coord
        pair_data = build_pair_entry_data(
            {CONF_ADDRESS: LEFT_ADDR, CONF_BED_TYPE: BED_TYPE_LEGGETT_GEN2},
            {CONF_ADDRESS: RIGHT_ADDR, CONF_BED_TYPE: BED_TYPE_LEGGETT_GEN2},
            name="Pair",
            left_origin=(single.entry_id, single.unique_id),
        )
        pair = MockConfigEntry(
            domain=DOMAIN,
            data=pair_data,
            unique_id=pair_data[CONF_PAIR_ID],
            version=4,
        )
        pair.add_to_hass(hass)

        with raises_key("pair_side_busy", ConfigEntryNotReady):
            await _async_release_absorbed_singles(hass, pair)

        assert coord.is_connected

    async def test_release_failure_clears_started_pairing_transfer(self, hass: HomeAssistant):
        """A release that leaves its link up must not leave reconnects latched off."""
        from unittest.mock import MagicMock

        from custom_components.adjustable_bed.coordinator import (
            AdjustableBedCoordinator,
        )
        from custom_components.adjustable_bed.pairing import build_pair_entry_data

        single = MockConfigEntry(
            domain=DOMAIN,
            title="Still connected bed",
            data={CONF_ADDRESS: LEFT_ADDR, CONF_BED_TYPE: BED_TYPE_OCTO},
            unique_id=LEFT_ADDR,
            version=4,
        )
        single.add_to_hass(hass)
        coord = AdjustableBedCoordinator(hass, single)
        coord._client = MagicMock(is_connected=True)
        coord.async_release_for_pairing_transfer = AsyncMock(return_value=True)
        coord.finish_pairing_transfer = MagicMock()
        hass.data.setdefault(DOMAIN, {})[single.entry_id] = coord
        pair_data = build_pair_entry_data(
            {CONF_ADDRESS: LEFT_ADDR, CONF_BED_TYPE: BED_TYPE_OCTO},
            {CONF_ADDRESS: RIGHT_ADDR, CONF_BED_TYPE: BED_TYPE_OCTO},
            name="Pair",
            left_origin=(single.entry_id, single.unique_id),
        )
        pair = MockConfigEntry(
            domain=DOMAIN,
            data=pair_data,
            unique_id=pair_data[CONF_PAIR_ID],
            version=4,
        )
        pair.add_to_hass(hass)

        with raises_key("pair_side_busy", ConfigEntryNotReady):
            await _async_release_absorbed_singles(hass, pair)

        coord.finish_pairing_transfer.assert_called_once_with()

    async def test_release_rechecks_pairing_only_safety_under_connection_lock(
        self, hass: HomeAssistant
    ):
        """An automatic reconnect completed while takeover waits is not torn down."""
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        from custom_components.adjustable_bed.coordinator import (
            AdjustableBedCoordinator,
        )
        from custom_components.adjustable_bed.pairing import build_pair_entry_data

        single = MockConfigEntry(
            domain=DOMAIN,
            title="Pairing-only bed",
            data={CONF_ADDRESS: LEFT_ADDR, CONF_BED_TYPE: BED_TYPE_LEGGETT_GEN2},
            unique_id=LEFT_ADDR,
            version=4,
        )
        single.add_to_hass(hass)
        coord = AdjustableBedCoordinator(hass, single)
        hass.data.setdefault(DOMAIN, {})[single.entry_id] = coord
        pair_data = build_pair_entry_data(
            {CONF_ADDRESS: LEFT_ADDR, CONF_BED_TYPE: BED_TYPE_LEGGETT_GEN2},
            {CONF_ADDRESS: RIGHT_ADDR, CONF_BED_TYPE: BED_TYPE_LEGGETT_GEN2},
            name="Pair",
            left_origin=(single.entry_id, single.unique_id),
        )
        pair = MockConfigEntry(
            domain=DOMAIN,
            data=pair_data,
            unique_id=pair_data[CONF_PAIR_ID],
            version=4,
        )
        pair.add_to_hass(hass)

        await coord._lock.acquire()
        release_task = asyncio.create_task(_async_release_absorbed_singles(hass, pair))
        await asyncio.sleep(0)
        assert not release_task.done()

        coord._client = MagicMock(is_connected=True)
        coord._controller = SimpleNamespace(manual_disconnect_strands_connection=True)
        coord._lock.release()

        with raises_key("pair_side_busy", ConfigEntryNotReady):
            await release_task
        assert coord.is_connected

    async def test_pair_setup_bounds_absorbed_single_release(self, hass: HomeAssistant):
        """A stalled original-link teardown shares the paired setup deadline."""
        cancelled = False

        async def stalled_release(*_args):
            nonlocal cancelled
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled = True
                raise

        entry = _paired_entry(hass)
        with (
            patch(
                "custom_components.adjustable_bed._async_release_absorbed_singles",
                side_effect=stalled_release,
            ),
            patch("custom_components.adjustable_bed.SETUP_TIMEOUT", 0.01),
            raises_key("setup_timed_out", ConfigEntryNotReady),
        ):
            await _async_setup_paired_entry(hass, entry)

        assert cancelled is True

    async def test_cancelled_pairing_release_restores_live_original(
        self, hass: HomeAssistant
    ) -> None:
        """A timed-out teardown restores tasks on the original live link."""
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        from custom_components.adjustable_bed.coordinator import (
            AdjustableBedCoordinator,
        )

        single = MockConfigEntry(
            domain=DOMAIN,
            data={CONF_ADDRESS: LEFT_ADDR, CONF_BED_TYPE: BED_TYPE_OCTO},
            unique_id=LEFT_ADDR,
            version=4,
        )
        single.add_to_hass(hass)
        coord = AdjustableBedCoordinator(hass, single)
        disconnect_started = asyncio.Event()

        async def stalled_disconnect() -> None:
            disconnect_started.set()
            await asyncio.Event().wait()

        client = MagicMock(is_connected=True)
        client.disconnect = AsyncMock(side_effect=stalled_disconnect)
        controller = SimpleNamespace(
            manual_disconnect_strands_connection=False,
            on_connection_release=MagicMock(),
            invalidate_diagnostics=MagicMock(),
            requires_notification_channel=True,
            stop_notify=AsyncMock(),
            start_notify=AsyncMock(),
            stop_keepalive=AsyncMock(),
            async_resume_session=AsyncMock(),
            restore_notifications_after_cancel=True,
        )
        coord._client = client
        coord._controller = controller
        # A live link finished start-up; one that never did loses its controller.
        coord._link_ready = True

        release = asyncio.create_task(coord.async_release_for_pairing_transfer())
        await disconnect_started.wait()
        release.cancel()
        with pytest.raises(asyncio.CancelledError):
            await release

        assert coord.is_connected
        assert coord._controller is controller
        assert coord._pairing_transfer_active is False
        controller.stop_keepalive.assert_awaited_once_with()
        controller.stop_notify.assert_awaited_once_with()
        controller.start_notify.assert_awaited_once_with(None)
        controller.async_resume_session.assert_awaited_once_with()
        # Let teardown's shutdown disconnect instead of stalling for 5s.
        client.disconnect.side_effect = None

    async def test_cancelled_pairing_release_bounds_original_restoration(
        self, hass: HomeAssistant
    ) -> None:
        """A stalled task restoration cannot extend the paired setup deadline."""
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        from custom_components.adjustable_bed.coordinator import (
            AdjustableBedCoordinator,
        )

        single = MockConfigEntry(
            domain=DOMAIN,
            data={CONF_ADDRESS: LEFT_ADDR, CONF_BED_TYPE: BED_TYPE_OCTO},
            unique_id=LEFT_ADDR,
            version=4,
        )
        single.add_to_hass(hass)
        coord = AdjustableBedCoordinator(hass, single)
        disconnect_started = asyncio.Event()
        restoration_started = asyncio.Event()

        async def stalled_disconnect() -> None:
            disconnect_started.set()
            await asyncio.Event().wait()

        async def stalled_start_notify(*_args) -> None:
            restoration_started.set()
            await asyncio.Event().wait()

        client = MagicMock(is_connected=True)
        client.disconnect = AsyncMock(side_effect=stalled_disconnect)
        controller = SimpleNamespace(
            manual_disconnect_strands_connection=False,
            on_connection_release=MagicMock(),
            invalidate_diagnostics=MagicMock(),
            requires_notification_channel=True,
            stop_notify=AsyncMock(),
            start_notify=AsyncMock(side_effect=stalled_start_notify),
            stop_keepalive=AsyncMock(),
            async_resume_session=AsyncMock(),
            restore_notifications_after_cancel=True,
        )
        coord._client = client
        coord._controller = controller
        # A live link finished start-up; one that never did loses its controller.
        coord._link_ready = True

        with patch(
            "custom_components.adjustable_bed.coordinator_connection._PAIRING_RELEASE_RESTORE_TIMEOUT",
            0.01,
        ):
            release = asyncio.create_task(coord.async_release_for_pairing_transfer())
            await disconnect_started.wait()
            release.cancel()
            await restoration_started.wait()
            with pytest.raises(asyncio.CancelledError):
                async with asyncio.timeout(0.5):
                    await release

        assert coord.is_connected
        assert coord._pairing_transfer_active is False
        controller.start_notify.assert_awaited_once_with(None)
        controller.async_resume_session.assert_not_awaited()
        # Let teardown's shutdown disconnect instead of stalling for 5s.
        client.disconnect.side_effect = None

    async def test_conversion_retries_contended_side_after_absorb(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Release both originals before concurrent setup; retry a contended
        side after absorption if that best-effort release wasn't sufficient."""
        from unittest.mock import MagicMock, patch

        from custom_components.adjustable_bed.coordinator import (
            AdjustableBedCoordinator,
        )

        left = await self._setup_single(hass, LEFT_ADDR, "Seng")
        right = await self._setup_single(hass, RIGHT_ADDR, "Bed 4587")

        releases = [
            AsyncMock(wraps=hass.data[DOMAIN][entry.entry_id].async_release_for_pairing_transfer)
            for entry in (left, right)
        ]
        calls: dict[str, int] = {}

        async def fake_connect(self):
            for release in releases:
                assert release.await_args_list[0].args == ()
            calls[self.address] = calls.get(self.address, 0) + 1
            # The left child's FIRST connect fails (the old link hasn't been
            # released by the transport yet); every other connect, including the post-absorb
            # retry — succeeds and marks the link live.
            if self.address == LEFT_ADDR and calls[self.address] == 1:
                return False
            client = MagicMock()
            client.is_connected = True
            self._client = client
            return True

        result = await self._reach_pair_step(hass)
        with (
            patch.object(AdjustableBedCoordinator, "async_connect", fake_connect),
            patch.object(
                hass.data[DOMAIN][left.entry_id],
                "async_release_for_pairing_transfer",
                releases[0],
            ),
            patch.object(
                hass.data[DOMAIN][right.entry_id],
                "async_release_for_pairing_transfer",
                releases[1],
            ),
        ):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {CONF_PAIR_SELECTION: encode_pair_selection(left.entry_id, right.entry_id)},
            )
            await hass.async_block_till_done()

        assert result["type"] == FlowResultType.CREATE_ENTRY
        # The left child was retried after the absorb (initial fail + one retry);
        # the already-connected right child was not retried.
        assert calls.get(LEFT_ADDR, 0) == 2
        assert calls.get(RIGHT_ADDR, 0) == 1

    async def test_conversion_retry_is_bounded_by_timeout(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """The post-absorb retry is bounded by SETUP_TIMEOUT like the initial
        connect, so a hanging reconnect can't block setup — it falls back to
        offline-prime and the pair still loads."""
        import asyncio
        from unittest.mock import MagicMock, patch

        from custom_components.adjustable_bed.coordinator import (
            AdjustableBedCoordinator,
        )

        left = await self._setup_single(hass, LEFT_ADDR, "Seng")
        right = await self._setup_single(hass, RIGHT_ADDR, "Bed 4587")

        calls: dict[str, int] = {}
        retry_cancelled = False

        async def fake_connect(self):
            nonlocal retry_cancelled
            calls[self.address] = calls.get(self.address, 0) + 1
            if self.address == LEFT_ADDR:
                if calls[self.address] == 1:
                    return False  # initial connect fails (contention)
                try:
                    await asyncio.sleep(1)  # retry hangs — must be cut off by timeout
                except asyncio.CancelledError:
                    retry_cancelled = True  # the SETUP_TIMEOUT guard fired
                    raise
                return True
            client = MagicMock()
            client.is_connected = True
            self._client = client
            return True

        result = await self._reach_pair_step(hass)
        with (
            patch.object(AdjustableBedCoordinator, "async_connect", fake_connect),
            patch("custom_components.adjustable_bed.SETUP_TIMEOUT", 0.2),
        ):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {CONF_PAIR_SELECTION: encode_pair_selection(left.entry_id, right.entry_id)},
            )
            await hass.async_block_till_done()

        assert result["type"] == FlowResultType.CREATE_ENTRY
        # The hanging retry was attempted, then deterministically cancelled by the
        # SETUP_TIMEOUT guard (not allowed to return after the long sleep), without
        # blocking setup.
        assert calls.get(LEFT_ADDR, 0) == 2
        assert retry_cancelled is True
        paired = [e for e in hass.config_entries.async_entries(DOMAIN) if is_paired(e.data)]
        assert len(paired) == 1
        assert paired[0].state == ConfigEntryState.LOADED


class TestSideServiceRouting:
    """The left/right/both service field routes correctly."""

    async def test_side_left_rejected_on_single_bed(
        self,
        hass: HomeAssistant,
        mock_config_entry,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """A single bed rejects a left/right side with a clean error."""
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()

        devices = dr.async_entries_for_config_entry(dr.async_get(hass), mock_config_entry.entry_id)
        assert devices
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                DOMAIN,
                "stop_all",
                {"device_id": [devices[0].id], "side": SIDE_LEFT},
                blocking=True,
            )

    async def test_stop_all_sides_on_paired_bed(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """stop_all with both/left/right is accepted on a paired bed."""
        entry = _paired_entry(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        parent = _device_for_entry_and_identifier(
            dr.async_get(hass), entry.entry_id, (DOMAIN, PAIR_ID)
        )
        assert parent is not None
        for side in ("both", SIDE_LEFT, SIDE_RIGHT):
            await hass.services.async_call(
                DOMAIN,
                "stop_all",
                {"device_id": [parent.id], "side": side},
                blocking=True,
            )

    async def test_preset_preflight_uses_offline_controller_no_connect(self, hass: HomeAssistant):
        """goto_preset on a paired Octo validates EVERY side from its offline
        capability snapshot WITHOUT connecting — connecting each side to preflight
        would momentarily hold two BLE links, which the single-connection profile
        must never do (#390)."""
        from unittest.mock import AsyncMock

        from custom_components.adjustable_bed import (
            _async_ensure_paired_device_registry,
            async_register_services,
        )
        from custom_components.adjustable_bed.paired_coordinator import (
            PairedBedCoordinator,
        )

        snap = {
            "has_pin": False,
            "pin_locked": False,
            "has_lights": True,
            "has_rgbwi": False,
            "rgbwi_value_type": None,
            "memory_count": 4,
            "discovered_motor_count": 2,
            "has_synchro": False,
        }
        data = _paired_entry_data()
        data[CONF_BED_TYPE] = BED_TYPE_OCTO
        for child in data[CONF_PAIR_CHILDREN]:
            child[CONF_BED_TYPE] = BED_TYPE_OCTO
            child["capabilities"] = {"octo": snap}
        entry = MockConfigEntry(
            domain=DOMAIN,
            data=data,
            unique_id="pair_octo_svc",
            entry_id="pair_octo_svc",
            version=4,
        )
        entry.add_to_hass(hass)
        entry.mock_state(hass, ConfigEntryState.LOADED)
        children = _build_paired_children(hass, entry)
        for child in children.values():
            await child.async_prime_offline_controller()
            assert child.capability_controller is not None
            # Spy on the preflight's connect path (idle reconnect).
            child.async_ensure_connected = AsyncMock(return_value=True)
        coordinator = PairedBedCoordinator(hass, entry, children)
        # Skip the real fan-out (Phase 2 execution) — we're asserting on preflight.
        coordinator.async_execute_controller_command = AsyncMock()
        hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
        _async_ensure_paired_device_registry(hass, entry, coordinator)
        await async_register_services(hass)

        parent = _device_for_entry_and_identifier(
            dr.async_get(hass), entry.entry_id, (DOMAIN, PAIR_ID)
        )
        assert parent is not None
        await hass.services.async_call(
            DOMAIN,
            "goto_preset",
            {"device_id": [parent.id], "side": "both", "preset": 1},
            blocking=True,
        )

        # Preflight validated from the offline snapshot — neither side was connected.
        for child in children.values():
            child.async_ensure_connected.assert_not_awaited()
        # ...and the command still fanned out for execution.
        coordinator.async_execute_controller_command.assert_awaited()

        # save_preset shares the same no-connect preflight (it validates
        # supports_memory_programming). This snapshot reports four slots, so the
        # validation passes and the command fans out - still read entirely from
        # the offline controller, without connecting either side.
        for child in children.values():
            child.async_ensure_connected.reset_mock()
        coordinator.async_execute_controller_command.reset_mock()
        await hass.services.async_call(
            DOMAIN,
            "save_preset",
            {"device_id": [parent.id], "side": "both", "preset": 1},
            blocking=True,
        )
        for child in children.values():
            child.async_ensure_connected.assert_not_awaited()
        coordinator.async_execute_controller_command.assert_awaited()

    async def test_preset_preflight_rejects_from_snapshot_without_connecting(
        self, hass: HomeAssistant
    ):
        """A side whose snapshot reports no memory is rejected from that snapshot
        alone: the preflight must never connect a side just to find out (#390)."""
        from unittest.mock import AsyncMock

        from custom_components.adjustable_bed import (
            _async_ensure_paired_device_registry,
            async_register_services,
        )
        from custom_components.adjustable_bed.paired_coordinator import (
            PairedBedCoordinator,
        )

        snap = {
            "has_pin": False,
            "pin_locked": False,
            "has_lights": True,
            "has_rgbwi": False,
            "rgbwi_value_type": None,
            "memory_count": 0,  # this receiver has no memory slots at all
            "discovered_motor_count": 2,
            "has_synchro": False,
        }
        data = _paired_entry_data()
        data[CONF_BED_TYPE] = BED_TYPE_OCTO
        for child in data[CONF_PAIR_CHILDREN]:
            child[CONF_BED_TYPE] = BED_TYPE_OCTO
            child["capabilities"] = {"octo": snap}
        entry = MockConfigEntry(
            domain=DOMAIN,
            data=data,
            unique_id="pair_octo_nomem",
            entry_id="pair_octo_nomem",
            version=4,
        )
        entry.add_to_hass(hass)
        entry.mock_state(hass, ConfigEntryState.LOADED)
        children = _build_paired_children(hass, entry)
        for child in children.values():
            await child.async_prime_offline_controller()
            child.async_ensure_connected = AsyncMock(return_value=True)
        coordinator = PairedBedCoordinator(hass, entry, children)
        coordinator.async_execute_controller_command = AsyncMock()
        hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
        _async_ensure_paired_device_registry(hass, entry, coordinator)
        await async_register_services(hass)

        parent = _device_for_entry_and_identifier(
            dr.async_get(hass), entry.entry_id, (DOMAIN, PAIR_ID)
        )
        assert parent is not None
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(
                DOMAIN,
                "save_preset",
                {"device_id": [parent.id], "side": "both", "preset": 1},
                blocking=True,
            )
        for child in children.values():
            child.async_ensure_connected.assert_not_awaited()
        coordinator.async_execute_controller_command.assert_not_awaited()

    async def test_per_motor_services_accept_paired_parent(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """Per-motor services accept the parent and default to both sides."""
        entry = _paired_entry(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        parent = _device_for_entry_and_identifier(
            dr.async_get(hass), entry.entry_id, (DOMAIN, PAIR_ID)
        )
        assert parent is not None

        # This fixture disables angle sensing, so set_position still rejects the
        # request for its normal capability reason, not because the target is a
        # paired parent.
        with raises_key("angle_sensing_disabled", ServiceValidationError):
            await hass.services.async_call(
                DOMAIN,
                "set_position",
                {"device_id": [parent.id], "motor": "back", "position": 50},
                blocking=True,
            )
        await hass.services.async_call(
            DOMAIN,
            "timed_move",
            {
                "device_id": [parent.id],
                "motor": "back",
                "direction": "up",
                "duration_ms": 1000,
            },
            blocking=True,
        )

    async def test_set_position_parent_preflights_and_targets_both(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """set_position validates both sides before paired fan-out."""
        from unittest.mock import AsyncMock

        data = _paired_entry_data()
        for child in data[CONF_PAIR_CHILDREN]:
            child[CONF_DISABLE_ANGLE_SENSING] = False
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Master Bed",
            data=data,
            unique_id=PAIR_ID,
            version=4,
        )
        entry.add_to_hass(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        coordinator = hass.data[DOMAIN][entry.entry_id]
        from custom_components.adjustable_bed.beds.linak.protocol import (
            LinakCapabilitySnapshot,
            LinakProfile,
        )

        for child in coordinator.children.values():
            child.controller._capabilities = LinakCapabilitySnapshot.from_mapping(
                LINAK_ADVANCED_SNAPSHOT,
                profile=LinakProfile.BED_CONTROL,
            )
        coordinator.async_run_child_operation = AsyncMock()
        parent = _device_for_entry_and_identifier(
            dr.async_get(hass), entry.entry_id, (DOMAIN, PAIR_ID)
        )
        assert parent is not None

        await hass.services.async_call(
            DOMAIN,
            "set_position",
            {"device_id": [parent.id], "motor": "back", "position": 20},
            blocking=True,
        )
        coordinator.async_run_child_operation.assert_awaited_once()
        assert coordinator.async_run_child_operation.await_args.kwargs["side"] == SIDE_BOTH

    async def test_timed_move_both_aborts_if_right_preflight_fails(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        """An invalid right side prevents a valid left side from moving."""
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        entry = _paired_entry(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        coordinator = hass.data[DOMAIN][entry.entry_id]
        coordinator.children[SIDE_RIGHT]._controller = SimpleNamespace(
            motor_control_specs=(), requires_disconnected_transport=False
        )
        coordinator.async_run_child_operation = AsyncMock()
        parent = _device_for_entry_and_identifier(
            dr.async_get(hass), entry.entry_id, (DOMAIN, PAIR_ID)
        )
        assert parent is not None

        with raises_key("invalid_motor_for_bed_type", ServiceValidationError):
            await hass.services.async_call(
                DOMAIN,
                "timed_move",
                {
                    "device_id": [parent.id],
                    "side": SIDE_BOTH,
                    "motor": "back",
                    "direction": "up",
                    "duration_ms": 1000,
                },
                blocking=True,
            )
        coordinator.async_run_child_operation.assert_not_awaited()

    @pytest.mark.parametrize("scheduler_resource", [None, "motor:*"])
    async def test_combined_motor_buttons_use_side_spec_functions(self, scheduler_resource):
        """The combined both-sides motor buttons carry each side's OWN
        MotorControlSpec functions, so a 3/4-motor Octo's head/feet buttons drive
        the mapped extra motors (_move_motor3/4), not the generic move_head/feet
        (motors 1/2)."""
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        from custom_components.adjustable_bed.beds.entity_specs import MotorControlSpec
        from custom_components.adjustable_bed.button import (
            PairedBedCombinedMotorButton,
            _combined_motor_buttons_for,
        )

        motor3_up = AsyncMock(name="motor3_up")
        head_spec = MotorControlSpec(
            key="head",
            translation_key="head",
            open_fn=motor3_up,
            close_fn=MagicMock(),
            stop_fn=MagicMock(),
            position_key="back",
            scheduler_resource=scheduler_resource,
        )
        back_spec = MotorControlSpec(
            key="back",
            translation_key="back",
            open_fn=MagicMock(),
            close_fn=MagicMock(),
            stop_fn=MagicMock(),
        )
        back_legs_spec = MotorControlSpec(
            key="back_legs",
            translation_key="back_legs",
            open_fn=MagicMock(),
            close_fn=MagicMock(),
            stop_fn=MagicMock(),
        )

        # The button carries the spec's open_fn (the mapped per-side motor) and
        # keeps the same unique_id as before (no entity churn).
        coord = MagicMock(pair_id="pair_x", device_info={})
        btn = PairedBedCombinedMotorButton(coord, head_spec, "up")
        assert btn._move_fn is motor3_up
        assert btn.extra_state_attributes == {}
        coord.async_execute_controller_command = AsyncMock()
        await btn.async_press()
        coord.async_execute_controller_command.assert_awaited_once_with(
            ANY,
            side="both",
            cancel_running=True,
            resource=scheduler_resource or "motor:back",
        )
        side = SimpleNamespace()
        await coord.async_execute_controller_command.await_args.args[0](side)
        motor3_up.assert_awaited_once_with(side)
        assert btn._attr_unique_id == "pair_x_head_up_both"

        # The builder intersects each side's specs and builds from THEM, not from
        # generic COVER_DESCRIPTIONS.
        left_controller = SimpleNamespace(
            supports_motor_control=True,
            has_discrete_motor_control=False,
            motor_control_specs=[head_spec, back_spec, back_legs_spec],
            shown_motor_control_specs=(head_spec, back_spec, back_legs_spec),
        )
        right_controller = SimpleNamespace(
            supports_motor_control=True,
            has_discrete_motor_control=False,
            motor_control_specs=[head_spec, back_legs_spec],
            shown_motor_control_specs=(head_spec, back_legs_spec),
        )
        left = SimpleNamespace(controller_side=None, capability_controller=left_controller)
        right = SimpleNamespace(controller_side=None, capability_controller=right_controller)
        buttons = _combined_motor_buttons_for(coord, [left, right])
        head_up = next(b for b in buttons if b._attr_unique_id == "pair_x_head_up_both")
        assert head_up._move_fn is motor3_up
        back_legs_up = next(b for b in buttons if b._attr_unique_id == "pair_x_back_legs_up_both")
        assert back_legs_up._attr_translation_key == "back_legs_up"
        assert not any(button._attr_unique_id == "pair_x_back_up_both" for button in buttons)

        # A known left side is not enough to advertise a both-sides action. The
        # other side could have a different capability surface, so suppress all
        # combined motor controls until both sources are known.
        unknown = SimpleNamespace(controller_side=None, capability_controller=None)
        assert _combined_motor_buttons_for(coord, [left, unknown]) == []

    def test_combined_app_holds_intersect_direction_and_timing_metadata(self):
        """Both sides must declare the same held route and cadence per direction."""
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        from custom_components.adjustable_bed.beds.entity_specs import (
            ControllerMotorHoldSpec,
            MotorControlSpec,
        )
        from custom_components.adjustable_bed.button import _combined_motor_buttons_for

        def motor_spec(hold):
            return MotorControlSpec(
                key="head",
                translation_key="head",
                open_fn=AsyncMock(),
                close_fn=AsyncMock(),
                stop_fn=AsyncMock(),
                hold=hold,
            )

        def make_combined(left_hold, right_hold):
            left_spec = motor_spec(left_hold)
            right_spec = motor_spec(right_hold)
            left = SimpleNamespace(controller_side=None,
                capability_controller=SimpleNamespace(
                    supports_motor_control=True,
                    has_discrete_motor_control=False,
                    motor_control_specs=[left_spec],
                    shown_motor_control_specs=(left_spec,),
                )
            )
            right = SimpleNamespace(controller_side=None,
                capability_controller=SimpleNamespace(
                    supports_motor_control=True,
                    has_discrete_motor_control=False,
                    motor_control_specs=[right_spec],
                    shown_motor_control_specs=(right_spec,),
                )
            )
            coord = MagicMock(
                pair_id="pair_x",
                device_info={},
                connection_mode=PAIR_CONNECTION_MODE_CONCURRENT,
            )
            coord.children = {
                SIDE_LEFT: SimpleNamespace(controller_side=None,
                    bed_type=BED_TYPE_OCTO, capability_controller=left.capability_controller
                ),
                SIDE_RIGHT: SimpleNamespace(controller_side=None,
                    bed_type=BED_TYPE_OCTO, capability_controller=right.capability_controller
                ),
            }
            return coord, _combined_motor_buttons_for(coord, [left, right])

        def combined(left_hold, right_hold):
            coord, buttons = make_combined(left_hold, right_hold)
            return {
                button._direction: button.extra_state_attributes
                for button in buttons
                if button._motor_key == "head"
            }

        matched = ControllerMotorHoldSpec("headUp", "headDown", 100, 100)
        assert combined(matched, matched) == {
            "up": {
                "held_control": "headUp",
                "hold_start_delay_ms": 100,
                "hold_release_delay_ms": 100,
            },
            "down": {
                "held_control": "headDown",
                "hold_start_delay_ms": 100,
                "hold_release_delay_ms": 100,
            },
        }

        direction_mismatch = ControllerMotorHoldSpec("headUp", "otherDown", 100, 100)
        assert combined(matched, direction_mismatch) == {
            "up": {
                "held_control": "headUp",
                "hold_start_delay_ms": 100,
                "hold_release_delay_ms": 100,
            },
            "down": {},
        }

        timing_mismatch = ControllerMotorHoldSpec("headUp", "headDown", 100, 200)
        assert combined(matched, timing_mismatch) == {"up": {}, "down": {}}
        assert combined(matched, None) == {"up": {}, "down": {}}

        coord, buttons = make_combined(matched, matched)
        up_button = next(
            button
            for button in buttons
            if button._motor_key == "head" and button._direction == "up"
        )
        assert up_button.extra_state_attributes["held_control"] == "headUp"
        coord.connection_mode = PAIR_CONNECTION_MODE_SEQUENTIAL
        assert "held_control" not in up_button.extra_state_attributes
        coord.connection_mode = PAIR_CONNECTION_MODE_CONCURRENT
        assert up_button.extra_state_attributes["held_control"] == "headUp"


class TestPairedReceiverSettings:
    @pytest.mark.parametrize("failed_release", [False, True])
    async def test_timed_pair_failure_stops_both_and_reports_failed_cleanup(
        self, hass, mock_coordinator_connected, enable_custom_integrations, failed_release
    ):
        from bleak.exc import BleakError

        from custom_components.adjustable_bed.beds.octo.controller import OctoStar2Controller
        from custom_components.adjustable_bed.paired_coordinator import PairedSideError

        entry = _paired_entry(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        pair = hass.data[DOMAIN][entry.entry_id]
        left, right = pair.children[SIDE_LEFT], pair.children[SIDE_RIGHT]
        right_started = asyncio.Event()

        async def fail_write(*_args, **_kwargs):
            await right_started.wait()
            raise BleakError("movement failed")

        async def wait_for_stop(*_args, **_kwargs):
            right_started.set()
            await right.cancel_command.wait()

        for child, write in ((left, fail_write), (right, wait_for_stop)):
            child._controller = OctoStar2Controller(child)
            child._controller.write_command = AsyncMock(side_effect=write)
            child._controller.stop_all = AsyncMock()
        if failed_release:
            left.controller.stop_all.side_effect = BleakError("release failed")
        parent = _device_for_entry_and_identifier(
            dr.async_get(hass), entry.entry_id, (DOMAIN, PAIR_ID)
        )
        async with asyncio.timeout(1):
            with pytest.raises(PairedSideError) as failure:
                await hass.services.async_call(
                    DOMAIN,
                    "timed_move",
                    {
                        "device_id": [parent.id],
                        "side": SIDE_BOTH,
                        "motor": "back",
                        "direction": "up",
                        "duration_ms": 1000,
                    },
                    blocking=True,
                )
        assert "left" in failure.value.side_errors
        assert ("left (stop)" in failure.value.side_errors) is failed_release
        left.controller.stop_all.assert_awaited()
        right.controller.stop_all.assert_awaited()
        assert left._command_scheduler.diagnostics["active_intents"] == []
        assert right._command_scheduler.diagnostics["active_intents"] == []

    @pytest.mark.parametrize("release_during_setup", [False, True])
    async def test_common_timed_window_keeps_each_receiver_cadence_and_cancellation(
        self, hass, mock_coordinator_connected, enable_custom_integrations, release_during_setup
    ):
        from custom_components.adjustable_bed.beds.octo.controller import OctoStar2Controller

        entry = _paired_entry(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        pair = hass.data[DOMAIN][entry.entry_id]
        for child, count, delay in zip(pair.children.values(), (3, 7), (50, 500), strict=True):
            child._controller = OctoStar2Controller(child)
            child._controller.write_command = AsyncMock()
            child._motor_pulse_count = count
            child._motor_pulse_delay_ms = delay
        parent = _device_for_entry_and_identifier(
            dr.async_get(hass), entry.entry_id, (DOMAIN, PAIR_ID)
        )
        preparing, prepared = asyncio.Event(), asyncio.Event()
        if release_during_setup:
            child = pair.children[SIDE_LEFT]

            async def cold_prepare(_name):
                preparing.set()
                await prepared.wait()
                return child.controller

            child._async_prepare_controller_operation = AsyncMock(side_effect=cold_prepare)
        movement = hass.async_create_task(
            hass.services.async_call(
                DOMAIN,
                "timed_move",
                {
                    "device_id": [parent.id],
                    "side": SIDE_BOTH,
                    "motor": "back",
                    "direction": "up",
                    "duration_ms": 1000,
                },
                blocking=True,
            )
        )
        stop = None
        try:
            async with asyncio.timeout(1):
                if release_during_setup:
                    await preparing.wait()
                    stop = hass.async_create_task(pair.async_stop_command())
                    await asyncio.sleep(0)
                    prepared.set()
                await movement
                if stop is not None:
                    await stop
            for child, count, delay, planned in zip(
                pair.children.values(), (3, 7), (50, 500), (21, 3), strict=True
            ):
                if release_during_setup:
                    # The left side was still preparing when release arrived.
                    if child is pair.children[SIDE_LEFT]:
                        child.controller.write_command.assert_not_awaited()
                else:
                    writes = child.controller.write_command.await_args_list
                    assert len(writes) == 1
                    assert writes[0].kwargs["repeat_count"] == planned
                    assert writes[0].kwargs["repeat_delay_ms"] == delay
                assert (child.motor_pulse_count, child.motor_pulse_delay_ms) == (count, delay)
        finally:
            prepared.set()
            if not movement.done():
                movement.cancel()
            await asyncio.gather(movement, *([stop] if stop else []), return_exceptions=True)

    @pytest.mark.parametrize(
        ("mode", "left_hold", "right_hold", "expected"),
        [
            (
                "concurrent",
                ("back_up", "back_down", 250, 100),
                ("back_up", "back_down", 250, 100),
                {
                    "paired_hold_motor": "back",
                    "paired_hold_side": SIDE_BOTH,
                    "held_control": "back_up",
                    "hold_start_delay_ms": 250,
                    "hold_release_delay_ms": 100,
                },
            ),
            (
                "concurrent",
                ("back_up", "back_down", 250, 100),
                ("back_up", "back_down", 250, 101),
                {},
            ),
            (
                "concurrent",
                ("back_up", "back_down", 250, 100),
                None,
                {},
            ),
            (
                "sequential",
                ("back_up", "back_down", 250, 100),
                ("back_up", "back_down", 250, 100),
                {},
            ),
        ],
    )
    def test_timed_hold_metadata_requires_matching_concurrent_pair_contract(
        self, mode, left_hold, right_hold, expected
    ):
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        from custom_components.adjustable_bed.beds.entity_specs import (
            ControllerMotorHoldSpec,
            MotorControlSpec,
        )
        from custom_components.adjustable_bed.button import PairedBedCombinedMotorButton

        coord = MagicMock(pair_id="pair_x", device_info={}, connection_mode=mode)
        def make_spec(metadata):
            hold = ControllerMotorHoldSpec(*metadata) if metadata is not None else None
            return MotorControlSpec(
                key="back",
                translation_key="back",
                open_fn=AsyncMock(),
                close_fn=AsyncMock(),
                stop_fn=AsyncMock(),
                hold=hold,
            )

        left_spec = make_spec(left_hold)
        right_spec = make_spec(right_hold)
        coord.children = {
            SIDE_LEFT: SimpleNamespace(controller_side=None,
                capability_controller=SimpleNamespace(motor_control_specs=[left_spec]),
                bed_type=BED_TYPE_LINAK,
            ),
            SIDE_RIGHT: SimpleNamespace(controller_side=None,
                capability_controller=SimpleNamespace(motor_control_specs=[right_spec]),
                bed_type=BED_TYPE_LINAK,
            ),
        }
        entity = PairedBedCombinedMotorButton(coord, left_spec, "up")
        assert entity.extra_state_attributes == expected

    @pytest.mark.parametrize("mode", ["concurrent", "sequential"])
    @pytest.mark.parametrize("right_bed_type", [BED_TYPE_OCTO, BED_TYPE_LINAK])
    @pytest.mark.parametrize("motor", ["back", "legs"])
    def test_octo_timed_pair_metadata_does_not_require_declared_hold(
        self, mode, right_bed_type, motor,
    ):
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        from custom_components.adjustable_bed.beds.entity_specs import MotorControlSpec
        from custom_components.adjustable_bed.button import PairedBedCombinedMotorButton

        spec = MotorControlSpec(motor, motor, AsyncMock(), AsyncMock(), AsyncMock())
        coord = MagicMock(pair_id="pair_x", device_info={}, connection_mode=mode)
        coord.children = {
            SIDE_LEFT: SimpleNamespace(controller_side=None, bed_type=BED_TYPE_OCTO),
            SIDE_RIGHT: SimpleNamespace(controller_side=None, bed_type=right_bed_type),
        }
        for child in coord.children.values():
            child.capability_controller = SimpleNamespace(motor_control_specs=[spec])
        entity = PairedBedCombinedMotorButton(coord, spec, "up")
        expected = {"paired_hold_motor": motor, "paired_hold_side": SIDE_BOTH} if (
            right_bed_type == BED_TYPE_OCTO
        ) else {}
        assert entity.extra_state_attributes == expected

    @pytest.mark.parametrize("side", [SIDE_LEFT, SIDE_RIGHT])
    async def test_receiver_edit_preserves_other_side_and_survives_split(
        self, hass, enable_custom_integrations, side
    ):
        from custom_components.adjustable_bed.const import (
            CONF_IDLE_DISCONNECT_SECONDS,
            CONF_MOTOR_PULSE_COUNT,
            CONF_MOTOR_PULSE_DELAY_MS,
            CONF_MOTOR_PULSE_USER_SET,
            CONF_PROTOCOL_VARIANT,
            OCTO_VARIANT_STAR2,
        )
        from custom_components.adjustable_bed.pairing import effective_child_data

        data = _paired_entry_data()
        for index, child in enumerate(data[CONF_PAIR_CHILDREN]):
            child.update(
                {
                    CONF_BED_TYPE: BED_TYPE_OCTO,
                    CONF_PROTOCOL_VARIANT: OCTO_VARIANT_STAR2 if index == 0 else "standard",
                    CONF_MOTOR_PULSE_COUNT: 3 if index == 0 else 7,
                    CONF_MOTOR_PULSE_DELAY_MS: 50 if index == 0 else 500,
                    CONF_IDLE_DISCONNECT_SECONDS: 40 if index == 0 else 80,
                }
            )
        entry = _paired_entry(hass)
        hass.config_entries.async_update_entry(entry, data=data)
        other = SIDE_RIGHT if side == SIDE_LEFT else SIDE_LEFT
        unchanged = effective_child_data(entry.data, other)
        menu = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            menu["flow_id"], {"next_step_id": f"{side}_settings"}
        )
        defaults = result["data_schema"]({})
        assert (
            int(defaults[CONF_MOTOR_PULSE_COUNT])
            == effective_child_data(entry.data, side)[CONF_MOTOR_PULSE_COUNT]
        )
        assert CONF_PROTOCOL_VARIANT not in defaults
        submitted = {**defaults, CONF_MOTOR_PULSE_COUNT: "5", CONF_IDLE_DISCONNECT_SECONDS: 90}
        result = await hass.config_entries.options.async_configure(result["flow_id"], submitted)
        assert result["type"] == FlowResultType.CREATE_ENTRY
        assert effective_child_data(entry.data, other) == unchanged
        assert CONF_MOTOR_PULSE_COUNT not in entry.data
        updated = effective_child_data(entry.data, side)
        assert updated[CONF_MOTOR_PULSE_COUNT] == 5
        assert updated[CONF_MOTOR_PULSE_USER_SET] is True
        assert updated[CONF_IDLE_DISCONNECT_SECONDS] == 90
        assert effective_child_data(entry.data, side, entry.options)[CONF_MOTOR_PULSE_COUNT] == 5

        # Splitting must restore the edited values, rather than the old lineage.
        await async_unpair_entry(hass, entry)
        restored = hass.config_entries.async_entries(DOMAIN)
        by_address = {item.data[CONF_ADDRESS]: item.data for item in restored}
        assert by_address[updated[CONF_ADDRESS]][CONF_MOTOR_PULSE_COUNT] == 5
        assert (
            by_address[unchanged[CONF_ADDRESS]][CONF_MOTOR_PULSE_COUNT]
            == unchanged[CONF_MOTOR_PULSE_COUNT]
        )

    async def test_unchanged_receiver_form_preserves_defaults_and_other_options(
        self, hass, enable_custom_integrations
    ):
        from custom_components.adjustable_bed.const import (
            CONF_IDLE_DISCONNECT_SECONDS,
            CONF_PROFILE_REVIEW_KEPT,
        )
        from custom_components.adjustable_bed.pairing import effective_child_data, get_child

        entry = _paired_entry(hass)
        # An entry-level key that neither side inherits.
        unrelated = {CONF_PROFILE_REVIEW_KEPT: {"route": "unrelated"}}
        hass.config_entries.async_update_entry(
            entry,
            options={CONF_IDLE_DISCONNECT_SECONDS: 95, **unrelated},
        )
        expected = {
            side: effective_child_data(entry.data, side, entry.options) for side in PAIR_SIDES
        }
        menu = await hass.config_entries.options.async_init(entry.entry_id)
        form = await hass.config_entries.options.async_configure(
            menu["flow_id"], {"next_step_id": "right_settings"}
        )
        await hass.config_entries.options.async_configure(form["flow_id"], {})
        assert entry.options == unrelated
        for side in PAIR_SIDES:
            actual = effective_child_data(entry.data, side, entry.options)
            assert actual == expected[side]
            assert "motor_pulse_user_set" not in get_child(entry.data, side)

    @pytest.mark.parametrize("value", ["invalid", -1, 0, 101])
    async def test_invalid_receiver_pulses_do_not_change_either_side(
        self, hass, enable_custom_integrations, value
    ):
        entry = _paired_entry(hass)
        before = dict(entry.data)
        menu = await hass.config_entries.options.async_init(entry.entry_id)
        form = await hass.config_entries.options.async_configure(
            menu["flow_id"], {"next_step_id": "left_settings"}
        )
        # Movement per tap is a bounded number: the form refuses anything else.
        with pytest.raises(InvalidData):
            await hass.config_entries.options.async_configure(
                form["flow_id"], {"motor_pulse_count": value}
            )
        assert entry.data == before


class TestCombinedPositionSliders:
    """The paired parent device gets 'both sides' position sliders."""

    @staticmethod
    def _side(specs, *, capability=True, disable_angle_sensing=False, position=None):
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        controller = (
            SimpleNamespace(
                position_number_specs=specs,
                supports_direct_position_control=False,
            )
            if capability
            else None
        )
        return SimpleNamespace(controller_side=None,
            capability_controller=controller,
            disable_angle_sensing=disable_angle_sensing,
            entry=SimpleNamespace(data={CONF_BED_TYPE: BED_TYPE_LINAK}),
            position_data={} if position is None else {"back": position},
            register_position_callback=MagicMock(return_value=MagicMock()),
        )

    def test_builder_intersects_side_specs_and_needs_both_capability_sources(self):
        from unittest.mock import MagicMock

        from custom_components.adjustable_bed.beds.entity_specs import build_position_number_spec
        from custom_components.adjustable_bed.number import (
            _combined_position_entities_for,
        )

        back = build_position_number_spec("back", max_value=68, unit="°")
        right_back = build_position_number_spec("back", max_value=55, unit="°")
        legs = build_position_number_spec("legs", max_value=45, unit="°")
        head = build_position_number_spec("head", max_value=68, unit="°")
        coord = MagicMock(spec=PairedBedCoordinator)
        coord.entity_unique_id.side_effect = lambda key: f"pair_x_{key}"
        coord.device_info = {}

        left = self._side((back, legs, head))
        right = self._side((right_back, legs))
        entities = _combined_position_entities_for(coord, [left, right])
        assert [entity.unique_id for entity in entities] == [
            "pair_x_back_position_both",
            "pair_x_legs_position_both",
        ]
        # Separate-address pairs reuse the plain translation key; the parent
        # device name keeps the entity distinct from the per-side sliders.
        assert entities[0].translation_key == "back_position"
        assert entities[0].native_max_value == 55

        incompatible_back = build_position_number_spec("back", max_value=100, unit="%")
        assert (
            _combined_position_entities_for(coord, [left, self._side((incompatible_back,))]) == []
        )

        # An unknown side could have a different layout: build nothing yet.
        assert (
            _combined_position_entities_for(coord, [left, self._side((), capability=False)]) == []
        )
        # A side with angle sensing disabled cannot seek, so nothing is common.
        assert (
            _combined_position_entities_for(
                coord, [left, self._side((back,), disable_angle_sensing=True)]
            )
            == []
        )

    async def test_slider_reports_mean_and_seeks_both_sides(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, MagicMock

        from custom_components.adjustable_bed.beds.entity_specs import build_position_number_spec
        from custom_components.adjustable_bed.number import (
            PairedBedCombinedPositionNumber,
            _build_position_description,
            _combined_position_entities_for,
        )

        back = build_position_number_spec("back", max_value=68, unit="°")
        left = self._side((back,), position=20.0)
        right = self._side((back,), position=30.0)
        coord = MagicMock(spec=PairedBedCoordinator)
        coord.entity_unique_id.side_effect = lambda key: f"pair_x_{key}"
        coord.device_info = {}
        coord.name = "Master Bed"
        coord.children = {SIDE_LEFT: left, SIDE_RIGHT: right}
        coord.async_seek_position = AsyncMock()

        # A side kept by its own entry leaves nothing to combine.
        assert _combined_position_entities_for(coord, [left]) == []
        entity = PairedBedCombinedPositionNumber(coord, _build_position_description(back))
        assert entity.native_value == 25.0
        # One side's angle is not the whole bed's.
        right.position_data.clear()
        assert entity.native_value is None

        await entity.async_set_native_value(40)
        coord.async_seek_position.assert_awaited_once()
        kwargs = coord.async_seek_position.await_args.kwargs
        assert kwargs["side"] == SIDE_BOTH
        assert kwargs["position_key"] == "back"
        assert kwargs["target_angle"] == 40
        assert kwargs["move_up_fn"] is back.open_fn
        assert kwargs["move_stop_fn"] is back.stop_fn

        single = SingleAddressPairedCoordinator.__new__(SingleAddressPairedCoordinator)
        single._single_inner = SimpleNamespace(address="AA:BB:CC:DD:EE:50", device_info={})
        single_entity = PairedBedCombinedPositionNumber(single, _build_position_description(back))
        assert single_entity.translation_key == "back_position"
        assert single_entity.extra_state_attributes == {"bed_side": SIDE_BOTH}

    async def test_parent_device_gets_position_sliders_when_sides_report_angles(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        from unittest.mock import PropertyMock

        from custom_components.adjustable_bed.beds.entity_specs import build_position_number_spec
        from custom_components.adjustable_bed.beds.linak.controller import LinakController

        data = _paired_entry_data()
        for child in data[CONF_PAIR_CHILDREN]:
            child[CONF_DISABLE_ANGLE_SENSING] = False
        entry = MockConfigEntry(
            domain=DOMAIN, title="Master Bed", data=data, unique_id=PAIR_ID, version=4
        )
        entry.add_to_hass(hass)
        # The mocked link discovers no Linak actuator mask, so declare the axes a
        # real advanced frame would report.
        specs = (
            build_position_number_spec("back", max_value=68, unit="°"),
            build_position_number_spec("legs", max_value=45, unit="°"),
        )
        with patch.object(
            LinakController, "position_number_specs", new_callable=PropertyMock, return_value=specs
        ):
            await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

        registry = er.async_get(hass)
        parent = _device_for_entry_and_identifier(
            dr.async_get(hass), entry.entry_id, (DOMAIN, PAIR_ID)
        )
        assert parent is not None
        both_numbers = {
            row.unique_id: row
            for row in er.async_entries_for_config_entry(registry, entry.entry_id)
            if row.domain == "number" and row.unique_id.endswith("_both")
        }
        assert set(both_numbers) == {
            f"{PAIR_ID}_back_position_both",
            f"{PAIR_ID}_legs_position_both",
        }
        assert all(row.device_id == parent.id for row in both_numbers.values())
        state = hass.states.get(both_numbers[f"{PAIR_ID}_back_position_both"].entity_id)
        assert state is not None
        assert state.name == "Master Bed Back position"
        # The per-side sliders still live on the children.
        assert registry.async_get_entity_id("number", DOMAIN, f"{LEFT_ADDR}_back_position")

    async def test_no_combined_sliders_without_angle_sensing(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        enable_custom_integrations,
    ):
        entry = _paired_entry(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        rows = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        assert not any(row.domain == "number" and row.unique_id.endswith("_both") for row in rows)


class TestOfflineSideEntities:
    """Phase 2.1: a side offline at setup still gets its per-side entities,
    built from a client-free 'capability' controller minted from config, so a
    reconnect needs no reload."""

    async def test_offline_side_builds_covers_from_capability_controller(self, hass: HomeAssistant):
        from custom_components.adjustable_bed.beds.linak.controller import LinakController
        from custom_components.adjustable_bed.cover import _cover_entities_for

        entry = _paired_entry(hass)
        children = _build_paired_children(hass, entry)
        right = children[SIDE_RIGHT]

        # The side never connected: no live controller, and not primed yet.
        assert right.controller is None
        assert right.capability_controller is None

        # Priming mints a client-free Linak controller purely for capabilities.
        await right.async_prime_offline_controller()
        cap = right.capability_controller
        assert isinstance(cap, LinakController)

        # Its covers are created up-front with byte-identical unique_ids, so the
        # live controller can silently take over on reconnect (no re-add).
        covers = _cover_entities_for(hass, right)
        assert {c.unique_id for c in covers} == {
            f"{RIGHT_ADDR}_back",
            f"{RIGHT_ADDR}_legs",
        }

    async def test_offline_side_builds_switches_from_capability_controller(
        self, hass: HomeAssistant
    ):
        from custom_components.adjustable_bed.switch import _switch_entities_for

        entry = _paired_entry(hass)
        children = _build_paired_children(hass, entry)
        left = children[SIDE_LEFT]
        await left.async_prime_offline_controller()

        # Modern Linak exposes automatic-drive configuration, while its app's
        # AUX light action is toggle-only and therefore never becomes a switch.
        uids = {s.unique_id for s in _switch_entities_for(hass, left)}
        assert f"{LEFT_ADDR}_linak_automatic_drive" in uids
        assert f"{LEFT_ADDR}_under_bed_lights" not in uids

    async def test_pair_cleanup_removes_memory_buttons_after_capacity_shrinks(
        self,
        hass: HomeAssistant,
    ) -> None:
        """Pair-level buttons must follow both sides' current memory capacity."""
        from homeassistant.const import Platform

        from tests.test_entity_sweep import async_setup_platforms_and_sweep

        data = _paired_entry_data()
        standard_snapshot = {
            "profile": "bed_control",
            "model_variant": "standard",
            "actuator_mask": None,
            "timer_supported": False,
            "discovery_complete": True,
        }
        for child in data[CONF_PAIR_CHILDREN]:
            child["capabilities"]["linak"] = standard_snapshot
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Standard Pair",
            data=data,
            unique_id=PAIR_ID,
            entry_id="paired_standard_cleanup_entry",
            version=4,
        )
        entry.add_to_hass(hass)
        children = _build_paired_children(hass, entry)
        for child in children.values():
            await child.async_prime_offline_controller()
        coordinator = PairedBedCoordinator(hass, entry, children)
        _async_ensure_paired_device_registry(hass, entry, coordinator)
        hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

        registry = er.async_get(hass)
        stale_unique_ids = {
            f"{PAIR_ID}_preset_memory_1_both",
            f"{PAIR_ID}_program_memory_1_both",
        }
        for unique_id in stale_unique_ids:
            registry.async_get_or_create(
                "button",
                DOMAIN,
                unique_id,
                config_entry=entry,
            )

        entities = await async_setup_platforms_and_sweep(
            hass, entry, coordinator, (Platform.BUTTON,)
        )

        assert all(
            registry.async_get_entity_id("button", DOMAIN, unique_id) is None
            for unique_id in stale_unique_ids
        )
        assert f"{PAIR_ID}_stop_both" in {entity.unique_id for entity in entities}

    async def test_capability_controller_precedence_and_default(self, hass: HomeAssistant):
        from unittest.mock import MagicMock

        entry = _paired_entry(hass)
        children = _build_paired_children(hass, entry)
        child = children[SIDE_LEFT]

        # No live and no offline controller -> None (exactly today's behaviour).
        assert child.capability_controller is None
        await child.async_prime_offline_controller()
        assert child.capability_controller is not None

        # A live controller always takes precedence over the offline one.
        live = MagicMock()
        child._controller = live
        assert child.capability_controller is live

    @pytest.mark.parametrize("bed_type", [BED_TYPE_OCTO, "sleep_number_mcr"])
    async def test_unsafe_bed_type_side_is_not_offline_minted(
        self, hass: HomeAssistant, bed_type: str
    ):
        # A bed type that is NOT capability-deterministic offline (auto-variant /
        # connect-corrected / post-connect query) must NOT be offline-minted, so
        # it can't register entities from a wrong profile. It keeps today's
        # behaviour (no offline entities until it connects).
        data = _paired_entry_data()
        data[CONF_BED_TYPE] = bed_type
        for child in data[CONF_PAIR_CHILDREN]:
            child[CONF_BED_TYPE] = bed_type
        entry = MockConfigEntry(
            domain=DOMAIN, title="Octo", data=data, unique_id="pair_octo", version=4
        )
        entry.add_to_hass(hass)
        children = _build_paired_children(hass, entry)
        left = children[SIDE_LEFT]

        await left.async_prime_offline_controller()
        assert left.capability_controller is None

        from unittest.mock import MagicMock

        live = MagicMock()
        left._controller = live
        left.cache_capability_controller()
        left._controller = None
        assert left.capability_controller is live

        # A later complete discovery replaces the earlier cached profile.
        refreshed = MagicMock()
        refreshed.controller_entity_discovery_complete = True
        left._controller = refreshed
        left.cache_capability_controller()
        left._controller = None
        assert left.capability_controller is refreshed

        # A transient incomplete discovery cannot erase known capabilities.
        incomplete = MagicMock()
        incomplete.controller_entity_discovery_complete = False
        left._controller = incomplete
        left.cache_capability_controller()
        left._controller = None
        assert left.capability_controller is refreshed

    async def test_no_op_bed_type_correction_keeps_offline_controller(self, hass: HomeAssistant):
        # A connect-time correction that does NOT change the bed type must keep
        # the already-primed offline controller (so capability_controller still
        # resolves it after a later disconnect).
        entry = _paired_entry(hass)
        children = _build_paired_children(hass, entry)
        left = children[SIDE_LEFT]
        await left.async_prime_offline_controller()
        primed = left.capability_controller
        assert primed is not None

        left._apply_runtime_bed_type_correction(left.bed_type)
        assert left.capability_controller is primed


class TestPairedPairingIssue:
    """Phase 2.4: a paired side that needs OS-level BLE pairing surfaces a repair."""

    async def test_pairing_issue_noop_for_non_pairing_side(self, hass: HomeAssistant):
        from homeassistant.helpers import issue_registry as ir

        data = _paired_entry_data()
        data[CONF_BED_TYPE] = BED_TYPE_BEDTECH
        for child in data[CONF_PAIR_CHILDREN]:
            child[CONF_BED_TYPE] = BED_TYPE_BEDTECH
            child.pop("capabilities", None)
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Master Bed",
            data=data,
            unique_id=PAIR_ID,
            entry_id="paired_non_bonding_entry",
            version=4,
        )
        entry.add_to_hass(hass)
        children = _build_paired_children(hass, entry)
        left = children[SIDE_LEFT]

        before = len(ir.async_get(hass).issues)
        # A non-bonding protocol produces no repair issue and does not crash.
        await _maybe_create_pairing_issue_for(hass, left)
        assert len(ir.async_get(hass).issues) == before


class TestOfflineSafeBedTypes:
    """Every member of OFFLINE_CAPABILITY_SAFE_BED_TYPES must mint a client-free
    capability controller — guards against a future bed introducing a live-client
    dependency / post-connect capability mutation while still in the safe set."""

    @pytest.mark.parametrize("bed_type", sorted(OFFLINE_CAPABILITY_SAFE_BED_TYPES))
    async def test_offline_safe_bed_mints_capability_controller(
        self, hass: HomeAssistant, bed_type: str
    ):
        data = _paired_entry_data()
        data[CONF_BED_TYPE] = bed_type
        for child in data[CONF_PAIR_CHILDREN]:
            child[CONF_BED_TYPE] = bed_type
            if bed_type == BED_TYPE_SOLACE:
                child[CONF_BLE_DEVICE_NAME] = "SealyMF Base"
            elif bed_type == BED_TYPE_AIRELOOM_ADAPT:
                child[CONF_PRODUCT_TYPE] = "2" if child[CONF_SIDE] == SIDE_LEFT else "3"
            elif bed_type == "ibedflex":
                child[CONF_PRODUCT_TYPE] = "NGmatt"
                child["ibedflex_layout"] = "single"
            elif bed_type == BED_TYPE_AUTO_PILOT_2:
                child[CONF_PRODUCT_TYPE] = "WTC-X3"
                child[CONF_AUTO_PILOT_LAYOUT] = child[CONF_SIDE]
            elif bed_type == BED_TYPE_AMADA:
                child[CONF_PRODUCT_TYPE] = "a" if child[CONF_SIDE] == SIDE_LEFT else "b"
            elif bed_type in ("bedgear", "ergobed", "l2motion", "moodbase", "vivasleep", "hollywood_dreams"):
                child[CONF_BLE_DEVICE_NAME] = "HHC0000001D00X"
            elif bed_type == "adjustable_lift_bed":
                child["adjustable_lift_bed_receiver"] = child[CONF_ADDRESS]
                child[CONF_BLE_DEVICE_NAME] = "HHC0000012BE00"
            elif bed_type == "motomotion":
                child[CONF_BLE_DEVICE_NAME] = "SOFA000001S000H"
            elif bed_type in ("isleep", "rize", "komfyd", "comfyds"):
                child.update({"product_type": 129, "kaidi_room_id": 10001, "kaidi_sofa_acu_no": 2})
            elif bed_type == "furnimove":
                child["furnimove_remote"] = "00000"
            elif bed_type == "richmat_classic_apps":
                child.update({CONF_PROTOCOL_VARIANT: "avocadoecobase", "product_type": "6BRM"})
            elif bed_type == "personal_comfort":
                child.update({CONF_PROTOCOL_VARIANT: "malouf", "product_type": "pf4"})
            elif bed_type in ("sleep_evolution", "wsilver_legacy", "mlily_legacy", "rmcontrol_legacy"):
                child[CONF_PROTOCOL_VARIANT] = "GV"
            elif bed_type == "gmcontrol":
                child[CONF_PROTOCOL_VARIANT] = "A7RM"
            elif bed_type == BED_TYPE_ZERO_G:
                child[CONF_PROTOCOL_VARIANT] = "02"
            elif bed_type == "muuegm":
                child[CONF_PROTOCOL_VARIANT] = "ABF03"
            elif bed_type == "flexx_motion":
                child[CONF_PROTOCOL_VARIANT] = "PB450"
            elif bed_type == BED_TYPE_DAUPHIN:
                child.update({CONF_PROTOCOL_VARIANT: "p1", CONF_PRODUCT_TYPE: "fjora"})
            elif bed_type == "flexx_link":
                child[CONF_PROTOCOL_VARIANT] = "RFRN"
            elif bed_type == "xpbase":
                child[CONF_PROTOCOL_VARIANT] = "FNRM"
            elif bed_type == BED_TYPE_NORDIC_ERGO:
                from custom_components.adjustable_bed.profiles.nordic_ergo import AFEG200

                child[CONF_PROTOCOL_VARIANT] = AFEG200
            elif bed_type == "thrivesleep":
                child[CONF_PROTOCOL_VARIANT] = "level5"
            elif bed_type == "awmotion":
                child[CONF_PROTOCOL_VARIANT] = "SN300"
            elif bed_type == "smart_base":
                from custom_components.adjustable_bed.profiles.smart_base import PRODUCT

                child["product_type"] = PRODUCT
            elif bed_type == BED_TYPE_VIBRADORM_APP:
                child.update({
                    CONF_VIBRADORM_APP_PROFILE: "caresse",
                    CONF_VIBRADORM_CONTROL_TYPE: "2",
                })
            elif bed_type == BED_TYPE_SLEEPYS_ELITE_APP:
                child[CONF_SLEEPYS_ELITE_SELECTOR] = "BOX25"
            elif bed_type == BED_TYPE_VMATBASIC:
                child[CONF_VMATBASIC_PROFILE] = "cbi"
            elif bed_type == "starcode_abm5_4":
                child.update(
                    {
                        "starcode_abm5_4_command_selector": "none",
                        "starcode_abm5_4_ui_selector": "none",
                        "starcode_abm5_4_transport_selector": "BOX3633",
                    }
                )
            elif bed_type == BED_TYPE_MOTION_BED:
                child[CONF_BLE_DEVICE_NAME] = (
                    "QMS4-left" if child[CONF_SIDE] == SIDE_LEFT else "SealyMF-right"
                )
            elif bed_type == BED_TYPE_RIZE_AVIADA:
                child[CONF_RIZE_AVIADA_RECEIVER] = child[CONF_ADDRESS]
            elif bed_type == BED_TYPE_OKIN_REMOTE_BTS:
                child[CONF_PROTOCOL_VARIANT] = "bedding-all"
                child[CONF_OKIN_REMOTE_BTS_RECEIVER] = child[CONF_ADDRESS]
            elif bed_type in BEYOND_SLEEP_BED_TYPES:
                child[CONF_BEYOND_SLEEP_RECEIVER] = child[CONF_ADDRESS]
            elif bed_type in OKIN_GATEWAY_APP_TYPES:
                from custom_components.adjustable_bed.profiles.okin_gateway_apps import (
                    PROFILES,
                    receiver_confirmation,
                )

                variant = next(iter(PROFILES[bed_type].layouts))
                child[CONF_PROTOCOL_VARIANT] = variant
                child[CONF_OKIN_GATEWAY_RECEIVER] = receiver_confirmation(
                    bed_type, variant, child[CONF_ADDRESS],
                )
            elif bed_type in IFLEX_RECEIVER_KEYS:
                child[IFLEX_RECEIVER_KEYS[bed_type]] = child[CONF_ADDRESS]
            elif bed_type == BED_TYPE_QMS_TRIMIX:
                child[CONF_QMS_TRIMIX_RECEIVER] = child[CONF_ADDRESS]
                child[CONF_PROTOCOL_VARIANT] = "qms_trimix_4"
            elif bed_type == "truemotion":
                child[CONF_BLE_DEVICE_NAME] = (
                    "SUTA-B604-left" if child[CONF_SIDE] == SIDE_LEFT else "SUTA-B202D-right"
                )
            elif bed_type == BED_TYPE_LEGGETT_LP_LEGACY:
                child.update(
                    {
                        CONF_LP_LEGACY_MODEL: "6BRM",
                        CONF_LP_LEGACY_MODE: "framed",
                        CONF_LP_LEGACY_WRITE_UUID: "11111111-2222-3333-4444-555555555555",
                    }
                )
        entry = MockConfigEntry(
            domain=DOMAIN,
            title=bed_type,
            data=data,
            unique_id=f"pair_{bed_type}",
            version=4,
        )
        entry.add_to_hass(hass)
        children = _build_paired_children(hass, entry)
        left = children[SIDE_LEFT]

        await left.async_prime_offline_controller()
        assert left.capability_controller is not None, bed_type
        if bed_type == "flexx_motion":
            from custom_components.adjustable_bed.beds.dreamsense.flexx_motion import (
                FlexxMotionController,
            )

            assert isinstance(left.capability_controller, FlexxMotionController)
            assert left.capability_controller.profile.product == "PB450"
        if bed_type == "thrivesleep":
            from custom_components.adjustable_bed.beds.thrivesleep.controller import (
                ThriveSleepController,
            )

            assert isinstance(left.capability_controller, ThriveSleepController)
            assert left.capability_controller.profile.key == "level5"
            assert left.client is None and left.controller is None
        if bed_type == BED_TYPE_MOTION_BED:
            from custom_components.adjustable_bed.beds.motion_bed.controller import (
                MotionBedController,
            )

            right = children[SIDE_RIGHT]
            await right.async_prime_offline_controller()
            assert isinstance(left.capability_controller, MotionBedController)
            assert isinstance(right.capability_controller, MotionBedController)
            assert left.capability_controller.selection.movement == "W2"
            assert right.capability_controller.selection.movement == "W4"
            assert left.client is None and right.client is None
            assert left.controller is None and right.controller is None

    @pytest.mark.parametrize("product", ["FARM", "JLRM", "JGRN", "JHRN", None, "", "auto", "unknown", "none", "FARMX"])
    async def test_majestichome_offline_capabilities_require_each_saved_product(
        self, hass: HomeAssistant, product: str | None
    ) -> None:
        from custom_components.adjustable_bed.beds.majestichome.controller import (
            MajesticHomeController,
        )
        from custom_components.adjustable_bed.pairing import OFFLINE_CAPABILITY_SAFE_VARIANTS
        from custom_components.adjustable_bed.profiles.majestichome import PROFILE_CHOICES

        assert "majestichome" not in OFFLINE_CAPABILITY_SAFE_BED_TYPES
        assert OFFLINE_CAPABILITY_SAFE_VARIANTS["majestichome"] == frozenset(PROFILE_CHOICES)
        data = _paired_entry_data()
        data[CONF_BED_TYPE] = "majestichome"
        for row in data[CONF_PAIR_CHILDREN]:
            row[CONF_BED_TYPE] = "majestichome"
            row.pop("capabilities", None)
            row.pop(CONF_PROTOCOL_VARIANT, None)
            if row[CONF_SIDE] == SIDE_RIGHT:
                row[CONF_PROTOCOL_VARIANT] = "JLRM"
            elif product is not None:
                row[CONF_PROTOCOL_VARIANT] = product
        entry = MockConfigEntry(domain=DOMAIN, data=data, version=5)
        entry.add_to_hass(hass)
        children = _build_paired_children(hass, entry)
        for side, child in children.items():
            with patch.object(child, "async_connect", new_callable=AsyncMock) as connect:
                await child.async_prime_offline_controller()
            connect.assert_not_awaited()
            assert child.client is None and child.controller is None
            controller = child.capability_controller
            expected = "JLRM" if side == SIDE_RIGHT else product
            if expected in PROFILE_CHOICES:
                assert isinstance(expected, str)
                assert isinstance(controller, MajesticHomeController)
                assert controller.layout.key == expected
                assert controller._link is None
                assert {spec.key for spec in controller.motor_control_specs} == {
                    "FARM": {"back", "legs", "both"},
                    "JLRM": {"back", "legs", "lumbar"},
                    "JGRN": {"back", "legs", "both"},
                    "JHRN": {"legs"},
                }[expected]
            else:
                assert controller is None

    @pytest.mark.parametrize("profile", [*ESHINE_OKIN_PROFILES, None, "", "auto", "unKnown", "eshine_e6000"])
    async def test_eshine_offline_capabilities_require_an_explicit_side_profile(
        self, hass: HomeAssistant, profile: str | None
    ) -> None:
        from custom_components.adjustable_bed.beds.eshine_okin.controller import (
            EshineOkinController,
        )
        from custom_components.adjustable_bed.pairing import OFFLINE_CAPABILITY_SAFE_VARIANTS

        assert BED_TYPE_ESHINE_OKIN not in OFFLINE_CAPABILITY_SAFE_BED_TYPES
        assert OFFLINE_CAPABILITY_SAFE_VARIANTS[BED_TYPE_ESHINE_OKIN] == frozenset(ESHINE_OKIN_PROFILES)
        data = _paired_entry_data()
        data[CONF_BED_TYPE] = BED_TYPE_ESHINE_OKIN
        for child in data[CONF_PAIR_CHILDREN]:
            child[CONF_BED_TYPE] = BED_TYPE_ESHINE_OKIN
            child.pop("capabilities", None)
            if child[CONF_SIDE] == SIDE_RIGHT:
                child[CONF_PROTOCOL_VARIANT] = "eshine_e5000"
            elif profile is not None:
                child[CONF_PROTOCOL_VARIANT] = profile
        entry = MockConfigEntry(domain=DOMAIN, data=data, version=4)
        entry.add_to_hass(hass)
        children = _build_paired_children(hass, entry)
        for side, child in children.items():
            with patch.object(child, "async_connect", new_callable=AsyncMock) as connect:
                await child.async_prime_offline_controller()
            connect.assert_not_awaited()
            assert child.client is None and child.controller is None
            expected = "eshine_e5000" if side == SIDE_RIGHT else profile
            controller = child.capability_controller
            if expected in ESHINE_OKIN_PROFILES:
                assert isinstance(controller, EshineOkinController)
                assert controller.profile.key == expected
                assert controller.has_pillow_support == (expected == "eshine_e5000")
                assert controller.supports_massage == (expected in {"eshine_e30003100", "eshine_e5000"})
                assert controller.supports_lights == (expected != "eshine_e2000")
                assert controller.supports_memory_presets == (expected == "eshine_e3101g")
            else:
                assert controller is None

    async def test_logicdata_auto_transport_caches_discovered_rename_capability(
        self, hass: HomeAssistant
    ):
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        from custom_components.adjustable_bed.beds.logicdata.app import LogicdataAppController
        from custom_components.adjustable_bed.profiles.logicdata import TRANSPORTS
        from custom_components.adjustable_bed.services import _validation_controller

        data = _paired_entry_data()
        data[CONF_BED_TYPE] = BED_TYPE_LOGICDATA_APP
        for child in data[CONF_PAIR_CHILDREN]:
            child.update(
                {
                    CONF_BED_TYPE: BED_TYPE_LOGICDATA_APP,
                    CONF_LOGICDATA_APP_PROFILE: "phone",
                    CONF_LOGICDATA_APP_FAMILY: "p1",
                    CONF_LOGICDATA_APP_LAYOUT: "standard_2",
                    CONF_LOGICDATA_APP_TRANSPORT: "auto",
                }
            )
        entry = MockConfigEntry(domain=DOMAIN, data=data, version=4)
        entry.add_to_hass(hass)
        left = _build_paired_children(hass, entry)[SIDE_LEFT]
        await left.async_prime_offline_controller()
        assert left.capability_controller is None

        transport = TRANSPORTS["t1"]
        chars = [
            SimpleNamespace(uuid=uuid)
            for uuid in (transport.write_uuid, transport.notify_uuid, transport.name_uuid)
        ]
        service = SimpleNamespace(characteristics=chars)
        client = MagicMock(is_connected=True)
        client.services.get_service.side_effect = lambda uuid: (
            service if uuid == transport.service_uuid else None
        )
        left._client = client
        bed = LogicdataAppController(
            left,
            profile="phone",
            command_family="p1",
            layout="standard_2",
            transport="auto",
            has_light=True,
            has_massage=False,
        )
        await bed.async_discover_capabilities()
        left._controller = bed
        left.cache_capability_controller()
        left._controller = None
        left._client = None
        with patch.object(left, "async_ensure_connected", new_callable=AsyncMock) as connect:
            validation = await _validation_controller(left, left, [])
        assert validation.supports_device_rename
        connect.assert_not_awaited()

    async def test_lp_legacy_offline_side_keeps_configured_remote_buttons(
        self, hass: HomeAssistant
    ) -> None:
        from custom_components.adjustable_bed.beds.leggett.lp_legacy import (
            LeggettLpLegacyController,
        )
        from custom_components.adjustable_bed.button import (
            ControllerActionButton,
            _button_entities_for,
        )

        data = _paired_entry_data()
        for child, mode in zip(data[CONF_PAIR_CHILDREN], ("legacy", "framed"), strict=True):
            child.update(
                {
                    CONF_BED_TYPE: BED_TYPE_LEGGETT_LP_LEGACY,
                    CONF_LP_LEGACY_MODEL: "6BRM",
                    CONF_LP_LEGACY_MODE: mode,
                    CONF_LP_LEGACY_WRITE_UUID: "11111111-2222-3333-4444-555555555555",
                }
            )
        entry = MockConfigEntry(domain=DOMAIN, data=data, unique_id=PAIR_ID, version=4)
        entry.add_to_hass(hass)
        children = _build_paired_children(hass, entry)

        for side, mode in ((SIDE_LEFT, "legacy"), (SIDE_RIGHT, "framed")):
            coordinator = children[side]
            await coordinator.async_prime_offline_controller()

            assert coordinator.client is None
            assert coordinator.controller is None
            assert isinstance(coordinator.capability_controller, LeggettLpLegacyController)
            buttons = [
                entity
                for entity in _button_entities_for(hass, coordinator)
                if isinstance(entity, ControllerActionButton)
            ]
            assert {button.unique_id for button in buttons} == {
                coordinator.entity_unique_id(f"lp_legacy_6brm_{mode}_btn{index}_press")
                for index in range(1, 7)
            }

    async def test_solace_offline_profile_uses_observed_ble_name(self, hass: HomeAssistant) -> None:
        data = _paired_entry_data()
        data[CONF_BED_TYPE] = BED_TYPE_SOLACE
        for child in data[CONF_PAIR_CHILDREN]:
            child.update(
                {
                    CONF_BED_TYPE: BED_TYPE_SOLACE,
                    CONF_NAME: "Renamed bedroom bed",
                    CONF_BLE_DEVICE_NAME: "SealyMF Base",
                }
            )
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Renamed bedroom bed",
            data=data,
            unique_id="pair_solace_observed_name",
            version=4,
        )
        entry.add_to_hass(hass)
        left = _build_paired_children(hass, entry)[SIDE_LEFT]

        await left.async_prime_offline_controller()

        assert left.capability_controller is not None
        assert left.capability_controller.supports_solace_audio is True

    async def test_legacy_solace_without_observed_name_is_not_minted(
        self, hass: HomeAssistant
    ) -> None:
        data = _paired_entry_data()
        data[CONF_BED_TYPE] = BED_TYPE_SOLACE
        for child in data[CONF_PAIR_CHILDREN]:
            child.update(
                {
                    CONF_BED_TYPE: BED_TYPE_SOLACE,
                    CONF_NAME: "Renamed bedroom bed",
                }
            )
            child.pop(CONF_BLE_DEVICE_NAME, None)
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Renamed bedroom bed",
            data=data,
            unique_id="pair_solace_legacy_name",
            version=4,
        )
        entry.add_to_hass(hass)
        left = _build_paired_children(hass, entry)[SIDE_LEFT]

        await left.async_prime_offline_controller()

        assert left.capability_controller is None

    async def test_solace_learned_profile_reloads_after_connection_release(
        self, hass: HomeAssistant
    ) -> None:
        """A legacy offline side gains its profile entities without a manual reload."""
        data = _paired_entry_data()
        data[CONF_BED_TYPE] = BED_TYPE_SOLACE
        for child in data[CONF_PAIR_CHILDREN]:
            child[CONF_BED_TYPE] = BED_TYPE_SOLACE
            child.pop(CONF_BLE_DEVICE_NAME, None)
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Legacy Solace pair",
            data=data,
            unique_id="pair_solace_deferred_reload",
            entry_id="pair_solace_deferred_reload",
            version=4,
        )
        entry.add_to_hass(hass)
        children = _build_paired_children(hass, entry)
        coordinator = PairedBedCoordinator(hass, entry, children)
        hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
        remove_listener = entry.add_update_listener(_async_update_listener)
        left = children[SIDE_LEFT]
        right = children[SIDE_RIGHT]
        client = AsyncMock()
        client.is_connected = True
        left._client = client

        try:
            with patch.object(
                hass.config_entries,
                "async_reload",
                new_callable=AsyncMock,
            ) as reload_entry:
                left._record_observed_ble_device_name("SealyMF Base")
                await hass.async_block_till_done()

                # Persist the profile without unloading the coordinator during
                # connection setup.
                reload_entry.assert_not_awaited()
                persisted = get_child(entry.data, SIDE_LEFT)
                assert persisted is not None
                assert dict(persisted)[CONF_BLE_DEVICE_NAME] == "SealyMF Base"

                # Once the learned-profile link drops, neither an ordinary
                # reconnect nor an explicit pairing attempt may race the reload.
                client.is_connected = False
                assert await left.async_connect() is False
                assert await left.async_pair_now() is False
                client.is_connected = True
                client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
                async with right.async_command_operation_guard():
                    await left.async_disconnect()
                    await asyncio.sleep(0)

                    reload_entry.assert_not_awaited()
                await hass.async_block_till_done()

                reload_entry.assert_awaited_once_with(entry.entry_id)
        finally:
            remove_listener()
            hass.data[DOMAIN].pop(entry.entry_id, None)


class TestOctoOfflineSnapshot:
    """Phase 2.5 C3 (commit 2): a paired Octo side mints offline from a captured
    capability snapshot; without one it stays non-minted (today's behaviour)."""

    def _octo_children(self, hass: HomeAssistant, *, left_snapshot):
        data = _paired_entry_data()
        data[CONF_BED_TYPE] = BED_TYPE_OCTO
        for child in data[CONF_PAIR_CHILDREN]:
            child[CONF_BED_TYPE] = BED_TYPE_OCTO
        if left_snapshot is not None:
            data[CONF_PAIR_CHILDREN][0]["capabilities"] = {"octo": left_snapshot}
        entry = MockConfigEntry(
            domain=DOMAIN, title="Octo", data=data, unique_id="pair_octo", version=4
        )
        entry.add_to_hass(hass)
        return _build_paired_children(hass, entry)

    async def test_octo_side_with_snapshot_mints_offline(self, hass: HomeAssistant):
        snap = {
            "has_pin": True,
            "pin_locked": False,
            "has_lights": True,
            "has_rgbwi": True,
            "rgbwi_value_type": 5,
            "memory_count": 4,
            "discovered_motor_count": 2,
            "has_synchro": True,
        }
        left = self._octo_children(hass, left_snapshot=snap)[SIDE_LEFT]
        await left.async_prime_offline_controller()
        ctrl = left.capability_controller
        assert ctrl is not None
        assert ctrl.supports_lights is True
        assert ctrl.supports_memory_presets is True

    async def test_legacy_octo_snapshot_keeps_known_entities_until_complete_discovery(
        self, hass: HomeAssistant
    ) -> None:
        """Old paired snapshots retain known registry rows but grant no write access."""
        from homeassistant.components.light import LightEntity
        from homeassistant.components.switch import SwitchEntity
        from homeassistant.const import Platform

        from custom_components.adjustable_bed.beds.octo.controller import (
            OCTO_FEATURE_LIGHT,
            OctoCapabilityRecord,
            OctoController,
        )
        from custom_components.adjustable_bed.light import LIGHT_DESCRIPTION
        from custom_components.adjustable_bed.switch import (
            SWITCH_DESCRIPTIONS,
            AdjustableBedSwitch,
        )
        from tests.test_entity_sweep import async_setup_platforms_and_sweep

        async def setup_and_sweep() -> tuple[list[Any], list[Any]]:
            # Only the left side has rows here, so it stands in for the pair.
            created = await async_setup_platforms_and_sweep(
                hass, entry, left, (Platform.LIGHT, Platform.SWITCH)
            )
            return (
                [entity for entity in created if isinstance(entity, LightEntity)],
                [entity for entity in created if isinstance(entity, SwitchEntity)],
            )

        legacy_snapshot = {
            "has_lights": True,
            "has_rgbwi": True,
            "rgbwi_value_type": 5,
            "memory_count": 4,
            "discovered_motor_count": 2,
            "has_synchro": True,
            "synchro_active": True,
        }
        data = _paired_entry_data()
        data[CONF_BED_TYPE] = BED_TYPE_OCTO
        for descriptor in data[CONF_PAIR_CHILDREN]:
            descriptor[CONF_BED_TYPE] = BED_TYPE_OCTO
        data[CONF_PAIR_CHILDREN][0]["capabilities"] = {"octo": legacy_snapshot}
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Octo legacy pair",
            data=data,
            unique_id="pair_octo_legacy",
            version=4,
        )
        entry.add_to_hass(hass)
        left = _build_paired_children(hass, entry)[SIDE_LEFT]
        await left.async_prime_offline_controller()
        controller = left.capability_controller
        assert isinstance(controller, OctoController)
        assert controller._features_complete.is_set()
        assert controller.controller_entity_discovery_complete is False
        assert controller.capability_snapshot() is None

        registry = er.async_get(hass)
        light_unique_id = left.entity_unique_id(LIGHT_DESCRIPTION.key)
        synchro_description = next(
            description for description in SWITCH_DESCRIPTIONS if description.key == "synchro_mode"
        )
        synchro_unique_id = left.entity_unique_id(synchro_description.key)
        light_row = registry.async_get_or_create(
            "light", DOMAIN, light_unique_id, config_entry=entry
        )
        legacy_light_switch_unique_id = left.entity_unique_id("under_bed_lights")
        legacy_light_switch_row = registry.async_get_or_create(
            "switch",
            DOMAIN,
            legacy_light_switch_unique_id,
            config_entry=entry,
        )
        registry.async_update_entity(
            light_row.entity_id,
            name="Legacy custom light",
            icon="mdi:bed",
        )
        registry.async_get_or_create("switch", DOMAIN, synchro_unique_id, config_entry=entry)

        light_entities, switch_entities = await setup_and_sweep()
        assert light_entities == []
        assert len(switch_entities) == 2
        unavailable_switches = {
            entity.unique_id: entity
            for entity in switch_entities
            if isinstance(entity, AdjustableBedSwitch)
        }
        assert unavailable_switches[legacy_light_switch_unique_id].available is False
        assert (
            unavailable_switches[left.entity_unique_id(synchro_description.key)].available is False
        )
        assert (
            registry.async_get_entity_id("switch", DOMAIN, legacy_light_switch_unique_id)
            == legacy_light_switch_row.entity_id
        )
        retained_light = registry.async_get(light_row.entity_id)
        assert retained_light is not None
        assert retained_light.unique_id == light_unique_id
        assert retained_light.name == "Legacy custom light"
        assert retained_light.icon == "mdi:bed"
        assert registry.async_get_entity_id("switch", DOMAIN, synchro_unique_id) is not None
        assert controller._capability_records == {}
        assert data[CONF_PAIR_CHILDREN][0]["capabilities"]["octo"] == legacy_snapshot

        light_record = OctoCapabilityRecord(
            feature_id=OCTO_FEATURE_LIGHT,
            readonly=0,
            characteristic=b"\x01",
            value_type=1,
            value=b"\x00",
        )
        controller._pending_capability_records = {OCTO_FEATURE_LIGHT: light_record}
        controller._handle_feature_response([0xFF, 0xFF, 0xFF, 0, 0, 0])
        assert controller.controller_entity_discovery_complete is True
        discovered_lights, discovered_switches = await setup_and_sweep()
        assert discovered_lights == []
        retained_light = registry.async_get(light_row.entity_id)
        assert retained_light is None
        assert len(discovered_switches) == 1
        assert discovered_switches[0].unique_id == legacy_light_switch_unique_id
        assert (
            registry.async_get_entity_id("switch", DOMAIN, legacy_light_switch_unique_id)
            == legacy_light_switch_row.entity_id
        )
        assert registry.async_get_entity_id("switch", DOMAIN, synchro_unique_id) is None

        controller._pending_capability_records = {}
        controller._handle_feature_response([0xFF, 0xFF, 0xFF, 0, 0, 0])
        assert await setup_and_sweep() == ([], [])
        assert registry.async_get_entity_id("light", DOMAIN, light_unique_id) is None
        assert registry.async_get_entity_id("switch", DOMAIN, synchro_unique_id) is None
        assert data[CONF_PAIR_CHILDREN][0]["capabilities"]["octo"] == legacy_snapshot

    @pytest.mark.parametrize(
        ("connection_mode", "has_held_metadata"),
        [
            (PAIR_CONNECTION_MODE_SEQUENTIAL, False),
            (PAIR_CONNECTION_MODE_CONCURRENT, True),
        ],
    )
    async def test_octo_combined_motor_hold_metadata_matches_pair_execution_mode(
        self,
        hass: HomeAssistant,
        connection_mode: str,
        has_held_metadata: bool,
    ) -> None:
        """Real paired Octo buttons keep sequential cards on finite timed moves."""
        from custom_components.adjustable_bed.beds.octo.controller import OCTO_FEATURE_MOTORCOUNT
        from custom_components.adjustable_bed.button import (
            PairedBedCombinedMotorButton,
            _combined_button_entities_for,
        )

        data = _paired_entry_data()
        data[CONF_BED_TYPE] = BED_TYPE_OCTO
        data[CONF_PAIR_CONNECTION_MODE] = connection_mode
        motor_count_snapshot = {
            "capability_records": {
                str(OCTO_FEATURE_MOTORCOUNT): {
                    "readonly": 0,
                    "characteristic": [2],
                    "value_type": 1,
                    "value": [0],
                }
            }
        }
        for descriptor in data[CONF_PAIR_CHILDREN]:
            descriptor[CONF_BED_TYPE] = BED_TYPE_OCTO
            descriptor["capabilities"] = {"octo": motor_count_snapshot}
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Octo paired hold",
            data=data,
            unique_id=f"pair_octo_hold_{connection_mode}",
            version=4,
        )
        entry.add_to_hass(hass)
        children = _build_paired_children(hass, entry)
        for child in children.values():
            await child.async_prime_offline_controller()
        coordinator = PairedBedCoordinator(hass, entry, children, connection_mode=connection_mode)

        buttons = _combined_button_entities_for(coordinator, list(children.values()))
        back_up = next(
            button
            for button in buttons
            if isinstance(button, PairedBedCombinedMotorButton)
            and button.unique_id == f"{coordinator.pair_id}_back_up_both"
        )
        attributes = back_up.extra_state_attributes
        assert attributes["paired_hold_motor"] == "back"
        assert ("held_control" in attributes) is has_held_metadata
        if has_held_metadata:
            assert attributes["held_control"] == "back_up"
            assert attributes["hold_start_delay_ms"] == 100
            assert attributes["hold_release_delay_ms"] == 100

    async def test_auto_octo_fallback_updates_existing_combined_button_metadata(
        self,
        hass: HomeAssistant,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """An existing Auto button switches to its finite card route after fallback."""
        from custom_components.adjustable_bed.beds.octo.controller import OCTO_FEATURE_MOTORCOUNT
        from custom_components.adjustable_bed.button import (
            PairedBedCombinedMotorButton,
            _combined_button_entities_for,
        )

        data = _paired_entry_data()
        data[CONF_BED_TYPE] = BED_TYPE_OCTO
        data[CONF_PAIR_CONNECTION_MODE] = PAIR_CONNECTION_MODE_AUTO
        motor_count_snapshot = {
            "capability_records": {
                str(OCTO_FEATURE_MOTORCOUNT): {
                    "readonly": 0,
                    "characteristic": [2],
                    "value_type": 1,
                    "value": [0],
                }
            }
        }
        for descriptor in data[CONF_PAIR_CHILDREN]:
            descriptor[CONF_BED_TYPE] = BED_TYPE_OCTO
            descriptor["capabilities"] = {"octo": motor_count_snapshot}
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Octo auto pair",
            data=data,
            unique_id="pair_octo_auto_hold_fallback",
            version=4,
        )
        entry.add_to_hass(hass)
        children = _build_paired_children(hass, entry)
        for child in children.values():
            await child.async_prime_offline_controller()
        coordinator = PairedBedCoordinator(
            hass, entry, children, connection_mode=PAIR_CONNECTION_MODE_AUTO
        )
        button = next(
            candidate
            for candidate in _combined_button_entities_for(coordinator, list(children.values()))
            if isinstance(candidate, PairedBedCombinedMotorButton)
            and candidate.unique_id == f"{coordinator.pair_id}_back_up_both"
        )
        assert button.extra_state_attributes["held_control"] == "back_up"
        button.hass = hass
        await button.async_added_to_hass()

        monkeypatch.setattr(paired_topology, "shared_connection_slot_pressure", lambda *_args: True)
        attempt_cursors = {
            side: paired_topology.connection_attempt_cursor(child)
            for side, child in coordinator.children.items()
        }
        published_attributes: list[dict[str, Any]] = []
        try:
            with patch.object(
                button,
                "async_write_ha_state",
                side_effect=lambda: published_attributes.append(button.extra_state_attributes),
            ):
                await coordinator._lanes.fallback_after_connection_slot_exhaustion(
                    ConnectionError("connection slot exhausted"), attempt_cursors
                )

            finite_metadata = {"paired_hold_motor": "back", "paired_hold_side": SIDE_BOTH}
            assert coordinator.connection_mode == PAIR_CONNECTION_MODE_SEQUENTIAL
            assert button.extra_state_attributes == finite_metadata
            assert published_attributes[-1] == finite_metadata
        finally:
            await button.async_will_remove_from_hass()

    async def test_single_address_octo_keeps_native_both_hold_metadata(
        self, hass: HomeAssistant
    ) -> None:
        """Current per-side specs retain native Both held controls."""
        from custom_components.adjustable_bed.beds.octo.controller import (
            OCTO_FEATURE_MOTORCOUNT,
            OctoController,
        )
        from custom_components.adjustable_bed.button import (
            PairedBedCombinedMotorButton,
            _combined_button_entities_for,
        )

        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Single-address Octo",
            data={
                CONF_ADDRESS: LEFT_ADDR,
                CONF_NAME: "Single-address Octo",
                CONF_BED_TYPE: BED_TYPE_OCTO,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PROTOCOL_VARIANT: "standard",
            },
            unique_id="single_address_octo_hold",
        )
        entry.add_to_hass(hass)
        inner = AdjustableBedCoordinator(hass, entry)
        controller = OctoController(
            inner,
            capability_snapshot={
                "capability_records": {
                    str(OCTO_FEATURE_MOTORCOUNT): {
                        "readonly": 0,
                        "characteristic": [2],
                        "value_type": 1,
                        "value": [0],
                    }
                }
            },
        )
        controller._session_ready = True
        inner._controller = controller
        inner._offline_controller = controller
        hass.config_entries.async_update_entry(
            entry,
            data={
                **entry.data,
                CONF_PAIR_ID: "single-address-octo-hold-pair",
                CONF_PAIR_MODE: PAIR_MODE_SINGLE_ADDRESS,
            },
        )
        coordinator = SingleAddressPairedCoordinator(hass, entry, inner)
        button = next(
            candidate
            for candidate in _combined_button_entities_for(
                coordinator, list(coordinator.children.values())
            )
            if isinstance(candidate, PairedBedCombinedMotorButton)
            and candidate.unique_id.endswith("_back_up_both")
        )

        assert button.extra_state_attributes == {
            "bed_side": SIDE_BOTH,
            "paired_hold_motor": "back",
            "paired_hold_side": SIDE_BOTH,
            "held_control": "back_up",
            "hold_start_delay_ms": 100,
            "hold_release_delay_ms": 100,
            # The standard OCTO controller declares a renewable stream hold (#483).
            "hold_lease_mode": "stream",
            "hold_lease_motor": "back",
        }

    async def test_octo_side_without_snapshot_not_minted(self, hass: HomeAssistant):
        left = self._octo_children(hass, left_snapshot=None)[SIDE_LEFT]
        await left.async_prime_offline_controller()
        # No snapshot -> Octo is not offline-mintable (keeps today's behaviour).
        assert left.capability_controller is None

    async def test_octo_star2_side_mints_offline_without_snapshot(self, hass: HomeAssistant):
        """Star2 has FIXED caps and no snapshot, but is statically offline-mintable
        (its controller builds without a client), so a paired Star2 side still gets
        its entities offline — unlike standard Octo, which needs a snapshot."""
        data = _paired_entry_data()
        data[CONF_BED_TYPE] = BED_TYPE_OCTO
        for child in data[CONF_PAIR_CHILDREN]:
            child[CONF_BED_TYPE] = BED_TYPE_OCTO
            child[CONF_PROTOCOL_VARIANT] = OCTO_VARIANT_STAR2
        entry = MockConfigEntry(domain=DOMAIN, data=data, unique_id="pair_star2", version=4)
        entry.add_to_hass(hass)
        left = _build_paired_children(hass, entry)[SIDE_LEFT]
        await left.async_prime_offline_controller()
        assert left.capability_controller is not None

    async def test_octo_star2_pair_offline_safe_without_snapshot(self, hass: HomeAssistant):
        """A Star2 entry is offline-safe with NO live snapshot, so the pairing gate
        must not demand a connection for it."""
        from custom_components.adjustable_bed.config_flow import (
            AdjustableBedConfigFlow,
        )

        star2 = MockConfigEntry(
            domain=DOMAIN,
            data={
                CONF_ADDRESS: LEFT_ADDR,
                CONF_BED_TYPE: BED_TYPE_OCTO,
                CONF_PROTOCOL_VARIANT: OCTO_VARIANT_STAR2,
            },
            unique_id=LEFT_ADDR,
            version=4,
        )
        star2.add_to_hass(hass)

        flow = AdjustableBedConfigFlow()
        flow.hass = hass
        assert flow._is_octo_star2(star2) is True
        assert flow._octo_capability_snapshot(star2) is None  # no dynamic snapshot


class TestOctoLegacyMotorFallbackSetup:
    """Octo's accepted legacy session still exposes real side cover entities."""

    @pytest.mark.parametrize(
        "connection_mode",
        [PAIR_CONNECTION_MODE_CONCURRENT, PAIR_CONNECTION_MODE_SEQUENTIAL],
    )
    async def test_missing_capabilities_keep_paired_child_covers_and_route_stop(
        self,
        hass: HomeAssistant,
        mock_coordinator_connected,
        mock_bleak_client,
        enable_custom_integrations,
        monkeypatch: pytest.MonkeyPatch,
        connection_mode: str,
    ) -> None:
        from custom_components.adjustable_bed.beds.octo import controller as octo_module
        from custom_components.adjustable_bed.beds.octo.controller import (
            OCTO_MOTOR_HEAD,
            OctoController,
        )
        from custom_components.adjustable_bed.const import CONF_OCTO_PIN
        from custom_components.adjustable_bed.cover import _cover_entities_for

        real_discover = OctoController.discover_features

        async def timeout_without_replies(awaitable, *, timeout: float) -> None:
            del timeout
            close = getattr(awaitable, "close", None)
            if close is not None:
                close()
            raise TimeoutError

        async def discover_with_absent_replies(controller: OctoController) -> bool:
            with patch.object(octo_module.asyncio, "wait_for", new=timeout_without_replies):
                return await real_discover(controller)

        monkeypatch.setattr(OctoController, "discover_features", discover_with_absent_replies)
        data = _paired_entry_data()
        data[CONF_BED_TYPE] = BED_TYPE_OCTO
        data[CONF_PAIR_CONNECTION_MODE] = connection_mode
        for child in data[CONF_PAIR_CHILDREN]:
            child[CONF_BED_TYPE] = BED_TYPE_OCTO
            child[CONF_MOTOR_COUNT] = 2
            child[CONF_OCTO_PIN] = ""
            child.pop("capabilities", None)

        async def disconnect_mock_client() -> None:
            mock_bleak_client.is_connected = False

        mock_bleak_client.disconnect.side_effect = disconnect_mock_client

        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Octo legacy pair",
            data=data,
            unique_id=f"pair_octo_legacy_motor_fallback_{connection_mode}",
            entry_id=f"pair_octo_legacy_motor_fallback_{connection_mode}",
            version=4,
        )
        entry.add_to_hass(hass)

        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        entity_id = registry.async_get_entity_id("cover", DOMAIN, f"{LEFT_ADDR}_back")
        assert entity_id is not None
        assert hass.states.get(entity_id) is not None

        pair = hass.data[DOMAIN][entry.entry_id]
        left = pair.children[SIDE_LEFT]
        controller = left.capability_controller
        assert isinstance(controller, OctoController)
        assert controller.controller_entity_discovery_complete is False
        assert controller.capability_snapshot() is None

        if connection_mode == PAIR_CONNECTION_MODE_SEQUENTIAL:
            assert not left.is_connected
            controller.on_disconnect()
            assert controller._session_ready is False
            assert {cover.unique_id for cover in _cover_entities_for(hass, left)} == {
                f"{LEFT_ADDR}_back",
                f"{LEFT_ADDR}_legs",
                f"{LEFT_ADDR}_back_legs",
            }

        mock_bleak_client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            "cover", "open_cover", {"entity_id": entity_id}, blocking=True
        )
        await hass.services.async_call(
            "cover", "stop_cover", {"entity_id": entity_id}, blocking=True
        )
        payloads = [call.args[1] for call in mock_bleak_client.write_gatt_char.call_args_list]
        assert controller._build_packet([0x02, 0x70], [OCTO_MOTOR_HEAD]) in payloads
        assert controller._build_packet([0x02, 0x73]) in payloads

        if connection_mode == PAIR_CONNECTION_MODE_CONCURRENT:
            controller.on_disconnect()
            assert controller._session_ready is False
            assert {cover.unique_id for cover in _cover_entities_for(hass, left)} == {
                f"{LEFT_ADDR}_back",
                f"{LEFT_ADDR}_legs",
                f"{LEFT_ADDR}_back_legs",
            }

        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


_OCTO_SNAPSHOT_POLICY = CapabilitySnapshotPolicy(paired_side_only=True)


class TestOctoSnapshotBackfill:
    """Phase 2.5 C3 (commit 4): a paired Octo side persists its freshly-discovered
    capability snapshot into its child descriptor on connect."""

    async def test_backfill_persists_snapshot_into_descriptor(self, hass: HomeAssistant):
        from types import SimpleNamespace

        data = _paired_entry_data()
        data[CONF_BED_TYPE] = BED_TYPE_OCTO
        for child in data[CONF_PAIR_CHILDREN]:
            child[CONF_BED_TYPE] = BED_TYPE_OCTO
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Octo",
            data=data,
            unique_id="pair_octo_bf",
            entry_id="pair_octo_bf",
            version=4,
        )
        entry.add_to_hass(hass)
        left = _build_paired_children(hass, entry)[SIDE_LEFT]

        snap = {"has_lights": True, "memory_count": 4, "has_rgbwi": False}
        left._controller = SimpleNamespace(capability_snapshot_policy=_OCTO_SNAPSHOT_POLICY, capability_snapshot=lambda: dict(snap))
        left._persist_capability_snapshot()

        # The snapshot was persisted into the parent entry's left descriptor.
        assert octo_snapshot_from_descriptor(get_child(entry.data, SIDE_LEFT)) == snap
        # Right side untouched.
        assert octo_snapshot_from_descriptor(get_child(entry.data, SIDE_RIGHT)) is None

    async def test_backfill_preserves_snapshot_on_incomplete_discovery(self, hass: HomeAssistant):
        """A later reconnect whose discover_features() times out yields NO snapshot
        (capability_snapshot() returns None once it gates on the CAP_END sentinel),
        so backfill must NOT erase the pairing-time capabilities. Regression for a
        transient timeout's fallback profile overwriting a real descriptor and
        dropping offline memory/light entities on the next reload."""
        from types import SimpleNamespace

        data = _paired_entry_data()
        data[CONF_BED_TYPE] = BED_TYPE_OCTO
        for child in data[CONF_PAIR_CHILDREN]:
            child[CONF_BED_TYPE] = BED_TYPE_OCTO
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Octo",
            data=data,
            unique_id="pair_octo_bf2",
            entry_id="pair_octo_bf2",
            version=4,
        )
        entry.add_to_hass(hass)
        left = _build_paired_children(hass, entry)[SIDE_LEFT]

        real = {"has_lights": True, "memory_count": 4, "has_rgbwi": True}
        left._controller = SimpleNamespace(capability_snapshot_policy=_OCTO_SNAPSHOT_POLICY, capability_snapshot=lambda: dict(real))
        left._persist_capability_snapshot()
        assert octo_snapshot_from_descriptor(get_child(entry.data, SIDE_LEFT)) == real

        # Transient discovery timeout -> capability_snapshot() is None -> no-op,
        # the real pairing-time snapshot survives.
        left._controller = SimpleNamespace(capability_snapshot_policy=_OCTO_SNAPSHOT_POLICY, capability_snapshot=lambda: None)
        left._persist_capability_snapshot()
        assert octo_snapshot_from_descriptor(get_child(entry.data, SIDE_LEFT)) == real

    async def test_backfill_refreshes_stale_offline_controller(self, hass: HomeAssistant):
        """A backfill that discovers NEW caps must also refresh the in-memory
        offline controller, so a later sequential release cannot fall back to the
        stale pairing-time controller before the cache refresh runs."""
        from types import SimpleNamespace

        data = _paired_entry_data()
        data[CONF_BED_TYPE] = BED_TYPE_OCTO
        for child in data[CONF_PAIR_CHILDREN]:
            child[CONF_BED_TYPE] = BED_TYPE_OCTO
        entry = MockConfigEntry(
            domain=DOMAIN,
            title="Octo",
            data=data,
            unique_id="pair_octo_refresh",
            entry_id="pair_octo_refresh",
            version=4,
        )
        entry.add_to_hass(hass)
        left = _build_paired_children(hass, entry)[SIDE_LEFT]

        # Offline controller minted from the OLD pairing-time snapshot.
        stale = SimpleNamespace(tag="stale-pairing-time")
        left._offline_controller = stale
        # Live controller has freshly discovered (different) caps.
        new_snap = {"has_lights": True, "memory_count": 4, "has_rgbwi": True}
        live = SimpleNamespace(capability_snapshot_policy=_OCTO_SNAPSHOT_POLICY, capability_snapshot=lambda: dict(new_snap))
        left._controller = live

        left._persist_capability_snapshot()

        # Descriptor backfilled AND the offline controller refreshed to the live
        # one (no longer the stale pairing-time controller).
        assert octo_snapshot_from_descriptor(get_child(entry.data, SIDE_LEFT)) == new_snap
        assert left._offline_controller is live
        assert left._offline_controller is not stale
