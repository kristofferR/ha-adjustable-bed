"""ErgoGuest A142 vectors, notification admission and scheduler behavior."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bleak.exc import BleakDBusError, BleakError
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.beds.keeson.ergoguest import ErgoGuestController
from custom_components.adjustable_bed.codec import sleep_assistant as codec
from custom_components.adjustable_bed.command_target import command_targets_allowed
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedGattAccessDeniedError, BedNotConnectedError
from custom_components.adjustable_bed.profiles import ergoguest as app
from custom_components.adjustable_bed.runtime_data import entry_runtime
from tests.hold_lease_wire import _tool, virtual_clock

ADDRESS = "AA:BB:CC:DD:01:42"

VECTORS = {
    "head_up": "aa03000a00040101000000f9f355",
    "head_down": "aa03000a00040102000000f8f355",
    "feet_up": "aa03000a00040104000000f6f355",
    "feet_down": "aa03000a00040108000000f2f355",
    "zero_g": "aa03000a00040100100000eaf355",
    "massage_timer": "aa03000a00040100020000f8f355",
    "massage_all": "aa03000a00040100010000f9f355",
    "massage_head_up": "aa03000a00040100080000f2f355",
    "massage_head_down": "aa03000a000401000080007af355",
    "massage_foot_up": "aa03000a00040100040000f6f355",
    "massage_foot_down": "aa03000a00040100000001f9f355",
    "massage_header": "aa03000a00040100080000f2f355",
    "massage_footer": "aa03000a00040100040000f6f355",
    "tv": "aa03000a00040100400000baf355",
    "anti_snore": "aa03000a000401008000007af355",
    "light": "aa03000a00040100000200f8f355",
    "flat": "aa03000a00040100000008f2f355",
    "inquiry": "aa03000a00040100000000faf355",
    "release": "aa03000a00040100000000faf355",
}


@pytest.mark.parametrize(("action", "literal"), VECTORS.items())
def test_frozen_key(action, literal):
    assert app.frame(action) == bytes.fromhex(literal)


@pytest.mark.parametrize(("length", "offset"), [(19, 15), (22, 16)])
@pytest.mark.parametrize(
    ("header", "level", "timer", "expected"),
    [
        (0xDD, 0x3F, 255, (0, False)),
        (0xDD, 0x40, 1, (10, True)),
        (0xDD, 0x7F, 2, (20, True)),
        (0xDD, 0x80, 3, (30, False)),
        (0xDD, 0xFF, 0, (None, False)),
        (0x89, 0x40, 3, (30, None)),
    ],
)
def test_remote_fields(length, offset, header, level, timer, expected):
    packet = bytearray(length)
    packet[0], packet[offset - 1], packet[offset] = header, level, timer
    assert codec.ergoguest_remote_fields(bytes(packet)) == expected
    assert codec.ergoguest_remote_fields(bytes(packet) + b"\x00") == (None, None)


@pytest.mark.parametrize(
    ("packet", "expected"),
    [
        ("dd000000000000000000000000004002000000", (20, True)),
        ("dd0000000000000000000000000000c0ff0000000000", (0, False)),
        ("88000000000000000000000000000040030000000000", (30, None)),
        ("dd000000000000000000000000007ffd000000", (None, True)),
    ],
)
def test_frozen_remote_status(packet, expected):
    assert codec.ergoguest_remote_fields(bytes.fromhex(packet)) == expected


@pytest.mark.parametrize(
    ("name", "literal"),
    [
        ("KSBT012345678", b"7D0E004E38220CAB54C1"),
        ("12345678", b"7D0E004E38220CAB54C1"),
        ("KSBT099999999", b"7D0E0063636363AB54E9"),
        ("KSBT000000000", b"7D0E0000000000AB5475"),
        ("1234567", None),
        ("KSBT01234567A", None),
        ("KSBT0123456\uff17\uff18", None),
        ("AA:BB:CC:DD:01:42", None),
        ("", None),
        (None, None),
    ],
)
def test_identity_from_bluetooth_name(name, literal):
    assert app.identity(name) == literal


def test_setup_keeps_the_raw_bluetooth_name():
    from custom_components.adjustable_bed.config_flow import _name_rule_setup_name

    assert _name_rule_setup_name(const.BED_TYPE_ERGOGUEST, "KSBT012345678") == {
        const.CONF_BLE_DEVICE_NAME: "KSBT012345678"
    }


async def _setup(hass, client, *, notify_failure=False, status=True, **data):
    client.address = ADDRESS
    if notify_failure:
        client.start_notify.side_effect = RuntimeError("CCCD failed at setup")
    write = const.NORDIC_UART_WRITE_CHAR_UUID
    notify = const.NORDIC_UART_READ_CHAR_UUID
    client.services = _tool().FakeServices(
        {
            "services": {const.NORDIC_UART_SERVICE_UUID: [write, notify] if status else [write]},
            "properties": {write: ["write-without-response"], notify: ["notify"]},
        }
    )
    entry = MockConfigEntry(
        domain=const.DOMAIN,
        unique_id=ADDRESS,
        data={
            "address": ADDRESS,
            "name": "ErgoGuest",
            const.CONF_BED_TYPE: const.BED_TYPE_ERGOGUEST,
            const.CONF_DISABLE_ANGLE_SENSING: True,
            const.CONF_CONNECTION_MODE: const.CONNECTION_MODE_IDLE,
            **data,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry_runtime(hass, entry.entry_id)
    assert isinstance(coordinator.controller, ErgoGuestController)
    return coordinator, client


@pytest.fixture
async def bed(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, request
):
    return await _setup(hass, mock_bleak_client, notify_failure=getattr(request, "param", False))


@pytest.mark.parametrize(
    ("advertised", "stored", "identity"),
    [
        ("KSBT012345678", None, b"7D0E004E38220CAB54C1"),
        (None, "KSBT012345678", b"7D0E004E38220CAB54C1"),
        ("Test Bed", "KSBT012345678", None),
        ("AA-BB-CC-DD-01-42", "KSBT012345678", b"7D0E004E38220CAB54C1"),
        ("KSBT01234567X", None, None),
    ],
    ids=["advertised", "stored", "advertised-first", "address-like", "not-a-bed-id"],
)
async def test_identity_follows_subscription_on_every_connection(
    hass,
    monkeypatch,
    mock_coordinator_connected,
    mock_bleak_client,
    mock_async_ble_device_from_address,
    enable_custom_integrations,
    advertised,
    stored,
    identity,
):
    mock_async_ble_device_from_address.return_value.name = advertised
    data = {} if stored is None else {const.CONF_BLE_DEVICE_NAME: stored}
    events = []

    def record(*event):
        events.append((round(asyncio.get_running_loop().time(), 3), *event))

    client = mock_bleak_client
    client.start_notify.side_effect = lambda char, _callback, **_: record("notify", char.uuid)
    client.write_gatt_char.side_effect = lambda char, payload, **kw: record(
        char.uuid, bytes(payload), kw["response"]
    )
    # Setup's own connection skips the real pause; the reconnect keeps it.
    delay = app.IDENTITY_DELAY_MS
    monkeypatch.setattr(app, "IDENTITY_DELAY_MS", 0)
    coordinator, _ = await _setup(hass, client, **data)
    monkeypatch.setattr(app, "IDENTITY_DELAY_MS", delay)
    await coordinator.async_disconnect()
    events.clear()
    with virtual_clock():
        assert await coordinator.async_connect()
    assert [event[1:] for event in events] == [
        ("notify", codec.NOTIFY),
        *([(codec.WRITE, identity, False)] if identity else []),
    ]
    if identity:
        assert events[1][0] - events[0][0] == pytest.approx(app.IDENTITY_DELAY_MS / 1000)
        trace = coordinator.controller._format_command_trace_payload(identity)
        assert trace == {"hex": "**REDACTED**", "length": 20}


async def test_identity_needs_a_subscription(
    hass,
    mock_coordinator_connected,
    mock_bleak_client,
    mock_async_ble_device_from_address,
    enable_custom_integrations,
):
    mock_async_ble_device_from_address.return_value.name = "KSBT012345678"
    await _setup(hass, mock_bleak_client, notify_failure=True)
    mock_bleak_client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize("error", [BleakError("write rejected"), OSError("backend failed")])
async def test_failed_identity_write_keeps_the_connection(
    hass,
    error,
    monkeypatch,
    mock_coordinator_connected,
    mock_bleak_client,
    mock_async_ble_device_from_address,
    enable_custom_integrations,
):
    monkeypatch.setattr(app, "IDENTITY_DELAY_MS", 0)
    mock_async_ble_device_from_address.return_value.name = "KSBT012345678"
    mock_bleak_client.write_gatt_char.side_effect = error
    coordinator, client = await _setup(hass, mock_bleak_client)
    assert coordinator.is_connected
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        b"7D0E004E38220CAB54C1"
    ] * client.write_gatt_char.await_count
    assert client.write_gatt_char.await_count >= 1


@pytest.mark.parametrize(
    ("action", "ticks", "frames"),
    [
        ("head_up", (0, 100, 500), ("head_up", "head_up", "release")),
        ("zero_g", (0, 500), ("zero_g", "release")),
        ("flat", (0, 300, 500, 700), ("flat", "release", "release", "release")),
        ("inquiry", (300, 500, 700), ("release", "release", "release")),
    ],
)
async def test_action_schedule(bed, action, ticks, frames):
    coordinator, client = bed
    controller = coordinator.controller
    writes = []
    client.write_gatt_char.side_effect = lambda _, payload, **kw: writes.append(
        (asyncio.get_running_loop().time(), payload, kw["response"])
    )
    with virtual_clock():
        start = asyncio.get_running_loop().time()
        await coordinator.async_execute_controller_command(
            lambda c: c.run_action(action, duration_ms=200)
        )
    assert [(round((tick - start) * 1000), data, response) for tick, data, response in writes] == [
        (tick, bytes.fromhex(VECTORS[frame]), False)
        for tick, frame in zip(ticks, frames, strict=True)
    ]
    assert controller is coordinator.controller


async def test_stop_during_a_flat_recall_interrupts_after_its_release(bed):
    coordinator, client = bed
    started = asyncio.Event()

    async def writing(_, frame, **__):
        if frame == app.frame("flat"):
            started.set()

    client.write_gatt_char.side_effect = writing
    with virtual_clock():
        recall = asyncio.create_task(
            coordinator.async_execute_controller_command(lambda ctrl: ctrl.preset_flat())
        )
        await started.wait()
        stop = coordinator.admit_stop_command()
        await asyncio.gather(recall, stop)

    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        app.frame("flat"),
        *([app.frame("release")] * 3),
        app.frame("head_up"),
        app.frame("head_up"),
        app.frame("release"),
    ]


async def test_subscription_failure_blocks_touch(bed):
    coordinator, client = bed
    controller = coordinator.controller
    await controller.stop_notify()
    client.start_notify.side_effect = RuntimeError("CCCD failed")
    with pytest.raises(RuntimeError, match="CCCD failed"):
        await controller.start_notify()
    with pytest.raises(BedNotConnectedError):
        await controller.preset_zero_g()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    "denial",
    [
        BleakError("Insufficient authorization"),
        BleakDBusError("org.bluez.Error.NotAuthorized", []),
        BleakDBusError("org.bluez.Error.NotPermitted", ["Not paired"]),
    ],
    ids=["att", "bluez-not-authorized", "bluez-not-paired"],
)
async def test_subscription_access_denial_reaches_command_caller(
    bed, mock_establish_connection, denial
):
    coordinator, client = bed
    await coordinator.async_disconnect()
    mock_establish_connection.reset_mock()
    client.start_notify.side_effect = denial

    with pytest.raises(BedGattAccessDeniedError, match="denied access"):
        await coordinator.async_execute_controller_command(lambda c: c.preset_flat())

    mock_establish_connection.assert_awaited_once()
    assert not coordinator.is_connected
    client.pair.assert_not_awaited()
    client.write_gatt_char.assert_not_awaited()


@pytest.mark.parametrize(
    ("properties", "response"),
    [(["write"], True), (["write-without-response", "write"], False), (["read"], None)],
)
async def test_write_mode_follows_selected_gatt_properties(bed, properties, response):
    coordinator, client = bed
    controller = coordinator.controller
    client.services = _tool().FakeServices(
        {
            "services": {codec.SERVICE: [codec.WRITE, codec.NOTIFY]},
            "properties": {codec.WRITE: properties, codec.NOTIFY: ["notify"]},
        }
    )
    if response is None:
        with pytest.raises(BedNotConnectedError):
            await controller.async_discover_capabilities()
        client.write_gatt_char.assert_not_awaited()
        return
    await controller.async_discover_capabilities()
    await controller.start_notify()
    with virtual_clock():
        await coordinator.async_execute_controller_command(lambda c: c.preset_zero_g())
    assert [(call.args[0].uuid, call.kwargs["response"]) for call in client.write_gatt_char.await_args_list] == [
        (codec.WRITE, response),
        (codec.WRITE, response),
    ]


async def test_rejects_replacement_address_and_wrong_service(bed):
    coordinator, client = bed
    controller = coordinator.controller
    client.address = "AA:BB:CC:DD:01:43"
    with pytest.raises(BedNotConnectedError):
        await controller.async_discover_capabilities()
    client.address = ADDRESS
    client.services = _tool().FakeServices(
        {"services": {codec.SERVICE: [codec.NOTIFY], "fff0": [codec.WRITE]}}
    )
    with pytest.raises(BedNotConnectedError):
        await controller.async_discover_capabilities()
    client.write_gatt_char.assert_not_awaited()


async def test_indication_cannot_admit_touch_control(bed):
    coordinator, client = bed
    controller = coordinator.controller
    client.services = _tool().FakeServices(
        {
            "services": {codec.SERVICE: [codec.WRITE, codec.NOTIFY]},
            "properties": {codec.WRITE: ["write"], codec.NOTIFY: ["indicate"]},
        }
    )
    await controller.async_discover_capabilities()
    with pytest.raises(BedNotConnectedError):
        await controller.start_notify()
    with pytest.raises(BedNotConnectedError):
        await controller.preset_zero_g()
    client.write_gatt_char.assert_not_awaited()


def test_combined_command_cannot_include_ergoguest(bed):
    coordinator, _ = bed
    another_receiver = SimpleNamespace(
        operation_identity=coordinator.operation_identity + 1, capability_controller=None
    )
    assert command_targets_allowed((coordinator,))
    assert not command_targets_allowed((coordinator, another_receiver))


async def test_cancelled_motor_releases_only_on_captured_link(bed):
    coordinator, client = bed
    controller = coordinator.controller
    cancel = coordinator.cancel_command

    async def disconnect(*_args, **_kwargs):
        cancel.set()
        controller.on_disconnect()
        await controller.async_discover_capabilities()
        await controller.start_notify()

    client.write_gatt_char.side_effect = disconnect
    with virtual_clock(), pytest.raises(asyncio.CancelledError):
        await controller.hold_control("head_up", 300)
    assert client.write_gatt_char.await_count == 1


async def test_cancelled_motor_keeps_direct_release_when_notifications_end(bed):
    coordinator, client = bed
    controller = coordinator.controller

    async def end_gesture(_, frame, **_kwargs):
        if frame == app.frame("head_up"):
            coordinator.cancel_command.set()
            await controller.stop_notify()

    client.write_gatt_char.side_effect = end_gesture
    with virtual_clock(), pytest.raises(asyncio.CancelledError):
        await controller.hold_control("head_up", 300)
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        app.frame("head_up"),
        app.frame("release"),
    ]


async def test_manual_profile_selection(hass):
    from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
    from custom_components.adjustable_bed.detection import BED_TYPE_DISPLAY_NAMES
    from custom_components.adjustable_bed.profile_id import resolve_profile_id
    from tests.form_helpers import finish_new_bed

    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._app_after_device = "manual_entry"
    flow._finish_with_verify = AsyncMock(return_value={"type": "create_entry"})
    await flow.async_step_select_app()
    await flow.async_step_select_app({const.CONF_BED_TYPE: BED_TYPE_DISPLAY_NAMES["ergoguest"]})
    result = await flow.async_step_manual_entry({"address": ADDRESS})
    assert result["step_id"] == "profile_questions"
    result = await flow.async_step_profile_questions({const.CONF_PRODUCT_TYPE: "old_dsp_double"})
    assert "you have permission to control it" in result["description_placeholders"]["setup_note"]
    await finish_new_bed(flow, result)
    saved = flow._finish_with_verify.await_args.args[0]
    assert saved[const.CONF_BED_TYPE] == "ergoguest"
    assert saved[const.CONF_PRODUCT_TYPE] == "old_dsp_double"
    assert resolve_profile_id(saved) == "ergoguest"


@pytest.mark.parametrize(
    "problem", [None, "write_only", "no_status", "wrong_service", "wrong_address"]
)
@pytest.mark.parametrize("reconfigure", [False, True], ids=["setup", "reconfigure"])
async def test_live_probe_checks_selected_receiver(
    hass, enable_custom_integrations, monkeypatch, mock_bleak_client, problem, reconfigure
):
    from custom_components.adjustable_bed import config_flow
    from custom_components.adjustable_bed.profile_migration import reconfigure_context
    from tests.test_config_flow import _advance_only_progress, _patch_gate

    client = mock_bleak_client
    client.address = "AA:BB:CC:DD:01:43" if problem == "wrong_address" else ADDRESS
    service = "0000180a-0000-1000-8000-00805f9b34fb" if problem == "wrong_service" else codec.SERVICE
    # Controls need only the command channel; the sleep page also needs status.
    roles = [codec.WRITE] if problem else [codec.WRITE, codec.NOTIFY]
    layout = "new_dsp_single" if problem in (None, "no_status") else "remote_only"
    client.services = _tool().FakeServices(
        {
            "services": {service: roles},
            "properties": {codec.WRITE: ["write"], codec.NOTIFY: ["notify"]},
        }
    )
    passes = problem in (None, "write_only")
    monkeypatch.setattr(
        "bleak_retry_connector.establish_connection", AsyncMock(return_value=client)
    )
    monkeypatch.setattr(config_flow.AdjustableBedConfigFlow, "_verification_possible", lambda _: True)
    with _patch_gate("hci0", -50):
        if reconfigure:
            entry = MockConfigEntry(
                domain=const.DOMAIN,
                title="Working bed",
                unique_id=ADDRESS,
                data={"address": ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_LINAK},
            )
            entry.add_to_hass(hass)
            manager = hass.config_entries.flow
            result = await manager.async_init(const.DOMAIN, context=reconfigure_context(entry))
            result = await manager.async_configure(
                result["flow_id"], {const.CONF_BED_TYPE: const.BED_TYPE_ERGOGUEST}
            )
            assert result["step_id"] == "profile_questions"
            result = await manager.async_configure(
                result["flow_id"], {const.CONF_PRODUCT_TYPE: layout}
            )
            if result.get("step_id") == "finish_settings":
                result = await manager.async_configure(result["flow_id"], {})
            assert result["step_id"] == "migration_check"
            result = await _advance_only_progress(hass, result)
            assert entry.data[const.CONF_BED_TYPE] == const.BED_TYPE_LINAK
            if passes:
                assert result["step_id"] == "migration_confirm"
                assert "you have permission" in result["description_placeholders"]["summary"]
            else:
                assert result["step_id"] == "migration_check_failed"
                assert (
                    "no status channel" if problem == "no_status" else "Bluetooth command channel"
                ) in result["description_placeholders"]["detail"]
            manager.async_abort(result["flow_id"])
        else:
            flow = config_flow.AdjustableBedConfigFlow()
            flow.hass, flow.context = hass, {}
            progress = await flow._finish_with_verify(
                {
                    "address": ADDRESS,
                    const.CONF_BED_TYPE: const.BED_TYPE_ERGOGUEST,
                    const.CONF_PRODUCT_TYPE: layout,
                },
                "ErgoGuest",
            )
            task = progress["progress_task"]
            assert task is not None
            await task
            await flow.async_step_setup_progress()
            result = await flow.async_step_verify_connection()
            if passes:
                assert result["step_id"] == "verify_connection"
                assert (await flow.async_step_verify_connection({}))["type"] == "create_entry"
            else:
                assert result["reason"] == "ergoguest_receiver_mismatch"
    client.write_gatt_char.assert_not_awaited()
    client.start_notify.assert_not_awaited()


def test_shared_advertisement_does_not_select_ergoguest():
    info = BluetoothServiceInfoBleak(
        name="KSBT123456789",
        address=ADDRESS,
        rssi=-55,
        manufacturer_data={},
        service_data={},
        service_uuids=[codec.SERVICE],
        source="scanner",
        device=None,
        advertisement=None,
        connectable=True,
        time=0,
        tx_power=None,
    )
    result = detect_bed_type_detailed(info)
    assert result.bed_type != const.BED_TYPE_ERGOGUEST
    assert const.BED_TYPE_ERGOGUEST not in (result.ambiguous_types or ())


async def test_public_stop_uses_one_release(bed):
    coordinator, client = bed
    started = asyncio.Event()

    async def write(_, payload, **_kwargs):
        if payload == app.frame("head_up"):
            started.set()

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        move = asyncio.create_task(
            coordinator.async_execute_controller_command(lambda c: c.hold_control("head_up", 3000))
        )
        await started.wait()
        await coordinator.async_stop_command()
        await asyncio.gather(move, return_exceptions=True)
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        app.frame("head_up"),
        app.frame("release"),
    ]


async def test_inquiry_waits_for_movement_and_release(bed):
    coordinator, client = bed
    started = asyncio.Event()
    writes = []

    async def write(_, payload, **_kwargs):
        writes.append((asyncio.get_running_loop().time(), payload))
        if payload == app.frame("head_up"):
            started.set()

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        start = asyncio.get_running_loop().time()
        move = asyncio.create_task(
            coordinator.async_execute_controller_command(lambda c: c.hold_control("head_up", 200))
        )
        await started.wait()
        await coordinator.async_execute_controller_command(
            lambda c: c.run_action("inquiry"), cancel_running=False, resource="*"
        )
        await move
    assert [round((time - start) * 1000) for time, _ in writes] == [0, 100, 500, 800, 1000, 1200]
    assert [payload for _, payload in writes] == [
        app.frame("head_up"),
        app.frame("head_up"),
        *[app.frame("release")] * 4,
    ]


async def test_stop_after_stalled_motor_write(bed):
    coordinator, client = bed
    started = asyncio.Event()

    async def write(_, payload, **_kwargs):
        if payload == app.frame("head_up"):
            started.set()
            await asyncio.Event().wait()

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        move = asyncio.create_task(
            coordinator.async_execute_controller_command(lambda c: c.hold_control("head_up", 200))
        )
        await started.wait()
        await asyncio.wait_for(coordinator.async_stop_command(), 2)
        await asyncio.gather(move, return_exceptions=True)
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        app.frame("head_up"),
        app.frame("release"),
    ]


async def test_refresh_expiration_behind_gatt_lock(bed):
    coordinator, client = bed
    writes = []
    first = asyncio.Event()

    async def write(_, payload, **_kwargs):
        writes.append((asyncio.get_running_loop().time(), payload))
        first.set()

    async def block_refresh():
        await first.wait()
        async with coordinator.controller.ble_lock:
            await asyncio.sleep(0.36)

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        start = asyncio.get_running_loop().time()
        blocker = asyncio.create_task(block_refresh())
        await coordinator.async_execute_controller_command(lambda c: c.hold_control("head_up", 300))
        await blocker
    assert [(round((time - start) * 1000), payload) for time, payload in writes] == [
        (0, app.frame("head_up")),
        (600, app.frame("release")),
    ]


async def test_flat_keeps_dispatch_schedule_and_first_failure(bed):
    coordinator, client = bed
    writes = []
    error = RuntimeError("first neutral failed")

    async def write(_, payload, **_kwargs):
        writes.append((asyncio.get_running_loop().time(), payload))
        if len(writes) == 1:
            await asyncio.sleep(0.12)
        if len(writes) == 2:
            raise error

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        start = asyncio.get_running_loop().time()
        with pytest.raises(RuntimeError) as raised:
            await coordinator.async_execute_controller_command(lambda c: c.preset_flat())
        assert raised.value is error
        assert [round((time - start) * 1000) for time, _ in writes] == [0, 300, 500, 700]
    assert [payload for _, payload in writes] == [app.frame("flat"), *[app.frame("release")] * 3]


async def test_feedback_staged_and_cleared_on_stop(bed):
    coordinator, client = bed
    controller = coordinator.controller
    await controller.stop_notify()
    notify = client.services.get_characteristic(const.NORDIC_UART_READ_CHAR_UUID)
    packet = bytearray(19)
    packet[0], packet[14], packet[15] = 0xDD, 0x40, 2

    async def subscribe(_, receive):
        receive(notify, packet)
        assert controller.protocol_diagnostics["massage_timer_minutes"] is None

    client.start_notify.side_effect = subscribe
    await controller.start_notify()
    assert controller.protocol_diagnostics["massage_timer_minutes"] == 20
    assert controller.protocol_diagnostics["under_bed_light"] is True
    receive = client.start_notify.await_args.args[1]
    await controller.stop_notify()
    receive(notify, packet)
    assert controller.protocol_diagnostics["massage_timer_minutes"] is None
    assert controller.protocol_diagnostics["under_bed_light"] is None


async def test_native_light_and_timer_only_show_reported_state(hass, bed):
    coordinator, client = bed
    receive = client.start_notify.await_args.args[1]
    notify = client.services.get_characteristic(codec.NOTIFY)
    light = "light.ergoguest_under_bed_lights"
    timer = "sensor.ergoguest_current_massage_timer"

    receive(notify, bytearray.fromhex("dd000000000000000000000000004002000000"))
    assert hass.states.get(light).state == "on"
    assert hass.states.get(timer).state == "20"
    assert hass.states.get(timer).attributes["unit_of_measurement"] == "min"
    receive(notify, bytearray.fromhex("dd000000000000000000000000007ffd000000"))
    assert hass.states.get(timer).state == "20"

    with virtual_clock():
        await hass.services.async_call("button", "press", {
            "entity_id": "button.ergoguest_toggle_under_bed_light",
        }, blocking=True)
    assert hass.states.get(light).state == "unknown"
    receive(notify, bytearray.fromhex("dd0000000000000000000000000000c0ff0000000000"))
    assert hass.states.get(light).state == "off"
    assert hass.states.get(timer).state == "0"

    async def report_on(_, frame, **_kwargs):
        if frame == app.frame("light"):
            receive(notify, bytearray.fromhex("dd000000000000000000000000004001000000"))

    client.write_gatt_char.side_effect = report_on
    with virtual_clock():
        await hass.services.async_call("light", "turn_on", {"entity_id": light}, blocking=True)
        await hass.services.async_call("light", "turn_on", {"entity_id": light}, blocking=True)
    assert hass.states.get(light).state == "on"
    assert hass.states.get(timer).state == "10"
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        app.frame("light"), app.frame("release"), app.frame("light"), app.frame("release"),
    ]

    await coordinator.controller.stop_notify()
    assert hass.states.get(light).state == "unknown"
    assert hass.states.get(timer).state == "unknown"


async def test_anti_snore_refresh_only_publishes_valid_connection_feedback(hass, bed):
    _, client = bed
    registry = er.async_get(hass)
    button = registry.async_get_entity_id("button", const.DOMAIN, f"{ADDRESS}_ergoguest_anti_snore_query")
    sensor = registry.async_get_entity_id(
        "sensor", const.DOMAIN, f"{ADDRESS}_ergoguest_anti_snore_sensitivity"
    )
    assert button is not None and sensor is not None
    entry_id = registry.async_update_entity(button, disabled_by=None).config_entry_id
    assert entry_id is not None
    registry.async_update_entity(sensor, disabled_by=None)
    assert await hass.config_entries.async_reload(entry_id)
    await hass.async_block_till_done()
    coordinator = entry_runtime(hass, entry_id)
    client.write_gatt_char.assert_not_awaited()
    notify = client.services.get_characteristic(codec.NOTIFY)
    receive = client.start_notify.await_args.args[1]
    high = bytearray.fromhex("840001000000000000000000000000000000")
    low = bytearray.fromhex("840003000000000000000000000000000000")

    await hass.services.async_call(
        "button", "press",
        {"entity_id": button},
        blocking=True,
    )
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        bytes.fromhex("373930333136303230313641"),
    ]
    assert hass.states.get(sensor).state == "unknown"
    receive(notify, high)
    assert hass.states.get(sensor).state == "high"
    receive(notify, low[:-1])
    assert hass.states.get(sensor).state == "high"
    receive(notify, low)
    assert hass.states.get(sensor).state == "low"

    await coordinator.controller.stop_notify()
    receive(notify, high)
    assert hass.states.get(sensor).state == "unknown"


@pytest.mark.parametrize("opcode", (0x88, 0x8E))
async def test_clock_reply_uses_current_subscription(hass, bed, monkeypatch, opcode):
    coordinator, client = bed
    now = datetime(2026, 11, 26, 15, 10, 12, tzinfo=UTC)
    monkeypatch.setattr("homeassistant.util.dt.now", lambda: now)
    notify, receive = client.start_notify.await_args.args
    controller = coordinator.controller
    assert isinstance(controller, ErgoGuestController)
    with virtual_clock():
        receive(notify, bytearray([opcode]) + bytearray(10))
        reply = controller._clock_reply
        assert reply is not None
        await reply
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        b"7308141A0B1A040F0A0C08",
    ]
    await coordinator.controller.stop_notify()
    receive(notify, bytearray([opcode]) + bytearray(10))
    await hass.async_block_till_done()
    assert client.write_gatt_char.await_count == 1


async def test_timer_cycle_invalidates_old_duration_until_report(hass, bed):
    coordinator, client = bed
    receive = client.start_notify.await_args.args[1]
    notify = client.services.get_characteristic(codec.NOTIFY)
    timer = "sensor.ergoguest_current_massage_timer"
    receive(notify, bytearray.fromhex("dd000000000000000000000000004002000000"))
    assert hass.states.get(timer).state == "20"
    with virtual_clock():
        await coordinator.async_execute_controller_command(lambda c: c.run_action("massage_timer"))
    assert hass.states.get(timer).state == "unknown"
    receive(notify, bytearray.fromhex("dd000000000000000000000000004003000000"))
    assert hass.states.get(timer).state == "30"


async def test_light_on_without_status_does_not_guess(hass, bed):
    _, client = bed
    light = {"entity_id": "light.ergoguest_under_bed_lights"}
    with virtual_clock(), pytest.raises(HomeAssistantError) as exc:
        await hass.services.async_call("light", "turn_on", light, blocking=True)
    assert exc.value.translation_key == "light_state_unknown"
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        app.frame("release"),
    ] * 3


@pytest.mark.parametrize("bed", [True], indirect=True)
async def test_cover_tap_uses_pulses_without_subscription(hass, bed, monkeypatch):
    coordinator, client = bed
    with pytest.raises(BedNotConnectedError):
        await coordinator.controller.preset_zero_g()
    monkeypatch.setattr(type(coordinator), "motor_pulse_count", property(lambda _: 2))
    cover = "cover.ergoguest_back"
    with virtual_clock():
        await hass.services.async_call("cover", "open_cover", {"entity_id": cover}, blocking=True)
    assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
        app.frame("head_up"),
        app.frame("head_up"),
        app.frame("release"),
    ]
    state = hass.states.get(cover)
    assert state is not None
    assert state.attributes["hold_release_delay_ms"] == 0


async def test_stop_invalidates_pending_subscription_and_bounds_notify_waits(bed):
    coordinator, client = bed
    controller = coordinator.controller
    await controller.stop_notify()
    notify = client.services.get_characteristic(const.NORDIC_UART_READ_CHAR_UUID)
    packet = bytearray(19)
    packet[0], packet[14], packet[15] = 0xDD, 0x40, 2
    started = asyncio.Event()

    async def subscribe(_, receive):
        receive(notify, packet)
        started.set()
        await asyncio.sleep(0.1)
        receive(notify, packet)

    async def stall(_):
        await asyncio.Event().wait()

    client.start_notify.side_effect = subscribe
    client.stop_notify.side_effect = stall
    with virtual_clock(), pytest.raises(TimeoutError):
        pending = asyncio.create_task(controller.start_notify())
        await started.wait()
        try:
            await controller.stop_notify()
        finally:
            with pytest.raises(BedNotConnectedError):
                await pending
    assert controller.protocol_diagnostics["under_bed_light"] is None

    async def stalled_subscribe(_, receive):
        await stall(receive)

    client.start_notify.side_effect = stalled_subscribe
    with virtual_clock(), pytest.raises(TimeoutError):
        await controller.start_notify()
    with pytest.raises(BedNotConnectedError):
        await controller.preset_zero_g()


@pytest.mark.parametrize(("settles_at", "neutral_at"), [(0.35, 450), (0.55, 550)])
@pytest.mark.parametrize("explicit_release", [True, False])
async def test_public_lease_ends_during_motor_write(
    hass, bed, settles_at, neutral_at, explicit_release
):
    _, client = bed
    entry = er.async_get(hass).async_get("cover.ergoguest_back")
    assert entry is not None and entry.device_id is not None
    target = {"device_id": entry.device_id, "hold_owner": "card", "hold_generation": 1}
    started = asyncio.Event()
    writes = []

    async def write(_, payload, **_kwargs):
        writes.append((asyncio.get_running_loop().time(), payload))
        if payload == app.frame("head_up"):
            started.set()
            await asyncio.sleep(settles_at)

    client.write_gatt_char.side_effect = write
    with virtual_clock():
        move = asyncio.create_task(
            hass.services.async_call(
                const.DOMAIN,
                "hold_control",
                {**target, "control": "head_up", "duration": 0.75 if explicit_release else 0.15},
                blocking=True,
            )
        )
        await started.wait()
        start = writes[0][0]
        if explicit_release:
            await asyncio.sleep(0.15)
            await hass.services.async_call(const.DOMAIN, "stop_all", target, blocking=True)
        await move

    assert [(round((time - start) * 1000), payload) for time, payload in writes] == [
        (0, app.frame("head_up")),
        (neutral_at, app.frame("release")),
    ]


@pytest.mark.parametrize(
    ("layout", "frames", "expected"),
    [
        # The app's single page: byte 1 = 14, heart byte 9, breathing byte 11, movement byte 13.
        ("new_dsp_single", [("8a0e0000000000000048101300040000", None)], {"": ("72", "19", "on")}),
        # The double page: byte 15 names the side (1 left, 0 right); breathing byte 10.
        (
            "old_dsp_double",
            [("8a000000000000000048101304000001", None), ("8a00000000000000003c0e0002000000", None)],
            {"_left": ("72", "16", "on"), "_right": ("60", "14", "on")},
        ),
    ],
    ids=["one-sleeper", "two-sleepers"],
)
async def test_live_sleep_page_reaches_the_sleep_sensors(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, caplog,
    layout, frames, expected,
):
    from homeassistant.helpers import entity_registry as er

    coordinator, client = await _setup(hass, mock_bleak_client, product_type=layout)
    receive = client.start_notify.await_args.args[1]
    notify = client.services.get_characteristic(codec.NOTIFY)
    caplog.set_level("DEBUG", "custom_components.adjustable_bed.beds.base")
    for frame, _ in frames:
        receive(notify, bytearray.fromhex(frame))
    await hass.async_block_till_done()
    # Health data: the debug log keeps only each sample's length.
    assert "16 bytes" in caplog.text and not any(frame in caplog.text for frame, _ in frames)
    registry = er.async_get(hass)

    def state(domain, key):
        entity_id = registry.async_get_entity_id(domain, const.DOMAIN, f"{ADDRESS}_{key}")
        assert entity_id is not None, key
        return hass.states.get(entity_id).state

    # Like the app's sleep page, a sleep sensor keeps the connection open.
    assert coordinator._uses_persistent_connection()
    for suffix, (heart, breathing, presence) in expected.items():
        assert state("sensor", f"ergoguest_heart_rate{suffix}") == heart
        assert state("sensor", f"ergoguest_breathing_rate{suffix}") == breathing
        assert state("binary_sensor", f"ergoguest_presence{suffix}") == presence
        assert state("sensor", f"ergoguest_movement{suffix}") == "1"
    await coordinator.controller.stop_notify()
    for suffix in expected:
        assert state("sensor", f"ergoguest_heart_rate{suffix}") == "unknown"
    # An unexpected drop reconnects without waiting for a command.
    coordinator.controller.on_disconnect()
    assert coordinator.controller.requests_connection_recovery
    assert coordinator._auto_reconnect_enabled()


@pytest.mark.parametrize("problem", ["no_status", "refused"])
async def test_no_sleep_link_without_a_subscription(
    hass, mock_coordinator_connected, mock_bleak_client, enable_custom_integrations, problem
):
    # Without live samples the link follows the normal connection mode.
    coordinator, _ = await _setup(
        hass, mock_bleak_client, status=problem != "no_status",
        notify_failure=problem == "refused", product_type="new_dsp_single",
    )
    assert coordinator.controller._subscription is None
    assert not coordinator._uses_persistent_connection()


async def test_no_sleep_sensor_asks_no_recovery(hass, bed):
    coordinator, _ = bed
    assert not coordinator.controller.requests_connection_recovery


def test_configure_leaves_the_sleep_page_to_checked_flows():
    from custom_components.adjustable_bed.config_flow import _configure_questions

    data = {"address": ADDRESS, const.CONF_BED_TYPE: const.BED_TYPE_ERGOGUEST}
    assert _configure_questions(data) is None


async def test_no_sleep_sensor_by_default(hass, bed):
    coordinator, _ = bed
    assert not any("heart" in spec.key for spec in coordinator.controller.controller_state_sensor_specs)
    assert not coordinator.controller.controller_state_binary_sensor_specs
    assert not coordinator._uses_persistent_connection()


async def test_setup_asks_for_the_sleep_page():
    from custom_components.adjustable_bed.app_profiles import per_side_profile
    from custom_components.adjustable_bed.setup_questions import setup_profile

    question, = setup_profile(const.BED_TYPE_ERGOGUEST, None).questions
    assert question.key == const.CONF_PRODUCT_TYPE and question.default == "remote_only"
    assert set(question.choices) == {"remote_only", "new_dsp_single", "old_dsp_double"}
    # Each receiver of a two-address pair keeps its own answer.
    assert const.CONF_PRODUCT_TYPE in per_side_profile(const.BED_TYPE_ERGOGUEST, None).keys
