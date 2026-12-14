"""Dr Oz Base v6 signed dispatch, admission and movement on mocked links."""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.components import bluetooth
from homeassistant.const import CONF_ADDRESS
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const
from custom_components.adjustable_bed.beds.malouf.app import MASSAGE_REMAINING_MINUTES
from custom_components.adjustable_bed.beds.malouf.dr_oz import select_link
from custom_components.adjustable_bed.bluetooth_freshness import advertisement_time_marker
from custom_components.adjustable_bed.codec.malouf import TRANSPORTS
from custom_components.adjustable_bed.command_scheduler import (
    _CURRENT_COMMAND_CONTEXT,
    CommandContext,
    CommandKind,
    HoldLease,
)
from custom_components.adjustable_bed.config_flow import _configure_questions
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.paired_coordinator import (
    PairedBedCoordinator,
    PairedSideError,
)
from custom_components.adjustable_bed.pairing import build_pair_entry_data, effective_child_data
from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_ON
from tests.hold_lease_wire import _tool, leased_hold, virtual_clock
from tests.malouf_vectors import DR_OZ_P3_ROWS, DR_OZ_ROWS
from tests.test_config_flow import _fresh_gate
from tests.test_malouf_family_flow import ADDRESS, setup_flow
from tests.test_sleepys_family_flow import entry_for, finish_check, reconfigure
from tests.test_vibradorm_family_flow import bluetooth_patches

SOURCE = "dr-oz-test-source"
OTHER_ADDRESS = "11:22:33:44:55:77"
P1 = TRANSPORTS["richmat_framed"]
P2 = TRANSPORTS["richmat_single"]
P3 = TRANSPORTS["okin_legacy"]
NAME = bytes.fromhex("05095152524d")
OKIN_NAME = b"\x05\x09OKIN"
FEE9 = bytes.fromhex("0303e9fe")
UART = bytes.fromhex("11079ecadc240ee5a9e093f3a3b50100406e")
STOP = {"p1": "6e01006edd", "p2": "6e"}
MOVEMENT = {
    "headUp": "move_back_up", "headDown": "move_back_down",
    "footUp": "move_legs_up", "footDown": "move_legs_down",
    "headTiltUp": "move_tilt_up", "headTiltDown": "move_tilt_down",
    "lumbarUp": "move_lumbar_up", "lumbarDown": "move_lumbar_down",
}
ACTIONS = {
    "Lounge": "preset_lounge", "lounge": "preset_lounge",
    "Oz Anti Snore": "preset_anti_snore", "antiSnore": "preset_anti_snore",
    "Oz Spine Relief": "preset_zero_g", "zeroG": "preset_zero_g",
    "TV": "preset_tv", "tvRead": "preset_tv",
    "allFlat": "preset_flat", "stopDriver": "stop_all", "lightSwitch": "lights_toggle",
    "massageFoot": "massage_foot_toggle", "massageHead": "massage_head_toggle",
    "massageOff": "massage_off", "massageWave": "massage_mode_step",
    **MOVEMENT,
}


def selection(address=ADDRESS, model="GoodLifePremierBase"):
    return {
        CONF_ADDRESS: address,
        const.CONF_BED_TYPE: const.BED_TYPE_MALOUF_APP,
        const.CONF_MALOUF_APP_PROFILE: const.APP_PROFILE_DR_OZ,
        const.CONF_DR_OZ_RECEIVER: address,
        const.CONF_MALOUF_APP_MODEL: model,
    }


def receiver(route, *, address=ADDRESS, with_modern=True, with_notify=True):
    services = {P2.command_service: [P2.command_characteristic]}
    properties = {"*": ["write"]}
    if route == "p1":
        services[P1.command_service] = [P1.command_characteristic] if with_modern else []
    if route == "p3":
        services[P3.command_service] = [P3.command_characteristic]
        if with_notify:
            services[P3.notify_service] = [P3.notify_characteristic]
            properties[P3.notify_characteristic] = ["notify"]
    gatt = _tool().FakeServices({"services": services, "properties": properties})
    return SimpleNamespace(
        address=address, is_connected=True, services=gatt, write_gatt_char=AsyncMock(),
        start_notify=AsyncMock(), stop_notify=AsyncMock(),
        _connected_scanner=SimpleNamespace(source=SOURCE),
    )


def advertisement(raw=NAME + FEE9, *, address=ADDRESS, **overrides):
    return SimpleNamespace(**{
        "address": address, "raw": raw, "source": SOURCE,
        "connectable": True, "time": advertisement_time_marker(), "rssi": -55,
        "name": "QRRM", "device": SimpleNamespace(name="QRRM"), "manufacturer_data": {},
        **overrides,
    })


def advertisement_scanner(info):
    address = info.address
    snapshot = SimpleNamespace(
        discovered_device_advertisement_datas={
            address: (SimpleNamespace(address=address), SimpleNamespace(rssi=info.rssi)),
        },
        discovered_device_timestamps={address: info.time},
        discovered_device_raw={address: info.raw},
    )
    return SimpleNamespace(
        source=info.source, connectable=info.connectable,
        serialize_discovered_devices=lambda: snapshot,
    )


async def connected(client, data=None, *, activate=True, raw=NAME + FEE9):
    data = data if data is not None else selection(client.address)
    coordinator = _tool().Coordinator(const.BED_TYPE_MALOUF_APP, None, data)
    coordinator.address = client.address
    coordinator.client = client
    coordinator.motor_pulse_count = 1
    with patch.object(
        bluetooth, "async_scanner_by_source",
        return_value=advertisement_scanner(advertisement(raw, address=client.address)),
    ):
        controller = await create_controller(
            coordinator, const.BED_TYPE_MALOUF_APP, None, client
        )
        await controller.async_discover_capabilities()
    coordinator.connection_generation += 1
    if activate:
        await controller.async_on_connect(
            SimpleNamespace(async_start_notify=controller.start_notify)
        )
    return coordinator, controller


