"""AI MATTRESS 3.6.4 (380) selection, framing and live Home Assistant controls."""

import asyncio
from datetime import UTC, datetime, time, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak.exc import BleakError
from bleak_retry_connector import BleakOutOfConnectionSlotsError
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import config_flow, const, coordinator_connection
from custom_components.adjustable_bed.beds.ai_mattress import protocol, transport
from custom_components.adjustable_bed.beds.ai_mattress.controller import AiMattressController
from custom_components.adjustable_bed.codec import stareep_mi
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedCommandFailedError, BedNotConnectedError
from custom_components.adjustable_bed.profiles import ai_mattress as app
from custom_components.adjustable_bed.profiles import sensai as shared
from custom_components.adjustable_bed.runtime_data import entry_runtime
from custom_components.adjustable_bed.setup_questions import setup_profile
from scripts import wire_contract, wire_store
from scripts.wire_beds.ai_mattress import MODELS, PLAN, SLOTS, Mattress, names
from scripts.wire_beds.stareep import _mi_items, _mi_report
from tests import test_adjustable_lift_bed as lift
from tests.ai_mattress_vectors import VECTORS
from tests.test_adjustable_lift_bed import scanner_routes as scanner_routes
from tests.test_config_flow import _advance_progress, _fresh_gate, _settings_input
from tests.test_detection import _make_service_info
from tests.test_sensai import receiver
from tests.test_setup_routes import ADDRESS, _typed


def test_app_frames_and_receive_boundaries():
    assert set(VECTORS) == set(range(1, 216))
    for row, (records, wire) in VECTORS.items():
        inputs = tuple(map(bytes.fromhex, records.split()))
        assert stareep_mi.frame(*inputs).hex() == wire, row
    stream = stareep_mi.MattressNotifications()
    packet = _mi_report(b"\x75\x01\x02", b"\x8d\x01")
    assert not stream.feed(packet[:-1] + bytes([packet[-1] ^ 1]) + packet[:1])
    assert not stream.feed(packet[1:10])
    assert stream.feed(packet[10:] + packet) == ((117, b"\x01\x02"), (141, b"\x01")) * 2


def _ad(name):
    return bytes((len(name) + 1, 9)) + name.encode()


def test_all_routes_and_colliding_apps():
    setup = setup_profile("ai_mattress")
    assert setup and setup.seed and setup.validate and len(MODELS) == 72
    for model, flags in MODELS.items():
        name, ad = names(model)
        info = _make_service_info(name=ad)
        info.raw = _ad(ad)
        info.device.name = name
        fields = setup.seed(MagicMock(), {}, info)
        assert fields == {"ble_device_name": name} and setup.validate(fields) == {}
        profile = app.identify(name)
        assert app.admits(ad) and profile and profile.model == model
        assert (profile.motors, profile.heat, profile.rates, profile.vibration) == tuple(
            f in flags for f in "efgi"
        )
        assert profile.sides == (("left",) if "c" in flags else shared.SIDES)
        assert profile.knead == bool(set(flags).intersection("ij"))
        assert profile.pad == (flags == "8")
        result = detect_bed_type_detailed(info)
        candidates = {result.bed_type, *(result.ambiguous_types or ())}
        assert "ai_mattress" in candidates, model
        if model in ("H122", "M62BS", "M61S"):
            assert "ai_bed" in candidates, model
        if model in ("H122", "M61S", "H126"):
            assert "sensai" in candidates, model
    for name in ("", "h126-012", "D D21", "H-other", "SOFA_1", "S8I", None):
        assert setup.validate({"ble_device_name": name}) and not app.identify(name)
    assert not app.admits("M36S") and app.admits("d M36S")
    alternate = app.identify("D M36S")
    assert alternate.motors and alternate.heat and not alternate.rates and len(alternate.sides) == 2
    assert app.identify("MM_IC_S").forced_single and app.identify("nex-s").forced_single
    assert not app.identify("NEX_2", {123: bytes.fromhex("aa0100000000")}).settings


def test_fresh_selection_and_unique_roles(hass, mock_bleak_client, monkeypatch):
    client = mock_bleak_client
    tx, rx = receiver(client, "H126")
    rx.properties = ["indicate"]
    assert transport.receiver(client, ADDRESS) == (tx, rx)
    (service,) = client.services
    service.characteristics.append(tx)
    with pytest.raises(BedNotConnectedError):
        transport.receiver(client, ADDRESS)
    client._connected_scanner = SimpleNamespace(source="hci0")
    packet = SimpleNamespace(
        device=client._connected_device,
        raw=b"\x02\x08x" + _ad("H126") + bytes.fromhex("09ff3412aa0100000000"),
    )
    scanner = client._connected_scanner
    monkeypatch.setattr(
        transport.bluetooth, "async_scanner_by_source", MagicMock(return_value=scanner)
    )
    fresh = MagicMock(return_value=packet)
    monkeypatch.setattr(transport, "fresh_scanner_advertisement", fresh)
    assert transport.fresh_selection(hass, ADDRESS, client, "H126") == (
        "H126",
        {0x1234: bytes.fromhex("aa0100000000")},
    )
    fresh.assert_called_once_with(scanner, ADDRESS)
    for name, raw in (
        ("H126", b""),
        ("H126", _ad("M36S")),
        ("H122", _ad("H126")),
        ("H126", b"\x20\x09H126"),
    ):
        packet.raw = raw
        with pytest.raises(BedNotConnectedError):
            transport.fresh_selection(hass, ADDRESS, client, name)
    fresh.return_value = None
    with pytest.raises(BedNotConnectedError):
        transport.fresh_selection(hass, ADDRESS, client, "H126")


