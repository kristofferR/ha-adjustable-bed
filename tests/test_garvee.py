"""Garvee 1.0.2 APK vectors exercised through the Richmat codec and controller."""

import asyncio
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.richmat_app import controller as richmat_app
from custom_components.adjustable_bed.beds.richmat_app import garvee
from custom_components.adjustable_bed.beds.richmat_app.garvee import GarveeController
from custom_components.adjustable_bed.beds.richmat_app.receive import GarveeReceiver, Receiver
from custom_components.adjustable_bed.beds.richmat_app.requests import Request
from custom_components.adjustable_bed.codec import richmat as codec
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.const import (
    BED_TYPE_RICHMAT_APP,
    CONF_BED_TYPE,
    CONF_PROTOCOL_VARIANT,
    DOMAIN,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import bed_type_choice, get_bed_type_options
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles.richmat import GARVEE, GARVEE_VARIANT
from custom_components.adjustable_bed.sensor import AdjustableBedControllerStateSensor
from custom_components.adjustable_bed.services import async_register_services
from tests.test_richmat_app import clocked as clocked
from tests.test_richmat_app import coordinator as coordinator
from tests.test_richmat_app import written
from tests.test_starcode_setup_discovery import TransportClass, _patch_gate

# Accepted correction, E04–E10, E14 and E18–E21. These are APK vectors.
CONTROLS = (
    "cb18d1", "cb1851", "cb17d1", "cb1751", None, "cb14d1", "cb1451", "cb3b51", "cb3ad1",
    "cb3751", "cb37d1", "cb36d1", "cb3651", "cb35d1", "cafa51", "cafa51", "cafb51", "cafb51",
    "caf9d1", "caf9d1", "cafad1", "cafad1", "caf951", "caf951", "caf8d1", "caf8d1",
)
P1 = "24 25 26 27 6e 31 3c 4c 4e 48 5e 5f 63 61 45 66 46 69 58 64 59 65 2e 2b 2f 2c"
P2 = (
    "6e01002493 6e01002594 6e01002695 6e01002796 6e01006edd 6e010031a0 6e01003cab "
    "6e01004cbb 6e01004ebd 6e010048b7 6e01005ecd 6e01005fce 6e010063d2 6e010061d0 "
    "6e010045b4 6e010066d5 6e010046b5 6e010069d8 6e010058c7 6e010064d3 "
    "6e010059c8 6e010065d4 6e01002e9d 6e01002b9a 6e01002f9e 6e01002c9b"
)
STARTUP_P1 = "00 01 01 00 01 01 00 00 00 00"
STARTUP_P2 = (
    "6e02010071 6e08010178 6e0a000179 6e1a000088 5e1a000179 "
    "6e01000170 6e2100008f 6e22000090 6e9ac000c8 6e9a000008"
)
VERSION_P1 = "00 01 02 03 04 00 00"
VERSION_P2 = "6e9a100018 6e9a300139 6e9a30023a 6e9a30033b 6e9a30043c 6e9aa000a8 6e9ab000b8"


def service(route: codec.TransportKey, *, without_response=False):
    spec = codec.TRANSPORTS[route]
    tx = SimpleNamespace(uuid=spec.write_uuid.upper(), handle=1, properties=["write"])
    if without_response:
        tx.properties.append("write-without-response")
    # The app uses the first notify property, independent of the catalog RX UUID.
    rx = SimpleNamespace(uuid="property-selected-rx", handle=2, properties=["notify"])
    return SimpleNamespace(uuid=spec.service_uuid.upper(), characteristics=[tx, rx])


@pytest.mark.parametrize(
    ("route", "controls", "startup", "queries"),
    [("n1", P1, STARTUP_P1, VERSION_P1), ("w1", P2, STARTUP_P2, VERSION_P2)],
)
async def test_garvee_all_catalog_and_session_vectors(
    coordinator, clocked, monkeypatch, route, controls, startup, queries
):
    now = datetime.fromisoformat("2024-01-02T03:04:05-05:30")
    monkeypatch.setattr(richmat_app.dt_util, "now", lambda: now)
    gatt = service(route, without_response=route == "n1")
    client = coordinator.client
    client.services = [gatt]
    controller = GarveeController(coordinator)

    async def require_subscription(*_args, **_kwargs):
        client.start_notify.assert_awaited_once()

    client.write_gatt_char.side_effect = require_subscription
    await controller.start_notify()
    expected = startup.split()
    assert written(controller) == [
        expected[0], "6e200c0802016593ca7dfbdf", "6e200d080301360102030405ec", *expected[1:]
    ]
    assert all(call.args[0] is gatt.characteristics[0] for call in client.write_gatt_char.await_args_list)
    assert {call.kwargs["response"] for call in client.write_gatt_char.await_args_list} == {route != "n1"}
    assert client.start_notify.await_args.args[0] is gatt.characteristics[1]
    assert controller.massage_timer_options == [10, 20, 30]

    for i, (detail, wire) in enumerate(zip(CONTROLS, controls.split(), strict=True)):
        client.write_gatt_char.reset_mock()
        if detail is None:
            await controller.stop_all()
        else:
            await controller.press(detail, save=i in range(15, 26, 2), duration_ms=100)
        stop = controls.split()[4]
        if detail is None:
            assert written(controller) == ["47" if stop == "6e" else "6e010047b6", stop]
        else:
            assert written(controller) == ([wire, stop] if i < 4 else [wire])

    # The live notify callback installs the V1 catalog and schedules seven queries.
    async def run_query(fn, **_kwargs):
        await fn(controller)

    coordinator.async_execute_controller_command = AsyncMock(side_effect=run_query)
    coordinator.entry.async_create_background_task.side_effect = (
        lambda _hass, coroutine, name: asyncio.create_task(coroutine, name=name)
    )
    client.write_gatt_char.reset_mock()
    client.start_notify.await_args.args[1](gatt.characteristics[1], bytearray.fromhex("6e900001b7"))
    assert controller._version_task is not None
    await controller._version_task
    assert written(controller) == queries.split()
    assert not controller.motor_control_specs
    assert not controller.massage_actions
    assert not controller.alarm_actions
    assert controller.auxiliary_actions == ("cb14d1", "cb1451")


@pytest.mark.parametrize(("side", "operand", "expected"), [(1, 0x24, "6e01012494"), (2, 0x6e, "6e01026edf")])
def test_garvee_shared_encoder_extra_sides(side, operand, expected):
    assert codec.function(operand, side).hex() == expected


@pytest.mark.parametrize("route", GARVEE.transports)
def test_garvee_each_complete_gatt_layout(route):
    from custom_components.adjustable_bed.beds.richmat_app.garvee import receiver_link

    gatt = service(route)
    link = receiver_link(SimpleNamespace(services=[gatt]))
    assert (link.tx, link.rx) == tuple(gatt.characteristics)
    assert link.single is (route == "n1")


@pytest.mark.parametrize(("first", "last"), [("n1", "w1"), ("w1", "n1")])
async def test_garvee_mixed_services_retain_earlier_bindings_and_last_format(coordinator, clocked, first, last):
    retained = service(first)
    coordinator.client.services = [retained, service(last)]
    controller = GarveeController(coordinator)
    await controller.start_notify()
    assert coordinator.client.start_notify.await_args.args[0] is retained.characteristics[1]
    assert all(call.args[0] is retained.characteristics[0] for call in coordinator.client.write_gatt_char.await_args_list)
    assert written(controller)[0] == ("00" if last == "n1" else "6e02010071")


@pytest.mark.parametrize("defect", ("no_notify", "write_command_only", "subscription_failed"))
async def test_garvee_no_startup_write_without_qualified_link(coordinator, defect):
    gatt = service("w1")
    client = coordinator.client
    client.services = [gatt]
    if defect == "no_notify":
        gatt.characteristics.pop()
    elif defect == "write_command_only":
        gatt.characteristics[0].properties[:] = ["write-without-response"]
    else:
        client.start_notify.side_effect = BleakError("cannot subscribe")
    controller = GarveeController(coordinator)
    with pytest.raises((BedNotConnectedError, BleakError)):
        await controller.start_notify()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(("switch_link", "writes"), [(False, ["6e01002493", "6e01006edd"]), (True, ["6e01002493"])])
async def test_release_is_cancel_safe_and_never_redirected(coordinator, clocked, switch_link, writes):
    client = coordinator.client
    client.services = [service("w1")]
    controller = GarveeController(coordinator)
    await controller.start_notify()
    client.write_gatt_char.reset_mock()
    await controller.hold_control("richmat_app_cb18d1", 50)
    assert written(controller) == []

    replacement = AsyncMock(is_connected=True)
    replacement.services = [service("w1")]

    async def cancel_on_movement(*_args, **_kwargs):
        coordinator.cancel_command.set()
        if switch_link:
            coordinator.client = replacement

    client.write_gatt_char.side_effect = cancel_on_movement
    with controller.side_scope("right"):
        if switch_link:
            with pytest.raises(ConnectionError):
                await controller.hold_control("richmat_app_cb18d1", 250)
        else:
            await controller.hold_control("richmat_app_cb18d1", 250)
    assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == writes
    replacement.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    ("payload", "event", "data"),
    [
        ("6e09010078", "clock_available", {}),
        ("6e0e00037f", "light_available", {}),
        ("6e1a000189", "aroma_available", {}),
        ("6e07010177", "alarm_saved", {}),
        ("6e07010278", "alarm_cancelled", {}),
        ("6e16010186", "music_available", {}),
        ("6e90c101c0", "detection_available", {}),
        ("6e2100008f", "snore_available", {}),
        ("6e900001b7", "common", {"version": 1}),
        ("6e901200c8", "common", {"bed_mode": 2}),
        ("6e90362a16", "common", {"no": 1, "status": 2, "angle": 42}),
        ("6e90a29cf4", "common", {"mode": 1, "massage1": 2, "massage2": 3, "massage3": 4}),
        ("6e200701000096", "group_1_0", {}),
        ("6e200702000097", "group_2_0", {}),
        ("6e200702000096", None, {}),
    ],
)
def test_garvee_corrected_receive_vectors(payload, event, data):
    received = []
    GarveeReceiver(lambda name, value: received.append((name, value))).feed(bytes.fromhex(payload))
    assert received == ([(event, data)] if event else [])


