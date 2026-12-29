"""W.Silver setup, exposed controls and clock negotiation for the 1.1.23 routes."""

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.device import BLEDevice
from bleak.backends.service import BleakGATTService, BleakGATTServiceCollection
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.richmat_mh import protocol
from custom_components.adjustable_bed.beds.richmat_mh.controller import (
    ANGLE_KEYS,
    INTENSITY_KEYS,
    MOTOR_MODE_KEY,
)
from custom_components.adjustable_bed.beds.ruf_richmat.controller import AppClassifier
from custom_components.adjustable_bed.codec.motomotion import TIMER_PREFIX
from custom_components.adjustable_bed.command_scheduler import current_command_context
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.profile_id import resolve_profile_id
from custom_components.adjustable_bed.runtime_data import entry_runtime
from tests.hold_lease_wire import virtual_clock
from tests.test_richmat_family_flow import ADDRESS, answer, setup_flow
from tests.wsilver_vectors import CALL_CLOCK, CONTROLS, END

BED_TYPE = "wsilver_products"
WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
NOTIFY = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"


def test_corrected_wire_literals():
    for model in CONTROLS.values():
        for frame in model.values():
            assert protocol.control_frame(int(frame[6:8], 16)).hex() == frame
    assert tuple(frame.hex() for frame in protocol.clock_frames(22, 45, 12)) == CALL_CLOCK


@pytest.mark.parametrize("version", [1, 2])
def test_alarm_result_checksum_releases_receiver_state(version):
    classifier = AppClassifier("wsilver2")
    assert classifier.feed(bytes((0x6E, 0x90, 0, version, 0xFF))) == [
        protocol.Event("version", f"000{version}")
    ]
    for raw, valid in (
        ("6e07010177", True),
        ("6e07010278", True),
        ("6e07020178", True),
        ("6e07020279", True),
        ("6e07030179", True),
        ("6e0703027a", True),
        ("6e07", False),
        ("6e07010176", False),
    ):
        classifier.rx_type = "ALARM"
        assert classifier.feed(bytes.fromhex(raw)) == (
            [protocol.Event("alarm", raw)] if valid else []
        )
        assert not classifier.buffer
        assert classifier.rx_type == "NONE"


async def _entry_from_app(hass, model, *, address=ADDRESS):
    flow = setup_flow(hass, "QRRM0001", **{CONF_ADDRESS: address})
    form, _ = await answer(flow, "wsilver2")
    assert form["step_id"] == "profile_questions"
    selection = {const.CONF_PROTOCOL_VARIANT: f"model_{model}"}
    assert form["data_schema"](selection) == selection
    with patch.object(AdjustableBedConfigFlow, "_verification_possible", return_value=False):
        result = await flow.async_step_profile_questions(selection)
        if result.get("step_id") == "finish_settings":
            result = await flow.async_step_finish_settings(
                {const.CONF_NAME: "W.Silver bed", const.CONF_CONNECTION_MODE: "always"}
            )
    data = result["data"]
    assert data[const.CONF_BED_TYPE] == BED_TYPE
    assert data[const.CONF_PROTOCOL_VARIANT] == f"model_{model}"
    assert resolve_profile_id(data).endswith(f":model_{model}")
    data[const.CONF_CONNECTION_MODE] = "always"
    entry = MockConfigEntry(
        domain=const.DOMAIN, title="W.Silver bed", data=data, version=flow.VERSION
    )
    entry.add_to_hass(hass)
    return entry


def _receiver(client, extras, *, reply_delay=0, write_with_response=False):
    service = BleakGATTService(None, 1, SERVICE)
    properties = ["write"] if write_with_response else ["write-without-response"]
    tx = BleakGATTCharacteristic(None, 2, WRITE, properties, lambda: 20, service)
    rx = BleakGATTCharacteristic(None, 3, NOTIFY, ["notify"], lambda: 20, service)
    collection = BleakGATTServiceCollection()
    collection.add_service(service)
    collection.add_characteristic(tx)
    collection.add_characteristic(rx)
    client.services = collection
    callback = None

    async def start_notify(_, receive):
        nonlocal callback
        callback = receive

    async def write(_, frame, **_kwargs):
        if reply := extras.get(bytes(frame).hex()):
            assert callback is not None
            for packet in (reply,) if isinstance(reply, str) else reply:
                if reply_delay:
                    await asyncio.sleep(reply_delay)
                callback(rx, bytearray.fromhex(packet))

    client.start_notify = AsyncMock(side_effect=start_notify)
    client.write_gatt_char = AsyncMock(side_effect=write)

    def notify(hex_packet):
        assert callback is not None
        callback(rx, bytearray.fromhex(hex_packet))

    return notify


