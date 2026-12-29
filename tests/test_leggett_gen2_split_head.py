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
from custom_components.adjustable_bed.codec.leggett_gen2 import LeggettGen2Commands
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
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
from scripts.wire_snapshot import FakeClock, virtual_time
from tests.test_config_flow import BluezReadStatus, LocalBondInventory, _patch_inventory
from tests.test_leggett_family_flow import entry_for, reconfigure
from tests.test_lp_control_gen2 import ADDRESS, _call, _entity_id, _keys, _writes

SPLIT = const.CONF_LEGGETT_GEN2_SPLIT_HEAD
PRODUCT = const.CONF_LEGGETT_GEN2_PRODUCT_ID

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


async def _change_split(hass, entry, *, current, selected):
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
    result = await manager.async_configure(result["flow_id"], {"action": "apply"})
    assert result["reason"] == "migration_applied"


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
    client.write_gatt_char.assert_not_awaited()
    client.disconnect.assert_not_awaited()
    mock_establish_connection.assert_not_awaited()
    assert await hass.config_entries.async_unload(entry.entry_id)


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
