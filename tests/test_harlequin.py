"""Frozen Harlequin frames and original-link control boundaries."""

import asyncio
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.adapter import AdapterSelectionResult
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.base import CONTROLLER_GESTURE_RELEASE
from custom_components.adjustable_bed.beds.harlequin import HarlequinController, build_controller
from custom_components.adjustable_bed.bluetooth_freshness import advertisement_time_marker
from custom_components.adjustable_bed.button import ControllerActionButton
from custom_components.adjustable_bed.command_scheduler import (
    _CURRENT_COMMAND_CONTEXT,
    CommandContext,
    CommandKind,
)
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.profile_migration import reconfigure_context
from custom_components.adjustable_bed.profiles import harlequin
from custom_components.adjustable_bed.services import async_register_services
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _advance_progress, _fresh_gate, answer_app
from tests.test_controller_contract import _FactoryCoordinator
from tests.test_detection import _make_service_info
from tests.test_sleeptime import _client as _uart_client
from tests.test_vmatbasic_public import close

OKIN = harlequin.PROFILES["okin24"]
XIAOBAO = harlequin.PROFILES["xiaobao"]
ADDRESS = "AA:BB:CC:DD:EE:FF"
OKIN_AD = {0x59: bytes.fromhex("0000000002")}


def _client(**kwargs):
    client = _uart_client(**kwargs)
    for service in client.services:
        for characteristic in service.characteristics:
            characteristic.descriptors = []

    async def disconnect():
        client.is_connected = False

    client.disconnect.side_effect = disconnect
    return client


@pytest.mark.parametrize(
    ("variant", "queries", "clock"),
    [
        ("okin24", ["00b0", "00c0"], "07041a0b0102062d09"),
        ("xiaobao", ["2a000002810103", "2a000003810101"], "aa00000301081a0c0102062d09fb"),
        ("xiaobao_single", ["2a000002810103", "2a000003810101"], "aa00000301081a0c0102062d09fb"),
    ],
)
async def test_status_and_clock_use_frozen_frames_on_the_subscribed_link(variant, queries, clock):
    coordinator = _FactoryCoordinator()
    coordinator.record_command_trace = MagicMock()
    client = coordinator.client = _client()
    controller = HarlequinController(coordinator, harlequin.PROFILES[variant])
    now = datetime(2026, 12, 1, 6, 45, 9, tzinfo=timezone(timedelta(hours=-5, minutes=-30)))

    with patch("custom_components.adjustable_bed.beds.harlequin.dt_util.now", return_value=now):
        await controller.async_discover_capabilities()
        with pytest.raises(BedNotConnectedError):
            await controller.sync_clock()
        await controller.start_notify()
        client.write_gatt_char.assert_not_awaited()
        refresh = next(spec for spec in controller.controller_button_specs if spec.diagnostic)
        assert refresh.diagnostic
        await refresh.press_fn(controller)
        await controller.sync_clock()

    writes = client.write_gatt_char.await_args_list
    assert [call.args[1].hex() for call in writes] == [*queries, clock]
    assert all(call.kwargs == {"response": False} for call in writes)


def test_clock_keeps_sunday_as_day_seven_on_both_routes():
    sunday = datetime(2026, 12, 6, 5, 4, 3, tzinfo=UTC)
    assert OKIN.clock_frame(sunday).hex() == "07041a0b0607050403"
    assert XIAOBAO.clock_frame(sunday).hex() == "aa00000301081a0c060705040300"