def test_garvee_common_boundaries_are_scoped_to_selected_app():
    garvee, richmat = [], []
    g = GarveeReceiver(lambda event, value: garvee.append((event, value)))
    r = Receiver(lambda event, value: richmat.append((event, value)))
    for chunk in ("6e480001b7", "6e900001b700", "6e9012c5006e09010078", "6e90a29cf4"):
        g.feed(bytes.fromhex(chunk))
    for chunk in ("6e900001b700", "6e90a29cf4"):
        r.pending.clear()
        r.feed(bytes.fromhex(chunk))
    assert garvee == [
        ("common", {"bed_mode": 2}), ("clock_available", {}),
        ("common", {"mode": 1, "massage1": 2, "massage2": 3, "massage3": 4}),
    ]
    assert richmat == [
        ("common", {"version": 1}),
        ("common", {"mode": 1, "massage1": 4, "massage2": 3, "massage3": 2}),
    ]


async def test_garvee_extended_massage_feedback_and_alarm(coordinator, clocked):
    controller = GarveeController(coordinator)
    client = coordinator.client
    client.services = [service("w1")]
    await controller.start_notify()
    notify = client.start_notify.await_args.args[1]
    rx = client.services[0].characteristics[1]

    def rx_frame(frame):
        notify(rx, bytearray.fromhex(frame))

    # Independent synthetic records built from the signed group 2 / 5 field reads.
    rx_frame("6e200b0201020104")
    assert coordinator.controller_state.get("garvee_head_massage") is None
    rx_frame("0203a8")
    assert coordinator.controller_state["garvee_head_massage"] == 4
    assert coordinator.controller_state["garvee_foot_massage"] == 3
    alarm = AlarmRequest(enabled=True, slot=2, hour=7, minute=45, weekdays=(0, 6),
                         wake_action="anti_snore", reference_time=datetime.fromisoformat("2024-01-02T03:04:05+00:00"))
    assert controller.alarm_capability is None
    rx_frame("6e2100008f")
    assert "snore_available" in controller.events and "snore" not in controller.features
    rx_frame("6e09010078")
    assert controller.alarm_capability.slots == 7
    client.write_gatt_char.reset_mock()
    await controller.configure_alarm(alarm)
    await controller.execute_request(Request("query", query="alarms"))
    rx_frame("6e200d0501020200072d4683a2")
    await controller.execute_request(Request("toggle_alarm", alarm_id=2, enabled=False))
    await controller.configure_alarm(replace(alarm, enabled=False))
    assert not controller.alarms
    rx_frame("6e90c101c0")
    await controller.execute_request(Request("detection"))
    await controller.execute_request(Request("detection", enabled=False))
    controller.on_disconnect()
    assert coordinator.controller_state.get("garvee_head_massage") is None
    assert controller.alarm_capability is None
    assert written(controller) == [
        "6e200d0501010200072d4683a1", "6e2008050100009c",
        "6e200d0501010200072d4682a0", "6e200805020102a0",
        "6e88c210c8", "6e0100006f",
    ]


