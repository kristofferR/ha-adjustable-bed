"""Single-receiver split-head setup and controls for LP Control Gen2."""

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import patch

import pytest
from bleak.exc import BleakError
from homeassistant.config_entries import SOURCE_BLUETOOTH, SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.leggett.gen2 import LeggettGen2Controller
from custom_components.adjustable_bed.codec.leggett_gen2 import LeggettGen2Commands
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator
from custom_components.adjustable_bed.pairing import (
    build_pair_entry_data,
    effective_child_data,
    side_setup,
    standalone_config_after_split,
)
from custom_components.adjustable_bed.pairing_candidates import (
    CONF_PAIR_SELECTION,
    encode_pair_selection,
)
from custom_components.adjustable_bed.profile_migration import async_staged_runtime
from custom_components.adjustable_bed.runtime_data import entry_runtime
from custom_components.adjustable_bed.state_keys import (
    LIGHT_LEVEL,
    REMOTE_CONTROL_LOCK,
    UNDER_BED_LIGHTS_RGB,
    massage_intensity,
)
from scripts.wire_snapshot import FakeClock, virtual_time
from tests.test_config_flow import BluezReadStatus, LocalBondInventory, _patch_inventory
from tests.test_leggett_family_flow import entry_for, reconfigure
from tests.test_lp_control_gen2 import ADDRESS, _call, _entity_id, _keys, _writes

SPLIT = const.CONF_LEGGETT_GEN2_SPLIT_HEAD
PRODUCT = const.CONF_LEGGETT_GEN2_PRODUCT_ID
REVIEW_ROUTE = "leggett_gen2:auto"

# The reachable AB catalog, grouped by the primary axes the app shows.
HEAD_FOOT = (8, 10, 12, 14, 15, 10000, 10012, 10027, 10029, 10034)
PILLOW_HEAD_FOOT = (9, 11, 13, 16, 10002, 10013)
HEAD_LUMBAR_FOOT = (10017,)
ALL_AXES = (5, 7, 10010, 10018, 10022, 10036)
NO_SECOND_HEAD_BEDS = (10011, 10014, 10015, 10016, 10019)
NO_SECOND_HEAD = (*NO_SECOND_HEAD_BEDS, 10030, 99999, None)


def test_second_head_codec_matches_the_app_vectors():
    assert bytes.fromhex("4d203a343a") == LeggettGen2Commands.MOTOR_SECOND_HEAD_UP
    assert bytes.fromhex("4d20343a3a") == LeggettGen2Commands.MOTOR_SECOND_HEAD_DOWN
    assert bytes.fromhex("4d203a3a34") == LeggettGen2Commands.MOTOR_SECOND_HEAD_STOP


@pytest.fixture
def advertisement(mock_bluetooth_service_info_leggett, mock_async_ble_device_from_address):
    info = mock_bluetooth_service_info_leggett
    info.address = ADDRESS
    info.device = mock_async_ble_device_from_address.return_value
    info.device.address = ADDRESS

    def report(product):
        info.manufacturer_data = (
            {2349: b"XP" + product.to_bytes(4, "little")} if product is not None else {}
        )
        return info

    return report


def _lookup(info):
    return patch(
        "homeassistant.components.bluetooth.async_last_service_info",
        side_effect=lambda _hass, address, *, connectable: (
            info if info is not None and address == info.address else None
        ),
    )


def _split_default(result):
    return next(
        marker.default() for marker in result["data_schema"].schema if marker.schema == SPLIT
    )


async def _discover(hass, info):
    manager = hass.config_entries.flow
    result = await manager.async_init(const.DOMAIN, context={"source": SOURCE_BLUETOOTH}, data=info)
    if result["step_id"] == "bluetooth_confirm":
        result = await manager.async_configure(result["flow_id"], {})
    assert result["step_id"] == "leggett_family"
    return await manager.async_configure(result["flow_id"], {"choice": "lp_control_gen2"})