@pytest.mark.parametrize("action", ["button", "clock"])
@pytest.mark.parametrize("stop", [False, True])
async def test_public_maintenance_queues_behind_the_hold_and_obeys_stop(hass, action, stop):
    entry = MockConfigEntry(domain=const.DOMAIN, data={
        CONF_ADDRESS: ADDRESS, CONF_NAME: "Harlequin", const.CONF_BED_TYPE: const.BED_TYPE_HARLEQUIN,
        const.CONF_PROTOCOL_VARIANT: "okin24",
    })
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    client = coordinator._client = _client()
    controller = coordinator._controller = HarlequinController(coordinator, OKIN)
    first = asyncio.Event()
    allow_first = asyncio.Event()
    frames = []

    async def write(_, data, *, response):
        frames.append(data.hex())
        if not first.is_set():
            first.set()
            await allow_first.wait()

    client.write_gatt_char.side_effect = write
    targets = [(coordinator, const.SIDE_BOTH)]

    async def maintenance():
        if action == "clock":
            await hass.services.async_call(
                const.DOMAIN, "sync_clock", {"device_id": "selected"}, blocking=True,
            )
        else:
            spec = next(spec for spec in controller.controller_button_specs if spec.diagnostic)
            entity = ControllerActionButton(coordinator, spec)
            entity.hass = hass
            await entity.async_press()

    await async_register_services(hass)
    try:
        with (
            virtual_clock(),
            patch(
                "custom_components.adjustable_bed.services._resolve_sided_targets",
                return_value=(targets, []),
            ),
            patch(
                "custom_components.adjustable_bed.beds.harlequin.dt_util.now",
                return_value=datetime(2026, 12, 1, 6, 45, 9, tzinfo=UTC),
            ),
        ):
            await controller.async_discover_capabilities()
            await controller.start_notify()
            coordinator._link_ready = True
            hold = asyncio.create_task(hass.services.async_call(
                const.DOMAIN, "hold_control",
                {"device_id": "selected", "control": "head_up", "duration": 0.85},
                blocking=True,
            ))
            await first.wait()
            pending = asyncio.create_task(maintenance())
            for _ in range(100):
                if coordinator.command_scheduler.has_pending:
                    break
                await asyncio.sleep(0)
            assert coordinator.command_scheduler.has_pending
            stopping = coordinator.admit_stop_command() if stop else None
            allow_first.set()
            if stopping is not None:
                await stopping
            await asyncio.gather(hold, pending)
    finally:
        allow_first.set()
        await close(coordinator)

    movement = [OKIN.position(1).hex()] * (1 if stop else 3) + [OKIN.position(0).hex()]
    after = ["00b0", "00c0"] if action == "button" else ["07041a0b0102062d09"]
    assert frames == movement + ([OKIN.stop.hex()] if stop else after)


def _raw_sighting(source, seen_at, selector, *, local_name="SmartBed"):
    name = local_name.encode()
    raw = bytes((len(name) + 1, 0x09)) + name
    if selector is not None:
        raw += bytes((8, 0xFF, 0x59, 0, 0, 0, 0, 0, selector))
    cached = SimpleNamespace(rssi=-55, local_name=local_name, manufacturer_data=OKIN_AD)
    snapshot = SimpleNamespace(
        discovered_device_timestamps={ADDRESS: seen_at},
        discovered_device_raw={ADDRESS: raw},
    )
    scanner = SimpleNamespace(
        source=source, serialize_discovered_devices=lambda: snapshot,
    )
    return SimpleNamespace(
        scanner=scanner, advertisement=cached, ble_device=SimpleNamespace(name=local_name),
    )


@pytest.fixture
def scanner_packets():
    seen = advertisement_time_marker()
    selected = _raw_sighting("hci0", seen - 2, 2)
    sightings = [selected]
    info = _make_service_info("SmartBed", ADDRESS, manufacturer_data=OKIN_AD)
    info.time, info.source, info.connectable, info.raw = seen - 2, "hci0", True, None
    with (
        patch("homeassistant.components.bluetooth.async_scanner_devices_by_address", return_value=sightings),
        patch(
            "homeassistant.components.bluetooth.async_last_service_info",
            return_value=info,
        ),
    ):
        yield sightings, seen


@pytest.mark.parametrize(
    ("first", "second", "accepted"), [(2, 2, True), (4, 2, False), (2, 4, False)],
)
async def test_receiver_rejects_conflicting_selectors_in_one_packet(
    hass, scanner_packets, first, second, accepted,
):
    sightings, seen = scanner_packets
    sighting = _raw_sighting("hci0", seen - 1, first)
    snapshot = sighting.scanner.serialize_discovered_devices()
    snapshot.discovered_device_raw[ADDRESS] += bytes((8, 0xFF, 0x59, 0, 0, 0, 0, 0, second))
    sightings[:] = [sighting]

    receiver = harlequin.receiver_advertisement(hass, ADDRESS, "okin24")
    assert (receiver is not None) is accepted


@pytest.mark.parametrize(("seconds_ago", "accepted"), [(3, True), (2, False), (1, False)])
async def test_receiver_requires_raw_evidence_from_newest_sightings(
    hass, scanner_packets, seconds_ago, accepted,
):
    sightings, seen = scanner_packets
    parsed = _raw_sighting("hci1", seen - seconds_ago, 4)
    parsed.advertisement.manufacturer_data = {0x59: bytes.fromhex("0000000004")}
    parsed.scanner.serialize_discovered_devices().discovered_device_raw.clear()
    sightings.append(parsed)

    receiver = harlequin.receiver_advertisement(hass, ADDRESS, "okin24")
    assert (receiver is not None) is accepted