@pytest.mark.parametrize("works", (True, False))
async def test_garvee_setup_probes_subscription_without_command(hass, coordinator, works):
    flow = AdjustableBedConfigFlow()
    flow.hass = hass
    client = coordinator.client
    client.services = [service("w1")]
    client.disconnect = AsyncMock(side_effect=lambda: setattr(client, "is_connected", False))
    if not works:
        client.start_notify.side_effect = BleakError("cannot subscribe")
    with (
        _patch_gate("garvee-proxy", -60, TransportClass.PROXY),
        patch("bleak_retry_connector.establish_connection", new=AsyncMock(return_value=client)),
        patch("custom_components.adjustable_bed.config_flow.discover_services",
              new=AsyncMock(return_value=True)),
    ):
        report = await flow._probe_capabilities(
            "AA:BB:CC:DD:EE:73", "auto", BED_TYPE_RICHMAT_APP, GARVEE_VARIANT,
        )
    assert report.garvee_receiver_valid is works, report.error
    client.write_gatt_char.assert_not_awaited()
    client.disconnect.assert_awaited_once()


async def test_garvee_search_saves_explicit_profile(hass):
    choice = bed_type_choice(BED_TYPE_RICHMAT_APP, GARVEE_VARIANT)
    assert any(row["value"] == choice and row["label"] == "Garvee app" for row in get_bed_type_options())
    flow = AdjustableBedConfigFlow()
    flow.hass = hass
    flow.context = {}
    flow._app_after_device = "manual_entry"
    result = await flow.async_step_select_app({CONF_BED_TYPE: choice})
    assert result["step_id"] == "manual_entry"
    with patch.object(flow, "async_step_setup_progress", new=AsyncMock(return_value={"step_id": "setup_progress"})):
        result = await flow.async_step_manual_entry({"address": "AA:BB:CC:DD:EE:73"})
        assert result["step_id"] == "profile_questions"
        assert flow._manual_data["protocol_variant"] == GARVEE_VARIANT
        result = await flow.async_step_profile_questions({"protocol_variant": GARVEE_VARIANT})
        assert result["step_id"] == "finish_settings"
        result = await flow.async_step_finish_settings({"name": "Garvee bed"})
    assert result["step_id"] == "setup_progress", result.get("errors")
    assert flow._pending_entry["protocol_variant"] == GARVEE_VARIANT