async def _finish(hass, result):
    manager = hass.config_entries.flow
    assert result["step_id"] == "finish_settings"
    with _patch_inventory(LocalBondInventory(status=BluezReadStatus.OK)):
        result = await manager.async_configure(result["flow_id"], {})
        assert result["step_id"] == "bluetooth_pairing"
        result = await manager.async_configure(result["flow_id"], {"action": "pair_now"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    return result["result"]


@pytest.mark.parametrize(
    ("product", "primary"),
    [
        *((item, {"back", "legs"}) for item in HEAD_FOOT),
        *((item, {"back", "legs", "pillow"}) for item in PILLOW_HEAD_FOOT),
        *((item, {"back", "legs", "lumbar"}) for item in HEAD_LUMBAR_FOOT),
        *((item, {"back", "legs", "pillow", "lumbar"}) for item in ALL_AXES),
    ],
)
async def test_known_layouts_reach_the_second_head_on_the_discovered_receiver(
    hass,
    advertisement,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
    product,
    primary,
):
    info = advertisement(product)
    with _lookup(info):
        result = await _discover(hass, info)
        assert result["step_id"] == "profile_questions"
        assert _split_default(result) is False
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {SPLIT: True})
        entry = await _finish(hass, result)
        assert entry.data[SPLIT] is True and entry.data[PRODUCT] == product
        assert _keys(hass, entry, "cover") == primary | {"second_head"}
        assert _writes(mock_bleak_client) == [b"GET STATE"]
        second_head = _entity_id(hass, "cover", "second_head")
        state = hass.states.get(second_head)
        assert state is not None and state.attributes["hold_lease_motor"] == "second_head"
        device_id = er.async_get(hass).async_get(second_head).device_id
        with virtual_time(FakeClock()):
            for direction, frame in (("up", b"M :4:"), ("down", b"M 4::")):
                assert await _call(
                    hass,
                    mock_bleak_client,
                    const.DOMAIN,
                    "timed_move",
                    {
                        "device_id": device_id,
                        "motor": "second_head",
                        "direction": direction,
                        "duration_ms": 100,
                    },
                ) == [frame, b"M ::4"]
        assert await _call(
            hass,
            mock_bleak_client,
            "cover",
            "stop_cover",
            {
                "entity_id": second_head,
            },
        ) == [b"M ::4"]


@pytest.mark.parametrize("product", NO_SECOND_HEAD)
async def test_ineligible_layouts_do_not_offer_second_head(
    hass,
    advertisement,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
    product,
):
    info = advertisement(product)
    with _lookup(info):
        result = await _discover(hass, info)
        assert result["step_id"] == "finish_settings"
        entry = await _finish(hass, result)
        assert SPLIT not in entry.data
        assert entry.data.get(PRODUCT) == (product if product in NO_SECOND_HEAD_BEDS else None)
        assert "second_head" not in _keys(hass, entry, "cover")
        assert _writes(mock_bleak_client) == [b"GET STATE"]


async def test_split_head_reconfigure_keeps_the_link_and_user_settings(
    hass,
    advertisement,
    mock_coordinator_connected,
    mock_establish_connection,
    mock_bleak_client,
    enable_custom_integrations,
):
    entry = entry_for(
        hass,
        **{
            CONF_ADDRESS: ADDRESS,
            const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_GEN2,
            const.CONF_MOTOR_COUNT: 3,
            const.CONF_HAS_MASSAGE: False,
            const.CONF_MOTOR_PULSE_COUNT: 9,
            const.CONF_MOTOR_PULSE_USER_SET: True,
            const.CONF_PREFERRED_ADAPTER: "local",
            const.CONF_IDLE_DISCONNECT_SECONDS: 99,
        },
    )
    options = {const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_ALWAYS}
    hass.config_entries.async_update_entry(entry, options=options)
    with _lookup(advertisement(10012)):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert "second_head" not in _keys(hass, entry, "cover")
    before = {
        key: entry.data[key]
        for key in (
            const.CONF_MOTOR_COUNT,
            const.CONF_HAS_MASSAGE,
            const.CONF_MOTOR_PULSE_COUNT,
            const.CONF_MOTOR_PULSE_USER_SET,
            const.CONF_PREFERRED_ADAPTER,
            const.CONF_IDLE_DISCONNECT_SECONDS,
        )
    }
    back = _entity_id(hass, "cover", "back")
    runtime = entry_runtime(hass, entry.entry_id)
    mock_bleak_client.disconnect.reset_mock()
    mock_establish_connection.reset_mock()
    with patch.object(
        mock_establish_connection, "side_effect", ConnectionError("Pairing window closed")
    ):
        with _lookup(advertisement(10012)):
            await _change_split(hass, entry, current=False, selected=True)
            await hass.async_block_till_done()
        mock_bleak_client.disconnect.assert_not_awaited()
        mock_establish_connection.assert_not_awaited()
        assert entry_runtime(hass, entry.entry_id) is runtime
        second = _entity_id(hass, "cover", "second_head")
        assert hass.states.get(second) is not None
        device_id = er.async_get(hass).async_get(second).device_id
        with virtual_time(FakeClock()):
            assert await _call(
                hass,
                mock_bleak_client,
                const.DOMAIN,
                "timed_move",
                {
                    "device_id": device_id,
                    "motor": "second_head",
                    "direction": "up",
                    "duration_ms": 100,
                },
            ) == [b"M :4:", b"M ::4"]
        mock_bleak_client.write_gatt_char.reset_mock()
        await _change_split(hass, entry, current=True, selected=False)
        await hass.async_block_till_done()
        mock_bleak_client.disconnect.assert_not_awaited()
        mock_establish_connection.assert_not_awaited()
    assert _entity_id(hass, "cover", "back") == back
    assert entry.data[PRODUCT] == 10012
    assert _entity_id(hass, "cover", "second_head") == second
    assert entry.data[SPLIT] is False
    state = hass.states.get(second)
    assert state is None or state.state == "unavailable"
    assert CONF_NAME not in entry.data
    assert {key: entry.data[key] for key in before} == before
    assert entry.options == options
    mock_bleak_client.write_gatt_char.assert_not_awaited()


async def _preview_split(hass, entry, *, current, selected):
    manager = hass.config_entries.flow
    result = await reconfigure(hass, entry)
    if result["type"] is FlowResultType.MENU:
        result = await manager.async_configure(
            result["flow_id"], {"next_step_id": "reconfigure_choose"}
        )
    assert result["step_id"] == "leggett_family"
    result = await manager.async_configure(result["flow_id"], {"choice": "lp_control_gen2"})
    assert result["step_id"] == "profile_questions"
    assert _split_default(result) is current
    result = await manager.async_configure(result["flow_id"], {SPLIT: selected})
    assert result["step_id"] == "migration_confirm"
    return result


async def _change_split(hass, entry, *, current, selected):
    preview = await _preview_split(hass, entry, current=current, selected=selected)
    result = await hass.config_entries.flow.async_configure(
        preview["flow_id"], {"action": "apply"}
    )
    assert result["reason"] == "migration_applied"


@pytest.mark.parametrize(
    ("action", "pending"), [("abort", False), ("keep", False), ("keep", True), ("apply", True)]
)
async def test_split_head_preview_preserves_the_only_link(
    hass,
    advertisement,
    mock_coordinator_connected,
    mock_establish_connection,
    mock_bleak_client,
    enable_custom_integrations,
    action,
    pending,
):
    entry = entry_for(hass, address=ADDRESS, bed_type=const.BED_TYPE_LEGGETT_GEN2)
    client = mock_bleak_client
    with _lookup(advertisement(10012)):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        runtime = entry_runtime(hass, entry.entry_id)
        controller = runtime.controller
        assert controller is not None and controller.client is client and client.is_connected
        registry = er.async_get(hass)
        back = _entity_id(hass, "cover", "back")
        registry.async_update_entity(back, name="Reading head")
        saved_back = registry.async_get(back)
        client.disconnect.reset_mock()
        client.write_gatt_char.reset_mock()
        mock_establish_connection.reset_mock()

        with patch.object(
            mock_establish_connection, "side_effect", ConnectionError("Pairing window closed")
        ):
            if pending:
                # Simulate a pending review added after the original link was set up.
                hass.config_entries.async_update_entry(
                    entry,
                    data={**entry.data, const.CONF_PROFILE_REVIEW_PENDING: REVIEW_ROUTE},
                )
                await hass.async_block_till_done()
                assert entry.state is ConfigEntryState.LOADED
            saved = dict(entry.data)
            manager = hass.config_entries.flow
            preview = await _preview_split(hass, entry, current=False, selected=True)
            if action == "abort":
                manager.async_abort(preview["flow_id"])
            else:
                result = await manager.async_configure(preview["flow_id"], {"action": action})
                assert result["reason"] == (
                    "migration_kept" if action == "keep" else "migration_applied"
                )
            await hass.async_block_till_done()

            assert entry.state is ConfigEntryState.LOADED
            assert entry_runtime(hass, entry.entry_id) is runtime
            assert runtime.controller is controller and controller.client is client
            assert client.is_connected
            client.disconnect.assert_not_awaited()
            mock_establish_connection.assert_not_awaited()
            client.write_gatt_char.assert_not_awaited()
            assert registry.async_get(back) is saved_back
            if action == "keep":
                saved.pop(const.CONF_PROFILE_REVIEW_PENDING, None)
                current = dict(entry.data)
                kept = current.pop(const.CONF_PROFILE_REVIEW_KEPT)
                assert kept["route"] == REVIEW_ROUTE
                assert current == saved
            elif action == "apply":
                assert const.CONF_PROFILE_REVIEW_PENDING not in entry.data
                assert entry.data[PRODUCT] == 10012 and entry.data[SPLIT] is True
            else:
                assert entry.data == saved
            assert ("second_head" in _keys(hass, entry, "cover")) is (action == "apply")
            with virtual_time(FakeClock()):
                frames = await _call(hass, client, "cover", "open_cover", {"entity_id": back})
            assert set(frames[:-1]) == {b"M :0:"} and frames[-1] == b"M ::0"


@pytest.mark.parametrize(
    "change",
    [
        pytest.param({"title": "New title"}, id="title"),
        pytest.param({"pref_disable_polling": True}, id="polling"),
        pytest.param({"options": {const.CONF_MOTOR_PULSE_COUNT: 6}}, id="options"),
    ],
)
async def test_profile_review_metadata_still_allows_other_entry_changes_to_reload(
    hass, mock_coordinator_connected, enable_custom_integrations, change
):
    entry = entry_for(hass, **{const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_GEN2})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert isinstance(runtime, AdjustableBedCoordinator)
    with patch.object(
        hass.config_entries, "async_reload", wraps=hass.config_entries.async_reload
    ) as reload_entry:
        # A bond write uses the existing exemption, without covering the next save.
        established = not entry.data.get(const.CONF_BLE_BOND_ESTABLISHED, False)
        runtime.begin_internal_bond_update(established)
        assert hass.config_entries.async_update_entry(
            entry, data={**entry.data, const.CONF_BLE_BOND_ESTABLISHED: established}
        )
        await hass.async_block_till_done()
        reload_entry.assert_not_awaited()
        # A new review mark and the other setting are saved in one update.
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, const.CONF_PROFILE_REVIEW_PENDING: REVIEW_ROUTE}, **change
        )
        await hass.async_block_till_done()
        reload_entry.assert_awaited_once_with(entry.entry_id)