@pytest.mark.parametrize("local_sighting", (False, True))
async def test_receiver_rejects_unordered_local_sighting(hass, monkeypatch, local_sighting):
    from bleak.backends.device import BLEDevice
    from bleak.backends.scanner import AdvertisementData
    from habluetooth import BaseHaRemoteScanner, BluetoothScanningMode, HaScanner, central_manager
    from habluetooth.manager import BluetoothManager
    from homeassistant.components import bluetooth
    from homeassistant.components.bluetooth import api
    from homeassistant.components.bluetooth.const import DATA_MANAGER

    manager = BluetoothManager()
    monkeypatch.setattr(central_manager.CentralBluetoothManager, "manager", manager)
    monkeypatch.setitem(hass.data, DATA_MANAGER, manager)
    monkeypatch.setattr(
        bluetooth, "async_scanner_devices_by_address", api.async_scanner_devices_by_address,
    )
    proxy = BaseHaRemoteScanner("proxy", "proxy", connectable=True)
    remove_proxy = manager.async_register_scanner(proxy)
    host = HaScanner(BluetoothScanningMode.ACTIVE, "hci0", "AA:BB:CC:00:00:00")
    remove_host = manager.async_register_scanner(host)
    try:
        seen = advertisement_time_marker()
        snapshot = _raw_sighting("proxy", seen - 3, 2).scanner.serialize_discovered_devices()
        proxy._async_on_raw_advertisement(ADDRESS, -55, snapshot.discovered_device_raw[ADDRESS], {}, seen - 3)
        if local_sighting:
            device = BLEDevice(ADDRESS, "SmartBed", {})
            advertisement = AdvertisementData(
                "SmartBed", {0x59: bytes.fromhex("0000000004")}, {}, [], None, -70, (),
            )
            host.scanner = SimpleNamespace(
                discovered_devices_and_advertisement_data={ADDRESS: (device, advertisement)},
            )
            host._async_detection_callback(device, advertisement)
            assert ADDRESS not in host.serialize_discovered_devices().discovered_device_timestamps
            assert any(
                sighting.scanner is host for sighting in api.async_scanner_devices_by_address(
                    hass, ADDRESS, connectable=False,
                )
            )

        receiver = harlequin.receiver_advertisement(hass, ADDRESS, "okin24")
        assert (receiver is not None) is (not local_sighting)
    finally:
        remove_host()
        remove_proxy()


FROZEN = (
    ("05020000000100", "aa000001010401000000"),
    ("05020000000200", "aa000001010402000000"),
    ("05020000000400", "aa000001010404000000"),
    ("05020000000800", "aa000001010408000000"),
    ("05020000000000", "aa000001010400000000"),
    ("05020000000300", "aa0000010200"),
    ("05020800000000", "aa000001030109"),
    ("05020000100000", "aa000001030101"),
    ("05020000200000", "aa000001030102"),
    ("05020000400000", "aa000001030103"),
    ("05020000800000", "aa000001030104"),
    ("05020001000000", "aa000001030105"),
    ("05020004000000", "aa000001030106"),
)


def test_frozen_non_split_frames():
    for variant, column in (("okin24", 0), ("xiaobao", 1), ("xiaobao_single", 1)):
        profile = harlequin.PROFILES[variant]
        frames = (
            *(profile.position(word) for word in (1, 2, 4, 8, 0)),
            profile.stop,
            *(profile.recall(key) for key in ("flat", "zero_g", "reading", "tv", "anti_snore", "memory_1", "memory_2")),
        )
        assert tuple(frame.hex() for frame in frames) == tuple(row[column] for row in FROZEN)


