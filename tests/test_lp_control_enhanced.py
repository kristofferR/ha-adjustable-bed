"""LP Control's enhanced Richmat receiver: what its model number enables, and the frames."""

import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_platform
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.builder import BuildContext
from custom_components.adjustable_bed.beds.leggett.lp_control import LpControlRichmatController
from custom_components.adjustable_bed.beds.leggett.wilinke import build_controller
from custom_components.adjustable_bed.codec.richmat import command, record_20_len
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.entity_sweep import built_unique_ids
from custom_components.adjustable_bed.paired_coordinator import (
    PairedBedCoordinator,
    SingleAddressPairedCoordinator,
)
from custom_components.adjustable_bed.profiles import lp_control
from custom_components.adjustable_bed.runtime_data import entry_runtime
from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_ON
from scripts.wire_snapshot import FakeClock, virtual_time
from tests.conftest import mock_bleak_client as bleak_client_fixture
from tests.pair_mode import CONF_PAIR_CONNECTION_MODE
from tests.test_leggett_app_entities import app_ble as okin_client_fixture
from tests.test_paired_setup import LEFT_ADDR, PAIR_ID, RIGHT_ADDR, _paired_entry_data

ADDRESS = "AA:BB:CC:DD:EE:FF"
# Head, foot and sonic head massage, an RGB light, sleep metrics and the
# model's Frame7 bit, which the app never reads.
MODEL = "MYBED-C3AC1"
CAPABILITIES = 0xC3AC1
SLEEP_BUTTONS = {"lp_control_sleep_1", "lp_control_sleep_2", "lp_control_sleep_3"}


def test_the_model_number_is_the_capability_mask():
    assert lp_control.capabilities(MODEL) == CAPABILITIES
    assert lp_control.capabilities("MYBED-00000") == 0
    assert lp_control.capabilities("MYBED-XX000") is None
    assert lp_control.capabilities("MYBED-4000") is None
    assert lp_control.capabilities(None) is None
    assert lp_control.capabilities("garbage") is None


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


@pytest.fixture(autouse=True)
def immediate_state_reads(monkeypatch):
    """The app's 200 ms between state reads, without waiting for it."""
    monkeypatch.setattr(lp_control, "READ_INTERVAL_MS", 0)


@pytest.fixture
def enhanced_ble(mock_bleak_client):
    """A receiver with the FEE9 service and a Device Information model number."""
    return _enhanced_client(mock_bleak_client)


def _enhanced_client(mock_bleak_client):
    def char(uuid: str, handle: int) -> SimpleNamespace:
        return SimpleNamespace(
            uuid=uuid, properties=["read", "write", "notify"], descriptors=[], handle=handle,
            description="",
        )

    services = []
    for service_uuid, uuids in (
        ("0000fee9-0000-1000-8000-00805f9b34fb", (const.LEGGETT_RICHMAT_CHAR_UUID, lp_control.RX)),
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
    mock_bleak_client.services.get_characteristic = lambda uuid: next(
        (found for service in services if (found := service.get_characteristic(uuid))), None
    )
    mock_bleak_client.read_gatt_char = AsyncMock(return_value=bytearray(MODEL.encode()))
    return mock_bleak_client


def _entry(hass: HomeAssistant, *, version: int = 1, minor_version: int = 1, **data) -> MockConfigEntry:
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
        version=version,
        minor_version=minor_version,
    )
    entry.add_to_hass(hass)
    return entry


@pytest.mark.parametrize("enhanced", [None, True, False])
async def test_offline_memory_needs_a_live_check_unless_known_plain(hass, enhanced):
    family = const.BED_TYPE_LEGGETT_WILINKE
    saved = {} if enhanced is None else {family: {"enhanced": enhanced}}
    coordinator = SimpleNamespace(hass=hass, entry=_entry(hass, capabilities=saved))
    ctx = BuildContext(
        coordinator=coordinator, bed_type=family, variant=lp_control.VARIANT, client=None
    )
    controller = await build_controller(ctx)
    assert controller.capability_snapshot()["enhanced"] is enhanced
    assert controller.command_capabilities_require_live("memory") is (enhanced is not False)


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
    # The connect-time state reads run behind setup.
    await hass.async_block_till_done(wait_background_tasks=True)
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
            "massage", "motion_light", "bed_detection", "press_and_hold", "special_memory",
        )
    }
    assert _keys(hass, entry, "select") == {
        f"controller_select_lp_control_{key}"
        for key in ("massage_mode", "sonic_level", "sonic_frequency")
    }
    assert _keys(hass, entry, "number") == {
        "massage_intensity", "massage_head_intensity", "massage_foot_intensity", "light_level"
    }
    # Until the box reports Frame7, the model's Frame7 bit decides, as before.
    assert _keys(hass, entry, "button") >= SLEEP_BUTTONS
    assert _keys(hass, entry, "light") == {"under_bed_lights"}


async def test_a_plain_receiver_has_none_of_them(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations
):
    entry = _entry(hass, capabilities={})
    controller = await _setup(hass, entry)
    assert controller.capability_snapshot() == {
        "enhanced": False, "capabilities": None, "frame7": None
    }
    assert not {key for key in _keys(hass, entry, "switch") if "lp_control" in key}
    assert not _keys(hass, entry, "select")
    assert controller.alarm_capability is None
    # The app neither subscribes to a plain receiver nor reads its state.
    assert not [
        call for call in mock_bleak_client.start_notify.await_args_list
        if call.args[0] == lp_control.RX
    ]
    assert not _writes(mock_bleak_client)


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
    # The model-present route recalls with one write.
    assert await run(lambda c: c.preset_zero_g()) == [
        command(0x45)
    ]


async def test_an_alarm_sets_the_clock_then_its_slot(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations
):
    entry = _entry(hass)
    controller = await _setup(hass, entry)
    capability = controller.alarm_capability
    assert capability is not None and capability.slots == lp_control.ALARM_SLOTS
    assert set(capability.wake_actions) == set(lp_control.ALARM_ACTIONS | lp_control.SLEEP_ALARM_ACTIONS)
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


async def test_media_player_uses_playback_separately_from_pairing(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations,
):
    entry = _entry(hass)
    registry = er.async_get(hass)
    speaker = registry.async_get_or_create(
        "media_player", const.DOMAIN, f"{ADDRESS}_controller_media_player_lp_control_speaker", config_entry=entry,
    )
    await _setup(hass, entry)
    receive = _receiver(enhanced_ble)
    receive(_report(0x09, 0x01, 0, 1))
    await hass.async_block_till_done()
    assert hass.states.get(speaker.entity_id).state == "playing"

    receive(_report(0x09, 0x03, 0, 0))
    await hass.async_block_till_done()
    assert hass.states.get(speaker.entity_id).state == "playing"
    receive(_report(0x09, 0x01, 0, 0))
    await hass.async_block_till_done()
    assert hass.states.get(speaker.entity_id).state == "paused"