@pytest.mark.parametrize("lost_slot", [False, True])
async def test_competing_scanners(hass, monkeypatch, scanner_routes, mock_bleak_client, lost_slot):
    host, proxy = scanner_routes
    name = "H126-012"
    lift._competing_routes(host, proxy, name)
    client = mock_bleak_client
    receiver(client, name)
    client.address = client._connected_device.address = lift.ADDRESS
    client._connected_scanner = proxy
    establish = lift._mock_connection(hass, [client])
    if lost_slot:
        lift._bluez_raw_receipt(host, name)

    async def connect_or_fail(*args, **kwargs):
        if kwargs["source"] == host.source:
            raise BleakOutOfConnectionSlotsError()
        return await establish(*args, **kwargs)

    connect = AsyncMock(side_effect=connect_or_fail)
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    monkeypatch.setattr(config_flow, "discover_services", AsyncMock())
    monkeypatch.setattr(config_flow, "async_prepare_fresh_proxy_gatt", AsyncMock(return_value=None))
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    result = await flow._probe_capabilities(
        lift.ADDRESS, host.source, "ai_mattress", sensai_name=name
    )
    assert result.connected and result.writable_count == 1, result.error
    assert [call.kwargs["source"] for call in connect.await_args_list] == (
        [host.source, proxy.source] if lost_slot else [proxy.source]
    )
    assert result.source == result.predicted_path.source == proxy.source
    client.write_gatt_char.assert_not_awaited()
    if lost_slot:
        return
    client._connected_scanner = host
    with pytest.raises(BedNotConnectedError):
        transport.fresh_selection(hass, lift.ADDRESS, client, name)
    lift._bluez_raw_receipt(host, name)
    evidence, _ = transport.gate_receiver(hass, lift.ADDRESS, name, host.source)
    assert evidence.source == host.source


@pytest.mark.parametrize("alternate_available", [True, False])
async def test_setup_loses_slot_after_proxy_cache_clear(
    hass, monkeypatch, scanner_routes, alternate_available
):
    host, proxy = scanner_routes
    name = "H126-012"
    lift._competing_routes(host, proxy, name)
    if alternate_available:
        lift._bluez_raw_receipt(host, name)
    previous, alternate = lift._client(proxy), lift._client(host)
    receiver(alternate, name)
    alternate.address = alternate._connected_device.address = lift.ADDRESS
    establish = lift._mock_connection(hass, [previous, alternate])

    async def connect_or_fail(*args, **kwargs):
        if kwargs["source"] == proxy.source and not previous.is_connected:
            raise BleakOutOfConnectionSlotsError()
        return await establish(*args, **kwargs)

    connect = AsyncMock(side_effect=connect_or_fail)
    prepare = AsyncMock(side_effect=[proxy.source, None])
    monkeypatch.setattr("bleak_retry_connector.establish_connection", connect)
    monkeypatch.setattr(config_flow, "discover_services", AsyncMock())
    monkeypatch.setattr(config_flow, "async_prepare_fresh_proxy_gatt", prepare)
    flow = config_flow.AdjustableBedConfigFlow()
    flow.hass = hass
    tracked = []
    result = await flow._probe_capabilities(
        lift.ADDRESS, proxy.source, "ai_mattress", sensai_name=name, client_tracker=tracked.append
    )
    assert result.connected is alternate_available, result.error
    previous.disconnect.assert_awaited_once()
    previous.write_gatt_char.assert_not_awaited()
    assert tracked[-1] is None
    assert [call.kwargs["source"] for call in connect.await_args_list] == [
        proxy.source,
        proxy.source,
        *([host.source] if alternate_available else []),
    ]
    if alternate_available:
        assert result.source == host.source and result.writable_count == 1
        assert [call.args[0] for call in prepare.await_args_list] == [previous, alternate]
        alternate.disconnect.assert_awaited_once()
        alternate.write_gatt_char.assert_not_awaited()


async def test_reconnect_qualifies_each_scanner_again(hass, monkeypatch, scanner_routes):
    host, proxy = scanner_routes
    name = "H126-012"
    lift._competing_routes(host, proxy, name)
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        unique_id=lift.ADDRESS,
        data={
            "address": lift.ADDRESS,
            "name": "Bed",
            "bed_type": "ai_mattress",
            "ble_device_name": name,
            "preferred_adapter": host.source,
        },
    )
    entry.add_to_hass(hass)
    clients = [lift._client(proxy), lift._client(host)]
    for client in clients:
        receiver(client, name)
        client.mtu_size = 185
        client.address = client._connected_device.address = lift.ADDRESS
    connect = lift._mock_connection(hass, clients)
    monkeypatch.setattr(coordinator_connection, "establish_connection", connect)
    monkeypatch.setattr(coordinator_connection, "close_stale_connections_by_address", AsyncMock())
    monkeypatch.setattr(app, "REFRESH_DELAY", 0)
    coordinator = AdjustableBedCoordinator(hass, entry)
    try:
        for client in clients:
            if client is clients[1]:
                lift._bluez_raw_receipt(host, name)
            assert await coordinator.async_connect(), coordinator._last_connection_error
            assert coordinator.client is client
            client.start_notify.assert_awaited_once()
            assert client.write_gatt_char.await_args_list[0].args[1].hex() == VECTORS[1][1]
            await coordinator.async_disconnect()
            client.stop_notify.assert_awaited_once()
    finally:
        await coordinator.async_shutdown()


