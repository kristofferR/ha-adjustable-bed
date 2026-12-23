"""Sealed Vispring Remote vectors and Home Assistant entry points."""

import asyncio
import json
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr

from custom_components.adjustable_bed import button, const
from custom_components.adjustable_bed.beds import vispring
from custom_components.adjustable_bed.beds.vispring import VispringController, select_roles
from custom_components.adjustable_bed.codec import okin_nframe as codec
from custom_components.adjustable_bed.command_scheduler import (
    Delivery,
    delivered,
    note_frame_skipped,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedCommandTimedOutError, BedNotConnectedError
from custom_components.adjustable_bed.profiles import vispring as app
from custom_components.adjustable_bed.services import async_register_services
from scripts.wire_snapshot import FakeClock, FakeServices, virtual_time
from tests.test_detection import _make_service_info
from tests.test_jd_jingzao import bluez_transport as bluez_transport
from tests.test_okin_family_flow import ADDRESS, entry_for, finish_check
from tests.test_vibradorm_family_flow import bluetooth_patches

BED_TYPE = const.BED_TYPE_VISPRING
FIXTURES = Path(__file__).parent / "fixtures"
VECTORS = json.loads((FIXTURES / "vispring_vectors.json").read_text())
GATEWAY_UP = bytes.fromhex("e5fe160000000105")
GATEWAY_NEUTRAL = bytes.fromhex("e5fe160000000006")
PLAIN_UP = bytes.fromhex("040200000001")
PLAIN_NEUTRAL = bytes.fromhex("040200000000")
LEASE = {"hold_owner": "card", "hold_generation": 1}


@pytest.mark.parametrize("row", VECTORS, ids=lambda row: row["id"])
def test_sealed_vector(row):
    packet = bytes.fromhex(row["expected_bytes"])
    inputs = row["inputs"]
    if "key_mask" in inputs:
        encode = codec.frame if inputs["selector"] else codec.gateway_frame
        assert encode(inputs["key_mask"]) == packet
    elif row["id"] == "CSS-REQ":
        assert packet == app.CSS_REQUEST
    elif row["id"] == "CSS-RX":
        assert str(codec.parse_vispring_range(packet)) == row["expected_output"]["range_text"]
    else:
        expected = row["expected_output"]
        assert codec.parse_vispring_led(
            packet, plain=bool(inputs["selector"]), previous=inputs["prior_state"],
        ) == (expected["led_mask"], expected.get("status_octet"))


def client_for(plain=True, css=True):
    from types import SimpleNamespace

    control = [app.KEY_WRITE, app.LED_NOTIFY]
    if plain:
        control.append(app.PLAIN_SELECTOR)
    services = {app.SERVICE: control, app.DIS_SERVICE: [app.DIS_ORDER[2], app.DIS_ORDER[1]]}
    if css:
        services[app.CSS_SERVICE] = [app.CSS_WRITE, app.CSS_NOTIFY]
    client = SimpleNamespace(
        address=ADDRESS, is_connected=True,
        services=FakeServices({
            "services": services,
            "properties": {
                "*": ["read"], app.KEY_WRITE: ["write" if plain else "write-without-response"],
                app.CSS_WRITE: ["write"], app.LED_NOTIFY: ["notify"], app.CSS_NOTIFY: ["notify"],
            },
            "descriptors": {app.LED_NOTIFY: [app.CCCD], app.CSS_NOTIFY: [app.CCCD]},
        }),
        read_gatt_char=AsyncMock(return_value=b"Receiver"),
        start_notify=AsyncMock(), stop_notify=AsyncMock(), write_gatt_char=AsyncMock(),
    )

    async def disconnect():
        client.is_connected = False

    client.disconnect = AsyncMock(side_effect=disconnect)
    return client


def test_selector_must_belong_to_the_control_service():
    client = client_for()
    control = client.services.get_service(app.SERVICE)
    selector = control.characteristics.pop()
    client.services.get_service(app.DIS_SERVICE).characteristics.append(selector)
    assert select_roles(client, ADDRESS).encode(1).hex() == "e5fe160000000105"
    selector.uuid = "62741721-52f9-8864-b1ab-3b3a8d65950b"
    control.characteristics.append(selector)
    assert select_roles(client, ADDRESS).encode(1).hex() == "e5fe160000000105"


@pytest.mark.parametrize("bad", ["peer", "duplicate", "mode", "cccd", "css", "dis", "misplaced_writer"])
def test_reject_gatt_mismatch_before_any_command(bad):
    client = client_for()
    control = client.services.get_service(app.SERVICE)
    css = client.services.get_service(app.CSS_SERVICE)
    dis = client.services.get_service(app.DIS_SERVICE)
    if bad == "peer":
        client.address = "AA:BB:CC:DD:EE:00"
    elif bad == "duplicate":
        control.characteristics.append(control.characteristics[-1])
    elif bad == "mode":
        control.characteristics[0].properties.append("write-without-response")
    elif bad == "cccd":
        control.characteristics[1].descriptors.clear()
    elif bad == "css":
        css.characteristics.pop(0)
    elif bad == "dis":
        dis.characteristics.clear()
    elif bad == "misplaced_writer":
        css.characteristics.append(control.characteristics.pop(0))

    with pytest.raises(BedNotConnectedError):
        select_roles(client, ADDRESS)
    client.write_gatt_char.assert_not_awaited()


def test_shared_service_offers_vispring_without_selecting_it():
    result = detect_bed_type_detailed(_make_service_info("OKIN-BLE", ADDRESS, [app.SERVICE]))
    assert result.bed_type != BED_TYPE
    assert BED_TYPE in (result.ambiguous_types or ())


@pytest.mark.parametrize("plain", [None, False, True])
async def test_explicit_setup_checks_the_exact_gatt_route(hass, enable_custom_integrations, plain):
    client = client_for(plain=bool(plain))
    if plain is None:
        client.services.get_characteristic(app.LED_NOTIFY).descriptors.clear()
    manager = hass.config_entries.flow
    with ExitStack() as stack:
        establish = bluetooth_patches(stack, client)
        result = await manager.async_init(const.DOMAIN, context={"source": "user"})
        flow_id = result["flow_id"]
        result = await manager.async_configure(flow_id, {CONF_ADDRESS: "select_by_app"})
        result = await manager.async_configure(flow_id, {const.CONF_BED_TYPE: "Vispring Remote"})
        assert result["step_id"] == "manual_entry"
        result = await manager.async_configure(flow_id, {CONF_ADDRESS: ADDRESS})
        assert result["step_id"] == "finish_settings"
        result = await manager.async_configure(flow_id, {CONF_NAME: "Bed"})
        result = await finish_check(hass, result)
        assert establish.await_args.kwargs["use_services_cache"] is False
        assert result["step_id"] == "verify_connection"
        client.write_gatt_char.assert_not_awaited()
        client.start_notify.assert_not_awaited()
        client.read_gatt_char.assert_not_awaited()
        if plain is not None:
            result = await manager.async_configure(flow_id, {})
            assert result["type"] == FlowResultType.CREATE_ENTRY
            assert result["data"][const.CONF_BED_TYPE] == BED_TYPE
        else:
            assert set(result["data_schema"].schema["action"].config["options"]) == {
                "retry", "change_app",
            }
            manager.async_abort(flow_id)


async def bind(hass, client):
    from custom_components.adjustable_bed.coordinator_connection import _ConnectSession

    entry = entry_for(hass, {
        const.CONF_BED_TYPE: BED_TYPE, const.CONF_DISABLE_ANGLE_SENSING: True,
        const.CONF_CONNECTION_MODE: "always", const.CONF_MOTOR_PULSE_COUNT: 2,
    })
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._client = client
    controller = await create_controller(coordinator, BED_TYPE, "auto", client)
    assert isinstance(controller, VispringController)
    coordinator._controller = controller
    await controller.async_on_connect(_ConnectSession(coordinator, client, {}, coordinator.connection_generation))
    coordinator._link_ready = True
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator
    return entry, coordinator, controller


async def register_service_target(hass, entry):
    await async_register_services(hass)
    entry._async_set_state(hass, ConfigEntryState.LOADED, None)
    return dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(const.DOMAIN, ADDRESS)},
    ).id


