"""Member's Mark Base Remote (com.sfd.mm 1.0.9), MMKDT remote style (#1829).

Every frame is a ``BedMmkdtView`` literal from the app's
``buildMmkdtBluetoothPackage``; the status replies are synthetic inputs to the
app's own parser branches, not captured traffic.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.keeson.controller import (
    STATE_ADJUSTABLE_LITE_MASSAGE_TIMER,
    STATE_ADJUSTABLE_LITE_MASSAGE_TIMER_RAW,
    KeesonController,
)
from custom_components.adjustable_bed.const import (
    BED_TYPE_KEESON,
    CONF_BED_TYPE,
    CONF_HAS_MASSAGE,
    CONF_MOTOR_COUNT,
    CONF_PREFERRED_ADAPTER,
    CONF_PROTOCOL_VARIANT,
    DOMAIN,
    KEESON_KSBT_CHAR_UUID,
    KEESON_VARIANT_KSBT,
    KEESON_VARIANT_MMKDT,
    NORDIC_UART_READ_CHAR_UUID,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import get_bed_type_options
from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_ON
from tests.test_keeson_family_flow import options, setup_flow

NAME = "KSBT03C000015046"
ADDRESS = "AA:BB:CC:DD:EE:71"

# (platform, entity key, service, app view id, frame, writes)
CONTROLS = [
    ("cover", "head", "open_cover", "v_head_up", "040200000001", 3),
    ("cover", "head", "close_cover", "v_head_down", "040200000002", 3),
    ("cover", "feet", "open_cover", "v_back_up", "040200000004", 3),
    ("cover", "feet", "close_cover", "v_back_down", "040200000008", 3),
    ("cover", "tilt", "open_cover", "iv_head_reach", "040200000010", 3),
    ("cover", "tilt", "close_cover", "iv_head_indent", "040200000020", 3),
    ("button", "preset_flat", "press", "v_flat", "040208000000", 1),
    ("button", "preset_zero_g", "press", "v_zg", "040200001000", 1),
    ("button", "preset_memory_1", "press", "iv_m", "040200002000", 1),
    ("button", "preset_memory_2", "press", "iv_tv", "040200004000", 1),
    ("button", "preset_anti_snore", "press", "iv_snore", "040200008000", 1),
    ("button", "massage_all_toggle", "press", "iv_massage_all", "040200000100", 1),
    ("button", "massage_mode_step", "press", "iv_time_massgae", "040200000200", 1),
    ("button", "massage_foot_toggle", "press", "iv_foot_massage", "040200000400", 1),
    ("button", "massage_head_toggle", "press", "iv_head_massgae", "040200000800", 1),
]


def _entry_data(address: str) -> dict:
    """The data setup saves for the MMKDT answer."""
    return {
        CONF_ADDRESS: address,
        CONF_NAME: NAME,
        CONF_BED_TYPE: BED_TYPE_KEESON,
        CONF_PROTOCOL_VARIANT: KEESON_VARIANT_MMKDT,
        CONF_MOTOR_COUNT: 3,
        CONF_HAS_MASSAGE: True,
        CONF_PREFERRED_ADAPTER: "auto",
    }


@pytest.fixture
async def coordinator(hass: HomeAssistant, mock_coordinator_connected) -> AdjustableBedCoordinator:
    entry = MockConfigEntry(domain=DOMAIN, title=NAME, data=_entry_data(ADDRESS), unique_id=ADDRESS)
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    await coordinator.async_connect()
    return coordinator


async def _mmkdt(coordinator: AdjustableBedCoordinator) -> KeesonController:
    controller = await create_controller(
        coordinator=coordinator,
        bed_type=BED_TYPE_KEESON,
        protocol_variant=KEESON_VARIANT_MMKDT,
        client=coordinator.client,
        device_name=NAME,
    )
    assert isinstance(controller, KeesonController)
    return controller


@pytest.mark.parametrize("from_row", [False, True], ids=["members_mark_answer", "app_row"])
async def test_setup_fixes_the_remote_layout(hass: HomeAssistant, from_row: bool) -> None:
    """The Member's Mark answer and the app's own row save three motors and massage."""
    rows = {option["value"]: option["label"] for option in get_bed_type_options()}
    assert rows["keeson:mmkdt"] == "Member's Mark app, MMKDT remote (KSBT03C)"
    flow = setup_flow(hass, BED_TYPE_KEESON, KEESON_VARIANT_MMKDT if from_row else "auto")
    with patch.object(flow, "_finish_with_verify", new=AsyncMock()) as finish:
        if from_row:
            await flow.async_step_keeson_family()
        else:
            result = await flow.async_step_keeson_family({"choice": "purple_base_json"})
            assert "keeson:mmkdt" in options(result)
            await flow.async_step_keeson_app({"choice": "keeson:mmkdt"})
    saved = finish.call_args.args[0]
    assert saved[CONF_PROTOCOL_VARIANT] == KEESON_VARIANT_MMKDT
    assert saved[CONF_MOTOR_COUNT] == 3
    assert saved[CONF_HAS_MASSAGE] is True


async def test_every_remote_control_sends_its_app_frame(
    hass: HomeAssistant,
    mock_coordinator_connected,
    mock_bleak_client: MagicMock,
    mock_async_ble_device_from_address: MagicMock,
    enable_custom_integrations,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Back, legs and head tilt, no lumbar; every app control reaches its frame."""
    mock_async_ble_device_from_address.return_value.name = NAME
    address = "AA:BB:CC:DD:EE:72"
    entry = MockConfigEntry(domain=DOMAIN, title=NAME, data=_entry_data(address), unique_id=address)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)

    def entity_id(platform: str, key: str) -> str | None:
        return registry.async_get_entity_id(platform, DOMAIN, f"{address}_{key}")

    assert entity_id("cover", "lumbar") is None
    names = []
    for key in ("head", "feet", "tilt"):
        cover = registry.async_get(entity_id("cover", key) or "")
        assert cover is not None, key
        names.append(cover.translation_key)
    assert names == ["keeson_back", "keeson_legs", "keeson_head"]
    for key in (
        "preset_lounge",
        "preset_tv",
        "preset_memory_3",
        "program_memory_1",
        "massage_all_up",
        "massage_head_up",
        "massage_head_down",
        "massage_foot_up",
        "massage_foot_down",
        "massage_all_off",
        "toggle_light",
    ):
        assert entity_id("button", key) is None, key
    assert entity_id("light", "under_bed_lights") is None
    assert entity_id("sensor", STATE_ADJUSTABLE_LITE_MASSAGE_TIMER) is not None

    sleep = AsyncMock()
    monkeypatch.setattr("custom_components.adjustable_bed.beds.base.asyncio.sleep", sleep)
    for platform, key, service, view, frame, writes in CONTROLS:
        mock_bleak_client.write_gatt_char.reset_mock()
        sleep.reset_mock()
        target = entity_id(platform, key)
        assert target is not None, key
        await hass.services.async_call(platform, service, {"entity_id": target}, blocking=True)
        sent = [
            (args.args[0], bytes(args.args[1]))
            for args in mock_bleak_client.write_gatt_char.await_args_list
        ]
        assert sent == [(KEESON_KSBT_CHAR_UUID, bytes.fromhex(frame))] * writes, view
        # Holds refresh every 400 ms; release only ends the refresh.
        assert sleep.await_args_list == [call(0.4)] * (writes - 1), view

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.parametrize(
    ("properties", "response"),
    [(["write", "write-without-response"], False), (["write"], True)],
)
async def test_write_type_mirrors_android_default(
    coordinator, mock_bleak_client: MagicMock, properties, response
) -> None:
    """FastBle never sets a write type, so Android's characteristic default applies."""
    mock_bleak_client.services = [
        SimpleNamespace(
            uuid="6e400001-b5a3-f393-e0a9-e50e24dcca9e",
            characteristics=[SimpleNamespace(uuid=KEESON_KSBT_CHAR_UUID, properties=properties)],
        )
    ]
    controller = await _mmkdt(coordinator)
    mock_bleak_client.write_gatt_char.reset_mock()
    await controller.preset_flat()
    mock_bleak_client.write_gatt_char.assert_awaited_once_with(
        KEESON_KSBT_CHAR_UUID, bytes.fromhex("040208000000"), response=response
    )


