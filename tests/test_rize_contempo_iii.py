"""Offline Rize setup, physical-link lifecycle and command admission tests."""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_esphome.backend.client import ESPHomeClient
from homeassistant.components import bluetooth
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import (
    _async_ensure_paired_device_registry,
    _build_paired_children,
    const,
)
from custom_components.adjustable_bed.adapter import AdapterSelectionResult
from custom_components.adjustable_bed.beds.base import CONTROLLER_GESTURE_RELEASE
from custom_components.adjustable_bed.beds.m_firm_900 import MFirm900Controller
from custom_components.adjustable_bed.beds.rize_contempo_iii import (
    require_receiver,
    select_write_role,
)
from custom_components.adjustable_bed.bluetooth_freshness import advertisement_time_marker
from custom_components.adjustable_bed.button import (
    ControllerActionButton,
    PairedBedCombinedMotorButton,
    PairedBedGestureReleaseButton,
    _button_entities_for,
    _combined_button_entities_for,
)
from custom_components.adjustable_bed.codec.okin_5a import TRANSPORTS
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import (
    BED_TYPE_DISPLAY_NAMES,
    detect_bed_type_detailed,
)
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.light import _light_entities_for
from custom_components.adjustable_bed.paired_coordinator import (
    PairedBedCoordinator,
    PairedSideError,
)
from custom_components.adjustable_bed.paired_topology import ConcurrentTwoLinkTopology
from custom_components.adjustable_bed.pairing import (
    build_pair_entry_data,
    supports_single_address_pairing,
)
from custom_components.adjustable_bed.profiles.rize_contempo_iii import RIZE_CONTEMPO_III, TEARDOWN
from custom_components.adjustable_bed.runtime_data import entry_runtime
from custom_components.adjustable_bed.switch import (
    AdjustableBedControllerSwitch,
    PairedBedCombinedControllerSwitch,
    _switch_entities_for,
)
from custom_components.adjustable_bed.switch import (
    async_setup_entry as async_setup_switches,
)
from scripts.wire_snapshot import FakeServices
from tests.hold_lease_wire import leased_hold, virtual_clock
from tests.ifit_transformer_vectors import VECTORS as TRANSFORMER_VECTORS
from tests.jerome_c3_vectors import VECTORS as JEROME_VECTORS
from tests.m_firm_900_vectors import VECTORS as MFIRM_VECTORS
from tests.power_bob_ultra_vectors import VECTORS as POWER_BOB_VECTORS
from tests.rize_clarity_ii_vectors import VECTORS as CLARITY_VECTORS
from tests.rize_contempo_iii_vectors import VECTORS
from tests.test_okin_family_flow import ADDRESS, finish_check
from tests.test_vibradorm_family_flow import bluetooth_patches

BED = const.BED_TYPE_RIZE_CONTEMPO_III
CLARITY = const.BED_TYPE_RIZE_CLARITY_II
POWER_BOB = const.BED_TYPE_POWER_BOB_ULTRA
JEROME = const.BED_TYPE_JEROME_C3
MFIRM = const.BED_TYPE_M_FIRM_900
IFLEX_APPS = (BED, CLARITY, JEROME, MFIRM)
TRANSFORMER = const.BED_TYPE_IFIT_TRANSFORMER
QUALIFIED_APPS = (*IFLEX_APPS, POWER_BOB, TRANSFORMER)
RIGHT = "11:22:33:44:55:67"
NUS = TRANSPORTS["nus"]
FRAMES = {action: bytes.fromhex(frame) for _, action, frame in VECTORS}
CLARITY_FRAMES = {
    action: bytes.fromhex(frame) for _, action, frame, reachable in CLARITY_VECTORS if reachable
}
JEROME_FRAMES = {action: bytes.fromhex(frame) for _, action, frame in JEROME_VECTORS}
MFIRM_FRAMES = {action: bytes.fromhex(frame) for _, action, frame in MFIRM_VECTORS}
POWER_BOB_FRAMES = {action: bytes.fromhex(frame) for _, action, frame in POWER_BOB_VECTORS}
APP_FRAMES = {
    BED: FRAMES,
    CLARITY: CLARITY_FRAMES,
    JEROME: JEROME_FRAMES,
    MFIRM: MFIRM_FRAMES,
    POWER_BOB: POWER_BOB_FRAMES,
    TRANSFORMER: {action: bytes.fromhex(frame) for _, action, frame in TRANSFORMER_VECTORS},
}


def selection(address: str = ADDRESS, *, bed_type: str = BED):
    return {
        CONF_ADDRESS: address,
        const.CONF_BED_TYPE: bed_type,
        const.IFLEX_RECEIVER_KEYS[bed_type]: address,
        const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_ALWAYS,
    }


def packet(address: str = ADDRESS, name: bytes = b"Bed iFlex 1", *, age: float = 1, source="hci0"):
    return SimpleNamespace(
        address=address,
        name="Home Assistant alias",
        advertisement=SimpleNamespace(local_name=name.decode()),
        service_uuids=[],
        service_data={},
        manufacturer_data={},
        rssi=-55,
        source=source,
        time=advertisement_time_marker() - age,
        raw=bytes((len(name) + 1, 9)) + name,
    )