@pytest.fixture
async def live(
    request,
    hass,
    enable_custom_integrations,
    mock_coordinator_connected,
    mock_bleak_client,
    mock_async_ble_device_from_address,
    monkeypatch,
):
    name = getattr(request, "param", "H126-012")
    client = mock_bleak_client
    client.mtu_size = 185
    mock_async_ble_device_from_address.return_value.name = name
    tx, rx = receiver(client, name)
    client._connected_scanner = SimpleNamespace(source="hci0")
    evidence, device = _fresh_gate("hci0", -55)
    device.address, device.name = ADDRESS, name
    monkeypatch.setattr(
        config_flow, "async_wait_for_advertisement", AsyncMock(return_value=(evidence, device))
    )
    monkeypatch.setattr(config_flow, "discover_services", AsyncMock())
    monkeypatch.setattr(config_flow, "read_ble_device_info", AsyncMock())
    monkeypatch.setattr(
        "bleak_retry_connector.establish_connection", AsyncMock(return_value=client)
    )
    monkeypatch.setattr(transport, "gate_receiver", MagicMock(return_value=(evidence, device)))
    monkeypatch.setattr(transport, "fresh_selection", MagicMock(return_value=(name, {})))
    monkeypatch.setattr(app, "REFRESH_DELAY", 0)
    result = await _typed(hass, "ai_mattress")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], _settings_input(result, {"name": "Bed", "ble_device_name": name})
    )
    result = await _advance_progress(hass, result)
    assert result["step_id"] == "verify_connection"
    sent = client.write_gatt_char
    sent.assert_not_awaited()
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    entry = result["result"]
    await hass.async_block_till_done()
    coordinator = entry_runtime(hass, entry.entry_id)
    bed = coordinator.controller
    assert isinstance(bed, AiMattressController)
    assert not bed.supports_motor_control and bed.supports_stop_all is bed.profile.motors
    assert all(
        b.enforce_confirmation and not b.entity_registry_enabled_default
        for b in bed.controller_button_specs
        if b.config
    )
    notify = client.start_notify.await_args.args[1]
    assert [args.args[1].hex() for args in sent.await_args_list] == [
        VECTORS[i][1] for i in (1, 2, 1)
    ]
    sent.reset_mock()

    def report(*items):
        notify(rx, bytearray(_mi_report(*items)))

    target = next(
        e.device_id
        for e in er.async_get(hass).entities.values()
        if e.config_entry_id == entry.entry_id and e.device_id
    )

    async def action(key, confirmed=False, **settings):
        await hass.services.async_call(
            const.DOMAIN,
            "ai_mattress",
            {"device_id": target, "action": key, "settings": settings, "confirmed": confirmed},
            blocking=True,
        )

    yield SimpleNamespace(
        device_id=target,
        bed=bed,
        report=report,
        client=client,
        tx=tx,
        sent=sent,
        action=action,
        values=coordinator.controller_state,
        coordinator=coordinator,
    )
    await hass.config_entries.async_unload(entry.entry_id)
    client.stop_notify.assert_awaited_with(rx)


@pytest.mark.parametrize("confirm_lock", [False, True])
async def test_lock_waits_for_confirmation(live, hass, confirm_lock):
    live.report(b"\x81\0\0\1\1", b"\x8d\0")

    async def write(_tx, data, *, response):
        if data.hex() in (VECTORS[90][1], VECTORS[91][1]):
            live.report(b"\x5b\1\x8d", b"\x8d\0")
        elif data.hex() == VECTORS[1][1] and live.bed.locked is True:
            live.report(b"\x8d\0")

    live.sent.side_effect = write
    await live.bed.lock(True)
    await hass.async_block_till_done()
    assert live.sent.await_args.args[1].hex() == VECTORS[1][1]
    with pytest.raises(ServiceValidationError):
        await live.bed.motor("left", "head", 1)
    live.report(b"\x8d\0")
    with pytest.raises(ServiceValidationError):
        await live.bed.motor("left", "head", 1)
    if confirm_lock:
        live.report(b"\x8d\1")
    else:
        await live.bed.lock(False)
        await hass.async_block_till_done()
    with pytest.raises(ServiceValidationError):
        await live.bed.motor("left", "head", 1)
    live.report(b"\x8d\0")
    await live.bed.motor("left", "head", 1)


@pytest.mark.parametrize("enabled", [True, False])
async def test_failed_lock_write_requires_positive_lock_feedback(live, hass, enabled):
    live.report(b"\x81\0\0\1\1", b"\x8d\0")
    command = VECTORS[90 if enabled else 91][1]

    async def write(_tx, data, *, response):
        if data.hex() == command:
            live.report(b"\x8d\1")
            raise BleakError("Write failed")

    live.sent.side_effect = write
    with pytest.raises(BedCommandFailedError):
        await live.coordinator.async_execute_controller_command(lambda bed: bed.lock(enabled))
    await hass.async_block_till_done()
    assert [call.args[1].hex() for call in live.sent.await_args_list] == [command, VECTORS[1][1]]
    live.report(b"\x8d\0")
    with pytest.raises(ServiceValidationError):
        await live.bed.motor("left", "head", 1)
    live.report(b"\x8d\1")
    with pytest.raises(ServiceValidationError):
        await live.bed.motor("left", "head", 1)
    live.report(b"\x8d\0")
    await live.bed.motor("left", "head", 1)


