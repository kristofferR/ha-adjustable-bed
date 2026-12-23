"""Avanti Motion 1.2.9 selection, live receiver reports and public controls."""

from __future__ import annotations

import asyncio
from datetime import datetime
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import command_scheduler, config_flow, const, services
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.jiecang import neomotion
from custom_components.adjustable_bed.beds.jiecang.avanti import (
    AvantiController,
    select_avanti_receiver,
)
from custom_components.adjustable_bed.button import ControllerActionButton
from custom_components.adjustable_bed.codec import jiecang as codec
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.runtime_data import entry_runtime
from custom_components.adjustable_bed.state_keys import (
    LIGHT_LEVEL,
    LIGHT_TIMER_OPTION,
    UNDER_BED_LIGHTS_ON,
    UNDER_BED_LIGHTS_RGB,
)
from tests import test_neomotion as neo
from tests.error_helpers import raises_key
from tests.hold_lease_wire import virtual_clock
from tests.jiecang_vectors import AVANTI_VECTORS
from tests.state_helpers import massage_levels, state_writer
from tests.test_config_flow import _advance_progress, _discover, _fresh_gate, _settings
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_detection import _make_service_info
from tests.test_duroflex_wave import receiver, wire
from tests.test_hold_lease_service import _timed
from tests.test_jiecang_family_flow import setup_flow
from tests.test_neomotion import admit, entity_id, mixed_receiver, service_wire
from tests.test_setup_routes import ADDRESS, _typed

BED = const.BED_TYPE_AVANTI_MOTION
WIRE = {key: frame for key, _, frame in AVANTI_VECTORS}
RGB = "F2F25207563412640258010000"
READY = "F2F20F00000000"


def report(client, channel, payload):
    client.callbacks[channel.handle](channel, bytearray.fromhex(payload))


async def make_controller(client, model="livwell"):
    co = _FactoryCoordinator()
    co.client = client
    co.address = ADDRESS
    co.connection_generation = 1
    co.motor_pulse_count = 1
    co.record_command_trace = Mock()
    co.hass.async_create_task = asyncio.create_task
    co.handle_controller_state_updates = state_writer(co.controller_state)
    controller = await create_controller(co, BED, model, client)
    co.async_execute_controller_command = lambda fn, **_kwargs: fn(controller)
    return co, controller


@pytest.mark.parametrize("key", ["g1", "g3"])
@pytest.mark.parametrize("discovery", ["flow", "cached", "name_only", "lowercase"])
async def test_discovery_is_an_app_choice(hass, key, discovery, mock_bluetooth_service_info):
    info = mock_bluetooth_service_info
    info.name = info.device.name = "Receiver"
    info.service_uuids = [codec.TRANSPORTS[key].service_uuid]
    result = detect_bed_type_detailed(info)
    assert config_flow._confident_auto_detect(result) == const.BED_TYPE_JIECANG
    assert BED in result.ambiguous_types

    flow = setup_flow(hass, result.bed_type)
    info.address = ADDRESS
    if discovery == "lowercase":
        info.address = "aa:bb:cc:dd:ee:ff"
        flow._manual_data[CONF_ADDRESS] = info.address.upper()
    if discovery == "name_only":
        flow._discovery_info = _make_service_info("Glide 1234", ADDRESS)
    elif discovery in ("flow", "lowercase"):
        flow._discovery_info = info
    with patch(
        "homeassistant.components.bluetooth.async_last_service_info",
        return_value=None if discovery in ("flow", "lowercase") else info,
    ) as cached:
        form = await flow.async_step_jiecang_family()
        options = form["data_schema"].schema["choice"].config["options"]
        assert {BED, const.BED_TYPE_LOGICDATA_APP}.issubset(options)
        if discovery == "name_only":
            cached.return_value = _make_service_info("Glide 1234", ADDRESS)
        model = await flow.async_step_jiecang_family({"choice": BED})
    assert model["step_id"] == "profile_questions"
    assert const.CONF_PROTOCOL_VARIANT in model["data_schema"].schema