def scanner_device(info):
    scanner = SimpleNamespace(
        source=info.source, connectable=True, discovered_device_timestamps={info.address: info.time},
    )
    device = SimpleNamespace(
        scanner=scanner, advertisement=info, ble_device=BLEDevice(info.address, info.name, {}),
    )

    def snapshot():
        return SimpleNamespace(
            discovered_device_advertisement_datas={info.address: (device.ble_device, device.advertisement)},
            discovered_device_raw={info.address: info.raw},
            discovered_device_timestamps=scanner.discovered_device_timestamps,
        )

    scanner.serialize_discovered_devices = snapshot
    return device


def scanner_view(*packets):
    return SimpleNamespace(
        source=packets[0].source,
        connectable=True,
        serialize_discovered_devices=lambda: SimpleNamespace(
            discovered_device_advertisement_datas={info.address: (info, info) for info in packets},
            discovered_device_raw={info.address: info.raw for info in packets},
            discovered_device_timestamps={info.address: info.time for info in packets},
        ),
    )


def receiver(address: str = ADDRESS, properties=("write-without-response",)):
    services = FakeServices(
        {
            "services": {NUS.service_uuid: [NUS.write_uuid]},
            "properties": {NUS.write_uuid: properties},
        }
    )
    client = SimpleNamespace(
        address=address,
        is_connected=True,
        services=services,
        read_gatt_char=AsyncMock(),
        write_gatt_char=AsyncMock(),
        start_notify=AsyncMock(),
        stop_notify=AsyncMock(),
    )

    async def disconnect():
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    return client


def written(client):
    return [call.args[1] for call in client.write_gatt_char.await_args_list]


@pytest.mark.parametrize(("vector", "action", "expected"), VECTORS, ids=[row[0] for row in VECTORS])
def test_frozen_profile_vectors(vector, action, expected):
    if action == "activate":
        frame = RIZE_CONTEMPO_III.wake[0]
    elif action == "teardown":
        frame = TEARDOWN
    else:
        frame = RIZE_CONTEMPO_III.frame(action.removeprefix("join_"))
    assert frame == bytes.fromhex(expected), vector


def test_packet_name_offers_a_choice_without_auto_selecting_rize():
    result = detect_bed_type_detailed(packet())
    assert result.bed_type == const.BED_TYPE_OKIN_NORDIC
    assert result.confidence < 0.8
    assert BED in result.ambiguous_types
    assert CLARITY not in result.ambiguous_types
    assert JEROME not in result.ambiguous_types
    assert MFIRM not in result.ambiguous_types
    legacy = detect_bed_type_detailed(packet(name=b"iflex"))
    assert BED not in (legacy.ambiguous_types or ())


@pytest.mark.parametrize(
    "case",
    [
        "stale",
        "future",
        "alias",
        "wrong_case",
        "malformed",
        "duplicate",
        "invalid_signal",
        "wrong_address",
    ],
)
@pytest.mark.parametrize("bed_type", QUALIFIED_APPS)
def test_rejects_unqualified_advertisement(hass, case, bed_type):
    info = packet()
    if case == "stale":
        info = packet(age=1000)
    elif case == "future":
        info = packet(age=-10)
    elif case == "alias":
        info.raw = None
        info.name = "iFlex Base"
    elif case == "wrong_case":
        info = packet(name=b"iflex")
    elif case == "malformed":
        info.raw += b"\x09\x09"
    elif case == "duplicate":
        info.raw *= 2
    elif case == "invalid_signal":
        info.rssi = -127
    elif case == "wrong_address":
        info.address = RIGHT
    sighting = scanner_device(info)
    with (
        patch.object(bluetooth, "async_last_service_info", return_value=info),
        patch.object(bluetooth, "async_scanner_by_source", return_value=sighting.scanner),
        pytest.raises(BedNotConnectedError),
    ):
        require_receiver(hass, ADDRESS, bed_type=bed_type, source=info.source)


@pytest.mark.parametrize(
    "case", ["missing", "wrong_service", "not_writable", "duplicate", "wrong_address"]
)
@pytest.mark.parametrize("bed_type", QUALIFIED_APPS)
def test_write_role_must_be_unique_on_the_selected_address(case, bed_type):
    client = receiver(properties=("read",) if case == "not_writable" else ("write",))
    service = client.services.get_service(NUS.service_uuid)
    if case == "missing":
        service.characteristics.clear()
    elif case == "wrong_service":
        service.uuid = "0000ffff-0000-1000-8000-00805f9b34fb"
    elif case == "duplicate":
        service.characteristics.append(service.characteristics[0])
    elif case == "wrong_address":
        client.address = RIGHT
    with pytest.raises(BedNotConnectedError):
        select_write_role(client, ADDRESS, bed_type=bed_type)
    client.write_gatt_char.assert_not_called()


async def test_factory_cannot_use_another_receivers_confirmation(hass):
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        data={
            **selection(),
            const.CONF_RIZE_CONTEMPO_III_RECEIVER: RIGHT,
        },
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    with pytest.raises(BedNotConnectedError):
        await create_controller(coordinator, BED, None, None)
    assert not supports_single_address_pairing(BED)