@pytest.mark.parametrize(
    ("variant", "stretch", "release", "massage", "query", "close", "alarm_query"),
    [
        ("okin24", "05028000000000", "05020000000000", "05020000080000", "00b0",
         "07050000000000000000", "00c0"),
        ("xiaobao", "aa00000901080000008000000000", "aa000001010400000000", "aa000002010100",
         "2a000002810103", "aa00000302080100000000000000", "2a000003810101"),
    ],
)
async def test_extended_commands_use_receiver_specific_frames(
    variant, stretch, release, massage, query, close, alarm_query,
):
    coordinator = _FactoryCoordinator()
    coordinator.record_command_trace = MagicMock()
    client = coordinator.client = _client()
    controller = HarlequinController(coordinator, harlequin.PROFILES[variant])
    with virtual_clock():
        await controller.async_discover_capabilities()
        await controller.start_notify()
        await controller.hold_control("stretch", 301)
        await controller.massage_head_up()
        await controller.configure_alarm(AlarmRequest(enabled=False, reference_time=datetime.now(UTC)))
    assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
        stretch, stretch, release, massage, query, close, alarm_query,
    ]


def test_frozen_xiaobao_saves_and_massage():
    expected = {
        "zero_g": "aa000001050121", "reading": "aa000001050122",
        "tv": "aa000001050123", "anti_snore": "aa000001050124",
        "memory_1": "aa000001050125", "memory_2": "aa000001050126",
    }
    assert {key: XIAOBAO.save(key).hex() for key in expected} == expected
    assert [XIAOBAO.massage(key).hex() for key in ("on", "off", "timer", "mode", "head", "foot")] == [
        "aa000002010140", "aa000002010141", "aa000002010101", "aa000002010101",
        "aa000002010100", "aa000002010100",
    ]


@pytest.mark.parametrize(("variant", "name", "company", "value", "accepted"), [
    ("okin24", "SmartBed", 0x59, "0000000002", True),
    ("okin24", "SmartBed", 0x59, "000000000200", True),
    ("okin24", "SmartBed", 0x59, "00000000020000", False),
    ("okin24", "SmartBed", 0x59, "0000000004", False),
    ("okin24", "SmartBed", 0xB2, "0000000002", False),
    ("okin24", "SleepBT", 0x59, "0000000002", False),
    ("xiaobao", "SleepBT", 0x59, "00000000000086", True),
    ("xiaobao", "SleepBT", 0x59, "00000000000088", False),
    ("xiaobao_single", "SleepBT", 0x59, "00000000000088", True),
    ("xiaobao_single", "SleepBT", 0x59, "00000000000089", False),
])
async def test_live_route_selection(variant, name, company, value, accepted):
    ctx = SimpleNamespace(
        variant=variant, client=_client(), live_device_name=name,
        advertisement_local_name=None, manufacturer_data={company: bytes.fromhex(value)},
        coordinator=_FactoryCoordinator(),
    )
    if accepted:
        assert (await build_controller(ctx)).profile is harlequin.PROFILES[variant]
    else:
        with pytest.raises(BedNotConnectedError, match="selected Harlequin receiver"):
            await build_controller(ctx)


@pytest.mark.parametrize("profile", [OKIN, XIAOBAO])
async def test_direction_and_preset_have_route_specific_timing(profile):
    coordinator = _FactoryCoordinator()
    coordinator.record_command_trace = MagicMock()
    client = coordinator.client = _client()
    controller = HarlequinController(coordinator, profile)
    sent = []

    async def write(char, data, *, response):
        assert char is client.services.get_service(const.NORDIC_UART_SERVICE_UUID).characteristics[0]
        assert not response
        sent.append((round(asyncio.get_running_loop().time() * 1000), data))

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await controller.async_discover_capabilities()
        with pytest.raises(BedNotConnectedError):
            await controller.preset_flat()
        await controller.start_notify()
        await controller.hold_control("head_up", 650)
        assert sent == [
            (0, profile.position(1)), (300, profile.position(1)),
            (600, profile.position(1)), (650, profile.position(0)),
        ]
        sent.clear()
        await controller.preset_flat()
    assert sent == ([(650, profile.recall("flat"))] if profile.sleep else [
        *((at, profile.recall("flat")) for at in range(650, 6150, 300)),
        (6150, profile.position(0)),
    ])


@pytest.mark.parametrize(("latency_ms", "next_at"), [(50, 750), (400, 850)])
async def test_refresh_is_paced_from_submission_after_waiting_for_the_writer(latency_ms, next_at):
    coordinator = _FactoryCoordinator()
    coordinator.record_command_trace = MagicMock()
    client = coordinator.client = _client()
    controller = HarlequinController(coordinator, OKIN)
    submitted = []

    async def write(_char, data, *, response):
        submitted.append((round(asyncio.get_running_loop().time() * 1000), data))
        if len(submitted) == 1:
            await asyncio.sleep(latency_ms / 1000)

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await controller.async_discover_capabilities()
        await controller.start_notify()
        async with controller._ble_lock:
            movement = asyncio.create_task(controller.hold_control("head_up", 1200))
            await asyncio.sleep(0.45)
        await movement

    assert submitted == [
        (450, OKIN.position(1)), (next_at, OKIN.position(1)),
        (next_at + 300, OKIN.position(1)), (1200, OKIN.position(0)),
    ]