@pytest.mark.parametrize("route", ("p1", "p2"))
@pytest.mark.parametrize(("token", "p1", "p2"), DR_OZ_ROWS)
async def test_signed_rows_through_the_factory_and_controller(route, token, p1, p2):
    client = receiver(route)
    _, controller = await connected(client)
    with virtual_clock():
        if token in ACTIONS:
            await getattr(controller, ACTIONS[token])()
        else:
            await controller.set_massage_timer(int(token.removeprefix("massage")))
    expected = (p1 if route == "p1" else p2).split()
    if token in MOVEMENT:
        expected.append(STOP[route])
    calls = client.write_gatt_char.await_args_list
    assert [call.args[1].hex() for call in calls] == expected
    spec = P1 if route == "p1" else P2
    writer = client.services.get_characteristic(spec.command_characteristic)
    assert all(call.args[0] is writer and call.kwargs == {"response": True} for call in calls)


@pytest.mark.parametrize(("token", "frame", "preset"), DR_OZ_P3_ROWS)
async def test_p3_signed_rows(token, frame, preset):
    client = receiver("p3")
    _, controller = await connected(client, raw=OKIN_NAME + FEE9)
    with virtual_clock():
        await getattr(controller, ACTIONS[token])()
    frames = [frame] * (3 if preset else 1)
    if preset or token in MOVEMENT:
        frames.append("e6fe16000000000005")
    writer = client.services.get_characteristic(P3.command_characteristic)
    calls = client.write_gatt_char.await_args_list
    assert [call.args[1].hex() for call in calls] == frames
    assert all(call.args[0] is writer and call.kwargs == {"response": True} for call in calls)


async def test_p3_without_optional_notification_keeps_controls():
    client = receiver("p3", with_notify=False)
    _, controller = await connected(client, raw=FEE9)
    assert controller.transport == "okin_legacy"
    assert controller.supports_light_toggle_control
    assert not controller.requires_notification_channel
    assert not controller.supports_light_state_feedback
    assert not controller.controller_state_sensor_specs
    assert not controller.supports_massage_off_control
    assert not controller.supports_massage_toggle_control
    assert not controller.supports_massage_timer
    assert not controller.supports_clock_sync
    client.start_notify.assert_not_awaited()


async def test_p3_feedback_is_bound_to_the_link_and_accepts_only_signed_lengths():
    client = receiver("p3")
    coordinator, controller = await connected(client, raw=OKIN_NAME)
    rx = client.services.get_characteristic(P3.notify_characteristic)
    target, notify = client.start_notify.await_args.args
    assert target is rx
    assert controller.supports_light_state_feedback
    assert controller.exposes_light_toggle_with_feedback
    assert controller.controller_state_sensor_specs

    with patch.object(coordinator, "handle_controller_state_updates") as update:
        notify(rx, bytearray(10))
        update.assert_not_called()
        notify(rx, bytearray.fromhex("00" * 13 + "802200"))
        update.assert_called_once_with(MASSAGE_REMAINING_MINUTES(20), UNDER_BED_LIGHTS_ON(True))
        notify(rx, bytearray.fromhex("00" * 19 + "03"))
        assert update.call_args.args == (
            MASSAGE_REMAINING_MINUTES(30), UNDER_BED_LIGHTS_ON(False)
        )
        await controller.stop_notify()
        client.stop_notify.assert_awaited_once_with(rx)
        update.reset_mock()
        notify(rx, bytearray(16))
        update.assert_not_called()
    with patch.object(coordinator, "handle_controller_state_update") as clear:
        controller.on_disconnect()
        assert clear.call_args_list == [
            ((UNDER_BED_LIGHTS_ON, None), {}),
            ((MASSAGE_REMAINING_MINUTES, None), {}),
        ]
    assert controller.supports_light_state_feedback
    assert controller.controller_state_sensor_specs
    assert not controller.supports_massage_timer


@pytest.mark.parametrize(
    ("model", "motors", "extras"),
    [
        ("GoodLifeBase", ("back", "legs"), False),
        ("GoodLifeProBase", ("back", "legs"), True),
        ("GoodLifePremierBase", ("back", "legs", "tilt", "lumbar"), True),
    ],
)
async def test_model_gates_with_no_all_or_unproven_features(model, motors, extras):
    client = receiver("p1")
    _, controller = await connected(client, selection(model=model))
    assert tuple(spec.key for spec in controller.motor_control_specs) == motors
    assert controller.supports_light_toggle_control is extras
    assert controller.supports_massage_timer is extras
    assert controller.supports_massage_off_control is extras
    assert not controller.supports_clock_sync
    assert not controller.requires_notification_channel
    assert not controller.supports_light_state_feedback
    assert not controller.supports_single_address_pairing
    assert controller.memory_slot_count == 0
    assert not controller.supports_simultaneous_movement
    with pytest.raises(ValueError):
        await controller.move_simultaneously("back", True, "legs", True)
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    ("packet", "error"),
    [
        (NAME + FEE9, None), (NAME + UART, None),
        (bytes.fromhex("05097172726d") + FEE9, "dr_oz_advertisement"),
        (b"\x09\x09OKINQRRM" + FEE9, None),
        (OKIN_NAME + FEE9, "dr_oz_gatt"),
        (NAME, "dr_oz_advertisement"), (FEE9, "dr_oz_gatt"),
        (None, "dr_oz_advertisement"),
    ],
)
def test_same_packet_evidence_ignores_display_aliases(hass, packet, error):
    client = receiver("p1")
    info = advertisement(
        packet, service_uuids=[P1.command_service],
        advertisement=SimpleNamespace(
            local_name="QRRM", service_uuids=[P1.command_service], platform_data=("cached BlueZ",),
        ),
    )
    with patch.object(bluetooth, "async_scanner_by_source", return_value=advertisement_scanner(info)):
        if error:
            with pytest.raises(BedNotConnectedError) as exc:
                select_link(hass, client, ADDRESS, selection())
            assert exc.value.translation_key == error
        else:
            assert select_link(hass, client, ADDRESS, selection()).transport == "richmat_framed"