@pytest.mark.parametrize("key", ["g1", "g3"])
async def test_redrawing_the_form_keeps_suggestions_for_the_same_bed(
    hass, enable_custom_integrations, key,
):
    manager = hass.config_entries.flow
    name = "Glide 1234"
    address = "AA:BB:CC:DD:EE:01"
    with patch("homeassistant.components.bluetooth.async_last_service_info") as cached:
        cached.return_value = _make_service_info(name, address)
        form = await _discover(hass, name)
        flow_id = form["flow_id"]
        if form["step_id"] == "bluetooth_disambiguate":
            form = await manager.async_configure(flow_id, {"bed_type_choice": const.BED_TYPE_JIECANG})
        assert form["step_id"] == "jiecang_family"
        assert BED not in form["data_schema"].schema["choice"].config["options"]
        cached.return_value = _make_service_info(name, address, [codec.TRANSPORTS[key].service_uuid])
        shown = await manager.async_configure(flow_id)
        options = shown["data_schema"].schema["choice"].config["options"]
        assert {BED, const.BED_TYPE_LOGICDATA_APP}.issubset(options)
        cached.return_value = _make_service_info(name, address)
        refreshed = await manager.async_configure(flow_id)
        assert refreshed["data_schema"].schema["choice"].config["options"] == options
        model = await manager.async_configure(flow_id, {"choice": BED})
        assert model["step_id"] == "profile_questions"


async def test_discovery_choices_belong_to_the_displayed_receiver(hass):
    flow = setup_flow(hass, const.BED_TYPE_JIECANG)
    flow._discovery_info = _make_service_info(
        "Glide 1234", ADDRESS, [codec.TRANSPORTS["g1"].service_uuid]
    )
    with patch("homeassistant.components.bluetooth.async_last_service_info", return_value=None):
        first = await flow.async_step_jiecang_family()
        assert BED in first["data_schema"].schema["choice"].config["options"]
        flow._manual_data[CONF_ADDRESS] = "AB:CD:EF:12:34:56"
        result = await flow.async_step_jiecang_family({"choice": BED})
        assert result["step_id"] == "jiecang_family"
        assert BED not in result["data_schema"].schema["choice"].config["options"]


@pytest.mark.parametrize(("model", "motors", "massage", "light"), [
    ("livposition", 2, False, False), ("livlt", 2, True, True), ("livwell", 4, True, True),
    ("livposition_head_split", 3, False, False), ("livlt_head_split", 3, True, True),
    ("livposition_split", 4, False, False), ("livlt_split", 4, True, True),
    ("direct", 4, True, False),
])
async def test_explicit_model_sets_accessories_without_writing(
    hass, enable_custom_integrations, monkeypatch, model, motors, massage, light,
):
    client, *_ = receiver(status="peilin_only" if model == "direct" else "qualified")
    evidence, device = _fresh_gate("hci0", -55)
    device.address = ADDRESS
    monkeypatch.setattr(config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(evidence, device)))
    monkeypatch.setattr("bleak_retry_connector.establish_connection", AsyncMock(return_value=client))
    result = await _typed(hass, BED)
    assert result["step_id"] == "profile_questions"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {const.CONF_PROTOCOL_VARIANT: model})
    result = await _settings(hass, result, {"name": "Bed"})
    result = await _advance_progress(hass, result)
    assert result["step_id"] == "verify_connection"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    data = result["data"]
    assert data[const.CONF_PROTOCOL_VARIANT] == model
    assert data[const.CONF_MOTOR_COUNT] == motors
    assert data[const.CONF_HAS_MASSAGE] is massage
    assert data[const.CONF_HAS_LIGHT] is light
    client.start_notify.assert_not_called()
    client.write_gatt_char.assert_not_called()


@pytest.mark.parametrize("status", ["wrong_address", "duplicate_data", "other_service", "bad_notify", "bad_write"])
def test_unusable_roles_fail_closed(status):
    client, *_ = receiver(status=status)
    with pytest.raises(BedNotConnectedError):
        select_avanti_receiver(client, ADDRESS)


@pytest.mark.parametrize("ready", [False, True])
async def test_shared_channel_waits_for_a_report_without_queries_or_rename(ready):
    client, *_ = receiver(status="peilin_only")
    shared, = client.services[0].characteristics
    with raises_key("avanti_model", BedNotConnectedError):
        await make_controller(client, "auto")
    _, controller = await make_controller(client, "direct")
    with virtual_clock():
        await controller.start_notify()
        if ready:
            report(client, shared, READY + "F2F250000000")
            await controller.async_resume_session()
            assert controller.supports_motor_control
            assert not controller.supports_device_rename
            assert not controller.supports_clock_sync
        else:
            with raises_key("avanti_layout_report", BedNotConnectedError):
                await controller.async_resume_session()
            with raises_key("avanti_layout_report", BedNotConnectedError):
                await controller.move_head_up()
        assert not client.writes