def observe_hold_delivery(monkeypatch, controller):
    outcomes = []
    hold = controller.hold_control

    async def observed(control, duration):
        with delivered(outcomes.append):
            await hold(control, duration)

    monkeypatch.setattr(controller, "hold_control", observed)
    return outcomes


async def hold_back_up(hass, device_id, *, leased=False):
    await hass.services.async_call(const.DOMAIN, "hold_control", {
        "device_id": device_id, "control": "back_up", "duration": 0.75 if leased else 0.18,
        **(LEASE if leased else {}),
    }, blocking=True)


@pytest.mark.parametrize("plain", [False, True])
@pytest.mark.parametrize("css", [False, True])
async def test_startup_order_and_public_hold_and_accessory(hass, plain, css):
    client = client_for(plain, css=css)
    events = []
    client.start_notify.side_effect = lambda char, _: events.append(("notify", char.uuid))
    client.write_gatt_char.side_effect = lambda char, data, **_: events.append(("write", char.uuid, data))
    client.read_gatt_char.side_effect = lambda char: events.append(("read", char.uuid)) or b"Receiver"

    entry, coordinator, controller = await bind(hass, client)
    try:
        startup = [("notify", app.CSS_NOTIFY), ("write", app.CSS_WRITE, b"\x01\x02")] if css else []
        assert events == [
            *startup, ("notify", app.LED_NOTIFY),
            *(("read", uuid) for uuid in (app.DIS_ORDER[1], *app.DIS_ORDER[1:3])),
        ]
        assert not controller.supports_preset_flat
        assert not controller.supports_memory_presets
        assert tuple(spec.key for spec in controller.motor_control_specs) == ("back", "legs", "combined")
        device_id = await register_service_target(hass, entry)
        entities = []
        await button.async_setup_entry(hass, entry, entities.extend)
        light = next(entity for entity in entities if entity.unique_id.endswith("_light"))
        light.hass = hass
        client.write_gatt_char.reset_mock()
        with virtual_time(FakeClock()):
            await hass.services.async_call(const.DOMAIN, "hold_control", {
                "device_id": device_id, "control": "combined_down", "duration": 0.18,
            }, blocking=True)
            await light.async_press()
        expected = (
            ("0402000000aa", "040200000000", "040200020000") if plain
            else ("e5fe16000000aa5c", "e5fe160000000006", "e5fe160002000004")
        )
        motion, zero, accessory = map(bytes.fromhex, expected)
        assert [call.args[1] for call in client.write_gatt_char.await_args_list] == [
            motion, motion, *([zero] * 11), accessory, *([zero] * 11),
        ]
        for call in client.write_gatt_char.await_args_list:
            assert call.args[0] is client.services.get_characteristic(app.KEY_WRITE)
            assert call.kwargs["response"] is plain
    finally:
        await coordinator.async_shutdown()