@pytest.mark.parametrize("bed_type", QUALIFIED_APPS)
@pytest.mark.parametrize("receiver_mode", ("writable", "read_only", "native_management"))
async def test_manual_setup_requires_confirmation_and_a_read_only_probe(
    hass, enable_custom_integrations, receiver_mode, bed_type,
):
    from habluetooth.client_mgmt import HaMgmtClient

    valid = receiver_mode == "writable"
    client = receiver(properties=("write",) if receiver_mode != "read_only" else ("read",))
    if receiver_mode == "native_management":
        client._backend = Mock(spec=HaMgmtClient)
    info = packet(source="AA:BB:CC:DD:EE:FF")
    sighting = scanner_device(info)
    client._connected_scanner = sighting.scanner
    manager = hass.config_entries.flow
    with ExitStack() as stack:
        connect = bluetooth_patches(stack, client)
        stack.enter_context(patch.object(bluetooth, "async_last_service_info", return_value=info))
        stack.enter_context(patch.object(
            bluetooth, "async_scanner_devices_by_address", return_value=[sighting],
        ))
        stack.enter_context(patch.object(
            bluetooth, "async_scanner_by_source", return_value=client._connected_scanner,
        ))
        if bed_type == POWER_BOB:
            async def wait_for_packet(*_args, gate, **_kwargs):
                return gate()

            stack.enter_context(patch(
                "custom_components.adjustable_bed.config_flow.async_wait_for_advertisement",
                side_effect=wait_for_packet,
            ))
        stack.enter_context(
            patch(
                "custom_components.adjustable_bed.config_flow.get_discovered_service_info",
                return_value=[],
            )
        )
        stack.enter_context(
            patch.object(AdjustableBedConfigFlow, "_verification_possible", return_value=False)
        )
        stack.enter_context(
            patch(
                "custom_components.adjustable_bed.async_setup_entry",
                new=AsyncMock(return_value=True),
            )
        )
        result = await manager.async_init(const.DOMAIN, context={"source": SOURCE_USER})
        flow_id = result["flow_id"]
        await manager.async_configure(flow_id, {CONF_ADDRESS: "select_by_app"})
        result = await manager.async_configure(
            flow_id, {const.CONF_BED_TYPE: BED_TYPE_DISPLAY_NAMES[bed_type]},
        )
        assert result["step_id"] == "manual_entry"
        result = await manager.async_configure(flow_id, {CONF_ADDRESS: ADDRESS})
        assert result["step_id"] == "finish_settings"
        result = await manager.async_configure(flow_id, {CONF_NAME: "Bed"})
        assert result["step_id"] == f"{bed_type}_confirm"
        assert result["description_placeholders"]["address"] == ADDRESS
        result = await manager.async_configure(flow_id, {"confirm": False})
        assert "confirm" in result["errors"]
        connect.assert_not_called()
        result = await manager.async_configure(flow_id, {"confirm": True})
        result = await finish_check(hass, result)
        connect.assert_awaited_once()
        assert not connect.await_args.kwargs["use_services_cache"]
        client.write_gatt_char.assert_not_called()
        client.start_notify.assert_not_called()
        client.read_gatt_char.assert_not_called()
        if valid:
            assert result["step_id"] == "verify_connection"
            result = await manager.async_configure(flow_id, {})
            assert result["type"] is FlowResultType.CREATE_ENTRY
            assert result["data"][const.IFLEX_RECEIVER_KEYS[bed_type]] == ADDRESS
        else:
            assert result["step_id"] == f"retry_{bed_type}_receiver"
            reason = result["description_placeholders"]["capabilities"]
            if receiver_mode == "native_management":
                assert "compatible Bluetooth proxy or adapter" in reason
            else:
                assert not reason
            assert set(result["data_schema"].schema["action"].config["options"]) == {
                "retry",
                "change_app",
            }


@pytest.fixture(params=IFLEX_APPS)
def iflex_runtime(
    request, hass, monkeypatch, mock_coordinator_connected, mock_establish_connection,
    mock_async_ble_device_from_address,
):
    info = packet()
    sighting = scanner_device(info)
    monkeypatch.setattr(bluetooth, "async_last_service_info", lambda *_a, **_kw: info)
    monkeypatch.setattr(bluetooth, "async_scanner_devices_by_address", lambda *_a, **_kw: [sighting])
    monkeypatch.setattr(bluetooth, "async_scanner_by_source", lambda *_a: sighting.scanner)
    mock_async_ble_device_from_address.return_value.address = ADDRESS
    client = receiver()
    client._connected_scanner = sighting.scanner
    mock_establish_connection.side_effect = None
    mock_establish_connection.return_value = client
    entry = MockConfigEntry(domain=const.DOMAIN, data=selection(bed_type=request.param))
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._max_retries = 1
    return coordinator, client


