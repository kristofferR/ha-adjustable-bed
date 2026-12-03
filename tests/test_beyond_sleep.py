"""Beyond Sleep vectors, explicit entry admission, and gesture lifecycles."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from bleak.exc import BleakError
from habluetooth.wrappers import HaBleakClientWrapper
from homeassistant.config_entries import SOURCE_RECONFIGURE
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.beyond_sleep import (
    BeyondSleepBaseController,
    VibraSonicController,
)
from custom_components.adjustable_bed.codec import okin_5a, vibra_sonic
from custom_components.adjustable_bed.command_scheduler import (
    CommandKind,
    CommandOutcome,
    HoldLease,
)
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profiles import beyond_sleep as app
from custom_components.adjustable_bed.services import async_register_services
from custom_components.adjustable_bed.setup_questions import FlowContext, setup_profile_for
from scripts.wire_snapshot import FakeServices
from tests.beyond_sleep_vectors import ACCESSORY, BASE, STARTUP
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _fresh_gate, _PatchGate
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_detection import _make_service_info
from tests.test_vmatbasic_public import close

ADDRESS = "AA:BB:CC:DD:EE:FF"
REVISION = const.DEVICE_INFO_CHARS["software_revision"]
MANUFACTURER = const.DEVICE_INFO_CHARS["manufacturer_name"]
LAYOUTS = json.loads((Path(__file__).parent / "fixtures/wire_snapshot_layouts.json").read_text())
ACCESSORY_FRAMES = {key: bytes.fromhex(frame) for key, _, frame in ACCESSORY}


@pytest.mark.parametrize("key,opcode,mask", BASE, ids=[row[0] for row in BASE])
def test_frozen_base_operands(key, opcode, mask):
    frame = app.BASE_KEYS[key].frame
    assert frame(app.BaseDialect.OPCODE) == bytes.fromhex(opcode)
    assert frame(app.BaseDialect.MASK) == bytes.fromhex(mask)


@pytest.mark.parametrize("key,word,packet", ACCESSORY, ids=[row[0] for row in ACCESSORY])
def test_frozen_accessory_literals(key, word, packet):
    assert vibra_sonic.command(word) == bytes.fromhex(packet)
    if key in app.ACCESSORY_KEYS:
        assert app.ACCESSORY_KEYS[key] == word


def test_catalog_contains_only_direct_bed_controls():
    assert set(app.BASE_KEYS) == {key for key, _, _ in BASE}
    assert set(app.ACCESSORY_KEYS) == {
        "power", "mode", "mode_long", "vibration_up", "vibration_down", "vibration_toggle",
    }
    assert bytes.fromhex(STARTUP) == okin_5a.WAKE


def _data(bed_type):
    return {
        CONF_ADDRESS: ADDRESS,
        CONF_NAME: "Beyond Sleep",
        const.CONF_BED_TYPE: bed_type,
        const.CONF_BEYOND_SLEEP_RECEIVER: ADDRESS,
    }


def _client(layout=const.BED_TYPE_BEYOND_SLEEP, *, manufacturer=b"STAR"):
    calls = Mock()

    async def read(char):
        return bytearray(manufacturer if char.uuid == MANUFACTURER else b"1.2.3")

    client = SimpleNamespace(
        address=ADDRESS,
        is_connected=True,
        services=FakeServices(LAYOUTS[layout]),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
        read_gatt_char=AsyncMock(side_effect=read),
        write_gatt_char=AsyncMock(),
        disconnect=AsyncMock(),
    )
    for key in ("start_notify", "read_gatt_char", "write_gatt_char"):
        calls.attach_mock(getattr(client, key), key)
    client.calls = calls
    client.disconnect.side_effect = lambda: setattr(client, "is_connected", False)
    return client


async def _open(controller, coordinator):
    await controller.async_discover_capabilities()
    client = coordinator.client
    await controller.async_on_connect(SimpleNamespace(
        async_start_notify=controller.start_notify,
        is_current=lambda: coordinator.client is client and client.is_connected,
    ))


def _capture(client, tx):
    frames = []

    async def write(char, frame, *, response):
        assert char is client.services.get_characteristic(tx)
        assert response is False
        frames.append((round(asyncio.get_running_loop().time() * 1000), frame))

    client.write_gatt_char.side_effect = write
    return frames


@pytest.mark.parametrize(
    "manufacturer,opcode",
    [(b"star", True), (b"StAr", True), (b"", False), (b"OKIN", False),
     (b"STAR\0", False), (b"STAR ", False), (None, False)],
)
async def test_startup_selects_exact_dialect_and_uses_original_handles(manufacturer, opcode):
    layout = "beyond_sleep:no_manufacturer" if manufacturer is None else const.BED_TYPE_BEYOND_SLEEP
    client = _client(layout, manufacturer=manufacturer)
    coordinator = _FactoryCoordinator()
    coordinator.client = client
    coordinator.entry.data = _data(const.BED_TYPE_BEYOND_SLEEP)
    coordinator.record_command_trace = Mock()
    controller = await create_controller(coordinator, const.BED_TYPE_BEYOND_SLEEP, None, client)
    frames = _capture(client, app.BASE_TRANSPORT.write_uuid)
    vector_index = 1 if opcode else 2
    head = bytes.fromhex(BASE[0][vector_index])
    stop = bytes.fromhex(BASE[6][vector_index])

    with virtual_clock():
        await _open(controller, coordinator)
        assert [(row[0], row.args[0].uuid) for row in client.calls.mock_calls] == [
            ("read_gatt_char", REVISION),
            ("start_notify", app.BASE_TRANSPORT.notify_uuid),
            ("write_gatt_char", app.BASE_TRANSPORT.write_uuid),
            *([("read_gatt_char", MANUFACTURER)] if manufacturer is not None else []),
        ]
        await controller.hold_control("head_up", 245)
    assert frames == [(0, okin_5a.WAKE), (0, head), (100, head), (200, head), (245, stop)]
    assert controller.protocol_diagnostics["software_revision"] == "1.2.3"


@pytest.mark.parametrize("failure", [BleakError("read denied"), TimeoutError()])
async def test_manufacturer_read_failure_never_enables_base_controls(failure):
    client = _client()
    coordinator = _FactoryCoordinator()
    coordinator.client = client
    coordinator.entry.data = _data(const.BED_TYPE_BEYOND_SLEEP)
    coordinator.record_command_trace = Mock()
    controller = BeyondSleepBaseController(coordinator)
    frames = _capture(client, app.BASE_TRANSPORT.write_uuid)
    client.read_gatt_char.side_effect = [b"1.2", failure]
    with virtual_clock():
        with pytest.raises(BedNotConnectedError) as error:
            await _open(controller, coordinator)
        assert error.value.translation_key == "beyond_sleep_manufacturer"
        with pytest.raises(BedNotConnectedError):
            await controller.move_head_up()
    assert frames == [(0, okin_5a.WAKE)]


@pytest.mark.parametrize("defect", ["peer", "confirmation", "write_mode", "receive", "revision", "duplicate"])
async def test_bad_endpoint_or_confirmation_rejects_before_startup(defect):
    client = _client()
    coordinator = _FactoryCoordinator()
    coordinator.client = client
    coordinator.entry.data = _data(const.BED_TYPE_BEYOND_SLEEP)
    uart = client.services.get_service(app.BASE_TRANSPORT.service_uuid)
    info = client.services.get_service(const.DEVICE_INFO_SERVICE_UUID)
    if defect == "peer":
        client.address = "00:00:00:00:00:01"
    elif defect == "confirmation":
        coordinator.entry.data.pop(const.CONF_BEYOND_SLEEP_RECEIVER)
    elif defect == "write_mode":
        uart.characteristics[0].properties = ["write"]
    elif defect == "receive":
        uart.characteristics.pop()
    elif defect == "revision":
        info.characteristics.pop(0)
    else:
        uart.characteristics.append(uart.characteristics[0])
    with pytest.raises(BedNotConnectedError):
        await _open(BeyondSleepBaseController(coordinator), coordinator)
    assert not client.calls.mock_calls


@pytest.mark.parametrize("reconnect", [False, True])
async def test_public_stop_settles_one_release_on_the_original_link(hass, reconnect):
    kind = const.BED_TYPE_BEYOND_SLEEP
    coordinator = AdjustableBedCoordinator(hass, MockConfigEntry(domain=const.DOMAIN, data=_data(kind)))
    original = coordinator._client = _client()
    successor = _client(manufacturer=b"OKIN")
    controller = coordinator._controller = await create_controller(coordinator, kind, None, original)
    wrote_motion = asyncio.Event()
    finish_motion = asyncio.Event()
    up = bytes.fromhex(BASE[0][1])
    stop = bytes.fromhex(BASE[6][1])

    async def write(_char, frame, *, response):
        assert not response
        if frame == up:
            wrote_motion.set()
            await finish_motion.wait()

    original.write_gatt_char.side_effect = write
    try:
        await _open(controller, coordinator)
        original.write_gatt_char.reset_mock()
        move = asyncio.create_task(coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.hold_control("head_up", 1000),
        ))
        await asyncio.wait_for(wrote_motion.wait(), 2)
        requested_stop = coordinator.admit_stop_command()
        if reconnect:
            coordinator._client = successor
            coordinator._controller = await create_controller(coordinator, kind, None, successor)
            await _open(coordinator._controller, coordinator)
            successor.write_gatt_char.reset_mock()
        finish_motion.set()
        await move
        if reconnect:
            with pytest.raises(BedNotConnectedError):
                await requested_stop
            successor.write_gatt_char.assert_not_awaited()
        else:
            await requested_stop
        assert [call.args[1] for call in original.write_gatt_char.await_args_list] == (
            [up] if reconnect else [up, stop]
        )
    finally:
        finish_motion.set()
        await close(coordinator)


@pytest.mark.parametrize(
    "control,duration,action,offsets",
    [
        ("vibration_up", 400, "vibration_up", [400]),
        ("vibration_down", 2210, "vibration_down", [1500, 1750, 2000]),
        ("mode", 500, "mode", [500]),
        ("mode", 2200, "mode_long", [1500]),
    ],
)
async def test_accessory_bounded_gestures(control, duration, action, offsets):
    client = _client(const.BED_TYPE_VIBRA_SONIC)
    coordinator = _FactoryCoordinator()
    coordinator.client = client
    coordinator.entry.data = _data(const.BED_TYPE_VIBRA_SONIC)
    coordinator.record_command_trace = Mock()
    controller = VibraSonicController(coordinator)
    frames = _capture(client, vibra_sonic.WRITE)
    with virtual_clock():
        await _open(controller, coordinator)
        await controller.hold_control(control, duration)
        await controller.stop_all()
    assert frames == [(offset, ACCESSORY_FRAMES[action]) for offset in offsets]
    client.read_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("cancelled", [False, True])
async def test_accessory_scoped_short_release_or_cancel_sends_exactly_one_frame(hass, cancelled):
    kind = const.BED_TYPE_VIBRA_SONIC
    coordinator = AdjustableBedCoordinator(hass, MockConfigEntry(domain=const.DOMAIN, data=_data(kind)))
    client = coordinator._client = _client(kind)
    controller = coordinator._controller = await create_controller(coordinator, kind, None, client)
    frames = _capture(client, vibra_sonic.WRITE)
    lease = HoldLease(owner="accessory-gesture", generation=1, action="vibration_up", duration_s=2)
    try:
        with virtual_clock():
            await _open(controller, coordinator)
            coordinator.claim_hold_lease(lease)
            held = asyncio.create_task(coordinator.async_execute_controller_command(
                lambda ctrl: ctrl.hold_control("vibration_up", 30_000),
                kind=CommandKind.HOLD, lease=lease,
            ))
            await asyncio.sleep(0.4)
            assert not frames
            await coordinator.async_release_hold(lease.owner, lease.generation, cancelled=cancelled)
            await held
    finally:
        await close(coordinator)
    assert frames == [(400, ACCESSORY_FRAMES["vibration_up"])]


@pytest.mark.parametrize(
    ("ending", "outcome", "expected"),
    [
        ("release", CommandOutcome.RELEASED, ["vibration_up"]),
        ("cancel", CommandOutcome.RELEASED, ["vibration_up"]),
        ("long", CommandOutcome.RELEASED, []),
        ("stop", CommandOutcome.STOPPED, []),
        ("expiry", CommandOutcome.EXPIRED, []),
        ("disconnect", CommandOutcome.DISCONNECTED, []),
    ],
)
async def test_cold_accessory_hold_service_keeps_only_a_genuine_short_release(
    hass, monkeypatch, ending, outcome, expected,
):
    kind = const.BED_TYPE_VIBRA_SONIC
    coordinator = AdjustableBedCoordinator(hass, MockConfigEntry(domain=const.DOMAIN, data=_data(kind)))
    client = _client(kind)
    lost_link = _client(kind)
    preparing = asyncio.Event()
    finish_prepare = asyncio.Event()
    await coordinator.async_prime_offline_controller()
    assert isinstance(coordinator.capability_controller, VibraSonicController)
    await async_register_services(hass)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        lambda *_args, **_kwargs: ([(coordinator, "both")], []),
    )

    async def connect(**_kwargs):
        coordinator._connecting = True
        if ending == "disconnect":
            coordinator._begin_hold_preparation_attempt()
        preparing.set()
        try:
            await finish_prepare.wait()
            coordinator._client = client
            controller = await create_controller(coordinator, kind, None, client)
            coordinator._controller = controller
            await _open(controller, coordinator)
            coordinator._link_ready = True
            return True
        finally:
            coordinator._connecting = False

    monkeypatch.setattr(coordinator, "async_ensure_connected", connect)
    gesture = {"device_id": ["mattress"], "hold_owner": "card", "hold_generation": 1}
    hold = {**gesture, "control": "vibration_up", "duration": 0.75}

    async def call(action, data):
        await hass.services.async_call(const.DOMAIN, action, data, blocking=True)

    tasks = []
    try:
        with virtual_clock():
            tasks.append(asyncio.create_task(call("hold_control", hold)))
            await asyncio.wait_for(preparing.wait(), 1)
            assert coordinator.controller is None

            if ending == "long":
                for _ in range(4):
                    await asyncio.sleep(0.45)
                    await call("hold_control", hold)
            else:
                await asyncio.sleep(0.8 if ending == "expiry" else 0.1)

            release = {**gesture, **({"hold_cancelled": True} if ending == "cancel" else {})}
            tasks.append(asyncio.create_task(call("stop_all", release)))
            await asyncio.sleep(0.01)
            handle = coordinator.command_scheduler.active
            assert handle is not None
            assert handle.context.cancel_reason is (
                CommandOutcome.EXPIRED if ending == "expiry" else CommandOutcome.RELEASED
            )
            if ending == "stop":
                tasks.append(asyncio.create_task(call("stop_all", {"device_id": ["mattress"]})))
                await asyncio.sleep(0.01)
            elif ending == "disconnect":
                coordinator._client = lost_link
                lost_link.is_connected = False
                coordinator._on_disconnect(lost_link)
            assert handle.context.cancel_reason is outcome
            with pytest.raises(ServiceValidationError) as error:
                await call("hold_control", hold)
            assert error.value.translation_key == "hold_ended"
            if expected:
                # Later readiness cannot turn the already released tap into a long press.
                await asyncio.sleep(1.6)
            assert not client.calls.mock_calls
            finish_prepare.set()
            await asyncio.gather(*tasks)
    finally:
        finish_prepare.set()
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await close(coordinator)
    assert [row.args[1] for row in client.write_gatt_char.await_args_list] == [
        ACCESSORY_FRAMES[action] for action in expected
    ]
    assert all(row.kwargs == {"response": False} for row in client.write_gatt_char.await_args_list)
    lost_link.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    "retry", [None, "disconnect", "silent_failure", "connector_retry", "silent_connector_retry"],
)
async def test_accessory_service_fences_release_to_first_gatt_attempt(
    hass, monkeypatch, mock_coordinator_connected, mock_establish_connection, retry,
):
    kind = const.BED_TYPE_VIBRA_SONIC
    coordinator = AdjustableBedCoordinator(hass, MockConfigEntry(domain=const.DOMAIN, data=_data(kind)))
    first, replacement = _client(kind), _client(kind)
    discovering = asyncio.Event()
    finish_discovery = asyncio.Event()
    await coordinator.async_prime_offline_controller()
    await async_register_services(hass)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        lambda *_args, **_kwargs: ([(coordinator, "both")], []),
    )

    async def discover():
        discovering.set()
        assert coordinator.client is None
        await finish_discovery.wait()
        assert coordinator.client is None

    async def establish(client_class, device, _name, *, disconnected_callback, **kwargs):
        if retry == "silent_connector_retry":
            async def connect_once(_client, **_kwargs):
                if not discovering.is_set():
                    await discover()
                    raise BleakError("Transient service discovery failure")

            # The retry connector calls connect() again on the same client.
            # Its first connect can fail without a disconnect notification.
            monkeypatch.setattr("habluetooth.wrappers.get_manager", Mock())
            monkeypatch.setattr(HaBleakClientWrapper, "connect", connect_once)
            client = client_class(device, disconnected_callback=disconnected_callback, **kwargs)
            with pytest.raises(BleakError):
                await client.connect()
            await client.connect()
            return replacement
        if discovering.is_set():
            return replacement
        await discover()
        if retry is None:
            return first
        if retry != "silent_failure":
            first.is_connected = False
            disconnected_callback(first)
        if retry == "connector_retry":
            return replacement
        raise BleakError("GATT service discovery failed")

    mock_establish_connection.side_effect = establish
    gesture = {"device_id": ["mattress"], "hold_owner": "card", "hold_generation": 1}

    async def call(action, data):
        await hass.services.async_call(const.DOMAIN, action, data, blocking=True)

    tasks = []
    try:
        with virtual_clock():
            tasks.append(asyncio.create_task(call(
                "hold_control", {**gesture, "control": "vibration_up", "duration": 0.75},
            )))
            await asyncio.wait_for(discovering.wait(), 1)
            tasks.append(asyncio.create_task(call("stop_all", gesture)))
            await asyncio.sleep(0.01)
            handle = coordinator.command_scheduler.active
            assert handle is not None and handle.context.cancel_reason is CommandOutcome.RELEASED
            finish_discovery.set()
            await asyncio.gather(*tasks)
            assert coordinator.client is (first if retry is None else replacement)
            assert handle.context.cancel_reason is (
                CommandOutcome.RELEASED if retry is None else CommandOutcome.DISCONNECTED
            )
            assert mock_establish_connection.await_count == (
                2 if retry in ("disconnect", "silent_failure") else 1
            )
    finally:
        finish_discovery.set()
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await close(coordinator)

    replacement.write_gatt_char.assert_not_awaited()
    assert [row.args[1] for row in first.write_gatt_char.await_args_list] == (
        [ACCESSORY_FRAMES["vibration_up"]] if retry is None else []
    )


@pytest.mark.parametrize("transition", ["success", "late_disconnect", "failed_retry"])
async def test_accessory_service_can_release_during_background_connector_backoff(
    hass, monkeypatch, mock_coordinator_connected, mock_establish_connection, transition,
):
    kind = const.BED_TYPE_VIBRA_SONIC
    coordinator = AdjustableBedCoordinator(hass, MockConfigEntry(domain=const.DOMAIN, data=_data(kind)))
    client = _client(kind)
    backing_off = asyncio.Event()
    finish_backoff = asyncio.Event()
    await coordinator.async_prime_offline_controller()
    await async_register_services(hass)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        lambda *_args, **_kwargs: ([(coordinator, "both")], []),
    )

    async def establish(client_class, device, _name, *, disconnected_callback, **kwargs):
        callbacks = []

        async def connect_once(_client, **_kwargs):
            if len(callbacks) == 1 or (transition == "failed_retry" and len(callbacks) == 2):
                raise BleakError("Transient service discovery failure")
            if transition == "late_disconnect":
                # An old backend can still call back while its wrapper is being reused.
                callbacks[0](_client)

        monkeypatch.setattr("habluetooth.wrappers.get_manager", Mock())
        monkeypatch.setattr(HaBleakClientWrapper, "connect", connect_once)
        monkeypatch.setattr(HaBleakClientWrapper, "set_disconnected_callback", lambda _, cb: callbacks.append(cb))
        connecting_client = client_class(device, disconnected_callback=disconnected_callback, **kwargs)
        with pytest.raises(BleakError):
            await connecting_client.connect()
        backing_off.set()
        await finish_backoff.wait()
        if transition == "failed_retry":
            with pytest.raises(BleakError):
                await connecting_client.connect()
        await connecting_client.connect()
        return client

    mock_establish_connection.side_effect = establish
    gesture = {"device_id": ["mattress"], "hold_owner": "card", "hold_generation": 1}

    async def call(action, data):
        await hass.services.async_call(const.DOMAIN, action, data, blocking=True)

    tasks = []
    try:
        with virtual_clock():
            background = asyncio.create_task(coordinator.async_ensure_connected())
            tasks.append(background)
            await asyncio.wait_for(backing_off.wait(), 1)
            assert coordinator.client is None and coordinator.command_scheduler.active is None
            tasks.append(asyncio.create_task(call(
                "hold_control", {**gesture, "control": "vibration_up", "duration": 0.75},
            )))
            await asyncio.sleep(0.01)
            tasks.append(asyncio.create_task(call("stop_all", gesture)))
            await asyncio.sleep(0.01)
            handle = coordinator.command_scheduler.active
            assert handle is not None and handle.context.cancel_reason is CommandOutcome.RELEASED
            finish_backoff.set()
            await asyncio.gather(*tasks)
            assert background.result() is True
            assert handle.context.cancel_reason is (
                CommandOutcome.DISCONNECTED if transition == "failed_retry" else CommandOutcome.RELEASED
            )
    finally:
        finish_backoff.set()
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await close(coordinator)

    assert [row.args[1] for row in client.write_gatt_char.await_args_list] == (
        [] if transition == "failed_retry" else [ACCESSORY_FRAMES["vibration_up"]]
    )


@pytest.mark.parametrize("bed_type", [const.BED_TYPE_BEYOND_SLEEP, const.BED_TYPE_VIBRA_SONIC])
async def test_manual_setup_probe_is_read_only_and_advertisements_do_not_select_it(hass, bed_type):
    flow = AdjustableBedConfigFlow()
    flow.hass = hass
    data = _data(bed_type)
    profile = setup_profile_for(data)
    assert profile is not None
    assert profile.errors({**data, const.CONF_BEYOND_SLEEP_RECEIVER: ""}, FlowContext(hass))
    assert not profile.errors(data, FlowContext(hass))
    flow._pending_entry = data
    flow._verify_form_shown = True
    result = await flow.async_step_verify_connection({"action": "finish"})
    assert result["type"] is FlowResultType.FORM

    is_base = bed_type == const.BED_TYPE_BEYOND_SLEEP
    transport = app.BASE_TRANSPORT if is_base else app.ACCESSORY_TRANSPORT
    info = _make_service_info("STAR25" if is_base else "VIBRA", ADDRESS, [transport.service_uuid])
    detected = detect_bed_type_detailed(info)
    assert detected.bed_type not in const.BEYOND_SLEEP_BED_TYPES
    assert not const.BEYOND_SLEEP_BED_TYPES.intersection(detected.ambiguous_types or ())
    client = _client(bed_type)
    with (
        patch(
            "custom_components.adjustable_bed.config_flow.async_gate_connection",
            return_value=_fresh_gate("hci0", -55),
        ),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)),
    ):
        report = await flow._probe_capabilities(
            ADDRESS, "auto", bed_type, migration_check=flow._migration_probe_check(),
        )
    assert report.connected and report.beyond_sleep_receiver_valid, report.error
    assert not client.calls.mock_calls


@pytest.mark.parametrize("bed_type", [const.BED_TYPE_BEYOND_SLEEP, const.BED_TYPE_VIBRA_SONIC])
async def test_reconfigure_asks_for_confirmation_before_checking_exact_endpoints(
    hass, enable_custom_integrations, bed_type,
):
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="Bed",
        version=5,
        unique_id=ADDRESS,
        data={CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_DIAGNOSTIC},
    )
    entry.add_to_hass(hass)
    client = _client(bed_type)
    manager = hass.config_entries.flow
    with (
        _PatchGate("hci0", -55),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)) as connect,
    ):
        result = await manager.async_init(
            const.DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
        )
        flow_id = result["flow_id"]
        try:
            result = await manager.async_configure(flow_id, {const.CONF_BED_TYPE: bed_type})
            assert result["step_id"] == "profile_questions"
            assert const.CONF_BEYOND_SLEEP_RECEIVER in result["data_schema"].schema
            connect.assert_not_awaited()

            result = await manager.async_configure(
                flow_id, {const.CONF_BEYOND_SLEEP_RECEIVER: ADDRESS},
            )
            result = await _advance_progress(hass, result)
            assert result["step_id"] == "migration_confirm"
            assert connect.await_args.kwargs["use_services_cache"] is False
            assert not client.calls.mock_calls
            assert entry.data[const.CONF_BED_TYPE] == const.BED_TYPE_DIAGNOSTIC
        finally:
            manager.async_abort(flow_id)