async def test_garvee_minimum_hold_with_real_monotonic_clock(coordinator, monkeypatch):
    client = coordinator.client
    client.services = [service("w1")]
    controller = GarveeController(coordinator)
    with monkeypatch.context() as startup:
        startup.setattr(richmat_app, "TICK", 0)
        startup.setattr(richmat_app, "PROBE", 0)
        await controller.start_notify()
    client.write_gatt_char.reset_mock()
    await controller.hold_control("richmat_app_cb18d1", 99)
    assert not written(controller)
    await controller.hold_control("richmat_app_cb18d1", 100)
    assert written(controller) == ["6e01002493", "6e01006edd"]


@pytest.mark.parametrize("release_requested", [True, False])
async def test_garvee_never_sends_motion_or_stop_when_first_tick_cannot_submit(
    coordinator, clocked, monkeypatch, release_requested,
):
    client = coordinator.client
    client.services = [service("w1")]
    controller = GarveeController(coordinator)
    await controller.start_notify()
    client.write_gatt_char.reset_mock()
    tick_ready = asyncio.Event()

    async def wait(_seconds, _cancel):
        tick_ready.set()
        return True

    monkeypatch.setattr(controller, "_wait", wait)
    async with controller._ble_lock:
        motion = asyncio.create_task(controller.hold_control("richmat_app_cb18d1", 100))
        # The timer has reached the write path while this task holds its lane.
        await tick_ready.wait()
        if release_requested:
            clocked[0] += 0.101
            coordinator.cancel_command.set()
        else:
            clocked[0] += 0.201
    await motion
    assert not written(controller)