async def test_queued_changes_and_session_gates(live, hass):
    bed, report, sent = live.bed, live.report, live.sent
    with pytest.raises(ServiceValidationError):
        await bed.set_alarm_slot("right", 0, True)
    report(b"\x6b" + SLOTS)
    await bed.set_alarm_slot("right", 0, True)
    assert sent.await_args.args[1].hex() == VECTORS[72][1]
    fields = {"mattress_side": "right", "head": 10, "foot": 1}
    for status in (b"\x81\0\0\1\1", b"\x8d\xff", b"\x8d\1"):
        report(status)
        with pytest.raises(ServiceValidationError):
            await live.action("recall_motor", **fields)
    report(b"\x8d\0")
    await live.action("recall_motor", **fields)
    assert _mi_items(sent.await_args.args[1]) == (
        bytes.fromhex("18ffff0aff"),
        bytes.fromhex("18ff01ffff"),
    )
    for count, slot in ((3, 1), (4, 3)):
        report(bytes((129, 0, 0, 1, count == 4)))
        for gear in (0, 20):
            await bed.motor("right", "foot", gear)
            assert (
                sent.await_args.args[1].hex()
                == VECTORS[(86 if count == 3 else 88) + int(gear > 0)][1]
            )
        assert _mi_items(sent.await_args.args[1]) == (
            protocol.partial(24, 4, slot, 20),
        )
    async with bed.ble_lock:
        move = asyncio.create_task(bed.motor("right", "foot", 10))
        await asyncio.sleep(0)
        report(b"\x8d\1")
    with pytest.raises(ServiceValidationError):
        await move
    sent.reset_mock()
    schedule = {
        "zone": "left_1",
        "enabled": True,
        "start": "22:00",
        "end": "07:00",
        "weekdays": ["tuesday", "wednesday", "thursday", "friday", "saturday"],
        "preset": 33,
        "temperature": 32,
    }
    with pytest.raises(ServiceValidationError):
        await live.action("heat_schedule", **schedule)
    sent.assert_not_awaited()
    await live.action("heat_schedule", confirmed=True, **schedule)
    assert sent.await_args.args[1].hex() == VECTORS[131][1]
    report(b"\x5b\0\x66")
    await hass.async_block_till_done()
    assert sent.await_args.args[1].hex() == VECTORS[1][1]
    await bed.stop_notify()
    bed.on_disconnect()
    report(b"\x8d\0")
    assert bed.locked is None and not bed.slots


async def test_settings_that_the_app_shortens_are_sent_whole(live):
    """The app drops the zero byte that these start with. None of its frozen messages has one."""
    live.report(b"\x81\0\0\1\1", b"\x8d\0")
    await live.bed.heat("left", 0, False, 32)
    assert live.sent.await_args_list[0].args[1].hex() == (
        "aa10150016fe95bbb38899731cf3366375bcdde4d6"
    )
    await live.bed.motor("right", "head", 19)
    assert live.sent.await_args.args[1].hex() == "aa1015004086b72343ecdc7298fa4682ab5f0f84ea"


async def test_air_gesture_and_chunk_settlement(live):
    for op, size, rows in ((98, 24, (212, 214)), (139, 40, (213, 215))):
        data = bytearray(size)
        data[7] = 16
        live.report(bytes([op]) + data)
        await live.action("step_firmness", zone="left_waist", increase=False)
        assert live.sent.await_args.args[1].hex() == VECTORS[rows[0]][1]
        await live.action("firmness", zones=["left_leg"], level=20)
        assert live.sent.await_args.args[1].hex() == VECTORS[rows[1]][1]
    started, release = asyncio.Event(), asyncio.Event()
    pieces = []

    async def write(_tx, data, *, response):
        assert response
        if len(data) > 20:
            raise BleakError("Invalid Attribute Value Length")
        pieces.append(data)
        started.set()
        await release.wait()

    live.sent.side_effect = write
    task = asyncio.create_task(live.bed.firmness(["left_leg"], 20))
    await asyncio.wait_for(started.wait(), 1)
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert b"".join(pieces).hex() == VECTORS[215][1]


@pytest.mark.parametrize("live", ["NEX_012", "MM_IB_S"], indirect=True)
async def test_pad_firmware_plans_and_timers(live, monkeypatch):
    bed, report, sent = live.bed, live.report, live.sent
    monkeypatch.setattr(app, "CURVE_DELAY", 0)
    report(b"\x14V1.0.48-199", bytes.fromhex("e70101191a1b1c010100000000"))
    assert not bed.switchable
    with pytest.raises(ServiceValidationError):
        await bed.anti_mite("two_hours")
    with pytest.raises(ServiceValidationError):
        await live.action("delete_plan", confirmed=True, mattress_side="left", slot=1)
    report(b"\x14V1.0.49-200", b"\xf2" + PLAN, b"\xf3" + PLAN)
    assert bed.switchable
    report(b"\xef\x00", b"\x93\x01\x01")
    assert not bed.switchable and not bed.fahrenheit
    await live.action(
        "edit_plan",
        confirmed=True,
        mattress_side="left",
        slot=2,
        start="23:00",
        end="06:30",
        enabled=True,
        weekdays=["tuesday", "wednesday", "thursday", "friday", "saturday"],
        ai=True,
        temperatures=[28, 31, 28],
    )
    assert sent.await_args.args[1].hex() == VECTORS[206][1]
    report(b"\xf2" + PLAN)
    assert bed.plans[0][1] is not None
    if bed.route.forced_single:
        with pytest.raises(ServiceValidationError):
            await bed.change_layout(True)
    else:
        await bed.change_layout(True)
        assert _mi_items(sent.await_args.args[1]) == (
            bytes.fromhex(VECTORS[206][0].split()[1]),
        )
        for i, side in enumerate(shared.SIDES):
            for slot in (1, 2, 3):
                await live.action(
                    "upload_curve",
                    confirmed=True,
                    mattress_side=side,
                    slot=slot,
                    points=[22, 25.3, 24],
                )
                assert sent.await_args.args[1].hex() == VECTORS[194 + i * 3 + slot][1]
    for index, side in enumerate(shared.SIDES):
        bed.pending.clear()
        report(bytes.fromhex("e70101191a1b1c131300000000"))
        with pytest.raises(ServiceValidationError):
            await bed.timer(side, 1)
        await bed.timer(side, 0, confirmed=True)
        assert sent.await_args.args[1].hex() == VECTORS[(172 if bed.dual else 174) + index][1]
        other = shared.SIDES[1 - index]
        assert live.values[f"sensai_{side}_pad"] is True
        assert live.values[f"sensai_{other}_pad"] is (not bed.dual)
        if bed.dual:
            with pytest.raises(ServiceValidationError):
                await bed.pad_target(other, 32)
    await bed.anti_mite("two_hours")
    with pytest.raises(ServiceValidationError):
        await bed.fan("quiet")
    await bed.anti_mite("off")