async def test_public_hold_expiring_behind_the_ble_lock_delivers_nothing(hass, monkeypatch):
    client = client_for(css=False)
    entry, coordinator, controller = await bind(hass, client)
    outcomes = observe_hold_delivery(monkeypatch, controller)
    try:
        device_id = await register_service_target(hass, entry)
        with virtual_time(FakeClock()):
            async with controller._ble_lock:
                await hold_back_up(hass, device_id)
        assert outcomes == [Delivery.NONE]
        client.write_gatt_char.assert_not_awaited()
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("renewed", [False, True])
async def test_public_lease_expires_while_waiting_for_the_ble_lock(hass, monkeypatch, renewed):
    client = client_for(css=False)
    entry, coordinator, controller = await bind(hass, client)
    outcomes = observe_hold_delivery(monkeypatch, controller)
    skipped_at = []
    clock = FakeClock()

    def skipped():
        skipped_at.append(clock.now)
        note_frame_skipped()

    monkeypatch.setattr(vispring, "note_frame_skipped", skipped)
    try:
        device_id = await register_service_target(hass, entry)
        with virtual_time(clock):
            async with controller._ble_lock:
                hold = asyncio.create_task(hold_back_up(hass, device_id, leased=True))
                if renewed:
                    await asyncio.sleep(0.5)
                    await hold_back_up(hass, device_id, leased=True)
                await asyncio.wait_for(hold, 1.0)
        assert skipped_at == [pytest.approx(1.25 if renewed else 0.75)]
        assert outcomes == [Delivery.NONE]
        client.write_gatt_char.assert_not_awaited()
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("acknowledged", [False, True])
async def test_public_scoped_stop_joins_expired_lease_cleanup(hass, acknowledged):
    client = client_for(plain=True, css=False)
    entry, coordinator, _ = await bind(hass, client)
    release_started = asyncio.Event()
    finish_release = asyncio.Event()
    frames = []

    async def write(_char, data, **_kwargs):
        frames.append(data)
        if data == PLAIN_NEUTRAL:
            release_started.set()
            await finish_release.wait()
            if not acknowledged:
                raise TimeoutError

    client.write_gatt_char.side_effect = write
    try:
        device_id = await register_service_target(hass, entry)
        with virtual_time(FakeClock()):
            hold = asyncio.create_task(hold_back_up(hass, device_id, leased=True))
            await release_started.wait()
            stop = asyncio.create_task(hass.services.async_call(const.DOMAIN, "stop_all", {
                "device_id": device_id, **LEASE,
            }, blocking=True))
            await asyncio.sleep(0.02)
            assert not stop.done()
            finish_release.set()
            outcomes = await asyncio.gather(hold, stop, return_exceptions=True)
        if acknowledged:
            assert outcomes == [None, None]
        else:
            for error in outcomes:
                assert isinstance(error, BedNotConnectedError)
                assert error.translation_key == "bed_stop_unconfirmed"
        assert frames == [PLAIN_UP] * 9 + [PLAIN_NEUTRAL] * 11
    finally:
        finish_release.set()
        await coordinator.async_shutdown()