async def test_ordered_receivers_use_last_output_but_first_name_format():
    client, write, data, name = mixed_receiver()
    first_data = client.services[0].characteristics[1]
    _, controller = await make_controller(client)
    with virtual_clock() as clock:
        start = clock.time()
        await controller.start_notify()
        report(client, first_data, READY)
        await admit(controller)
        assert [(round((at - start) * 1000), uuid) for at, uuid in client.notifications] == [
            (1000, first_data.uuid), (1000, data.uuid), (4000, name.uuid),
        ]
        assert len(client.writes) == 14
        assert all(char is write and response for _, char, _, response in client.writes)
        report(client, name, "F2F20E00020000")
        assert controller.supports_preset_yoga
        client.writes.clear()
        start = clock.time()
        await controller.rename_device("Bedroom123")
        assert wire(client, start) == [(ms, b"Bedroom123".hex()) for ms in (0, 500)]
        assert all(char is name for _, char, _, _ in client.writes)
        assert controller._format_command_trace_payload(b"Bedroom123")["redacted"]


async def test_wrapped_name_limits_and_old_callback_after_disconnect():
    client, _, data, name = receiver("g3")
    name.properties.append("write")
    _, controller = await make_controller(client)
    with virtual_clock() as clock:
        await admit(controller)
        client.writes.clear()
        with raises_key("neomotion_name_length"):
            await controller.rename_device("Bedroom123")
        start = clock.time()
        await controller.rename_device("Bed1")
        assert wire(client, start) == [(ms, codec.g3_name(b"Bed1").hex()) for ms in (0, 500)]
        stale = client.callbacks[data.handle]
        await controller.stop_notify()
        await admit(controller)
        stale(data, bytearray.fromhex("F2F20E00020000"))
        assert not controller.supports_preset_yoga


@pytest.mark.parametrize("model", ["livlt", "livlt_head_split", "livlt_split"])
async def test_fresh_light_report_and_model_latch(model):
    client, _, data, _ = receiver()
    co, controller = await make_controller(client, model)
    with virtual_clock() as clock:
        await admit(controller)
        report(client, data, "F2F25300010000")
        assert not controller.supports_automatic_light
        report(client, data, RGB)
        assert controller.supports_light_color_control
        assert co.controller_state[UNDER_BED_LIGHTS_RGB] == (18, 52, 86)
        assert co.controller_state[LIGHT_TIMER_OPTION] == "600"
        client.writes.clear()
        start = clock.time()
        await controller.set_light_level(100)
        assert wire(client, start) == [(100, "f1f1520756341264025801b47e")]
        report(client, data, "F2F20E00010000")
        report(client, data, "F2F25207FFFFFF000167000000")
        assert not controller.supports_preset_yoga
        assert not controller.supports_light_color_control
        assert co.controller_state[LIGHT_TIMER_OPTION] == "300"
        assert not co.controller_state[UNDER_BED_LIGHTS_ON]
        with raises_key("neomotion_light_state"):
            await controller.set_light_level(25)
        report(client, data, "0000060002AA04BB40")
        zones = ("head", "foot") if model == "livlt" else ("left", "right")
        assert massage_levels(co.controller_state, *zones) == dict(zip(zones, (1, 3), strict=True))
        assert co.controller_state[UNDER_BED_LIGHTS_ON]
        report(client, data, "F2F20600FF00010000")
        assert massage_levels(co.controller_state, *zones) == dict(zip(zones, (1, 3), strict=True))
        report(client, data, "000005000000000000")
        assert not co.controller_state[UNDER_BED_LIGHTS_ON]


async def test_direct_entry_replies_to_clock_but_ignores_light_reports(monkeypatch):
    monkeypatch.setattr(neomotion.dt_util, "now", lambda: datetime(2023, 1, 1))
    client, _, data, _ = receiver()
    co, controller = await make_controller(client, "direct")
    with virtual_clock():
        await admit(controller)
        client.writes.clear()
        for payload in (RGB, "F2F25300000000", "F2F250", "F2F2500000", "F1F1120208021E7E"):
            report(client, data, payload)
        assert not controller.supports_lights
        assert not controller.supports_clock_sync
        assert UNDER_BED_LIGHTS_RGB not in co.controller_state
        for _ in range(3):
            report(client, data, "F2F250000000")
        await asyncio.sleep(0.001)
        assert [frame for _, _, frame, _ in client.writes] == ["f1f15007350101000000008e7e"] * 3