@pytest.mark.parametrize("live", ["NEX_012"], indirect=True)
async def test_separate_pad_preserves_plan_slots_and_deletions(live):
    bed, report, sent = live.bed, live.report, live.sent
    blank = b"\xff" * 14
    first = PLAN[:14]
    second = bytes.fromhex("1700061e021c021f021c013e0101")
    report(b"\xf2" + first + second + blank, b"\xf3" + blank * 3)
    await bed.change_layout(True)
    assert [_mi_items(c.args[1]) for c in sent.await_args_list] == [
        (b"\xeb\x01",),
        (b"\xf3" + first + second + blank,),
    ]
    # The pad subsequently removes the first plan. Editing slot three must keep it absent.
    report(b"\xf3" + blank + second + blank)
    await bed.edit_plan("right", 3, "edit", first)
    assert _mi_items(sent.await_args.args[1]) == (b"\xf3" + blank + second + first,)


@pytest.mark.parametrize("live", ["NEX_012"], indirect=True)
@pytest.mark.parametrize("during_write", [False, True])
async def test_pad_copy_waits_for_right_feedback_and_accepts_deleted_active(live, during_write):
    bed, report, sent = live.bed, live.report, live.sent
    blank = b"\xff" * 14
    active = PLAN[:12] + b"\x01\x00"
    report(b"\xf2" + active + blank * 2, b"\xf3" + blank * 3)
    previous = bed.persisted_app_state["plans"][1]

    async def clear_right(_tx, packet, **kwargs):
        if during_write and _mi_items(packet)[0][0] == 0xF3:
            report(b"\xf3" + blank * 3)

    sent.side_effect = clear_right
    await bed.change_layout(True)
    assert bed.dual and bed.persisted_app_state["plans"][1] == previous
    with pytest.raises(ServiceValidationError) as err:
        await bed.edit_plan("right", 2, "edit", PLAN[:14])
    assert err.value.translation_key == "ai_mattress_sync"
    assert sent.await_count == 2
    report(b"\xf3" + blank * 3)
    sent.side_effect = None
    await bed.edit_plan("right", 2, "edit", PLAN[:14])
    assert _mi_items(sent.await_args.args[1]) == (b"\xf3" + blank + PLAN[:14] + blank,)


@pytest.mark.parametrize("live", ["NEX_012"], indirect=True)
@pytest.mark.parametrize("width", [11, 13, 14])
async def test_separation_preserves_copied_fields_in_short_feedback(live, width):
    bed, report, sent = live.bed, live.report, live.sent
    blank = b"\xff" * 14
    active = PLAN[:11] + b"\x3e\x01\x01"
    report(b"\xf2" + active + blank * 2, b"\xf3" + PLAN)
    await bed.change_layout(True)
    # The next report may arrive on a new connection after a different left-side edit.
    await bed.edit_plan("left", 1, "delete")
    saved = bed.persisted_app_state
    bed.restore_persisted_app_state({})
    bed.restore_persisted_app_state(saved)
    report(b"\xf3" + active[:width] + blank[:width] * 2)
    await bed.edit_plan("right", 2, "edit", PLAN[:14])
    assert _mi_items(sent.await_args.args[1]) == (b"\xf3" + active + PLAN[:14] + blank,)


@pytest.mark.parametrize("live", ["NEX_012"], indirect=True)
@pytest.mark.parametrize("width", [11, 13])
async def test_unrecognized_short_copy_report_cannot_seed_a_write(live, width):
    bed, report, sent = live.bed, live.report, live.sent
    blank = b"\xff" * 14
    changed = bytes.fromhex("1700061e021c021f021c013e0101")
    report(b"\xf2" + PLAN, b"\xf3" + blank * 3)
    await bed.change_layout(True)
    report(b"\xf3" + changed[:width] + blank[:width] * 2)
    with pytest.raises(ServiceValidationError) as err:
        await bed.edit_plan("right", 2, "edit", PLAN[:14])
    assert err.value.translation_key == "ai_mattress_sync"
    assert sent.await_count == 2
    report(b"\xf3" + changed + blank * 2)
    await bed.edit_plan("right", 2, "edit", PLAN[:14])
    assert _mi_items(sent.await_args.args[1]) == (b"\xf3" + changed + PLAN[:14] + blank,)