@pytest.mark.parametrize("route", ["recovers", "all_time_out", "uncorrelated_response"])
async def test_public_idle_stop_retries_on_the_same_link(hass, route):
    plain = route == "uncorrelated_response"
    client = client_for(plain=plain, css=False)
    entry, coordinator, _ = await bind(hass, client)
    writer = client.services.get_characteristic(app.KEY_WRITE)
    neutral = PLAIN_NEUTRAL if plain else GATEWAY_NEUTRAL
    attempts = 0

    async def write(char, data, *, response):
        nonlocal attempts
        assert char is writer and data == neutral and response is plain
        attempts += 1
        if attempts == 1 or route == "all_time_out":
            await asyncio.Event().wait()

    client.write_gatt_char.side_effect = write
    try:
        device_id = await register_service_target(hass, entry)
        with virtual_time(FakeClock()):
            if route != "all_time_out":
                await hass.services.async_call(const.DOMAIN, "stop_all", {"device_id": device_id}, blocking=True)
                assert attempts == 2
            else:
                with pytest.raises(BedNotConnectedError) as error:
                    await hass.services.async_call(const.DOMAIN, "stop_all", {"device_id": device_id}, blocking=True)
                assert error.value.translation_key == "bed_stop_unconfirmed"
                assert attempts == 11
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("successful_pulses", [0, 1])
async def test_public_hold_propagates_a_write_timeout_after_deadline(hass, monkeypatch, successful_pulses):
    client = client_for(plain=False, css=False)
    entry, coordinator, controller = await bind(hass, client)
    outcomes = observe_hold_delivery(monkeypatch, controller)
    frames = []

    async def write(_char, data, **_kwargs):
        frames.append(data)
        if data == GATEWAY_UP and len(frames) > successful_pulses:
            await asyncio.Event().wait()

    client.write_gatt_char.side_effect = write
    try:
        device_id = await register_service_target(hass, entry)
        with virtual_time(FakeClock()), pytest.raises(BedCommandTimedOutError):
            await hold_back_up(hass, device_id)
        assert outcomes == [Delivery.PARTIAL if successful_pulses else Delivery.NONE]
        assert frames == [GATEWAY_UP] * (successful_pulses + 1) + [GATEWAY_NEUTRAL] * 11
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize(
    "route", ["command", "bluez", "uncorrelated_response", "all_time_out", "link_lost"],
)
async def test_public_hold_retries_neutral_timeouts(hass, monkeypatch, bluez_transport, route):
    plain = route in ("bluez", "uncorrelated_response")
    client = client_for(plain=plain, css=False)
    entry, coordinator, controller = await bind(hass, client)
    outcomes = observe_hold_delivery(monkeypatch, controller)
    motion, neutral = (PLAIN_UP, PLAIN_NEUTRAL) if plain else (GATEWAY_UP, GATEWAY_NEUTRAL)
    frames = []
    unconfirmed = route in ("all_time_out", "link_lost")

    async def write(data):
        frames.append(data)
        if data == neutral and (frames.count(neutral) == 1 or route == "all_time_out"):
            if route == "link_lost":
                client.is_connected = False
            await asyncio.Event().wait()

    async def bluez_write(message):
        await write(message.body[0])
        return bluez_transport.ok

    async def bleak_write(_char, data, **_kwargs):
        await write(data)

    if route == "bluez":
        bluez_transport.attach(client, client.services.get_characteristic(app.KEY_WRITE), bluez_write)
    else:
        client.write_gatt_char.side_effect = bleak_write

    try:
        device_id = await register_service_target(hass, entry)
        with virtual_time(FakeClock()):
            if unconfirmed:
                with pytest.raises(BedNotConnectedError) as error:
                    await hold_back_up(hass, device_id)
                assert error.value.translation_key == "bed_stop_unconfirmed"
            else:
                await hold_back_up(hass, device_id)
            assert outcomes == [Delivery.PARTIAL if unconfirmed else Delivery.SENT]
            assert frames == [motion] * 2 + [neutral] * (1 if route == "link_lost" else 11)
    finally:
        await coordinator.async_shutdown()