async def test_speaker_registry_survives_an_unsupported_model_and_later_activation(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations,
):
    without_speaker = b"MYBED-C1800"
    enhanced_ble.read_gatt_char.return_value = bytearray(without_speaker)
    entry = _entry(hass, version=5, minor_version=14, connection_mode=const.CONNECTION_MODE_ALWAYS)
    registry = er.async_get(hass)
    rows = {}
    for domain, key in (
        ("button", "lp_control_audio_play"),
        ("button", "lp_control_audio_pause"),
        ("button", "lp_control_audio_volume_up"),
        ("button", "lp_control_audio_volume_down"),
        ("button", "lp_control_audio_next"),
        ("button", "lp_control_audio_previous"),
        ("button", "lp_control_speaker_pairing"),
        ("binary_sensor", "lp_control_audio_playing"),
        ("media_player", "controller_media_player_lp_control_speaker"),
    ):
        row = registry.async_get_or_create(domain, const.DOMAIN, f"{ADDRESS}_{key}", config_entry=entry)
        rows[key] = registry.async_update_entity(
            row.entity_id, new_entity_id=f"{domain}.bedroom_{key}", name=f"Bedroom {key}", icon="mdi:star",
        )
    next_track = rows["lp_control_audio_next"]
    rows["lp_control_audio_next"] = registry.async_update_entity(
        next_track.entity_id, disabled_by=er.RegistryEntryDisabler.USER,
    )
    identities = {row.unique_id for row in rows.values()}

    def assert_customizations() -> None:
        for saved in rows.values():
            current = registry.async_get(saved.entity_id)
            assert current is not None and current.id == saved.id and current.name == saved.name
            assert current.icon == saved.icon and current.disabled_by == saved.disabled_by

    def assert_withdrawn() -> None:
        assert_customizations()
        assert not identities & built_unique_ids(hass, entry)
        loaded = {
            entity_id
            for platform in entity_platform.async_get_platforms(hass, const.DOMAIN)
            for entity_id in platform.entities
        }
        for row in rows.values():
            assert row.entity_id not in loaded
            state = hass.states.get(row.entity_id)
            assert state is None or state.state == "unavailable"

    initial = await _setup(hass, entry)
    assert_withdrawn()
    coordinator = hass.data[const.DOMAIN][entry.entry_id]
    await coordinator.async_disconnect("idle_timeout", serialize_with_commands=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert not coordinator.is_connected
    assert_withdrawn()
    assert await coordinator.async_connect()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert coordinator.controller is not initial
    assert_withdrawn()

    play = rows["lp_control_audio_play"].entity_id
    enhanced_ble.write_gatt_char.reset_mock()
    await hass.services.async_call("button", "press", {"entity_id": play}, blocking=True)
    with pytest.raises(ServiceValidationError):
        await coordinator.async_execute_controller_command(lambda controller: controller.start_speaker_pairing())
    enhanced_ble.write_gatt_char.assert_not_awaited()

    model_report = next(
        call.args[1] for call in reversed(enhanced_ble.start_notify.await_args_list)
        if call.args[0] == lp_control.MODEL_NUMBER
    )
    model_report(SimpleNamespace(uuid=lp_control.MODEL_NUMBER), bytearray(b"MYBED-C1A00"))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert_customizations()
    assert identities <= built_unique_ids(hass, entry)
    assert hass.states.get(next_track.entity_id) is None
    await hass.services.async_call("button", "press", {"entity_id": play}, blocking=True)
    assert _writes(enhanced_ble) == [lp_control.audio_play(True)]
    _receiver(enhanced_ble)(_report(0x09, 0x01, 0, 1))
    await hass.async_block_till_done()
    playback = rows["lp_control_audio_playing"].entity_id
    speaker = rows["controller_media_player_lp_control_speaker"].entity_id
    pairing = rows["lp_control_speaker_pairing"].entity_id
    assert hass.states.get(playback).state == "on"
    assert hass.states.get(speaker).state == "playing"

    live_controller = coordinator.controller
    model_report(SimpleNamespace(uuid=lp_control.MODEL_NUMBER), bytearray(without_speaker))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.data[const.DOMAIN][entry.entry_id] is coordinator
    assert coordinator.controller is live_controller and coordinator.is_connected
    assert_withdrawn()
    _receiver(enhanced_ble)(_report(0x09, 0x01, 0, 1))
    await hass.async_block_till_done()
    assert_withdrawn()

    async def use_speaker() -> None:
        await hass.services.async_call("button", "press", {"entity_id": play}, blocking=True)
        await hass.services.async_call("button", "press", {"entity_id": pairing}, blocking=True)
        await hass.services.async_call("media_player", "media_pause", {"entity_id": speaker}, blocking=True)

    enhanced_ble.write_gatt_char.reset_mock()
    await use_speaker()
    enhanced_ble.write_gatt_char.assert_not_awaited()

    model_report(SimpleNamespace(uuid=lp_control.MODEL_NUMBER), bytearray(b"MYBED-C1A00"))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.data[const.DOMAIN][entry.entry_id] is coordinator
    assert coordinator.controller is live_controller and coordinator.is_connected
    assert_customizations()
    assert identities <= built_unique_ids(hass, entry)
    assert hass.states.get(next_track.entity_id) is None
    assert hass.states.get(playback).state == "unknown"
    assert hass.states.get(speaker).state == "unknown"
    await use_speaker()
    assert _writes(enhanced_ble) == [
        lp_control.audio_play(True), lp_control.speaker_pairing(True), lp_control.audio_play(False),
    ]
    _receiver(enhanced_ble)(_report(0x09, 0x01, 0, 1))
    await hass.async_block_till_done()
    assert hass.states.get(playback).state == "on"
    assert hass.states.get(speaker).state == "playing"

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert_withdrawn()


async def test_speaker_return_during_live_withdrawal_rebuilds_the_button_once(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations,
):
    entry = _entry(hass, version=5, minor_version=14, connection_mode=const.CONNECTION_MODE_ALWAYS)
    registry = er.async_get(hass)
    original_row = registry.async_get_or_create(
        "button", const.DOMAIN, f"{ADDRESS}_lp_control_audio_play", config_entry=entry,
    )
    await _setup(hass, entry)
    coordinator = hass.data[const.DOMAIN][entry.entry_id]
    play = original_row.entity_id
    platform = next(
        platform for platform in entity_platform.async_get_platforms(hass, const.DOMAIN)
        if play in platform.entities
    )
    original_row = registry.async_get(play)
    assert original_row is not None
    original_button = platform.entities[play]
    remover = platform.async_remove_entity
    removing, resume, reconciled = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def delayed_remove(entity_id: str) -> None:
        if entity_id == play:
            removing.set()
            await resume.wait()
        await remover(entity_id)

    model_report = next(
        call.args[1] for call in reversed(enhanced_ble.start_notify.await_args_list)
        if call.args[0] == lp_control.MODEL_NUMBER
    )
    model = SimpleNamespace(uuid=lp_control.MODEL_NUMBER)
    with patch.object(platform, "async_remove_entity", side_effect=delayed_remove):
        try:
            async with asyncio.timeout(2):
                model_report(model, bytearray(b"MYBED-C1800"))
                await removing.wait()
                unregister = coordinator.register_capability_entity_callback(reconciled.set)
                try:
                    model_report(model, bytearray(MODEL.encode()))
                    await reconciled.wait()
                    assert platform.entities[play] is original_button
                    assert registry.async_get(play) == original_row
                finally:
                    unregister()
        finally:
            resume.set()
        await hass.async_block_till_done(wait_background_tasks=True)
    assert platform.entities[play] is not original_button
    assert registry.async_get(play) == original_row
    enhanced_ble.write_gatt_char.reset_mock()
    await hass.services.async_call("button", "press", {"entity_id": play}, blocking=True)
    assert _writes(enhanced_ble) == [lp_control.audio_play(True)]


@pytest.mark.parametrize(("domain", "action", "key", "frame"), [
    pytest.param("button", "press", "lp_control_audio_play", lp_control.audio_play(True), id="play"),
    pytest.param("button", "press", "lp_control_speaker_pairing", lp_control.speaker_pairing(True), id="pair"),
    pytest.param(
        "media_player", "media_play", "controller_media_player_lp_control_speaker", lp_control.audio_play(True),
        id="media-player",
    ),
])
async def test_speaker_downgrade_rejects_audio_while_the_motor_owns_the_lane(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations, monkeypatch,
    domain, action, key, frame,
):
    monkeypatch.setattr(lp_control, "REFRESH_MS", 0)
    entry = _entry(hass, version=5, minor_version=14, connection_mode=const.CONNECTION_MODE_ALWAYS, motor_pulse_count=2)
    registry = er.async_get(hass)
    speaker = registry.async_get_or_create(
        "media_player", const.DOMAIN, f"{ADDRESS}_controller_media_player_lp_control_speaker", config_entry=entry,
    )
    target = registry.async_get_or_create(domain, const.DOMAIN, f"{ADDRESS}_{key}", config_entry=entry)
    await _setup(hass, entry)
    coordinator = entry_runtime(hass, entry.entry_id)
    assert isinstance(coordinator, AdjustableBedCoordinator)
    back = registry.async_get_entity_id("cover", const.DOMAIN, f"{ADDRESS}_back")
    model_report = next(
        call.args[1] for call in reversed(enhanced_ble.start_notify.await_args_list)
        if call.args[0] == lp_control.MODEL_NUMBER
    )
    model = SimpleNamespace(uuid=lp_control.MODEL_NUMBER)
    report = _receiver(enhanced_ble)
    report(_report(0x09, 0x01, 0, 1), _report(0x09, 0x03, 0, 1))
    assert hass.states.get(speaker.entity_id).state == "playing"

    move = command(0x24)
    moving, finish = asyncio.Event(), asyncio.Event()

    async def wait_in_first_move(_uuid, data, **_kwargs):
        if data == move and not moving.is_set():
            moving.set()
            await finish.wait()

    handled = asyncio.Event()
    execute = coordinator.async_execute_controller_command

    async def record_admission(*args, **kwargs):
        handled.set()
        return await execute(*args, **kwargs)

    async def call_audio():
        try:
            await hass.services.async_call(domain, action, {"entity_id": target.entity_id}, blocking=True)
        finally:
            handled.set()

    enhanced_ble.write_gatt_char.reset_mock()
    enhanced_ble.write_gatt_char.side_effect = wait_in_first_move
    movement = hass.async_create_task(
        hass.services.async_call("cover", "open_cover", {"entity_id": back}, blocking=True)
    )
    audio = None
    try:
        async with asyncio.timeout(2):
            await moving.wait()
        active = coordinator.command_scheduler.active
        assert active is not None
        model_report(model, bytearray(b"MYBED-C1800"))
        report(_report(0x09, 0x01, 0, 1), _report(0x09, 0x03, 0, 1))
        state = coordinator.controller_state
        with patch.object(
            coordinator, "async_execute_controller_command", side_effect=record_admission,
        ) as schedule:
            audio = hass.async_create_task(call_audio())
            async with asyncio.timeout(2):
                await handled.wait()
            schedule.assert_not_awaited()
            assert not active.context.cancel_event.is_set()
            assert hass.states.get(speaker.entity_id).state == "unavailable"
        assert state["lp_control_audio_playing"] is None
        assert state["lp_control_speaker_pairing"] is None
        assert _writes(enhanced_ble) == [move]
    finally:
        finish.set()
        async with asyncio.timeout(2):
            await asyncio.gather(movement)
            if audio is not None:
                await asyncio.gather(audio, return_exceptions=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _writes(enhanced_ble) == [move, move]

    model_report(model, bytearray(MODEL.encode()))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(speaker.entity_id).state == "unknown"
    report(_report(0x09, 0x01, 0, 1), _report(0x09, 0x03, 0, 1))
    assert hass.states.get(speaker.entity_id).state == "playing"
    assert coordinator.controller_state["lp_control_speaker_pairing"] is True
    await hass.services.async_call(domain, action, {"entity_id": target.entity_id}, blocking=True)
    assert _writes(enhanced_ble) == [move, move, frame]


@pytest.mark.parametrize("address", [LEFT_ADDR, RIGHT_ADDR], ids=["left", "right"])
async def test_combined_speaker_button_follows_either_side_while_pair_is_busy(
    hass, mock_coordinator_connected, mock_establish_connection, mock_async_ble_device_from_address,
    enhanced_ble, enable_custom_integrations, monkeypatch, address,
):
    clients = {LEFT_ADDR: enhanced_ble, RIGHT_ADDR: _enhanced_client(bleak_client_fixture.__wrapped__())}
    mock_async_ble_device_from_address.side_effect = lambda _hass, addr, **_kwargs: SimpleNamespace(
        address=addr, name="LP Control", details={"source": "local"},
    )

    async def connect(_client_class, device, *_args, **_kwargs):
        client = clients[device.address]
        client.address = device.address
        client.is_connected = True
        return client

    mock_establish_connection.side_effect = connect
    monkeypatch.setattr(lp_control, "REFRESH_MS", 0)
    data = _paired_entry_data()
    settings = {
        const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_WILINKE,
        const.CONF_PROTOCOL_VARIANT: lp_control.VARIANT,
        const.CONF_PRODUCT_TYPE: "head_feet",
        const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_ALWAYS,
        const.CONF_MOTOR_PULSE_COUNT: 2,
    }
    data.update(settings)
    data[CONF_PAIR_CONNECTION_MODE] = const.PAIR_CONNECTION_MODE_CONCURRENT
    for child in data[const.CONF_PAIR_CHILDREN]:
        child.update(settings)
        child["capabilities"] = {
            const.BED_TYPE_LEGGETT_WILINKE: {"enhanced": True, "capabilities": CAPABILITIES},
        }
    entry = MockConfigEntry(domain=const.DOMAIN, unique_id=PAIR_ID, data=data, version=5, minor_version=14)
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    key = "lp_control_audio_play"
    side_buttons = {
        addr: registry.async_get_or_create("button", const.DOMAIN, f"{addr}_{key}", config_entry=entry).entity_id
        for addr in clients
    }
    combined = registry.async_get_or_create(
        "button", const.DOMAIN, f"{PAIR_ID}_{key}_both", config_entry=entry,
    ).entity_id
    registry.async_update_entity(combined, name="Music for both sides", icon="mdi:music-note")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    pair = entry_runtime(hass, entry.entry_id)
    assert isinstance(pair, PairedBedCoordinator)
    platform = next(p for p in entity_platform.async_get_platforms(hass, const.DOMAIN) if combined in p.entities)
    original = platform.entities[combined]
    saved = registry.async_get(combined)
    assert saved is not None
    flat = registry.async_get_entity_id("button", const.DOMAIN, f"{PAIR_ID}_preset_flat_both")
    back = registry.async_get_entity_id("cover", const.DOMAIN, f"{address}_back")
    assert flat is not None and back is not None
    unrelated = platform.entities[flat]
    assert hass.states.get(combined).state == "unknown"
    client = clients[address]
    other_address = RIGHT_ADDR if address == LEFT_ADDR else LEFT_ADDR
    model_report = next(
        call.args[1] for call in reversed(client.start_notify.await_args_list)
        if call.args[0] == lp_control.MODEL_NUMBER
    )
    model = SimpleNamespace(uuid=lp_control.MODEL_NUMBER)
    without_speaker = bytearray(f"MYBED-{CAPABILITIES & ~lp_control.SPEAKER:05X}".encode())
    with_speaker = bytearray(MODEL.encode())
    move = command(0x24)
    moving, finish = asyncio.Event(), asyncio.Event()

    async def pause_first_move(_uuid, frame, **_kwargs):
        if frame == move and not moving.is_set():
            moving.set()
            await finish.wait()

    for receiver in clients.values():
        receiver.write_gatt_char.reset_mock()
    client.write_gatt_char.side_effect = pause_first_move
    movement = hass.async_create_task(
        hass.services.async_call("cover", "open_cover", {"entity_id": back}, blocking=True)
    )
    try:
        async with asyncio.timeout(2):
            await moving.wait()
            with patch.object(unrelated, "async_write_ha_state", wraps=unrelated.async_write_ha_state) as refresh:
                model_report(model, without_speaker)
                assert platform.entities[combined] is original
                assert hass.states.get(side_buttons[address]).state == "unavailable"
                assert hass.states.get(combined).state == "unavailable"
                assert hass.states.get(side_buttons[other_address]).state == "unknown"
                with patch.object(
                    pair, "async_execute_controller_command", wraps=pair.async_execute_controller_command,
                ) as execute:
                    await hass.services.async_call("button", "press", {"entity_id": combined}, blocking=True)
                    execute.assert_not_awaited()
                model_report(model, with_speaker)
                assert platform.entities[combined] is original
                assert hass.states.get(side_buttons[address]).state == "unknown"
                assert hass.states.get(combined).state == "unknown"
                model_report(model, without_speaker)
                assert hass.states.get(combined).state == "unavailable"
                refresh.assert_not_called()
    finally:
        finish.set()
        async with asyncio.timeout(2):
            await movement

    await hass.async_block_till_done(wait_background_tasks=True)
    assert combined not in platform.entities
    assert side_buttons[address] not in platform.entities
    assert platform.entities[flat] is unrelated
    assert registry.async_get(combined) == saved
    assert _writes(client) == [move, move]

    model_report(model, with_speaker)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert platform.entities[combined] is not original
    assert registry.async_get(combined) == saved
    assert hass.states.get(combined).state == "unknown"
    await hass.services.async_call("button", "press", {"entity_id": combined}, blocking=True)
    audio = lp_control.audio_play(True)
    assert _writes(client) == [move, move, audio]
    assert _writes(clients[other_address]) == [audio]


@pytest.mark.parametrize(("entry_point", "topology", "locked"), [
    ("button", "concurrent", True),
    ("button", "concurrent", False),
    ("button", "sequential", True),
    ("service", "concurrent", True),
    ("service", "concurrent", False),
    ("service", "sequential", True),
])
async def test_confirmed_save_checks_the_pair_before_writing_any_receiver(
    hass, mock_coordinator_connected, mock_establish_connection, mock_async_ble_device_from_address,
    enhanced_ble, enable_custom_integrations, entry_point, topology, locked,
):
    clients = {
        LEFT_ADDR: enhanced_ble,
        RIGHT_ADDR: _enhanced_client(bleak_client_fixture.__wrapped__()),
        ADDRESS: _enhanced_client(bleak_client_fixture.__wrapped__()),
    }
    mock_async_ble_device_from_address.side_effect = lambda _hass, address, **kwargs: SimpleNamespace(
        address=address, name="LP Control", details={"source": "local"},
    )

    async def connect(_client_class, device, *_args, **_kwargs):
        client = clients[device.address]
        client.address = device.address
        client.is_connected = True
        return client

    mock_establish_connection.side_effect = connect
    data = _paired_entry_data()
    settings = {
        const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_WILINKE,
        const.CONF_PROTOCOL_VARIANT: lp_control.VARIANT,
        const.CONF_PRODUCT_TYPE: "head_feet",
        const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_ALWAYS,
    }
    data.update(settings)
    data[CONF_PAIR_CONNECTION_MODE] = topology
    for child in data[const.CONF_PAIR_CHILDREN]:
        child.update(settings)
        child["capabilities"] = {
            const.BED_TYPE_LEGGETT_WILINKE: {"enhanced": True, "capabilities": CAPABILITIES},
        }
    standalone = _entry(hass, **settings) if entry_point == "service" else None
    if standalone is not None:
        await _setup(hass, standalone)
    pair = MockConfigEntry(domain=const.DOMAIN, unique_id=PAIR_ID, data=data, version=4)
    pair.add_to_hass(hass)
    assert await hass.config_entries.async_setup(pair.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    coordinator = hass.data[const.DOMAIN][pair.entry_id]
    right = coordinator.children[const.SIDE_RIGHT]
    if right.is_connected:
        await right.async_disconnect("idle_timeout", serialize_with_commands=True)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert not right.is_connected
    clients[RIGHT_ADDR].read_gatt_char.return_value = bytearray(MODEL.encode() + bytes([0, 0x80 if locked else 0]))
    for client in clients.values():
        client.write_gatt_char.reset_mock()

    if entry_point == "button":
        button = er.async_get(hass).async_get_entity_id("button", const.DOMAIN, f"{PAIR_ID}_program_memory_1_both")
        assert button is not None
        action = "press_confirmed"
        arguments = {"entity_id": button, "confirmed": True}
    else:
        assert standalone is not None
        devices = dr.async_get(hass)
        first = devices.async_get_device_by_identifier((const.DOMAIN, ADDRESS), standalone.entry_id)
        both = devices.async_get_device_by_identifier((const.DOMAIN, PAIR_ID), pair.entry_id)
        assert first is not None and both is not None
        # Even the unrelated receiver at the head of the batch must await preflight.
        action = "save_preset"
        arguments = {"device_id": [first.id, both.id], "preset": 1, "confirmed": True}

    with virtual_time(FakeClock()):
        if locked:
            with pytest.raises(ServiceValidationError) as raised:
                await hass.services.async_call(const.DOMAIN, action, arguments, blocking=True)
            if topology == "sequential":
                assert raised.value.translation_key == "live_capabilities_sequential"
        else:
            await hass.services.async_call(const.DOMAIN, action, arguments, blocking=True)
    save = bytes.fromhex("6e01002b9a")
    assert _writes(clients[LEFT_ADDR]).count(save) == (0 if locked else 30)
    assert _writes(clients[RIGHT_ADDR]).count(save) == (0 if locked else 30)
    assert _writes(clients[ADDRESS]).count(save) == (30 if not locked and standalone is not None else 0)


@pytest.mark.parametrize("confirmed_side", [const.SIDE_LEFT, const.SIDE_RIGHT])
@pytest.mark.parametrize("confirmed_type", [const.BED_TYPE_LEGGETT_WILINKE, const.BED_TYPE_LEGGETT_OKIN])
async def test_mixed_gen2_and_lp_control_keep_the_confirmed_both_save_buttons(
    hass, mock_coordinator_connected, mock_establish_connection, mock_async_ble_device_from_address,
    enhanced_ble, enable_custom_integrations, confirmed_side, confirmed_type,
):
    gen2 = bleak_client_fixture.__wrapped__()
    richmat = confirmed_type == const.BED_TYPE_LEGGETT_WILINKE
    confirmed_ble = enhanced_ble if richmat else okin_client_fixture.__wrapped__(bleak_client_fixture.__wrapped__())
    data = _paired_entry_data()
    data[const.CONF_BED_TYPE] = confirmed_type
    clients = {}
    for child in data[const.CONF_PAIR_CHILDREN]:
        child[const.CONF_CONNECTION_MODE] = const.CONNECTION_MODE_ALWAYS
        if child[const.CONF_SIDE] != confirmed_side:
            child[const.CONF_BED_TYPE] = const.BED_TYPE_LEGGETT_GEN2
            clients[child[CONF_ADDRESS]] = gen2
            continue
        child[const.CONF_BED_TYPE] = confirmed_type
        clients[child[CONF_ADDRESS]] = confirmed_ble
        if richmat:
            child.update({
                const.CONF_PROTOCOL_VARIANT: lp_control.VARIANT,
                const.CONF_PRODUCT_TYPE: "head_feet",
                "capabilities": {
                    const.BED_TYPE_LEGGETT_WILINKE: {"enhanced": True, "capabilities": CAPABILITIES},
                },
            })
        else:
            child[const.CONF_LEGGETT_APP_PROFILE] = "lp_control"
    mock_async_ble_device_from_address.side_effect = lambda _hass, address, **kwargs: SimpleNamespace(
        address=address, name="LP Control", details={"source": "local"},
    )

    async def connect(_client_class, device, *_args, **_kwargs):
        client = clients[device.address]
        client.address = device.address
        client.is_connected = True
        return client

    mock_establish_connection.side_effect = connect
    entry = MockConfigEntry(domain=const.DOMAIN, unique_id=PAIR_ID, data=data, version=4)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    registry = er.async_get(hass)
    buttons = {}
    for slot in (1, 2, 3):
        button = registry.async_get_entity_id("button", const.DOMAIN, f"{PAIR_ID}_program_memory_{slot}_both")
        assert button is not None
        assert hass.states.get(button).attributes["requires_confirmation"] is True
        buttons[slot] = button

    button = buttons[3]
    gen2.write_gatt_char.reset_mock()
    confirmed_ble.write_gatt_char.reset_mock()
    with virtual_time(FakeClock()):
        with pytest.raises(ServiceValidationError) as rejected:
            await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
        assert rejected.value.translation_key == "button_confirmation_required"
        gen2.write_gatt_char.assert_not_awaited()
        confirmed_ble.write_gatt_char.assert_not_awaited()
        await hass.services.async_call(
            const.DOMAIN, "press_confirmed", {"entity_id": button, "confirmed": True}, blocking=True,
        )
    assert _writes(gen2) == [b"SMEM 3"]
    if richmat:
        assert _writes(confirmed_ble) == [bytes.fromhex("6e01002d9c")] * 30
    else:
        assert _writes(confirmed_ble) == [bytes.fromhex("040200010000")] * 30 + [bytes.fromhex("040200004000")]


async def test_sleep_alarm_checks_every_receivers_mode_before_writing(
    hass, mock_coordinator_connected, mock_establish_connection, mock_async_ble_device_from_address,
    enhanced_ble, enable_custom_integrations,
):
    other_address = "AA:BB:CC:DD:EE:01"
    other = _enhanced_client(bleak_client_fixture.__wrapped__())
    clients = {ADDRESS: enhanced_ble, other_address: other}
    mock_async_ble_device_from_address.side_effect = lambda _hass, address, **kwargs: SimpleNamespace(
        address=address, name="LP Control", details={"source": "local"},
    )

    async def connect(_client_class, device, *_args, **_kwargs):
        client = clients[device.address]
        client.is_connected = True
        return client

    mock_establish_connection.side_effect = connect
    left = _entry(hass, connection_mode=const.CONNECTION_MODE_ALWAYS)
    right = MockConfigEntry(
        domain=const.DOMAIN, data={**left.data, CONF_ADDRESS: other_address}, unique_id=other_address,
    )
    await _setup(hass, left)
    right.add_to_hass(hass)
    await _setup(hass, right)
    _receiver(enhanced_ble)(_report(0x0B, 0x03, 0, 1))
    for client in clients.values():
        client.write_gatt_char.reset_mock()

    async def reply(_uuid, data, **kwargs):
        if data == lp_control.FRAME7_READ:
            _receiver(other)(_report(0x0B, 0x03, 0, 0))

    other.write_gatt_char.side_effect = reply
    registry = er.async_get(hass)
    devices = [
        registry.async_get(registry.async_get_entity_id("cover", const.DOMAIN, f"{address}_back")).device_id
        for address in clients
    ]
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            const.DOMAIN, "set_alarm",
            {"device_id": devices, "slot": 2, "enabled": True, "time": "07:30:00", "wake_action": "sleep_2"},
            blocking=True,
        )
    assert not _writes(enhanced_ble)
    assert _writes(other) == [lp_control.FRAME7_READ]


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
    assert controller.capability_snapshot() == {
        "enhanced": True, "capabilities": 0, "frame7": None
    }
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
    buttons = {spec.key: spec for spec in controller.controller_button_specs}
    pairing = buttons["lp_control_speaker_pairing"]
    # Pairing is a setting: a configuration button, off until enabled.
    assert pairing.config and not pairing.entity_registry_enabled_default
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
    await coordinator.async_execute_controller_command(pairing.press_fn)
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


def _report(function: int, attribute: int, *data: int, opcode: int = 0x02) -> bytes:
    """A reply (02) or report (03) record, laid out as the app's decoders read it."""
    return record_20_len(function, attribute, opcode, data)


def _receiver(client):
    """The handler the controller last subscribed to RX with."""
    *_, receive = [
        call.args[1] for call in client.start_notify.await_args_list if call.args[0] == lp_control.RX
    ]
    return lambda *records: receive(SimpleNamespace(uuid=lp_control.RX), bytearray(b"".join(records)))


def _state(hass: HomeAssistant, domain: str, key: str):
    entity_id = er.async_get(hass).async_get_entity_id(domain, const.DOMAIN, f"{ADDRESS}_{key}")
    return hass.states.get(entity_id)


def test_a_notification_ends_at_its_first_malformed_record():
    occupied = _report(0x06, 0x02, 0x00, 0x01, opcode=0x03)
    assert lp_control.decode(occupied + bytes.fromhex("6e2000") + occupied) == [
        lp_control.SettingState("bed_detection", True)
    ]
    # As the app shows them: an unknown frequency is unknown, a level past high is off.
    assert lp_control.decode(_report(0x02, 0x04, 0x00, 0x10) + _report(0x02, 0x05, 0x00, 0x07)) == [
        lp_control.SonicFrequency(None), lp_control.SonicLevel("off")
    ]


async def test_connecting_subscribes_and_sends_the_app_state_reads(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations
):
    # The app's refresh: massage twice, audio, light, alarms, sleep metrics,
    # press and hold, memory mode and Frame7.
    assert tuple(
        bytes.fromhex(frame)
        for frame in (
            "6e20080200000098", "6e20080200000098", "6e2008090000009f", "6e2008040000009a",
            "6e2008050100009c", "6e2008060000009c", "6e20080b010000a2", "6e20080b000000a1",
            "6e20080b030000a4",
        )
    ) == lp_control.STATE_READS
    entry = _entry(hass)
    await _setup(hass, entry)
    assert [call.args[0] for call in enhanced_ble.start_notify.await_args_list] == [lp_control.MODEL_NUMBER, lp_control.RX]
    assert _writes(enhanced_ble) == list(lp_control.STATE_READS)


@pytest.mark.parametrize("cancel_running", [True, False])
async def test_the_pacing_between_reads_never_holds_back_a_command(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations, monkeypatch,
    cancel_running,
):
    monkeypatch.setattr(lp_control, "READ_INTERVAL_MS", 60_000)
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = hass.data[const.DOMAIN][entry.entry_id]
    async with asyncio.timeout(5):
        await coordinator.async_execute_controller_command(
            lambda c: c.set_massage(True), cancel_running=cancel_running
        )
    assert _writes(enhanced_ble) == [lp_control.massage_switch(True)]


async def test_a_stalled_read_gives_the_link_back(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations, monkeypatch
):
    """A read whose write never settles ends at its bound, so commands and the idle handoff go on."""
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.leggett.lp_control._READ_WRITE_TIMEOUT", 0.01
    )
    write = enhanced_ble.write_gatt_char.side_effect

    async def stall_reads(char, data, response=False):
        if data in lp_control.STATE_READS:
            await asyncio.Event().wait()
        await write(char, data, response)

    enhanced_ble.write_gatt_char.side_effect = stall_reads
    entry = _entry(hass)
    async with asyncio.timeout(5):
        await _setup(hass, entry)
    coordinator = hass.data[const.DOMAIN][entry.entry_id]
    enhanced_ble.write_gatt_char.reset_mock()
    async with asyncio.timeout(5):
        await coordinator.async_execute_controller_command(
            lambda c: c.set_massage(True), cancel_running=False
        )
    assert _writes(enhanced_ble) == [lp_control.massage_switch(True)]


async def test_a_refused_subscription_leaves_the_controls_working(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations
):
    enhanced_ble.start_notify.side_effect = TimeoutError
    entry = _entry(hass)
    await _setup(hass, entry)
    coordinator = hass.data[const.DOMAIN][entry.entry_id]
    # No reports can arrive, so no state is read.
    assert not _writes(enhanced_ble)
    await coordinator.async_execute_controller_command(lambda c: c.set_massage(True))
    assert _writes(enhanced_ble) == [lp_control.massage_switch(True)]


async def test_a_read_a_command_preempted_is_sent_after_it(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations
):
    entry = _entry(hass)
    controller = await _setup(hass, entry)
    coordinator = hass.data[const.DOMAIN][entry.entry_id]
    release = asyncio.Event()

    async def hold(_controller) -> None:
        await release.wait()

    holding = hass.async_create_task(
        coordinator.async_execute_controller_command(hold, cancel_running=False)
    )
    for _ in range(5):
        await asyncio.sleep(0)
    enhanced_ble.write_gatt_char.reset_mock()
    # The next link's reads queue behind the held command; a replacing one comes next.
    controller._queue_state_reads(lambda: True)
    for _ in range(5):
        await asyncio.sleep(0)
    replacing = hass.async_create_task(
        coordinator.async_execute_controller_command(lambda c: c.set_massage(True))
    )
    for _ in range(5):
        await asyncio.sleep(0)
    release.set()
    async with asyncio.timeout(5):
        await asyncio.wait((holding, replacing))
        await hass.async_block_till_done(wait_background_tasks=True)
    assert _writes(enhanced_ble) == [lp_control.massage_switch(True), *lp_control.STATE_READS]


async def test_reports_show_the_bed_state(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations
):
    entry = _entry(hass)
    await _setup(hass, entry)
    receive = _receiver(enhanced_ble)

    # One notification can carry several records: replies (02) and reports (03).
    receive(
        _report(0x06, 0x02, 0x00, 0x01, opcode=0x03),
        _report(0x0B, 0x01, 0x00, 0x01),
        _report(0x0B, 0x04, 0x00, 0x01),
        _report(0x04, 0x03, 0x00, 0x01),
        _report(0x09, 0x03, 0x00, 0x01),
        _report(0x02, 0x01, 0x01, 0x03, 0x02, 0x01),
        _report(0x02, 0x02, 0x00, 0x05),
        _report(0x02, 0x05, 0x00, 0x02),
        _report(0x02, 0x04, 0x00, 0x28),
        _report(0x04, 0x01, 0x00, 0x10, 0x20, 0x30),
    )
    await hass.async_block_till_done()
    for key in ("bed_detection", "press_and_hold", "special_memory", "motion_light"):
        assert _state(hass, "switch", f"controller_switch_lp_control_{key}").state == "on", key
    assert float(_state(hass, "number", "massage_head_intensity").state) == 3
    assert float(_state(hass, "number", "massage_foot_intensity").state) == 1
    for key, option in (
        ("massage_mode", "wave_medium"), ("sonic_level", "medium"), ("sonic_frequency", "40_hz")
    ):
        assert _state(hass, "select", f"controller_select_lp_control_{key}").state == option
    light = _state(hass, "light", "under_bed_lights")
    assert light.state == "on"
    assert light.attributes["rgb_color"] == (16, 32, 48)

    # An echoed write is not a state; a report is.
    receive(_report(0x0B, 0x01, 0x00, 0x00, opcode=0x01))
    await hass.async_block_till_done()
    assert _state(hass, "switch", "controller_switch_lp_control_press_and_hold").state == "on"
    receive(_report(0x0B, 0x01, 0x00, 0x00, opcode=0x03), _report(0x06, 0x02, 0x00, 0x00))
    await hass.async_block_till_done()
    assert _state(hass, "switch", "controller_switch_lp_control_press_and_hold").state == "off"
    assert _state(hass, "switch", "controller_switch_lp_control_bed_detection").state == "off"
    receive(_report(0x04, 0x01, 0x00, 0x00, 0x00, 0x00))
    await hass.async_block_till_done()
    assert _state(hass, "light", "under_bed_lights").state == "off"


async def test_a_reported_colour_keeps_the_brightness_it_matches(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations
):
    entry = _entry(hass)
    await _setup(hass, entry)
    receive = _receiver(enhanced_ble)
    light_id = er.async_get(hass).async_get_entity_id("light", const.DOMAIN, f"{ADDRESS}_under_bed_lights")
    await hass.services.async_call(
        "light", "turn_on",
        {"entity_id": light_id, "rgb_color": (200, 100, 50), "brightness": 128},
        blocking=True,
    )
    # The box reports the colour it shows, which the brightness scaled.
    receive(_report(0x04, 0x01, 0x00, 100, 50, 25))
    await hass.async_block_till_done()
    light = hass.states.get(light_id)
    assert (light.attributes["rgb_color"], light.attributes["brightness"]) == ((200, 100, 50), 128)
    # A colour set elsewhere shows at full brightness, as the app's slider does.
    receive(_report(0x04, 0x01, 0x00, 10, 20, 30))
    await hass.async_block_till_done()
    light = hass.states.get(light_id)
    assert (light.attributes["rgb_color"], light.attributes["brightness"]) == ((10, 20, 30), 255)


async def test_the_alarm_page_and_audio_tab_show_what_the_box_reports(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations
):
    entry = _entry(hass)
    controller = await _setup(hass, entry)
    registry = er.async_get(hass)
    for slot in range(1, lp_control.ALARM_SLOTS + 1):
        alarm = registry.async_get(
            registry.async_get_entity_id("sensor", const.DOMAIN, f"{ADDRESS}_lp_control_alarm_{slot}")
        )
        assert alarm is not None and alarm.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert registry.async_get_entity_id(
        "binary_sensor", const.DOMAIN, f"{ADDRESS}_lp_control_audio_playing"
    )
    state = hass.data[const.DOMAIN][entry.entry_id].controller_state
    (alarm_3,) = [spec for spec in controller.controller_state_sensor_specs if spec.key.endswith("_3")]
    enabled, weekdays, wake_action = alarm_3.attribute_keys
    receive = _receiver(enhanced_ble)
    # Slot 3 at 07:30 to Flat, on, Monday, Friday and Sunday; and audio playing.
    receive(_report(0x05, 0x01, 0x03, 0x00, 0x07, 0x1E, 0x31, 0x8B), _report(0x09, 0x01, 0x00, 0x01))
    assert (state[alarm_3.state_key], state[enabled], state[weekdays], state[wake_action]) == (
        "07:30", True, ("monday", "friday", "sunday"), "flat"
    )
    assert state["lp_control_audio_playing"] is True
    receive(_report(0x05, 0x02, 0x03))
    assert state[alarm_3.state_key] is None and state[enabled] is None


async def _release(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """End the link as the idle timer does, then let the deferred reload run."""
    coordinator = hass.data[const.DOMAIN][entry.entry_id]
    await coordinator.async_disconnect("idle_timeout", serialize_with_commands=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.data[const.DOMAIN][entry.entry_id] is not coordinator


async def test_the_reported_frame7_decides_the_sleep_positions(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations
):
    """The app offers Sleep 1 to 3 while the box reports Frame7, and keeps the last report."""
    entry = _entry(hass)
    await _setup(hass, entry)
    # Before any report the model's Frame7 bit gives the buttons, as before.
    assert _keys(hass, entry, "button") >= SLEEP_BUTTONS

    _receiver(enhanced_ble)(_report(0x0B, 0x03, 0x00, 0x01))
    await hass.async_block_till_done()
    stored = entry.data["capabilities"][const.BED_TYPE_LEGGETT_WILINKE]
    assert stored == {"enhanced": True, "capabilities": CAPABILITIES, "frame7": True}
    # Releasing the link reloads the entry with the stored report, as for a changed model.
    await _release(hass, entry)
    assert _keys(hass, entry, "button") >= SLEEP_BUTTONS

    async def reply_to_mode_query(_uuid, data, **_kwargs):
        if data == lp_control.FRAME7_READ:
            _receiver(enhanced_ble)(_report(0x0B, 0x03, 0, 1))

    enhanced_ble.write_gatt_char.side_effect = reply_to_mode_query
    for number, frame in ((1, "6E014500B4"), (2, "6E012E009D"), (3, "6E014600B5")):
        enhanced_ble.write_gatt_char.reset_mock()
        with patch("asyncio.sleep", new=AsyncMock()):
            await hass.services.async_call(
                "button", "press",
                {"entity_id": _state(hass, "button", f"lp_control_sleep_{number}").entity_id},
                blocking=True,
            )
        prefix = [lp_control.FRAME7_READ] if number == 1 else []
        assert _writes(enhanced_ble) == [*prefix, bytes.fromhex(frame)], number

    # A base reporting Frame7 off loses them, even though its model has the bit.
    _receiver(enhanced_ble)(_report(0x0B, 0x03, 0x00, 0x00))
    await hass.async_block_till_done()
    assert entry.data["capabilities"][const.BED_TYPE_LEGGETT_WILINKE]["frame7"] is False
    enhanced_ble.write_gatt_char.side_effect = None
    await _release(hass, entry)
    assert not SLEEP_BUTTONS & _keys(hass, entry, "button")
    controller = hass.data[const.DOMAIN][entry.entry_id].capability_controller
    with pytest.raises(ServiceValidationError):
        await controller.recall_sleep_position(1)


async def test_the_last_frame7_report_stands_until_the_next(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations
):
    """A model without the Frame7 bit still gets Sleep 1 to 3 from a stored report."""
    enhanced_ble.read_gatt_char = AsyncMock(return_value=bytearray(b"MYBED-00000"))
    entry = _entry(
        hass,
        capabilities={
            const.BED_TYPE_LEGGETT_WILINKE: {"enhanced": True, "capabilities": 0, "frame7": True}
        },
    )
    controller = await _setup(hass, entry)
    assert {spec.key for spec in controller.controller_button_specs} >= SLEEP_BUTTONS
    # A value other than 00 or 01 is no report, as in the app.
    _receiver(enhanced_ble)(_report(0x0B, 0x03, 0x00, 0x02))
    await hass.async_block_till_done()
    assert entry.data["capabilities"][const.BED_TYPE_LEGGETT_WILINKE]["frame7"] is True


async def test_model_bits_drive_motor_commands_even_with_old_setup_answers(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations
):
    enhanced_ble.read_gatt_char.return_value = bytearray(b"MYBED-92000\0\0")
    entry = _entry(hass, product_type="head1_head2_feet")
    await _setup(hass, entry)
    assert _keys(hass, entry, "cover") == {"back", "pillow"}
    registry = er.async_get(hass)
    pillow = registry.async_get_entity_id("cover", const.DOMAIN, f"{ADDRESS}_pillow")
    enhanced_ble.write_gatt_char.reset_mock()
    with patch("asyncio.sleep", new=AsyncMock()):
        await hass.services.async_call("cover", "open_cover", {"entity_id": pillow}, blocking=True)
    assert set(_writes(enhanced_ble)) == {bytes.fromhex("6e01003fae")}
    assert "lp_control_audio_play" not in _keys(hass, entry, "button")
    model_changed = next(
        call.args[1] for call in enhanced_ble.start_notify.await_args_list if call.args[0] == lp_control.MODEL_NUMBER
    )
    model_changed(SimpleNamespace(uuid=lp_control.MODEL_NUMBER), bytearray(b"MYBED-92000\0\x80"))
    enhanced_ble.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call("cover", "open_cover", {"entity_id": pillow}, blocking=True)
    assert not _writes(enhanced_ble)


@pytest.mark.parametrize("paired", [False, True], ids=["standalone", "paired"])
async def test_upgrade_keeps_motor_registry_settings_when_the_model_omits_the_motor(
    hass, mock_coordinator_connected, mock_establish_connection, mock_async_ble_device_from_address,
    enhanced_ble, enable_custom_integrations, paired,
):
    address = LEFT_ADDR if paired else ADDRESS
    clients = {address: enhanced_ble}
    if paired:
        clients[RIGHT_ADDR] = _enhanced_client(bleak_client_fixture.__wrapped__())
    mock_async_ble_device_from_address.side_effect = lambda _hass, addr, **_kwargs: SimpleNamespace(
        address=addr, name="LP Control", details={"source": "local"},
    )

    async def connect(_client_class, device, *_args, **_kwargs):
        client = clients[device.address]
        client.address = device.address
        client.is_connected = True
        return client

    mock_establish_connection.side_effect = connect
    full_model, head_and_feet = bytearray(b"MYBED-F5800"), bytearray(b"MYBED-C1800")
    for client in clients.values():
        client.read_gatt_char.return_value = full_model
    settings = {
        const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_WILINKE,
        const.CONF_PROTOCOL_VARIANT: lp_control.VARIANT,
        const.CONF_PRODUCT_TYPE: "pillow_head_feet",
        const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_ALWAYS,
        const.CONF_MOTOR_PULSE_COUNT: 1,
    }
    if paired:
        data = _paired_entry_data()
        data.update(settings)
        data[CONF_PAIR_CONNECTION_MODE] = const.PAIR_CONNECTION_MODE_CONCURRENT
        for child in data[const.CONF_PAIR_CHILDREN]:
            child.update(settings)
        entry = MockConfigEntry(domain=const.DOMAIN, unique_id=PAIR_ID, data=data, version=5, minor_version=14)
        entry.add_to_hass(hass)
    else:
        entry = _entry(hass, version=5, minor_version=14, **settings)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    registry = er.async_get(hass)
    keys = [("cover", f"{address}_{motor}") for motor in ("pillow", "lumbar", "second_head")]
    if paired:
        keys.extend(("button", f"{PAIR_ID}_pillow_{direction}_both") for direction in ("up", "down"))
    saved = {}
    for index, (domain, key) in enumerate(keys):
        entity_id = registry.async_get_entity_id(domain, const.DOMAIN, key)
        assert entity_id is not None and hass.states.get(entity_id) is not None
        changes = {"disabled_by": er.RegistryEntryDisabler.USER} if index == 1 else {}
        saved[key] = registry.async_update_entity(
            entity_id, new_entity_id=f"{domain}.custom_bed_motor_{index}",
            name=f"Custom motor {index}", icon="mdi:bed", **changes,
        )
    await hass.async_block_till_done(wait_background_tasks=True)

    async def reload_model(value: bytearray) -> None:
        enhanced_ble.read_gatt_char.return_value = value
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        for client in clients.values():
            client.write_gatt_char.reset_mock()

    def assert_registry_settings() -> None:
        for expected in saved.values():
            row = registry.async_get(expected.entity_id)
            assert row is not None and row.id == expected.id
            assert (row.name, row.icon, row.disabled_by) == (expected.name, expected.icon, expected.disabled_by)

    await reload_model(head_and_feet)
    assert_registry_settings()
    assert not saved.keys() & built_unique_ids(hass, entry)
    pillow = saved[f"{address}_pillow"].entity_id
    both_up = saved[f"{PAIR_ID}_pillow_up_both"].entity_id if paired else None
    await hass.services.async_call("cover", "open_cover", {"entity_id": pillow}, blocking=True)
    if both_up is not None:
        await hass.services.async_call("button", "press", {"entity_id": both_up}, blocking=True)
    assert all(not _writes(client) for client in clients.values())
    back = registry.async_get_entity_id("cover", const.DOMAIN, f"{address}_back")
    await hass.services.async_call("cover", "open_cover", {"entity_id": back}, blocking=True)
    assert _writes(enhanced_ble) == [command(0x24)]

    await reload_model(full_model)
    assert_registry_settings()
    assert saved.keys() <= built_unique_ids(hass, entry)
    if both_up is None:
        await hass.services.async_call("cover", "open_cover", {"entity_id": pillow}, blocking=True)
    else:
        await hass.services.async_call("button", "press", {"entity_id": both_up}, blocking=True)
    for client in clients.values():
        assert _writes(client) == [command(0x3F)]
        client.write_gatt_char.reset_mock()

    movement_ids = {pillow} if both_up is None else {pillow, both_up}
    attached = {
        entity_id: platform.entities[entity_id]
        for platform in entity_platform.async_get_platforms(hass, const.DOMAIN)
        for entity_id in movement_ids & platform.entities.keys()
    }
    assert attached.keys() == movement_ids
    changed = next(
        call.args[1] for call in reversed(enhanced_ble.start_notify.await_args_list)
        if call.args[0] == lp_control.MODEL_NUMBER
    )
    changed(SimpleNamespace(uuid=lp_control.MODEL_NUMBER), head_and_feet)
    assert all(not entity.available for entity in attached.values())
    await hass.services.async_call("cover", "open_cover", {"entity_id": pillow}, blocking=True)
    if both_up is not None:
        await hass.services.async_call("button", "press", {"entity_id": both_up}, blocking=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert all(not _writes(client) for client in clients.values())
    assert not saved.keys() & built_unique_ids(hass, entry)
    assert all(
        not movement_ids & platform.entities.keys()
        for platform in entity_platform.async_get_platforms(hass, const.DOMAIN)
    )
    assert_registry_settings()


@pytest.fixture
def lp_motor_pair(hass, mock_coordinator_connected, mock_establish_connection, mock_async_ble_device_from_address):
    clients = {
        address: _enhanced_client(bleak_client_fixture.__wrapped__()) for address in (LEFT_ADDR, RIGHT_ADDR)
    }
    mock_async_ble_device_from_address.side_effect = lambda _hass, addr, **_kwargs: SimpleNamespace(
        address=addr, name="LP Control", details={"source": "local"},
    )

    async def setup(topology=const.PAIR_CONNECTION_MODE_CONCURRENT, *, plain=(), **overrides):
        for address in plain:
            clients[address] = bleak_client_fixture.__wrapped__()

        async def connect(_client_class, device, *_args, **_kwargs):
            client = clients[device.address]
            if topology == const.PAIR_CONNECTION_MODE_SEQUENTIAL:
                assert not any(other.is_connected for other in clients.values() if other is not client)
            client.address = device.address
            client.is_connected = True
            return client

        mock_establish_connection.side_effect = connect
        settings = {
            const.CONF_BED_TYPE: const.BED_TYPE_LEGGETT_WILINKE,
            const.CONF_PROTOCOL_VARIANT: lp_control.VARIANT,
            const.CONF_PRODUCT_TYPE: "pillow_head_feet",
            const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_ALWAYS,
            const.CONF_MOTOR_PULSE_COUNT: 1,
            **overrides,
        }
        data = _paired_entry_data()
        data.update(settings)
        data[CONF_PAIR_CONNECTION_MODE] = topology
        for child in data[const.CONF_PAIR_CHILDREN]:
            child.update(settings)
            child["capabilities"] = {
                const.BED_TYPE_LEGGETT_WILINKE: {
                    "enhanced": child[CONF_ADDRESS] not in plain, "capabilities": 0xD1800,
                },
            }
        for client in clients.values():
            client.is_connected = False
            client.read_gatt_char.return_value = bytearray(b"MYBED-D1800")
        entry = MockConfigEntry(domain=const.DOMAIN, unique_id=PAIR_ID, data=data, version=5, minor_version=14)
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        pair = entry_runtime(hass, entry.entry_id)
        assert isinstance(pair, PairedBedCoordinator) and pair.connection_mode == topology
        return pair, clients

    return setup


@pytest.mark.parametrize(("topology", "model"), [
    pytest.param(const.PAIR_CONNECTION_MODE_CONCURRENT, b"MYBED-C1800", id="concurrent-withdrawal"),
    pytest.param(const.PAIR_CONNECTION_MODE_CONCURRENT, b"MYBED-C18", id="concurrent-unreadable-model"),
    pytest.param(const.PAIR_CONNECTION_MODE_SEQUENTIAL, b"MYBED-C1800", id="sequential"),
])
async def test_both_pillow_checks_reconnected_model_before_either_move(
    hass, lp_motor_pair, mock_establish_connection, enable_custom_integrations, topology, model,
):
    pair, clients = await lp_motor_pair(topology)
    right = pair.children[const.SIDE_RIGHT]
    if right.is_connected:
        await right.async_disconnect("idle_timeout", serialize_with_commands=True)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert not right.is_connected
    clients[RIGHT_ADDR].read_gatt_char.return_value = bytearray(model)
    mock_establish_connection.reset_mock()
    for client in clients.values():
        client.write_gatt_char.reset_mock()

    both_up = er.async_get(hass).async_get_entity_id("button", const.DOMAIN, f"{PAIR_ID}_pillow_up_both")
    assert both_up is not None
    with pytest.raises(HomeAssistantError) as caught:
        await hass.services.async_call("button", "press", {"entity_id": both_up}, blocking=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert all(command(0x3F) not in _writes(client) for client in clients.values())
    if topology == const.PAIR_CONNECTION_MODE_SEQUENTIAL:
        assert caught.value.translation_key == "live_capabilities_sequential"
        mock_establish_connection.assert_not_awaited()
    else:
        assert caught.value.translation_key == "feature_not_supported"
        assert any(call.args[1].address == RIGHT_ADDR for call in mock_establish_connection.await_args_list)


async def test_native_both_pillow_uses_one_connection_and_one_motor_write(
    hass, mock_coordinator_connected, mock_establish_connection, enhanced_ble, enable_custom_integrations,
):
    enhanced_ble.read_gatt_char.return_value = bytearray(b"MYBED-D1800")
    entry = _entry(
        hass, version=5, minor_version=14, pair_id=PAIR_ID, pair_mode=const.PAIR_MODE_SINGLE_ADDRESS,
        connection_mode=const.CONNECTION_MODE_ALWAYS, product_type="pillow_head_feet",
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    pair = entry_runtime(hass, entry.entry_id)
    assert isinstance(pair, SingleAddressPairedCoordinator)
    both_up = er.async_get(hass).async_get_entity_id("button", const.DOMAIN, f"{ADDRESS}_pillow_up_both")
    assert both_up is not None
    await pair.inner.async_disconnect("idle_timeout", serialize_with_commands=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert not pair.is_connected
    mock_establish_connection.reset_mock()
    enhanced_ble.write_gatt_char.reset_mock()

    await hass.services.async_call("button", "press", {"entity_id": both_up}, blocking=True)
    mock_establish_connection.assert_awaited_once()
    assert _writes(enhanced_ble).count(command(0x3F)) == 1


async def test_plain_sequential_pair_keeps_both_pillow_button(hass, lp_motor_pair, enable_custom_integrations):
    _, clients = await lp_motor_pair(const.PAIR_CONNECTION_MODE_SEQUENTIAL, plain=(LEFT_ADDR, RIGHT_ADDR))
    both_up = er.async_get(hass).async_get_entity_id("button", const.DOMAIN, f"{PAIR_ID}_pillow_up_both")
    assert both_up is not None
    for client in clients.values():
        client.write_gatt_char.reset_mock()
    await hass.services.async_call("button", "press", {"entity_id": both_up}, blocking=True)
    assert all(_writes(client) == [command(0x3F)] for client in clients.values())


@pytest.mark.parametrize("supported", [False, True], ids=["withdraws-pillow", "keeps-pillow"])
async def test_timed_both_pillow_checks_peer_after_reconnection(
    hass, lp_motor_pair, enable_custom_integrations, supported,
):
    pair, clients = await lp_motor_pair()
    await pair.children[const.SIDE_RIGHT].async_disconnect("idle_timeout", serialize_with_commands=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    clients[RIGHT_ADDR].read_gatt_char.return_value = bytearray(b"MYBED-D1800" if supported else b"MYBED-C1800")
    device = dr.async_get(hass).async_get_device_by_identifier((const.DOMAIN, PAIR_ID), pair.entry.entry_id)
    assert device is not None
    for client in clients.values():
        client.write_gatt_char.reset_mock()
    async def move():
        await hass.services.async_call(
            const.DOMAIN, "timed_move",
            {"device_id": device.id, "side": const.SIDE_BOTH, "motor": "pillow", "direction": "up", "duration_ms": 200},
            blocking=True,
        )

    if supported:
        await move()
    else:
        with pytest.raises(HomeAssistantError):
            await move()
    assert all((command(0x3F) in _writes(client)) == supported for client in clients.values())


@pytest.mark.parametrize("supported", [False, True], ids=["withdraws-pillow", "keeps-pillow"])
async def test_timed_move_batch_checks_the_later_pair_before_moving_standalone(
    hass, lp_motor_pair, enable_custom_integrations, monkeypatch, supported,
):
    pair, clients = await lp_motor_pair(plain=(LEFT_ADDR,), connection_mode=const.CONNECTION_MODE_RELEASE)
    clients[ADDRESS] = bleak_client_fixture.__wrapped__()
    single = _entry(
        hass, version=5, minor_version=14, product_type="pillow_head_feet",
        connection_mode=const.CONNECTION_MODE_ALWAYS,
    )
    await _setup(hass, single)
    left, right = pair.children[const.SIDE_LEFT], pair.children[const.SIDE_RIGHT]
    await right.async_disconnect("idle_timeout", serialize_with_commands=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    monkeypatch.setattr("custom_components.adjustable_bed.coordinator_connection._COMMAND_BURST_GRACE_SECONDS", 0.05)
    assert await left.async_ensure_connected()
    reading, resume = asyncio.Event(), asyncio.Event()

    async def read_model(uuid, **_kwargs):
        if uuid == lp_control.MODEL_NUMBER:
            reading.set()
            await resume.wait()
        return bytearray(b"MYBED-D1800" if supported else b"MYBED-C1800")

    clients[RIGHT_ADDR].read_gatt_char.side_effect = read_model
    registry = dr.async_get(hass)
    standalone = registry.async_get_device_by_identifier((const.DOMAIN, ADDRESS), single.entry_id)
    combined = registry.async_get_device_by_identifier((const.DOMAIN, PAIR_ID), pair.entry.entry_id)
    assert standalone is not None and combined is not None
    for client in clients.values():
        client.write_gatt_char.reset_mock()

    move = hass.async_create_task(
        hass.services.async_call(
            const.DOMAIN, "timed_move",
            {
                "device_id": [standalone.id, combined.id], "side": const.SIDE_BOTH,
                "motor": "pillow", "direction": "up", "duration_ms": 200,
            },
            blocking=True,
        )
    )
    try:
        async with asyncio.timeout(2):
            await reading.wait()
            await asyncio.sleep(0.08)
            assert left.is_connected
            assert all(command(0x3F) not in _writes(client) for client in clients.values())
    finally:
        resume.set()
        async with asyncio.timeout(2):
            [result] = await asyncio.gather(move, return_exceptions=True)
    if supported:
        assert result is None
    else:
        assert isinstance(result, ServiceValidationError)
        assert result.translation_key == "invalid_motor_for_bed_type"
    assert all((command(0x3F) in _writes(client)) == supported for client in clients.values())
    async with asyncio.timeout(2):
        while left.is_connected or right.is_connected:
            await asyncio.sleep(0.01)
    # Losing pillow support reloads the entry after the original links close.
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_plain_side_layout_retires_both_pillow_row(hass, lp_motor_pair, enable_custom_integrations):
    pair, _ = await lp_motor_pair(plain=(LEFT_ADDR,))
    registry = er.async_get(hass)
    both_up = registry.async_get_entity_id("button", const.DOMAIN, f"{PAIR_ID}_pillow_up_both")
    assert both_up is not None
    registry.async_update_entity(both_up, name="Both pillows")
    enhanced_cover = registry.async_get_entity_id("cover", const.DOMAIN, f"{RIGHT_ADDR}_pillow")
    new_children = [
        {**child, const.CONF_PRODUCT_TYPE: "head_feet"} if child[CONF_ADDRESS] == LEFT_ADDR else child
        for child in pair.entry.data[const.CONF_PAIR_CHILDREN]
    ]
    hass.config_entries.async_update_entry(pair.entry, data={**pair.entry.data, const.CONF_PAIR_CHILDREN: new_children})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry_runtime(hass, pair.entry.entry_id) is not pair
    assert registry.async_get(both_up) is None
    assert registry.async_get(enhanced_cover) is not None


@pytest.mark.parametrize("interruption", ["stop", "replacement"])
async def test_both_pillow_does_not_move_when_preflight_is_invalidated(
    hass, lp_motor_pair, enable_custom_integrations, interruption,
):
    pair, clients = await lp_motor_pair()
    left, right = pair.children[const.SIDE_LEFT], pair.children[const.SIDE_RIGHT]
    await right.async_disconnect("idle_timeout", serialize_with_commands=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    registry = er.async_get(hass)
    both_up = registry.async_get_entity_id("button", const.DOMAIN, f"{PAIR_ID}_pillow_up_both")
    assert both_up is not None
    old_left = clients[LEFT_ADDR]
    for client in clients.values():
        client.write_gatt_char.reset_mock()
    reading, resume = asyncio.Event(), asyncio.Event()

    async def read_model(uuid, **_kwargs):
        if uuid == lp_control.MODEL_NUMBER:
            reading.set()
            await resume.wait()
        return bytearray(b"MYBED-D1800")

    clients[RIGHT_ADDR].read_gatt_char.side_effect = read_model
    press = hass.async_create_task(
        hass.services.async_call("button", "press", {"entity_id": both_up}, blocking=True)
    )
    stop = None
    try:
        async with asyncio.timeout(2):
            await reading.wait()
            if interruption == "stop":
                device = dr.async_get(hass).async_get_device_by_identifier((const.DOMAIN, PAIR_ID), pair.entry.entry_id)
                assert device is not None
                before = pair.stop_count(const.SIDE_LEFT)
                stop = hass.async_create_task(
                    hass.services.async_call(const.DOMAIN, "stop_all", {"device_id": device.id}, blocking=True)
                )
                while pair.stop_count(const.SIDE_LEFT) == before:
                    await asyncio.sleep(0)
            else:
                original = left.controller
                await left.async_disconnect("idle_timeout", serialize_with_commands=True)
                replacement = _enhanced_client(bleak_client_fixture.__wrapped__())
                replacement.read_gatt_char.return_value = bytearray(b"MYBED-D1800")
                clients[LEFT_ADDR] = replacement
                assert await left.async_ensure_connected(reset_timer=False)
                assert left.controller is not original
    finally:
        resume.set()
        async with asyncio.timeout(2):
            [result] = await asyncio.gather(press, return_exceptions=True)
            if stop is not None:
                await stop
    assert result is None or (isinstance(result, ServiceValidationError) and result.translation_key == "bed_changed")
    assert all(command(0x3F) not in _writes(client) for client in [old_left, *clients.values()])


async def test_both_pillow_reversal_preempts_an_active_press(
    hass, lp_motor_pair, enable_custom_integrations, monkeypatch,
):
    monkeypatch.setattr(lp_control, "REFRESH_MS", 0)
    pair, clients = await lp_motor_pair(motor_pulse_count=3)
    registry = er.async_get(hass)
    buttons = {
        mode: registry.async_get_entity_id("button", const.DOMAIN, f"{PAIR_ID}_pillow_{mode}_both")
        for mode in ("up", "down")
    }
    assert all(buttons.values())
    up, down = command(0x3F), command(0x40)
    started = {address: asyncio.Event() for address in clients}
    resume = asyncio.Event()
    for address, client in clients.items():
        client.write_gatt_char.reset_mock()

        async def settle(_uuid, frame, *, moving=started[address], **_kwargs):
            if frame == up:
                moving.set()
                await resume.wait()

        client.write_gatt_char.side_effect = settle

    async def press(direction):
        await hass.services.async_call("button", "press", {"entity_id": buttons[direction]}, blocking=True)

    first = hass.async_create_task(press("up"))
    reverse = None
    try:
        async with asyncio.timeout(2):
            await asyncio.gather(*(moving.wait() for moving in started.values()))
            cancelled = []
            for child in pair.children.values():
                assert isinstance(child, AdjustableBedCoordinator)
                active = child.command_scheduler.active
                assert active is not None
                cancelled.append(active.context.cancel_event)
            reverse = hass.async_create_task(press("down"))
            await asyncio.gather(*(event.wait() for event in cancelled))
            assert all(_writes(client) == [up] for client in clients.values())
    finally:
        resume.set()
        async with asyncio.timeout(2):
            await asyncio.gather(first, *([reverse] if reverse is not None else []))
    assert all(_writes(client) == [up, down, down, down] for client in clients.values())


@pytest.mark.parametrize("reverse", [False, True], ids=["keep-link", "reverse"])
async def test_pair_reserves_both_release_links_while_the_peer_reads_its_model(
    hass, lp_motor_pair, enable_custom_integrations, monkeypatch, reverse,
):
    pair, clients = await lp_motor_pair(connection_mode=const.CONNECTION_MODE_RELEASE)
    left, right = pair.children[const.SIDE_LEFT], pair.children[const.SIDE_RIGHT]
    await right.async_disconnect("idle_timeout", serialize_with_commands=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    monkeypatch.setattr("custom_components.adjustable_bed.coordinator_connection._COMMAND_BURST_GRACE_SECONDS", 0.05)
    assert await left.async_ensure_connected()
    reading, resume = asyncio.Event(), asyncio.Event()

    async def read_model(uuid, **_kwargs):
        if uuid == lp_control.MODEL_NUMBER:
            reading.set()
            await resume.wait()
        return bytearray(b"MYBED-D1800")

    clients[RIGHT_ADDR].read_gatt_char.side_effect = read_model
    for client in clients.values():
        client.write_gatt_char.reset_mock()
    registry = er.async_get(hass)

    async def press(direction):
        button = registry.async_get_entity_id("button", const.DOMAIN, f"{PAIR_ID}_pillow_{direction}_both")
        assert button is not None
        await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)

    first = hass.async_create_task(press("up"))
    second = None
    try:
        async with asyncio.timeout(2):
            await reading.wait()
            await asyncio.sleep(0.08)
            assert left.is_connected
            assert all(command(0x3F) not in _writes(client) for client in clients.values())
            if reverse:
                resource = ("motor:pillow",)
                before = pair.pair_cancel_generation(const.SIDE_LEFT, resource)
                second = hass.async_create_task(press("down"))
                while pair.pair_cancel_generation(const.SIDE_LEFT, resource) == before:
                    await asyncio.sleep(0)
    finally:
        resume.set()
        async with asyncio.timeout(2):
            await asyncio.gather(first, *([second] if second is not None else []))
    moves = {command(0x3F), command(0x40)}
    expected = command(0x40 if reverse else 0x3F)
    assert all([frame for frame in _writes(client) if frame in moves] == [expected] for client in clients.values())
    async with asyncio.timeout(2):
        while left.is_connected or right.is_connected:
            await asyncio.sleep(0.01)


@pytest.mark.parametrize(("now", "clock"), [
    (datetime(2026, 12, 6, 22, 30, 5), "6e200d080301380c06161e052a"),
    (datetime(2026, 7, 16, 2, 20, 49), "6e200d0803013807100214313d"),
])
async def test_alarm_action_uses_receiver_status_and_separate_frame7_aliases(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations, now, clock
):
    entry = _entry(hass)
    registry = er.async_get(hass)
    entity = registry.async_get_or_create("sensor", const.DOMAIN, f"{ADDRESS}_lp_control_alarm_3", config_entry=entry)
    controller = await _setup(hass, entry)
    alarm = next(spec for spec in controller.controller_state_sensor_specs if spec.key.endswith("_3"))
    status = hass.data[const.DOMAIN][entry.entry_id].controller_state
    receive = _receiver(enhanced_ble)
    first = _report(0x05, 0x01, 3, 0, 6, 45, 0x45, 0x21)
    sleep = _report(0x0B, 0x03, 0, 1)
    receive(sleep, first)
    assert status[alarm.attribute_keys[-1]] == "sleep_1"
    receive(_report(0x0B, 0x03, 0, 0))
    assert status[alarm.attribute_keys[-1]] == "zero_g"
    receive(sleep)
    assert status[alarm.attribute_keys[-1]] == "sleep_1"
    await hass.async_block_till_done()
    assert hass.states.get(entity.entity_id).attributes["lp_control_alarm_3_wake_action"] == "sleep_1"
    receive(_report(0x05, 0x01, 3, 0, 7, 5, 0x45, 1))
    assert status[alarm.state_key] == "07:05"
    assert status[alarm.attribute_keys[-1]] == "sleep_1"
    # A short alarm slice is skipped safely while a valid report still applies.
    receive(_report(0x05, 0x01, 3, 0, 7, 10, 0x45, 1), b"\x6e\x20\x06\x05\x02\x02")
    assert status[alarm.state_key] == "07:10"

    device_id = registry.async_get(entity.entity_id).device_id
    enhanced_ble.write_gatt_char.reset_mock()
    with patch("custom_components.adjustable_bed.beds.leggett.lp_control.dt_util.now", return_value=now):
        await hass.services.async_call(
            const.DOMAIN, "set_alarm",
            {"device_id": device_id, "slot": 3, "enabled": True, "time": "09:30:00", "wake_action": "sleep_1"},
            blocking=True,
        )
    assert _writes(enhanced_ble) == [
        bytes.fromhex(clock), bytes.fromhex("6e200d0501010300091e450112"),
    ]
    enhanced_ble.write_gatt_char.reset_mock()
    await hass.services.async_call(
        const.DOMAIN, "set_alarm", {"device_id": device_id, "slot": 3, "enabled": False}, blocking=True,
    )
    assert _writes(enhanced_ble) == [bytes.fromhex("6e200805020103a1")]
    # GATT acceptance and a callback carrying the cached TX value cannot delete a sensor value.
    callback = next(call.args[1] for call in enhanced_ble.start_notify.await_args_list if call.args[0] == lp_control.RX)
    callback(SimpleNamespace(uuid=const.LEGGETT_RICHMAT_CHAR_UUID), bytearray(_writes(enhanced_ble)[0]))
    assert status[alarm.state_key] == "07:10"
    receive(_report(0x05, 0x02, 3, opcode=3))
    receive(_report(0x0B, 0x03, 0, 0))
    assert status[alarm.state_key] is None
    assert status[alarm.attribute_keys[-1]] is None


@pytest.mark.parametrize(("properties", "with_response"), [
    (["write", "write-without-response"], False),
    (["read", "write", "write-without-response"], True),
])
async def test_richmat_writer_prefers_the_gatt_properties_in_app_order(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations, properties, with_response,
):
    enhanced_ble.services.get_characteristic(const.LEGGETT_RICHMAT_CHAR_UUID).properties = properties
    entry = _entry(hass)
    await _setup(hass, entry)
    entity = _state(hass, "button", "preset_flat")
    enhanced_ble.write_gatt_char.reset_mock()
    await hass.services.async_call("button", "press", {"entity_id": entity.entity_id}, blocking=True)
    write, = enhanced_ble.write_gatt_char.await_args_list
    assert write.args[1] == bytes.fromhex("6e010031a0")
    assert write.kwargs["response"] is with_response


@pytest.mark.parametrize("saved", [None, True])
async def test_sleep_uses_a_mode_report_from_the_command_link(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations, saved,
):
    entry = _entry(hass, capabilities={
        const.BED_TYPE_LEGGETT_WILINKE: {
            "enhanced": True, "capabilities": CAPABILITIES, "frame7": saved,
        },
    })
    await _setup(hass, entry)
    receive = _receiver(enhanced_ble)
    sleep = _state(hass, "button", "lp_control_sleep_1")

    async def reply(_uuid, data, **_kwargs):
        if data == lp_control.FRAME7_READ:
            receive(_report(0x0B, 0x03, 0, int(saved is None)))

    enhanced_ble.write_gatt_char.reset_mock()
    enhanced_ble.write_gatt_char.side_effect = reply
    service = hass.services.async_call("button", "press", {"entity_id": sleep.entity_id}, blocking=True)
    if saved is None:
        await service
        assert _writes(enhanced_ble) == [lp_control.FRAME7_READ, bytes.fromhex("6e014500b4")]
    else:
        with pytest.raises(ServiceValidationError):
            await service
        assert _writes(enhanced_ble) == [lp_control.FRAME7_READ]


@pytest.mark.parametrize("frame7_at_query", [False, True])
async def test_alarm_mode_is_checked_before_and_after_the_clock_write(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations, frame7_at_query,
):
    entry = _entry(hass, capabilities={
        const.BED_TYPE_LEGGETT_WILINKE: {
            "enhanced": True, "capabilities": CAPABILITIES, "frame7": True,
        },
    })
    await _setup(hass, entry)
    receive = _receiver(enhanced_ble)
    registry = er.async_get(hass)
    alarm = registry.async_get_entity_id("sensor", const.DOMAIN, f"{ADDRESS}_lp_control_alarm_3")
    device = registry.async_get(alarm).device_id
    now = datetime(2026, 12, 6, 22, 30, 5)
    clock = lp_control.set_time(now)

    async def change_mode(_uuid, data, **_kwargs):
        if data == lp_control.FRAME7_READ:
            receive(_report(0x0B, 0x03, 0, int(frame7_at_query)))
        elif data == clock:
            receive(_report(0x0B, 0x03, 0, 0, opcode=3))

    enhanced_ble.write_gatt_char.reset_mock()
    enhanced_ble.write_gatt_char.side_effect = change_mode
    with (
        patch("custom_components.adjustable_bed.beds.leggett.lp_control.dt_util.now", return_value=now),
        pytest.raises(ServiceValidationError),
    ):
        await hass.services.async_call(
            const.DOMAIN, "set_alarm",
            {"device_id": device, "slot": 3, "enabled": True, "time": "09:30:00", "wake_action": "sleep_1"},
            blocking=True,
        )
    assert _writes(enhanced_ble) == [lp_control.FRAME7_READ, *([clock] if frame7_at_query else [])]


async def test_live_model_and_frame7_reconcile_entity_platforms(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations,
):
    enhanced_ble.read_gatt_char.return_value = bytearray(b"MYBED-80000")
    entry = _entry(hass, version=5, minor_version=14, **{const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_ALWAYS})
    controller = await _setup(hass, entry)
    coordinator = hass.data[const.DOMAIN][entry.entry_id]
    assert coordinator._reconciles_persistent_entities(), entry.data
    assert coordinator._link_ready
    assert coordinator._capability_entity_callbacks
    assert _keys(hass, entry, "cover") == {"back"}
    assert not SLEEP_BUTTONS & _keys(hass, entry, "button")

    changed = next(
        call.args[1] for call in enhanced_ble.start_notify.await_args_list if call.args[0] == lp_control.MODEL_NUMBER
    )
    changed(SimpleNamespace(uuid=lp_control.MODEL_NUMBER), bytearray(b"MYBED-C0200"))
    assert controller.capability_snapshot()["capabilities"] == 0xC0200
    assert entry.data["capabilities"][const.BED_TYPE_LEGGETT_WILINKE]["capabilities"] == 0xC0200
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _keys(hass, entry, "cover") == {"back", "legs"}
    assert "controller_media_player_lp_control_speaker" in _keys(hass, entry, "media_player")

    _receiver(enhanced_ble)(_report(0x0B, 0x03, 0, 1))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _keys(hass, entry, "button") >= SLEEP_BUTTONS

    changed(SimpleNamespace(uuid=lp_control.MODEL_NUMBER), bytearray(b"MYBED-80000"))
    _receiver(enhanced_ble)(_report(0x0B, 0x03, 0, 0))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _keys(hass, entry, "cover") == {"back", "legs"}
    assert f"{ADDRESS}_legs" not in built_unique_ids(hass, entry)
    assert not SLEEP_BUTTONS & _keys(hass, entry, "button")
    assert hass.data[const.DOMAIN][entry.entry_id].controller is controller


async def test_manual_refresh_replaces_the_alarm_table(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations,
):
    entry = _entry(hass)
    registry = er.async_get(hass)
    refresh = registry.async_get_or_create(
        "button", const.DOMAIN, f"{ADDRESS}_lp_control_refresh", config_entry=entry,
    )
    controller = await _setup(hass, entry)
    receive = _receiver(enhanced_ble)
    status = hass.data[const.DOMAIN][entry.entry_id].controller_state
    alarms = {spec.key: spec.state_key for spec in controller.controller_state_sensor_specs}
    receive(
        _report(0x05, 0x01, 1, 0, 8, 0, 0x31, 1),
        _report(0x05, 0x01, 3, 0, 9, 0, 0x31, 1),
    )
    assert status[alarms["lp_control_alarm_1"]] == "08:00"
    assert status[alarms["lp_control_alarm_3"]] == "09:00"

    async def reply(_uuid, data, **_kwargs):
        if data == lp_control.ALARM_READ:
            receive(_report(0x05, 0x01, 3, 0, 9, 30, 0x31, 1))

    enhanced_ble.write_gatt_char.side_effect = reply
    await hass.services.async_call("button", "press", {"entity_id": refresh.entity_id}, blocking=True)
    assert status[alarms["lp_control_alarm_1"]] is None
    assert status[alarms["lp_control_alarm_3"]] == "09:30"


async def test_combined_massage_number_tracks_receiver_zone_levels(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations,
):
    await _setup(hass, _entry(hass))
    receive = _receiver(enhanced_ble)
    assert _state(hass, "number", "massage_intensity").state == "unknown"
    receive(_report(0x02, 0x01, 0x01, 0x02, 0x02, 0x02))
    await hass.async_block_till_done()
    assert float(_state(hass, "number", "massage_intensity").state) == 2
    receive(_report(0x02, 0x01, 0x02, 0x03))
    await hass.async_block_till_done()
    assert _state(hass, "number", "massage_intensity").state == "unknown"
    assert float(_state(hass, "number", "massage_head_intensity").state) == 2
    receive(_report(0x02, 0x01, 0x01, 0x03))
    await hass.async_block_till_done()
    assert float(_state(hass, "number", "massage_intensity").state) == 3


async def test_restoring_both_massage_zones_recomputes_the_combined_number(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations,
):
    entry = _entry(hass, version=5, minor_version=14, **{const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_ALWAYS})
    await _setup(hass, entry)
    receive = _receiver(enhanced_ble)
    changed = next(
        call.args[1] for call in enhanced_ble.start_notify.await_args_list if call.args[0] == lp_control.MODEL_NUMBER
    )
    model = SimpleNamespace(uuid=lp_control.MODEL_NUMBER)

    receive(_report(0x02, 0x01, 1, 2, 2, 2))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert float(_state(hass, "number", "massage_intensity").state) == 2

    changed(model, bytearray(b"MYBED-C1AC1"))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert "massage_intensity" not in _keys(hass, entry, "number")
    receive(_report(0x02, 0x01, 2, 1))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert float(_state(hass, "number", "massage_foot_intensity").state) == 1
    assert "massage_intensity" not in _keys(hass, entry, "number")

    changed(model, bytearray(MODEL.encode()))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _state(hass, "number", "massage_intensity").state == "unknown"


async def test_truncated_models_keep_the_saved_motor_layout(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations,
):
    enhanced_ble.read_gatt_char.return_value = bytearray(b"MYBED-4000")
    entry = _entry(hass, version=5, minor_version=14, capabilities={})
    await _setup(hass, entry)
    assert _keys(hass, entry, "cover") == {"back", "legs"}

    callback = next(
        call.args[1] for call in enhanced_ble.start_notify.await_args_list if call.args[0] == lp_control.MODEL_NUMBER
    )
    callback(SimpleNamespace(uuid=lp_control.MODEL_NUMBER), bytearray(b"MYBED-0000"))
    back = er.async_get(hass).async_get_entity_id("cover", const.DOMAIN, f"{ADDRESS}_back")
    enhanced_ble.write_gatt_char.reset_mock()
    await hass.services.async_call("cover", "open_cover", {"entity_id": back}, blocking=True)
    assert _writes(enhanced_ble) == [bytes.fromhex("6e01002493")]


@pytest.mark.parametrize(("preset", "model"), [
    ("preset_flat", b"MYBED-40001"),
    ("lp_control_sleep_1", b"MYBED-40001"),
    ("lp_control_sleep_1", b"MYBED-C0001"),
])
async def test_presets_without_a_verified_interrupt_do_not_send_a_stop_key(
    hass, mock_coordinator_connected, enhanced_ble, enable_custom_integrations, preset, model,
):
    enhanced_ble.read_gatt_char.return_value = bytearray(model)
    entry = _entry(hass, version=5, minor_version=14, connection_mode=const.CONNECTION_MODE_ALWAYS)
    await _setup(hass, entry)
    _receiver(enhanced_ble)(_report(0x0B, 0x03, 0, 1))
    registry = er.async_get(hass)
    button = registry.async_get_entity_id("button", const.DOMAIN, f"{ADDRESS}_{preset}")
    await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
    stop = registry.async_get_entity_id("button", const.DOMAIN, f"{ADDRESS}_stop")
    enhanced_ble.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call("button", "press", {"entity_id": stop}, blocking=True)
    assert not _writes(enhanced_ble)