@pytest.mark.parametrize("fault", ("missing", "wrong_property", "duplicate_service", "duplicate_writer"))
def test_modern_presence_never_falls_back(hass, fault):
    client = receiver("p1", with_modern=fault != "missing")
    modern = client.services.get_service(P1.command_service)
    if fault == "wrong_property":
        modern.characteristics[0].properties = ["write-without-response"]
    if fault == "duplicate_service":
        client.services._services.append(modern)
    if fault == "duplicate_writer":
        modern.characteristics.append(modern.characteristics[0])
    info = advertisement(NAME + UART)
    with (
        patch.object(bluetooth, "async_scanner_by_source", return_value=advertisement_scanner(info)),
        pytest.raises(BedNotConnectedError) as exc,
    ):
        select_link(hass, client, ADDRESS, selection())
    assert exc.value.translation_key == "dr_oz_gatt"


@pytest.mark.parametrize(
    ("key", "value"),
    [
        (const.CONF_DR_OZ_RECEIVER, OTHER_ADDRESS), (const.CONF_DR_OZ_RECEIVER, None),
        (const.CONF_MALOUF_APP_MODEL, "S755"), (const.CONF_MALOUF_APP_PROFILE, "lucid"),
    ],
)
def test_admission_requires_an_explicit_model_and_address(hass, key, value):
    with pytest.raises(BedNotConnectedError) as exc:
        select_link(hass, receiver("p1"), ADDRESS, {**selection(), key: value})
    assert exc.value.translation_key == "dr_oz_selection"


def test_configure_leaves_the_verified_model_and_address_to_reconfigure():
    assert _configure_questions(selection()) is None


async def test_profile_questions_bind_the_address_and_require_a_probe(hass):
    flow = setup_flow(hass, const.BED_TYPE_MALOUF_APP)
    form = await flow.async_step_malouf_family({"choice": const.APP_PROFILE_DR_OZ})
    schema = form["data_schema"].schema
    assert {key.schema for key in schema} == {const.CONF_MALOUF_APP_MODEL, const.CONF_DR_OZ_RECEIVER}
    answers = selection()
    answers[const.CONF_DR_OZ_RECEIVER] = OTHER_ADDRESS
    failure = await flow.async_step_profile_questions(answers)
    assert failure["errors"] == {const.CONF_DR_OZ_RECEIVER: "dr_oz_confirm_receiver"}
    with patch.object(flow, "async_step_setup_progress", new=AsyncMock()) as probe:
        await flow.async_step_profile_questions(selection())
        probe.assert_awaited_once()
    client = receiver("p1")
    with patch.object(
        bluetooth, "async_scanner_by_source", return_value=advertisement_scanner(advertisement())
    ):
        check = flow._migration_probe_check()
        assert check is not None
        check(client)
        client.services.get_service(P1.command_service).characteristics.clear()
        with pytest.raises(BedNotConnectedError):
            check(client)
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("modern_writer", (True, False))
async def test_reconfigure_requires_the_confirmed_live_writer(hass, enable_custom_integrations, modern_writer):
    entry = entry_for(hass, {const.CONF_BED_TYPE: const.BED_TYPE_MALOUF_NEW_OKIN})
    client = receiver("p1", with_modern=modern_writer)
    client.disconnect = AsyncMock(side_effect=lambda: setattr(client, "is_connected", False))
    original = dict(entry.data)
    manager = hass.config_entries.flow
    with ExitStack() as stack:
        connect = bluetooth_patches(stack, client)
        stack.enter_context(patch.object(
            bluetooth, "async_scanner_by_source",
            return_value=advertisement_scanner(advertisement()),
        ))
        result = await reconfigure(hass, entry)
        result = await manager.async_configure(result["flow_id"], {"choice": const.APP_PROFILE_DR_OZ})
        result = await manager.async_configure(result["flow_id"], {
            const.CONF_MALOUF_APP_MODEL: "GoodLifeProBase", const.CONF_DR_OZ_RECEIVER: ADDRESS,
        })
        result = await finish_check(hass, result)
        assert connect.await_args.kwargs["use_services_cache"] is False
        assert entry.data == original
        if not modern_writer:
            assert result["step_id"] == "migration_check_failed"
        else:
            assert result["step_id"] == "migration_confirm"
            result = await manager.async_configure(result["flow_id"], {"action": "apply"})
            assert result["reason"] == "migration_applied"
            assert entry.data[const.CONF_PROFILE_ID] == "malouf_app@dr_oz"
            assert entry.data[const.CONF_DR_OZ_RECEIVER] == ADDRESS
    client.write_gatt_char.assert_not_awaited()


async def test_native_children_keep_independent_confirmation_model_and_selector():
    left = selection(model="GoodLifeBase")
    right = selection(OTHER_ADDRESS)
    parent = build_pair_entry_data(left, right, name="Dr Oz pair")
    # A shared parent setting cannot replace the other side's receiver association.
    overlay = {const.CONF_DR_OZ_RECEIVER: OTHER_ADDRESS, const.CONF_MALOUF_APP_MODEL: "S755"}
    for side, data in (("left", left), ("right", right)):
        entry = effective_child_data(parent, side, overlay)
        assert entry[const.CONF_DR_OZ_RECEIVER] == data[CONF_ADDRESS]
        client = receiver("p1", address=data[CONF_ADDRESS])
        _, controller = await connected(client, entry)
        assert controller.model == data[const.CONF_MALOUF_APP_MODEL]
        await controller.preset_zero_g()
        assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == ["6e010045b4"]


@pytest.mark.parametrize("route", ("p1", "p2"))
async def test_lease_and_release_cadence(route):
    async def move(controller):
        spec = controller.motor_control_specs[0]
        await spec.timed_move_fn(controller, True, 350)

    wire = await leased_hold(f"dr_oz:{route}", move, end_after_s=0.39, end="expire")
    assert [frame.at_ms for frame in wire.held] == [0, 150, 300]
    assert [(frame.at_ms, frame.data.hex()) for frame in wire.after] == [(540, STOP[route])]


async def test_acknowledged_toggle_does_not_require_a_followup_link():
    client = receiver("p2")
    _, controller = await connected(client)
    client.write_gatt_char.side_effect = lambda *_args, **_kwargs: controller.on_disconnect()
    await controller.lights_toggle()
    assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == ["3c"]