async def test_an_unanswered_key_never_holds_back_stop(hass):
    client = client_for(plain=True, css=False)
    entry, coordinator, controller = await bind(hass, client)
    frames = []
    silent = {PLAIN_UP}

    async def write(_char, data, **_kwargs):
        frames.append(data)
        if data in silent:
            await asyncio.Event().wait()

    async def stop():
        frames.clear()
        await hass.services.async_call(const.DOMAIN, "stop_all", {"device_id": device_id}, blocking=True)

    client.write_gatt_char.side_effect = write
    try:
        device_id = await register_service_target(hass, entry)
        with virtual_time(FakeClock()):
            with pytest.raises(BedCommandTimedOutError):
                await hold_back_up(hass, device_id)
            assert frames == [PLAIN_UP] + [PLAIN_NEUTRAL] * 11
            # The proxy may pass off the key's late answer as the first neutral's.
            await stop()
            assert frames == [PLAIN_NEUTRAL] * 2
            silent.add(PLAIN_NEUTRAL)
            with pytest.raises(BedNotConnectedError) as error:
                await stop()
            assert error.value.translation_key == "bed_stop_unconfirmed"
            assert frames == [PLAIN_NEUTRAL] * 11
        # Moving again takes a new link, where every answer is the right one.
        assert controller.requires_connection_reset
        frames.clear()
        coordinator.cancel_command.clear()
        with pytest.raises(BedNotConnectedError):
            await controller.hold_control("back_up", 500)
        assert PLAIN_UP not in frames
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("proxy_error", [False, True])
async def test_a_late_answer_to_the_key_confirms_no_release(hass, proxy_error):
    from aioesphomeapi.core import TimeoutAPIError
    from bleak.exc import BleakError
    from bleak_esphome.backend.client import ESPHomeClient

    client = client_for(plain=True, css=False)
    entry, coordinator, controller = await bind(hass, client)
    if proxy_error:
        client._backend = MagicMock(spec=ESPHomeClient)
    neutrals = 0

    async def write(_char, data, **_kwargs):
        nonlocal neutrals
        neutrals += data == PLAIN_NEUTRAL
        if data == PLAIN_UP and proxy_error:
            raise BleakError("no answer") from TimeoutAPIError()
        if data == PLAIN_UP or neutrals > 1:
            await asyncio.Event().wait()

    client.write_gatt_char.side_effect = write
    try:
        device_id = await register_service_target(hass, entry)
        with virtual_time(FakeClock()), pytest.raises(HomeAssistantError):
            await hold_back_up(hass, device_id)
        assert neutrals == 11
        # One answer came, and it was the key's. The release is still owed.
        assert controller._link.release_pending
    finally:
        await coordinator.async_shutdown()


async def test_failed_information_read_never_opens_the_key_writer(hass):
    from bleak.exc import BleakError

    from custom_components.adjustable_bed.coordinator_connection import _ConnectSession

    client = client_for(css=False)
    entry = entry_for(hass, {const.CONF_BED_TYPE: BED_TYPE})
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._client = client
    controller = await create_controller(coordinator, BED_TYPE, "auto", client)
    coordinator._controller = controller
    client.read_gatt_char.side_effect = BleakError("Device Information read rejected")
    try:
        with pytest.raises(BleakError):
            await controller.async_on_connect(
                _ConnectSession(coordinator, client, {}, coordinator.connection_generation)
            )
        with pytest.raises(BedNotConnectedError):
            await controller.hold_control("back_up", 180)
        client.write_gatt_char.assert_not_awaited()
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("replacement", [False, True])
async def test_cancelled_movement_releases_only_the_original_link(hass, replacement):
    client, other = client_for(plain=False, css=False), client_for(plain=True, css=False)
    _, coordinator, controller = await bind(hass, client)
    cancelled = asyncio.Event()

    async def on_write(char, data, **kwargs):
        if data == bytes.fromhex("e5fe160000000105"):
            cancelled.set()
            if replacement:
                client.is_connected = False
                controller.on_disconnect()
                coordinator._client = other
            coordinator.cancel_command.set()

    client.write_gatt_char.side_effect = on_write
    try:
        with virtual_time(FakeClock()):
            if replacement:
                with pytest.raises(BedNotConnectedError):
                    await controller.hold_control("back_up", 500)
            else:
                await controller.hold_control("back_up", 500)
        assert cancelled.is_set()
        assert [call.args[1].hex() for call in client.write_gatt_char.await_args_list] == [
            "e5fe160000000105", *([] if replacement else ["e5fe160000000006"] * 11),
        ]
        other.write_gatt_char.assert_not_awaited()
    finally:
        await coordinator.async_shutdown()