@pytest.fixture
async def live(request, hass, enable_custom_integrations, mock_coordinator_connected, mock_establish_connection):
    client, _, data, _ = receiver()
    mock_establish_connection.side_effect = [client]
    model = getattr(request, "param", "livwell")
    entry = MockConfigEntry(
        domain=const.DOMAIN, unique_id=ADDRESS,
        data={
            CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: BED, const.CONF_PROTOCOL_VARIANT: model,
            const.CONF_MOTOR_COUNT: 2 if model in ("livposition", "livlt") else 3 if "head_split" in model else 4,
            const.CONF_HAS_LIGHT: model.startswith("livlt") or model == "livwell",
            const.CONF_HAS_MASSAGE: not model.startswith("livposition"),
            const.CONF_DISABLE_ANGLE_SENSING: True, const.CONF_CONNECTION_MODE: "always",
        },
    )
    entry.add_to_hass(hass)
    with patch.object(AvantiController, "_pause", return_value=False):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    client.writes.clear()
    try:
        yield client, data
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_livwell_power_without_immediate_readback(hass, live):
    client, _ = live
    light = {"entity_id": entity_id(hass, "light", "under_bed_lights")}
    assert await service_wire(hass, client, "light", "turn_on", light) == [
        (0, "f1f15207ffffff64000001bb7e"), (200, WIRE["toggle2"]),
    ]
    assert await service_wire(hass, client, "light", "turn_off", light) == [
        (0, "f1f15207ffffff64000000ba7e"), (200, WIRE["toggle2"]),
    ]


async def test_livwell_automatic_light_without_immediate_readback(hass, live):
    client, data = live
    light = {"entity_id": entity_id(hass, "light", "under_bed_lights")}
    report(client, data, "F2F20E00020000")
    await hass.async_block_till_done()
    button = entity_id(hass, "button", "avanti_automatic_light")
    assert await service_wire(hass, client, "button", "press", {"entity_id": button}) == [(0, WIRE["human"])]
    report(client, data, "F2F25300000000")
    await hass.async_block_till_done()
    switch = entity_id(hass, "switch", "automatic_light")
    assert hass.states.get(switch).state == "on"
    assert await service_wire(hass, client, "switch", "turn_off", {"entity_id": switch}) == [(0, WIRE["human"])]
    assert await service_wire(hass, client, "switch", "turn_on", {"entity_id": switch}) == [(0, WIRE["human"])]
    report(client, data, "F2F25300010000")
    report(client, data, RGB)
    await hass.async_block_till_done()
    assert hass.states.get(switch).state == "off"
    assert await service_wire(hass, client, "light", "turn_off", light) == [
        (0, "f1f1520756341264025800b37e"), (200, WIRE["toggle2"]),
    ]


@pytest.mark.parametrize("live", [
    "livposition", "livlt", "livwell", "livposition_head_split", "livlt_head_split",
    "livposition_split", "livlt_split", "direct",
], indirect=True)
async def test_stored_alarm_and_immediate_wake_are_independent(hass, live):
    client, data = live
    device = er.async_get(hass).async_get(entity_id(hass, "cover", "back")).device_id
    target = {"device_id": device}
    entry, = hass.config_entries.async_entries(const.DOMAIN)
    model = entry.data[const.CONF_PROTOCOL_VARIANT]
    level = 0 if model.startswith("livposition") else 1
    divided = model in ("livposition_split", "livlt_split")
    report(client, data, "F2F25108010000")
    await hass.async_block_till_done()
    assert await service_wire(hass, client, const.DOMAIN, "set_alarm", {
        **target, "time": "07:00:00", "enabled": True, "wake_action": "zero_g",
        **({"head_massage_level": level, "foot_massage_level": level} if level else {}),
    }) == [(0, "f1f151080100000700020101657e" if level else "f1f151080100000700020000637e")]
    report(client, data, "F2F25108010082061E0300000000")
    await hass.async_block_till_done()
    alarm = hass.states.get(entity_id(hass, "sensor", "avanti_alarm_time"))
    assert alarm.state == "06:30"
    assert tuple(alarm.attributes["weekdays"]) == ("monday", "sunday")
    assert alarm.attributes["wake_action"] == "memory_1"
    assert await service_wire(hass, client, const.DOMAIN, "jiecang_wake", {
        **target, "preset": "zero_g", "head_level": 1, "foot_level": 3,
    }) == [
        *((t, WIRE["wake18_1"]) for t in (0, 30, 60)),
        *((t, WIRE["release"]) for t in (90, 120, 150)),
        *((t, WIRE["wake20_3"]) for t in (300, 330, 360)),
        *((t, WIRE["release"]) for t in (390, 420, 450)),
        *((t, WIRE["wakezg5" if divided else "wakezg0"]) for t in (800, 830, 860, 890, 920)),
    ]
    assert await service_wire(hass, client, const.DOMAIN, "jiecang_stop_wake", target) == [(0, WIRE["alarmStop"])]