def _frames(client):
    return [bytes(call.args[1]).hex() for call in client.write_gatt_char.await_args_list]


@pytest.fixture
def wsilver_radio(mock_establish_connection, mock_async_ble_device_from_address):
    clients = {}
    mock_async_ble_device_from_address.side_effect = lambda _hass, address, **_: BLEDevice(
        address, "Test Bed", {"source": "local"}
    )

    async def connect(_client_class, device, *_args, **_kwargs):
        client = clients[device.address]
        client.is_connected = True
        return client

    mock_establish_connection.side_effect = connect

    def radio(address, replies, *, write_with_response=False):
        client = clients[address] = MagicMock(spec=BleakClient)
        client.address = address
        client.mtu_size = 23
        client.is_connected = False

        async def disconnect():
            client.is_connected = False

        client.disconnect = AsyncMock(side_effect=disconnect)
        notify = _receiver(
            client, replies, reply_delay=0.01, write_with_response=write_with_response
        )
        return client, notify

    return radio


@pytest.mark.parametrize(
    ("model", "clock_frames"),
    [
        *(
            (model, CALL_CLOCK)
            for model in ("2i", "3i", "4i", "7irm", "amrn", "cerm", "elrm", "kwrm", "lprm")
        ),
        ("czrn", ("6e200c08020169584a780028", "6e200d080301380102162d0c31")),
    ],
)
async def test_clock_reaches_registered_service_on_selected_page(
    hass,
    mock_bleak_client,
    mock_coordinator_connected,
    enable_custom_integrations,
    model,
    clock_frames,
):
    entry = await _entry_from_app(hass, model)
    replies = {"6e9a000008": "6e900002ff", "6e08010178": "6e09010078"}
    _receiver(mock_bleak_client, {} if model == "czrn" else replies)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert await runtime.async_ensure_connected()
    await hass.async_block_till_done()

    controller = runtime.controller
    assert controller.supports_clock_sync
    if model not in {"amrn", "czrn"}:
        assert controller.alarm_capability is None
    entity = next(
        item
        for item in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if item.domain == "cover"
    )
    assert entity.device_id is not None
    mock_bleak_client.write_gatt_char.reset_mock()
    with (
        patch.object(dt_util, "now", return_value=datetime(2026, 1, 2, 22, 45, 12, tzinfo=UTC)),
        virtual_clock(),
    ):
        await hass.services.async_call(
            const.DOMAIN,
            "sync_clock",
            {"device_id": entity.device_id},
            blocking=True,
        )
    assert _frames(mock_bleak_client) == list(clock_frames)


@pytest.mark.parametrize("model", ["d1rn", "e2rn", "enrn"])
async def test_usb_report_updates_registered_switch_without_echo(
    hass,
    mock_bleak_client,
    mock_coordinator_connected,
    enable_custom_integrations,
    model,
):
    entry = await _entry_from_app(hass, model)
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "switch",
        const.DOMAIN,
        f"{entry.data[CONF_ADDRESS]}_controller_switch_wsilver_usb_music",
        config_entry=entry,
        disabled_by=None,
    )
    notify = _receiver(mock_bleak_client, {"6e15010185": "6e90b0600e"})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert await runtime.async_ensure_connected()
    await hass.async_block_till_done()

    assert "6e15010185" in _frames(mock_bleak_client)
    entity = next(
        item
        for item in er.async_entries_for_config_entry(registry, entry.entry_id)
        if item.unique_id.endswith("controller_switch_wsilver_usb_music")
    )
    mock_bleak_client.write_gatt_char.reset_mock()
    with virtual_clock():
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": entity.entity_id}, blocking=True
        )
    assert _frames(mock_bleak_client) == [CONTROLS[model]["usb"], END]
    notify("6e90b1600f")
    await hass.async_block_till_done()
    assert _frames(mock_bleak_client) == [CONTROLS[model]["usb"], END]
    assert hass.states.get(entity.entity_id).state == "on"