async def test_disconnect_during_okin_light_toggle_does_not_republish_stale_state():
    client = receiver("p3")
    client._recorder = SimpleNamespace(publish=Mock())
    coordinator, controller = await connected(client, raw=OKIN_NAME)
    rx = client.services.get_characteristic(P3.notify_characteristic)
    _, notify = client.start_notify.await_args.args
    frame = bytearray(16)
    frame[13] = 0x40
    notify(rx, frame)
    assert controller._light_status == 1

    client.write_gatt_char.side_effect = lambda *_args, **_kwargs: controller.on_disconnect()
    with (
        patch.object(coordinator, "handle_controller_state_update") as single_update,
        patch.object(coordinator, "handle_controller_state_updates") as batch_update,
    ):
        await controller.lights_toggle()

    assert controller._light_status is None
    assert [c.args for c in single_update.call_args_list] == [
        (UNDER_BED_LIGHTS_ON, None),
        ("massage_remaining_minutes", None),
    ]
    batch_update.assert_not_called()


@pytest.mark.parametrize("operation", ("move_back_up", "preset_flat"))
async def test_link_change_never_retargets_original_cleanup(operation):
    client = receiver("p2")
    new_client = receiver("p1")
    coordinator, controller = await connected(client)

    async def replace_link(*_args, **_kwargs):
        coordinator.client = new_client
        coordinator.connection_generation += 1

    client.write_gatt_char.side_effect = replace_link
    with virtual_clock(), pytest.raises(BedNotConnectedError):
        await getattr(controller, operation)()
    client.write_gatt_char.assert_awaited_once()
    new_client.write_gatt_char.assert_not_awaited()


async def test_bluez_busy_retry_rechecks_the_hold_deadline():
    from bleak.backends.bluezdbus import defs
    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
    from dbus_fast import Message, MessageType

    client = receiver("p1")
    tx = client.services.get_characteristic(P1.command_characteristic)
    tx.obj = ("/org/bluez/hci0/dev_bed/service01/char02", {})
    backend = object.__new__(BleakClientBlueZDBus)
    client._backend = backend
    busy = Message(message_type=MessageType.ERROR, reply_serial=1, error_name=defs.BLUEZ_ERROR_IN_PROGRESS)
    ack = Message(message_type=MessageType.METHOD_RETURN, reply_serial=1)
    backend._bus = SimpleNamespace(call=AsyncMock(side_effect=(busy, ack)))
    coord, controller = await connected(client)
    context = CommandContext(
        coord.command_scheduler.token, coord.cancel_command, 0, "lease", CommandKind.HOLD, None,
        frozenset({"*"}), lease=HoldLease(owner="card", generation=1, action="up", duration_s=1),
    )
    with virtual_clock():
        context.hold_deadline = asyncio.get_running_loop().time() + 0.005
        token = _CURRENT_COMMAND_CONTEXT.set(context)
        try:
            await controller.move_back_up()
        finally:
            _CURRENT_COMMAND_CONTEXT.reset(token)
    frames = [bytes(call.args[0].body[0]).hex() for call in backend._bus.call.await_args_list]
    assert frames == ["6e01002493", STOP["p1"]]
    assert context.frames_written == 0
    assert context.frames_skipped == 1
    assert context.cleanup_stop_sent


@pytest.mark.parametrize("link_change", ("none", "replace_after_stop", "disconnect_before_stop"))
@pytest.mark.parametrize("cover_stop", (False, True))
@pytest.mark.parametrize("route", ("p1", "p2"))
@pytest.mark.parametrize("leased", (False, True))
async def test_coordinator_stop_stays_with_interrupted_motion(
    hass, mock_coordinator_connected, mock_establish_connection, link_change, cover_stop, route, leased
):
    entry = MockConfigEntry(domain=const.DOMAIN, data=selection())
    entry.add_to_hass(hass)
    client = receiver(route)
    client.disconnect = AsyncMock(side_effect=lambda: setattr(client, "is_connected", False))
    replacement = receiver("p2")
    replacement.disconnect = AsyncMock(side_effect=lambda: setattr(replacement, "is_connected", False))
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = client
    coordinator = AdjustableBedCoordinator(hass, entry)
    first_submitted, respond = asyncio.Event(), asyncio.Event()
    frames = []

    async def write(_characteristic, data, *, response):
        assert response
        frames.append(data.hex())
        if len(frames) == 1:
            first_submitted.set()
            await respond.wait()

    client.write_gatt_char.side_effect = write
    try:
        with patch.object(
            bluetooth, "async_scanner_by_source",
            return_value=advertisement_scanner(advertisement()),
        ):
            assert await coordinator.async_connect()
            assert mock_establish_connection.await_args.kwargs["use_services_cache"] is False
        with virtual_clock():
            active = asyncio.create_task(coordinator.async_execute_controller_command(
                lambda controller: controller.move_back_up(), resource="motor:back",
                lease=HoldLease("card", 1, "head_up", 1) if leased else None,
            ))
            await first_submitted.wait()
            controller = coordinator.controller
            assert controller is not None
            spec = controller.motor_control_specs[0]
            assert spec.stop_scope == "side"
            if link_change == "disconnect_before_stop":
                client.is_connected = False
                mock_establish_connection.return_value = replacement
                coordinator._on_disconnect(client)
                assert coordinator.controller is None
            if cover_stop:
                stop = asyncio.create_task(coordinator.async_stop_motor(
                    spec.stop_fn, "motor:*", stream_member=False,
                ))
                await asyncio.sleep(0)
            else:
                stop = coordinator.admit_stop_command()
            if link_change == "replace_after_stop":
                coordinator._client = replacement
                coordinator._position_connection_generation += 1
            respond.set()
            _, outcome = await asyncio.gather(active, stop, return_exceptions=True)
        motion = "6e01002493" if route == "p1" else "24"
        if link_change != "none":
            assert isinstance(outcome, BedNotConnectedError)
            assert frames == [motion]
        else:
            assert outcome is None
            assert frames == [motion, STOP[route]]
        assert mock_establish_connection.await_count == 1
        replacement.write_gatt_char.assert_not_awaited()
    finally:
        respond.set()
        await coordinator.async_shutdown()