@pytest.mark.parametrize("cancelled", [True, False])
async def test_held_back_release_and_cancellation(hass, live, monkeypatch, cancelled):
    client, _ = live
    entry, = hass.config_entries.async_entries(const.DOMAIN)
    co = entry_runtime(hass, entry.entry_id)
    monkeypatch.setattr(services, "_resolve_sided_targets", lambda *_args, **_kwargs: ([(co, "both")], []))
    with virtual_clock() as clock:
        first = asyncio.Event()

        async def signal(_char, _frame):
            first.set()

        client.emit = signal
        task = asyncio.create_task(_timed(hass, generation=1, duration_ms=500))
        await asyncio.wait_for(first.wait(), 3)
        start = client.writes[0][0]
        await asyncio.sleep(start + 0.2 - clock.time())
        await hass.services.async_call(const.DOMAIN, "stop_all", {
            "device_id": ["bed"], "hold_owner": "card", "hold_generation": 1, "hold_cancelled": cancelled,
        }, blocking=True)
        await task
        expected = [(t, WIRE["move8up"]) for t in ((0, 100) if cancelled else (0, 100, 200))]
        assert wire(client, start) == [*expected, (300, WIRE["release"])]


@pytest.mark.parametrize("route", ["g1", "g3"])
async def test_raw_name_channel_capture_stays_private(hass, route):
    from custom_components.adjustable_bed.ble_diagnostics import REDACTED, BLEDiagnosticRunner

    runner = BLEDiagnosticRunner(hass, ADDRESS, capture_duration=0)
    uuid = codec.TRANSPORTS[route].name_uuid
    await runner._handle_notification(uuid, b"Bedroom123")
    assert runner._notifications[-1].data_hex == REDACTED
    assert runner._notification_payloads[uuid][-1] == bytes(10)


async def test_interrupted_wake_finishes_only_the_started_zone():
    client, *_ = receiver()
    co, controller = await make_controller(client, "livlt_split")
    with virtual_clock() as clock:
        await admit(controller)
        client.writes.clear()

        async def interrupt(_char, _frame):
            co.cancel_command.set()

        client.emit = interrupt
        start = clock.time()
        await controller.execute_wake_routine(preset="memory_2", head_level=2, foot_level=3)
        assert wire(client, start) == [
            (0, WIRE["wake18_2"]), *((t, WIRE["release"]) for t in (0, 30, 60)),
        ]


async def cancel_during_write(co, client, command, *, feedback=None):
    async def interrupt(_char, _frame):
        caller.cancel()
        await asyncio.sleep(0)
        if feedback is not None:
            feedback()

    client.emit = interrupt
    context = command_scheduler.CommandContext(
        scheduler_token=object(), cancel_event=co.cancel_command, admitted_stop_epoch=0,
        intent_id="avanti", kind=command_scheduler.CommandKind.COMMAND,
        group_id=None, resources=frozenset(),
    )
    with command_scheduler._CURRENT_COMMAND_CONTEXT.set(context):
        caller = asyncio.create_task(command, eager_start=False)
        with pytest.raises(asyncio.CancelledError):
            await caller
    client.emit = None


