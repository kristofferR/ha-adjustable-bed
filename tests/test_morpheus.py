"""Morpheus manual admission, link-bound release, and live status routes."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.config_entries import SOURCE_RECONFIGURE, ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, services
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds import morpheus as runtime
from custom_components.adjustable_bed.bluetooth_freshness import (
    AdvertisementEvidence,
    FreshnessStatus,
)
from custom_components.adjustable_bed.button import ControllerActionButton, _button_entities_for
from custom_components.adjustable_bed.card import memory_card
from custom_components.adjustable_bed.const import (
    BED_TYPE_DIAGNOSTIC,
    BED_TYPE_MORPHEUS,
    CONF_BED_TYPE,
    CONF_CONNECTION_MODE,
    CONF_MORPHEUS_RECEIVER,
    DOMAIN,
    NORDIC_UART_READ_CHAR_UUID,
    NORDIC_UART_SERVICE_UUID,
    NORDIC_UART_WRITE_CHAR_UUID,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.pairing import standalone_only_app
from custom_components.adjustable_bed.profiles import morpheus as app
from custom_components.adjustable_bed.setup_operation import OperationOutcome, OperationResult
from custom_components.adjustable_bed.setup_questions import FlowContext, setup_profile_for
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress

ADDRESS = "AA:BB:CC:DD:EE:FF"
OTHER = "AA:BB:CC:DD:EE:01"
ENTRY_DATA = {
    CONF_ADDRESS: ADDRESS,
    CONF_BED_TYPE: BED_TYPE_MORPHEUS,
    CONF_MORPHEUS_RECEIVER: ADDRESS,
}
NOW = datetime(2026, 12, 1, 7, 8, 9)
MASSAGE_REPORT = bytearray.fromhex("a5 0b 0e 01 02 58 04 06 00 00 00 00 00 00 00 00 00")
ALARM_REPORT = bytearray.fromhex("a5 0c 0e 01 be 03 07 1e 00 01 00 00 00 00 00 00 00")
NEW_ALARM_REPORT = bytearray.fromhex("a5 0c 0e 01 84 08 06 2d 00 01 00 00 00 00 00 00 00")


class ServiceTable(list):
    def get_characteristic(self, handle):
        return next(
            (char for service in self for char in service.characteristics if char.handle == handle),
            None,
        )


def _client(*, write=("write-without-response",), notify=("notify",)):
    writer = SimpleNamespace(uuid=NORDIC_UART_WRITE_CHAR_UUID, properties=write, handle=2)
    notifier = SimpleNamespace(uuid=NORDIC_UART_READ_CHAR_UUID, properties=notify, handle=3)
    return SimpleNamespace(
        address=ADDRESS,
        is_connected=True,
        services=ServiceTable(
            [SimpleNamespace(uuid=NORDIC_UART_SERVICE_UUID, characteristics=[writer, notifier])]
        ),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        write_gatt_char=AsyncMock(),
        disconnect=AsyncMock(),
    )


def _writes(client):
    return [call.args[1] for call in client.write_gatt_char.await_args_list]


async def _connected(hass, monkeypatch, *, notify=("notify",), address=ADDRESS):
    monkeypatch.setattr(runtime.dt_util, "now", lambda: NOW)
    coordinator = AdjustableBedCoordinator(
        hass,
        MockConfigEntry(
            domain=DOMAIN,
            title="Bed",
            data={
                **ENTRY_DATA,
                CONF_ADDRESS: address,
                CONF_MORPHEUS_RECEIVER: address,
                CONF_CONNECTION_MODE: "always",
            },
        ),
    )
    client = coordinator._client = _client(notify=notify)
    client.address = address
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    controller = await create_controller(coordinator, BED_TYPE_MORPHEUS, None, client)
    assert isinstance(controller, runtime.MorpheusController)
    coordinator._controller = controller
    monkeypatch.setattr(coordinator, "async_ensure_connected", AsyncMock(return_value=True))
    monkeypatch.setattr(coordinator, "_async_refresh_controller_auth", AsyncMock())
    await controller.async_discover_capabilities()
    coordinator._position_connection_generation += 1
    with virtual_clock():
        await controller.async_on_connect(
            SimpleNamespace(async_start_notify=controller.start_notify)
        )
    return controller, coordinator, client


def _register_device(hass, coordinator):
    entry = coordinator.entry
    assert isinstance(entry, MockConfigEntry)
    entry.add_to_hass(hass)
    entry._async_set_state(hass, ConfigEntryState.LOADED, None)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    return dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, coordinator.address)}
    )


async def test_manual_route_requires_address_confirmation_and_has_no_discovery_hint(hass):
    data = {CONF_ADDRESS: ADDRESS, CONF_BED_TYPE: BED_TYPE_MORPHEUS}
    profile = setup_profile_for(data)
    assert profile is not None
    assert profile.errors(data, FlowContext(hass)) == {
        CONF_MORPHEUS_RECEIVER: "morpheus_confirmation_required"
    }
    assert standalone_only_app(BED_TYPE_MORPHEUS) == "Morpheus Bed"
    result = detect_bed_type_detailed(
        SimpleNamespace(
            name="Smartbed237004683",
            address=ADDRESS,
            service_uuids=[NORDIC_UART_SERVICE_UUID],
            manufacturer_data={},
        )
    )
    assert result.bed_type != BED_TYPE_MORPHEUS
    assert BED_TYPE_MORPHEUS not in (result.ambiguous_types or ())

    coordinator = AdjustableBedCoordinator(
        hass,
        MockConfigEntry(domain=DOMAIN, title="Bed", data={**data, CONF_MORPHEUS_RECEIVER: OTHER}),
    )
    with pytest.raises(BedNotConnectedError) as raised:
        await create_controller(coordinator, BED_TYPE_MORPHEUS, None, None)
    assert raised.value.translation_key == "morpheus_receiver"


@pytest.mark.parametrize(
    "defect", ["peer", "service", "duplicate-service", "duplicate-write", "write-mode", "status"]
)
async def test_rejects_wrong_or_ambiguous_gatt_before_transport_io(hass, defect):
    client = _client(
        write=("write",) if defect == "write-mode" else ("write-without-response",),
        notify=("read",) if defect == "status" else ("notify",),
    )
    service = client.services[0]
    if defect == "peer":
        client.address = OTHER
    elif defect == "service":
        service.uuid = NORDIC_UART_READ_CHAR_UUID
    elif defect == "duplicate-service":
        client.services.append(service)
    elif defect == "duplicate-write":
        service.characteristics.append(service.characteristics[0])
    coordinator = AdjustableBedCoordinator(
        hass, MockConfigEntry(domain=DOMAIN, title="Bed", data=ENTRY_DATA)
    )
    coordinator._client = client
    controller = await create_controller(coordinator, BED_TYPE_MORPHEUS, None, client)
    with pytest.raises(BedNotConnectedError):
        await controller.async_discover_capabilities()
    client.start_notify.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


async def test_setup_probe_subscribes_to_exact_status_channel_without_commands(hass, monkeypatch):
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    client = _client()
    evidence = AdvertisementEvidence(status=FreshnessStatus.FRESH)
    monkeypatch.setattr(config_flow, "async_gate_connection", lambda *a, **kw: (evidence, client))
    connect = AsyncMock(return_value=client)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    monkeypatch.setattr(config_flow, "client_source", lambda client: None)
    monkeypatch.setattr(config_flow, "async_prepare_fresh_proxy_gatt", AsyncMock(return_value=None))
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)

    report = await flow._probe_capabilities(ADDRESS, "auto", BED_TYPE_MORPHEUS)
    assert not report.morpheus_receiver_valid
    connect.assert_not_awaited()
    report = await flow._probe_capabilities(
        ADDRESS, "auto", BED_TYPE_MORPHEUS, morpheus_confirmed_address=ADDRESS.lower()
    )
    assert report.morpheus_receiver_valid, report.error
    assert connect.await_args.kwargs["use_services_cache"] is False
    _, notifier = client.services[0].characteristics
    assert client.start_notify.await_args.args[0] is notifier
    client.stop_notify.assert_awaited_once_with(notifier)
    client.disconnect.assert_awaited_once()
    client.write_gatt_char.assert_not_awaited()


async def test_setup_cannot_skip_the_receiver_check(hass, monkeypatch):
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    flow._pending_entry = dict(ENTRY_DATA)
    flow.async_begin_operation()
    create = AsyncMock(return_value={"type": FlowResultType.CREATE_ENTRY})
    monkeypatch.setattr(flow, "_async_create_selected_app_entry", create)
    flow.operation.result = OperationResult(
        outcome=OperationOutcome.CONNECTION_FAILED,
        payload=config_flow.CapabilityReport(device_found=True, connected=True),
    )
    assert (await flow.async_step_verify_connection())["type"] == FlowResultType.FORM
    assert (await flow.async_step_verify_connection({"action": "finish"}))[
        "type"
    ] == FlowResultType.FORM
    create.assert_not_awaited()
    flow.operation.result = OperationResult(
        outcome=OperationOutcome.SUCCESS,
        payload=config_flow.CapabilityReport(
            device_found=True, connected=True, morpheus_receiver_valid=True
        ),
    )
    assert (await flow.async_step_verify_connection({}))["type"] == FlowResultType.CREATE_ENTRY


@pytest.mark.parametrize("verified", [True, False])
async def test_reconfigure_requires_new_receiver_confirmation(
    hass, enable_custom_integrations, monkeypatch, verified
):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Bed",
        unique_id=ADDRESS,
        version=5,
        data={CONF_ADDRESS: ADDRESS, CONF_BED_TYPE: BED_TYPE_DIAGNOSTIC},
    )
    entry.add_to_hass(hass)
    flow = hass.config_entries.flow
    result = await flow.async_init(
        DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id}
    )
    flow_id = result["flow_id"]
    probe = AsyncMock(
        return_value=config_flow.CapabilityReport(
            device_found=True, connected=True, morpheus_receiver_valid=verified
        )
    )
    monkeypatch.setattr(config_flow.AdjustableBedConfigFlow, "_probe_capabilities", probe)
    monkeypatch.setattr(
        config_flow.AdjustableBedConfigFlow, "_verification_possible", lambda _: True
    )
    result = await flow.async_configure(flow_id, {CONF_BED_TYPE: BED_TYPE_MORPHEUS})
    assert result["step_id"] == "profile_questions"
    probe.assert_not_awaited()
    result = await flow.async_configure(flow_id, {CONF_MORPHEUS_RECEIVER: ADDRESS})
    result = await _advance_progress(hass, result)
    assert result["step_id"] == ("migration_confirm" if verified else "migration_check_failed")
    assert probe.await_args.kwargs["morpheus_confirmed_address"] == ADDRESS
    assert entry.data[CONF_BED_TYPE] == BED_TYPE_DIAGNOSTIC
    flow.async_abort(flow_id)


@pytest.mark.parametrize("notify", [("notify",), ("indicate",)])
async def test_startup_and_movement_use_exact_roles_and_release(hass, monkeypatch, notify):
    controller, coordinator, client = await _connected(hass, monkeypatch, notify=notify)
    buttons = _button_entities_for(hass, coordinator)
    assert len({button.unique_id for button in buttons}) == len(buttons)
    (release,) = (
        button
        for button in buttons
        if button.unique_id == coordinator.entity_unique_id("release_held_control")
    )
    assert release.translation_key == "release_held_control"
    assert not release.entity_registry_visible_default
    assert controller.motor_control_specs
    for motor in controller.motor_control_specs:
        assert motor.hold is not None
        assert motor.hold.release_button_key == "release_held_control"
    writer, notifier = client.services[0].characteristics
    assert client.start_notify.await_args.args[0] is notifier
    assert _writes(client) == [bytes.fromhex("07 04 1a 0c 01 02 07 08 09"), b"\0\xb0", b"\0\xb0"]
    client.write_gatt_char.reset_mock()
    times = []
    with virtual_clock():
        loop = asyncio.get_running_loop()
        start = loop.time()
        client.write_gatt_char.side_effect = lambda *_a, **_kw: times.append(
            round((loop.time() - start) * 1000)
        )
        await controller.hold_control("back_up", 650)
    assert times == [0, 300, 600, 750]
    assert _writes(client) == [bytes.fromhex("05 02 00 00 00 01 00")] * 3 + [app.STOP]
    assert all(
        call.args[0] is writer and call.kwargs == {"response": False}
        for call in client.write_gatt_char.await_args_list
    )


async def test_cancelled_hold_releases_before_the_next_press(hass, monkeypatch):
    controller, coordinator, client = await _connected(hass, monkeypatch)
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        movement = asyncio.create_task(controller.hold_control("legs_up", 3000))
        await asyncio.sleep(0.15)
        movement.cancel()
        with pytest.raises(asyncio.CancelledError):
            await movement
        await controller.lights_toggle()
    assert _writes(client) == [
        bytes.fromhex("05 02 00 00 00 04 00"),
        app.STOP,
        bytes.fromhex("05 02 00 02 00 00 00"),
        app.STOP,
    ]
    assert coordinator.client is client


async def test_pending_release_and_old_status_cannot_cross_a_generation(hass, monkeypatch):
    controller, coordinator, old = await _connected(hass, monkeypatch)
    old.write_gatt_char.reset_mock()
    assert old.start_notify.await_args is not None
    sender, old_notify = old.start_notify.await_args.args
    publish = Mock()
    monkeypatch.setattr(controller, "forward_controller_state_updates", publish)
    new = _client()
    with virtual_clock():
        movement = asyncio.create_task(controller.hold_control("back_down", 300))
        await asyncio.sleep(0.35)
        coordinator._position_connection_generation += 1
        coordinator._client = new
        old_notify(sender, MASSAGE_REPORT)
        await movement
    assert _writes(old) == [bytes.fromhex("05 02 00 00 00 02 00")]
    new.write_gatt_char.assert_not_awaited()
    publish.assert_not_called()


@pytest.mark.parametrize("active_hold", [False, True], ids=["after-preset", "active-hold"])
@pytest.mark.parametrize("replace_link", [False, True], ids=["same-link", "replacement-link"])
async def test_public_stop_stays_on_the_admitted_link(hass, monkeypatch, active_hold, replace_link):
    controller, coordinator, client = await _connected(hass, monkeypatch)
    device = _register_device(hass, coordinator)
    await services.async_register_services(hass)
    client.write_gatt_char.reset_mock()

    async def call(action, **data):
        await hass.services.async_call(
            DOMAIN, action, {"device_id": device.id, **data}, blocking=True
        )

    stop_admitted = asyncio.Event()
    admit_stop = coordinator.command_scheduler.admit_stop

    def admit(*args, **kwargs):
        task = admit_stop(*args, **kwargs)
        stop_admitted.set()
        return task

    monkeypatch.setattr(coordinator.command_scheduler, "admit_stop", admit)
    finish_write = asyncio.Event()
    movement = None
    replacement = None
    with virtual_clock():
        if active_hold:
            write_started = asyncio.Event()

            async def hold_write(_char, frame, *, response):
                if frame != app.STOP:
                    write_started.set()
                    await finish_write.wait()

            client.write_gatt_char.side_effect = hold_write
            movement = asyncio.create_task(call("hold_control", control="back_up", duration=3))
            await asyncio.wait_for(write_started.wait(), 2)
            expected = [bytes.fromhex("05 02 00 00 00 01 00")]
        else:
            await call("goto_preset", preset=1)
            expected = [bytes.fromhex("05 02 00 01 00 00 00"), app.STOP]
            await coordinator._command_lock.acquire()

        coordinator.async_ensure_connected.reset_mock()
        stop = asyncio.create_task(call("stop_all"))
        try:
            await asyncio.wait_for(stop_admitted.wait(), 2)
            assert coordinator._command_lock.locked()
            assert not stop.done()
            if replace_link:
                client.is_connected = False
                controller.on_disconnect()
                replacement = coordinator._client = _client()
                replacement.disconnect.side_effect = lambda: setattr(
                    replacement, "is_connected", False
                )
                coordinator._position_connection_generation += 1
                new_controller = await create_controller(
                    coordinator, BED_TYPE_MORPHEUS, None, replacement
                )
                coordinator._controller = new_controller
                await new_controller.async_discover_capabilities()
                await new_controller.async_on_connect(
                    SimpleNamespace(async_start_notify=new_controller.start_notify)
                )
                replacement.write_gatt_char.reset_mock()
        finally:
            if active_hold:
                finish_write.set()
            else:
                coordinator._command_lock.release()

        (result,) = await asyncio.gather(stop, return_exceptions=True)
        if movement is not None:
            await movement

    if replacement is not None:
        replacement.write_gatt_char.assert_not_awaited()
        assert isinstance(result, BedNotConnectedError)
    else:
        assert result is None
        # A position runs on after its release, so Stop taps Head up first.
        expected += [app.STOP] if active_hold else [app.control_frame("Head up"), app.STOP]
    assert _writes(client) == expected
    coordinator.async_ensure_connected.assert_not_awaited()


async def test_recalls_release_and_memory_programming_requires_confirmation(hass, monkeypatch):
    controller, coordinator, client = await _connected(hass, monkeypatch)
    client.write_gatt_char.reset_mock()
    saves = [
        entity
        for entity in _button_entities_for(hass, coordinator)
        if entity.unique_id == coordinator.entity_unique_id("program_memory_1")
    ]
    assert len(saves) == 1
    (save,) = saves
    assert isinstance(save, ControllerActionButton)
    assert save._card == memory_card(1, save=True)
    assert save.extra_state_attributes == {"requires_confirmation": True}
    with virtual_clock():
        await controller.preset_reading()
        with pytest.raises(ServiceValidationError):
            await save.async_press()
        with pytest.raises(ServiceValidationError):
            await save.async_press_confirmed(False)
        with pytest.raises(ServiceValidationError):
            await controller.hold_control("memory_1", app.MEMORY_HOLD_MS)
        await save.async_press_confirmed(True)
        reset = next(
            entity
            for entity in _button_entities_for(hass, coordinator)
            if entity.unique_id == coordinator.entity_unique_id("morpheus_reset_memory")
        )
        assert isinstance(reset, ControllerActionButton)
        assert reset.extra_state_attributes == {"requires_confirmation": True}
        await reset.async_press_confirmed(True)
    assert _writes(client) == [
        bytes.fromhex("05 02 00 00 20 00 00"),
        app.STOP,
        *([bytes.fromhex("05 02 00 01 00 00 00")] * 21),
        app.STOP,
        *([bytes.fromhex("05 02 08 00 10 00 00")] * 21),
        app.STOP,
    ]


async def test_massage_followups_decode_state_without_a_stop_write(hass, monkeypatch):
    controller, _, client = await _connected(hass, monkeypatch)
    client.write_gatt_char.reset_mock()
    sender, receive = client.start_notify.await_args.args
    publish = Mock()
    monkeypatch.setattr(controller, "forward_controller_state_updates", publish)
    times = []
    with virtual_clock():
        loop = asyncio.get_running_loop()
        start = loop.time()

        async def write(_char, frame, *, response):
            times.append(round((loop.time() - start) * 1000))
            if frame == app.MASSAGE_QUERY:
                receive(sender, MASSAGE_REPORT)

        client.write_gatt_char.side_effect = write
        await controller.massage_intensity_down()
    assert times == [0, 300, 600, 900]
    assert _writes(client) == [bytes.fromhex("05 02 01 80 00 00 00"), *([app.MASSAGE_QUERY] * 3)]
    publish.assert_called_with(
        runtime.MASSAGE_ACTIVE(True),
        runtime.MASSAGE_INTENSITY(3),
        runtime.MASSAGE_MODE(4),
        runtime.MASSAGE_TIMER_MINUTES(10),
    )


@pytest.mark.parametrize(
    ("weekdays", "expected"),
    [
        (["monday", "tuesday", "wednesday", "thursday", "friday"], "07 05 be 01 07 1e 00 01 00"),
        ([], "07 05 04 01 07 1e 00 01 00"),
    ],
    ids=["recurring", "once"],
)
async def test_set_alarm_service_preserves_the_app_repeat_mode(
    hass, monkeypatch, weekdays, expected
):
    _, coordinator, client = await _connected(hass, monkeypatch)
    await services.async_register_services(hass)
    monkeypatch.setattr(
        services, "_resolve_sided_targets", lambda *_: ([(coordinator, "both")], [])
    )
    client.write_gatt_char.reset_mock()
    with virtual_clock():
        await hass.services.async_call(
            DOMAIN,
            "set_alarm",
            {
                "device_id": "bed",
                "enabled": True,
                "time": "07:30:00",
                "weekdays": weekdays,
                "wake_action": "zero_g",
            },
            blocking=True,
        )
    assert _writes(client) == [bytes.fromhex(expected)] * 2 + [app.ALARM_QUERY] * 3


@pytest.mark.parametrize("right_has_report", [True, False])
async def test_alarm_disable_preflights_every_receiver_before_first_setting(
    hass, monkeypatch, right_has_report
):
    left, left_coordinator, left_client = await _connected(hass, monkeypatch)
    _, right_coordinator, right_client = await _connected(hass, monkeypatch, address=OTHER)
    await services.async_register_services(hass)
    monkeypatch.setattr(
        services,
        "_resolve_sided_targets",
        lambda *_: ([(left_coordinator, "both"), (right_coordinator, "both")], []),
    )
    trace = []
    publish = Mock()
    monkeypatch.setattr(left, "forward_controller_state_updates", publish)

    def record_queries(client, report):
        sender, receive = client.start_notify.await_args.args

        async def write(_char, frame, *, response):
            trace.append((client.address, frame))
            if frame == app.ALARM_QUERY and report is not None:
                receive(sender, report)

        client.write_gatt_char.side_effect = write

    record_queries(left_client, ALARM_REPORT)
    record_queries(right_client, NEW_ALARM_REPORT if right_has_report else None)

    async def disable():
        await hass.services.async_call(
            DOMAIN, "set_alarm", {"device_id": ["left", "right"], "enabled": False}, blocking=True
        )

    preflight = [(ADDRESS, app.ALARM_QUERY), (OTHER, app.ALARM_QUERY)]
    with virtual_clock():
        if not right_has_report:
            with pytest.raises(ServiceValidationError, match="valid alarm settings"):
                await disable()
            assert trace == preflight
            return
        await disable()
    assert trace == preflight + [
        (address, frame)
        for address, setting in (
            (ADDRESS, "07 05 be 03 07 1e 00 00 00"),
            (OTHER, "07 05 84 08 06 2d 00 00 00"),
        )
        for frame in [bytes.fromhex(setting)] * 2 + [app.ALARM_QUERY] * 3
    ]
    publish.assert_called_with(
        runtime.ALARM_ENABLED(True),
        runtime.ALARM_TIME("07:30"),
        runtime.ALARM_WEEKDAYS(("monday", "tuesday", "wednesday", "thursday", "friday")),
        runtime.ALARM_WAKE_ACTION("tv"),
    )


async def test_alarm_disable_rejects_a_record_from_an_ended_session(hass, monkeypatch):
    controller, coordinator, client = await _connected(hass, monkeypatch)
    sender, receive = client.start_notify.await_args.args
    client.write_gatt_char.side_effect = lambda *_a, **_kw: receive(sender, ALARM_REPORT)
    request = AlarmRequest(enabled=False, reference_time=NOW)
    with virtual_clock():
        await controller.check_alarm(request)
        identity = controller.alarm_record_identity(request)
        assert identity is not None
        replacement = coordinator._client = _client()
        await controller.async_discover_capabilities()
        coordinator._position_connection_generation += 1
        await controller.async_on_connect(
            SimpleNamespace(async_start_notify=controller.start_notify)
        )
    replacement.write_gatt_char.reset_mock()
    with pytest.raises(ServiceValidationError, match="valid alarm settings"):
        await controller.configure_alarm(replace(request, record_identity=identity))
    replacement.write_gatt_char.assert_not_awaited()


async def test_alarm_disable_uses_the_latest_report_seen_during_its_query(hass, monkeypatch):
    _, coordinator, client = await _connected(hass, monkeypatch)
    await services.async_register_services(hass)
    monkeypatch.setattr(
        services, "_resolve_sided_targets", lambda *_: ([(coordinator, "both")], [])
    )
    sender, receive = client.start_notify.await_args.args
    client.write_gatt_char.reset_mock()

    async def write(_char, frame, *, response):
        if frame == app.ALARM_QUERY:
            receive(sender, ALARM_REPORT)
            receive(sender, NEW_ALARM_REPORT)

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await hass.services.async_call(
            DOMAIN, "set_alarm", {"device_id": "bed", "enabled": False}, blocking=True
        )
    assert _writes(client) == [
        app.ALARM_QUERY,
        *([bytes.fromhex("07 05 84 08 06 2d 00 00 00")] * 2),
        *([app.ALARM_QUERY] * 3),
    ]


async def test_alarm_disable_rechecks_a_peer_changed_during_the_last_preflight(hass, monkeypatch):
    receivers = [
        await _connected(hass, monkeypatch, address=address)
        for address in (ADDRESS, OTHER, "AA:BB:CC:DD:EE:02")
    ]
    await services.async_register_services(hass)
    monkeypatch.setattr(
        services,
        "_resolve_sided_targets",
        lambda *_: ([(coordinator, "both") for _, coordinator, _ in receivers], []),
    )
    clients = [client for _, _, client in receivers]
    peer_sender, peer_receive = clients[1].start_notify.await_args.args

    def record_queries(client, *, supersede_peer):
        sender, receive = client.start_notify.await_args.args
        client.write_gatt_char.reset_mock()

        async def write(_char, frame, *, response):
            if frame == app.ALARM_QUERY:
                if supersede_peer:
                    peer_receive(peer_sender, NEW_ALARM_REPORT)
                receive(sender, ALARM_REPORT)

        client.write_gatt_char.side_effect = write

    for client in clients:
        record_queries(client, supersede_peer=client is clients[-1])
    with virtual_clock(), pytest.raises(ServiceValidationError) as raised:
        await hass.services.async_call(
            DOMAIN,
            "set_alarm",
            {"device_id": ["first", "second", "third"], "enabled": False},
            blocking=True,
        )
    assert [_writes(client) for client in clients] == [[app.ALARM_QUERY]] * 3
    assert raised.value.translation_key == "bed_changed"


async def test_alarm_disable_rechecks_its_record_on_the_write_lane(hass, monkeypatch):
    controller, coordinator, client = await _connected(hass, monkeypatch)
    await services.async_register_services(hass)
    monkeypatch.setattr(
        services, "_resolve_sided_targets", lambda *_: ([(coordinator, "both")], [])
    )
    sender, receive = client.start_notify.await_args.args
    client.write_gatt_char.reset_mock()
    client.write_gatt_char.side_effect = lambda *_a, **_kw: receive(sender, ALARM_REPORT)
    original_lane = controller._gatt_write_lane

    @asynccontextmanager
    async def lane(skip_if_busy):
        async with original_lane(skip_if_busy) as acquired:
            if _writes(client) == [app.ALARM_QUERY]:
                receive(sender, NEW_ALARM_REPORT)
            yield acquired

    monkeypatch.setattr(controller, "_gatt_write_lane", lane)
    with virtual_clock(), pytest.raises(ServiceValidationError) as raised:
        await hass.services.async_call(
            DOMAIN, "set_alarm", {"device_id": "bed", "enabled": False}, blocking=True
        )
    assert _writes(client) == [app.ALARM_QUERY]
    assert raised.value.translation_key == "morpheus_alarm_unavailable"


async def test_alarm_disable_rechecks_a_peer_while_waiting_for_the_first_gatt_lock(
    hass, monkeypatch
):
    first, first_coordinator, first_client = await _connected(hass, monkeypatch)
    _, peer_coordinator, peer_client = await _connected(hass, monkeypatch, address=OTHER)
    await services.async_register_services(hass)
    device_ids = []
    for coordinator, client in ((first_coordinator, first_client), (peer_coordinator, peer_client)):
        device_ids.append(_register_device(hass, coordinator).id)
        sender, receive = client.start_notify.await_args.args
        client.write_gatt_char.reset_mock()
        client.write_gatt_char.side_effect = lambda *_a, sender=sender, receive=receive, **_kw: (
            receive(sender, ALARM_REPORT)
        )

    peer_sender, peer_receive = peer_client.start_notify.await_args.args
    original_lane = first._gatt_write_lane

    def notify_and_release():
        try:
            peer_receive(peer_sender, NEW_ALARM_REPORT)
        finally:
            first._ble_lock.release()

    @asynccontextmanager
    async def lane(skip_if_busy):
        if _writes(first_client) == [app.ALARM_QUERY]:
            await first._ble_lock.acquire()
            asyncio.get_running_loop().call_soon(notify_and_release)
        async with original_lane(skip_if_busy) as acquired:
            yield acquired

    monkeypatch.setattr(first, "_gatt_write_lane", lane)
    with virtual_clock(), pytest.raises(ServiceValidationError) as raised:
        await hass.services.async_call(
            DOMAIN, "set_alarm", {"device_id": device_ids, "enabled": False}, blocking=True
        )

    assert raised.value.translation_key == "bed_changed"
    assert _writes(first_client) == _writes(peer_client) == [app.ALARM_QUERY]


async def test_alarm_disable_cannot_repeat_its_setting_on_a_replacement_link(hass, monkeypatch):
    _, coordinator, client = await _connected(hass, monkeypatch)
    await services.async_register_services(hass)
    monkeypatch.setattr(
        services, "_resolve_sided_targets", lambda *_: ([(coordinator, "both")], [])
    )
    sender, receive = client.start_notify.await_args.args
    client.write_gatt_char.reset_mock()
    replacement = _client()

    async def write(_char, frame, *, response):
        if frame == app.ALARM_QUERY:
            receive(sender, ALARM_REPORT)
        else:
            coordinator._client = replacement
            coordinator._position_connection_generation += 1

    client.write_gatt_char.side_effect = write
    with virtual_clock(), pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            DOMAIN, "set_alarm", {"device_id": "bed", "enabled": False}, blocking=True
        )
    assert _writes(client) == [app.ALARM_QUERY, bytes.fromhex("07 05 be 03 07 1e 00 00 00")]
    replacement.write_gatt_char.assert_not_awaited()