@pytest.mark.parametrize("response", (False, True))
async def test_runtime_controls_and_graceful_close(iflex_runtime, response):
    coordinator, client = iflex_runtime
    rx = client.services.get_characteristic(NUS.write_uuid)
    if response:
        rx.properties = ["write", "write-without-response"]
    assert await coordinator.async_connect()
    ctrl = coordinator.controller
    assert ctrl is not None
    clarity = coordinator.bed_type == CLARITY
    mfirm = coordinator.bed_type == MFIRM
    if mfirm:
        assert isinstance(ctrl, MFirm900Controller)
    frames = APP_FRAMES[coordinator.bed_type]
    assert written(client) == [frames["activate"]]
    assert not _light_entities_for(coordinator.hass, coordinator)
    assert not ctrl.memory_slot_count
    expected = [frames["activate"]]
    for method in ("flat", "anti_snore", "lounge", "zero_g", "incline"):
        await coordinator.async_execute_controller_command(
            lambda c, a=method: getattr(c, f"preset_{a}")()
        )
        expected.append(frames[method])
    specs = {
        spec.key.removeprefix(coordinator.bed_type + "_"): spec for spec in ctrl.controller_button_specs
    }
    button_ids = {
        button.unique_id for button in _button_entities_for(coordinator.hass, coordinator)
    }
    jerome = coordinator.bed_type == JEROME
    assert "massage_on" not in specs
    assert (coordinator.entity_unique_id("massage_all_off") in button_ids) is not (jerome or mfirm)
    for action in ("save_zero_g", "save_incline", "save_lounge"):
        button = ControllerActionButton(coordinator, specs[action])
        assert specs[action].requires_confirmation and specs[action].hold is None
        with pytest.raises(ServiceValidationError):
            await button.async_press()
        with pytest.raises(ServiceValidationError):
            await button.async_press_confirmed(False)
        await button.async_press_confirmed(True)
        expected.append(frames[action])
    for action in (
        "head_up_max",
        "head_down_max",
        "feet_up_max",
        "feet_down_max",
        *(("lumbar_up_max", "lumbar_down_max") if not clarity else ()),
        "massage_wave_1",
        "massage_wave_2",
        "massage_wave_3",
        "light_off",
        *(("light_cycle",) if mfirm else ()),
    ):
        await ControllerActionButton(coordinator, specs[action]).async_press()
        expected.append(frames[action])
    switches = _switch_entities_for(coordinator.hass, coordinator)
    if jerome or mfirm:
        assert len(switches) == 1
        massage = switches[0]
        assert isinstance(massage, AdjustableBedControllerSwitch)
        assert massage.assumed_state and massage.is_on is None
        if mfirm:
            massage.async_write_ha_state = Mock()
        assert written(client) == expected
        await massage.async_turn_on()
        expected.append(frames["massage_on"])
        assert massage.is_on is True
        await massage.async_turn_off()
        expected.append(frames["massage_off"])
        assert massage.is_on is False
    else:
        assert not switches
    for method, action in (
        ("massage_intensity_up", "massage_up"),
        ("massage_intensity_down", "massage_down"),
        *((("massage_off", "massage_off"),) if not (jerome or mfirm) else ()),
        *((("lights_toggle", "light_toggle"),) if not mfirm else ()),
    ):
        await coordinator.async_execute_controller_command(lambda c, m=method: getattr(c, m)())
        expected.append(frames[action])
    if mfirm:
        assert not ctrl.supports_light_toggle_control and not ctrl.supports_light_cycle
        assert not ctrl.supports_massage_off_control and not ctrl.supports_massage_toggle_control
    await coordinator.async_stop_command()
    # A preset may still run, so Stop taps a motor key before the app's STOP.
    expected.extend((frames["head_up"], frames["stop"]))
    assert written(client) == expected
    await ControllerActionButton(coordinator, specs["release_held_control"]).async_press()
    assert written(client) == expected
    assert await coordinator.async_disconnect()
    assert written(client) == [*expected, frames["teardown"]]
    assert all(
        call.kwargs["response"] is response and call.args[0] is rx
        for call in client.write_gatt_char.await_args_list
    )
    client.start_notify.assert_not_called()
    client.read_gatt_char.assert_not_called()
    await coordinator.async_shutdown()


@pytest.mark.parametrize("end", ["expire", "stop"])
@pytest.mark.parametrize(
    ("bed_type", "control"),
    [(bed_type, control) for bed_type in IFLEX_APPS for control in (
        "head_up", "head_down", "feet_up", "feet_down", "massage_up_held", "massage_down_held",
    )] + [(bed_type, control) for bed_type in (BED, JEROME, MFIRM) for control in ("lumbar_up", "lumbar_down")],
)
async def test_hold_cadence_and_packet_free_release(end, bed_type, control):
    frames = APP_FRAMES[bed_type]
    wire = await leased_hold(
        bed_type, lambda c: c.hold_control(control, 350), end_after_s=0.65, end=end,
    )
    assert [write.at_ms for write in wire.held] == [0, 200, 400, 600]
    assert all(write.data == frames[control] for write in wire.held)
    assert [write.data for write in wire.after] == ([frames["stop"]] if end == "stop" else [])


