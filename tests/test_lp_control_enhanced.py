"""LP Control's enhanced Richmat receiver: what its model number enables, and the frames."""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.leggett.lp_control import LpControlRichmatController
from custom_components.adjustable_bed.codec.richmat import command
from custom_components.adjustable_bed.profiles import lp_control
from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_ON

ADDRESS = "AA:BB:CC:DD:EE:FF"
# Head, foot and sonic head massage, an RGB light, sleep metrics and Frame7.
MODEL = "MYBED-038C1"
CAPABILITIES = 0x038C1


def test_the_model_number_is_the_capability_mask():
    assert lp_control.capabilities(MODEL) == CAPABILITIES
    assert lp_control.capabilities("MYBED-XX000") == 0
    assert lp_control.capabilities(None) == 0
    assert lp_control.capabilities("garbage") == 0


def test_frames_match_the_app():
    # The report's frozen vector: head massage high.
    assert lp_control.massage_level("head", 3) == bytes.fromhex("6E200902010101039F")
    assert lp_control.massage_switch(True) == bytes.fromhex("6E20090206010001A1")
    assert lp_control.massage_mode("wave_fast") == bytes.fromhex("6E20090202010006A2")
    assert lp_control.set_time(datetime(2026, 12, 6, 22, 30, 5)) == bytes.fromhex(
        "6e200d0803013" "80c06161e052a"
    )
    # Monday, Friday and Sunday, on: bits 7, 3 and 1, plus bit 0.
    assert lp_control.alarm(1, 7, 30, "flat", (0, 4, 6), enabled=True) == bytes.fromhex(
        "6e200d0501010100071e318b84"
    )


@pytest.fixture
def enhanced_ble(mock_bleak_client):
    """A receiver with the FEE9 service and a Device Information model number."""

    def char(uuid: str, handle: int) -> SimpleNamespace:
        return SimpleNamespace(
            uuid=uuid, properties=["read", "write", "notify"], descriptors=[], handle=handle,
            description="",
        )

    services = []
    for service_uuid, uuids in (
        ("0000fee9-0000-1000-8000-00805f9b34fb", (const.LEGGETT_RICHMAT_CHAR_UUID,)),
        (lp_control.DEVICE_INFO_SERVICE, (lp_control.MODEL_NUMBER,)),
    ):
        chars = {uuid: char(uuid, handle) for handle, uuid in enumerate(uuids, start=1)}
        services.append(
            SimpleNamespace(
                uuid=service_uuid, characteristics=list(chars.values()),
                get_characteristic=chars.get,
            )
        )
    mock_bleak_client.services = MagicMock()
    mock_bleak_client.services.__iter__ = lambda self: iter(services)
    mock_bleak_client.services.__bool__ = lambda self: True
    mock_bleak_client.read_gatt_char = AsyncMock(return_value=bytearray(MODEL.encode()))
    return mock_bleak_client