@pytest.mark.parametrize("change_at", ["question", "confirmation"])
async def test_reconfigure_requires_a_new_answer_when_the_product_changes(
    hass,
    advertisement,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
    change_at,
):
    entry = entry_for(
        hass,
        **{
            CONF_ADDRESS: ADDRESS,
            const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_GEN2,
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    manager = hass.config_entries.flow
    with _lookup(advertisement(7)):
        result = await reconfigure(hass, entry)
        result = await manager.async_configure(result["flow_id"], {"choice": "lp_control_gen2"})
        assert result["step_id"] == "profile_questions"
        if change_at == "confirmation":
            result = await manager.async_configure(result["flow_id"], {SPLIT: True})
            assert result["step_id"] == "migration_confirm"
    with _lookup(advertisement(8)):
        answer = {SPLIT: True} if change_at == "question" else {"action": "apply"}
        result = await manager.async_configure(result["flow_id"], answer)
        assert result["step_id"] == "profile_questions"
        assert _split_default(result) is False
        assert PRODUCT not in entry.data
        result = await manager.async_configure(result["flow_id"], {SPLIT: False})
        assert result["step_id"] == "migration_confirm"
        result = await manager.async_configure(result["flow_id"], {"action": "apply"})
        assert result["reason"] == "migration_applied"
        await hass.async_block_till_done()
    assert entry.data[PRODUCT] == 8 and entry.data[SPLIT] is False
    assert "second_head" not in _keys(hass, entry, "cover")
    assert _writes(mock_bleak_client) == [b"GET STATE"]


async def test_reconfigure_updates_the_existing_light_in_both_directions(
    hass,
    advertisement,
    mock_coordinator_connected,
    mock_bleak_client,
    mock_establish_connection,
    enable_custom_integrations,
):
    entry = entry_for(
        hass,
        **{
            CONF_ADDRESS: ADDRESS,
            const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_GEN2,
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    client = mock_bleak_client
    light = _entity_id(hass, "light", "under_bed_lights")
    registry = er.async_get(hass)
    registry.async_update_entity(light, name="Reading light")
    assert hass.states.get(light).attributes["supported_color_modes"] == ["rgb"]
    client.disconnect.reset_mock()
    mock_establish_connection.reset_mock()
    with _lookup(advertisement(10012)):
        await _change_split(hass, entry, current=False, selected=True)
        await hass.async_block_till_done()
    assert await _call(
        hass,
        client,
        "light",
        "turn_on",
        {
            "entity_id": light,
            "rgb_color": [10, 200, 100],
        },
    ) == [b"UBL TOGGLE"]
    assert hass.states.get(light).attributes["supported_color_modes"] == ["onoff"]
    assert await _call(hass, client, "light", "turn_off", {"entity_id": light}) == [b"UBL TOGGLE"]

    with _lookup(advertisement(8)):
        await _change_split(hass, entry, current=False, selected=True)
        await hass.async_block_till_done()
    assert _entity_id(hass, "light", "under_bed_lights") == light
    assert registry.async_get(light).name == "Reading light"
    assert hass.states.get(light).attributes["supported_color_modes"] == ["rgb"]
    assert await _call(
        hass,
        client,
        "light",
        "turn_on",
        {
            "entity_id": light,
            "rgb_color": [10, 200, 100],
        },
    ) == [b"RGBSET 0:0AC864FF"]

    client.write_gatt_char.reset_mock()
    with _lookup(advertisement(10013)):
        await _change_split(hass, entry, current=False, selected=True)
        await hass.async_block_till_done()
    assert _entity_id(hass, "light", "under_bed_lights") == light
    assert hass.states.get(light).state == "unavailable"
    assert hass.states.get(light).attributes["supported_color_modes"] == ["rgb"]
    with _lookup(advertisement(10012)):
        await _change_split(hass, entry, current=False, selected=True)
        await hass.async_block_till_done()
    assert _entity_id(hass, "light", "under_bed_lights") == light
    assert hass.states.get(light).state != "unavailable"
    assert hass.states.get(light).attributes["supported_color_modes"] == ["onoff"]
    assert _writes(client) == [b"GET STATE"]
    client.disconnect.assert_not_awaited()
    mock_establish_connection.assert_not_awaited()
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(("service", "mode"), [("turn_on", 1), ("turn_off", 4), ("turn_on", None)])
async def test_restored_single_colour_light_uses_reported_power(
    hass,
    advertisement,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
    service,
    mode,
):
    entry = entry_for(
        hass,
        **{
            CONF_ADDRESS: ADDRESS,
            const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_GEN2,
            PRODUCT: 10012,
            SPLIT: False,
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    client = mock_bleak_client
    notify = client.start_notify.await_args.args[1]
    light = _entity_id(hass, "light", "under_bed_lights")
    report = bytearray([0, 0, 0, 0, 0, 0, mode or 1, 255, 255, 255, 255])
    notify(None, report)
    with _lookup(advertisement(10013)):
        await _change_split(hass, entry, current=False, selected=False)
        await hass.async_block_till_done()

    async def receiver(_uuid, frame, **_kwargs):
        if frame == b"GET STATE" and mode is not None:
            notify(None, report)

    client.write_gatt_char.side_effect = receiver
    client.write_gatt_char.reset_mock()
    with _lookup(advertisement(10012)):
        await _change_split(hass, entry, current=False, selected=False)
        await hass.async_block_till_done()
        if mode is None:
            with pytest.raises(HomeAssistantError, match="light's state is not known"):
                await hass.services.async_call(
                    "light", service, {"entity_id": light}, blocking=True
                )
        else:
            await hass.services.async_call("light", service, {"entity_id": light}, blocking=True)
            assert hass.states.get(light).state == ("on" if mode == 1 else "off")
        assert _writes(client) == [b"GET STATE"] * (2 if mode is None else 1)
        assert client.start_notify.await_args.args[1] is notify
        if mode is not None:
            change_power = "turn_off" if mode == 1 else "turn_on"
            assert await _call(hass, client, "light", change_power, {"entity_id": light}) == [
                b"UBL TOGGLE",
            ]


@pytest.mark.parametrize(
    ("original_product", "other_product", "withdrawn"),
    [
        (
            7,
            10012,
            (
                ("cover", "pillow"),
                ("cover", "lumbar"),
                ("number", "light_level"),
                ("number", "massage_foot_intensity"),
                ("button", "massage_all_toggle"),
                ("button", "massage_foot_up"),
                ("button", "massage_foot_down"),
                ("select", "controller_select_leggett_gen2_wave_speed"),
            ),
        ),
        (
            10036,
            10013,
            (
                ("cover", "lumbar"),
                ("light", "under_bed_lights"),
                ("button", "save_light_default"),
                ("button", "preset_memory_4"),
                ("button", "program_memory_4"),
                ("button", "massage_all_off"),
                ("button", "massage_mode_step"),
                ("number", "massage_head_intensity"),
                ("select", "controller_select_leggett_gen2_lp_sense"),
                ("sensor", "leggett_gen2_lp_sense_status"),
            ),
        ),
        (7, 10017, (("button", "preset_flat"),)),
    ],
)
async def test_reconfigure_restores_customized_model_controls(
    hass,
    advertisement,
    mock_coordinator_connected,
    mock_bleak_client,
    mock_establish_connection,
    enable_custom_integrations,
    original_product,
    other_product,
    withdrawn,
):
    entry = entry_for(
        hass,
        **{
            CONF_ADDRESS: ADDRESS,
            const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_GEN2,
            const.CONF_HAS_MASSAGE: True,
            PRODUCT: original_product,
            SPLIT: False,
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    for domain, key in withdrawn:
        entity_id = _entity_id(hass, domain, key)
        registry.async_update_entity(entity_id, disabled_by=None)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    originals = [
        registry.async_update_entity(
            _entity_id(hass, domain, key),
            new_entity_id=f"{domain}.bedroom_{key}",
            name=f"Bedroom {key}",
            icon="mdi:bed",
        )
        for domain, key in withdrawn
    ]
    client = mock_bleak_client
    runtime = entry_runtime(hass, entry.entry_id)
    notify = client.start_notify.await_args.args[1]
    notify(None, bytearray([0x21, 0x40, 0xC0, 0xC2, 0, 0, 1, 9, 15, 99, 89, 0, 0, 0, 0]))
    assert runtime.controller_state.get(UNDER_BED_LIGHTS_RGB) == (9, 15, 99)
    assert runtime.controller_state.get(LIGHT_LEVEL) == 89
    assert runtime.controller_state.get(massage_intensity("foot")) is not None
    head_level = runtime.controller_state.get(massage_intensity("head"))
    assert head_level is not None
    client.write_gatt_char.reset_mock()
    client.disconnect.reset_mock()
    mock_establish_connection.reset_mock()
    with _lookup(advertisement(other_product)):
        await _change_split(hass, entry, current=False, selected=False)
        await hass.async_block_till_done()
    assert runtime.controller_state.get(UNDER_BED_LIGHTS_RGB) is None
    assert runtime.controller_state.get(LIGHT_LEVEL) is None
    if other_product != 10017:
        assert runtime.controller_state.get(massage_intensity("foot")) is None
    if other_product == 10012:
        assert runtime.controller_state.get(massage_intensity("head")) == head_level
    for original in originals:
        row = registry.async_get(original.entity_id)
        assert row is not None
        assert (row.id, row.name, row.icon) == (original.id, original.name, original.icon)
        assert hass.states.get(row.entity_id).state == "unavailable"
    with _lookup(advertisement(original_product)):
        await _change_split(hass, entry, current=False, selected=False)
        await hass.async_block_till_done()
    for original in originals:
        row = registry.async_get(original.entity_id)
        assert (row.id, row.name, row.icon) == (original.id, original.name, original.icon)
        assert hass.states.get(row.entity_id).state != "unavailable"
    assert _writes(client) == [b"GET STATE"]
    client.disconnect.assert_not_awaited()
    mock_establish_connection.assert_not_awaited()
    assert client.start_notify.await_args.args[1] is notify
    if (pillow := registry.async_get("cover.bedroom_pillow")) is not None:
        with virtual_time(FakeClock()):
            assert await _call(
                hass,
                client,
                const.DOMAIN,
                "timed_move",
                {
                    "device_id": pillow.device_id,
                    "motor": "pillow",
                    "direction": "up",
                    "duration_ms": 100,
                },
            ) == [b"M :2:", b"M ::2"]


@pytest.mark.parametrize("reported", [True, False, None])
async def test_reconfigure_rechecks_the_lock_after_a_lockless_model(
    hass,
    advertisement,
    mock_coordinator_connected,
    mock_bleak_client,
    mock_establish_connection,
    enable_custom_integrations,
    reported,
):
    entry = entry_for(
        hass,
        **{
            CONF_ADDRESS: ADDRESS,
            const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_GEN2,
            PRODUCT: 7,
            SPLIT: False,
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    client = mock_bleak_client
    registry = er.async_get(hass)
    lock = registry.async_update_entity(
        _entity_id(hass, "switch", "remote_control_lock"), name="Bed lock"
    )
    device = {"device_id": lock.device_id}
    move = {**device, "motor": "back", "direction": "up", "duration_ms": 100}
    notify = client.start_notify.await_args.args[1]
    notify(None, bytearray(12) + bytearray([0x80 if reported is not False else 0]))
    if reported is None:
        with virtual_time(FakeClock()), pytest.raises(HomeAssistantError, match="did not report"):
            await _call(hass, client, "switch", "turn_off", {"entity_id": lock.entity_id})
    state = {False: "off", True: "on", None: "unknown"}[reported]
    assert hass.states.get(lock.entity_id).state == state
    client.write_gatt_char.reset_mock()
    client.disconnect.reset_mock()
    mock_establish_connection.reset_mock()
    with _lookup(advertisement(7)):
        await _change_split(hass, entry, current=False, selected=True)
        await hass.async_block_till_done()
        assert hass.states.get(lock.entity_id).state == state
    with _lookup(advertisement(10027)):
        await _change_split(hass, entry, current=False, selected=False)
        await hass.async_block_till_done()
        with virtual_time(FakeClock()):
            assert await _call(hass, client, const.DOMAIN, "timed_move", move) == [
                b"M :0:",
                b"M ::0",
            ]
    assert hass.states.get(lock.entity_id).state == "unavailable"
    notify(None, bytearray(13))  # The same bytes must not unlock the lockless model.
    client.write_gatt_char.reset_mock()

    async def report_unlocked(_uuid, frame, **_kwargs):
        if frame == b"GET STATE":
            notify(None, bytearray(13))

    if reported is False:
        client.write_gatt_char.side_effect = report_unlocked
    with _lookup(advertisement(7)):
        await _change_split(hass, entry, current=False, selected=False)
        await hass.async_block_till_done()
        assert registry.async_get(lock.entity_id).id == lock.id
        assert client.start_notify.await_args.args[1] is notify
        assert _writes(client) == [b"GET STATE"]
        if reported is False:
            assert hass.states.get(lock.entity_id).state == "off"
            with virtual_time(FakeClock()):
                assert await _call(hass, client, const.DOMAIN, "timed_move", move) == [
                    b"M :0:",
                    b"M ::0",
                ]
            client.write_gatt_char.side_effect = None
        else:
            assert hass.states.get(lock.entity_id).state == "unknown"
            with pytest.raises(HomeAssistantError, match="Wait for the bed"):
                await _call(hass, client, const.DOMAIN, "timed_move", move)
            assert _writes(client) == [b"GET STATE"]
        assert await _call(hass, client, const.DOMAIN, "stop_all", device) == [b"STOP"]
        client.disconnect.assert_not_awaited()
        mock_establish_connection.assert_not_awaited()
        runtime = entry_runtime(hass, entry.entry_id)
        assert isinstance(runtime, AdjustableBedCoordinator)
        assert await runtime.async_disconnect("idle_timeout", serialize_with_commands=True)
        with pytest.raises(HomeAssistantError, match="Wait for the bed"):
            await _call(hass, client, const.DOMAIN, "timed_move", move)
        assert _writes(client) == [b"GET STATE"]
        notify(None, bytearray(13))  # A report from the old link does not count.
        assert hass.states.get(lock.entity_id).state == "unknown"
        client.start_notify.await_args.args[1](None, bytearray(13))
        assert hass.states.get(lock.entity_id).state == "off"
        with virtual_time(FakeClock()):
            assert await _call(hass, client, const.DOMAIN, "timed_move", move) == [
                b"M :0:",
                b"M ::0",
            ]


async def test_reconnect_restores_the_configured_second_head_on_the_matching_product(
    hass, advertisement, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations,
):
    entry = entry_for(
        hass, address=ADDRESS, bed_type=const.BED_TYPE_LEGGETT_GEN2, **{PRODUCT: 7, SPLIT: True}
    )
    with _lookup(advertisement(8)):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert isinstance(runtime, AdjustableBedCoordinator)
    assert "second_head" not in _keys(hass, entry, "cover")
    for product in (7, 8, 7):
        assert await runtime.async_disconnect("idle_timeout", serialize_with_commands=True)
        with _lookup(advertisement(product)):
            assert await runtime.async_ensure_connected()
            await hass.async_block_till_done()
        assert entry_runtime(hass, entry.entry_id) is runtime
        second_head = _entity_id(hass, "cover", "second_head")
        state = hass.states.get(second_head)
        if product == 8:
            assert state is None or state.state == "unavailable"
        else:
            assert state is not None and state.state != "unavailable"
    assert entry.data[PRODUCT] == 7 and entry.data[SPLIT] is True
    assert await runtime.async_disconnect("idle_timeout", serialize_with_commands=True)
    await hass.async_block_till_done()
    assert hass.states.get(second_head).state != "unavailable"
    with _lookup(advertisement(7)), virtual_time(FakeClock()):
        writes = await _call(hass, mock_bleak_client, "cover", "open_cover", {"entity_id": second_head})
    assert set(writes[:-1]) == {b"M :4:"} and writes[-1] == b"M ::4"


async def test_reconnect_uses_the_advertised_lock_capability_without_resaving_the_entry(
    hass,
    advertisement,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
):
    entry = entry_for(
        hass,
        **{
            CONF_ADDRESS: ADDRESS,
            const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_GEN2,
            PRODUCT: 7,
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert isinstance(runtime, AdjustableBedCoordinator)
    client = mock_bleak_client
    client.start_notify.await_args.args[1](None, bytearray(12) + bytearray([0x80]))
    back = er.async_get(hass).async_get(_entity_id(hass, "cover", "back"))
    move = {"device_id": back.device_id, "motor": "back", "direction": "up", "duration_ms": 100}
    assert await runtime.async_disconnect("idle_timeout", serialize_with_commands=True)
    with _lookup(advertisement(10027)), virtual_time(FakeClock()):
        assert await _call(hass, client, const.DOMAIN, "timed_move", move) == [b"M :0:", b"M ::0"]
    assert _writes(client) == [b"GET STATE", b"M :0:", b"M ::0"]
    assert await runtime.async_disconnect("idle_timeout", serialize_with_commands=True)
    with _lookup(advertisement(7)), pytest.raises(HomeAssistantError, match="Wait for the bed"):
        await _call(hass, client, const.DOMAIN, "timed_move", move)
    assert _writes(client) == [b"GET STATE"]
    assert entry_runtime(hass, entry.entry_id) is runtime
    assert entry.data[PRODUCT] == 7


@pytest.mark.parametrize("read_error", [BleakError, asyncio.CancelledError])
async def test_failed_restore_read_retries_before_moving(
    hass,
    advertisement,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
    read_error,
):
    entry = entry_for(
        hass,
        **{
            CONF_ADDRESS: ADDRESS,
            const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_GEN2,
            PRODUCT: 10027,
            SPLIT: False,
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    client = mock_bleak_client
    notify = client.start_notify.await_args.args[1]
    back = _entity_id(hass, "cover", "back")
    device = {"device_id": er.async_get(hass).async_get(back).device_id}
    move = {**device, "motor": "back", "direction": "up", "duration_ms": 100}
    replies = iter([read_error, None])

    async def receiver(_uuid, frame, **_kwargs):
        if frame == b"GET STATE":
            if fault := next(replies):
                raise fault("restore read failed")
            notify(None, bytearray(13))

    client.write_gatt_char.side_effect = receiver
    client.write_gatt_char.reset_mock()
    with _lookup(advertisement(7)), virtual_time(FakeClock()):
        await _change_split(hass, entry, current=False, selected=False)
        await hass.async_block_till_done()
        assert _writes(client) == [b"GET STATE"]
        await hass.services.async_call(const.DOMAIN, "stop_all", device, blocking=True)
        assert _writes(client) == [b"GET STATE", b"STOP"]
        await hass.services.async_call(const.DOMAIN, "timed_move", move, blocking=True)
        assert _writes(client) == [b"GET STATE", b"STOP", b"GET STATE", b"M :0:", b"M ::0"]
        lock = _entity_id(hass, "switch", "remote_control_lock")
        assert hass.states.get(lock).state == "off"


@pytest.mark.parametrize("early_release", [False, True])
async def test_head_two_command_rechecks_the_saved_layout_after_the_state_read(
    hass,
    advertisement,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
    early_release,
):
    entry = entry_for(
        hass,
        **{
            CONF_ADDRESS: ADDRESS,
            const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_GEN2,
            PRODUCT: 10027,
            SPLIT: True,
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert isinstance(runtime, AdjustableBedCoordinator)
    client = mock_bleak_client
    second = er.async_get(hass).async_get(_entity_id(hass, "cover", "second_head"))
    device = {"device_id": second.device_id}
    move = {**device, "motor": "second_head", "direction": "up", "duration_ms": 100}
    lease = {"hold_owner": "dashboard", "hold_generation": 1} if early_release else {}
    if early_release:
        move = {**move, **lease, "duration_ms": 750}
    notify = client.start_notify.await_args.args[1]
    read_started, finish_read, start_listener = asyncio.Event(), asyncio.Event(), asyncio.Event()
    command_guard = runtime.async_command_operation_guard

    @asynccontextmanager
    async def defer_layout_listener():
        await start_listener.wait()
        async with command_guard():
            yield

    async def receiver(_uuid, frame, **_kwargs):
        if frame == b"GET STATE":
            read_started.set()
            await finish_read.wait()
            notify(None, bytearray(13))

    client.write_gatt_char.side_effect = receiver
    client.write_gatt_char.reset_mock()
    with patch.object(runtime, "async_command_operation_guard", defer_layout_listener):
        async with asyncio.timeout(3):
            async with command_guard():
                command = asyncio.create_task(
                    hass.services.async_call(const.DOMAIN, "timed_move", move, blocking=True)
                )
                while runtime.command_scheduler.active is None:
                    await asyncio.sleep(0)
                hass.config_entries.async_update_entry(entry, data={**entry.data, PRODUCT: 7})
            try:
                await read_started.wait()
                if early_release:
                    active = runtime.command_scheduler.active
                    assert active is not None
                    release = asyncio.create_task(
                        hass.services.async_call(
                            const.DOMAIN,
                            "stop_all",
                            {**device, **lease, "hold_cancelled": True},
                            blocking=True,
                        )
                    )
                    await active.context.cancel_event.wait()
                    finish_read.set()
                    await asyncio.gather(command, release)
                else:
                    with _lookup(advertisement(7)):
                        await _change_split(hass, entry, current=True, selected=False)
                    assert entry.data[SPLIT] is False
                    finish_read.set()
                    with pytest.raises(HomeAssistantError, match="second.head"):
                        await command
                assert _writes(client) == [b"GET STATE"]
                if early_release:
                    assert await _call(hass, client, const.DOMAIN, "stop_all", device) == [b"STOP"]
            finally:
                finish_read.set()
                start_listener.set()
        await hass.async_block_till_done()


@pytest.mark.parametrize(
    ("service", "control"), [("hold_control", {"control": "flat"}), ("goto_preset", {"preset": 4})]
)
async def test_saved_layout_changes_during_a_position_hold(
    hass,
    advertisement,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
    service,
    control,
):
    entry = entry_for(
        hass,
        **{
            CONF_ADDRESS: ADDRESS,
            const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_GEN2,
            PRODUCT: 7,
            SPLIT: False,
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    flat = _entity_id(hass, "button", "preset_flat")
    device_id = er.async_get(hass).async_get(flat).device_id
    client = mock_bleak_client
    client.write_gatt_char.reset_mock()
    holding, resume = asyncio.Event(), asyncio.Event()

    async def pause_hold(delay, _cancel):
        delay.close()
        holding.set()
        await resume.wait()

    async def move():
        await hass.services.async_call(
            const.DOMAIN,
            service,
            {"device_id": device_id, "duration": 0.5, **control},
            blocking=True,
        )

    with (
        patch("custom_components.adjustable_bed.beds.leggett.gen2.cancellable", pause_hold),
        _lookup(advertisement(10017)),
    ):
        async with asyncio.timeout(3):
            command = asyncio.create_task(move())
            try:
                await holding.wait()
                await _change_split(hass, entry, current=False, selected=False)
                assert entry.data[PRODUCT] == 10017
            finally:
                resume.set()
            (result,) = await asyncio.gather(command, return_exceptions=True)
        assert not any(frame.startswith(b"MEM ") for frame in _writes(client))
        assert isinstance(result, HomeAssistantError)
        await hass.async_block_till_done()


@pytest.mark.parametrize(
    ("domain", "service", "key", "fields", "product"),
    [
        ("cover", "open_cover", "pillow", {}, 10012),
        ("button", "press", "preset_flat", {}, 10017),
        ("button", "press", "program_memory_4", {}, 10017),
        ("switch", "turn_on", "remote_control_lock", {}, 10027),
        ("number", "set_value", "light_level", {"value": 65}, 10012),
        ("button", "press", "massage_foot_up", {}, 10012),
    ],
)
async def test_saved_layout_changes_while_the_command_waits_to_write(
    hass,
    advertisement,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
    domain,
    service,
    key,
    fields,
    product,
):
    entry = entry_for(
        hass,
        **{
            CONF_ADDRESS: ADDRESS,
            const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_GEN2,
            PRODUCT: 7,
            const.CONF_HAS_MASSAGE: True,
            SPLIT: False,
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    controller = runtime.controller
    assert controller is not None
    entity_id = _entity_id(hass, domain, key)
    client = mock_bleak_client
    client.write_gatt_char.reset_mock()
    pending = asyncio.Event()
    write_lane = controller._gatt_write_lane

    @asynccontextmanager
    async def observe_lane(skip_if_busy):
        pending.set()
        async with write_lane(skip_if_busy) as acquired:
            yield acquired

    with (
        patch.object(controller, "_gatt_write_lane", observe_lane),
        _lookup(advertisement(product)),
        virtual_time(FakeClock()),
    ):
        async with asyncio.timeout(3):
            async with controller.ble_lock:
                command = asyncio.create_task(
                    hass.services.async_call(
                        domain,
                        service,
                        {"entity_id": entity_id, **fields},
                        blocking=True,
                    )
                )
                await pending.wait()
                await _change_split(hass, entry, current=False, selected=False)
                assert entry.data[PRODUCT] == product
            (result,) = await asyncio.gather(command, return_exceptions=True)
        assert _writes(client) == []
        assert isinstance(result, HomeAssistantError)
        await hass.async_block_till_done()


async def test_active_second_head_releases_when_a_new_layout_is_saved(
    hass,
    advertisement,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
):
    entry = entry_for(
        hass,
        **{
            CONF_ADDRESS: ADDRESS,
            const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_GEN2,
            PRODUCT: 7,
            SPLIT: True,
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    client = mock_bleak_client
    client.write_gatt_char.reset_mock()
    second = er.async_get(hass).async_get(_entity_id(hass, "cover", "second_head"))
    started, finish = asyncio.Event(), asyncio.Event()

    async def receiver(_uuid, frame, **_kwargs):
        if frame == b"M :4:" and not started.is_set():
            started.set()
            await finish.wait()

    client.write_gatt_char.side_effect = receiver
    fields = {
        "device_id": second.device_id,
        "motor": "second_head",
        "direction": "up",
        "duration_ms": 750,
        "hold_owner": "dashboard",
        "hold_generation": 1,
    }
    with _lookup(advertisement(7)):
        async with asyncio.timeout(3):
            command = asyncio.create_task(
                hass.services.async_call(const.DOMAIN, "timed_move", fields, blocking=True)
            )
            await started.wait()
            try:
                await _change_split(hass, entry, current=True, selected=False)
            finally:
                finish.set()
            (result,) = await asyncio.gather(command, return_exceptions=True)
            assert isinstance(result, HomeAssistantError)
        await hass.async_block_till_done()
    assert _writes(client) == [b"M :4:", b"M ::4"]


async def test_gen2_child_checks_its_lock_and_saved_model_at_dispatch(
    hass,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
):
    left = {CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_GEN2, PRODUCT: 7}
    right = {**left, CONF_ADDRESS: "AA:BB:CC:DD:EE:11"}
    pair = build_pair_entry_data(left, right, name="Dual bed")
    entry = MockConfigEntry(domain=const.DOMAIN, title="Dual bed", data=pair, version=5)
    entry.add_to_hass(hass)
    with _lookup(None):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert isinstance(runtime, PairedBedCoordinator)
    first = runtime.child_for_side(const.SIDE_LEFT)
    other = runtime.child_for_side(const.SIDE_RIGHT)
    assert isinstance(first, AdjustableBedCoordinator)
    assert isinstance(other, AdjustableBedCoordinator)
    assert await first.async_ensure_connected()
    controller = first.controller
    assert isinstance(controller, LeggettGen2Controller)
    client = mock_bleak_client
    controller._handle_state_notification(None, bytearray(12) + bytearray([0x80]))
    # The other child's known unlock cannot admit motion on this receiver.
    other.handle_controller_state_updates(REMOTE_CONTROL_LOCK(False))
    pillow = _entity_id(hass, "cover", "pillow")
    target = {"device_id": er.async_get(hass).async_get(pillow).device_id}
    move = {**target, "motor": "pillow", "direction": "up", "duration_ms": 100}
    with pytest.raises(HomeAssistantError, match="Control lock"):
        await _call(hass, client, const.DOMAIN, "timed_move", move)
    client.write_gatt_char.assert_not_awaited()

    controller._handle_state_notification(None, bytearray(13))
    pending = asyncio.Event()
    write_lane = controller._gatt_write_lane

    @asynccontextmanager
    async def observe_lane(skip_if_busy):
        pending.set()
        async with write_lane(skip_if_busy) as acquired:
            yield acquired

    with (
        patch.object(controller, "_gatt_write_lane", observe_lane),
        patch.object(hass.config_entries, "async_reload", return_value=True),
        virtual_time(FakeClock()),
    ):
        async with asyncio.timeout(3):
            async with controller.ble_lock:
                command = asyncio.create_task(
                    hass.services.async_call(const.DOMAIN, "timed_move", move, blocking=True)
                )
                await pending.wait()
                children = [
                    {**child, PRODUCT: 10012}
                    if child[const.CONF_SIDE] == const.SIDE_LEFT
                    else child
                    for child in entry.data[const.CONF_PAIR_CHILDREN]
                ]
                hass.config_entries.async_update_entry(
                    entry, data={**entry.data, const.CONF_PAIR_CHILDREN: children}
                )
            (result,) = await asyncio.gather(command, return_exceptions=True)
        assert isinstance(result, HomeAssistantError)
        assert _writes(client) == []
        assert await _call(hass, client, const.DOMAIN, "stop_all", target) == [b"STOP"]
        await hass.async_block_till_done()


async def test_reconnected_lamp_requires_current_power_feedback(
    hass,
    advertisement,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
):
    entry = entry_for(
        hass,
        **{
            CONF_ADDRESS: ADDRESS,
            const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_GEN2,
            PRODUCT: 10012,
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert isinstance(runtime, AdjustableBedCoordinator)
    client = mock_bleak_client
    light = _entity_id(hass, "light", "under_bed_lights")
    on = bytearray([0, 0, 0, 0, 0, 0, 1, 255, 255, 255, 255])
    old_notify = client.start_notify.await_args.args[1]
    old_notify(None, on)
    assert await runtime.async_disconnect("idle_timeout", serialize_with_commands=True)
    with _lookup(advertisement(10013)):
        assert await runtime.async_ensure_connected()
    assert await runtime.async_disconnect("idle_timeout", serialize_with_commands=True)
    with _lookup(advertisement(10012)):
        assert await runtime.async_ensure_connected()
        old_notify(None, on)
        client.write_gatt_char.reset_mock()
        for action in ("turn_on", "turn_off"):
            with pytest.raises(HomeAssistantError, match="light's state is not known"):
                await hass.services.async_call("light", action, {"entity_id": light}, blocking=True)
        assert b"UBL TOGGLE" not in _writes(client)
        client.start_notify.await_args.args[1](None, on)
        assert await _call(hass, client, "light", "turn_on", {"entity_id": light}) == []
        assert await _call(hass, client, "light", "turn_off", {"entity_id": light}) == [
            b"UBL TOGGLE"
        ]


@pytest.mark.parametrize("reports_on_retry", [False, True])
async def test_a_silent_lock_refresh_gets_one_more_attempt(
    hass,
    advertisement,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
    reports_on_retry,
):
    entry = entry_for(
        hass,
        **{
            CONF_ADDRESS: ADDRESS,
            const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_GEN2,
            PRODUCT: 10027,
            SPLIT: False,
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    client = mock_bleak_client
    notify = client.start_notify.await_args.args[1]
    device_id = er.async_get(hass).async_get(_entity_id(hass, "cover", "back")).device_id
    move = {"device_id": device_id, "motor": "back", "direction": "up", "duration_ms": 100}
    call = hass.services.async_call
    requests = 0

    async def receiver(_uuid, frame, **_kwargs):
        nonlocal requests
        if frame == b"GET STATE":
            requests += 1
            if reports_on_retry and requests == 2:
                notify(None, bytearray(13))

    client.write_gatt_char.side_effect = receiver
    client.write_gatt_char.reset_mock()
    with _lookup(advertisement(7)), virtual_time(FakeClock()):
        await _change_split(hass, entry, current=False, selected=False)
        await hass.async_block_till_done()
        assert _writes(client) == [b"GET STATE"]
        if reports_on_retry:
            await call(const.DOMAIN, "timed_move", move, blocking=True)
            assert _writes(client) == [b"GET STATE", b"GET STATE", b"M :0:", b"M ::0"]
        else:
            for _ in range(3):
                with pytest.raises(HomeAssistantError, match="Wait for the bed"):
                    await call(const.DOMAIN, "timed_move", move, blocking=True)
            assert _writes(client) == [b"GET STATE", b"GET STATE"]
            notify(None, bytearray(13))
            assert await _call(hass, client, const.DOMAIN, "timed_move", move) == [
                b"M :0:",
                b"M ::0",
            ]


async def test_switching_lp_sense_scales_refreshes_the_live_setting(
    hass,
    advertisement,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
):
    entry = entry_for(
        hass,
        **{
            CONF_ADDRESS: ADDRESS,
            const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_GEN2,
            PRODUCT: 10,
            SPLIT: False,
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    client = mock_bleak_client
    notify = client.start_notify.await_args.args[1]
    report = bytearray(12) + bytearray([2])
    select = _entity_id(hass, "select", "controller_select_leggett_gen2_lp_sense")
    notify(None, report)
    assert hass.states.get(select).state == "low"

    async def receiver(_uuid, frame, **_kwargs):
        if frame == b"GET STATE":
            notify(None, report)

    client.write_gatt_char.side_effect = receiver
    client.write_gatt_char.reset_mock()
    with _lookup(advertisement(12)):
        await _change_split(hass, entry, current=False, selected=False)
        await hass.async_block_till_done()
    assert _writes(client) == [b"GET STATE"]
    assert hass.states.get(select).state == "medium"
    assert client.start_notify.await_args.args[1] is notify


@pytest.mark.parametrize(
    ("reconnected_product", "reported"), [(7, True), (10012, True), (5, False)]
)
async def test_reconnect_does_not_reuse_the_previous_links_unlock(
    hass,
    advertisement,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
    reconnected_product,
    reported,
):
    entry = entry_for(
        hass,
        **{
            CONF_ADDRESS: ADDRESS,
            const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_GEN2,
            PRODUCT: 7,
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert isinstance(runtime, AdjustableBedCoordinator)
    client = mock_bleak_client
    old_notify = client.start_notify.await_args.args[1]
    lock = _entity_id(hass, "switch", "remote_control_lock")
    if reported:
        old_notify(None, bytearray(13))
    assert hass.states.get(lock).state == ("off" if reported else "unknown")
    device = {"device_id": er.async_get(hass).async_get(lock).device_id}
    move = {**device, "motor": "back", "direction": "up", "duration_ms": 100}
    assert await runtime.async_disconnect("idle_timeout", serialize_with_commands=True)
    with _lookup(advertisement(reconnected_product)), virtual_time(FakeClock()):
        if not reported:
            assert await _call(hass, client, const.DOMAIN, "timed_move", move) == [
                b"M :0:",
                b"M ::0",
            ]
            assert _writes(client) == [b"GET STATE", b"M :0:", b"M ::0"]
            return
        with pytest.raises(HomeAssistantError, match="Wait for the bed"):
            await _call(hass, client, const.DOMAIN, "timed_move", move)
        assert _writes(client) == [b"GET STATE"]
        old_notify(None, bytearray(13))
        assert hass.states.get(lock).state == "unknown"
        back = _entity_id(hass, "cover", "back")
        assert await _call(hass, client, "cover", "stop_cover", {"entity_id": back}) == [b"M ::0"]
        assert await _call(hass, client, const.DOMAIN, "stop_all", device) == [b"STOP"]
        client.start_notify.await_args.args[1](None, bytearray(13))
        assert await _call(hass, client, const.DOMAIN, "timed_move", move) == [b"M :0:", b"M ::0"]


@pytest.mark.parametrize("with_initial_report", [False, True])
@pytest.mark.parametrize(
    ("product", "domain", "service", "key", "fields", "error"),
    [
        (
            10012,
            "light",
            "turn_on",
            "under_bed_lights",
            {"rgb_color": [10, 200, 100]},
            "RGB light colour",
        ),
        (10012, "light", "turn_on", "under_bed_lights", {"brightness": 57}, "light brightness"),
        (10013, "light", "turn_off", "under_bed_lights", {}, "controlling the light"),
        (10012, "number", "set_value", "light_level", {"value": 100}, "light brightness"),
        (10012, "cover", "open_cover", "pillow", {}, "moving pillow"),
        (10012, "button", "press", "massage_all_toggle", {}, "wave massage"),
        (10012, "button", "press", "massage_foot_up", {}, "adjusting massage intensity"),
        (10013, "button", "press", "preset_memory_4", {}, "memory preset 4"),
        (10013, "button", "press", "program_memory_4", {}, "saving memory preset 4"),
    ],
)
async def test_reconfigure_rechecks_queued_commands_against_the_new_model(
    hass,
    advertisement,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
    product,
    domain,
    service,
    key,
    fields,
    error,
    with_initial_report,
):
    entry = entry_for(
        hass,
        **{
            CONF_ADDRESS: ADDRESS,
            const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_GEN2,
            const.CONF_HAS_MASSAGE: True,
        },
    )
    with _lookup(advertisement(7) if with_initial_report else None):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    entity_id = _entity_id(hass, domain, key)
    runtime = entry_runtime(hass, entry.entry_id)
    assert isinstance(runtime, AdjustableBedCoordinator)
    client = mock_bleak_client
    client.write_gatt_char.reset_mock()

    layout_waiting = asyncio.Event()
    start_listener = asyncio.Event()
    command_guard = runtime.async_command_operation_guard

    @asynccontextmanager
    async def observe_layout():
        layout_waiting.set()
        await start_listener.wait()
        async with command_guard():
            yield

    async def submit_command():
        with pytest.raises(HomeAssistantError, match=error):
            await hass.services.async_call(
                domain,
                service,
                {"entity_id": entity_id, **fields},
                blocking=True,
            )

    with (
        _lookup(advertisement(product)),
        patch.object(runtime, "async_command_operation_guard", observe_layout),
    ):
        async with asyncio.timeout(5), asyncio.TaskGroup() as group:
            try:
                async with command_guard():
                    command = group.create_task(submit_command())
                    while runtime.command_scheduler.active is None:
                        await asyncio.sleep(0)
                    group.create_task(_change_split(hass, entry, current=False, selected=True))
                    await layout_waiting.wait()
                    assert entry.data[PRODUCT] == product
                await command
            finally:
                start_listener.set()
        await hass.async_block_till_done()

    client.write_gatt_char.assert_not_awaited()
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("saved_product", "selected", "current_product"),
    [(7, None, 7), (7, False, 7), (None, True, 7), (7, True, 8), (10011, True, None)],
)
async def test_unconfirmed_layouts_reject_timed_second_head_movement(
    hass,
    advertisement,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
    saved_product,
    selected,
    current_product,
):
    entry = entry_for(
        hass,
        **{
            CONF_ADDRESS: ADDRESS,
            const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_GEN2,
            PRODUCT: saved_product,
            SPLIT: selected,
        },
    )
    with _lookup(advertisement(current_product)):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert "second_head" not in _keys(hass, entry, "cover")
        back = _entity_id(hass, "cover", "back")
        device_id = er.async_get(hass).async_get(back).device_id
        with pytest.raises(HomeAssistantError, match="second_head"):
            await hass.services.async_call(
                const.DOMAIN,
                "timed_move",
                {
                    "device_id": device_id,
                    "motor": "second_head",
                    "direction": "up",
                    "duration_ms": 100,
                },
                blocking=True,
            )
        assert _writes(mock_bleak_client) == [b"GET STATE"]


@pytest.mark.parametrize(("motor", "axis"), [("back", b"0"), ("second_head", b"4")])
async def test_timed_move_reports_a_failed_motor_release(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, motor, axis,
):
    entry = entry_for(
        hass,
        **{
            CONF_ADDRESS: ADDRESS,
            CONF_NAME: "Bed",
            const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_GEN2,
            PRODUCT: 7,
            SPLIT: True,
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    cover = _entity_id(hass, "cover", motor)
    device = er.async_get(hass).async_get(cover).device_id
    release = b"M ::" + axis

    async def receiver(_uuid, data, **_kwargs):
        if data == release:
            raise BleakError("release failure")

    mock_bleak_client.write_gatt_char.side_effect = receiver
    with pytest.raises(HomeAssistantError, match="release failure"):
        await _call(
            hass, mock_bleak_client, const.DOMAIN, "timed_move",
            {"device_id": device, "motor": motor, "direction": "up", "duration_ms": 150},
        )
    assert _writes(mock_bleak_client) == [b"M :" + axis + b":", release]


async def test_cover_directions_holds_and_stop_follow_the_receiver_lock(
    hass,
    mock_coordinator_connected,
    mock_bleak_client,
    enable_custom_integrations,
):
    entry = entry_for(
        hass,
        **{
            CONF_ADDRESS: ADDRESS,
            CONF_NAME: "Bed",
            const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_GEN2,
            PRODUCT: 7,
            SPLIT: True,
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    client = mock_bleak_client
    notify = next(
        call.args[1]
        for call in client.start_notify.await_args_list
        if call.args[0] == const.LEGGETT_GEN2_READ_CHAR_UUID
    )
    second = _entity_id(hass, "cover", "second_head")
    back = _entity_id(hass, "cover", "back")
    lock = _entity_id(hass, "switch", "remote_control_lock")
    device = {"device_id": er.async_get(hass).async_get(second).device_id}
    started = asyncio.Event()
    unlock_reported = False

    def report(locked):
        notify(None, bytearray(12) + bytearray([0x80 if locked else 0]))

    async def receiver(_uuid, data, **_kwargs):
        if data == b"GET STATE" and unlock_reported:
            report(False)
        if data == b"M 4::":
            started.set()

    client.write_gatt_char.side_effect = receiver
    report(True)
    client.write_gatt_char.reset_mock()
    for control in (back, second):
        with pytest.raises(HomeAssistantError, match="Turn off Control lock"):
            await hass.services.async_call(
                "cover", "open_cover", {"entity_id": control}, blocking=True
            )
    assert _writes(client) == []
    assert await _call(hass, client, "cover", "stop_cover", {"entity_id": second}) == [b"M ::4"]
    assert await _call(hass, client, const.DOMAIN, "stop_all", device) == [b"STOP"]
    with virtual_time(FakeClock()):
        with pytest.raises(HomeAssistantError, match="did not report"):
            await _call(hass, client, "switch", "turn_off", {"entity_id": lock})
        assert _writes(client) == [b"LOCK OFF", b"GET STATE"]
        with pytest.raises(HomeAssistantError, match="Wait for the bed"):
            await hass.services.async_call(
                "cover", "close_cover", {"entity_id": second}, blocking=True
            )
        assert _writes(client) == [b"LOCK OFF", b"GET STATE"]
        unlock_reported = True
        assert await _call(hass, client, "switch", "turn_off", {"entity_id": lock}) == [b"LOCK OFF"]
        for control, axis in ((second, b"4"), (back, b"0")):
            for action, frame in (
                ("open_cover", b"M :" + axis + b":"),
                ("close_cover", b"M " + axis + b"::"),
            ):
                assert await _call(hass, client, "cover", action, {"entity_id": control}) == [
                    *([frame] * 25),
                    b"M ::" + axis,
                ]

    for generation in (1, 2):
        lease = {"hold_owner": "dashboard", "hold_generation": generation}
        started.clear()
        client.write_gatt_char.reset_mock()
        async with asyncio.timeout(2):
            hold = hass.async_create_task(
                hass.services.async_call(
                    const.DOMAIN,
                    "timed_move",
                    {
                        **device,
                        **lease,
                        "motor": "second_head",
                        "direction": "down",
                        "duration_ms": 1200,
                    },
                    blocking=True,
                )
            )
            await started.wait()
            if generation == 1:
                await hass.services.async_call(
                    const.DOMAIN,
                    "stop_all",
                    {**device, **lease, "hold_cancelled": True},
                    blocking=True,
                )
                await hold
                assert _writes(client) == [b"M 4::", b"M ::4"]
            else:
                # A receiver lock arriving during movement still permits cleanup and global Stop.
                report(True)
                await hass.services.async_call(const.DOMAIN, "stop_all", device, blocking=True)
                await hold
    assert _writes(client) == [b"M 4::", b"M ::4", b"STOP"]
    report(False)
    await hass.async_block_till_done()
    assert _writes(client) == [b"M 4::", b"M ::4", b"STOP"]


async def test_a_pair_keeps_each_receivers_settings_for_unpair(
    hass,
    advertisement,
    mock_coordinator_connected,
    enable_custom_integrations,
):
    left = {
        CONF_ADDRESS: ADDRESS,
        const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_GEN2,
        PRODUCT: 7,
        SPLIT: True,
    }
    right = {**left, CONF_ADDRESS: "AA:BB:CC:DD:EE:11", PRODUCT: 10012, SPLIT: False}
    pair = build_pair_entry_data(left, right, name="Dual bed")
    for side, origin in ((const.SIDE_LEFT, left), (const.SIDE_RIGHT, right)):
        saved = effective_child_data(pair, side)
        restored, _options = standalone_config_after_split(pair, {}, side)
        assert {k: saved[k] for k in origin} == {k: restored[k] for k in origin} == origin

    entry = MockConfigEntry(domain=const.DOMAIN, title="Dual bed", data=pair, version=5)
    entry.add_to_hass(hass)
    with _lookup(None):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        rows = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        assert any(row.domain == "cover" and "back" in row.unique_id for row in rows)
        assert all("second_head" not in row.unique_id for row in rows)
        assert {
            row.unique_id
            for row in rows
            if row.domain == "cover" and row.unique_id.startswith(right[CONF_ADDRESS])
        } == {
            f"{right[CONF_ADDRESS]}_back",
            f"{right[CONF_ADDRESS]}_legs",
        }
        runtime = entry_runtime(hass, entry.entry_id)
        assert (
            runtime.child_for_side(
                const.SIDE_RIGHT
            ).capability_controller.supports_light_color_control
            is False
        )
        setup = side_setup(entry.data, const.SIDE_RIGHT)
        async with async_staged_runtime(hass, entry, setup) as preview:
            assert preview is not None and preview.capability_controller is not None
            assert {spec.key for spec in preview.capability_controller.motor_control_specs} == {
                "back",
                "legs",
            }
            assert preview.capability_controller.supports_light_color_control is False
        before = dict(entry.data)
        result = await reconfigure(hass, entry)
        assert result["step_id"] == "leggett_family"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"choice": "lp_control_gen2"}
        )
        assert result.get("step_id") != "profile_questions"
        assert entry.data == before


@pytest.mark.parametrize("right_product", [10012, 7])
async def test_combine_and_unpair_match_the_primary_gen2_layout(
    hass,
    mock_coordinator_connected,
    enable_custom_integrations,
    right_product,
):
    originals = []
    for address, split, product in (
        (ADDRESS, True, 10012),
        ("AA:BB:CC:DD:EE:11", False, right_product),
    ):
        entry = MockConfigEntry(
            domain=const.DOMAIN,
            title=address,
            unique_id=address,
            version=5,
            data={
                CONF_ADDRESS: address,
                const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_GEN2,
                const.CONF_MOTOR_COUNT: 2,
                PRODUCT: product,
                SPLIT: split,
            },
        )
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        # The existing pair transfer intentionally refuses to strand a live Gen2 link.
        child = entry_runtime(hass, entry.entry_id)
        assert isinstance(child, AdjustableBedCoordinator)
        assert await child.async_disconnect("idle_timeout", serialize_with_commands=True)
        originals.append(entry)
    second = _entity_id(hass, "cover", "second_head")
    registry = er.async_get(hass)
    registry.async_update_entity(second, name="Guest head")
    manager = hass.config_entries.flow
    result = await manager.async_init(const.DOMAIN, context={"source": SOURCE_USER})
    result = await manager.async_configure(result["flow_id"], {CONF_ADDRESS: "pair_beds"})
    result = await manager.async_configure(
        result["flow_id"],
        {
            CONF_PAIR_SELECTION: encode_pair_selection(*(entry.entry_id for entry in originals)),
        },
    )
    if right_product != 10012:
        assert result["errors"] == {"base": "mismatched_motor_layouts"}
        assert all(entry.state is ConfigEntryState.LOADED for entry in originals)
        return
    assert result["type"] is FlowResultType.CREATE_ENTRY, result.get("errors")
    await hass.async_block_till_done()
    pair = result["result"]
    assert pair.state is ConfigEntryState.LOADED
    runtime = entry_runtime(hass, pair.entry_id)
    for child in runtime.children.values():
        controller = child.capability_controller
        assert {spec.key for spec in controller.motor_control_specs} == {"back", "legs"}
        assert controller.supports_light_color_control is False
    state = hass.states.get(second)
    assert state is None or state.state == "unavailable"

    manager = hass.config_entries.options
    result = await manager.async_init(pair.entry_id)
    result = await manager.async_configure(result["flow_id"], {"next_step_id": "unpair"})
    result = await manager.async_configure(result["flow_id"], {"confirm": True})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert hass.config_entries.async_get_entry(pair.entry_id) is None
    for origin, split in zip(originals, (True, False), strict=True):
        restored = hass.config_entries.async_get_entry(origin.entry_id)
        assert (
            restored is not None
            and restored.data[PRODUCT] == 10012
            and restored.data[SPLIT] is split
        )
        controller = entry_runtime(hass, restored.entry_id).capability_controller
        assert {spec.key for spec in controller.motor_control_specs} == (
            {"back", "legs", "second_head"} if split else {"back", "legs"}
        )
    assert registry.async_get(second).name == "Guest head"