@pytest.mark.parametrize("fault", ("stale", "future", "invalid_signal", "wrong_source", "not_connectable"))
def test_raw_packet_evidence_has_its_own_freshness_and_source(hass, fault):
    overrides = {
        "stale": {"time": advertisement_time_marker() - 100},
        "future": {"time": advertisement_time_marker() + 100},
        "invalid_signal": {"rssi": -127},
        "wrong_source": {"source": "other"},
        "not_connectable": {"connectable": False},
    }
    info = advertisement(**overrides[fault])
    with (
        patch.object(bluetooth, "async_scanner_by_source", return_value=advertisement_scanner(info)) as history,
        pytest.raises(BedNotConnectedError) as exc,
    ):
        select_link(hass, receiver("p1"), ADDRESS, selection())
    history.assert_called_once_with(hass, SOURCE)
    assert exc.value.translation_key == "dr_oz_advertisement"


@pytest.mark.parametrize("phase", ("setup", "runtime"))
@pytest.mark.parametrize(
    "qualification", ("fresh", "okin", "cached_writer_only", "rerouted", "rssi_only", "merged", "management"),
)
async def test_admission_and_fresh_gatt_through_setup_and_runtime(
    hass, mock_coordinator_connected, mock_async_ble_device_from_address,
    mock_establish_connection, monkeypatch, phase, qualification,
):
    from aioesphomeapi import BluetoothProxyFeature
    from bleak_esphome.backend.client import ESPHomeClient
    from habluetooth.client_mgmt import HaMgmtClient

    entry = MockConfigEntry(domain=const.DOMAIN, data=selection())
    entry.add_to_hass(hass)
    target = AdjustableBedCoordinator(hass, entry)
    target._max_retries = 1
    route = "p3" if qualification == "okin" else "p1"
    initial = receiver(route)
    fresh = receiver(route, with_modern=qualification != "cached_writer_only")
    if qualification == "rerouted":
        fresh._connected_scanner.source = "other"
    for client in (initial, fresh):
        client._backend = Mock(spec=ESPHomeClient)
        client._backend._feature_flags = (
            BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING
        )
        client.clear_cache = AsyncMock(return_value=True)

        async def close(client=client):
            client.is_connected = False

        client.disconnect = AsyncMock(side_effect=close)
    if qualification == "management":
        initial._backend = Mock(spec=HaMgmtClient)
    info = advertisement(OKIN_NAME + FEE9 if route == "p3" else NAME + FEE9)
    if qualification in {"rssi_only", "merged"}:
        info.raw = None if qualification == "rssi_only" else FEE9
        info.service_uuids = [P1.command_service]
        info.advertisement = SimpleNamespace(
            local_name="QRRM", service_uuids=info.service_uuids, platform_data=("cached BlueZ",),
        )
    monkeypatch.setattr(bluetooth, "async_last_service_info", lambda *_a, **_kw: info)
    monkeypatch.setattr(bluetooth, "async_scanner_by_source", lambda _hass, _source: advertisement_scanner(info))
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    mock_async_ble_device_from_address.return_value.details = {"source": SOURCE}
    mock_establish_connection.side_effect = (
        [initial] if qualification == "management" else [initial, fresh]
    )
    errors = {
        "rssi_only": "dr_oz_advertisement", "merged": "dr_oz_gatt",
        "management": "dr_oz_backend", "cached_writer_only": "dr_oz_gatt",
        "rerouted": "fresh_gatt_proxy_cache",
    }
    try:
        if phase == "setup":
            flow = config_flow.AdjustableBedConfigFlow()
            flow.hass = hass
            flow._pending_entry = selection()
            evidence, device = _fresh_gate(SOURCE, -55)
            monkeypatch.setattr(config_flow, "async_gate_connection", lambda *_a, **_kw: (evidence, device))
            monkeypatch.setattr("bleak_retry_connector.establish_connection", mock_establish_connection)
            report = await flow._probe_capabilities(
                ADDRESS, "auto", const.BED_TYPE_MALOUF_APP,
                migration_check=flow._migration_probe_check(), require_fresh_gatt=True,
            )
            assert report.connected is (qualification in {"fresh", "okin"})
            assert report.dr_oz_error == errors.get(qualification)
            if qualification in {"rssi_only", "management"}:
                assert "ESPHome Bluetooth proxy" in await flow._dr_oz_probe_error(report)
        else:
            assert await target.async_connect() is (qualification in {"fresh", "okin"})
            if qualification in {"fresh", "okin"}:
                await target.async_execute_controller_command(lambda controller: controller.preset_tv())
                expected = ["6e010058c7"] if route == "p1" else [
                    "e6fe160040000000c5", "e6fe160040000000c5", "e6fe160040000000c5", "e6fe16000000000005",
                ]
                assert [call.args[1].hex() for call in fresh.write_gatt_char.await_args_list] == expected
            else:
                fresh.write_gatt_char.assert_not_awaited()
                if qualification in {"rssi_only", "management"}:
                    assert target._not_connected_error().translation_key == errors[qualification]
        initial.write_gatt_char.assert_not_awaited()
        assert initial.clear_cache.await_count == (0 if qualification == "management" else 1)
        assert all(not call.kwargs["use_services_cache"] for call in mock_establish_connection.await_args_list)
    finally:
        await target.async_shutdown()


@pytest.mark.parametrize("before_activation", (False, True))
async def test_backend_change_after_qualification_cannot_write(before_activation):
    from habluetooth.client_mgmt import HaMgmtClient

    client = receiver("p1")
    _, controller = await connected(client, activate=not before_activation)
    client._backend = Mock(spec=HaMgmtClient)
    if before_activation:
        with pytest.raises(BedNotConnectedError):
            await controller.async_on_connect(None)
    with pytest.raises(BedNotConnectedError):
        await controller.preset_tv()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("latest", ("qualified", "name_only", "service_only", "rssi_only", "stale"))