@pytest.mark.parametrize("lock_blocked", [False, True])
async def test_absolute_lease_limits_writes_before_late_scheduler_callback(lock_blocked):
    coordinator = _FactoryCoordinator()
    coordinator.record_command_trace = MagicMock()
    client = coordinator.client = _client()
    controller = HarlequinController(coordinator, OKIN)
    first = asyncio.Event()
    sent = []

    async def write(_char, data, *, response):
        sent.append((round(asyncio.get_running_loop().time() * 1000), data))
        first.set()

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await controller.async_discover_capabilities()
        await controller.start_notify()
        context = CommandContext(
            scheduler_token=object(),
            cancel_event=coordinator.cancel_command,
            admitted_stop_epoch=0, intent_id="lease", kind=CommandKind.HOLD,
            group_id=None, resources=frozenset({"*"}), hold_deadline=0.5,
        )
        token = _CURRENT_COMMAND_CONTEXT.set(context)
        try:
            move = asyncio.create_task(controller.hold_control("head_up", 1000))
        finally:
            _CURRENT_COMMAND_CONTEXT.reset(token)
        await first.wait()
        if lock_blocked:
            async with controller._ble_lock:
                # Keep the lane busy past the lease without running its expiry callback.
                await asyncio.sleep(0.55)
        await move

    assert sent == ([(0, OKIN.position(1)), (550, OKIN.position(0))] if lock_blocked else [
        (0, OKIN.position(1)), (300, OKIN.position(1)), (500, OKIN.position(0)),
    ])


@pytest.mark.parametrize(("reconnect", "gesture"), [(False, False), (False, True), (True, False)])
async def test_public_stop_settles_release_and_never_crosses_links(hass, reconnect, gesture):
    entry = MockConfigEntry(domain=const.DOMAIN, data={
        CONF_ADDRESS: ADDRESS, CONF_NAME: "Harlequin", const.CONF_BED_TYPE: const.BED_TYPE_HARLEQUIN,
        const.CONF_PROTOCOL_VARIANT: "okin24",
    })
    coordinator = AdjustableBedCoordinator(hass, entry)
    original = coordinator._client = _client()
    successor = _client()
    controller = coordinator._controller = HarlequinController(coordinator, OKIN)
    writing = asyncio.Event()
    finish = asyncio.Event()

    async def write(_char, data, *, response):
        if data == OKIN.position(1):
            writing.set()
            await finish.wait()

    original.write_gatt_char.side_effect = write
    try:
        await controller.async_discover_capabilities()
        await controller.start_notify()
        move = asyncio.create_task(coordinator.async_execute_controller_command(
            lambda ctrl: ctrl.hold_control("head_up", 1000)
        ))
        await asyncio.wait_for(writing.wait(), 2)
        token = CONTROLLER_GESTURE_RELEASE.set(gesture)
        try:
            stop = coordinator.admit_stop_command()
        finally:
            CONTROLLER_GESTURE_RELEASE.reset(token)
        if reconnect:
            coordinator._client = successor
            coordinator._controller = HarlequinController(coordinator, OKIN)
            await coordinator._controller.async_discover_capabilities()
            await coordinator._controller.start_notify()
        finish.set()
        await asyncio.gather(move, return_exceptions=True)
        if reconnect:
            with pytest.raises(BedNotConnectedError):
                await stop
            successor.write_gatt_char.assert_not_awaited()
            expected = [OKIN.position(1)]
        else:
            await stop
            expected = [OKIN.position(1), OKIN.position(0)]
            if not gesture:
                expected.append(OKIN.stop)
        assert [call.args[1] for call in original.write_gatt_char.await_args_list] == expected
    finally:
        finish.set()
        await close(coordinator)