@pytest.mark.parametrize("new_report", [False, True])
async def test_cancelled_alarm_write_disables_the_latest_alarm(new_report):
    client, _, data, _ = receiver()
    co, controller = await make_controller(client)
    with virtual_clock():
        await admit(controller)
        report(client, data, "F2F25108010082061E0300000000")
        client.writes.clear()
        now = datetime(2026, 12, 1, 6)
        alarm = AlarmRequest(enabled=True, hour=7, wake_action="zero_g", reference_time=now)
        await cancel_during_write(
            co, client, controller.configure_alarm(alarm),
            feedback=(lambda: report(client, data, "F2F2510801000008000200000000")) if new_report else None,
        )
        await controller.configure_alarm(
            AlarmRequest(enabled=False, time_provided=False, reference_time=now)
        )
        assert len(client.writes) == 2
        assert client.writes[-1][2] == (
            "f1f151080000000800020000637e" if new_report else "f1f151080000000700020000627e"
        )


@pytest.mark.parametrize(("feedback", "power", "color"), [
    (None, True, (255, 255, 255)),
    ("F2F25207563412640258000000", False, (18, 52, 86)),
    ("000005000000000000", False, (255, 255, 255)),
    ("F2F2520756341264FFFF000000", True, (255, 255, 255)),
])
async def test_cancelled_color_write_preserves_newer_light_feedback(feedback, power, color):
    client, _, data, _ = receiver()
    co, controller = await make_controller(client)
    with virtual_clock():
        await admit(controller)
        report(client, data, "F2F25207563412640258000000")
        client.writes.clear()
        await cancel_during_write(
            co, client, controller.set_light_color((255, 255, 255)),
            feedback=(lambda: report(client, data, feedback)) if feedback else None,
        )
        assert co.controller_state[UNDER_BED_LIGHTS_ON] is power
        assert co.controller_state[UNDER_BED_LIGHTS_RGB] == color
        await controller.lights_off()
        assert len(client.writes) == (3 if power else 1)
        if power:
            assert client.writes[-1][2] == WIRE["toggle2"]
        await controller.set_light_level(63)
        assert client.writes[-1][2] == codec.rgb(*color, 63, 600, True).hex()


async def test_picker_publishes_power_and_new_color_together(hass, live):
    client, data = live
    report(client, data, "F2F25207563412640258000000")
    await hass.async_block_till_done()
    light = entity_id(hass, "light", "under_bed_lights")
    assert hass.states.get(light).state == "off"
    changes = []

    async def changed(event):
        state = event.data["new_state"]
        changes.append((state.state, state.attributes.get("rgb_color")))

    remove = async_track_state_change_event(hass, [light], changed)
    try:
        await service_wire(hass, client, "light", "turn_on", {
            "entity_id": light, "rgb_color": [255, 255, 255],
        })
        await hass.async_block_till_done()
    finally:
        remove()
    assert changes == [("on", (255, 255, 255))]


async def test_neomotion_first_picker_write_alone_publishes_the_new_level():
    client, _, data, _ = receiver()
    co, controller = await neo.make_controller(client)
    co.handle_controller_state_updates = state_writer(co.controller_state)
    with virtual_clock():
        await admit(controller)
        neo.report(client, data, "rx-human")
        neo.report(client, data, "rx-rgb")
        assert co.controller_state[LIGHT_LEVEL] == 25
        client.writes.clear()
        await cancel_during_write(co, client, controller.set_light_level(63))
        # Every repeat is the same complete state, so the first one already set it.
        assert len(client.writes) == 1
        assert co.controller_state[LIGHT_LEVEL] == 63


@pytest.mark.parametrize("live", ["livwell", "livlt", "livlt_head_split", "livlt_split"], indirect=True)
async def test_report_opens_light_picker_and_timer_for_each_light_model(hass, live):
    client, data = live
    report(client, data, RGB)
    await hass.async_block_till_done()
    light = entity_id(hass, "light", "under_bed_lights")
    timer = entity_id(hass, "select", "light_timer")
    assert hass.states.get(light).attributes["rgb_color"] == (18, 52, 86)
    assert hass.states.get(timer).state == "600"
    assert await service_wire(hass, client, "light", "turn_on", {
        "entity_id": light, "rgb_color": [255, 255, 255],
    }) == [(0, "f1f15207ffffff64025801157e")]
    assert await service_wire(hass, client, "select", "select_option", {
        "entity_id": timer, "option": "0",
    }) == [(100, "f1f15207ffffff64000001bb7e")]
    entry, = hass.config_entries.async_entries(const.DOMAIN)
    co = entry_runtime(hass, entry.entry_id)
    specs = {spec.key: spec for spec in co.controller.controller_button_specs}
    client.writes.clear()
    with virtual_clock() as clock:
        start = clock.time()
        for key in ("avanti_refresh_light", "avanti_refresh"):
            button = entity_id(hass, "button", key)
            assert er.async_get(hass).async_get(button).disabled_by is er.RegistryEntryDisabler.INTEGRATION
            await ControllerActionButton(co, specs[key]).async_press()
    assert wire(client, start) == [
        (0, WIRE["lights"]),
        (0, WIRE["soft"]), (100, WIRE["soft"]), (200, WIRE["lights"]), (300, WIRE["lights"]),
    ]