async def test_ufrm_legacy_alarm_combination_and_cancel_use_registered_service(
    hass,
    mock_bleak_client,
    mock_coordinator_connected,
    enable_custom_integrations,
):
    entry = await _entry_from_app(hass, "ufrm")
    _receiver(
        mock_bleak_client,
        {
            "6e08010178": "6e09010078",
            "6e06017aef": "6e07010177",
            "6e06000074": "6e07010278",
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert await runtime.async_ensure_connected()
    sensor_key = "richmat_mh_alarm"
    entity = next(
        item
        for item in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if item.domain == "cover"
    )
    assert entity.device_id is not None
    mock_bleak_client.write_gatt_char.reset_mock()
    with (
        patch.object(dt_util, "now", return_value=datetime(2026, 1, 2, 22, 45, 12, tzinfo=UTC)),
        virtual_clock(),
    ):
        await hass.services.async_call(
            const.DOMAIN,
            "set_alarm",
            {
                "device_id": entity.device_id,
                "enabled": True,
                "time": "03:05",
                "wake_action": "tv",
                "massage": True,
                "massage_zone": "head",
            },
            blocking=True,
        )
    assert _frames(mock_bleak_client) == ["6e05040077", "6e06017aef"]
    assert runtime.controller_state[sensor_key] == "set"
    mock_bleak_client.write_gatt_char.reset_mock()
    with virtual_clock():
        await hass.services.async_call(
            const.DOMAIN,
            "set_alarm",
            {"device_id": entity.device_id, "enabled": False},
            blocking=True,
        )
    assert _frames(mock_bleak_client) == ["6e05000073", "6e06000074"]
    assert runtime.controller_state[sensor_key] == "cancelled"


def test_multi_alarm_reply_does_not_unlock_version_two_call_clock():
    from tests.test_ruf_richmat import make

    controller = make("wsilver2", "2i", "0002")
    controller._apply(protocol.Event("init", protocol.RX_ALARM_MULTI))
    assert not controller.supports_clock_sync
    assert controller.alarm_capability is None
    controller._apply(protocol.Event("init", protocol.RX_ALARM))
    assert controller.supports_clock_sync
    assert controller.alarm_capability is None


def _device_id(hass, entry):
    device = dr.async_get(hass).async_get_device_by_identifier(
        (const.DOMAIN, entry.data[CONF_ADDRESS]),
        entry.entry_id,
    )
    assert device is not None
    return device.id


async def _clock_service(hass, *devices):
    with patch.object(dt_util, "now", return_value=datetime(2026, 1, 2, 22, 45, 12, tzinfo=UTC)):
        await hass.services.async_call(
            const.DOMAIN, "sync_clock", {"device_id": list(devices)}, blocking=True
        )


@pytest.mark.parametrize("queued_first_frame", [True, False])
async def test_calendar_clock_frames_cannot_move_to_a_replacement_client(
    hass, enable_custom_integrations, wsilver_radio, queued_first_frame
):
    old_client, _ = wsilver_radio(ADDRESS, {})
    entry = await _entry_from_app(hass, "czrn")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert await runtime.async_ensure_connected()
    controller = runtime.controller
    device = _device_id(hass, entry)
    old_client.write_gatt_char.reset_mock()

    entered = asyncio.Event()
    proceed = asyncio.Event()
    method = "_write_gatt_with_retry" if queued_first_frame else "write_command"
    write = getattr(controller, method)

    async def intercept(*args, **kwargs):
        if queued_first_frame or args[0][2] == 0x0D:
            entered.set()
            await proceed.wait()
        await write(*args, **kwargs)

    with patch.object(controller, method, new=intercept):
        task = asyncio.create_task(_clock_service(hass, device))
        try:
            await asyncio.wait_for(entered.wait(), 3)
            assert _frames(old_client) == (
                [] if queued_first_frame else ["6e200c08020169584a780028"]
            )
            old_client.is_connected = False
            runtime._on_disconnect(old_client)
            new_client, _ = wsilver_radio(ADDRESS, {}, write_with_response=True)
            assert await runtime.async_ensure_connected()
            assert runtime.client is new_client and runtime.controller is not controller
            new_client.write_gatt_char.reset_mock()
        finally:
            proceed.set()
        with pytest.raises((HomeAssistantError, ConnectionError)):
            await task
    new_client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("model", ["enrn", "4i"])
async def test_stale_subscription_cannot_publish_after_reconnect(
    hass, enable_custom_integrations, wsilver_radio, model
):
    _, old_notify = wsilver_radio(ADDRESS, {"6e9a000008": "6e900002ff"})
    entry = await _entry_from_app(hass, model)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert await runtime.async_ensure_connected()
    await runtime.async_disconnect()
    new_client, _ = wsilver_radio(
        ADDRESS,
        {
            "6e9a000008": "6e900002ff",
            "6e15010185": "6e90b0600e",
            "6e2008010300009a": "6e200a01030201000aa9",
        },
    )
    assert await runtime.async_ensure_connected()
    await hass.async_block_till_done()
    assert runtime.client is new_client
    assert not runtime.controller.supports_clock_sync
    key, expected, stale = (
        ("wsilver_usb_music", False, "6e90b1600f")
        if model == "enrn"
        else (ANGLE_KEYS["back"], 10, "6e200a010302010019b8")
    )
    assert runtime.controller_state[key] == expected
    snapshot = entry.data["capabilities"]["richmat_mh"]
    old_notify(stale)
    old_notify("6e09010078")
    await hass.async_block_till_done()
    assert runtime.controller_state[key] == expected
    assert entry.data["capabilities"]["richmat_mh"] == snapshot


@pytest.mark.parametrize("peer_supports_alarm", [True, False])
@pytest.mark.parametrize("model", ["ufrm", "7irm"])
async def test_countdown_alarm_checks_offline_peer_before_writing(
    hass, enable_custom_integrations, wsilver_radio, model, peer_supports_alarm
):
    second_address = "11:22:33:44:55:77"
    version = {"6e9a000008": "6e900001ff"} if model == "7irm" else {}
    capability = version | {"6e08010178": "6e09010078"}
    first_client, _ = wsilver_radio(ADDRESS, capability)
    wsilver_radio(second_address, version if peer_supports_alarm else capability)
    first = await _entry_from_app(hass, model)
    assert await hass.config_entries.async_setup(first.entry_id)
    await hass.async_block_till_done()
    assert await entry_runtime(hass, first.entry_id).async_ensure_connected()
    second = await _entry_from_app(hass, model, address=second_address)
    assert await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done()
    peer = entry_runtime(hass, second.entry_id)
    assert await peer.async_ensure_connected()
    await peer.async_disconnect()
    assert (peer.capability_controller.alarm_capability is None) == peer_supports_alarm
    peer_client, _ = wsilver_radio(second_address, capability if peer_supports_alarm else version)
    first_client.write_gatt_char.reset_mock()

    async def set_alarm():
        options = (
            {"enabled": False}
            if model == "7irm"
            else {
                "enabled": True,
                "time": "03:05",
                "wake_action": "tv",
                "massage": True,
                "massage_zone": "head",
            }
        )
        with patch.object(
            dt_util, "now", return_value=datetime(2026, 1, 2, 22, 45, 12, tzinfo=UTC)
        ):
            await hass.services.async_call(
                const.DOMAIN,
                "set_alarm",
                {
                    "device_id": [_device_id(hass, first), _device_id(hass, second)],
                    **options,
                },
                blocking=True,
            )

    sent = ["6e05000174", "6e06000074"] if model == "7irm" else ["6e05040077", "6e06017aef"]
    if peer_supports_alarm:
        await set_alarm()
        assert _frames(first_client) == _frames(peer_client)[-2:] == sent
    else:
        with pytest.raises(ServiceValidationError) as err:
            await set_alarm()
        assert not _frames(first_client)
        assert not set(sent).intersection(_frames(peer_client))
        assert err.value.translation_key == "alarm_not_supported"
    assert "6e08010178" in _frames(peer_client)


@pytest.mark.parametrize("peer_disconnects", [True, False])
async def test_ergobed_clock_rechecks_wsilver_after_status_query(
    hass, enable_custom_integrations, wsilver_radio, peer_disconnects
):
    first_client, _ = wsilver_radio(ADDRESS, {})
    service = BleakGATTService(None, 1, "0000ffe0-0000-1000-8000-00805f9b34fb")
    characteristic = BleakGATTCharacteristic(
        None,
        2,
        "0000ffe1-0000-1000-8000-00805f9b34fb",
        ["notify", "write-without-response"],
        lambda: 20,
        service,
    )
    first_client.services = BleakGATTServiceCollection()
    first_client.services.add_service(service)
    first_client.services.add_characteristic(characteristic)
    first = MockConfigEntry(
        domain=const.DOMAIN,
        version=AdjustableBedConfigFlow.VERSION,
        data={
            CONF_ADDRESS: ADDRESS,
            CONF_NAME: "ErgoBed",
            const.CONF_BED_TYPE: const.BED_TYPE_ERGOBED,
            const.CONF_BLE_DEVICE_NAME: "HHC0000001DE0X",
            const.CONF_CONNECTION_MODE: "always",
        },
    )
    first.add_to_hass(hass)
    assert await hass.config_entries.async_setup(first.entry_id)
    ergo = entry_runtime(hass, first.entry_id)
    assert await ergo.async_ensure_connected()
    if (startup := ergo.controller._startup_task) is not None:
        await startup

    peer_address = "11:22:33:44:55:77"
    peer_client, _ = wsilver_radio(
        peer_address, {"6e9a000008": "6e900002ff", "6e08010178": "6e09010078"}
    )
    second = await _entry_from_app(hass, "7irm", address=peer_address)
    assert await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done()
    peer = entry_runtime(hass, second.entry_id)
    assert peer.controller.supports_clock_sync
    first_client.write_gatt_char.reset_mock()
    peer_client.write_gatt_char.reset_mock()

    async def write(_, frame, **_kwargs):
        if frame == TIMER_PREFIX and peer_disconnects:
            assert peer.is_connected
            await peer.async_disconnect()

    first_client.write_gatt_char.side_effect = write
    devices = (_device_id(hass, first), _device_id(hass, second))
    if peer_disconnects:
        with pytest.raises(ServiceValidationError) as err:
            await _clock_service(hass, *devices)
        assert err.value.translation_key == "bed_changed"
        assert _frames(first_client) == [TIMER_PREFIX.hex()]
        assert not _frames(peer_client)
    else:
        await _clock_service(hass, *devices)
        assert _frames(first_client) == [TIMER_PREFIX.hex(), b"$#224512110000002A\r".hex()]
        assert _frames(peer_client) == list(CALL_CLOCK)


async def test_clock_reconnects_a_saved_legacy_receiver_before_checking_support(
    hass,
    mock_bleak_client,
    mock_coordinator_connected,
    enable_custom_integrations,
):
    replies = {}
    _receiver(mock_bleak_client, replies, reply_delay=0.01)
    entry = await _entry_from_app(hass, "7irm")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert not runtime.controller.supports_clock_sync
    await runtime.async_disconnect()
    assert not runtime.is_connected
    assert not runtime.capability_controller.supports_clock_sync

    replies.update({"6e9a000008": "6e900002ff", "6e08010178": "6e09010078"})
    mock_bleak_client.write_gatt_char.reset_mock()
    await _clock_service(hass, _device_id(hass, entry))

    assert _frames(mock_bleak_client)[-2:] == list(CALL_CLOCK)
    assert "6e08010178" in _frames(mock_bleak_client)[:-2]


@pytest.mark.parametrize(
    ("first_bed", "reconnected_state"),
    [
        ("wsilver", "unsupported"),
        ("wsilver", "supported"),
        ("wsilver", "disconnect_during_gatt_wait"),
        ("myside", "disconnect_during_gatt_wait"),
        ("myside", "disconnect_before_gatt_submission"),
        ("bobpowerbase", "disconnect_before_gatt_submission"),
        ("myside", "supported"),
        ("bobpowerbase", "supported"),
    ],
)
async def test_mixed_clock_call_checks_every_reconnected_target_before_writing(
    hass,
    mock_establish_connection,
    mock_async_ble_device_from_address,
    enable_custom_integrations,
    first_bed,
    reconnected_state,
):
    second_address = "11:22:33:44:55:77"
    clients = {address: MagicMock(spec=BleakClient) for address in (ADDRESS, second_address)}
    replies = {"6e9a000008": "6e900002ff", "6e08010178": "6e09010078"}

    def device_from_address(_hass, address, **_kwargs):
        return BLEDevice(address, "Test Bed", {"source": "local"})

    async def connect(_client_class, device, *_args, **_kwargs):
        client = clients[device.address]
        client.is_connected = True
        return client

    mock_async_ble_device_from_address.side_effect = device_from_address
    mock_establish_connection.side_effect = connect
    for address, client in clients.items():
        client.address = address
        client.mtu_size = 23
        client.is_connected = False

        async def disconnect(active=client):
            active.is_connected = False

        client.disconnect = AsyncMock(side_effect=disconnect)
        _receiver(
            client,
            replies if address == second_address else {},
            reply_delay=0.01,
            write_with_response=first_bed != "wsilver" and address == ADDRESS,
        )

    if first_bed == "wsilver":
        first = await _entry_from_app(hass, "czrn")
    else:
        name, variant = {
            "myside": ("My Side", "78"),
            "bobpowerbase": ("Power Bob Base", "ultra_sh"),
        }[first_bed]
        first = MockConfigEntry(
            domain=const.DOMAIN,
            version=AdjustableBedConfigFlow.VERSION,
            data={
                CONF_ADDRESS: ADDRESS,
                CONF_NAME: name,
                const.CONF_BED_TYPE: first_bed,
                const.CONF_PROTOCOL_VARIANT: variant,
                const.CONF_CONNECTION_MODE: "always",
            },
        )
        first.add_to_hass(hass)
    assert await hass.config_entries.async_setup(first.entry_id)
    live = await _entry_from_app(hass, "7irm", address=second_address)
    assert await hass.config_entries.async_setup(live.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, live.entry_id)
    assert runtime.controller.supports_clock_sync
    await runtime.async_disconnect()
    assert not runtime.is_connected
    assert runtime.capability_controller.supports_clock_sync

    if reconnected_state == "unsupported":
        del replies["6e08010178"]
    for client in clients.values():
        client.write_gatt_char.reset_mock()
    first_controller = entry_runtime(hass, first.entry_id).controller
    first_client = clients[first.data[CONF_ADDRESS]]
    live_client = clients[live.data[CONF_ADDRESS]]
    devices = (_device_id(hass, first), _device_id(hass, live))
    if reconnected_state == "supported":
        await _clock_service(hass, *devices)
        expected = ["6e200d080301380102162d0c31"]
        if first_bed == "wsilver":
            expected.insert(0, "6e200c08020169584a780028")
        assert _frames(first_client) == expected
        assert _frames(live_client)[-2:] == list(CALL_CLOCK)
    elif reconnected_state == "unsupported":
        with pytest.raises(ServiceValidationError) as err:
            await _clock_service(hass, *devices)
        assert err.value.translation_key == "clock_sync_not_supported"
    elif reconnected_state == "disconnect_during_gatt_wait":
        writer = "_send" if first_bed == "myside" else "_write_gatt_with_retry"
        write = getattr(first_controller, writer)
        waiting = asyncio.Event()

        async def reaching_writer(*args, **kwargs):
            waiting.set()
            await write(*args, **kwargs)

        with patch.object(first_controller, writer, side_effect=reaching_writer):
            async with first_controller._ble_lock:
                command = asyncio.create_task(_clock_service(hass, *devices))
                await asyncio.wait_for(waiting.wait(), 5)
                assert runtime.is_connected
                await runtime.async_disconnect()
            with pytest.raises(ServiceValidationError) as err:
                await command
        assert err.value.translation_key == "bed_changed"
    else:
        create_task = asyncio.create_task
        reached_submission_task = False

        def intercept_submission_task(coro, **kwargs):
            nonlocal reached_submission_task
            if (
                reached_submission_task
                or current_command_context() is None
                or not first_controller._ble_lock.locked()
            ):
                return create_task(coro, **kwargs)
            reached_submission_task = True

            async def disconnect_before_write():
                try:
                    assert runtime.is_connected
                    await runtime.async_disconnect()
                    return await coro
                finally:
                    coro.close()

            return create_task(disconnect_before_write(), **kwargs)

        with (
            patch.object(asyncio, "create_task", new=intercept_submission_task),
            pytest.raises(ServiceValidationError) as err,
        ):
            await _clock_service(hass, *devices)
        assert reached_submission_task
        assert err.value.translation_key == "bed_changed"
    if reconnected_state != "supported":
        assert _frames(first_client) == []
        assert not set(CALL_CLOCK).intersection(_frames(live_client))
    assert "6e08010178" in _frames(live_client)


async def test_usb_command_rechecks_feedback_while_waiting_for_gatt(
    hass,
    mock_bleak_client,
    mock_coordinator_connected,
    enable_custom_integrations,
):
    entry = await _entry_from_app(hass, "d1rn")
    registry = er.async_get(hass)
    entity = registry.async_get_or_create(
        "switch",
        const.DOMAIN,
        f"{entry.data[CONF_ADDRESS]}_controller_switch_wsilver_usb_music",
        config_entry=entry,
        disabled_by=None,
    )
    notify = _receiver(mock_bleak_client, {"6e15010185": "6e90b0600e"})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    controller = runtime.controller
    write = controller._write_gatt_with_retry
    waiting = asyncio.Event()

    async def reaching_writer(*args, **kwargs):
        waiting.set()
        await write(*args, **kwargs)

    mock_bleak_client.write_gatt_char.reset_mock()
    with patch.object(controller, "_write_gatt_with_retry", side_effect=reaching_writer):
        async with controller._ble_lock:
            command = asyncio.create_task(
                hass.services.async_call(
                    "switch", "turn_on", {"entity_id": entity.entity_id}, blocking=True
                )
            )
            await asyncio.wait_for(waiting.wait(), 2)
            notify("6e90b1600f")
        await command
    assert _frames(mock_bleak_client) == []
    assert hass.states.get(entity.entity_id).state == "on"


async def test_startup_feedback_uses_negotiated_ver2_and_skips_unknown_clock_reply(
    hass,
    mock_bleak_client,
    mock_coordinator_connected,
    enable_custom_integrations,
):
    entry = await _entry_from_app(hass, "4i")
    _receiver(
        mock_bleak_client,
        {
            "6e9a000008": "6e900002ff",
            "6e08010178": ("6e09000077", "6e09010078"),
            "6e2008010300009a": "6e200a01030201001ebd",
            "6e20080b020000a3": "6e20090b02020001a7",
            "6e20080201000099": "6e20090201020204a2",
        },
        reply_delay=0.01,
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert runtime.controller.supports_clock_sync
    assert runtime.controller_state[ANGLE_KEYS["back"]] == 30
    assert runtime.controller_state[MOTOR_MODE_KEY] == "mode2"
    assert runtime.controller_state[INTENSITY_KEYS["foot"]] == 4


@pytest.mark.parametrize(
    "disabled_by",
    [None, er.RegistryEntryDisabler.INTEGRATION, er.RegistryEntryDisabler.USER],
)
async def test_usb_retype_preserves_enablement(
    hass,
    mock_bleak_client,
    mock_coordinator_connected,
    enable_custom_integrations,
    disabled_by,
):
    entry = await _entry_from_app(hass, "d1rn")
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "button",
        const.DOMAIN,
        f"{entry.data[CONF_ADDRESS]}_richmat_mh_c4",
        config_entry=entry,
        disabled_by=disabled_by,
    )
    _receiver(mock_bleak_client, {"6e15010185": "6e90b0600e"})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entity = next(
        item
        for item in er.async_entries_for_config_entry(registry, entry.entry_id)
        if item.unique_id.endswith("controller_switch_wsilver_usb_music")
    )
    assert entity.disabled_by == disabled_by


def test_unknown_clock_reply_does_not_consume_a_following_alarm_in_the_same_notification():
    classifier = AppClassifier("wsilver2")
    assert classifier.feed(bytes.fromhex("6e0900")) == []
    assert classifier.feed(bytes.fromhex("00776e09010078")) == [
        protocol.Event("init", protocol.RX_ALARM)
    ]
    assert not classifier.buffer