@pytest.mark.parametrize("failure", [None, "advertisement", "updated_selector", "properties", "subscribe"])
async def test_setup_probe_requires_receiver_and_notification_readiness(hass, scanner_packets, failure):
    flow = AdjustableBedConfigFlow()
    flow.hass = hass
    evidence, device = _fresh_gate("hci0", -55)
    device.name = "SmartBed"
    client = _client(write_property="write" if failure == "properties" else "write-without-response")
    if failure == "subscribe":
        client.start_notify.side_effect = TimeoutError
    sightings, seen = scanner_packets
    if failure == "advertisement":
        sightings.clear()
    if failure == "updated_selector":
        sightings[:] = [_raw_sighting("hci0", seen - 1, 4)]

    with (
        patch("custom_components.adjustable_bed.config_flow.async_gate_connection", return_value=(evidence, device)),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)) as connect,
        patch("custom_components.adjustable_bed.config_flow.discover_services", AsyncMock()),
    ):
        report = await flow._probe_capabilities(ADDRESS, "auto", const.BED_TYPE_HARLEQUIN, "okin24")
    assert report.harlequin_receiver_valid is (failure is None)
    if failure in ("advertisement", "updated_selector"):
        connect.assert_not_awaited()
    elif failure is None:
        assert connect.await_args.kwargs["use_services_cache"] is False
        client.stop_notify.assert_awaited_once()
        client.disconnect.assert_awaited_once()
    client.write_gatt_char.assert_not_awaited()


async def test_first_setup_cannot_finish_without_receiver_probe(hass):
    flow = AdjustableBedConfigFlow()
    flow.hass = hass
    flow._pending_entry = {CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_HARLEQUIN}
    flow._verify_form_shown = True
    result = await flow.async_step_verify_connection({"action": "finish"})
    assert result["type"] is FlowResultType.FORM


@pytest.mark.parametrize("selector", [4, None], ids=["split", "no-selector"])
async def test_probe_rejects_newer_raw_packet_when_aggregate_still_matches(hass, scanner_packets, selector):
    sightings, seen = scanner_packets
    sightings.append(_raw_sighting("proxy", seen - 1, selector))
    flow = AdjustableBedConfigFlow()
    flow.hass = hass
    evidence, device = _fresh_gate("hci0", -55)
    device.name = "SmartBed"
    client = _client()
    with (
        patch("custom_components.adjustable_bed.config_flow.async_gate_connection", return_value=(evidence, device)),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)) as connect,
        patch("custom_components.adjustable_bed.config_flow.discover_services", AsyncMock(return_value=True)),
    ):
        report = await flow._probe_capabilities(ADDRESS, "auto", const.BED_TYPE_HARLEQUIN, "okin24")
    assert report.harlequin_receiver_valid is False
    connect.assert_not_awaited()


@pytest.mark.parametrize("change_at", ["never", "setup_finish", "reconfigure_apply"])
async def test_flow_rechecks_raw_receiver_when_saving(
    hass, enable_custom_integrations, scanner_packets, change_at,
):
    sightings, seen = scanner_packets
    manager = hass.config_entries.flow
    evidence, device = _fresh_gate("hci0", -55)
    device.name = "SmartBed"
    client = _client()
    previous = {CONF_ADDRESS: ADDRESS, CONF_NAME: "Existing bed", const.CONF_BED_TYPE: "linak"}
    entry = MockConfigEntry(domain=const.DOMAIN, title="Existing bed", data=previous, unique_id=ADDRESS)
    with (
        patch("custom_components.adjustable_bed.config_flow.get_discovered_service_info", return_value=[]),
        patch("custom_components.adjustable_bed.config_flow.async_wait_for_advertisement", AsyncMock(return_value=(evidence, device))),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)),
        patch("custom_components.adjustable_bed.config_flow.discover_services", AsyncMock(return_value=True)),
    ):
        if change_at == "reconfigure_apply":
            entry.add_to_hass(hass)
            result = await manager.async_init(const.DOMAIN, context=reconfigure_context(entry))
            result = await manager.async_configure(result["flow_id"], {const.CONF_BED_TYPE: const.BED_TYPE_HARLEQUIN})
        else:
            result = await manager.async_init(const.DOMAIN, context={"source": "user"})
            result = await manager.async_configure(result["flow_id"], {CONF_ADDRESS: "select_by_app"})
            result = await answer_app(hass, result, const.BED_TYPE_HARLEQUIN)
            result = await manager.async_configure(result["flow_id"], {CONF_ADDRESS: ADDRESS})
        assert result["step_id"] == "profile_questions"
        result = await manager.async_configure(result["flow_id"], {const.CONF_PROTOCOL_VARIANT: "okin24"})
        if result.get("step_id") == "finish_settings":
            result = await manager.async_configure(result["flow_id"], {
                CONF_NAME: "Harlequin", const.CONF_PREFERRED_ADAPTER: "auto",
            })
        result = await _advance_progress(hass, result)
        client.start_notify.assert_awaited_once()
        if change_at == "reconfigure_apply":
            assert result["step_id"] == "migration_confirm"
            sightings.append(_raw_sighting("proxy", seen - 1, 4))
            result = await manager.async_configure(result["flow_id"], {"action": "apply"})
            assert result.get("step_id") == "migration_check_failed"
            assert dict(entry.data) == previous
        else:
            assert result["step_id"] == "verify_connection"
            if change_at == "setup_finish":
                sightings.append(_raw_sighting("proxy", seen - 1, 4))
            result = await manager.async_configure(result["flow_id"], {})
            if change_at == "never":
                assert result["type"] is FlowResultType.CREATE_ENTRY
                assert result["data"][const.CONF_PROTOCOL_VARIANT] == "okin24"
            else:
                assert result["step_id"] == "verify_connection"
                assert not hass.config_entries.async_entries(const.DOMAIN)