async def test_garvee_releases_the_original_link_after_a_failed_movement_write(coordinator, clocked):
    client = coordinator.client
    gatt = service("w1")
    client.services = [gatt]
    controller = GarveeController(coordinator)
    await controller.start_notify()
    client.write_gatt_char.reset_mock()
    client.write_gatt_char.side_effect = [BleakError("movement write failed"), None]
    with pytest.raises(BleakError, match="movement write failed"):
        await controller.hold_control("richmat_app_cb18d1", 100)
    assert written(controller) == ["6e01002493", "6e01006edd"]
    assert all(call.args[0] is gatt.characteristics[0] for call in client.write_gatt_char.await_args_list)


def publish_alarm_report(receive, slot, *, direction, hour=7):
    frame = codec.record_20_len(5, 1, direction, (slot, 0, hour, 45, 70, 131))
    receive(None, bytearray(frame))


@pytest.fixture
async def runtime(hass, mock_coordinator_connected, mock_bleak_client, monkeypatch):
    entry = MockConfigEntry(
        domain=DOMAIN, title="Garvee",
        data={
            CONF_ADDRESS: "AA:BB:CC:DD:EE:73", CONF_NAME: "Garvee",
            CONF_BED_TYPE: BED_TYPE_RICHMAT_APP, CONF_PROTOCOL_VARIANT: GARVEE_VARIANT,
        },
    )
    entry.add_to_hass(hass)
    target = AdjustableBedCoordinator(hass, entry)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = target
    gatt = service("w1")
    for characteristic in gatt.characteristics:
        characteristic.descriptors = []
    mock_bleak_client.services = [gatt]
    mock_bleak_client.write_gatt_char = AsyncMock()
    mock_bleak_client.start_notify = AsyncMock()
    mock_bleak_client.stop_notify = AsyncMock()
    monkeypatch.setattr(richmat_app, "TICK", 0)
    monkeypatch.setattr(richmat_app, "PROBE", 0)
    await async_register_services(hass)
    with patch(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        return_value=([(target, "both")], []),
    ):
        yield target, mock_bleak_client
    await target.async_shutdown()