@pytest.mark.parametrize("live", ["NEX_012"], indirect=True)
async def test_pad_separation_rechecks_left_and_can_retry(live):
    bed, report, sent = live.bed, live.report, live.sent
    report(b"\xf2" + PLAN, b"\xf3" + bytes(42))
    changed = bytes.fromhex(VECTORS[210][0])[1:]

    async def replace_left(_tx, packet, **kwargs):
        if _mi_items(packet) == (b"\xeb\x01",):
            report(b"\xf2" + changed)

    sent.side_effect = replace_left
    with pytest.raises(ServiceValidationError):
        await bed.change_layout(True)
    assert sent.await_count == 1 and not bed.dual
    saved = bed.persisted_app_state
    bed.restore_persisted_app_state(saved)
    with pytest.raises(ServiceValidationError):
        await bed.edit_plan("left", 1, "delete")
    sent.side_effect = None
    report(b"\xf2" + changed, b"\xf3" + bytes(42))
    await bed.change_layout(True)
    assert bed.dual and sent.await_args.args[1].hex() == VECTORS[210][1]


@pytest.mark.parametrize("live", ["NEX_012"], indirect=True)
@pytest.mark.parametrize("power", ["0000", "0100", "0001", "0101"])
async def test_pad_power_and_target_together(live, power):
    bed, report, sent = live.bed, live.report, live.sent
    report(bytes.fromhex(f"e7{power}191a1b1c010100000000"))
    with pytest.raises(ServiceValidationError):
        await bed.pad_climate("left", True, 41)
    sent.assert_not_awaited()
    await bed.pad_climate("left", True, 35)
    expected = [] if power == "0101" else [(b"\xe0\x01\x01",)]
    expected.append((b"\xe1\x00\x23", b"\xe1\x01\x23"))
    assert [_mi_items(c.args[1]) for c in sent.await_args_list] == expected


@pytest.mark.parametrize("live", ["NEX_012"], indirect=True)
async def test_failed_plan_copy_leaves_sides_unavailable_until_linked(live):
    bed, report, sent = live.bed, live.report, live.sent
    report(b"\xf2" + PLAN, b"\xf3" + bytes(42))

    async def interrupt(_tx, packet, **kwargs):
        if _mi_items(packet)[0][0] == 0xF3:
            assert not bed.dual
            raise BleakError("Write failed")

    sent.side_effect = interrupt
    with pytest.raises(BedCommandFailedError):
        await live.coordinator.async_execute_controller_command(lambda c: c.change_layout(True))
    assert not bed.dual
    saved = bed.persisted_app_state
    assert saved["separating"] and not saved["dual"]
    sent.side_effect = None
    sent.reset_mock()
    for side in shared.SIDES:
        with pytest.raises(ServiceValidationError) as err:
            await bed.pad_climate(side, True, None)
        assert err.value.translation_key == "ai_mattress_layout"
    sent.assert_not_awaited()
    await live.coordinator.async_execute_controller_command(lambda c: c.change_layout(False))
    assert not bed.persisted_app_state["separating"]
    assert _mi_items(sent.await_args.args[1]) == (b"\xeb\x00",)


@pytest.mark.parametrize("live", ["NEX_012"], indirect=True)
@pytest.mark.parametrize("width", [11, 13])
@pytest.mark.parametrize("early", ["empty", "full", "short"])
async def test_stale_report_during_successful_copy_cannot_replace_plan(live, width, early):
    bed, report, sent = live.bed, live.report, live.sent
    blank = b"\xff" * 14
    copied = PLAN[:11] + b"\x3e\x01\x01" if width == 11 else PLAN[:13] + b"\x01"
    short = copied[:width] + blank[:width] * 2
    report(b"\xf2" + copied + blank * 2, b"\xf3" + PLAN)

    async def stale(_tx, packet, **kwargs):
        if _mi_items(packet)[0][0] == 0xF3:
            report(b"\xf3" + {"empty": blank[:width] * 3, "full": PLAN, "short": short}[early])

    sent.side_effect = stale
    await bed.change_layout(True)
    sent.side_effect = None
    with pytest.raises(ServiceValidationError) as err:
        await live.action("delete_plan", confirmed=True, mattress_side="right", slot=2)
    assert err.value.translation_key == "ai_mattress_sync"
    assert sent.await_count == 2
    report(b"\xf3" + short)
    await live.action("delete_plan", confirmed=True, mattress_side="right", slot=2)
    assert _mi_items(sent.await_args.args[1]) == (b"\xf3" + copied + blank * 2,)