def test_native_management_backend_is_rejected_before_a_write():
    from habluetooth.client_mgmt import HaMgmtClient

    client = receiver()
    client._backend = object.__new__(HaMgmtClient)
    with pytest.raises(BedNotConnectedError) as error:
        select_write_role(client, ADDRESS)
    assert error.value.translation_key == "rize_contempo_iii_native_backend"
    client.write_gatt_char.assert_not_awaited()


async def test_gesture_release_does_not_connect_but_explicit_stop_does(
    iflex_runtime, mock_establish_connection,
):
    coordinator, client = iflex_runtime
    try:
        token = CONTROLLER_GESTURE_RELEASE.set(True)
        try:
            await coordinator.async_stop_command()
        finally:
            CONTROLLER_GESTURE_RELEASE.reset(token)
        mock_establish_connection.assert_not_awaited()
        await coordinator.async_stop_command()
        mock_establish_connection.assert_awaited_once()
        assert written(client) == [FRAMES["activate"], FRAMES["stop"]]
    finally:
        await coordinator.async_shutdown()


async def test_stalled_hold_paces_from_the_last_dispatch(iflex_runtime):
    coordinator, client = iflex_runtime
    assert await coordinator.async_connect()
    controller = coordinator.controller
    assert controller is not None
    sent = []
    try:
        with virtual_clock() as clock:
            start = clock.time()

            async def write(_char, frame, *, response):
                assert frame == FRAMES["head_up"]
                sent.append(round((clock.time() - start) * 1000))
                if len(sent) == 1:
                    clock.advance_to(start + 0.361)

            client.write_gatt_char.side_effect = write
            await controller.hold_control("head_up", 700)
        assert sent == [0, 361, 561]
    finally:
        client.write_gatt_char.side_effect = None
        await coordinator.async_shutdown()


@pytest.mark.parametrize("detach_bus", (False, True))
async def test_cancelled_busy_teardown_propagates_cancellation(iflex_runtime, monkeypatch, detach_bus):
    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus

    from custom_components.adjustable_bed.beds import bluez_write

    coordinator, client = iflex_runtime
    assert await coordinator.async_connect()
    controller = coordinator.controller
    assert controller is not None
    characteristic = select_write_role(client, ADDRESS)
    characteristic.obj = ("/org/bluez/hci0/dev_11_22_33_44_55_66/service0001/char0002",)
    started, reply = asyncio.Event(), asyncio.Event()

    async def call(message):
        assert bytes(message.body[0]) == FRAMES["teardown"]
        started.set()
        await reply.wait()
        return SimpleNamespace(error_name="org.bluez.Error.InProgress")

    bus = AsyncMock(side_effect=call)
    client._backend = Mock(spec=BleakClientBlueZDBus, _bus=SimpleNamespace(call=bus))
    retry_sleeping, retry_ready = asyncio.Event(), asyncio.Event()

    async def retry_sleep(_delay):
        retry_sleeping.set()
        await retry_ready.wait()

    monkeypatch.setattr(bluez_write, "asyncio", SimpleNamespace(sleep=retry_sleep))
    try:
        teardown = asyncio.create_task(controller.async_prepare_disconnect(client))
        await started.wait()
        if detach_bus:
            reply.set()
            await retry_sleeping.wait()
            client._backend._bus = None
        teardown.cancel()
        reply.set()
        retry_ready.set()
        with pytest.raises(asyncio.CancelledError):
            await teardown
        bus.assert_awaited_once()
    finally:
        await coordinator.async_shutdown()


async def test_bluez_teardown_timeout_still_closes_owning_link(iflex_runtime):
    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus

    coordinator, client = iflex_runtime
    assert await coordinator.async_connect()
    characteristic = select_write_role(client, ADDRESS)
    characteristic.obj = ("/org/bluez/hci0/dev_11_22_33_44_55_66/service0001/char0002",)

    async def call(message):
        assert bytes(message.body[0]) == FRAMES["teardown"]
        await asyncio.Event().wait()

    write = AsyncMock(side_effect=call)
    client._backend = Mock(spec=BleakClientBlueZDBus, _bus=SimpleNamespace(call=write))
    with virtual_clock() as clock:
        start = clock.time()
        assert await coordinator.async_disconnect()
        assert clock.time() - start == pytest.approx(1.0)
    write.assert_awaited_once()
    client.disconnect.assert_awaited_once()
    assert written(client) == [FRAMES["activate"]]
    await coordinator.async_shutdown()


async def test_failed_close_rearms_owning_link_before_next_command(iflex_runtime):
    coordinator, client = iflex_runtime
    assert await coordinator.async_connect()
    disconnect = client.disconnect.side_effect
    client.disconnect.side_effect = BleakError("busy")
    assert not await coordinator.async_disconnect()
    assert written(client) == [FRAMES["activate"], FRAMES["teardown"], FRAMES["activate"]]
    await coordinator.async_execute_controller_command(lambda c: c.preset_lounge())
    assert written(client)[-1] == FRAMES["lounge"]
    client.disconnect.side_effect = disconnect
    await coordinator.async_shutdown()