def _entry(hass: HomeAssistant, **data) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="LP Control bed",
        data={
            CONF_ADDRESS: ADDRESS,
            CONF_NAME: "LP Control bed",
            const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_WILINKE,
            const.CONF_PROTOCOL_VARIANT: lp_control.VARIANT,
            const.CONF_PRODUCT_TYPE: "head_feet",
            const.CONF_MOTOR_COUNT: 2,
            const.CONF_HAS_MASSAGE: False,
            const.CONF_HAS_LIGHT: False,
            const.CONF_MOTOR_PULSE_COUNT: 1,
            const.CONF_DISABLE_ANGLE_SENSING: True,
            const.CONF_PREFERRED_ADAPTER: "auto",
            "capabilities": {
                const.BED_TYPE_LEGGETT_WILINKE: {"enhanced": True, "capabilities": CAPABILITIES}
            },
            **data,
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


async def _setup(hass, entry) -> LpControlRichmatController:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    controller = hass.data[const.DOMAIN][entry.entry_id].controller
    assert isinstance(controller, LpControlRichmatController)
    return controller


async def test_the_capabilities_decide_the_entities(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations
):
    entry = _entry(hass)
    await _setup(hass, entry)
    assert _keys(hass, entry, "switch") == {
        f"controller_switch_lp_control_{key}"
        for key in (
            "massage", "speaker_pairing", "motion_light", "bed_detection", "press_and_hold",
            "special_memory",
        )
    }
    assert _keys(hass, entry, "select") == {
        f"controller_select_lp_control_{key}"
        for key in ("massage_mode", "sonic_level", "sonic_frequency")
    }
    assert _keys(hass, entry, "number") == {
        "massage_head_intensity", "massage_foot_intensity", "light_level"
    }
    buttons = _keys(hass, entry, "button")
    assert {"lp_control_sleep_1", "lp_control_sleep_2", "lp_control_sleep_3"} <= buttons
    assert _keys(hass, entry, "light") == {"under_bed_lights"}


async def test_a_plain_receiver_has_none_of_them(
    hass, mock_coordinator_connected, enable_custom_integrations
):
    entry = _entry(hass, capabilities={})
    controller = await _setup(hass, entry)
    assert controller.capability_snapshot() == {"enhanced": False, "capabilities": 0}
    assert not {key for key in _keys(hass, entry, "switch") if "lp_control" in key}
    assert not _keys(hass, entry, "select")
    assert controller.alarm_capability is None


async def test_enhanced_controls_send_the_app_records(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations
):
    entry = _entry(hass)
    await _setup(hass, entry)
    coordinator = hass.data[const.DOMAIN][entry.entry_id]

    async def run(fn) -> list[bytes]:
        enhanced_ble.write_gatt_char.reset_mock()
        with patch("asyncio.sleep", new=AsyncMock()):
            await coordinator.async_execute_controller_command(fn)
        return _writes(enhanced_ble)

    assert await run(lambda c: c.set_massage_intensity("foot", 2)) == [
        lp_control.massage_level("foot", 2)
    ]
    assert await run(lambda c: c.set_massage(False)) == [lp_control.massage_switch(False)]
    assert await run(lambda c: c.set_massage_mode("wave_fast")) == [
        bytes.fromhex("6E20090202010006A2")
    ]
    assert await run(lambda c: c.set_sonic_frequency("40_hz")) == [
        lp_control.sonic_frequency("40_hz")
    ]
    assert await run(lambda c: c.set_light_color((10, 20, 30))) == [
        lp_control.light_color(10, 20, 30)
    ]
    assert await run(lambda c: c.massage_off()) == [command(0x47)]
    # Frame7's Sleep 1: the app's fixed form, streamed for the widget's 3 s.
    assert await run(lambda c: c.recall_sleep_position(1)) == [
        bytes.fromhex("6E014500B4")
    ] * lp_control.ENHANCED_RECALL_REPEATS
    # An enhanced receiver streams a saved position too.
    assert await run(lambda c: c.preset_zero_g()) == [
        command(0x45)
    ] * lp_control.ENHANCED_RECALL_REPEATS


async def test_an_alarm_sets_the_clock_then_its_slot(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations
):
    entry = _entry(hass)
    controller = await _setup(hass, entry)
    capability = controller.alarm_capability
    assert capability is not None and capability.slots == lp_control.ALARM_SLOTS
    assert set(capability.wake_actions) == set(lp_control.ALARM_ACTIONS)
    coordinator = hass.data[const.DOMAIN][entry.entry_id]
    now = datetime(2026, 12, 6, 22, 30, 5)
    request = AlarmRequest(
        enabled=True, hour=7, minute=30, weekdays=(0, 4, 6), slot=3, wake_action="memory_2",
        reference_time=now,
    )
    assert capability.requires_slot
    enhanced_ble.write_gatt_char.reset_mock()
    with patch(
        "custom_components.adjustable_bed.beds.leggett.lp_control.dt_util.now", return_value=now
    ):
        await coordinator.async_execute_controller_command(lambda c: c.configure_alarm(request))
    assert _writes(enhanced_ble) == [
        lp_control.set_time(now),
        lp_control.alarm(3, 7, 30, "memory_2", (0, 4, 6), enabled=True),
    ]
    # Turning a slot off deletes it, as the app's delete does: 05 02 01 slot.
    enhanced_ble.write_gatt_char.reset_mock()
    off = AlarmRequest(enabled=False, slot=3, reference_time=now)
    await coordinator.async_execute_controller_command(lambda c: c.configure_alarm(off))
    assert _writes(enhanced_ble) == [bytes.fromhex("6E200805020103A1")]


async def test_a_colour_turn_on_never_sends_the_toggle(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations
):
    """After a restart the light's power is unknown; a colour must not toggle it off."""
    entry = _entry(hass)
    await _setup(hass, entry)
    light_id = er.async_get(hass).async_get_entity_id("light", const.DOMAIN, f"{ADDRESS}_under_bed_lights")
    enhanced_ble.write_gatt_char.reset_mock()
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": light_id, "rgb_color": (10, 20, 30)}, blocking=True
    )
    assert _writes(enhanced_ble) == [lp_control.light_color(10, 20, 30)]