@pytest.mark.parametrize("live", ["NEX_012"], indirect=True)
@pytest.mark.parametrize("width", [11, 13])
@pytest.mark.parametrize("early", ["short", "empty", "full"])
async def test_failed_copy_cannot_supply_omitted_fields(live, width, early):
    bed, report, sent = live.bed, live.report, live.sent
    blank = b"\xff" * 14
    old = PLAN[:14]
    proposed = old[:11] + b"\x3e\x01\x01" if width == 11 else old[:13] + b"\x01"
    short_report = b"\xf3" + old[:width] + blank[:width] * 2
    before_failure = {
        "short": short_report,
        "empty": b"\xf3" + blank[:width] * 3,
        "full": b"\xf3" + PLAN,
    }
    report(b"\xf2" + proposed + blank * 2, b"\xf3" + PLAN)

    async def interrupt(_tx, packet, **kwargs):
        if _mi_items(packet)[0][0] == 0xF3:
            report(before_failure[early])
            raise BleakError("Write failed")

    sent.side_effect = interrupt
    with pytest.raises(BedCommandFailedError):
        await live.coordinator.async_execute_controller_command(lambda c: c.change_layout(True))
    sent.side_effect = None
    await live.coordinator.async_execute_controller_command(lambda c: c.change_layout(False))
    saved = bed.persisted_app_state
    bed.restore_persisted_app_state({})
    bed.restore_persisted_app_state(saved)
    report(short_report)
    sent.reset_mock()
    with pytest.raises(ServiceValidationError) as err:
        await live.action("delete_plan", confirmed=True, mattress_side="left", slot=2)
    assert err.value.translation_key == "ai_mattress_sync"
    sent.assert_not_awaited()
    if early == "full":

        async def echo(_tx, packet, **kwargs):
            if _mi_items(packet)[0][0] == 0xF3:
                report(b"\xf3" + proposed + blank * 2)

        sent.side_effect = echo
        await live.coordinator.async_execute_controller_command(lambda c: c.change_layout(True))
        sent.side_effect = None
        await live.action("delete_plan", confirmed=True, mattress_side="right", slot=2)
        expected = proposed
    else:
        report(b"\xf3" + PLAN)
        await live.action("delete_plan", confirmed=True, mattress_side="left", slot=2)
        expected = old
    assert _mi_items(sent.await_args.args[1]) == (b"\xf3" + expected + blank * 2,)


@pytest.mark.parametrize("live", ["NEX_012"], indirect=True)
async def test_pad_pending_survives_stale_power_and_rejected_change(live):
    bed, report, sent = live.bed, live.report, live.sent
    off = bytes.fromhex("e70000191a1b1c010100000000")
    report(off)
    await bed.anti_mite("four_hours")
    report(off)
    assert bed.pad_power and bed.modes[0] == 9
    with pytest.raises(ServiceValidationError):
        await bed.fan("quiet")
    report(off)
    with pytest.raises(ServiceValidationError):
        await bed.fan("quiet")
    assert sent.await_count == 1


@pytest.mark.parametrize("live", ["D23-123"], indirect=True)
async def test_single_heat_side_has_separate_four_tile_schedule(live):
    # Manual controls follow the visible side. The scheduler has its own list of four tiles.
    with pytest.raises(ServiceValidationError):
        await live.bed.heat("right", 0, False, 31)
    live.sent.assert_not_awaited()
    await live.action(
        "heat_schedule",
        confirmed=True,
        zone="right_1",
        enabled=True,
        start="22:00",
        end="07:00",
        weekdays=["tuesday"],
        preset=33,
        temperature=32,
    )
    assert _mi_items(live.sent.await_args.args[1]) == (
        bytes.fromhex("66010116000700022120ffff"),
    )


def test_simulated_settings_merge_and_survive_refresh():
    receiver = Mattress(
        SimpleNamespace(receiver_options={"model": "H126", "motors": 4, "volume": 98})
    )
    receiver.replies(b"\x34\x00")
    for edit, expected in (
        ("58ffffffff161e0700", "58161e0700161e0700"),
        ("7502ff", "750201"),
    ):
        assert receiver.replies(bytes.fromhex(edit))[-1] == bytes.fromhex(expected)
        assert bytes.fromhex(expected) in receiver.replies(b"\x34\x00")


@pytest.mark.parametrize("live", ["NEX_012"], indirect=True)
async def test_independent_pad_edits_and_linked_deletion(live, monkeypatch):
    from homeassistant.util import dt as dt_util

    bed, report, sent = live.bed, live.report, live.sent
    report(b"\x14V1.0.49-200", b"\xf2" + bytes(42), b"\xf3" + bytes(42))
    for packet in ("", "e70101191a1b1cffff00000000", "e70101191a1b1c090900000000"):
        if packet:
            report(bytes.fromhex(packet))
        with pytest.raises(ServiceValidationError):
            await bed.fan("quiet")
        with pytest.raises(ServiceValidationError):
            await bed.pad_climate("left", True, None)
    sent.assert_not_awaited()
    report(bytes.fromhex("e70101191a1b1c010100000000"))
    monkeypatch.setattr(dt_util, "now", lambda: datetime(2026, 12, 20, 8, 30, tzinfo=UTC))
    for enabled, start, hours, row in ((True, "22:00", 4, 186), (False, "08:30", 2, 187)):
        await live.action("reserve", enabled=enabled, start=start, hours=hours)
        assert sent.await_args.args[1].hex() == VECTORS[row][1]
    await bed.change_layout(True)
    manual = protocol.plan(time(22, 30), time(7), 127, True, False, [32, 31, 33], [30, 100, 60])
    for i, side in enumerate(shared.SIDES):
        for slot in range(1, 4):
            await bed.edit_plan(side, slot, "edit", manual)
            assert sent.await_args.args[1].hex() == VECTORS[187 + slot + i * 3][1]
            await live.action("delete_plan", confirmed=True, mattress_side=side, slot=slot)
        await bed.pad_climate(side, False, None)
        assert sent.await_args.args[1].hex() == VECTORS[162 - 2 * i][1]
        await bed.pad_climate(side, True, None)
        assert sent.await_args.args[1].hex() == VECTORS[161 - 2 * i][1]
        await live.action("pad_temperature", mattress_side=side, temperature=16 if not i else 40)
        assert sent.await_args.args[1].hex() == VECTORS[165 + i][1]
        await bed.timer(side, 0 if not i else 12)
        assert sent.await_args.args[1].hex() == VECTORS[169 + i][1]
    blank = bytes([255]) * 14
    slot = PLAN[:14]
    active = slot[:12] + b"\1\0"
    ai = bytes.fromhex("1700061e021c021f021c013e0101")
    # First accept the empty report matching the last deletion, then a new list.
    report(b"\xf2" + bytes(42), b"\xf3" + bytes(42))
    report(b"\xf3" + slot + blank + active)
    await live.action("toggle_plan", confirmed=True, mattress_side="right", slot=3)
    assert sent.await_args.args[1].hex() == VECTORS[207][1]
    report(b"\xf3" + slot + blank + slot)
    report(b"\xf2" + active + manual + slot, b"\xf3" + slot + manual + ai)
    await bed.change_layout(False)
    await live.action("delete_plan", confirmed=True, mattress_side="left", slot=2)
    assert [call.args[1].hex() for call in sent.await_args_list[-2:]] == [
        VECTORS[i][1] for i in (208, 209)
    ]