@pytest.mark.parametrize("end", ["stop", "duration", "lease", "replacement"])
async def test_bluez_busy_retry_checks_ownership_and_deadlines(iflex_runtime, end, monkeypatch):
    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
    from dbus_fast import MessageType

    coordinator, client = iflex_runtime
    assert await coordinator.async_connect()
    ctrl = coordinator.controller
    characteristic = select_write_role(client, ADDRESS)
    characteristic.obj = ("/org/bluez/hci0/dev_11_22_33_44_55_66/service0001/char0002",)
    original_frames = []

    async def call(message):
        original_frames.append(bytes(message.body[0]))
        if original_frames[-1] != FRAMES["head_up"]:
            return SimpleNamespace(error_name=None, message_type=MessageType.METHOD_RETURN, body=[])
        await asyncio.sleep(0.03)
        return SimpleNamespace(error_name="org.bluez.Error.InProgress")

    client._backend = Mock(spec=BleakClientBlueZDBus, _bus=SimpleNamespace(call=call))
    replacement = receiver(ADDRESS)
    control = {"control": "head_up", "duration_ms": 200}
    if end == "duration":
        control["duration_ms"] = 35
    with virtual_clock():
        if end == "lease":
            from custom_components.adjustable_bed.command_scheduler import (
                _CURRENT_COMMAND_CONTEXT,
                CommandContext,
                CommandKind,
            )

            ctx = CommandContext(
                scheduler_token=object(),
                cancel_event=coordinator.cancel_command,
                admitted_stop_epoch=0,
                intent_id="test",
                kind=CommandKind.HOLD,
                group_id=None,
                resources=frozenset({"*"}),
                hold_deadline=asyncio.get_running_loop().time() + 0.035,
            )
            token = _CURRENT_COMMAND_CONTEXT.set(ctx)
            try:
                await ctrl.hold_control(**control)
            finally:
                _CURRENT_COMMAND_CONTEXT.reset(token)
        elif end == "duration":
            await ctrl.hold_control(**control)
        else:
            movement = asyncio.create_task(
                coordinator.async_execute_controller_command(lambda c: c.hold_control(**control))
            )
            await asyncio.sleep(0.035)
            if end == "stop":
                await coordinator.async_stop_command()
                await movement
            else:
                monkeypatch.setattr(coordinator, "_client", replacement)
                with pytest.raises(BedNotConnectedError):
                    await movement
    assert original_frames == [FRAMES["head_up"]] + ([FRAMES["stop"]] if end == "stop" else [])
    replacement.write_gatt_char.assert_not_called()
    coordinator._client = client
    await coordinator.async_shutdown()


@pytest.mark.parametrize("right_qualified", [True, False])
@pytest.mark.parametrize("bed_type", (BED, CLARITY, JEROME))
async def test_two_link_group_qualifies_each_side_before_moving(
    hass,
    monkeypatch,
    mock_coordinator_connected,
    mock_establish_connection,
    right_qualified,
    bed_type,
):
    left, right = receiver(), receiver(RIGHT)
    addresses = {ADDRESS: left, RIGHT: right}
    monkeypatch.setattr(
        bluetooth,
        "async_last_service_info",
        lambda _hass, address, **_kw: packet(
            address,
            name=b"iFlex" if address == ADDRESS or right_qualified else b"Other bed",
        ),
    )
    mock_establish_connection.side_effect = lambda _cls, device, *_a, **_kw: addresses[
        device.address
    ]
    monkeypatch.setattr(
        "custom_components.adjustable_bed.coordinator_connection.select_adapter",
        AsyncMock(
            side_effect=lambda _hass, address, *_a, **_kw: AdapterSelectionResult(
                device=BLEDevice(address, "Test", {}),
                source="hci0",
                rssi=-55,
                connectable=True,
                available_sources=["hci0"],
            )
        ),
    )
    data = build_pair_entry_data(
        selection(bed_type=bed_type), selection(RIGHT, bed_type=bed_type), name="Pair",
    )
    entry = MockConfigEntry(domain=const.DOMAIN, data=data)
    entry.add_to_hass(hass)
    children = _build_paired_children(hass, entry)
    pair = PairedBedCoordinator(hass, entry, children)
    assert isinstance(pair._topology, ConcurrentTwoLinkTopology)
    for child in children.values():
        child._max_retries = 1
        await child.async_prime_offline_controller()
    try:
        combined = _combined_button_entities_for(pair, list(children.values()))
        motors = [
            button for button in combined if isinstance(button, PairedBedCombinedMotorButton)
        ]
        assert motors
        for button in motors:
            attributes = button.extra_state_attributes
            assert attributes["hold_release_button_key"] == "release_held_control"
            assert attributes["hold_start_delay_ms"] == 500
        await PairedBedGestureReleaseButton(pair).async_press()
        _async_ensure_paired_device_registry(hass, entry, pair)
        hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = pair
        switches = []
        await async_setup_switches(hass, entry, switches.extend)
        assert not written(left) and not written(right)
        by_side = {switch.extra_state_attributes["bed_side"]: switch for switch in switches}
        if bed_type == JEROME:
            assert len(switches) == 3
            assert isinstance(by_side[const.SIDE_BOTH], PairedBedCombinedControllerSwitch)
            assert all(switch.assumed_state and switch.is_on is None for switch in switches)
            assert pair.entity_unique_id("massage_all_off_both") not in {
                button.unique_id for button in combined
            }
        else:
            assert not switches

        async def flat():
            await pair.async_execute_controller_command(
                lambda c: c.preset_flat(), side=const.SIDE_BOTH
            )

        if right_qualified:
            await flat()
            assert written(left) == written(right) == [FRAMES["activate"], FRAMES["flat"]]
            token = CONTROLLER_GESTURE_RELEASE.set(True)
            try:
                await pair.async_stop_command(side=const.SIDE_BOTH)
            finally:
                CONTROLLER_GESTURE_RELEASE.reset(token)
            assert written(left) == written(right) == [FRAMES["activate"], FRAMES["flat"]]
            if bed_type == JEROME:
                both_switch = by_side[const.SIDE_BOTH]
                left_switch = by_side[const.SIDE_LEFT]
                right_switch = by_side[const.SIDE_RIGHT]
                await both_switch.async_turn_on()
                on_frames = [
                    FRAMES["activate"], FRAMES["flat"], JEROME_FRAMES["massage_on"],
                ]
                assert written(left) == written(right) == on_frames
                assert all(switch.is_on is True for switch in switches)
                off = JEROME_FRAMES["massage_off"]
                await left_switch.async_turn_off()
                assert written(left) == [*on_frames, off]
                assert written(right) == on_frames
                assert left_switch.is_on is False and right_switch.is_on is True
                assert both_switch.is_on is None
                await both_switch.async_turn_off()
                assert written(left) == [*on_frames, off, off]
                assert written(right) == [*on_frames, off]
                assert all(switch.is_on is False for switch in switches)
        else:
            with pytest.raises(PairedSideError):
                if bed_type == JEROME:
                    await by_side[const.SIDE_BOTH].async_turn_on()
                else:
                    await flat()
            assert set(written(left)) <= {FRAMES["activate"], FRAMES["teardown"]}
            assert not written(right)
            assert all(switch.is_on is None for switch in switches)
    finally:
        await pair.async_shutdown()