async def test_capabilities_follow_the_remote(coordinator) -> None:
    controller = await _mmkdt(coordinator)
    assert controller.profile.key == KEESON_VARIANT_MMKDT
    assert [spec.key for spec in controller.motor_control_specs] == ["head", "feet", "tilt"]
    assert controller.memory_slot_count == 2
    assert not controller.supports_memory_programming
    assert not controller.supports_preset_lounge
    assert not controller.supports_preset_tv
    assert controller.supports_preset_anti_snore
    assert not controller.supports_lights
    assert not controller.supports_light_toggle_control
    assert not controller.supports_light_state_feedback
    assert not controller.supports_stop_all
    assert controller.massage_mode_step_is_timer
    assert controller.protocol_diagnostics == {"variant": KEESON_VARIANT_MMKDT}


async def test_status_poll_reads_only_the_apps_16_byte_reply(
    coordinator, mock_bleak_client: MagicMock
) -> None:
    """A 400 ms ``00 B0`` poll; bytes 3-4 light the 10/20/30 timer, no bulb."""
    controller = await _mmkdt(coordinator)
    assert controller.diagnostic_poll_interval == 0.4
    mock_bleak_client.write_gatt_char.reset_mock()
    await controller.async_refresh_diagnostics()
    mock_bleak_client.write_gatt_char.assert_awaited_once_with(
        KEESON_KSBT_CHAR_UUID, bytes.fromhex("00b0"), response=True
    )
    await controller.start_notify(None)
    assert mock_bleak_client.start_notify.await_args.args[0] == NORDIC_UART_READ_CHAR_UUID

    state = coordinator.controller_state
    for raw, indicator in ((0, 0), (1, 10), (600, 10), (601, 20), (1200, 20), (1201, 30)):
        reply = bytearray(16)
        reply[3:5] = raw.to_bytes(2, "big")
        reply[12] = 1
        controller._on_notification(MagicMock(), reply)
        assert state[STATE_ADJUSTABLE_LITE_MASSAGE_TIMER] == indicator
        assert state[STATE_ADJUSTABLE_LITE_MASSAGE_TIMER_RAW] == raw
    assert UNDER_BED_LIGHTS_ON not in state

    for length in (13, 15, 17):
        reply = bytearray(length)
        reply[3:5] = (900).to_bytes(2, "big")
        controller._on_notification(MagicMock(), reply)
        assert state[STATE_ADJUSTABLE_LITE_MASSAGE_TIMER] == 30, length

    controller.invalidate_diagnostics()
    assert state[STATE_ADJUSTABLE_LITE_MASSAGE_TIMER] is None
    assert UNDER_BED_LIGHTS_ON not in state


async def test_auto_keeps_the_ksbt03c_lumbar_layout(coordinator) -> None:
    """Other apps' KSBT03C boxes drive lumbar, so only the explicit answer gets tilt."""
    auto = await create_controller(
        coordinator=coordinator,
        bed_type=BED_TYPE_KEESON,
        protocol_variant="auto",
        client=coordinator.client,
        device_name=NAME,
    )
    assert isinstance(auto, KeesonController)
    assert auto._variant == KEESON_VARIANT_KSBT
    assert [spec.key for spec in auto.motor_control_specs] == ["head", "feet", "lumbar"]
