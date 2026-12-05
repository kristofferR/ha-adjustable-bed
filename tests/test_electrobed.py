"""ELECTROBED S3-4 setup, transport admission, motion and preset shortcuts."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.beds.electrobed import ElectrobedController
from custom_components.adjustable_bed.beds.motion_bed.protocol import SOURCE_COMMANDS
from custom_components.adjustable_bed.button import _button_entities_for
from custom_components.adjustable_bed.codec.ff_frame import CHARACTERISTIC_UUID
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import (
    BED_TYPE_COOLBASE,
    BED_TYPE_ELECTROBED,
    BED_TYPE_LINAK,
    BED_TYPE_MOTION_BED,
    CONF_BED_TYPE,
    CONF_CONNECTION_MODE,
    DOMAIN,
    SOLACE_SERVICE_UUID,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.cover import _cover_entities_for
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profile_migration import reconfigure_context
from custom_components.adjustable_bed.services import _async_timed_move
from custom_components.adjustable_bed.setup_questions import GENERIC_FIELDS, setup_profile
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _patch_gate, _settings
from tests.test_detection import _make_service_info
from tests.test_setup_routes import _typed

# ELECTROBED 1.6 S3-4 W11 literals paired with the corresponding Motion Bed W11 callsites.
MOTION = (
    ("back", True, "ffffffff05000000039701", 61),
    ("back", False, "ffffffff0500000004d6c3", 74),
    ("legs", True, "ffffffff05000000065702", 115),
    ("legs", False, "ffffffff050000000796c2", 128),
    ("lift", True, "ffffffff050000000d16c5", 88),
    ("lift", False, "ffffffff050000000e56c4", 101),
)
STOP = bytes.fromhex("ffffffff0500000000d700")


@pytest.fixture
async def receiver(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_ADDRESS: "AA:BB:CC:DD:EE:FF",
            CONF_BED_TYPE: BED_TYPE_ELECTROBED,
            CONF_CONNECTION_MODE: "always",
        },
    )
    entry.add_to_hass(hass)
    char = SimpleNamespace(uuid=CHARACTERISTIC_UUID, handle=7, properties=["write", "notify"])
    client = MagicMock(
        is_connected=True, services=SimpleNamespace(characteristics={7: char}),
        start_notify=AsyncMock(), stop_notify=AsyncMock(), write_gatt_char=AsyncMock(),
    )
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._client = client
    controller = await create_controller(coordinator, BED_TYPE_ELECTROBED, None, client)
    coordinator._controller = controller
    assert isinstance(controller, ElectrobedController)
    return coordinator, controller, client, char


async def test_app_picker_offers_the_fixed_profile_without_unverified_settings(hass, monkeypatch):
    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    after_choice = AsyncMock(return_value={})
    monkeypatch.setattr(flow, "_async_after_app_choice", after_choice)
    result = await flow.async_step_select_app()
    marker = next(marker for marker in result["data_schema"].schema if marker == CONF_BED_TYPE)
    assert result["data_schema"].schema[marker].rows()["ELECTROBED app (S3-4)"] == BED_TYPE_ELECTROBED
    await flow.async_step_select_app({CONF_BED_TYPE: BED_TYPE_ELECTROBED})
    after_choice.assert_awaited_once()
    assert flow._selected_bed_type == BED_TYPE_ELECTROBED
    profile = setup_profile(BED_TYPE_ELECTROBED)
    assert profile is not None
    assert profile.owns.keys() == GENERIC_FIELDS
    assert not profile.questions


def test_shared_advertisements_keep_motion_bed_and_coolbase_discovery():
    motion = detect_bed_type_detailed(
        _make_service_info(name="S3-4", service_uuids=[SOLACE_SERVICE_UUID])
    )
    candidates = (motion.bed_type, *(motion.ambiguous_types or ()))
    assert BED_TYPE_MOTION_BED in candidates
    assert BED_TYPE_ELECTROBED not in candidates
    coolbase = detect_bed_type_detailed(_make_service_info(name="base-i5.S3-4"))
    assert coolbase.bed_type == BED_TYPE_COOLBASE
    generic = detect_bed_type_detailed(
        _make_service_info(name="Unidentified", service_uuids=[SOLACE_SERVICE_UUID])
    )
    assert BED_TYPE_ELECTROBED not in (generic.bed_type, *(generic.ambiguous_types or ()))


@pytest.mark.parametrize(("axis", "up", "literal", "motion_bed_line"), MOTION)
async def test_cover_entry_point_sends_one_frozen_start_and_release(
    hass, receiver, axis, up, literal, motion_bed_line,
):
    coordinator, controller, client, char = receiver
    covers = {cover.entity_description.key: cover for cover in _cover_entities_for(hass, coordinator)}
    assert covers.keys() == {"back", "legs", "lift"}
    assert not controller.supports_massage
    assert not controller.supports_lights
    assert not controller.supports_position_feedback
    cover = covers[axis]
    cover.hass = hass
    cover.async_write_ha_state = MagicMock()
    started = asyncio.Event()
    client.write_gatt_char.side_effect = lambda *_args, **_kwargs: started.set()
    action = cover.async_open_cover if up else cover.async_close_cover
    async with asyncio.timeout(2):
        movement = asyncio.create_task(action())
        await started.wait()
        coordinator.request_command_cancel()
        await movement

    expected = bytes.fromhex(literal)
    assert SOURCE_COMMANDS[f"WeitiaoW11Fragment:{motion_bed_line}"] == expected
    assert all(
        SOURCE_COMMANDS[f"WeitiaoW11Fragment:{line}"] == STOP
        for line in (65, 78, 92, 105, 119, 132)
    )
    assert client.write_gatt_char.await_args_list == [
        call(char, expected, response=True), call(char, STOP, response=True)
    ]


# KuaijieK9Fragment.java:192 sends Flat on touch down.
async def test_flat_sends_one_frame_and_can_be_stopped(hass, receiver):
    coordinator, _, client, char = receiver
    buttons = {button.unique_id: button for button in _button_entities_for(hass, coordinator)}
    flat = buttons[coordinator.entity_unique_id("preset_flat")]
    flat.hass = hass
    frame = bytes.fromhex("ff ff ff ff 05 00 00 00 08 d6 c6")
    await flat.async_press()
    client.write_gatt_char.assert_awaited_once_with(char, frame, response=True)

    stop = buttons[coordinator.entity_unique_id("stop")]
    stop.hass = hass
    await stop.async_press()
    assert client.write_gatt_char.await_args_list == [
        call(char, frame, response=True), call(char, STOP, response=True)
    ]


@pytest.mark.parametrize(
    ("key", "frame"),
    (
        ("electrobed_rise", "ff ff ff ff 05 00 00 00 0d 16 c5"),
        ("electrobed_decline", "ff ff ff ff 05 00 00 00 0e 56 c4"),
    ),
)
@pytest.mark.parametrize("cancel_after", [None, 0.2], ids=["release", "cancel"])
async def test_lift_shortcuts_release_at_timeout_or_on_cancel(hass, receiver, key, frame, cancel_after):
    coordinator, _, client, char = receiver
    shortcut = next(
        button for button in _button_entities_for(hass, coordinator)
        if button.unique_id == coordinator.entity_unique_id(key)
    )
    shortcut.hass = hass
    write_times = []

    async def write(_char, command, **_kwargs):
        write_times.append(asyncio.get_running_loop().time())
        if command != STOP and cancel_after is not None:
            await asyncio.sleep(cancel_after)
            coordinator.request_command_cancel()

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await shortcut.async_press()

    assert client.write_gatt_char.await_args_list == [
        call(char, bytes.fromhex(frame), response=True), call(char, STOP, response=True)
    ]
    assert write_times[1] - write_times[0] == pytest.approx(cancel_after or 1.0)


async def test_timed_move_cancellation_waits_for_write_and_releases_once(receiver):
    coordinator, _, client, char = receiver
    submitted, finish = asyncio.Event(), asyncio.Event()

    async def write(_char, command, **_kwargs):
        if command != STOP:
            submitted.set()
            await finish.wait()

    client.write_gatt_char.side_effect = write
    async with asyncio.timeout(2):
        move = asyncio.create_task(_async_timed_move([(coordinator, "both")], "lift", "up", 1000))
        await submitted.wait()
        move.cancel()
        finish.set()
        with pytest.raises(asyncio.CancelledError):
            await move

    assert client.write_gatt_char.await_args_list == [
        call(char, bytes.fromhex("ffffffff050000000d16c5"), response=True),
        call(char, STOP, response=True),
    ]


@pytest.mark.parametrize(
    ("properties", "response"),
    [(["write"], True), (["write-without-response"], False), (["write", "write-without-response"], False)],
)
async def test_android_write_type_and_notification_only_startup(receiver, properties, response):
    _, controller, client, char = receiver
    char.properties = [*properties, "notify"]
    await controller.async_discover_capabilities()
    await controller.async_on_connect(MagicMock())
    client.write_gatt_char.assert_not_awaited()
    client.start_notify.assert_awaited_once()
    assert client.start_notify.await_args.args[0] is char
    await controller.stop_all()
    client.write_gatt_char.assert_awaited_once_with(char, STOP, response=response)


async def test_failed_subscription_does_not_gate_manual_commands(receiver):
    _, controller, client, char = receiver
    client.start_notify.side_effect = BleakError("CCCD write failed")
    await controller.async_on_connect(MagicMock())
    client.write_gatt_char.assert_not_awaited()
    await controller.stop_all()
    client.write_gatt_char.assert_awaited_once_with(char, STOP, response=True)


@pytest.mark.parametrize("handles", [(), (7,), (7, 8)])
async def test_missing_read_only_or_ambiguous_ffe1_never_writes(receiver, handles):
    _, controller, client, _ = receiver
    client.services.characteristics = {
        handle: SimpleNamespace(
            uuid=CHARACTERISTIC_UUID, handle=handle,
            properties=["write"] if len(handles) == 2 else ["notify"],
        )
        for handle in handles
    }
    with pytest.raises(BedNotConnectedError) as err:
        await controller.async_discover_capabilities()
    assert err.value.translation_key == "electrobed_write_characteristic"
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("write_ack_seconds", [0.4, 1.5])
async def test_timed_move_release_deadline_starts_with_gatt_submission(
    receiver, write_ack_seconds,
):
    coordinator, _, client, _ = receiver
    writes = []

    async def write(_char, command, **_kwargs):
        writes.append((asyncio.get_running_loop().time(), command))
        if command != STOP:
            await asyncio.sleep(write_ack_seconds)

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await _async_timed_move([(coordinator, "both")], "lift", "up", 1000)

    assert [command for _, command in writes] == [
        bytes.fromhex("ffffffff050000000d16c5"), STOP,
    ]
    assert writes[1][0] - writes[0][0] == pytest.approx(max(1.0, write_ack_seconds))


@pytest.mark.parametrize("reconfigure", [False, True])
async def test_live_gatt_mismatch_does_not_save_electrobed(
    hass, enable_custom_integrations, mock_bleak_client, reconfigure,
):
    manager = hass.config_entries.flow
    client = mock_bleak_client
    readonly = SimpleNamespace(uuid=CHARACTERISTIC_UUID, properties=["notify"])
    other = SimpleNamespace(uuid=SOLACE_SERVICE_UUID, properties=["write"])
    service = SimpleNamespace(characteristics=[readonly, other])
    services = MagicMock(characteristics={7: readonly, 8: other})
    services.__iter__.return_value = iter([service])
    client.services = services

    with (
        _patch_gate("hci0", -55),
        patch("homeassistant.components.bluetooth.async_scanner_count", return_value=1),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)),
        patch("custom_components.adjustable_bed.config_flow.discover_services", AsyncMock()),
    ):
        if reconfigure:
            address = "AA:BB:CC:DD:EE:FF"
            entry = MockConfigEntry(
                domain=DOMAIN, title="Existing bed", unique_id=address,
                data={
                    CONF_ADDRESS: address, CONF_NAME: "Existing bed", CONF_BED_TYPE: BED_TYPE_LINAK,
                },
            )
            entry.add_to_hass(hass)
            previous = dict(entry.data)
            result = await manager.async_init(DOMAIN, context=reconfigure_context(entry))
            result = await manager.async_configure(
                result["flow_id"], {CONF_BED_TYPE: BED_TYPE_ELECTROBED},
            )
            result = await _advance_progress(hass, result)
            assert result["step_id"] == "migration_check_failed"
            assert dict(entry.data) == previous
            manager.async_abort(result["flow_id"])
        else:
            result = await _typed(hass, BED_TYPE_ELECTROBED)
            result = await _settings(hass, result, {CONF_NAME: "Bed"})
            result = await _advance_progress(hass, result)
            assert result["type"] is FlowResultType.ABORT
            assert result["reason"] == "electrobed_receiver_mismatch"
            assert not hass.config_entries.async_entries(DOMAIN)

    client.write_gatt_char.assert_not_awaited()