async def test_jerome_paired_massage_lost_completion_is_unknown(
    hass, enable_custom_integrations, monkeypatch, mock_coordinator_connected,
    mock_establish_connection,
):
    left, initial_right, right = receiver(), receiver(RIGHT), receiver(RIGHT)
    clients = {ADDRESS: left, RIGHT: initial_right}
    callbacks = {}

    def connect(_cls, device, *_args, disconnected_callback, **_kwargs):
        callbacks[device.address] = disconnected_callback
        return clients[device.address]

    mock_establish_connection.side_effect = connect
    monkeypatch.setattr(
        bluetooth, "async_last_service_info", lambda _hass, address, **_kw: packet(address),
    )
    monkeypatch.setattr(
        "custom_components.adjustable_bed.coordinator_connection.select_adapter",
        AsyncMock(side_effect=lambda _hass, address, *_a, **_kw: AdapterSelectionResult(
            device=BLEDevice(address, "iFlex", {}), source="hci0", rssi=-55,
            connectable=True, available_sources=["hci0"],
        )),
    )
    data = build_pair_entry_data(
        selection(bed_type=JEROME), selection(RIGHT, bed_type=JEROME), name="Pair",
    )
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        data=data,
        version=AdjustableBedConfigFlow.VERSION,
        minor_version=AdjustableBedConfigFlow.MINOR_VERSION,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    pair = entry_runtime(hass, entry.entry_id)
    assert isinstance(pair, PairedBedCoordinator)
    registry = er.async_get(hass)
    key = "controller_switch_jerome_c3_massage"
    both_id = registry.async_get_entity_id("switch", const.DOMAIN, pair.entity_unique_id(f"{key}_both"))
    left_id, right_id = (
        registry.async_get_entity_id("switch", const.DOMAIN, child.entity_unique_id(key))
        for child in pair.children.values()
    )
    assert both_id and left_id and right_id
    try:
        await hass.services.async_call("switch", "turn_off", {"entity_id": both_id}, blocking=True)
        assert [hass.states.get(eid).state for eid in (left_id, right_id, both_id)] == ["off"] * 3
        assert written(left) == written(initial_right) == [
            JEROME_FRAMES["activate"], JEROME_FRAMES["massage_off"],
        ]

        right_child = pair.children[const.SIDE_RIGHT]
        clients[RIGHT] = right
        assert await right_child.async_disconnect(reason="idle_timeout")
        assert hass.states.get(both_id).state == "off"
        assert await right_child.async_ensure_connected()
        assert written(right) == [JEROME_FRAMES["activate"]]
        assert hass.states.get(both_id).state == "off"

        replacement = clients[RIGHT] = receiver(RIGHT)
        connections = mock_establish_connection.await_count
        right_dropped = asyncio.Event()
        on = JEROME_FRAMES["massage_on"]

        async def fail_left(_characteristic, frame, **_kwargs):
            assert frame == on
            await right_dropped.wait()
            raise BleakError("left write failed")

        async def drop_right(_characteristic, frame, **_kwargs):
            assert frame == on
            right.is_connected = False
            callbacks[RIGHT](right)
            right_dropped.set()

        for client in (left, right):
            client.write_gatt_char.reset_mock()
        left.write_gatt_char.side_effect = fail_left
        right.write_gatt_char.side_effect = drop_right
        with pytest.raises(PairedSideError):
            await hass.services.async_call("switch", "turn_on", {"entity_id": both_id}, blocking=True)
        assert written(left) == written(right) == [on]
        assert mock_establish_connection.await_count == connections
        replacement.write_gatt_char.assert_not_awaited()
        assert hass.states.get(left_id).state == "off"
        assert hass.states.get(right_id).state == "unknown"
        assert hass.states.get(both_id).state == "unknown"
    finally:
        for client in (left, right):
            client.write_gatt_char.side_effect = None
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_one_link_pair_stops_the_side_with_an_open_link_first(
    hass, monkeypatch, mock_coordinator_connected, mock_establish_connection,
):
    sent = []
    keeps_link = [True]

    def connect(_cls, device, *_a, **_kw):
        address = device.address
        client = receiver(address, ("write",))

        async def disconnect():
            if address == RIGHT and keeps_link:
                keeps_link.pop()
                raise BleakError("still connected")
            sent.append((address, "disconnect"))
            client.is_connected = client._backend.is_connected = False

        async def write(_char, data, *, response):
            sent.append((address, data))
            if (address, data) == (RIGHT, FRAMES["head_up"]):
                await asyncio.Event().wait()

        client.write_gatt_char = write
        client._backend = Mock(
            spec=ESPHomeClient, address=address, _address_as_int=int(address.replace(":", ""), 16),
            _source="proxy", _client=object(), is_connected=True,
            disconnect=AsyncMock(side_effect=disconnect),
        )
        client.disconnect = AsyncMock(side_effect=disconnect)
        return client

    monkeypatch.setattr(bluetooth, "async_last_service_info", lambda _hass, address, **_kw: packet(address))
    monkeypatch.setattr(AdjustableBedCoordinator, "_async_refresh_proxy_gatt_client", AsyncMock())
    monkeypatch.setattr(
        "custom_components.adjustable_bed.coordinator_connection.select_adapter",
        AsyncMock(side_effect=lambda _hass, address, *_a, **_kw: AdapterSelectionResult(
            device=BLEDevice(address, "Test", {}), source="proxy", rssi=-55, connectable=True,
            available_sources=["proxy"],
        )),
    )
    mock_establish_connection.side_effect = connect
    entry = MockConfigEntry(
        domain=const.DOMAIN, data=build_pair_entry_data(selection(), selection(RIGHT), name="Pair"),
    )
    entry.add_to_hass(hass)
    pair = PairedBedCoordinator(
        hass, entry, _build_paired_children(hass, entry), connection_mode="sequential",
    )
    try:
        with virtual_clock():
            # The key gets no answer, and then the link does not close either.
            with pytest.raises(PairedSideError):
                await pair.async_execute_controller_command(
                    lambda c: c.hold_control("head_up", 900), side=const.SIDE_RIGHT,
                )
            assert pair.children[const.SIDE_RIGHT].is_connected
            assert sent == [(RIGHT, FRAMES["activate"]), (RIGHT, FRAMES["head_up"])]
            sent.clear()
            await pair.async_stop_command()
        # The open link takes Stop at once. The left side still gets its own.
        assert sent[:2] == [(RIGHT, FRAMES["stop"]), (RIGHT, "disconnect")]
        assert sent.count((ADDRESS, FRAMES["stop"])) == 1
    finally:
        await pair.async_shutdown()