async def test_qualification_uses_the_connected_scanner_latest_record(hass, monkeypatch, latest):
    from habluetooth import BaseHaRemoteScanner, central_manager
    from habluetooth.manager import BluetoothManager
    from homeassistant.components.bluetooth import api
    from homeassistant.components.bluetooth.const import DATA_MANAGER

    manager = BluetoothManager()
    monkeypatch.setattr(central_manager.CentralBluetoothManager, "manager", manager)
    hass.data[DATA_MANAGER] = manager
    monkeypatch.setattr(bluetooth, "async_scanner_by_source", api.async_scanner_by_source)
    monkeypatch.setattr(bluetooth, "async_last_service_info", api.async_last_service_info)
    connected_proxy = BaseHaRemoteScanner(SOURCE, SOURCE, connectable=True)
    stronger = BaseHaRemoteScanner("stronger", "stronger", connectable=True)
    unregister_stronger = manager.async_register_scanner(stronger)
    unregister_proxy = manager.async_register_scanner(connected_proxy)
    now = advertisement_time_marker()
    try:
        stronger._async_on_advertisement(
            ADDRESS, -35, "QRRM", [P1.command_service], {}, {}, None, {}, now,
        )
        connected_proxy._async_on_raw_advertisement(
            ADDRESS, -70, NAME + FEE9, {}, now - (100 if latest == "stale" else 1),
        )
        if latest in {"name_only", "service_only"}:
            connected_proxy._async_on_raw_advertisement(
                ADDRESS, -70, NAME if latest == "name_only" else FEE9, {}, now,
            )
        elif latest == "rssi_only":
            connected_proxy._async_on_advertisement(
                ADDRESS, -70, None, [], {}, {}, None, {}, now,
            )
        best = bluetooth.async_last_service_info(hass, ADDRESS, connectable=True)
        assert best.source == stronger.source and best.raw is None
        client = receiver("p1")
        if latest == "qualified":
            assert select_link(hass, client, ADDRESS, selection()).client is client
        else:
            with pytest.raises(BedNotConnectedError) as error:
                select_link(hass, client, ADDRESS, selection())
            expected = "dr_oz_gatt" if latest == "service_only" else "dr_oz_advertisement"
            assert error.value.translation_key == expected
        client.write_gatt_char.assert_not_awaited()
    finally:
        unregister_proxy()
        unregister_stronger()


async def _install_pair_link(child, client):
    client.disconnect = AsyncMock(side_effect=lambda: setattr(client, "is_connected", False))
    child._client = client
    child._controller = controller = await create_controller(
        child, const.BED_TYPE_MALOUF_APP, None, client,
    )
    with patch.object(
        bluetooth, "async_scanner_by_source",
        return_value=advertisement_scanner(advertisement(address=child.address)),
    ):
        await controller.async_discover_capabilities()
    child._position_connection_generation += 1
    await controller.async_on_connect(None)
    child._link_ready = True


async def _connected_pair(hass, mode):
    async def child_for(address, route):
        entry = MockConfigEntry(domain=const.DOMAIN, data=selection(address))
        entry.add_to_hass(hass)
        child = AdjustableBedCoordinator(hass, entry)
        client = receiver(route, address=address)
        await _install_pair_link(child, client)
        return child, client

    left, left_link = await child_for(ADDRESS, "p1")
    right, right_link = await child_for(OTHER_ADDRESS, "p2")
    pair_entry = MockConfigEntry(domain=const.DOMAIN, data={const.CONF_PAIR_ID: "dr-oz-race"})
    pair_entry.add_to_hass(hass)
    if mode == "sequential":
        right_link.is_connected = False
    pair = PairedBedCoordinator(
        hass, pair_entry, {const.SIDE_LEFT: left, const.SIDE_RIGHT: right}, connection_mode=mode,
    )
    return pair, left, left_link, right_link


@pytest.mark.parametrize(("mode", "stop_kind", "disconnect_first", "second_kind"), [
    (mode, stop, disconnect, None)
    for mode in ("concurrent", "sequential")
    for stop in ("cover", "explicit")
    for disconnect in (False, True)
] + [
    ("sequential", "explicit", True, "explicit"),
    ("sequential", "explicit", True, "cover"),
])
async def test_paired_stop_keeps_original_dr_oz_release(
    hass, mock_coordinator_connected, mock_establish_connection, mode, stop_kind, disconnect_first,
    second_kind,
):
    pair, left, left_link, right_link = await _connected_pair(hass, mode)
    submitted, respond = asyncio.Event(), asyncio.Event()
    writes = []

    async def write(_characteristic, data, *, response):
        assert response
        writes.append(data.hex())
        if len(writes) == 1:
            submitted.set()
            await respond.wait()

    left_link.write_gatt_char.side_effect = write
    spec = left.controller.motor_control_specs[0]
    replacement = receiver("p2")
    mock_establish_connection.return_value = replacement
    try:
        with virtual_clock():
            moving = asyncio.create_task(pair.async_execute_controller_command(
                spec.open_fn, side=const.SIDE_LEFT, resource="motor:back",
            ))
            await submitted.wait()
            if disconnect_first:
                left_link.is_connected = False
                left._on_disconnect(left_link)

            def stop(kind):
                if kind == "cover":
                    return pair.async_stop_motor(spec.stop_fn, "motor:*", side=const.SIDE_LEFT)
                return pair.async_stop_command(side=const.SIDE_LEFT)

            stopping = asyncio.create_task(stop(stop_kind), eager_start=True)
            second_started = asyncio.get_running_loop().create_future()
            if second_kind is not None:
                owner = left.command_scheduler.active
                assert owner is not None

                def start_second(_future):
                    if stopping.done():
                        second_started.set_exception(AssertionError("First STOP already settled"))
                        return
                    second_started.set_result(asyncio.create_task(stop(second_kind), eager_start=True))

                owner.future.add_done_callback(start_second)
            respond.set()
            _, outcome = await asyncio.gather(moving, stopping, return_exceptions=True)
            if second_kind is not None:
                repeated = (await asyncio.gather(await second_started, return_exceptions=True))[0]
                assert isinstance(repeated, PairedSideError)
                assert isinstance(outcome, PairedSideError)
                assert repeated.side_errors == outcome.side_errors
        if disconnect_first:
            assert isinstance(outcome, PairedSideError)
            assert set(outcome.side_errors) == {const.SIDE_LEFT}
            assert isinstance(outcome.side_errors[const.SIDE_LEFT], BedNotConnectedError)
            assert writes == ["6e01002493"]
        else:
            assert outcome is None
            assert writes == ["6e01002493", STOP["p1"]]
        mock_establish_connection.assert_not_awaited()
        right_link.write_gatt_char.assert_not_awaited()
        replacement.write_gatt_char.assert_not_awaited()
    finally:
        respond.set()
        await pair.async_shutdown()


