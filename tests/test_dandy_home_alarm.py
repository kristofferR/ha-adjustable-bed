"""Exercise DANDY HOME alarm ownership and readback through Home Assistant."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
from bleak import BleakClient
from homeassistant.const import CONF_ADDRESS, CONF_NAME, STATE_OFF, STATE_ON
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.app_state_store import app_state_slot
from custom_components.adjustable_bed.const import (
    BED_TYPE_DANDY_HOME,
    CONF_BED_TYPE,
    CONF_CONNECTION_MODE,
    CONF_DANDY_HOME_CONFIRMED_ADDRESS,
    DOMAIN,
)
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.pairing import build_pair_entry_data
from custom_components.adjustable_bed.profiles import dandy_home as profile
from custom_components.adjustable_bed.runtime_data import loaded_runtime
from scripts.wire_beds.dandy_home import DandyHome
from tests.hold_lease_wire import virtual_clock
from tests.test_dandy_home import (
    ADDRESS,
    ALARM_REPLY,
    OK6,
    _client,
    _enable_alarm_gatt,
)
from tests.test_dandy_home import receiver as _receiver_fixture
from tests.test_wire_dandy_home import VECTORS

receiver = _receiver_fixture
NOW = datetime(2026, 12, 3, 5, 7, 9, tzinfo=UTC)
EMPTY_V6 = "ed80030000000000000000000000008f"
UNKNOWN_V6 = "ed8003061e013e00000000000000002c"
OTHER_SLOT_V6 = "ed80030000003e010000000000000050"
CLEAR = AlarmRequest(enabled=False, confirm_custom_position=True, reference_time=NOW)
ARM = AlarmRequest(enabled=True, hour=6, minute=37, weekdays=(1, 3, 5), wake_action="flat",
                   confirm_custom_position=True, reference_time=NOW)


def _advertisement(monkeypatch, name="receiver", raw=OK6):
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.dandy_home.async_freshest_raw_advertisements",
        lambda *_: ((name, raw),),
    )
    monkeypatch.setattr("custom_components.adjustable_bed.beds.dandy_home.dt_util.now", lambda: NOW)


def _frames(client):
    return [call.args[1].hex() for call in client.write_gatt_char.await_args_list]


@pytest.mark.parametrize(("dialect", "name", "raw", "position"), [
    ("version_6", "receiver", OK6, 62),
    ("box_info", "smartbed0123456789", b"", 5),
    ("legacy", "Receiver-12345678", bytes.fromhex("08ff5900444f540000"), 5),
])
async def test_loaded_receiver_alarm_actions_and_status(
    hass, enable_custom_integrations, mock_coordinator_connected, mock_bleak_client,
    monkeypatch, dialect, name, raw, position,
):
    _advertisement(monkeypatch, name, raw)
    client = mock_bleak_client
    client.address = ADDRESS
    link, writer = _client()
    client.services = link.services
    reader = _enable_alarm_gatt(client, writer)
    bed = DandyHome(dialect, (6, 30, 1, position))
    vectors = VECTORS[dialect]
    clear_submitted = asyncio.Event()
    clear_ack: asyncio.Event | None = None

    async def subscribe(char, callback):
        assert char is reader
        bed.respond("subscribe", char.uuid, b"", 0, Mock())

    def notify(uuid, reply):
        assert uuid == reader.uuid
        client.start_notify.await_args.args[1](reader, bytearray(reply))

    async def write(char, data, *, response):
        assert char is writer and (response or data.startswith(b"\x05\x02"))
        bed.respond("write", char.uuid, data, 0, notify)
        if clear_ack is not None and data.hex() == vectors.clear[0]:
            clear_submitted.set()
            await clear_ack.wait()

    client.start_notify.side_effect = subscribe
    client.write_gatt_char.side_effect = write
    entry = MockConfigEntry(
        domain=DOMAIN, title="Dandy bed", unique_id=ADDRESS, version=5, minor_version=14,
        data={
            CONF_ADDRESS: ADDRESS, CONF_NAME: "Dandy bed", CONF_BED_TYPE: BED_TYPE_DANDY_HOME,
            CONF_DANDY_HOME_CONFIRMED_ADDRESS: ADDRESS, CONF_CONNECTION_MODE: "always",
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = loaded_runtime(hass, entry.entry_id)
    assert runtime is not None and await runtime.async_connect()

    registry = er.async_get(hass)

    def enable(domain, unique_id):
        entity_id = registry.async_get_entity_id(domain, DOMAIN, f"{ADDRESS}_{unique_id}")
        assert entity_id is not None, (domain, unique_id)
        registry.async_update_entity(entity_id, disabled_by=None)
        return entity_id

    refresh = enable("button", "dandy_home_alarm_status_refresh")
    status = enable("binary_sensor", "dandy_home_alarm_scheduled")
    # The entity platform reloads entities enabled from the registry.
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    runtime = loaded_runtime(hass, entry.entry_id)
    assert runtime is not None and await runtime.async_connect()
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, ADDRESS), entry.entry_id)
    assert device is not None

    async def call(action, **data):
        await hass.services.async_call(DOMAIN, action, {"device_id": device.id, **data}, blocking=True)

    with virtual_clock():
        client.write_gatt_char.reset_mock()
        with pytest.raises(ServiceValidationError) as error:
            await call("sync_clock")
        assert error.value.translation_key == "dandy_home_alarm_too_near"
        assert _frames(client) == [vectors.query]

        with pytest.raises(ServiceValidationError) as error:
            await call("set_alarm", enabled=True, time="06:37", wake_action="flat")
        assert error.value.translation_key == "dandy_home_alarm_conflict"
        with pytest.raises(ServiceValidationError):
            await call("set_alarm", enabled=False, confirm_custom_position=True)

        await hass.services.async_call("button", "press", {"entity_id": refresh}, blocking=True)
        state = hass.states.get(status)
        assert state is not None and state.state == STATE_ON
        assert state.attributes["alarm_time"] == "06:30"
        assert state.attributes["alarm_weekdays"] == ("sunday",)
        assert state.attributes["alarm_wake_position"] == (
            "unknown" if position == 62 else "memory_3"
        )
        assert state.attributes["alarm_other_slots"] is False
        with pytest.raises(ServiceValidationError):
            await call("set_alarm", enabled=False)

        client.write_gatt_char.reset_mock()
        await call("set_alarm", enabled=False, confirm_custom_position=True)
        clear = [vectors.clear[0]] * (2 if dialect == "version_6" else 1)
        assert _frames(client) == [vectors.query, *clear, vectors.query]
        assert hass.states.get(status).state == STATE_OFF
        assert runtime.controller.persisted_app_state["owned_alarm"] is None

        client.write_gatt_char.reset_mock()
        await call("sync_clock")
        assert _frames(client) == [vectors.query, vectors.clock]
        for action, code in {
            "zero_g": 1, "memory_1": 2, "anti_snore": 4, "memory_3": 5, "memory_2": 6, "flat": 9,
        }.items():
            await call("set_alarm", enabled=True, time="06:37", weekdays=["sunday"],
                       wake_action=action, confirm_custom_position=True)
            assert bed.alarm[2] == 0x81
            assert bed.alarm[3] == (
                {1: 13, 2: 14, 4: 16, 5: 17, 6: 19, 9: 28}[code] if dialect == "version_6" else code
            )
            assert hass.states.get(status).attributes["alarm_wake_position"] == action

        if dialect == "version_6":
            left_head = registry.async_get_entity_id("cover", DOMAIN, f"{ADDRESS}_back")
            assert left_head is not None
            clear_ack = asyncio.Event()
            client.write_gatt_char.reset_mock()
            clear_task = asyncio.create_task(call("set_alarm", enabled=False))
            await clear_submitted.wait()
            try:
                await hass.services.async_call("cover", "stop_cover", {"entity_id": left_head}, blocking=True)
                with pytest.raises(HomeAssistantError) as error:
                    await clear_task
                assert error.value.translation_key == "dandy_home_alarm_unconfirmed"
            finally:
                clear_ack.set()
            assert _frames(client) == [vectors.query, vectors.clear[0], *["05020000000000"] * 3]
            assert runtime.controller.persisted_app_state["verified"] is False
            await hass.services.async_call("button", "press", {"entity_id": refresh}, blocking=True)
            assert hass.states.get(status).state == STATE_OFF
            assert runtime.controller.persisted_app_state["owned_alarm"] is not None

        # The stock app can remove and later recreate the exact alarm bytes.
        # Even matching bytes after a new connection do not restore ownership.
        clear_ack = None
        await call("set_alarm", enabled=True, time="06:37", weekdays=["sunday"], wake_action="flat")
        old_alarm = bed.alarm
        bed.alarm = (0, 0, 0, 0)
        await hass.services.async_call("button", "press", {"entity_id": refresh}, blocking=True)
        assert runtime.controller.persisted_app_state["missing"] is True
        bed.alarm = old_alarm

    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    runtime = loaded_runtime(hass, entry.entry_id)
    assert runtime is not None and await runtime.async_connect()
    with virtual_clock():
        client.write_gatt_char.reset_mock()
        await call("set_alarm", enabled=True, time="06:37", weekdays=["sunday"], wake_action="flat")
        assert runtime.controller.persisted_app_state["verified"] is False
        with pytest.raises(ServiceValidationError) as error:
            await call("set_alarm", enabled=False, confirm_custom_position=True)
        assert error.value.translation_key == "dandy_home_alarm_conflict"
        await hass.services.async_call("button", "press", {"entity_id": refresh}, blocking=True)
        with pytest.raises(ServiceValidationError) as error:
            await call("set_alarm", enabled=False)
        assert error.value.translation_key == "dandy_home_alarm_conflict"
        assert _frames(client) == [vectors.query] * 4
        await call("set_alarm", enabled=False, confirm_custom_position=True)
        assert _frames(client)[4:] == [vectors.query, *clear, vectors.query]
        assert bed.alarm == (0, 0, 0, 0)


@pytest.mark.parametrize("reason", ["changed_preset", "additional_slot", "replaced_link", "conflicting_rx"])
async def test_review_cannot_clear_a_different_or_replaced_observation(receiver, monkeypatch, reason):
    coordinator, controller, client, writer = receiver
    reader = _enable_alarm_gatt(client, writer)
    _advertisement(monkeypatch)
    payload = UNKNOWN_V6

    async def write(_char, frame, *, response):
        assert frame.hex() == "e28003009a"
        callback = client.start_notify.await_args.args[1]
        callback(reader, bytearray.fromhex(payload))
        if reason == "conflicting_rx" and client.write_gatt_char.await_count == 2:
            callback(reader, bytearray.fromhex("ed8003061e013f00000000000000002b"))

    client.write_gatt_char.side_effect = write
    await controller.refresh_alarm_status()
    if reason == "changed_preset":
        payload = "ed8003061e013f00000000000000002b"
    elif reason == "additional_slot":
        payload = OTHER_SLOT_V6
    elif reason == "replaced_link":
        coordinator._position_connection_generation += 1
        await controller.async_on_connect(SimpleNamespace())
    with pytest.raises(ServiceValidationError) as error:
        await controller.configure_alarm(CLEAR)
    assert error.value.translation_key == (
        "dandy_home_alarm_other_slots" if reason == "additional_slot" else "dandy_home_alarm_conflict"
    )
    assert _frames(client) == ["e28003009a"] * 2
    if reason == "conflicting_rx":
        # The previous review cannot be reused, even if its fingerprint reappears.
        with pytest.raises(ServiceValidationError) as retry:
            await controller.configure_alarm(CLEAR)
        assert retry.value.translation_key == "dandy_home_alarm_conflict"
        assert _frames(client) == ["e28003009a"] * 3


async def test_failed_ownership_revocation_is_shared_and_retries_persistence(receiver, monkeypatch):
    coordinator, controller, client, writer = receiver
    reader = _enable_alarm_gatt(client, writer)
    _advertisement(monkeypatch)
    prefs = {
        "alarm_dialect": "version_6",
        "owned_alarm": asdict(profile.Version6AlarmStatus("06:45", 0x83, 14, False)),
        "verified": True,
    }
    await coordinator.async_write_app_state(controller, prefs)
    controller.restore_persisted_app_state(prefs)
    reply = EMPTY_V6

    async def write(_char, frame, *, response):
        assert response and frame.hex() == "e28003009a"
        client.start_notify.await_args.args[1](reader, bytearray.fromhex(reply))

    client.write_gatt_char.side_effect = write
    app_store = coordinator._app_state_store
    storage = app_store._store
    confirmed_save = storage.async_save_confirmed
    save = AsyncMock(side_effect=OSError("disk full"))
    monkeypatch.setattr(storage, "async_save_confirmed", save)
    with pytest.raises(HomeAssistantError) as error:
        await controller.refresh_alarm_status()
    assert error.value.translation_key == "dandy_home_alarm_storage"
    slot = app_state_slot(BED_TYPE_DANDY_HOME, None)
    cached = await app_store.async_slot(slot)
    assert cached["missing"] is True and cached["verified"] is False
    reply = ALARM_REPLY
    with pytest.raises(ServiceValidationError) as error:
        await controller.configure_alarm(AlarmRequest(enabled=False, reference_time=NOW))
    assert error.value.translation_key == "dandy_home_alarm_conflict"

    save.side_effect = confirmed_save
    await app_store.async_save()
    assert save.await_count == 2
    assert save.await_args.args[0][slot]["missing"] is True


@pytest.mark.parametrize("interrupt", ["timeout", "movement", "link_replaced"])
async def test_outstanding_alarm_ack_is_not_reused(receiver, monkeypatch, interrupt):
    coordinator, controller, client, writer = receiver
    reader = _enable_alarm_gatt(client, writer)
    _advertisement(monkeypatch)
    monkeypatch.setattr(profile, "ALARM_QUERY_TIMEOUT_S", 0.04)
    monkeypatch.setattr(profile, "ALARM_RADIO_POLLS", 2)
    submitted = asyncio.Event()
    ack = asyncio.Event()
    expired_receiver = None

    async def write(_char, frame, *, response):
        assert response and frame.hex() == "e28003009a"
        callback = client.start_notify.await_args.args[1]
        callback(reader, bytearray.fromhex(ALARM_REPLY))
        submitted.set()
        if client.write_gatt_char.await_count == 1:
            await ack.wait()

    client.write_gatt_char.side_effect = write
    refresh = asyncio.create_task(controller.refresh_alarm_status())
    await submitted.wait()
    if interrupt == "movement":
        assert controller.command_start_allowed(("motor:back",))
        await refresh
        coordinator._cancel_command = asyncio.Event()
    elif interrupt == "link_replaced":
        expired_receiver = client.start_notify.await_args.args[1]
        coordinator._position_connection_generation += 1
        controller.on_disconnect()
        with pytest.raises(BedNotConnectedError):
            await refresh
        assert not coordinator.cancel_command.is_set()
        await controller.async_on_connect(SimpleNamespace())
    else:
        with pytest.raises(TimeoutError):
            await refresh
    assert controller.protocol_diagnostics == {}
    assert _frames(client) == ["e28003009a"]

    if interrupt != "link_replaced":
        with pytest.raises(HomeAssistantError) as error:
            await controller.refresh_alarm_status()
        assert error.value.translation_key == "dandy_home_alarm_radio_busy"
        assert _frames(client) == ["e28003009a"]
    if expired_receiver is not None:
        expired_receiver(reader, bytearray.fromhex(UNKNOWN_V6))
        assert controller.protocol_diagnostics == {}
    ack.set()
    await controller.refresh_alarm_status()
    assert controller.protocol_diagnostics["alarm_status"]["time"] == "06:45"
    assert _frames(client) == ["e28003009a"] * 2


@pytest.mark.parametrize("failure", [
    "pre_save", "final_save", "near_before_read", "near_after_save", "near_before_repeat", "link_replaced",
])
async def test_alarm_staging_and_acknowledged_duplicate_fences(receiver, monkeypatch, failure):
    coordinator, controller, client, writer = receiver
    reader = _enable_alarm_gatt(client, writer)
    _advertisement(monkeypatch)
    now = NOW if failure != "near_before_read" else NOW.replace(hour=6, minute=36, second=56)
    monkeypatch.setattr("custom_components.adjustable_bed.beds.dandy_home.dt_util.now", lambda: now)
    monkeypatch.setattr(coordinator, "async_write_app_state", AsyncMock())

    async def save(_controller, state):
        nonlocal now
        if (failure == "pre_save" and not state["verified"]) or (failure == "final_save" and state["verified"]):
            raise OSError("Temporary disk write failure")
        if failure == "near_after_save":
            now = NOW.replace(hour=6, minute=36, second=56)

    coordinator.async_write_app_state.side_effect = save
    table = EMPTY_V6
    sent_tables = 0

    async def write(_char, frame, *, response):
        nonlocal table, sent_tables, now
        if frame.hex() == "e28003009a":
            client.start_notify.await_args.args[1](reader, bytearray.fromhex(table))
        elif frame.startswith(b"\xed\x80"):
            table = frame.hex()
            sent_tables += 1
            if failure == "near_before_repeat":
                now = NOW.replace(hour=6, minute=36, second=56)
            if failure == "link_replaced":
                coordinator._position_connection_generation += 1

    client.write_gatt_char.side_effect = write
    alarm = ARM if not failure.startswith("near_") else AlarmRequest(
        enabled=True, hour=6, minute=37, wake_action="flat", reference_time=NOW,
    )
    with virtual_clock(), pytest.raises(HomeAssistantError) as error:
        await controller.configure_alarm(alarm)
    match failure:
        case "pre_save":
            assert error.value.translation_key == "dandy_home_alarm_storage"
            assert sent_tables == 0 and len(_frames(client)) == 2
        case "final_save":
            assert error.value.translation_key == "dandy_home_alarm_storage"
            assert sent_tables == 2
            assert controller.protocol_diagnostics["alarm_status"]["time"] == "06:37"
            assert controller.persisted_app_state["pending_alarm"] is not None
            assert controller.persisted_app_state["verified"] is False
        case "near_before_read":
            assert error.value.translation_key == "dandy_home_alarm_too_near"
            assert _frames(client) == []
        case "near_after_save":
            assert error.value.translation_key == "dandy_home_alarm_too_near"
            assert sent_tables == 0 and len(_frames(client)) == 2
            assert controller.persisted_app_state["pending_alarm"] is not None
            assert controller.persisted_app_state["verified"] is False
        case "near_before_repeat" | "link_replaced":
            assert isinstance(error.value, BedNotConnectedError) or (
                error.value.translation_key == "dandy_home_alarm_too_near"
            )
            assert sent_tables == 1 and len(_frames(client)) == 3
            assert controller.protocol_diagnostics == {}
            assert controller.persisted_app_state["verified"] is False


@pytest.mark.parametrize("outcome", ["current", "previous", "empty", "profile_conflict", "clock_failure"])
async def test_reconnect_only_reconciles_verified_receiver_readback(receiver, monkeypatch, outcome):
    coordinator, controller, client, writer = receiver
    reader = _enable_alarm_gatt(client, writer)
    advert = bytes.fromhex("08ff5900444f540002") if outcome == "profile_conflict" else OK6
    _advertisement(monkeypatch, raw=advert)
    previous = profile.Version6AlarmStatus("06:45", 0x83, 14, False)
    pending = profile.Version6AlarmStatus("06:37", 0xD4, 17, False)
    controller.restore_persisted_app_state({
        "alarm_dialect": "version_6",
        "owned_alarm": asdict(previous),
        "pending_alarm": asdict(pending),
        "verified": True,
    })
    monkeypatch.setattr(coordinator, "async_write_app_state", AsyncMock())
    reply = {
        "current": "ed80030625d41100000000000000007f",
        "previous": ALARM_REPLY,
        "empty": EMPTY_V6,
        "clock_failure": ALARM_REPLY,
    }.get(outcome)

    async def write(_char, frame, *, response):
        assert response
        if frame.hex() == "e28003009a":
            assert reply is not None
            client.start_notify.await_args.args[1](reader, bytearray.fromhex(reply))
        else:
            assert frame.hex() == VECTORS["version_6"].clock
            if outcome == "clock_failure":
                raise TimeoutError

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        await controller.async_after_connect(Mock())
        await controller.async_after_connect(Mock())
    state = controller.persisted_app_state
    writes = _frames(client)
    assert coordinator.async_write_app_state.await_args_list[0].args[1]["verified"] is False
    if outcome == "profile_conflict":
        assert writes == []
    elif outcome == "clock_failure":
        assert writes == ["e28003009a", VECTORS["version_6"].clock]
        with virtual_clock(), pytest.raises(HomeAssistantError) as error:
            await controller.refresh_alarm_status()
        assert error.value.translation_key == "dandy_home_alarm_radio_busy"
        assert _frames(client) == writes
    else:
        assert writes == ["e28003009a", VECTORS["version_6"].clock, "e28003009a"]
    assert state["verified"] is (outcome == "previous")
    assert state["owned_alarm"] == asdict(previous)
    assert state["pending_alarm"] == (None if outcome == "empty" else asdict(pending))
    assert state["missing"] is (outcome in {"current", "empty"})
    if outcome == "current":
        with pytest.raises(ServiceValidationError) as error:
            await controller.configure_alarm(CLEAR)
        assert error.value.translation_key == "dandy_home_alarm_conflict"


@pytest.mark.parametrize(("dialect", "packet", "expected"), [
    (profile.BOX, "2a0000038100012a0501062500", ("06:37", 0x2A, 5, False)),
    (profile.BOX, "2a0000038100012a0500062500", (None, 0, None, False)),
    (profile.BOX, "2a0000038100012a0502062500", None),
    (profile.LEGACY, "a50c00002a0506250001", ("06:37", 0x2A, 5, False)),
    (profile.LEGACY, "a50c0e002a050625000101000000000000", ("06:37", 0x2A, 5, True)),
    (profile.LEGACY, "a50c0d002a050625000100000000000000", None),
    (profile.LEGACY, "a50c00002a0506250000", (None, 0, None, False)),
    (profile.V6, "ed800306252a11000000000000000029", ("06:37", 0x2A, 17, False)),
    (profile.V6, "ed800306252a11000000000000000028", None),
    (profile.V6, "ed800306252a11010000000000000028", ("06:37", 0x2A, 17, True)),
    (profile.V6, "ed800306252aff00000000000000003b", ("06:37", 0x2A, 255, False)),
    (profile.V6, UNKNOWN_V6, ("06:30", 1, 62, False)),
    (profile.V6, OTHER_SLOT_V6, (None, 0, None, True)),
    (profile.V6, EMPTY_V6, (None, 0, None, False)),
])
def test_frozen_alarm_notifications(dialect, packet, expected):
    status = profile.parse_alarm(dialect, bytes.fromhex(packet))
    assert status == (profile.Version6AlarmStatus(*expected) if expected is not None else None)


@pytest.mark.parametrize("interruption", ["first_clear", "verification", "later_stop", "later_reject"])
async def test_alarm_batch_verifies_a_started_receiver_and_skips_inadmissible_receivers(
    hass, enable_custom_integrations, mock_coordinator_connected, mock_establish_connection,
    mock_async_ble_device_from_address, monkeypatch, interruption,
):
    _advertisement(monkeypatch)
    addresses = (ADDRESS, "AA:BB:CC:DD:EF:00")
    vectors = VECTORS["version_6"]
    clients = {}
    beds = {}
    callbacks = {}
    clearing = False

    def bed_data(address):
        return {
            CONF_ADDRESS: address, CONF_NAME: f"Dandy {address[-2:]}", CONF_BED_TYPE: BED_TYPE_DANDY_HOME,
            CONF_DANDY_HOME_CONFIRMED_ADDRESS: address, CONF_CONNECTION_MODE: "always",
        }

    with pytest.raises(ValueError, match="DANDY HOME supports standalone entries only"):
        build_pair_entry_data(*map(bed_data, addresses), name="Dandy pair")

    def fake_receiver(address):
        client = MagicMock(spec=BleakClient)
        link, writer = _client()
        client.address = address
        client.services = link.services
        reader = _enable_alarm_gatt(client, writer)
        bed = DandyHome("version_6")
        clients[address] = client
        beds[address] = bed

        async def subscribe(char, callback):
            assert char is reader
            bed.respond("subscribe", char.uuid, b"", 0, Mock())

        def notify(uuid, reply):
            assert uuid == reader.uuid
            client.start_notify.await_args.args[1](reader, bytearray(reply))

        async def write(char, frame, *, response):
            assert char is writer
            packet = frame.hex()
            lost = clearing and address == ADDRESS and (
                (interruption == "first_clear" and packet == vectors.clear[0])
                or (interruption == "verification" and packet == vectors.query and bed.alarm[2] == 0)
            )
            if clearing and address == ADDRESS and interruption == "later_stop" and (
                packet == vectors.clear[0] and bed.alarm[2] != 0
            ):
                await hass.services.async_call(DOMAIN, "stop_all", {"device_id": devices[1]}, blocking=True)
            if lost:
                if interruption == "first_clear":
                    bed.respond("write", char.uuid, frame, 0, notify)
                client.is_connected = False
                callbacks[address](client)
                # The backend received the clear request, but the ACK never arrives.
                await asyncio.Future()
            else:
                bed.respond("write", char.uuid, frame, 0, notify)

        async def disconnect():
            if client.is_connected:
                client.is_connected = False
                callbacks[address](client)

        client.start_notify.side_effect = subscribe
        client.write_gatt_char.side_effect = write
        client.disconnect.side_effect = disconnect

    for address in addresses:
        fake_receiver(address)

    mock_async_ble_device_from_address.side_effect = (
        lambda _hass, address, **_: SimpleNamespace(address=address, name="Dandy", details={"source": "local"})
    )

    async def connect(_cls, device, _name, *, disconnected_callback, **_kwargs):
        address = device.address.upper()
        callbacks[address] = disconnected_callback
        client = clients[address]
        client.is_connected = True
        return client

    mock_establish_connection.side_effect = connect

    devices = []
    for address in addresses:
        data = bed_data(address)
        entry = MockConfigEntry(
            domain=DOMAIN, title=data[CONF_NAME], unique_id=address, data=data, version=5, minor_version=14,
        )
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, address), entry.entry_id)
        assert device is not None
        devices.append(device.id)

    async def alarm(**fields):
        await hass.services.async_call(
            DOMAIN, "set_alarm", {"device_id": devices, **fields}, blocking=True,
        )

    with virtual_clock():
        await alarm(enabled=True, time="06:37", weekdays=["sunday"], wake_action="flat")
        assert all(bed.alarm[2:] == (0x81, 28) for bed in beds.values())
        for client in clients.values():
            client.write_gatt_char.reset_mock()

        clearing = True
        if interruption == "later_reject":
            # Another controller changed the second schedule before the batch was admitted.
            beds[addresses[1]].alarm = (6, 30, 0x81, 62)
            with pytest.raises(ServiceValidationError) as error:
                await alarm(enabled=False)
            assert error.value.translation_key == "dandy_home_alarm_conflict"
            assert all(_frames(client) == [vectors.query] for client in clients.values())
            assert beds[ADDRESS].alarm[2:] == (0x81, 28)
            return
        if interruption == "later_stop":
            await alarm(enabled=False)
            assert _frames(clients[ADDRESS]) == [vectors.query] * 2 + [vectors.clear[0]] * 2 + [vectors.query]
            assert _frames(clients[addresses[1]]) == [vectors.query] + ["05020000000000"] * 3
            assert beds[ADDRESS].alarm == (0, 0, 0, 0)
            assert beds[addresses[1]].alarm[2:] == (0x81, 28)
            return

        with pytest.raises(BedNotConnectedError) as error:
            await alarm(enabled=False)
        assert error.value.translation_key == "bed_not_connected"
        expected = [vectors.query] * 2 + [vectors.clear[0]]
        if interruption == "verification":
            expected += [vectors.clear[0], vectors.query]
        assert _frames(clients[ADDRESS]) == expected
        assert _frames(clients[addresses[1]]) == [vectors.query]
        assert beds[addresses[1]].alarm[2:] == (0x81, 28)


@pytest.mark.parametrize("path", [
    "lost_clear_ack", "stop_in_cleanup", "stop_before_query_ack", "occupied_extra_slot",
    "failed_revocation", "stop_before_table",
])
async def test_alarm_revocation_survives_controller_reload(
    hass, enable_custom_integrations, mock_coordinator_connected, mock_establish_connection,
    mock_bleak_client, monkeypatch, path,
):
    _advertisement(monkeypatch)
    client = mock_bleak_client
    client.address = ADDRESS
    link, writer = _client()
    client.services = link.services
    reader = _enable_alarm_gatt(client, writer)
    vectors = VECTORS["version_6"]
    bed = DandyHome("version_6")
    lose_ack = hold_cleanup = hold_query_ack = extra_slot = False
    cleanup_started = asyncio.Event()
    finish_cleanup = asyncio.Event()

    async def subscribe(char, _callback):
        assert char is reader
        bed.respond("subscribe", char.uuid, b"", 0, Mock())

    async def unsubscribe(char):
        assert char is reader
        if hold_cleanup:
            cleanup_started.set()
            await finish_cleanup.wait()

    def notify(uuid, reply):
        assert uuid == reader.uuid
        client.start_notify.await_args.args[1](reader, bytearray(reply))

    async def write(char, data, *, response):
        assert char is writer and (response or data.startswith(b"\x05\x02"))
        if extra_slot and data.hex() == vectors.query:
            notify(reader.uuid, bytes.fromhex(OTHER_SLOT_V6))
        else:
            bed.respond("write", char.uuid, data, 0, notify)
        if hold_query_ack and data.hex() == vectors.query:
            cleanup_started.set()
            await finish_cleanup.wait()
        if lose_ack and data.hex() == vectors.clear[0]:
            client.is_connected = False
            mock_establish_connection.await_args.kwargs["disconnected_callback"](client)
            await asyncio.Future()

    client.start_notify.side_effect = subscribe
    client.stop_notify.side_effect = unsubscribe
    client.write_gatt_char.side_effect = write
    entry = MockConfigEntry(
        domain=DOMAIN, title="Dandy bed", unique_id=ADDRESS, version=5, minor_version=14,
        data={
            CONF_ADDRESS: ADDRESS, CONF_NAME: "Dandy bed", CONF_BED_TYPE: BED_TYPE_DANDY_HOME,
            CONF_DANDY_HOME_CONFIRMED_ADDRESS: ADDRESS, CONF_CONNECTION_MODE: "always",
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    registry = er.async_get(hass)
    refresh = registry.async_get_entity_id("button", DOMAIN, f"{ADDRESS}_dandy_home_alarm_status_refresh")
    assert refresh is not None
    registry.async_update_entity(refresh, disabled_by=None)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    runtime = loaded_runtime(hass, entry.entry_id)
    assert runtime is not None and await runtime.async_connect()
    armed_controller = runtime.controller
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, ADDRESS), entry.entry_id)
    assert device is not None

    async def set_alarm(**data):
        await hass.services.async_call(DOMAIN, "set_alarm", {"device_id": device.id, **data}, blocking=True)

    async def refresh_alarm():
        await hass.services.async_call("button", "press", {"entity_id": refresh}, blocking=True)

    with virtual_clock():
        await set_alarm(enabled=True, time="06:37", weekdays=["sunday"], wake_action="flat")
        saved = bed.alarm
        assert armed_controller.persisted_app_state["verified"] is True
        client.write_gatt_char.reset_mock()

        if path == "lost_clear_ack":
            lose_ack = True
            with pytest.raises(BedNotConnectedError):
                await set_alarm(enabled=False)
            assert _frames(client) == [vectors.query, vectors.clear[0]]
            assert bed.alarm == (0, 0, 0, 0)
        elif path in {"stop_in_cleanup", "stop_before_query_ack"}:
            bed.alarm = (0, 0, 0, 0)
            hold_cleanup = path == "stop_in_cleanup"
            hold_query_ack = path == "stop_before_query_ack"
            read = asyncio.create_task(refresh_alarm())
            await cleanup_started.wait()
            stop = runtime.admit_stop_command()
            if hold_query_ack:
                try:
                    await asyncio.gather(read, stop)
                    ack = armed_controller._alarm_ack
                    assert ack is not None and not ack.done()
                finally:
                    finish_cleanup.set()
                await ack
            else:
                finish_cleanup.set()
                await asyncio.gather(read, stop)
            assert _frames(client) == [vectors.query, *(["05020000000000"] * 3)]
        elif path == "stop_before_table":
            hold_cleanup = True
            clear = asyncio.create_task(set_alarm(enabled=False))
            await cleanup_started.wait()
            stop = runtime.admit_stop_command()
            finish_cleanup.set()
            await asyncio.gather(clear, stop)
            assert _frames(client) == [vectors.query, *(["05020000000000"] * 3)]
            assert bed.alarm == saved
            assert armed_controller.persisted_app_state["verified"] is True
            return
        elif path == "occupied_extra_slot":
            bed.alarm = (0, 0, 0, 0)
            extra_slot = True
            await refresh_alarm()
            with pytest.raises(ServiceValidationError) as error:
                await set_alarm(enabled=False, confirm_custom_position=True)
            assert error.value.translation_key == "dandy_home_alarm_other_slots"
            assert _frames(client) == [vectors.query] * 2
        else:
            with monkeypatch.context() as layer:
                store = runtime._app_state_store._store
                layer.setattr(store, "async_save_confirmed", AsyncMock(side_effect=OSError("disk full")))
                with pytest.raises(HomeAssistantError) as error:
                    await set_alarm(enabled=False)
                assert error.value.translation_key == "dandy_home_alarm_storage"
                await refresh_alarm()
                with pytest.raises(HomeAssistantError) as error:
                    await set_alarm(enabled=False, confirm_custom_position=True)
                assert error.value.translation_key == "dandy_home_alarm_storage"
                assert _frames(client) == [vectors.query] * 3
                assert bed.alarm == saved

        bed.alarm = saved
        lose_ack = hold_cleanup = hold_query_ack = extra_slot = False

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    reloaded = loaded_runtime(hass, entry.entry_id)
    assert reloaded is not None and await reloaded.async_connect()
    assert reloaded.controller is not armed_controller
    with virtual_clock():
        client.write_gatt_char.reset_mock()
        for confirm in (False, True):
            with pytest.raises(ServiceValidationError) as error:
                await set_alarm(enabled=False, confirm_custom_position=confirm)
            assert error.value.translation_key == "dandy_home_alarm_conflict"
        assert _frames(client) == [vectors.query] * 2
        assert bed.alarm == saved
        assert reloaded.controller.persisted_app_state["missing"] is True
        assert reloaded.controller.persisted_app_state["verified"] is False
        await refresh_alarm()
        await set_alarm(enabled=False, confirm_custom_position=True)
        assert bed.alarm == (0, 0, 0, 0)