async def test_stop_ends_a_movement_the_bed_makes_by_itself(live, hass):
    # Stareep's "End running" frame for the same receiver: all four motors.
    await hass.services.async_call(
        const.DOMAIN, "stop_all", {"device_id": live.device_id}, blocking=True
    )
    assert live.sent.await_args.args[1] == stareep_mi.STRETCH_STOP


async def test_stop_reconnects_because_the_movement_goes_on_without_the_link(live):
    await live.coordinator.async_disconnect()
    live.sent.reset_mock()
    out_of_reach = patch.object(
        live.coordinator, "async_ensure_connected", AsyncMock(return_value=False)
    )
    with out_of_reach, pytest.raises(BedNotConnectedError):
        await live.coordinator.async_stop_command()
    # Before the first connection of a session, the saved name tells which model it is.
    with patch.object(live.coordinator, "_offline_controller", None):
        assert live.coordinator.capability_controller is None
        assert live.coordinator.reconnect_for_explicit_stop
    assert not live.sent.await_count
    await live.coordinator.async_stop_command()
    frames = [call.args[1] for call in live.sent.await_args_list]
    assert frames.count(stareep_mi.STRETCH_STOP) == 1


@pytest.mark.parametrize("live", ["NEX_012"], indirect=True)
async def test_explicit_stop_without_motors_reports_cancellation_only(live, hass):
    live.sent.reset_mock()
    with (
        patch.object(live.coordinator, "_controller", None),
        patch.object(live.coordinator, "_offline_controller", None),
    ):
        assert not live.coordinator.reconnect_for_explicit_stop
    before = live.coordinator.cancel_counter
    with pytest.raises(ServiceValidationError) as error:
        await hass.services.async_call(
            const.DOMAIN, "stop_all", {"device_id": live.device_id}, blocking=True
        )
    assert error.value.translation_key == "ai_mattress_stop_unavailable"
    assert live.coordinator.cancel_counter > before
    live.sent.assert_not_awaited()


async def test_status_and_clock(live, monkeypatch, hass):
    from homeassistant.util import dt as dt_util

    for offset in (0, 1):
        now = datetime.fromtimestamp(0x65000000 + offset, timezone(timedelta(hours=8)))
        monkeypatch.setattr(dt_util, "now", lambda now=now: now)
        await live.bed.sync_clock()
        assert live.sent.await_args.args[1].hex() == VECTORS[3 + offset][1]
    report = live.report
    report(bytes.fromhex("58161e07001700081e"), bytes.fromhex("58ffffffff161e0700"))
    assert live.values["sensai_left_sleep_window"] == "22:30 – 07:00"
    assert live.values["sensai_right_sleep_window"] == "22:30 – 07:00"
    report(b"\x24\0\0", b"\x24\x01\x50", b"\x24\x01\x40")
    assert live.values["mattress_update"] == "Downloading (80%)"
    report(b"\x24\x02\x10", b"\x5b\x01\xb3")
    assert live.values["mattress_update"] == "Succeeded (100%)"
    assert live.values["mattress_restore_result"] == "Succeeded"
    report(b"\x6e\x10")
    assert "mattress_quality" not in live.values
    monkeypatch.setattr(app, "TEST_DELAY", 0)
    await live.bed.quality()
    report(b"\x6e\x10")
    assert live.values["mattress_quality"] == "Running"
    report(b"\x6e\x22" + bytes(range(12)))
    await hass.async_block_till_done()
    assert "4: Leak" in live.values["mattress_quality"]


@pytest.mark.parametrize(
    ("instant", "local"), [(0, "2026-01-02 03:04:05"), (1, "2026-07-16 02:19:56")]
)
def test_two_way_wire(instant, local):
    store = wire_store.load(family="ai_mattress")
    base = datetime.fromisoformat(local).replace(tzinfo=timezone(timedelta(hours=8)))
    assert len(store["scenarios"]) == 13
    for case in store["scenarios"].values():
        wire_store.require_full(case)
        stream = wire_contract.timeline(case, store["chars"], instant)
        subscribe, *writes = stream.operations
        assert subscribe.kind == "notify" and subscribe.characteristic == shared.NOTIFY
        assert [w.payload.hex() for w in writes[:2]] == [VECTORS[i][1] for i in (1, 2)]
        clocks = []
        for write in writes:
            assert write.kind is True and write.characteristic == shared.WRITE
            for item in _mi_items(write.payload):
                if item[0] == 18:
                    clocks.append(item)
                    assert int.from_bytes(item[1:], "big") == int(
                        (base + timedelta(milliseconds=write.at_ms)).timestamp()
                    )
        assert clocks and stream.device and stream.published