async def test_paired_stop_keeps_release_failure_during_sequential_teardown(
    hass, mock_coordinator_connected, mock_establish_connection, monkeypatch,
):
    pair, left, left_link, right_link = await _connected_pair(hass, "sequential")
    spec = left.controller.motor_control_specs[0]
    submitted, respond, disconnecting = (asyncio.Event() for _ in range(3))
    disconnect = left.async_disconnect
    tasks = []

    async def write(_characteristic, data, *, response):
        assert response and data.hex() == "6e01002493"
        submitted.set()
        await respond.wait()

    async def notify_disconnect(reason="intentional", **kwargs):
        if reason == "sequential_switch":
            disconnecting.set()
        return await disconnect(reason, **kwargs)

    left_link.write_gatt_char.side_effect = write
    monkeypatch.setattr(left, "async_disconnect", notify_disconnect)
    try:
        with virtual_clock():
            moving = asyncio.create_task(pair.async_execute_controller_command(
                spec.open_fn, side=const.SIDE_LEFT, resource="motor:back",
            ))
            tasks.append(moving)
            await submitted.wait()
            left_link.is_connected = False
            left._on_disconnect(left_link)
            async with left.async_connection_operation_guard():
                async with pair._connection_mode_transition_lock:
                    first = asyncio.create_task(pair.async_stop_command(), eager_start=True)
                    tasks.append(first)
                    respond.set()
                    await disconnecting.wait()
                    assert not moving.done() and not first.done()
                    second = asyncio.create_task(pair.async_stop_command(), eager_start=True)
                    tasks.append(second)
                first_result, second_result = await asyncio.gather(
                    first, second, return_exceptions=True,
                )
                assert not moving.done()
            await asyncio.gather(moving, return_exceptions=True)
            # A new STOP after the cycle exits does not inherit the old failure.
            await pair.async_stop_command()
        assert isinstance(first_result, PairedSideError)
        assert set(first_result.side_errors) == {const.SIDE_LEFT}
        assert isinstance(first_result.side_errors[const.SIDE_LEFT], BedNotConnectedError)
        assert isinstance(second_result, PairedSideError)
        assert second_result.side_errors == first_result.side_errors
        left_link.write_gatt_char.assert_awaited_once()
        right_link.write_gatt_char.assert_not_awaited()
        mock_establish_connection.assert_not_awaited()
    finally:
        respond.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        await pair.async_shutdown()


@pytest.mark.parametrize("route", ("p1", "p2"))
@pytest.mark.parametrize("first_kind", ("explicit", "cover"))
@pytest.mark.parametrize("second_kind", ("explicit", "cover"))
@pytest.mark.parametrize("link_change", ("lost", "replaced", "none"))
async def test_concurrent_pair_repeats_share_the_original_release(
    hass, mock_coordinator_connected, mock_establish_connection, route,
    first_kind, second_kind, link_change,
):
    pair, _, left_link, right_link = await _connected_pair(hass, "concurrent")
    side, link, sibling = (
        (const.SIDE_LEFT, left_link, right_link) if route == "p1"
        else (const.SIDE_RIGHT, right_link, left_link)
    )
    child = pair.child_for_side(side)
    assert isinstance(child, AdjustableBedCoordinator)
    spec = child.controller.motor_control_specs[0]
    submitted, respond = asyncio.Event(), asyncio.Event()
    writes = []
    tasks = []
    replacement = receiver(route, address=child.address)
    mock_establish_connection.return_value = replacement

    async def write(_characteristic, data, *, response):
        assert response
        writes.append(data.hex())
        if len(writes) == 1:
            submitted.set()
            await respond.wait()

    def stop(kind):
        if kind == "cover":
            return pair.async_stop_motor(spec.stop_fn, "motor:*", side=side)
        return pair.async_stop_command(side=side)

    link.write_gatt_char.side_effect = write
    try:
        with virtual_clock():
            tasks.append(asyncio.create_task(pair.async_execute_controller_command(
                spec.open_fn, side=side, resource="motor:back",
            )))
            await submitted.wait()
            owner = child.command_scheduler.active
            assert owner is not None and child.has_active_dr_oz_release()
            if link_change == "lost":
                link.is_connected = False
                child._on_disconnect(link)

            second_started = asyncio.get_running_loop().create_future()
            async with pair._connection_mode_transition_lock:
                first = asyncio.create_task(stop(first_kind), eager_start=True)
                tasks.append(first)
                if link_change == "replaced":
                    await _install_pair_link(child, replacement)

                def repeat_after_movement(_future):
                    if first.done():
                        second_started.set_exception(AssertionError("First STOP already settled"))
                        return
                    second = asyncio.create_task(stop(second_kind), eager_start=True)
                    tasks.append(second)
                    second_started.set_result(second)

                owner.future.add_done_callback(repeat_after_movement)
                respond.set()
                await second_started
            _, first_result, second_result = await asyncio.gather(*tasks, return_exceptions=True)
        motion = "6e01002493" if route == "p1" else "24"
        if link_change == "none":
            assert first_result is second_result is None
            assert writes == [motion, STOP[route]]
        else:
            assert isinstance(first_result, PairedSideError)
            assert isinstance(second_result, PairedSideError)
            assert set(first_result.side_errors) == set(second_result.side_errors) == {side}
            assert isinstance(first_result.side_errors[side], BedNotConnectedError)
            assert second_result.side_errors[side] is first_result.side_errors[side]
            assert writes == [motion]
        replacement.write_gatt_char.assert_not_awaited()
        sibling.write_gatt_char.assert_not_awaited()
        if link_change == "replaced":
            # A later independent STOP can use the current link without a new motion.
            await pair.async_stop_command(side=side)
            assert replacement.write_gatt_char.await_count == 1
            assert replacement.write_gatt_char.await_args.args[1].hex() == STOP[route]
        mock_establish_connection.assert_not_awaited()
    finally:
        respond.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        await pair.async_shutdown()