@pytest.mark.parametrize("cold_start", [True, False])
async def test_registered_first_alarm_waits_for_a_late_clock_reply(hass, runtime, cold_start):
    target, client = runtime
    timers = []

    def reply(receive):
        timers.append(asyncio.get_running_loop().call_later(
            0.05, receive, None, bytearray.fromhex("6e09010078"),
        ))

    if cold_start:
        client.start_notify.side_effect = lambda _char, receive: reply(receive)
    else:
        assert await target.async_connect()
        assert target.controller.alarm_capability is None
        client.write_gatt_char.reset_mock()
        reply(client.start_notify.await_args.args[1])
    try:
        await hass.services.async_call(DOMAIN, "set_alarm", {
            "device_id": "bed", "enabled": True, "slot": 2, "time": "07:45",
            "wake_action": "anti_snore", "weekdays": ["monday", "sunday"],
        }, blocking=True)
    finally:
        for timer in timers:
            timer.cancel()
    outgoing = [args.args[1].hex() for args in client.write_gatt_char.await_args_list]
    assert outgoing[-1:] == ["6e200d0501010200072d4683a1"]
    if cold_start:
        assert [outgoing[0], *outgoing[3:-1]] == STARTUP_P2.split()
    else:
        assert len(outgoing) == 1


async def test_registered_alarm_query_rejects_clock_reply_from_replaced_link(hass, runtime, monkeypatch):
    target, client = runtime
    assert await target.async_connect()
    stale = client.start_notify.await_args.args[1]
    await target.controller.start_notify()
    live = client.start_notify.await_args.args[1]
    client.write_gatt_char.reset_mock()
    monkeypatch.setattr(garvee, "CLOCK_REPLY_TIMEOUT", 0.02)
    data = {"device_id": "bed", "operation": "query", "query": "alarms"}
    asyncio.get_running_loop().call_soon(stale, None, bytearray.fromhex("6e09010078"))
    with pytest.raises(ServiceValidationError, match="did not report alarm support"):
        await hass.services.async_call(DOMAIN, "richmat_app", data, blocking=True)
    client.write_gatt_char.assert_not_awaited()
    live(None, bytearray.fromhex("6e09010078"))
    await hass.services.async_call(DOMAIN, "richmat_app", data, blocking=True)
    assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == ["6e2008050100009c"]


async def test_registered_toggle_accepts_an_unseen_slot_from_alarm_update(hass, runtime):
    target, client = runtime
    assert await target.async_connect()
    receive = client.start_notify.await_args.args[1]
    receive(None, bytearray.fromhex("6e09010078"))
    publish_alarm_report(receive, 2, direction=3)
    client.write_gatt_char.reset_mock()
    await hass.services.async_call(DOMAIN, "richmat_app", {
        "device_id": "bed", "operation": "toggle_alarm", "alarm_id": 2, "enabled": False,
    }, blocking=True)
    assert [args.args[1].hex() for args in client.write_gatt_char.await_args_list] == [
        "6e200d0501010200072d4682a0",
    ]


async def test_registered_alarm_query_exposes_all_reported_slots(hass, runtime):
    target, client = runtime
    assert await target.async_connect()
    controller = target.controller
    receive = client.start_notify.await_args.args[1]
    receive(None, bytearray.fromhex("6e09010078"))

    async def reply(_characteristic, frame, **_kwargs):
        if frame == bytes.fromhex("6e2008050100009c"):
            publish_alarm_report(receive, 2, direction=2)
            publish_alarm_report(receive, 1, direction=2, hour=8)

    client.write_gatt_char.side_effect = reply
    await hass.services.async_call(DOMAIN, "richmat_app", {
        "device_id": "bed", "operation": "query", "query": "alarms",
    }, blocking=True)
    spec = next(spec for spec in controller.controller_state_sensor_specs if spec.key == "garvee_alarms")
    sensor = AdjustableBedControllerStateSensor(target, spec)
    assert sensor.native_value == 2
    assert sensor.extra_state_attributes["alarms"] == [
        {"slot": 1, "time": "08:45", "enabled": True,
         "weekdays": ["monday", "sunday"], "wake_action": "anti_snore"},
        {"slot": 2, "time": "07:45", "enabled": True,
         "weekdays": ["monday", "sunday"], "wake_action": "anti_snore"},
    ]
    await target.async_disconnect("idle_timeout")
    assert sensor.native_value is None
    assert sensor.extra_state_attributes["alarms"] == []