async def test_an_enhanced_model_without_light_or_massage_has_neither(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations
):
    """The model's bits decide, even though the setup answers say yes."""
    enhanced_ble.read_gatt_char = AsyncMock(return_value=bytearray(b"MYBED-00000"))
    entry = _entry(
        hass,
        **{const.CONF_HAS_MASSAGE: True, const.CONF_HAS_LIGHT: True},
    )
    controller = await _setup(hass, entry)
    # A live zero is zero: the saved mask does not come back.
    assert controller.capability_snapshot() == {"enhanced": True, "capabilities": 0}
    buttons = _keys(hass, entry, "button")
    assert not {key for key in buttons if "massage" in key or "light" in key}
    assert not _keys(hass, entry, "light")



async def test_a_new_link_keeps_the_light_power(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations
):
    """A light without colour only toggles: a rebuilt controller must not toggle it off."""
    entry = _entry(hass)
    await _setup(hass, entry)
    coordinator = hass.data[const.DOMAIN][entry.entry_id]
    # The light the coordinator last published as on, as a delivered command leaves it.
    coordinator.controller_state[UNDER_BED_LIGHTS_ON] = True
    rebuilt = LpControlRichmatController(
        coordinator, motors="head_feet", massage=True, light=True, enhanced=True,
        capabilities=lp_control.UNDER_BED_LIGHT,
    )
    assert not rebuilt.supports_light_color_control
    with patch.object(rebuilt, "write_command", new=AsyncMock()) as write:
        await rebuilt.lights_on()
    assert not write.await_args_list


async def test_a_head_only_model_shows_only_head_massage(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations
):
    enhanced_ble.read_gatt_char = AsyncMock(return_value=bytearray(b"MYBED-02000"))
    entry = _entry(hass, capabilities={})
    await _setup(hass, entry)
    buttons = _keys(hass, entry, "button")
    assert {"massage_head_up", "massage_head_down", "massage_all_off"} <= buttons
    assert not {"massage_foot_up", "massage_foot_down"} & buttons
    assert _keys(hass, entry, "number") == {"massage_head_intensity"}