async def test_shared_movement_actions_use_native_hold_frames(iflex_runtime, monkeypatch):
    from custom_components.adjustable_bed.services import async_register_services

    coordinator, client = iflex_runtime
    hass = coordinator.hass
    clarity = coordinator.bed_type == CLARITY
    assert await coordinator.async_connect()
    monkeypatch.setattr(
        "custom_components.adjustable_bed.services._resolve_sided_targets",
        lambda *_: ([(coordinator, "both")], []),
    )
    await async_register_services(hass)
    with virtual_clock():
        await hass.services.async_call(
            const.DOMAIN,
            "timed_move",
            {
                "device_id": ["bed"], "motor": "back" if clarity else "lumbar",
                "direction": "up", "duration_ms": 401,
            },
            blocking=True,
        )
        await hass.services.async_call(
            const.DOMAIN,
            "hold_control",
            {"device_id": ["bed"], "control": "massage_down_held", "duration": 0.21},
            blocking=True,
        )
    assert written(client) == [
        FRAMES["activate"],
        *([FRAMES["head_up" if clarity else "lumbar_up"]] * 3),
        *([(CLARITY_FRAMES if clarity else FRAMES)["massage_down_held"]] * 2),
    ]
    await coordinator.async_shutdown()


async def test_link_loss_cannot_send_teardown(iflex_runtime):
    coordinator, client = iflex_runtime
    assert await coordinator.async_connect()
    client.is_connected = False
    coordinator._on_disconnect(client)
    await coordinator.async_shutdown()
    assert written(client) == [FRAMES["activate"]]