@pytest.mark.parametrize("change_at", ["never", "connection", "subscription"])
async def test_runtime_uses_raw_scanner_packets_before_controller_startup(
    hass, mock_coordinator_connected, mock_establish_connection, scanner_packets, change_at,
):
    sightings, seen = scanner_packets
    split = _raw_sighting("proxy", seen - 1, 4)
    entry = MockConfigEntry(domain=const.DOMAIN, data={
        CONF_ADDRESS: ADDRESS, CONF_NAME: "Harlequin", const.CONF_BED_TYPE: const.BED_TYPE_HARLEQUIN,
        const.CONF_PROTOCOL_VARIANT: "okin24",
    })
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._max_retries = 1
    client = _client()

    async def connect(*_args, **_kwargs):
        if change_at == "connection":
            sightings.append(split)
        return client

    async def subscribe(*_args, **_kwargs):
        if change_at == "subscription":
            sightings.append(split)

    mock_establish_connection.side_effect = connect
    client.start_notify.side_effect = subscribe
    evidence, device = _fresh_gate("hci0", -55)
    device.address, device.name = ADDRESS, "SmartBed"
    try:
        with (
            patch("custom_components.adjustable_bed.coordinator_connection.async_check_advertisement", return_value=evidence),
            patch(
                "custom_components.adjustable_bed.coordinator_connection.select_adapter",
                AsyncMock(return_value=AdapterSelectionResult(device, "hci0", -55, True, ["hci0"])),
            ),
        ):
            assert await coordinator.async_connect() is (change_at == "never")
        mock_establish_connection.assert_awaited_once()
        assert client.start_notify.await_count == int(change_at != "connection")
        client.write_gatt_char.assert_not_awaited()
    finally:
        await close(coordinator)


async def test_reconfigure_keeps_original_entry_on_gatt_mismatch(
    hass, enable_custom_integrations, scanner_packets,
):
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        title="Existing bed",
        data={CONF_ADDRESS: ADDRESS, CONF_NAME: "Existing bed", const.CONF_BED_TYPE: "linak"},
        unique_id=ADDRESS,
    )
    entry.add_to_hass(hass)
    previous = dict(entry.data)
    manager = hass.config_entries.flow
    result = await manager.async_init(const.DOMAIN, context=reconfigure_context(entry))
    assert result["step_id"] == "reconfigure_bed_type"
    evidence, device = _fresh_gate("hci0", -55)
    device.name = "SmartBed"
    client = _client(write_property="write")
    with (
        patch("custom_components.adjustable_bed.config_flow.async_wait_for_advertisement", AsyncMock(return_value=(evidence, device))),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=client)),
        patch("custom_components.adjustable_bed.config_flow.discover_services", AsyncMock()),
    ):
        result = await manager.async_configure(result["flow_id"], {const.CONF_BED_TYPE: const.BED_TYPE_HARLEQUIN})
        assert result["step_id"] == "profile_questions"
        result = await manager.async_configure(result["flow_id"], {const.CONF_PROTOCOL_VARIANT: "okin24"})
        result = await _advance_progress(hass, result)
    assert result["step_id"] == "migration_check_failed"
    assert dict(entry.data) == previous
    client.write_gatt_char.assert_not_awaited()