async def test_the_massage_page_audio_tab_drives_the_bed_speaker(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations
):
    """Speaker pairing, play/pause, volume and track: function 09 records."""
    entry = _entry(hass)
    controller = await _setup(hass, entry)
    assert "controller_switch_lp_control_speaker_pairing" in _keys(hass, entry, "switch")
    buttons = {spec.key: spec for spec in controller.controller_button_specs}
    coordinator = hass.data[const.DOMAIN][entry.entry_id]
    for key, frame in (
        ("lp_control_audio_play", "6e20090901010001" ),
        ("lp_control_audio_pause", "6e20090901010000"),
        ("lp_control_audio_volume_up", "6e20090902010101"),
        ("lp_control_audio_volume_down", "6e20090902010100"),
        ("lp_control_audio_next", "6e20090905010001"),
        ("lp_control_audio_previous", "6e20090905010000"),
    ):
        enhanced_ble.write_gatt_char.reset_mock()
        await coordinator.async_execute_controller_command(buttons[key].press_fn)
        (written,) = _writes(enhanced_ble)
        assert written[:-1].hex() == frame, key
        assert written[-1] == sum(written[:-1]) & 0xFF
    enhanced_ble.write_gatt_char.reset_mock()
    await coordinator.async_execute_controller_command(lambda c: c.set_speaker_pairing(True))
    assert _writes(enhanced_ble) == [lp_control.speaker_pairing(True)]
    assert lp_control.speaker_pairing(True)[:-1].hex() == "6e20090903010001"


async def test_a_black_colour_shows_the_light_off_and_stop_ends_the_massage_switch(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations
):
    entry = _entry(hass)
    await _setup(hass, entry)
    registry = er.async_get(hass)
    light_id = registry.async_get_entity_id("light", const.DOMAIN, f"{ADDRESS}_under_bed_lights")
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": light_id, "rgb_color": (0, 0, 0)}, blocking=True
    )
    await hass.async_block_till_done()
    assert hass.states.get(light_id).state == "off"
    # A plain turn-on lights the last real colour again, here the default white.
    enhanced_ble.write_gatt_char.reset_mock()
    await hass.services.async_call("light", "turn_on", {"entity_id": light_id}, blocking=True)
    await hass.async_block_till_done()
    assert _writes(enhanced_ble) == [lp_control.light_color(255, 255, 255)]
    assert hass.states.get(light_id).state == "on"
    switch_id = registry.async_get_entity_id(
        "switch", const.DOMAIN, f"{ADDRESS}_controller_switch_lp_control_massage"
    )
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(switch_id).state == "on"
    coordinator = hass.data[const.DOMAIN][entry.entry_id]
    await coordinator.async_execute_controller_command(lambda c: c.massage_off())
    await hass.async_block_till_done()
    assert hass.states.get(switch_id).state == "off"


async def test_turning_off_after_a_restart_writes_black(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations
):
    """With the power unknown, turn-off writes black, which is off whatever the light was."""
    entry = _entry(hass)
    await _setup(hass, entry)
    light_id = er.async_get(hass).async_get_entity_id("light", const.DOMAIN, f"{ADDRESS}_under_bed_lights")
    coordinator = hass.data[const.DOMAIN][entry.entry_id]
    assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is None
    enhanced_ble.write_gatt_char.reset_mock()
    await hass.services.async_call("light", "turn_off", {"entity_id": light_id}, blocking=True)
    await hass.async_block_till_done()
    assert _writes(enhanced_ble) == [lp_control.light_color(0, 0, 0)]
    assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is False
    assert hass.states.get(light_id).state == "off"


async def test_brightness_scales_the_colour_as_the_app_slider_does(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations
):
    entry = _entry(hass)
    await _setup(hass, entry)
    light_id = er.async_get(hass).async_get_entity_id("light", const.DOMAIN, f"{ADDRESS}_under_bed_lights")
    enhanced_ble.write_gatt_char.reset_mock()
    await hass.services.async_call(
        "light", "turn_on",
        {"entity_id": light_id, "rgb_color": (200, 100, 50), "brightness": 128},
        blocking=True,
    )
    assert _writes(enhanced_ble) == [lp_control.light_color(100, 50, 25)]
    # A brightness change alone keeps the colour.
    enhanced_ble.write_gatt_char.reset_mock()
    await hass.services.async_call(
        "light", "turn_on", {"entity_id": light_id, "brightness": 255}, blocking=True
    )
    assert _writes(enhanced_ble) == [lp_control.light_color(200, 100, 50)]
