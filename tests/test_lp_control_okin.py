"""LP Control on an LP BED receiver: its own Okin profile."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak import BleakClient
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.codec.okin_nframe import frame
from scripts.wire_snapshot import FakeClock, virtual_time
from tests.test_leggett_app_entities import app_ble  # noqa: F401 - fixture
from tests.test_leggett_family_flow import setup_flow

ADDRESS = "AA:BB:CC:DD:EE:FF"


def _entry(hass: HomeAssistant, *, profile: str = "lp_control") -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="LP Control bed",
        data={
            CONF_ADDRESS: ADDRESS,
            CONF_NAME: "LP Control bed",
            const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_OKIN,
            const.CONF_LEGGETT_APP_PROFILE: profile,
            const.CONF_MOTOR_COUNT: 4,
            const.CONF_MOTOR_PULSE_COUNT: 1,
            const.CONF_HAS_MASSAGE: True,
            const.CONF_DISABLE_ANGLE_SENSING: True,
            const.CONF_PREFERRED_ADAPTER: "auto",
        },
        unique_id=ADDRESS,
    )
    entry.add_to_hass(hass)
    return entry


def _keys(hass: HomeAssistant, entry: MockConfigEntry, domain: str) -> set[str]:
    return {
        entity.unique_id.removeprefix(f"{ADDRESS}_")
        for entity in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if entity.domain == domain
    }


def _writes(client) -> list[bytes]:
    return [call.args[1] for call in client.write_gatt_char.await_args_list]


async def test_the_lp_bed_answer_uses_lp_controls_own_profile(hass):
    flow = setup_flow(hass, const.BED_TYPE_LEGGETT_OKIN)
    with patch.object(flow, "async_step_manual_pairing", new=AsyncMock()):
        await flow.async_step_leggett_family({"choice": "lp_control_okin"})
    assert flow._manual_data[const.CONF_LEGGETT_APP_PROFILE] == "lp_control"
    assert flow._manual_data[const.CONF_MOTOR_COUNT] == 4


async def test_lp_control_reaches_its_positions_saves_and_timers(
    hass, mock_coordinator_connected, app_ble, enable_custom_integrations  # noqa: F811
):
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert _keys(hass, entry, "cover") == {"head", "feet", "pillow", "lumbar"}
    buttons = _keys(hass, entry, "button")
    assert {"preset_zero_g", "preset_anti_snore"} <= buttons
    assert {f"program_memory_{slot}" for slot in range(1, 5)} <= buttons
    assert not {key for key in buttons if key.startswith("control_mode_")}
    coordinator = hass.data[const.DOMAIN][entry.entry_id]

    async def run(fn) -> list[bytes]:
        app_ble.write_gatt_char.reset_mock()
        with patch("asyncio.sleep", new=AsyncMock()):
            await coordinator.async_execute_controller_command(fn)
        return [write for write in _writes(app_ble) if write != frame(0)]

    # The LP Control Zero Gravity tile recalls memory 1 with a single write.
    assert await run(lambda c: c.preset_zero_g()) == [frame(0x1000)]
    # A timer to Flat after 90 minutes: FF, the Flat position 10, then the minutes.
    assert set(await run(lambda c: c.set_sleep_timer(90, 0))) == {bytes.fromhex("0402ff10005a")}
    assert set(await run(lambda c: c.set_sleep_timer(90, 1))) == {bytes.fromhex("0402ff00005a")}
    assert set(await run(lambda c: c.set_sleep_timer(1439, 2))) == {bytes.fromhex("0402ff01059f")}
    assert set(await run(lambda c: c.set_alarm_timer(90))) == {bytes.fromhex("0402fd20005a")}
    assert set(await run(lambda c: c.cancel_alarm_timer())) == {bytes.fromhex("0402fd200000")}


async def test_revision_zero_release_does_not_cross_to_a_replacement_link(
    hass, mock_coordinator_connected, app_ble, enable_custom_integrations,  # noqa: F811
):
    service, = app_ble.services
    service.characteristics[:] = [
        char for char in service.characteristics if char.uuid != const.LEGGETT_OKIN_REVISION_SELECTOR_CHAR_UUID
    ]
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = hass.data[const.DOMAIN][entry.entry_id]
    replacement = MagicMock(spec=BleakClient)
    replacement.is_connected = True
    replacement.write_gatt_char = AsyncMock()
    zero = bytes.fromhex("e5fe160000000006")
    up = bytes.fromhex("e5fe160000000105")

    async def replace_link(_uuid, payload, **_kwargs):
        if payload == zero:
            coordinator._client = replacement

    app_ble.write_gatt_char.reset_mock()
    app_ble.write_gatt_char.side_effect = replace_link
    cover_id = er.async_get(hass).async_get_entity_id("cover", const.DOMAIN, f"{ADDRESS}_head")
    try:
        with pytest.raises((ConnectionError, HomeAssistantError)):
            await hass.services.async_call("cover", "open_cover", {"entity_id": cover_id}, blocking=True)
    finally:
        coordinator._client = app_ble
    assert _writes(app_ble) == [up, zero]
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("hold", ["preset_flat", "hold_control"])
async def test_held_position_does_not_release_on_a_replacement_link(
    hass, mock_coordinator_connected, app_ble, enable_custom_integrations, monkeypatch, hold,  # noqa: F811
):
    profile = "prodigy4" if hold == "preset_flat" else "lp_control"
    entry = _entry(hass, profile=profile)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = hass.data[const.DOMAIN][entry.entry_id]
    replacement = MagicMock(spec=BleakClient)
    replacement.is_connected = True
    replacement.write_gatt_char = AsyncMock()
    flat = bytes.fromhex("040208000000")

    async def replace_after_press(_uuid, payload, **_kwargs):
        if payload == flat:
            coordinator._client = replacement

    app_ble.write_gatt_char.reset_mock()
    app_ble.write_gatt_char.side_effect = replace_after_press
    registry = er.async_get(hass)
    flat_button = registry.async_get_entity_id("button", const.DOMAIN, f"{ADDRESS}_preset_flat")
    if hold == "preset_flat":
        monkeypatch.setattr("custom_components.adjustable_bed.beds.leggett.okin.LEGGETT_POSITION_HOLD_MS", 100)
        call = hass.services.async_call("button", "press", {"entity_id": flat_button}, blocking=True)
    else:
        device = registry.async_get(flat_button).device_id
        call = hass.services.async_call(
            const.DOMAIN, "hold_control",
            {"device_id": device, "control": "flat", "duration": 0.1}, blocking=True,
        )
    try:
        with pytest.raises((ConnectionError, HomeAssistantError)):
            await call
    finally:
        coordinator._client = app_ble
    assert _writes(app_ble) == [flat]
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    ("revision", "store", "slot"),
    [(0, "e5fe160001000005", "e5fe1600004000c6"), (1, "040200010000", "040200004000")],
)
async def test_memory_button_requires_confirmation(
    hass, mock_coordinator_connected, app_ble, enable_custom_integrations, revision, store, slot,  # noqa: F811
):
    if revision == 0:
        service, = app_ble.services
        service.characteristics[:] = [
            char for char in service.characteristics if char.uuid != const.LEGGETT_OKIN_REVISION_SELECTOR_CHAR_UUID
        ]
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    button = er.async_get(hass).async_get_entity_id("button", const.DOMAIN, f"{ADDRESS}_program_memory_3")
    assert hass.states.get(button).attributes["requires_confirmation"] is True
    app_ble.write_gatt_char.reset_mock()
    with virtual_time(FakeClock()):
        with pytest.raises(HomeAssistantError):
            await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
        assert not _writes(app_ble)
        await hass.services.async_call(
            const.DOMAIN, "press_confirmed", {"entity_id": button, "confirmed": True}, blocking=True,
        )
    assert _writes(app_ble) == [bytes.fromhex(store)] * 30 + [bytes.fromhex(slot)]


@pytest.mark.parametrize(("revision", "head", "foot"), [
    (0, "e5fe1600080000fe", "e5fe1600100000f6"),
    (1, "040200080000", "040200100000"),
])
async def test_consecutive_massage_zone_presses_each_send_the_apps_single_write(
    hass, mock_coordinator_connected, app_ble, enable_custom_integrations, revision, head, foot,  # noqa: F811
):
    if revision == 0:
        service, = app_ble.services
        service.characteristics[:] = [
            char for char in service.characteristics if char.uuid != const.LEGGETT_OKIN_REVISION_SELECTOR_CHAR_UUID
        ]
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    app_ble.write_gatt_char.reset_mock()
    registry = er.async_get(hass)
    for zone in ("head", "foot"):
        button = registry.async_get_entity_id("button", const.DOMAIN, f"{ADDRESS}_massage_{zone}_toggle")
        for _ in range(2):
            await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    assert _writes(app_ble) == [bytes.fromhex(head)] * 2 + [bytes.fromhex(foot)] * 2


async def test_stop_during_memory_save_settle_never_sends_the_abandoned_slot(
    hass, mock_coordinator_connected, app_ble, enable_custom_integrations,  # noqa: F811
):
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    save = registry.async_get_entity_id("button", const.DOMAIN, f"{ADDRESS}_program_memory_3")
    recall = registry.async_get_entity_id("button", const.DOMAIN, f"{ADDRESS}_preset_memory_1")
    device_id = registry.async_get(save).device_id
    store = bytes.fromhex("040200010000")
    burst_finished = asyncio.Event()

    async def written(_uuid, payload, **_kwargs):
        if payload == store and app_ble.write_gatt_char.await_count == 30:
            burst_finished.set()

    app_ble.write_gatt_char.reset_mock()
    app_ble.write_gatt_char.side_effect = written
    with virtual_time(FakeClock()):
        pending_save = asyncio.create_task(hass.services.async_call(
            const.DOMAIN, "press_confirmed", {"entity_id": save, "confirmed": True}, blocking=True,
        ))
        await asyncio.wait_for(burst_finished.wait(), timeout=10)
        await hass.services.async_call(const.DOMAIN, "stop_all", {"device_id": device_id}, blocking=True)
        await pending_save
        assert _writes(app_ble) == [store] * 30 + [bytes.fromhex("040200040000")] + [frame(0)] * 4
        await hass.services.async_call("button", "press", {"entity_id": recall}, blocking=True)
        assert _writes(app_ble)[35:] == [bytes.fromhex("040200001000")]