async def test_concurrent_both_stop_keeps_sibling_and_new_movement_independent(
    hass, mock_coordinator_connected, mock_establish_connection,
):
    pair, left, left_link, right_link = await _connected_pair(hass, "concurrent")
    left_spec = left.controller.motor_control_specs[0]
    moving, motion_reply = asyncio.Event(), asyncio.Event()
    sibling_stopping, sibling_reply = asyncio.Event(), asyncio.Event()
    tasks = []
    replacement = receiver("p1", address=left.address)
    mock_establish_connection.return_value = replacement

    async def move(_characteristic, data, *, response):
        assert response and data.hex() == "6e01002493"
        moving.set()
        await motion_reply.wait()

    async def stop_sibling(_characteristic, data, *, response):
        assert response and data.hex() == STOP["p2"]
        sibling_stopping.set()
        await sibling_reply.wait()

    left_link.write_gatt_char.side_effect = move
    right_link.write_gatt_char.side_effect = stop_sibling
    try:
        with virtual_clock():
            motion = asyncio.create_task(pair.async_execute_controller_command(
                left_spec.open_fn, side=const.SIDE_LEFT, resource="motor:back",
            ))
            tasks.append(motion)
            await moving.wait()
            left_link.is_connected = False
            left._on_disconnect(left_link)
            first = asyncio.create_task(pair.async_stop_command(), eager_start=True)
            tasks.append(first)
            # The sibling must receive STOP while the original write is still settling.
            await sibling_stopping.wait()
            assert not motion.done() and not first.done()
            motion_reply.set()
            await left.command_scheduler.async_drain_admitted_stops()
            await asyncio.gather(motion, return_exceptions=True)
            repeated = asyncio.create_task(
                pair.async_stop_motor(left_spec.stop_fn, "motor:*", side=const.SIDE_BOTH),
                eager_start=True,
            )
            tasks.append(repeated)

            await _install_pair_link(left, replacement)
            new_spec = left.controller.motor_control_specs[0]
            await pair.async_execute_controller_command(
                new_spec.open_fn, side=const.SIDE_LEFT, resource="motor:back",
            )
            assert replacement.write_gatt_char.await_args.args[1].hex() == STOP["p1"]
            writes_after_movement = replacement.write_gatt_char.await_count
            assert not first.done()
            independent = asyncio.create_task(
                pair.async_stop_command(side=const.SIDE_LEFT), eager_start=True,
            )
            tasks.append(independent)
            sibling_reply.set()
            first_result, repeated_result, independent_result = await asyncio.gather(
                first, repeated, independent, return_exceptions=True,
            )
        assert isinstance(first_result, PairedSideError)
        assert set(first_result.side_errors) == {const.SIDE_LEFT}
        assert isinstance(first_result.side_errors[const.SIDE_LEFT], BedNotConnectedError)
        assert isinstance(repeated_result, PairedSideError)
        assert repeated_result.side_errors == first_result.side_errors
        assert independent_result is None
        assert replacement.write_gatt_char.await_count == writes_after_movement + 1
        assert replacement.write_gatt_char.await_args.args[1].hex() == STOP["p1"]
        left_link.write_gatt_char.assert_awaited_once()
        assert right_link.write_gatt_char.await_count == 2
        mock_establish_connection.assert_not_awaited()
    finally:
        motion_reply.set()
        sibling_reply.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        await pair.async_shutdown()


@pytest.mark.parametrize("first_kind", ("explicit", "cover"))
@pytest.mark.parametrize("second_kind", ("explicit", "cover"))
async def test_repeated_stop_cancels_a_new_committed_movement(
    hass, mock_coordinator_connected, mock_establish_connection, monkeypatch,
    first_kind, second_kind,
):
    pair, left, left_link, right_link = await _connected_pair(hass, "concurrent")
    spec = left.controller.motor_control_specs[0]
    moving, motion_reply = asyncio.Event(), asyncio.Event()
    sibling_stopping, sibling_reply = asyncio.Event(), asyncio.Event()
    writes = []
    tasks = []

    async def write_left(_characteristic, data, *, response):
        assert response
        writes.append(data.hex())
        if len(writes) == 1:
            moving.set()
            await motion_reply.wait()

    async def write_right(_characteristic, data, *, response):
        assert response and data.hex() == STOP["p2"]
        sibling_stopping.set()
        await sibling_reply.wait()

    def stop(kind, side):
        if kind == "cover":
            return pair.async_stop_motor(spec.stop_fn, "motor:*", side=side)
        return pair.async_stop_command(side=side)

    left_link.write_gatt_char.side_effect = write_left
    right_link.write_gatt_char.side_effect = write_right
    try:
        with virtual_clock():
            motion = asyncio.create_task(pair.async_execute_controller_command(
                spec.open_fn, side=const.SIDE_LEFT, resource="motor:back",
            ))
            tasks.append(motion)
            await moving.wait()
            first = asyncio.create_task(stop(first_kind, const.SIDE_BOTH), eager_start=True)
            tasks.append(first)
            await sibling_stopping.wait()
            motion_reply.set()
            await left.command_scheduler.async_drain_admitted_stops()
            await motion
            assert writes == ["6e01002493", STOP["p1"]]
            assert not first.done()

            commit = left.commit_prepared_command
            stop_epoch = left.stop_epoch

            def stop_after_commit(handle):
                commit(handle)
                assert handle.commit.is_set() and handle.started_at is None
                assert not first.done()
                tasks.append(asyncio.create_task(stop(second_kind, const.SIDE_LEFT), eager_start=True))

            monkeypatch.setattr(left, "commit_prepared_command", stop_after_commit)
            newer = asyncio.create_task(pair.async_execute_controller_command(
                spec.open_fn, side=const.SIDE_LEFT, resource="motor:back",
            ))
            tasks.append(newer)
            await newer
            before_sibling_ack = writes.copy()
            sibling_reply.set()
            await asyncio.gather(first, tasks[-1])

        assert before_sibling_ack == ["6e01002493", STOP["p1"]]
        assert writes == [*before_sibling_ack, STOP["p1"]]
        assert left.stop_epoch > stop_epoch
        right_link.write_gatt_char.assert_awaited_once()
        mock_establish_connection.assert_not_awaited()
    finally:
        motion_reply.set()
        sibling_reply.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        await pair.async_shutdown()
