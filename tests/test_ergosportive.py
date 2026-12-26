"""Selected A100 behavior through native setup, entities, scheduler and paired admission."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from unittest.mock import AsyncMock

import pytest
from bleak.exc import BleakError
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.keeson import ergosportive as bed
from custom_components.adjustable_bed.codec import sleep_assistant as codec
from custom_components.adjustable_bed.profiles import ergosportive as app
from custom_components.adjustable_bed.state_keys import MASSAGE_TIMER_MINUTES, UNDER_BED_LIGHTS_ON
from tests.hold_lease_wire import _tool, virtual_clock

ADDRESS = "AA:BB:CC:DD:01:A0"


def data(variant="remote", controls=None, sensor="old_dsp_normal"):
    return {
        "address": ADDRESS,
        "name": "ErgoSportive",
        const.CONF_BED_TYPE: "ergosportive",
        const.CONF_PROTOCOL_VARIANT: variant,
        const.CONF_PRODUCT_TYPE: sensor,
        app.CONF_CONTROLS: list(app.CONTROLS) if controls is None else controls,
        const.CONF_DISABLE_ANGLE_SENSING: True,
        const.CONF_HAS_MASSAGE: False,
        const.CONF_MOTOR_COUNT: 3,
        const.CONF_MOTOR_PULSE_DELAY_MS: 100,
        const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_IDLE,
    }


def gatt(response=True):
    return _tool().FakeServices(
        {
            "services": {codec.SERVICE: [codec.WRITE, codec.NOTIFY]},
            "properties": {
                codec.WRITE: ["write" if response else "write-without-response"],
                codec.NOTIFY: ["notify"],
            },
        }
    )


async def native(hass, client, variant="remote", controls=None):
    client.services = gatt()
    entry = MockConfigEntry(
        domain=const.DOMAIN, title="ErgoSportive", unique_id=ADDRESS, data=data(variant, controls)
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry, hass.data[const.DOMAIN][entry.entry_id]


async def test_native_setup_selects_sensor_without_asking_for_firmware(hass):
    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
    from custom_components.adjustable_bed.detection import BED_TYPE_DISPLAY_NAMES
    from custom_components.adjustable_bed.profile_id import resolve_profile_id
    from tests.form_helpers import finish_new_bed, form_fields

    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._app_after_device = "manual_entry"
    flow._finish_with_verify = AsyncMock(return_value={"type": "create_entry"})
    await flow.async_step_select_app()
    await flow.async_step_select_app({const.CONF_BED_TYPE: BED_TYPE_DISPLAY_NAMES["ergosportive"]})
    result = await flow.async_step_manual_entry({"address": ADDRESS})
    assert result["step_id"] == "profile_questions"
    assert const.CONF_PROTOCOL_VARIANT not in form_fields(result["data_schema"])
    result = await flow.async_step_profile_questions(
        {
            const.CONF_PRODUCT_TYPE: "old_dsp_normal",
            app.CONF_CONTROLS: ["head", "tilt", "lamp"],
        }
    )
    await finish_new_bed(flow, result)
    saved = flow._finish_with_verify.await_args.args[0]
    assert app.selected(saved).controls == {"head", "tilt", "lamp"}
    assert app.selected(saved).sensor == "old_dsp_normal"
    assert resolve_profile_id(saved) == "ergosportive"


@pytest.mark.parametrize("sensor", app.SENSORS)
def test_only_a_sleep_sensor_keeps_the_connection(sensor):
    # The app's sleep page holds the link while it shows live readings.
    from unittest.mock import MagicMock

    controller = bed.ErgoSportiveController(
        MagicMock(address=ADDRESS), app.selected(data(sensor=sensor))
    )
    assert controller.requires_persistent_connection is (sensor != "remote_only")
    # An unexpected drop reconnects without waiting for a command.
    assert controller.requests_connection_recovery is (sensor != "remote_only")


@pytest.mark.parametrize("variant", app.VARIANTS)
async def test_all_selected_actions_and_sensor_entities(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, variant
):
    entry, coordinator = await native(hass, mock_bleak_client, variant)
    controller = coordinator.controller
    assert isinstance(controller, bed.ErgoSportiveController)
    registry = er.async_get(hass)
    entities = [e for e in registry.entities.values() if e.config_entry_id == entry.entry_id]
    for key in ("heart_rate", "breathing_rate", "bed_presence"):
        entity = next(entity for entity in entities if entity.translation_key == key)
        state = hass.states.get(entity.entity_id)
        assert state is not None and state.attributes["card_section"] == "utility"
    assert not controller.supports_memory_programming
    assert controller.execution.declared == {"hold"}
    assert not controller.supports_single_address_pairing
    with virtual_clock():
        for name, word in app.WORDS.items():
            mock_bleak_client.write_gatt_char.reset_mock()
            if name in controller.held_control_options and name not in app.MEMORY_CONTROLS:
                await hass.services.async_call(
                    const.DOMAIN,
                    "hold_control",
                    {"device_id": entities[0].device_id, "control": name, "duration": 0.2},
                    blocking=True,
                )
                expected = [codec.instruction(word)] * 2
            elif name in ("flat", "zero_g"):
                entity = next(
                    e
                    for e in entities
                    if e.domain == "button" and e.translation_key == f"preset_{name}"
                )
                await hass.services.async_call(
                    "button", "press", {"entity_id": entity.entity_id}, blocking=True
                )
                expected = [codec.instruction(word)]
            else:
                entity = next(
                    e
                    for e in entities
                    if e.domain == "button" and e.unique_id.endswith(f"_ergosportive_{name}")
                )
                await hass.services.async_call(
                    "button", "press", {"entity_id": entity.entity_id}, blocking=True
                )
                expected = [codec.instruction(word)]
            expected.append(codec.instruction(0))
            if variant == "hardware221":
                expected.append(codec.ergosportive_secondary_release())
            assert [
                call.args[1] for call in mock_bleak_client.write_gatt_char.await_args_list
            ] == expected, name
        number = next(e for e in entities if e.translation_key == "ergosportive_brightness")
        mock_bleak_client.write_gatt_char.reset_mock()
        await hass.services.async_call(
            "number", "set_value", {"entity_id": number.entity_id, "value": 13}, blocking=True
        )
        assert [c.args[1] for c in mock_bleak_client.write_gatt_char.await_args_list] == [
            codec.light(13, False),
            codec.instruction(0),
        ]
    sender, receive = mock_bleak_client.start_notify.await_args.args
    frame = bytearray(15)
    frame[0], frame[9], frame[10], frame[12] = 0x8A, 72, 16, 1
    receive(sender, frame)
    await hass.async_block_till_done()
    assert coordinator.controller_state[bed.HEART] == 72
    assert coordinator.controller_state[bed.BREATHING] == 16
    assert coordinator.controller_state[bed.PRESENCE] is True
    frame[14] = 1
    receive(sender, frame)
    assert coordinator.controller_state[bed.HEART] is None
    assert coordinator.controller_state[bed.TWITCH] == 0
    controller.on_disconnect()
    frame[14] = 0
    receive(sender, frame)
    assert coordinator.controller_state[bed.PRESENCE] is None
    assert await hass.config_entries.async_unload(entry.entry_id)


async def connected(
    hass, client, variant="remote", controls=None, response=True, sensor="old_dsp_normal",
):
    from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator

    client.services = gatt(response)
    entry = MockConfigEntry(
        domain=const.DOMAIN, data=data(variant, controls, sensor), title="ErgoSportive",
    )
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._client = client
    controller = bed.ErgoSportiveController(coordinator, app.selected(entry.data))
    coordinator._controller = controller
    await controller.async_discover_capabilities()
    await controller.start_notify()
    return coordinator, controller


@pytest.mark.parametrize("answers", [True, False])
async def test_automatic_connection_queries_firmware_without_waiting_for_the_reply(
    hass, enable_custom_integrations, mock_coordinator_connected, mock_bleak_client, answers
):
    query = asyncio.Event()

    async def write(_characteristic, frame, **_kwargs):
        if frame != codec.ANTI_SNORE_QUERY:
            return
        query.set()
        if answers:
            sender, receive = mock_bleak_client.start_notify.await_args.args
            receive(sender, bytearray.fromhex("8b00000221000001050209"))

    mock_bleak_client.write_gatt_char.side_effect = write
    entry, coordinator = await native(hass, mock_bleak_client, "auto", ["head"])
    try:
        with virtual_clock() as clock:
            assert await coordinator.async_connect()
            async with asyncio.timeout(0.5):
                await query.wait()
            start = clock.now
            await coordinator.async_execute_controller_command(lambda c: c.move_head_up(), pulse_count=1)
            await coordinator.async_stop_command()
        writes = [call.args[1] for call in mock_bleak_client.write_gatt_char.await_args_list]
        assert writes[0] == codec.ANTI_SNORE_QUERY
        assert writes.count(codec.instruction(0)) == 2
        assert writes.count(codec.ergosportive_secondary_release()) == (2 if answers else 0)
        if not answers:
            assert clock.now - start < 1.5
    finally:
        await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(("variant", "firmware", "secondary"), [
    ("auto", None, False),
    ("auto", "8b00000221000001050209", True),
    ("auto", "8b00000220000001050209", False),
    ("auto", "8b00000221000001050208", False),
    ("remote", "8b00000221000001050209", False),
    ("hardware221", "8b00000220000001050208", True),
])
async def test_stop_selects_secondary_release_from_firmware_or_saved_override(
    hass, mock_bleak_client, variant, firmware, secondary,
):
    _, controller = await connected(hass, mock_bleak_client, variant)
    if firmware is not None:
        sender, receive = mock_bleak_client.start_notify.await_args.args
        receive(sender, bytearray.fromhex(firmware))
    with virtual_clock():
        await controller.stop_all()
    assert [call.args[1] for call in mock_bleak_client.write_gatt_char.await_args_list] == [
        codec.instruction(0),
        *([codec.ergosportive_secondary_release()] if secondary else []),
    ]


@pytest.mark.parametrize(("mode", "tag", "side", "old"), [
    ("old_dsp_left", 0, "left", True),
    ("old_dsp_right", 1, "right", True),
    ("old_dsp_double", 0, "right", True),
    ("old_dsp_double", 1, "left", True),
    ("new_dsp_single", 2, None, False),
    ("new_dsp_double", 0, "left", False),
    ("new_dsp_double", 1, "right", False),
])
async def test_live_sensor_layout_decodes_only_its_sleeper(
    hass, mock_bleak_client, caplog, mode, tag, side, old,
):
    coordinator, controller = await connected(hass, mock_bleak_client, sensor=mode)
    sender, receive = mock_bleak_client.start_notify.await_args.args
    frame = bytearray.fromhex("8a000000000000000048101304000000")
    frame[15] = tag
    if mode == "new_dsp_single":
        frame[1], frame[14] = 0x0E, 1
    caplog.set_level("DEBUG", "custom_components.adjustable_bed.beds.base")
    receive(sender, frame)
    # Health data: the debug log keeps only the sample's length.
    assert "16 bytes" in caplog.text and frame.hex() not in caplog.text
    keys = bed.SENSOR_KEYS[side]
    state = coordinator.controller_state
    assert state[keys.heart] == 72
    assert state[keys.breathing] == (16 if old else 19)
    assert state[keys.movement] == int(old)
    assert state[keys.presence] is True
    frame[1], frame[14] = 0, 1
    receive(sender, frame)
    assert state[keys.presence] is False
    assert state[keys.breathing] is None
    if side is not None:
        other = bed.SENSOR_KEYS["right" if side == "left" else "left"]
        assert state.get(other.presence) is None
    controller.on_disconnect()
    assert state[keys.presence] is None


@pytest.mark.parametrize("variant", app.VARIANTS)
async def test_held_memory_service_repeats_slot_and_releases_once(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, variant,
):
    entry, _ = await native(hass, mock_bleak_client, variant, ["position_2"])
    rows = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    memory = next(row for row in rows if row.unique_id.endswith("_ergosportive_position_2"))
    state = hass.states.get(memory.entity_id)
    assert state is not None
    assert state.attributes["hold_start_delay_ms"] == 200
    assert state.attributes["hold_release_delay_ms"] == 0
    assert state.attributes["tap_before_hold"] is True
    mock_bleak_client.write_gatt_char.reset_mock()
    with virtual_clock() as clock:
        sent = []

        async def write(_char, value, **_kwargs):
            sent.append((round(clock.now * 1000), value.hex()))

        mock_bleak_client.write_gatt_char.side_effect = write
        await hass.services.async_call(const.DOMAIN, "goto_preset", {
            "device_id": memory.device_id, "preset": 2, "duration": 0.65,
        }, blocking=True)
    assert sent == [
        (300, "aa03000a00040100400000baf355"),
        (600, "aa03000a00040100400000baf355"),
        (1150, "aa03000a00040100000000faf355"),
    ]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_card_lease_stops_memory_at_release_and_sends_one_neutral(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations,
):
    entry, _ = await native(hass, mock_bleak_client, "hardware221", ["position_2"])
    rows = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    memory = next(row for row in rows if row.unique_id.endswith("_ergosportive_position_2"))
    mock_bleak_client.write_gatt_char.reset_mock()
    with virtual_clock() as clock:
        sent = []

        async def write(_char, value, **_kwargs):
            sent.append((round(clock.now * 1000), value.hex()))

        mock_bleak_client.write_gatt_char.side_effect = write
        await asyncio.sleep(0.2)  # The card waits out the tap decision.
        lease = {"device_id": memory.device_id, "hold_owner": "card", "hold_generation": 1}
        start = asyncio.create_task(hass.services.async_call(
            const.DOMAIN, "hold_control",
            {**lease, "control": "position_2", "duration": 0.75}, blocking=True,
        ))
        await asyncio.sleep(0.45)
        await hass.services.async_call(const.DOMAIN, "stop_all", lease, blocking=True)
        await start
    assert sent == [
        (300, "aa03000a00040100400000baf355"),
        (600, "aa03000a00040100400000baf355"),
        (1150, "aa03000a00040100000000faf355"),
    ]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_remote_reply_updates_and_handled_brightness(
    hass, mock_bleak_client,
):
    coordinator, controller = await connected(hass, mock_bleak_client)
    sender, receive = mock_bleak_client.start_notify.await_args.args
    status = bytearray(22)
    status[:4], status[-2:] = b"\xdd\xee\x00\x01", b"\xee\xdd"
    status[15:17] = b"\x40\x02"
    receive(sender, status)
    state = coordinator.controller_state
    assert state[UNDER_BED_LIGHTS_ON] is True
    assert state[MASSAGE_TIMER_MINUTES] == 20
    reply = bytearray(22)
    reply[:4], reply[-2:] = b"\xdd\xee\x14\x94", b"\xee\xdd"
    reply[19] = 7
    receive(sender, reply)
    assert state.get(bed.BRIGHTNESS) is None

    async def write(_char, value, **_kwargs):
        if value == codec.light(5, False):
            receive(sender, reply)

    mock_bleak_client.write_gatt_char.side_effect = write
    with virtual_clock():
        await controller.set_brightness(5)
    assert state[bed.BRIGHTNESS] == 7
    receive(sender, bytearray.fromhex("8b00000218000001050205"))
    receive(sender, bytearray(
        b'\xdd\xee\x00\xb0{"data":{"BTname":"smart_box","fws":113}}\x00\xee\xdd'
    ))
    status[8:10] = b"\x02\x03"
    status[11:15] = (12000).to_bytes(4, "little")
    receive(sender, status)
    report = controller.protocol_diagnostics["remote_report"]
    assert isinstance(report, dict)
    assert report["massage"] == {
        "head_level": 2, "foot_level": 3, "reported_minutes": 2,
    }
    for hour in range(6):
        receive(sender, bytearray((0x83, 0, 0, hour, 30, 0, 0x10, 2, 1, 0)))
    report = controller.protocol_diagnostics["remote_report"]
    assert isinstance(report, dict)
    assert report["flat_alarm"]["hour"] == 5
    assert [alarm["hour"] for alarm in report["alarms"]] == [0, 1, 2, 3, 4]
    controller.on_disconnect()
    assert state[UNDER_BED_LIGHTS_ON] is None
    assert state[bed.BRIGHTNESS] is None


async def test_report_probes_and_explicit_clock_frames(hass, mock_bleak_client, monkeypatch):
    _, controller = await connected(hass, mock_bleak_client)
    monkeypatch.setattr(
        bed.dt_util, "now", lambda: datetime.fromisoformat("2026-12-05T12:34:56+01:00"),
    )
    with virtual_clock():
        await controller.refresh_report()
        await controller.sync_clock()
    assert [call.args[1] for call in mock_bleak_client.write_gatt_char.await_args_list] == [
        b"AA0100090022E0F7FF1F01DD55", b"AA0100090022E0F7FF1F01DD55",
        b"7102060680", b"610473653D3F46", b"7308141A0C05060C2238D9",
        bytes.fromhex("aa03000a00040100000000faf355"),
    ]


@pytest.mark.parametrize("late_reply", [False, True])
async def test_receiver_clock_reply_stays_on_original_subscription(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations,
    monkeypatch, late_reply,
):
    entry, coordinator = await native(hass, mock_bleak_client)
    controller = coordinator.controller
    assert isinstance(controller, bed.ErgoSportiveController)
    sender, receive = mock_bleak_client.start_notify.await_args.args
    monkeypatch.setattr(
        bed.dt_util, "now", lambda: datetime.fromisoformat("2026-12-05T12:34:56+01:00"),
    )
    frame = bytearray.fromhex("8800000000000000000000")
    mock_bleak_client.write_gatt_char.reset_mock()
    with virtual_clock():
        receive(sender, frame)
        reply = controller._clock_reply
        assert reply is not None
        receive(sender, frame)
        assert controller._clock_reply is reply
        if late_reply:
            controller.on_disconnect()
        await reply
    assert [call.args[1] for call in mock_bleak_client.write_gatt_char.await_args_list] == (
        [] if late_reply else [b"7308141A0C05060C2238D9", codec.instruction(0)]
    )
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("variant", app.VARIANTS)
async def test_cancellation_settles_write_then_cleans_original_link(
    hass, mock_bleak_client, variant
):
    coordinator, controller = await connected(hass, mock_bleak_client, variant)
    entered, proceed = asyncio.Event(), asyncio.Event()
    original = mock_bleak_client.write_gatt_char

    async def write(char, frame, **kwargs):
        if frame == codec.instruction(1):
            entered.set()
            await proceed.wait()

    original.side_effect = write
    with virtual_clock():
        task = asyncio.create_task(controller.hold_control("head_up", 1000))
        await entered.wait()
        task.cancel()
        proceed.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    expected = [codec.instruction(1), codec.instruction(0)]
    if variant == "hardware221":
        expected.append(codec.ergosportive_secondary_release())
    assert [c.args[1] for c in original.await_args_list] == expected


async def test_precancel_subscription_failure_and_replaced_controller_write_nothing(
    hass, mock_bleak_client
):
    coordinator, controller = await connected(hass, mock_bleak_client, controls=["head"])
    coordinator.cancel_command.set()
    with pytest.raises(asyncio.CancelledError):
        await controller.run_action("head_up")
    mock_bleak_client.write_gatt_char.assert_not_awaited()
    coordinator.cancel_command.clear()
    coordinator._controller = None
    with pytest.raises(ConnectionError):
        await controller.run_action("head_up")
    coordinator._controller = controller
    await controller.stop_notify()
    mock_bleak_client.start_notify.side_effect = ConnectionError("subscription failure")
    with pytest.raises(ConnectionError):
        await controller.start_notify()
    with pytest.raises(ConnectionError):
        await controller.run_action("head_up")
    mock_bleak_client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("missing_subscription", [True, False])
async def test_paired_all_target_readiness_before_either_receiver_moves(
    hass, mock_bleak_client, missing_subscription
):
    from copy import deepcopy

    from custom_components.adjustable_bed.paired_coordinator import (
        PairedBedCoordinator,
        PairedSideError,
    )

    first, left = await connected(hass, mock_bleak_client)
    right_client = deepcopy(mock_bleak_client)
    second, right = await connected(hass, right_client)
    first.async_ensure_connected = AsyncMock(return_value=True)
    second.async_ensure_connected = AsyncMock(return_value=True)
    pair_entry = MockConfigEntry(domain=const.DOMAIN, data={const.CONF_PAIR_ID: "a100-pair"})
    pair_entry.add_to_hass(hass)
    pair = PairedBedCoordinator(
        hass,
        pair_entry,
        {const.SIDE_LEFT: first, const.SIDE_RIGHT: second},
        connection_mode=const.PAIR_CONNECTION_MODE_CONCURRENT,
    )
    if missing_subscription:
        right._subscription = None
    else:
        second._controller = None  # queued replacement cannot use the captured old controller
    with virtual_clock(), pytest.raises((PairedSideError, ValueError, ConnectionError)):
        await pair.async_execute_controller_command(
            lambda c: c.hold_control("head_up", 100), side=const.SIDE_BOTH
        )
    mock_bleak_client.write_gatt_char.assert_not_awaited()
    right_client.write_gatt_char.assert_not_awaited()
    await pair.async_shutdown()


@pytest.mark.parametrize("variant", app.VARIANTS)
async def test_exact_release_deadlines_and_discovered_write_property(
    hass, mock_bleak_client, variant
):
    _, controller = await connected(hass, mock_bleak_client, variant, response=False)
    writes = []

    async def record(char, frame, **kwargs):
        writes.append(
            (round(asyncio.get_running_loop().time() * 1000), bytes(frame), kwargs["response"])
        )

    mock_bleak_client.write_gatt_char.side_effect = record
    with virtual_clock():
        start = round(asyncio.get_running_loop().time() * 1000)
        await controller.run_action("flat")
    assert [(time - start, frame, response) for time, frame, response in writes] == [
        (0, codec.instruction(app.WORDS["flat"]), False),
        (500, codec.instruction(0), False),
        *(
            ([(800, codec.ergosportive_secondary_release(), False)])
            if variant == "hardware221"
            else []
        ),
    ]


async def test_gatt_failure_after_dispatch_still_releases_and_stale_callback_is_ignored(
    hass, mock_bleak_client
):
    _, controller = await connected(hass, mock_bleak_client)

    async def fail(char, frame, **kwargs):
        if frame == codec.instruction(1):
            raise ConnectionError("transport may already have delivered the movement")

    mock_bleak_client.write_gatt_char.side_effect = fail
    with virtual_clock(), pytest.raises(ConnectionError):
        await controller.run_action("head_up")
    assert [c.args[1] for c in mock_bleak_client.write_gatt_char.await_args_list] == [
        codec.instruction(1),
        codec.instruction(0),
    ]


async def test_replaced_subscription_during_cleanup_cannot_release_new_session(
    hass, mock_bleak_client
):
    _, controller = await connected(hass, mock_bleak_client)

    async def replace(char, frame, **kwargs):
        if frame == codec.instruction(app.WORDS["flat"]):
            controller._subscription = object()

    mock_bleak_client.write_gatt_char.side_effect = replace
    with virtual_clock():
        await controller.run_action("flat")
    # A changed subscription already present when cleanup begins also means
    # the command no longer owns that session.
    assert [c.args[1] for c in mock_bleak_client.write_gatt_char.await_args_list] == [
        codec.instruction(app.WORDS["flat"])
    ]


@pytest.mark.parametrize("role", ["service", "write", "notify"])
async def test_setup_and_runtime_use_the_same_exact_gatt_tuple(hass, mock_bleak_client, role):
    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow

    _, controller = await connected(hass, mock_bleak_client)
    service = next(iter(mock_bleak_client.services))
    if role == "service":
        service.uuid = "0000ffe0-0000-1000-8000-00805f9b34fb"
    else:
        service.get_characteristic(codec.WRITE if role == "write" else codec.NOTIFY).properties = [
            "read"
        ]
    flow = AdjustableBedConfigFlow()
    flow.hass = hass
    with pytest.raises(ConnectionError):
        flow._migration_endpoint_check(mock_bleak_client, data())
    with pytest.raises(ConnectionError):
        await controller.async_discover_capabilities()
    mock_bleak_client.write_gatt_char.assert_not_awaited()


async def test_queued_profile_change_revokes_old_control_admission(hass, mock_bleak_client):
    coordinator, controller = await connected(hass, mock_bleak_client)
    coordinator.entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        coordinator.entry,
        data={**coordinator.entry.data, const.CONF_PROTOCOL_VARIANT: "hardware221"},
    )
    with pytest.raises(ConnectionError):
        await controller.run_action("flat")
    mock_bleak_client.write_gatt_char.assert_not_awaited()


async def test_secondary_release_keeps_its_own_deadline_when_neutral_delivery_fails(
    hass, mock_bleak_client
):
    _, controller = await connected(hass, mock_bleak_client, "hardware221")
    writes = []

    async def fail_neutral(char, frame, **kwargs):
        writes.append((round(asyncio.get_running_loop().time() * 1000), bytes(frame)))
        if frame == codec.instruction(0):
            await asyncio.sleep(0.1)
            raise ConnectionError("neutral failed after dispatch")

    mock_bleak_client.write_gatt_char.side_effect = fail_neutral
    with virtual_clock():
        start = round(asyncio.get_running_loop().time() * 1000)
        with pytest.raises(ConnectionError):
            await controller.run_action("flat")
    assert [(at - start, frame) for at, frame in writes] == [
        (0, codec.instruction(app.WORDS["flat"])),
        (500, codec.instruction(0)),
        (800, codec.ergosportive_secondary_release()),
    ]


async def _timed(controller, mock_bleak_client, run):
    writes = []

    async def record(char, frame, **kwargs):
        writes.append((round(asyncio.get_running_loop().time() * 1000), bytes(frame)))

    mock_bleak_client.write_gatt_char.side_effect = record
    with virtual_clock():
        start = round(asyncio.get_running_loop().time() * 1000)
        await run()
    return [(time - start, frame) for time, frame in writes]


@pytest.mark.parametrize("variant", app.VARIANTS)
@pytest.mark.parametrize("sleep", [True, False])
async def test_one_key_sleep_and_recovery_follow_the_app_schedule(
    hass, mock_bleak_client, variant, sleep
):
    _, controller = await connected(hass, mock_bleak_client, variant)
    name = "one_key_sleep" if sleep else "one_key_recovery"
    spec = next(s for s in controller.controller_button_specs if s.key == f"ergosportive_{name}")
    assert await _timed(controller, mock_bleak_client, lambda: spec.press_fn(controller)) == [
        *([(0, codec.ergosportive_yoga(7, 15))] if variant == "hardware221" else []),
        (300, b"6405000040000155" if sleep else b"6405000000400155"),
        (1300, codec.instruction(0)),
        (1500, codec.instruction(0)),
    ]


@pytest.mark.parametrize("variant", app.VARIANTS)
@pytest.mark.parametrize(
    ("name", "frame"),
    [
        # DataUtilSec.buildMusicMassage(1), (2) and (4): the picker's three choices.
        ("soundwave_relaxation", b"650A040404040000EE0A000088"),
        ("soundwave_better_sleep", b"650A020202020000EE09000091"),
        ("soundwave_lumbar", b"650A030303030000EE0E000088"),
    ],
)
async def test_soundwave_massage_follows_the_app_schedule(
    hass, mock_bleak_client, variant, name, frame
):
    _, controller = await connected(hass, mock_bleak_client, variant)
    spec = next(s for s in controller.controller_button_specs if s.key == f"ergosportive_{name}")
    assert spec.card.section == "massage"
    assert await _timed(controller, mock_bleak_client, lambda: spec.press_fn(controller)) == [
        (300, frame),
        (800, codec.instruction(0)),
        (1100, codec.instruction(0)),
        *([(1400, codec.ergosportive_secondary_release())] if variant == "hardware221" else []),
    ]


@pytest.mark.parametrize("variant", app.VARIANTS)
async def test_little_swallow_pose_follows_the_yoga_screen(hass, mock_bleak_client, variant):
    _, controller = await connected(hass, mock_bleak_client, variant)
    frames = await _timed(controller, mock_bleak_client, lambda: controller.run_sequence("little_swallow"))
    assert frames == [
        # The report's little_swallow key and Hardware221 (1,50) yoga frames.
        (0, bytes.fromhex("AA03000A00040100000100F9F355")),
        *([(400, bytes.fromhex("AA07000C000405013201000000C6E955"))] if variant == "hardware221" else []),
        (800, codec.instruction(0)),
        (1200, codec.instruction(0)),
    ]


def _control_box_report(name: str | None, version: int | None) -> bytes:
    fields = {"BTname": name, "fws": version, "pad": "x" * 20}
    body = json.dumps({"data": {k: v for k, v in fields.items() if v is not None}}).encode()
    return b"\xdd\xee\x00\xb0" + body + b"\x00\x00\x00"


async def test_all_zone_timer_follows_the_stored_control_box(hass, mock_bleak_client):
    _, controller = await connected(hass, mock_bleak_client, "hardware221")
    # No control box report yet: the app's picker offers head and foot only.
    with pytest.raises(ServiceValidationError):
        controller.validate_massage_timer("all", 10)
    sender, receive = mock_bleak_client.start_notify.await_args.args
    receive(sender, bytearray(_control_box_report("smart_bed", 113)))
    frames = await _timed(
        controller, mock_bleak_client, lambda: controller.set_zone_massage_timer("all", 10)
    )
    timer = b"AA07000F000A00000000000010580200007555"  # 10 minutes, the app's vector
    secondary = codec.ergosportive_secondary_release()
    assert frames == [
        (0, codec.instruction(app.WORDS["massage_all"])),
        (500, codec.instruction(0)),
        (800, secondary),
        (900, timer),
        (1100, timer),
        (1400, secondary),
    ]
    # The app keeps the report in its preferences; a later connection still offers it.
    controller.on_disconnect()
    _, later = await connected(hass, mock_bleak_client, "hardware221")
    later.validate_massage_timer("all", 10)
    # An older box does not offer it.
    receive2 = mock_bleak_client.start_notify.await_args.args[1]
    receive2(sender, bytearray(_control_box_report("other_box", 200)))
    with pytest.raises(ServiceValidationError):
        later.validate_massage_timer("all", 10)


@pytest.mark.parametrize("variant", app.VARIANTS)
async def test_all_zone_timer_keeps_the_firmware_report_across_links(
    hass, mock_bleak_client, variant
):
    _, controller = await connected(hass, mock_bleak_client, variant)
    sender, receive = mock_bleak_client.start_notify.await_args.args
    receive(sender, bytearray(_control_box_report("smart_bed", 113)))
    if variant != "hardware221":
        # A standard release learns Hardware218 from its firmware report.
        with pytest.raises(ServiceValidationError):
            controller.validate_massage_timer("all", 10)
        receive(sender, bytearray.fromhex("8b00000218000001050205"))
    controller.validate_massage_timer("all", 10)
    controller.on_disconnect()
    _, later = await connected(hass, mock_bleak_client, variant)
    later.validate_massage_timer("all", 10)
    # A fresh, older firmware report replaces the kept one, also on later links.
    receive = mock_bleak_client.start_notify.await_args.args[1]
    receive(sender, bytearray.fromhex("8b00000217000001050200"))
    with pytest.raises(ServiceValidationError):
        later.validate_massage_timer("all", 10)
    later.on_disconnect()
    _, last = await connected(hass, mock_bleak_client, variant)
    with pytest.raises(ServiceValidationError):
        last.validate_massage_timer("all", 10)


async def test_box_version_follows_the_apps_rule(hass, mock_bleak_client):
    _, controller = await connected(hass, mock_bleak_client, "hardware221")
    sender, receive = mock_bleak_client.start_notify.await_args.args
    receive(sender, bytearray(_control_box_report("smart_bed", 113)))
    controller.validate_massage_timer("all", 10)
    # A higher version keeps the lower one; a zero replaces it, and the next replaces the zero.
    receive(sender, bytearray(_control_box_report("smart_bed", 120)))
    assert controller._control_box == ("smart_bed", 113)
    # A version-only zero report counts too, as the app applies each field.
    receive(sender, bytearray(_control_box_report(None, 0)))
    with pytest.raises(ServiceValidationError):
        controller.validate_massage_timer("all", 10)
    receive(sender, bytearray(_control_box_report("smart_bed", 113)))
    controller.validate_massage_timer("all", 10)


async def test_a_zero_major_firmware_field_keeps_the_kept_version(hass, mock_bleak_client):
    _, controller = await connected(hass, mock_bleak_client)
    sender, receive = mock_bleak_client.start_notify.await_args.args
    receive(sender, bytearray(_control_box_report("smart_bed", 113)))
    receive(sender, bytearray.fromhex("8b00000218000001050205"))
    controller.validate_massage_timer("all", 10)
    # Bluetooth major byte 0: the app keeps 2.18 and takes only the MCU version.
    receive(sender, bytearray.fromhex("8b00000000000001050206"))
    controller.validate_massage_timer("all", 10)
    assert (controller._stored.bluetooth, controller._stored.mcu) == ("2.18", "2.06")


async def test_a_single_kept_version_uses_the_apps_default_for_the_other(hass, mock_bleak_client):
    # Bluetooth 2.17 with an MCU major byte of 0: the app checks 2.17 against its 1.00 default.
    _, controller = await connected(hass, mock_bleak_client, "hardware221")
    sender, receive = mock_bleak_client.start_notify.await_args.args
    receive(sender, bytearray(_control_box_report("smart_bed", 113)))
    controller.validate_massage_timer("all", 10)
    receive(sender, bytearray.fromhex("8b00000217000001050005"))
    with pytest.raises(ServiceValidationError):
        controller.validate_massage_timer("all", 10)


@pytest.mark.parametrize(("mcu", "running"), [("2.10", False), ("2.05", True)])
async def test_kept_firmware_sets_the_massage_window_before_this_links_report(
    hass, mock_bleak_client, mcu, running
):
    _, controller = await connected(hass, mock_bleak_client, "hardware221")
    controller._stored.mcu = mcu  # an MCU-only report sets the window too
    controller._massage_levels = (2, 3)
    # Three seconds after a report: past the 2.5 s window, inside the 5.5 s one.
    controller._massage_report_at = asyncio.get_running_loop().time() - 3
    assert controller._massaging("all") is running


@pytest.mark.parametrize("variant", app.VARIANTS)
async def test_massage_timer_restarts_the_zone_then_sets_minutes(hass, mock_bleak_client, variant):
    _, controller = await connected(hass, mock_bleak_client, variant)
    timer = b"AA07000F000A00000000000010580200007555"  # 10 minutes, the app's vector
    frames = await _timed(
        controller, mock_bleak_client, lambda: controller.set_zone_massage_timer("head", 10)
    )
    assert frames == [
        (0, codec.instruction(app.WORDS["massage_head_up"])),
        (500, codec.instruction(0)),
        *([(800, codec.ergosportive_secondary_release())] if variant == "hardware221" else []),
        (900, timer),
        (1100, timer),
        *([(1400, codec.ergosportive_secondary_release())] if variant == "hardware221" else []),
    ]


async def test_massage_timer_alone_while_the_zone_runs(hass, mock_bleak_client):
    _, controller = await connected(hass, mock_bleak_client, "hardware221")
    controller._massage_report_at = asyncio.get_running_loop().time()
    controller._massage_levels = (2, 0)
    frames = await _timed(
        controller, mock_bleak_client, lambda: controller.set_zone_massage_timer("head", 30)
    )
    assert frames == [
        (0, codec.ergosportive_massage_timer(30)),
        (300, codec.ergosportive_secondary_release()),
    ]
    with pytest.raises(ServiceValidationError):
        controller.validate_massage_timer("head", 31)


async def test_little_swallow_cut_short_still_releases(hass, mock_bleak_client):
    _, controller = await connected(hass, mock_bleak_client)
    writes = []

    async def record(char, frame, **kwargs):
        writes.append(bytes(frame))
        if frame == codec.instruction(app.LITTLE_SWALLOW):
            controller._coordinator.cancel_command.set()  # A STOP after the pose key.

    mock_bleak_client.write_gatt_char.side_effect = record
    with virtual_clock(), pytest.raises(asyncio.CancelledError):
        await controller.run_sequence("little_swallow")
    assert writes == [codec.instruction(app.LITTLE_SWALLOW), codec.instruction(0)]


async def test_a_failed_neutral_is_sent_again_on_the_original_link(hass, mock_bleak_client):
    _, controller = await connected(hass, mock_bleak_client)
    writes = []

    async def record(char, frame, **kwargs):
        writes.append(bytes(frame))
        if bytes(frame) == codec.instruction(0) and writes.count(codec.instruction(0)) == 1:
            raise BleakError("neutral lost")

    mock_bleak_client.write_gatt_char.side_effect = record
    with virtual_clock(), pytest.raises(BleakError):
        await controller.run_sequence("little_swallow")
    assert writes == [codec.instruction(app.LITTLE_SWALLOW), codec.instruction(0), codec.instruction(0)]


async def test_restart_cut_short_settles_its_secondary_release(hass, mock_bleak_client):
    _, controller = await connected(hass, mock_bleak_client, "hardware221")
    writes = []

    async def record(char, frame, **kwargs):
        writes.append(bytes(frame))
        if bytes(frame) == codec.instruction(0):
            controller._coordinator.cancel_command.set()  # Replaced after the neutral.

    mock_bleak_client.write_gatt_char.side_effect = record
    with virtual_clock(), pytest.raises(asyncio.CancelledError):
        await controller.set_zone_massage_timer("head", 10)
    assert writes == [
        codec.instruction(app.WORDS["massage_head_up"]),
        codec.instruction(0),
        codec.ergosportive_secondary_release(),
    ]


async def test_massage_report_is_forgotten_with_its_connection(hass, mock_bleak_client):
    _, controller = await connected(hass, mock_bleak_client)
    with pytest.raises(ServiceValidationError):
        controller.validate_massage_timer("all", 10)
    controller._massage_report_at, controller._massage_levels = 1.0, (1, 1)
    controller.invalidate_diagnostics()
    assert controller._massage_report_at is None and controller._massage_levels == (0, 0)


async def test_stop_after_a_timer_update_still_sends_its_own_neutral(hass, mock_bleak_client):
    coordinator, controller = await connected(hass, mock_bleak_client, "hardware221")
    controller._massage_report_at = asyncio.get_running_loop().time()
    controller._massage_levels = (2, 0)
    writes = []
    timer_sent = asyncio.Event()

    async def record(char, frame, **kwargs):
        writes.append(bytes(frame))
        if bytes(frame) == codec.ergosportive_massage_timer(10):
            timer_sent.set()

    mock_bleak_client.write_gatt_char.side_effect = record
    with virtual_clock():
        update = asyncio.create_task(coordinator.async_execute_controller_command(
            lambda c: c.set_zone_massage_timer("head", 10)
        ))
        await timer_sent.wait()
        await coordinator.async_stop_command()
        await asyncio.gather(update, return_exceptions=True)
    # The interrupted update owed only its yoga zero; STOP still sends its neutral.
    assert codec.instruction(0) in writes[writes.index(codec.ergosportive_massage_timer(10)):]