async def test_disable_uses_latest_alarm_even_before_readback(hass, live):
    client, data = live
    target = {"device_id": er.async_get(hass).async_get(entity_id(hass, "cover", "back")).device_id}
    report(client, data, "F2F25108010082061E0300000000")
    await hass.async_block_till_done()
    await service_wire(hass, client, const.DOMAIN, "set_alarm", {
        **target, "time": "07:00:00", "enabled": True, "wake_action": "zero_g",
    })
    disable = {**target, "enabled": False}
    assert await service_wire(hass, client, const.DOMAIN, "set_alarm", disable) == [
        (0, "f1f151080000000700020000627e"),
    ]
    alarm = hass.states.get(entity_id(hass, "sensor", "avanti_alarm_time"))
    assert alarm.state == "07:00"
    assert alarm.attributes["alarm_enabled"] is False


@pytest.mark.parametrize("delay", [0, 0.85])
async def test_flat_touch_up_cannot_replay_a_slow_write(hass, live, delay):
    client, _ = live
    target = {
        "device_id": er.async_get(hass).async_get(entity_id(hass, "cover", "back")).device_id,
        "hold_owner": "card", "hold_generation": 1,
    }
    submitted = asyncio.Event()

    async def slow(_char, _frame):
        submitted.set()
        await asyncio.sleep(delay)

    client.emit = slow
    with virtual_clock():
        task = asyncio.create_task(hass.services.async_call(
            const.DOMAIN, "hold_control", {**target, "control": "flat", "duration": 1.5}, blocking=True,
        ))
        await asyncio.wait_for(submitted.wait(), 1)
        await asyncio.sleep(0.05)
        await hass.services.async_call(const.DOMAIN, "stop_all", target, blocking=True)
        await task
    assert wire(client, client.writes[0][0]) == [(t, WIRE["flat0"]) for t in ([0] if delay else [0, 50])]


@pytest.mark.parametrize("response", ["delayed", "stop", "timeout", "replaced"])
async def test_interrupted_power_refreshes_before_next_toggle_and_honors_feedback(response):
    client, _, data, _ = receiver()
    co, controller = await make_controller(client)
    with virtual_clock() as clock:
        await admit(controller)
        client.writes.clear()

        async def interrupt(_char, _frame):
            co.cancel_command.set()

        client.emit = interrupt
        await controller.lights_on()
        assert len(client.writes) == 1
        assert co.controller_state[UNDER_BED_LIGHTS_ON] is None

        async def answer(_char, frame):
            if frame.hex() == WIRE["lights"]:
                loop = asyncio.get_running_loop()
                if response == "delayed":
                    loop.call_later(0.025, report, client, data, RGB)
                elif response == "stop":
                    loop.call_later(0.025, co.cancel_command.set)
                elif response == "replaced":
                    loop.call_later(0.025, setattr, co, "connection_generation", 2)
            elif frame.hex() == WIRE["toggle2"]:
                report(client, data, RGB)

        co.cancel_command.clear()
        client.emit = answer
        client.writes.clear()
        start = clock.time()
        if response == "stop":
            await controller.lights_toggle()
            assert round((clock.time() - start) * 1000) <= 50
            assert wire(client, start) == [(0, WIRE["lights"])]
            return
        if response == "replaced":
            with pytest.raises(BedNotConnectedError):
                await controller.lights_toggle()
            assert wire(client, start) == [(0, WIRE["lights"])]
            return
        if response == "timeout":
            with raises_key("neomotion_light_state"):
                await controller.lights_toggle()
            assert wire(client, start) == [(0, WIRE["lights"])]
            return
        await controller.lights_toggle()
        assert wire(client, start) == [
            (0, WIRE["lights"]), (50, "f1f1520756341264025800b37e"), (250, WIRE["toggle2"]),
        ]
        assert co.controller_state[UNDER_BED_LIGHTS_ON] is True
