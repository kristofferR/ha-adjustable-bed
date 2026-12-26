"""Frozen Duroflex Wave Standard behavior through Home Assistant and fake GATT."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const, services
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.jiecang.duroflex import select_receiver
from custom_components.adjustable_bed.bluetooth_freshness import FreshnessStatus
from custom_components.adjustable_bed.button import ControllerActionButton
from custom_components.adjustable_bed.codec.jiecang import TRANSPORTS
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profile_migration import reconfigure_context
from custom_components.adjustable_bed.profiles.jiecang import DUROFLEX_STANDARD
from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_ON, massage_intensity
from tests.error_helpers import raises_key
from tests.form_helpers import suggested
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _fresh_gate, _settings
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_hold_lease_service import _timed
from tests.test_setup_routes import ADDRESS, _typed

BED = const.BED_TYPE_DUROFLEX_WAVE
VARIANT = DUROFLEX_STANDARD
FROZEN = json.loads((Path(__file__).parent / "fixtures/duroflex_wave/standard.json").read_text())
WIRE = {row["id"]: row["expected_bytes"].lower() for row in FROZEN["test_vectors"]}
FEEDBACK = {row["id"]: bytes.fromhex(row["input"]) for row in FROZEN["feedback_vectors"]}
GESTURES = {
    row["id"]: [(offset, frame.lower()) for offset, frame in row["expected"]]
    for row in FROZEN["gesture_vectors"]
}
STARTUP = [
    (offset + repeat, WIRE[command])
    for offset, command in [
        (1000, "startup_actuator"), (1200, "startup_hardware"),
        (1400, "startup_massage"), (1600, "startup_alarm"),
    ]
    for repeat in (0, 100)
]


def receiver(key="g1", status="qualified", *, replies=("0f_ready",)):
    route = TRANSPORTS[key]
    write = SimpleNamespace(
        uuid=route.write_uuid, handle=1, descriptors=[],
        properties=["write-without-response"] if key == "g1" else ["write"],
    )
    data = SimpleNamespace(uuid=route.notify_uuid, handle=2, descriptors=[], properties=["notify"])
    name = SimpleNamespace(uuid=route.name_uuid, handle=3, descriptors=[], properties=["notify"])
    gatt = SimpleNamespace(uuid=route.service_uuid, characteristics=[write, data, name])
    unrelated = SimpleNamespace(uuid="1800", characteristics=[])
    client = SimpleNamespace(
        address=ADDRESS, is_connected=True, services=[gatt, unrelated],
        dbus_path=None, callbacks={}, notifications=[], writes=[], emit=None,
        _connected_scanner=SimpleNamespace(source="hci0"),
    )

    if status == "wrong_address":
        client.address = "F0:FF:FF:FF:FF:FF"
    elif status == "other_service":
        gatt.characteristics.remove(name)
        unrelated.characteristics.append(name)
    elif status == "no_name":
        gatt.characteristics.remove(name)
    elif status == "ambiguous":
        alt = TRANSPORTS["g3" if key == "g1" else "g1"]
        client.services.append(SimpleNamespace(uuid=alt.service_uuid, characteristics=[]))
    elif status == "duplicate_service":
        client.services.append(SimpleNamespace(uuid=gatt.uuid, characteristics=[]))
    elif status == "duplicate_data":
        gatt.characteristics.append(data)
    elif status == "aliased_handles":
        name.handle = data.handle
    elif status == "peilin":
        peilin = TRANSPORTS["g2"]
        client.services.append(SimpleNamespace(uuid=peilin.service_uuid, characteristics=[]))
    elif status == "peilin_only":
        peilin = TRANSPORTS["g2"]
        gatt.uuid = peilin.service_uuid
        gatt.characteristics = [
            SimpleNamespace(uuid=peilin.write_uuid, handle=1, descriptors=[], properties=["write", "notify"])
        ]
    elif status == "foreign_role":
        unrelated.characteristics.append(
            SimpleNamespace(uuid=TRANSPORTS["g2"].write_uuid, handle=9, descriptors=[], properties=["write"])
        )
    elif status == "bad_write":
        write.properties = ["read"]
    elif status == "bad_notify":
        data.properties = ["read"]
    elif status == "bad_name":
        name.properties = ["read"]

    async def subscribe(char, callback):
        client.callbacks[char.handle] = callback
        client.notifications.append((asyncio.get_running_loop().time(), char.uuid))
        if char is data:
            for report in replies:
                callback(data, bytearray(FEEDBACK[report]))

    async def send(char, frame, *, response):
        client.writes.append((asyncio.get_running_loop().time(), char, frame.hex(), response))
        if client.emit is not None:
            await client.emit(char, frame)

    async def disconnect():
        client.is_connected = False

    client.start_notify = AsyncMock(side_effect=subscribe)
    client.stop_notify = AsyncMock()
    client.write_gatt_char = AsyncMock(side_effect=send)
    client.disconnect = AsyncMock(side_effect=disconnect)
    return client, write, data, name


def wire(client, started):
    return [(round((at - started) * 1000), frame) for at, _, frame, _ in client.writes]


async def make_controller(client, variant=VARIANT, *, accessories=False):
    co = _FactoryCoordinator()
    co.client = client
    co.address = ADDRESS
    co.connection_generation = 1
    co.motor_pulse_count = 1
    co.record_command_trace = Mock()
    co.handle_controller_state_updates = Mock()
    if accessories:
        co.entry.data.update({const.CONF_HAS_LIGHT: True, const.CONF_HAS_MASSAGE: True})
    controller = await create_controller(co, BED, variant, client)
    return co, controller


async def admit(controller):
    await controller.async_on_connect(SimpleNamespace(async_start_notify=controller.start_notify))


@pytest.mark.parametrize("key", ["g1", "g3"])
@pytest.mark.parametrize("status", [
    "wrong_address", "other_service", "no_name", "ambiguous", "duplicate_service",
    "duplicate_data", "aliased_handles", "peilin", "peilin_only", "foreign_role",
    "bad_write", "bad_notify",
])
def test_rejects_missing_ambiguous_or_unusable_roles(key, status):
    client, *_ = receiver(key, status)
    error = "duroflex_address" if status == "wrong_address" else "duroflex_gatt"
    with raises_key(error, BedNotConnectedError):
        select_receiver(client, ADDRESS, VARIANT)


async def test_layout_and_shared_services_never_default_to_duroflex(mock_bluetooth_service_info):
    for key in ("g1", "g3"):
        info = mock_bluetooth_service_info
        info.name = info.device.name = "Receiver"
        info.service_uuids = [TRANSPORTS[key].service_uuid]
        result = detect_bed_type_detailed(info)
        assert result.bed_type == const.BED_TYPE_JIECANG
        assert config_flow._confident_auto_detect(result) == const.BED_TYPE_JIECANG
        assert BED in (result.ambiguous_types or ())
    for layout in (None, "auto", "standard_4_bilateral", "split_after_bilateral"):
        client, *_ = receiver()
        with raises_key("duroflex_layout", BedNotConnectedError):
            select_receiver(client, ADDRESS, layout)
        with raises_key("duroflex_layout", BedNotConnectedError):
            await create_controller(_FactoryCoordinator(), BED, layout, client)


@pytest.mark.parametrize(
    ("layout", "axis", "frame"),
    [
        ("standard_3_neck", "head", "neck_hilow_up_selector_4"),
        ("standard_3_lumbar", "lumbar", "lumbar_up_selector_9"),
        ("standard_3_hi_low", "bed_height", "neck_hilow_up_selector_4"),
        ("standard_3_split_upper", "right_back", "right_head_up_selector_13"),
        ("standard_4_legacy", "head", "neck_hilow_up_selector_7"),
        ("split_series", "right_back", "right_head_up_selector_13"),
    ],
)
async def test_owner_selected_layout_adds_only_its_frozen_axes(layout, axis, frame):
    client, *_ = receiver()
    _, controller = await make_controller(client, layout)
    with virtual_clock() as clock:
        await admit(controller)
        keys = {spec.key for spec in controller.motor_control_specs}
        assert "both" not in keys
        if layout in {"standard_3_split_upper", "split_series"}:
            assert keys == {"back", "legs", "right_back", "both_backs"}
            shared_head = next(spec for spec in controller.motor_control_specs if spec.key == "both_backs")
            for action, direction in ((shared_head.open_fn, "up"), (shared_head.close_fn, "down")):
                client.writes.clear()
                start = clock.time()
                await action(controller)
                assert wire(client, start) == [(0, WIRE[f"split_head_{direction}_selector_14"]), (100, WIRE["release"])]
        else:
            assert "both_backs" not in keys
        spec = next(spec for spec in controller.motor_control_specs if spec.key == axis)
        client.writes.clear()
        start = clock.time()
        await spec.open_fn(controller)
        assert wire(client, start) == [(0, WIRE[frame]), (100, WIRE["release"])]


@pytest.mark.parametrize("peilin_last", [True, False])
async def test_mixed_peilin_uses_last_writer_and_keeps_lierda_startup(peilin_last):
    client, lierda_out, data, name = receiver("g3")
    route = TRANSPORTS["g2"]
    peilin = SimpleNamespace(uuid=route.write_uuid, handle=4, descriptors=[], properties=["write", "notify"])
    client.services.insert(len(client.services) if peilin_last else 0, SimpleNamespace(
        uuid=route.service_uuid, characteristics=[peilin],
    ))
    expected_out = peilin if peilin_last else lierda_out
    assert select_receiver(client, ADDRESS, VARIANT).write is expected_out
    _, controller = await make_controller(client, "standard_3_split_upper")
    with virtual_clock() as clock:
        start = clock.time()
        await admit(controller)
        assert wire(client, start) == STARTUP
        assert all(char is expected_out for _, char, _, _ in client.writes)
        channels = [data.uuid, peilin.uuid] if peilin_last else [peilin.uuid, data.uuid]
        assert [uuid for _, uuid in client.notifications] == [*channels, name.uuid]

        client.writes.clear()
        start = clock.time()
        head = next(spec for spec in controller.motor_control_specs if spec.key == "both_backs")
        await head.close_fn(controller)
        assert wire(client, start) == [(0, WIRE["split_head_down_selector_14"]), (100, WIRE["release"])]
    assert all(char is expected_out for _, char, _, _ in client.writes)


async def test_accessories_publish_frozen_status_and_send_route_specific_commands(monkeypatch):
    client, _, notify, _ = receiver(replies=(
        "0f_ready", "06_top_split_no_header", "clock_request_and_min_length", "alarm_values",
    ))
    co, controller = await make_controller(client, "standard_3_split_upper", accessories=True)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.jiecang.duroflex.dt_util.now",
        lambda: datetime(2026, 12, 2, 7, 5, 9),
    )
    with virtual_clock() as clock:
        await admit(controller)
        assert client.writes[-1][2] == WIRE["clock_sync_1"]
        assert controller.massage_intensity_zones == ["head", "right"]
        reported_alarm = controller.protocol_diagnostics["alarm"]
        assert isinstance(reported_alarm, dict)
        assert reported_alarm["enabled"] is True
        assert controller.alarm_capability is not None
        assert co.handle_controller_state_updates.called
        callback = client.callbacks[notify.handle]
        callback(notify, bytearray(FEEDBACK["05_light_only"]))
        client.writes.clear()
        start = clock.time()
        await controller.lights_toggle()
        assert wire(client, start) == [(0, WIRE["light_toggle"]), (100, WIRE["release"])]
        with raises_key("feature_not_supported"):
            await controller.lights_on()
        await controller.set_massage_intensity("right", 2)
        await controller.massage_mode_step()
        await controller.massage_off()
        await controller.configure_alarm(AlarmRequest(
            enabled=True, weekdays=(0, 2, 6), hour=7, minute=30, wake_action="memory_2",
            head_massage_level=2, foot_massage_level=3, reference_time=datetime(2026, 12, 2, 7, 5, 9),
        ))
        assert [item[2] for item in client.writes[2:]] == [
            WIRE["massage_right_3"], WIRE["massage_mode"], WIRE["massage_stop"], WIRE["alarm_config_1"],
        ]


async def test_in_flight_massage_feedback_wins_for_each_reported_zone():
    client, _, notify, _ = receiver()
    co, controller = await make_controller(client, "standard_3_split_upper", accessories=True)
    with virtual_clock():
        await admit(controller)
        callback = client.callbacks[notify.handle]

        async def report_during_write(_char, frame):
            # The other zone's out-of-range wire value contributes no report.
            report = "f2f20605ff00040000007e" if frame[2] == 0x22 else "f2f206050300ff0000007e"
            callback(notify, bytearray.fromhex(report))
            await asyncio.sleep(0.01)

        client.emit = report_during_write
        await controller.set_massage_intensity("right", 2)
        assert co.handle_controller_state_updates.call_args_list == [
            call(UNDER_BED_LIGHTS_ON(False)),
            call(massage_intensity("right")(3)),
        ]
        co.handle_controller_state_updates.reset_mock()
        await controller.massage_off()
        assert co.handle_controller_state_updates.call_args_list == [
            call(UNDER_BED_LIGHTS_ON(False)),
            call(massage_intensity("head")(2)),
            call(massage_intensity("right")(0)),
        ]


@pytest.mark.parametrize("key", ["g1", "g3"])
async def test_admitted_startup_and_fixed_control_schedule(key):
    client, write, data, name = receiver(key)
    _, controller = await make_controller(client)
    assert not controller.supports_motor_control
    assert not controller.controller_button_specs

    with virtual_clock() as clock:
        start = clock.time()
        await admit(controller)
        assert wire(client, start) == STARTUP
        assert [(round((at - start) * 1000), uuid) for at, uuid in client.notifications] == (
            [(0, data.uuid)] + ([(3000, name.uuid)] if key == "g3" else [])
        )
        await controller.async_resume_session()
        assert wire(client, start) == STARTUP

        assert [spec.key for spec in controller.motor_control_specs] == ["back", "legs"]
        assert controller.memory_slot_count == 2
        assert not controller.supports_lights and not controller.supports_massage
        assert not controller.supports_clock_sync and controller.alarm_capability is None

        cases = (
            (controller.move_back_up, GESTURES["tap"]),
            (controller.move_head_down, [(0, WIRE["back_down_selector_1"]), (100, WIRE["release"])]),
            (controller.move_legs_up, [(0, WIRE["leg_up_selector_3"]), (100, WIRE["release"])]),
            (controller.move_legs_down, [(0, WIRE["leg_down_selector_3"]), (100, WIRE["release"])]),
            (controller.preset_flat, [(0, WIRE["flat"]), (100, WIRE["release"])]),
            (controller.preset_zero_g, [(0, WIRE["zero_gravity"]), (100, WIRE["release"])]),
            (controller.preset_anti_snore, [(0, WIRE["anti_snore"]), (100, WIRE["release"])]),
            (lambda: controller.preset_memory(1), GESTURES["recall"]),
            (lambda: controller.preset_memory(2), [(0, WIRE["recall_2"]), (100, WIRE["release"])]),
            (lambda: controller.program_memory_confirmed(1), GESTURES["save"]),
            (lambda: controller.program_memory_confirmed(2), [(at, WIRE["save_2"]) for at in (0, 30, 60)]),
            (controller.stop_all, [
                (0, WIRE["back_up_selector_1"]),
                (100, WIRE["back_up_selector_1"]),
                (100, WIRE["release"]),
            ]),
        )
        for action, expected in cases:
            client.writes.clear()
            start = clock.time()
            await action()
            assert wire(client, start) == expected
            assert all(char is write and response is (key == "g3") for _, char, _, response in client.writes)

        client.writes.clear()
        with pytest.raises(ValueError, match="memory slot"):
            await controller.preset_memory(3)
        with raises_key(key="duroflex_layout"):
            await controller._move_axis("lumbar", True)
        with raises_key(key="button_confirmation_required"):
            await controller.program_memory(1)
        assert client.writes == []

        await controller.stop_notify()
        assert controller.supports_memory_programming and controller.supports_motor_control
        assert controller.controller_button_specs
        with raises_key("duroflex_layout_report", BedNotConnectedError):
            await controller.program_memory_confirmed(1)
        assert [request.args[0] for request in client.stop_notify.await_args_list] == (
            [data, name] if key == "g3" else [data]
        )


@pytest.mark.parametrize("failure", ["subscribe", "subscribe_timeout", "wrong_sender", "name", "no_layout", "generation"])
async def test_runtime_admission_requires_valid_current_data_subscription(failure):
    client, _, data, name = receiver(
        "g3", replies=("0f_too_short", "alarm_tab_only", "query_write_echo_ignored"),
    )
    co, controller = await make_controller(client)
    normal = client.start_notify.side_effect

    async def subscribe(char, callback):
        await normal(char, callback)
        if char is data:
            if failure in {"subscribe", "subscribe_timeout"}:
                callback(data, bytearray(FEEDBACK["0f_ready"]))
                if failure == "subscribe":
                    raise BleakError("CCCD rejected")
                await asyncio.sleep(15)
            elif failure == "wrong_sender":
                callback(name, bytearray(FEEDBACK["0f_ready"]))
                callback(replace_characteristic(data), bytearray(FEEDBACK["0f_ready"]))
            elif failure == "generation":
                co.connection_generation += 1
                callback(data, bytearray(FEEDBACK["0f_ready"]))
        elif failure == "name":
            callback(name, bytearray(FEEDBACK["0f_ready"]))

    client.start_notify.side_effect = subscribe
    with virtual_clock() as clock:
        start = clock.time()
        with pytest.raises((BedNotConnectedError, BleakError, TimeoutError)):
            await admit(controller)
        assert not controller.supports_motor_control
        assert not controller.supports_memory_programming
        assert controller.memory_slot_count == 0
        assert controller.controller_button_specs == ()
        with raises_key("duroflex_layout_report", BedNotConnectedError):
            await controller.preset_flat()
        assert wire(client, start) == (
            [] if failure in {"subscribe", "subscribe_timeout", "generation"} else STARTUP
        )


def replace_characteristic(char):
    return SimpleNamespace(**vars(char))


async def test_old_subscriber_cannot_admit_a_replacement_generation():
    client, _, data, _ = receiver(replies=())
    co, controller = await make_controller(client)
    with virtual_clock() as clock:
        await controller.start_notify()
        old = client.callbacks[data.handle]
        co.connection_generation += 1
        await controller.start_notify()
        old(data, bytearray(FEEDBACK["0f_ready"]))
        with raises_key("duroflex_layout_report", BedNotConnectedError):
            await controller.async_resume_session()
        assert not controller.supports_motor_control
        # A new CCCD session and event admit even when the client object is reused.
        await controller.stop_notify()
        await controller.start_notify()
        client.callbacks[data.handle](data, bytearray(FEEDBACK["0f_ready"]))
        started = clock.time()
        await controller.async_resume_session()
        assert wire(client, started)[-8:] == STARTUP


@pytest.mark.parametrize("reconfigure", [False, True])
@pytest.mark.parametrize("status", ["qualified", "ambiguous", "stale"])
async def test_setup_and_reconfigure_verify_roles_without_writes(
    hass, enable_custom_integrations, monkeypatch, reconfigure, status,
):
    manager = hass.config_entries.flow
    client, *_ = receiver("g3", status)
    evidence, device = _fresh_gate("hci0", -55)
    device.address = ADDRESS
    if status == "stale":
        evidence = replace(evidence, status=FreshnessStatus.MISSING)
    monkeypatch.setattr(config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(evidence, device)))
    monkeypatch.setattr(config_flow, "discover_services", AsyncMock())
    dis = AsyncMock()
    monkeypatch.setattr(config_flow, "read_ble_device_info", dis)
    connect = AsyncMock(return_value=client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)

    entry = None
    before = {}
    if reconfigure:
        entry = MockConfigEntry(
            domain=const.DOMAIN, title="Existing bed", unique_id=ADDRESS,
            data={"address": ADDRESS, "name": "Existing bed", "bed_type": const.BED_TYPE_LINAK},
        )
        entry.add_to_hass(hass)
        before = dict(entry.data)
        result = await manager.async_init(const.DOMAIN, context=reconfigure_context(entry))
        result = await manager.async_configure(result["flow_id"], {"bed_type": BED})
    else:
        result = await _typed(hass, BED)

    assert result["step_id"] == "profile_questions"
    assert suggested(result, "protocol_variant") is None
    flow_id = result["flow_id"]
    result = await manager.async_configure(flow_id, {"protocol_variant": VARIANT})
    if not reconfigure:
        result = await _settings(hass, result, {"name": "Bed"})
    result = await _advance_progress(hass, result)

    if entry is not None:
        assert result["step_id"] == (
            "migration_confirm" if status == "qualified" else "migration_check_failed"
        )
        assert dict(entry.data) == before
        manager.async_abort(flow_id)
    elif status == "qualified":
        assert result["step_id"] == "verify_connection"
        result = await manager.async_configure(flow_id, {})
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["data"]["protocol_variant"] == VARIANT
        assert result["data"]["motor_count"] == 2
    else:
        assert result["step_id"] == "verify_connection"
        with pytest.raises(InvalidData):
            await manager.async_configure(flow_id, {"action": "finish"})
        assert not hass.config_entries.async_entries(const.DOMAIN)
        manager.async_abort(flow_id)

    if status == "stale":
        connect.assert_not_awaited()
    else:
        assert connect.await_args.kwargs["use_services_cache"] is False
        client.disconnect.assert_awaited_once()
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()
    dis.assert_not_awaited()


def coordinator(hass):
    entry = MockConfigEntry(
        domain=const.DOMAIN, unique_id=ADDRESS,
        data={
            CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: BED,
            const.CONF_PROTOCOL_VARIANT: VARIANT,
            const.CONF_DISABLE_ANGLE_SENSING: True, const.CONF_CONNECTION_MODE: "always",
        },
    )
    entry.add_to_hass(hass)
    result = AdjustableBedCoordinator(hass, entry)
    result._max_retries = 1
    return result


@pytest.mark.parametrize("runtime", [False, True], ids=["setup_probe", "runtime"])
@pytest.mark.parametrize("fresh_status", [
    "qualified", "ambiguous", "wrong_path", "no_clear", "wrong_cached_peer", "wrong_fresh_peer",
])
async def test_proxy_requires_device_cache_clear_and_fresh_same_path_roles(
    hass, monkeypatch, mock_coordinator_connected, mock_establish_connection, runtime, fresh_status,
):
    from aioesphomeapi.model import BluetoothProxyFeature
    from bleak_esphome.backend.client import ESPHomeClient

    cached, *_ = receiver("g1")
    fresh, *_ = receiver("g3", status=fresh_status)
    for client in (cached, fresh):
        client._backend = Mock(spec=ESPHomeClient)
        client._backend._feature_flags = (
            BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING
        )
        client._connected_scanner = SimpleNamespace(source="proxy")
        client.clear_cache = AsyncMock(return_value=True)
    if fresh_status == "wrong_path":
        fresh._connected_scanner.source = "other-proxy"
    if fresh_status == "wrong_cached_peer":
        cached.address = "F0:FF:FF:FF:FF:FF"
    if fresh_status == "wrong_fresh_peer":
        fresh.address = "F0:FF:FF:FF:FF:FF"
    if fresh_status == "no_clear":
        cached._backend._feature_flags = BluetoothProxyFeature.REMOTE_CACHING
    mock_establish_connection.side_effect = [cached, fresh]

    if runtime:
        co = coordinator(hass)
        try:
            with virtual_clock() as clock:
                started = clock.time()
                assert await co.async_connect() is (fresh_status == "qualified")
                if fresh_status == "qualified":
                    assert co.controller.supports_motor_control
                    assert wire(fresh, fresh.writes[0][0] - 1) == STARTUP
                    assert clock.time() - started >= 3
        finally:
            await co.async_shutdown()
    else:
        flow = config_flow.AdjustableBedConfigFlow()
        flow.hass = hass
        evidence, device = _fresh_gate("proxy", -55)
        monkeypatch.setattr(config_flow, "async_gate_connection", lambda *a, **kw: (evidence, device))
        monkeypatch.setattr(config_flow, "discover_services", AsyncMock())
        monkeypatch.setattr("bleak_retry_connector.establish_connection", mock_establish_connection)
        report = await flow._probe_capabilities(ADDRESS, "auto", BED, VARIANT)
        assert (report.duroflex_receiver_valid is True) is (fresh_status == "qualified")

    if fresh_status in {"no_clear", "wrong_cached_peer"}:
        cached.clear_cache.assert_not_awaited()
        assert mock_establish_connection.await_count == 1
    else:
        cached.clear_cache.assert_awaited_once()
        assert mock_establish_connection.await_count == 2
    cached.disconnect.assert_awaited()
    assert all(not attempt.kwargs["use_services_cache"] for attempt in mock_establish_connection.await_args_list)
    cached.start_notify.assert_not_awaited()
    cached.write_gatt_char.assert_not_awaited()
    if not runtime or fresh_status != "qualified":
        fresh.start_notify.assert_not_awaited()
        fresh.write_gatt_char.assert_not_awaited()


@pytest.fixture
async def live_runtime(hass, monkeypatch, mock_coordinator_connected, mock_establish_connection):
    client, *_ = receiver()
    mock_establish_connection.side_effect = [client]
    co = coordinator(hass)
    hass.data.setdefault(const.DOMAIN, {})[co.entry.entry_id] = co
    await services.async_register_services(hass)
    monkeypatch.setattr(
        services, "_resolve_sided_targets", lambda *_a, **_kw: ([(co, "both")], []),
    )
    try:
        with virtual_clock():
            assert await co.async_connect()
        assert co.controller is not None
        co.cache_capability_controller()
        client.writes.clear()
        yield hass, co, client
    finally:
        await co.async_shutdown()


@pytest.mark.parametrize(("action", "fields", "frames"), [
    ("goto_preset", {"preset": 1}, GESTURES["recall"]),
    ("save_preset", {"preset": 1, "confirmed": True}, GESTURES["save"]),
    ("timed_move", {"motor": "back", "direction": "up", "duration_ms": 100},
     [(0, WIRE["back_up_selector_1"]), (200, WIRE["release"])]),
])
@pytest.mark.parametrize("admitted", [True, False])
async def test_public_actions_reconnect_after_idle_disconnect(
    live_runtime, mock_establish_connection, action, fields, frames, admitted,
):
    hass, co, original = live_runtime
    old_controller = co.controller
    next_client, *_ = receiver("g3", replies=("0f_ready",) if admitted else ("0f_too_short",))
    mock_establish_connection.side_effect = [next_client]
    with virtual_clock() as clock:
        await co.async_disconnect(reason="idle_timeout")
        assert co.controller is None
        assert co.capability_controller is old_controller
        assert {spec.scheduler_resource for spec in old_controller.motor_control_specs} == {"motor:*"}
        started = clock.time()
        if admitted:
            await hass.services.async_call(
                const.DOMAIN, action, {"device_id": ["bed"], **fields}, blocking=True,
            )
            assert co.controller is not old_controller
        else:
            with raises_key("bed_not_connected", BedNotConnectedError):
                await hass.services.async_call(
                    const.DOMAIN, action, {"device_id": ["bed"], **fields}, blocking=True,
                )
        expected_frames = [(elapsed + 3000, frame) for elapsed, frame in frames] if admitted else []
        assert wire(next_client, started) == [*STARTUP, *expected_frames]
    assert not original.writes
    assert mock_establish_connection.await_count == 2


@pytest.mark.parametrize(("action", "fields", "move_frame"), [
    ("goto_preset", {"preset": 1}, GESTURES["recall"][0][1]),
    ("save_preset", {"preset": 1, "confirmed": True}, GESTURES["save"][0][1]),
    ("timed_move", {"motor": "back", "direction": "up", "duration_ms": 100},
     WIRE["back_up_selector_1"]),
])
async def test_public_actions_wait_for_an_in_progress_reconnect(
    live_runtime, mock_establish_connection, action, fields, move_frame,
):
    hass, co, old_client = live_runtime
    previous = co.capability_controller
    replacement, _, data, _ = receiver("g3")
    mock_establish_connection.side_effect = [replacement]
    subscribing = asyncio.Event()
    allow_subscription = asyncio.Event()
    subscribe = replacement.start_notify.side_effect

    async def pause_data_subscription(channel, callback):
        if channel is data:
            subscribing.set()
            await allow_subscription.wait()
        await subscribe(channel, callback)

    replacement.start_notify.side_effect = pause_data_subscription
    with virtual_clock() as clock:
        await co.async_disconnect(reason="idle_timeout")
        connecting = asyncio.create_task(co.async_connect())
        await subscribing.wait()
        assert co.controller is not previous
        action_task = asyncio.create_task(hass.services.async_call(
            const.DOMAIN, action, {"device_id": ["bed"], **fields}, blocking=True,
        ))
        try:
            await asyncio.sleep(0.001)
            assert not replacement.writes
        finally:
            started = clock.time()
            allow_subscription.set()
        assert await connecting
        await action_task
    assert not old_client.writes
    assert wire(replacement, started)[:len(STARTUP)] == STARTUP
    assert wire(replacement, started)[len(STARTUP)][1] == move_frame


@pytest.mark.parametrize(("duration_ms", "write_delay_ms", "refreshes", "release_at"), [
    (100, 250, [0], 250),
    (250, 0, [0, 100, 200], 350),
])
async def test_finite_timed_move_releases_from_its_original_deadline(
    live_runtime, duration_ms, write_delay_ms, refreshes, release_at,
):
    hass, _, client = live_runtime
    held = WIRE["back_up_selector_1"]

    async def slow(_char, frame):
        if frame.hex() == held:
            await asyncio.sleep(write_delay_ms / 1000)

    client.emit = slow
    with virtual_clock() as clock:
        started = clock.time()
        await hass.services.async_call(
            const.DOMAIN, "timed_move",
            {"device_id": ["bed"], "motor": "back", "direction": "up", "duration_ms": duration_ms},
            blocking=True,
        )
    assert wire(client, started) == [
        *((elapsed, held) for elapsed in refreshes), (release_at, WIRE["release"]),
    ]


@pytest.mark.parametrize("reconnect", [False, True])
async def test_interrupted_save_raises_and_never_replays_on_reconnect(
    live_runtime, monkeypatch, mock_establish_connection, reconnect,
):
    hass, co, client = live_runtime
    next_client, *_ = receiver()
    mock_establish_connection.side_effect = [next_client] if reconnect else []
    monkeypatch.setattr(co, "_auto_reconnect_enabled", lambda: False)

    async def link_lost(_char, _frame):
        client.is_connected = False
        co._on_disconnect(client)
        if reconnect:
            assert await co.async_connect()

    client.emit = link_lost
    with virtual_clock() as clock:
        started = clock.time()
        with raises_key("bed_not_connected", BedNotConnectedError):
            await hass.services.async_call(
                const.DOMAIN, "save_preset",
                {"device_id": ["bed"], "preset": 2, "confirmed": True}, blocking=True,
            )
    assert wire(client, started) == [(0, WIRE["save_2"])]
    assert wire(next_client, started) == (STARTUP if reconnect else [])


async def test_shared_save_action_and_button_require_confirmation(live_runtime):
    hass, co, client = live_runtime
    controller = co.controller
    assert controller is not None
    button = ControllerActionButton(co, controller.controller_button_specs[0])
    assert button.extra_state_attributes["requires_confirmation"] is True
    assert button.available

    async def save(**extra):
        await hass.services.async_call(
            const.DOMAIN, "save_preset", {"device_id": ["bed"], "preset": 1, **extra}, blocking=True,
        )

    with virtual_clock() as clock:
        with raises_key("button_confirmation_required"):
            await save()
        with raises_key("button_confirmation_required"):
            await save(confirmed=False)
        with raises_key("button_confirmation_required"):
            await button.async_press()
        with raises_key("button_confirmation_required"):
            await button.async_press_confirmed(False)
        assert client.writes == []

        start = clock.time()
        await save(confirmed=True)
        assert wire(client, start) == GESTURES["save"]

        client.writes.clear()
        start = clock.time()
        await button.async_press_confirmed(True)
        assert wire(client, start) == GESTURES["save"]


@pytest.mark.parametrize("edge", ["normal", "cancel", "expire", "stop", "caller", "replacement"])
async def test_card_hold_cleanup_and_final_frame_use_real_service_and_scheduler(live_runtime, edge):
    hass, co, client = live_runtime
    held, release = WIRE["back_up_selector_1"], WIRE["release"]

    async def stop(**extra):
        await hass.services.async_call(
            const.DOMAIN, "stop_all", {"device_id": ["bed"], **extra}, blocking=True,
        )

    with virtual_clock() as clock:
        first_refresh = asyncio.Event()

        async def notify_write(_char, frame):
            if frame.hex() == held:
                first_refresh.set()

        client.emit = notify_write
        move = asyncio.create_task(_timed(hass, generation=1, duration_ms=500 if edge != "expire" else 200))
        await asyncio.wait_for(first_refresh.wait(), 3)
        start = client.writes[0][0]
        if edge != "expire":
            await asyncio.sleep(start + 0.2 - clock.time())
        if edge in {"normal", "cancel"}:
            await stop(hold_owner="card", hold_generation=1, hold_cancelled=edge == "cancel")
        elif edge == "stop":
            await stop()
        elif edge == "caller":
            move.cancel()
        elif edge == "replacement":
            await co.async_execute_controller_command(lambda ctrl: ctrl.move_legs_up(), resource="motor:*")
        try:
            await move
        except asyncio.CancelledError:
            assert edge == "caller"

        if edge == "normal":
            assert wire(client, start) == GESTURES["hold_up_aligned"]
        elif edge == "replacement":
            assert wire(client, start) == [
                (0, held), (100, held), (300, release),
                (300, WIRE["leg_up_selector_3"]), (400, release),
            ]
        else:
            assert wire(client, start) == [(0, held), (100, held), (300, release)]


@pytest.mark.parametrize("drop", [False, True])
async def test_in_flight_move_settles_and_release_stays_on_original_link(live_runtime, drop):
    _, co, client = live_runtime
    replacement, *_ = receiver()
    events = []
    first = asyncio.Event()

    async def slow(_char, frame):
        code = frame.hex()
        if code == WIRE["back_up_selector_1"]:
            first.set()
            await asyncio.sleep(0.25)
            events.append("move settled")
        else:
            events.append("release submitted")

    client.emit = slow
    with virtual_clock() as clock:
        started = clock.time()
        move = asyncio.create_task(co.async_execute_controller_command(lambda ctrl: ctrl.move_back_up()))
        await asyncio.wait_for(first.wait(), 3)
        await asyncio.sleep(0.02)
        stop = co.admit_stop_command()
        if drop:
            co._client = replacement
            co._position_connection_generation += 1
        await stop
        await move
        assert wire(client, started) == (
            [(0, WIRE["back_up_selector_1"])] if drop
            else [(0, WIRE["back_up_selector_1"]), (250, WIRE["release"])]
        )
    assert events == ["move settled"] + ([] if drop else ["release submitted"])
    replacement.write_gatt_char.assert_not_awaited()


async def test_expired_while_write_is_in_flight_cannot_send_final_motion(live_runtime):
    hass, co, client = live_runtime
    first = asyncio.Event()

    async def slow(_char, frame):
        if frame.hex() == WIRE["back_up_selector_1"]:
            first.set()
            await asyncio.sleep(0.3)

    client.emit = slow
    with virtual_clock():
        move = asyncio.create_task(_timed(hass, generation=1, duration_ms=200))
        await asyncio.wait_for(first.wait(), 3)
        start = client.writes[0][0]
        await asyncio.sleep(0.21)
        await co.async_release_hold("card", 1)
        await move
    assert wire(client, start) == [(0, WIRE["back_up_selector_1"]), (300, WIRE["release"])]


async def test_stop_supersedes_normal_release_while_motion_write_settles(live_runtime):
    hass, co, client = live_runtime
    first = asyncio.Event()
    held = WIRE["back_up_selector_1"]

    async def slow(_char, frame):
        if frame.hex() == held:
            first.set()
            await asyncio.sleep(0.25)

    client.emit = slow
    with virtual_clock():
        move = asyncio.create_task(_timed(hass, generation=1, duration_ms=500))
        await asyncio.wait_for(first.wait(), 3)
        start = client.writes[0][0]
        await asyncio.sleep(0.1)
        up = asyncio.create_task(co.async_release_hold("card", 1))
        await asyncio.sleep(0.05)
        await co.async_stop_command()
        await asyncio.gather(move, up)
    assert wire(client, start) == [(0, held), (250, WIRE["release"])]


async def test_cancelled_confirmed_save_stops_at_its_submitted_frame(live_runtime):
    hass, _, client = live_runtime
    first = asyncio.Event()

    async def slow(_char, frame):
        first.set()
        await asyncio.sleep(0.04)

    client.emit = slow
    with virtual_clock():
        save = asyncio.create_task(hass.services.async_call(
            const.DOMAIN, "save_preset",
            {"device_id": ["bed"], "preset": 2, "confirmed": True}, blocking=True,
        ))
        await asyncio.wait_for(first.wait(), 3)
        started = client.writes[0][0]
        save.cancel()
        with pytest.raises(asyncio.CancelledError):
            await save
    assert wire(client, started) == [(0, WIRE["save_2"])]


@pytest.mark.parametrize("settled_at", [150, 225])
async def test_normal_up_keeps_its_original_release_time(live_runtime, settled_at):
    hass, co, client = live_runtime
    first = asyncio.Event()
    held = WIRE["back_up_selector_1"]

    async def slow_first(_char, frame):
        if frame.hex() == held and not first.is_set():
            first.set()
            await asyncio.sleep(settled_at / 1000)

    client.emit = slow_first
    with virtual_clock():
        move = asyncio.create_task(_timed(hass, generation=1, duration_ms=500))
        await asyncio.wait_for(first.wait(), 3)
        start = client.writes[0][0]
        await asyncio.sleep(0.1)
        await co.async_release_hold("card", 1)
        await move
    normal_final = [(settled_at, held)] if settled_at < 200 else []
    assert wire(client, start) == [(0, held), *normal_final, (max(200, settled_at), WIRE["release"])]


async def test_rejected_g3_name_subscription_does_not_override_valid_data():
    client, _, data, name = receiver("g3")
    _, controller = await make_controller(client)
    normal = client.start_notify.side_effect

    async def subscribe(char, callback):
        if char is name:
            raise BleakError("Name subscription rejected")
        await normal(char, callback)

    client.start_notify.side_effect = subscribe
    with virtual_clock():
        await admit(controller)
    assert controller.supports_motor_control
    assert [request.args[0] for request in client.start_notify.await_args_list] == [data, name]
