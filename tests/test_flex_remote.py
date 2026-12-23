"""Signed Flex Remote vectors and registered Home Assistant controls."""

from __future__ import annotations

import asyncio
import json
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from aioesphomeapi.api_pb2 import BluetoothGATTWriteResponse  # ty: ignore[missing-module-member]
from aioesphomeapi.core import BluetoothGATTAPIError
from aioesphomeapi.model import BluetoothGATTError, BluetoothProxyFeature
from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
from bleak.exc import BleakError, BleakGATTProtocolError
from bleak_esphome.backend.client import ESPHomeClient
from dbus_fast import MessageType
from homeassistant.components.button import DATA_COMPONENT as BUTTON_COMPONENT
from homeassistant.components.cover import DOMAIN as COVER_DOMAIN
from homeassistant.config_entries import SOURCE_RECONFIGURE, ConfigEntryState
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component

from custom_components.adjustable_bed import config_flow, const, coordinator_connection
from custom_components.adjustable_bed.adapter import AdapterSelectionResult
from custom_components.adjustable_bed.address_lock import async_get_connect_lock
from custom_components.adjustable_bed.beds.flex_remote.controller import (
    AIRELOOM_OUTLET_ON,
    AireloomRemoteController,
    FlexRemoteController,
)
from custom_components.adjustable_bed.bluetooth_transport import TransportClass, client_source
from custom_components.adjustable_bed.codec.okin_nframe import parse_flex_range, parse_flex_status
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.coordinator_connection import _ConnectSession
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedCommandFailedError, BedNotConnectedError
from custom_components.adjustable_bed.execution import HOLD_CEILING_MS
from custom_components.adjustable_bed.profiles import flex_remote as app
from custom_components.adjustable_bed.services import async_register_services
from custom_components.adjustable_bed.state_keys import UNDER_BED_LIGHTS_ON
from tests.form_helpers import NEW_BED_ROUTES, form_fields, start_new_bed
from tests.hold_lease_wire import virtual_clock
from tests.test_config_flow import _fresh_gate
from tests.test_detection import _make_service_info
from tests.test_dynasty_base_a_esphome import _Proxy
from tests.test_okin_family_flow import ADDRESS, entry_for, finish_check
from tests.test_vibradorm_family_flow import bluetooth_patches

VECTORS = json.loads(Path(__file__).with_name("fixtures").joinpath("flex_remote_vectors.json").read_text())
FLEX = const.BED_TYPE_FLEX_REMOTE
AIRELOOM = const.BED_TYPE_AIRELOOM_REMOTE
AIRELOOM_LED_VECTORS = json.loads(
    Path(__file__).with_name("fixtures").joinpath("aireloom_led_vectors.json").read_text()
)


def vector(control, k1):
    return bytes.fromhex(VECTORS["keys"][control][2 if k1 else 1])


@pytest.mark.parametrize("k1", [False, True])
def test_sealed_key_and_feedback_vectors(k1):
    operands = {**app.MOVEMENT, **app.ACCESSORIES, "release": 0}
    assert set(operands) == VECTORS["keys"].keys()
    for key, (mask, k0, plain) in VECTORS["keys"].items():
        assert operands[key] == mask
        assert app.key_frame(mask, k1=k1) == bytes.fromhex(plain if k1 else k0)
    for prior, key, pressed, k0, plain in VECTORS["combined"]:
        changed = prior | key if pressed else prior & ~key
        assert app.key_frame(changed, k1=k1) == bytes.fromhex(plain if k1 else k0)
    for previous, k0, plain, expected in VECTORS["feedback"]:
        update = parse_flex_status(bytes.fromhex(plain if k1 else k0), previous, k1=k1)
        assert (None if update is None else (update.mask, update.status)) == (
            tuple(expected) if expected is not None else None
        )


def test_sealed_css_vectors():
    assert app.CSS_RANGE_REQUEST.hex() == VECTORS["css_request"]
    for raw, expected in VECTORS["css_feedback"]:
        assert parse_flex_range(bytes.fromhex(raw)) == expected


@pytest.mark.parametrize(("k1", "raw", "previous", "expected", "status"), AIRELOOM_LED_VECTORS)
def test_aireloom_led_vectors(k1, raw, previous, expected, status):
    update = parse_flex_status(bytes.fromhex(raw), previous, k1=k1)
    assert update is not None
    assert (update.mask, update.status) == (expected, status)


def test_aireloom_css_vectors():
    assert app.CSS_RANGE_REQUEST.hex() == "0102"
    assert parse_flex_range(bytes.fromhex("0103f4")) == -12


def characteristic(uuid, handle, *props):
    descriptors = [SimpleNamespace(uuid=app.CCCD)] if "notify" in props else []
    return SimpleNamespace(uuid=uuid, handle=handle, properties=list(props), descriptors=descriptors)


class Receiver:
    """Fake an isolated peer with exact characteristic instances."""

    def __init__(self, *, k1=False, css=True):
        self.events = []
        self.callbacks = {}
        self.writer = characteristic(app.KEY_WRITE, 2, "write-without-response" if k1 else "write")
        self.notifier = characteristic(app.KEY_NOTIFY, 3, "notify")
        self.marker = characteristic(app.K1_MARKER, 4)
        self.css_write = characteristic(app.CSS_WRITE, 6, "write" if k1 else "write-without-response")
        self.css_notify = characteristic(app.CSS_NOTIFY, 7, "notify")
        key_roles = [self.writer, self.notifier] + ([self.marker] if k1 else [])
        self.key_service = SimpleNamespace(uuid=app.KEY_SERVICE, characteristics=key_roles)
        self.css_service = SimpleNamespace(uuid=app.CSS_SERVICE, characteristics=[self.css_write, self.css_notify])
        self.info = [
            characteristic(uuid, handle, "read")
            for handle, uuid in enumerate(app.INFO_ROLES, start=10)
        ]
        self.info_service = SimpleNamespace(uuid=const.DEVICE_INFO_SERVICE_UUID, characteristics=self.info)
        self.client = SimpleNamespace(
            address=ADDRESS, is_connected=True,
            services=[self.key_service, *([self.css_service] if css else []), self.info_service],
            start_notify=AsyncMock(side_effect=self.subscribe), stop_notify=AsyncMock(),
            read_gatt_char=AsyncMock(side_effect=self.read), write_gatt_char=AsyncMock(side_effect=self.write),
            disconnect=AsyncMock(side_effect=self.disconnect),
        )

    async def subscribe(self, char, callback):
        self.events.append(("subscribe", char))
        self.callbacks[char.handle] = callback

    async def read(self, char):
        self.events.append(("read", char))
        return b"Receiver"

    async def write(self, char, data, *, response):
        self.events.append(("write", char, bytes(data), response))

    async def disconnect(self):
        self.client.is_connected = False

    def emit(self, char, frame):
        self.callbacks[char.handle](char, bytearray.fromhex(frame))

    @property
    def frames(self):
        return [event[2] for event in self.events if event[:2] == ("write", self.writer)]


async def attach(hass, receiver, bed_type=FLEX):
    entry = entry_for(hass, {const.CONF_BED_TYPE: bed_type, const.CONF_CONNECTION_MODE: "always"})
    coordinator = AdjustableBedCoordinator(hass, entry)
    coordinator._client = receiver.client
    controller = await create_controller(coordinator, bed_type, "auto", receiver.client)
    assert isinstance(controller, FlexRemoteController)
    coordinator._controller = controller
    session = _ConnectSession(coordinator, receiver.client, {}, coordinator.connection_generation)
    return entry, coordinator, controller, session


@pytest.mark.parametrize("route", NEW_BED_ROUTES)
@pytest.mark.parametrize(
    ("bed_type", "label"), [(FLEX, "Flex Remote app"), (AIRELOOM, "Aireloom Remote")],
)
async def test_explicit_app_setup_for_shared_service(hass, route, bed_type, label):
    info = _make_service_info(name="Okin receiver", address=ADDRESS, service_uuids=[app.KEY_SERVICE])
    result = detect_bed_type_detailed(info)
    assert result.bed_type != bed_type and bed_type not in result.ambiguous_types

    flow = AdjustableBedConfigFlow()
    flow.hass, flow.context = hass, {}
    flow._discovery_info = info
    flow._async_transport_note = AsyncMock(return_value="")
    picker = await flow.async_step_select_app()
    validator = form_fields(picker["data_schema"])[const.CONF_BED_TYPE]
    assert validator(label) == bed_type
    form = await start_new_bed(flow, route, bed_type, address=ADDRESS)
    assert form["step_id"] == "finish_settings"
    assert flow._manual_data[const.CONF_BED_TYPE] == bed_type
    assert not {
        const.CONF_PROTOCOL_VARIANT, const.CONF_MOTOR_COUNT, const.CONF_HAS_MASSAGE, const.CONF_HAS_LIGHT,
    }.intersection(form_fields(form["data_schema"]))


@pytest.mark.parametrize(("k1", "css"), [(False, False), (False, True), (True, True)])
async def test_exact_setup_order_and_notifications(hass, k1, css):
    receiver = Receiver(k1=k1, css=css)
    # Another service with the marker never selects K1.
    if not k1:
        receiver.client.services.append(SimpleNamespace(uuid="other", characteristics=[receiver.marker]))
    _, coordinator, controller, session = await attach(hass, receiver)
    try:
        await controller.async_on_connect(session)
        expected = [("subscribe", receiver.notifier)]
        if css:
            expected[:0] = [
                ("subscribe", receiver.css_notify),
                ("write", receiver.css_write, b"\x01\x02", k1),
            ]
            receiver.emit(receiver.css_notify, "0103fe")
            assert controller.protocol_diagnostics["css_range_raw"] == -2
        expected += [("read", char) for char in [receiver.info[0], *receiver.info]]
        assert receiver.events == expected
        receiver.emit(receiver.notifier, "0306020200" if k1 else "e4fe06020200")
        assert controller.protocol_diagnostics["app_indicators"] == {
            "light": True, "lock": False, "outlet": True,
        }
        assert "serial" not in controller.protocol_diagnostics["device_information"]
        assert controller.protocol_diagnostics["wire_mode"] == ("K1" if k1 else "K0")
        await controller.stop_notify()
        receiver.emit(receiver.notifier, "0306020200" if k1 else "e4fe06020200")
        assert "app_indicators" not in controller.protocol_diagnostics
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("k1", [False, True])
async def test_aireloom_publishes_current_light_and_outlet_indicators(hass, k1):
    receiver = Receiver(k1=k1)
    if k1:
        receiver.writer.properties.append("write")
    _, coordinator, controller, session = await attach(hass, receiver, AIRELOOM)
    assert isinstance(controller, AireloomRemoteController)
    try:
        await controller.async_on_connect(session)
        with (
            patch("custom_components.adjustable_bed.beds.base.LIGHT_REPORT_WAIT_SECONDS", 0),
            pytest.raises(ServiceValidationError) as error,
        ):
            await controller.set_outlet(True)
        assert error.value.translation_key == "aireloom_outlet_state_unknown"
        receiver.emit(receiver.notifier, "0306000200" if k1 else "e4fe06000200")
        assert coordinator.controller_state.get(AIRELOOM_OUTLET_ON) is True
        assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is None
        assert controller.protocol_diagnostics["app_indicators"] == {"outlet": True}
        receiver.emit(receiver.notifier, "0308020000" if k1 else "e4fe08020000")
        assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is None
        receiver.emit(receiver.notifier, "060b020200020200" if k1 else "e7fe0b020200020200")
        assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is True
        assert coordinator.controller_state.get(AIRELOOM_OUTLET_ON) is True
        await controller.set_outlet(True)
        await controller.lights_on()
        assert not receiver.frames
        with virtual_clock():
            await controller.set_outlet(False)
        assert receiver.frames[0] == vector("outlet", k1)
        assert all(event[-1] is True for event in receiver.events if event[:2] == ("write", receiver.writer))
        # A snapshot that carries only the status byte still replaces every indicator.
        receiver.emit(receiver.notifier, "010ba500" if k1 else "e2fe0ba5")
        assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is False
        assert coordinator.controller_state.get(AIRELOOM_OUTLET_ON) is False
        await controller.stop_notify()
        assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is None
        assert coordinator.controller_state.get(AIRELOOM_OUTLET_ON) is None
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("k1", [False, True])
async def test_first_outlet_press_after_reconnect_waits_for_the_indicator_report(hass, k1):
    receiver = Receiver(k1=k1)
    if k1:
        receiver.writer.properties.append("write")
    _, coordinator, controller, session = await attach(hass, receiver, AIRELOOM)
    assert isinstance(controller, AireloomRemoteController)
    try:
        await controller.async_on_connect(session)
        with virtual_clock():
            pressed = asyncio.create_task(controller.set_outlet(False))
            for _ in range(5):
                await asyncio.sleep(0)
            assert not pressed.done()
            assert not receiver.frames
            receiver.emit(receiver.notifier, "0306000200" if k1 else "e4fe06000200")  # Outlet on.
            async with asyncio.timeout(1):
                await pressed
        assert receiver.frames[0] == vector("outlet", k1)
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("bad_role", ["peer", "service", "write", "notify", "cccd", "marker"])
async def test_incomplete_key_binding_cannot_write(hass, bad_role):
    receiver = Receiver()
    _, coordinator, controller, session = await attach(hass, receiver)
    if bad_role == "peer":
        receiver.client.address = "AA:BB:CC:DD:EE:00"
    elif bad_role == "service":
        receiver.key_service.uuid = "other"
    elif bad_role == "write":
        receiver.writer.properties += ["write-without-response"]
    elif bad_role == "notify":
        receiver.notifier.properties = ["indicate"]
    elif bad_role == "cccd":
        receiver.notifier.descriptors = []
    elif bad_role == "marker":
        receiver.key_service.characteristics += [receiver.marker, characteristic(app.K1_MARKER, 19)]
    try:
        with pytest.raises(BedNotConnectedError):
            await controller.async_on_connect(session)
        with pytest.raises(BedNotConnectedError):
            await controller.hold_control("back_up", 180)
        assert receiver.events == []
    finally:
        await coordinator.async_shutdown()


async def test_failed_subscription_does_not_admit_a_key_write(hass):
    receiver = Receiver(css=False)
    receiver.client.start_notify.side_effect = BleakError("CCCD write failed")
    _, coordinator, controller, session = await attach(hass, receiver)
    try:
        with pytest.raises(BleakError):
            await controller.async_on_connect(session)
        with pytest.raises(BedNotConnectedError):
            await controller.hold_control("back_up", 180)
        receiver.client.write_gatt_char.assert_not_awaited()
    finally:
        await coordinator.async_shutdown()


async def test_partial_css_cannot_write_to_a_different_service(hass):
    receiver = Receiver()
    receiver.css_service.characteristics.remove(receiver.css_write)
    receiver.info_service.characteristics.append(receiver.css_write)
    _, coordinator, controller, session = await attach(hass, receiver)
    try:
        await controller.async_on_connect(session)
        assert receiver.events[0] == ("subscribe", receiver.notifier)
        receiver.client.write_gatt_char.assert_not_awaited()
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("k1", [False, True])
async def test_registered_ha_button_cover_and_hold(hass, k1):
    receiver = Receiver(k1=k1)
    entry, coordinator, controller, session = await attach(hass, receiver)
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator
    entry.mock_state(hass, ConfigEntryState.LOADED)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(const.DOMAIN, ADDRESS)},
    )
    await async_register_services(hass)
    assert await async_setup_component(hass, "button", {})
    assert await async_setup_component(hass, COVER_DOMAIN, {})
    try:
        await controller.async_on_connect(session)
        coordinator._link_ready = True
        assert await hass.data[BUTTON_COMPONENT].async_setup_entry(entry)
        assert await hass.data[COVER_DOMAIN].async_setup_entry(entry)
        buttons = {entity.unique_id: entity for entity in hass.data[BUTTON_COMPONENT].entities}
        assert coordinator.entity_unique_id("preset_flat") not in buttons
        assert set(controller.held_control_options) == set(app.MOVEMENT)
        with virtual_clock():
            release = vector("release", k1)
            for action in ("outlet", "light", "lock"):
                await hass.services.async_call(
                    "button", "press", {"entity_id": buttons[coordinator.entity_unique_id(f"flex_{action}")].entity_id}, blocking=True,
                )
                assert receiver.frames == [vector(action, k1)] * 2 + [release] * 11
                receiver.events.clear()
            back = next(entity for entity in hass.data[COVER_DOMAIN].entities if entity.entity_description.key == "back")
            await hass.services.async_call(
                COVER_DOMAIN, "open_cover", {"entity_id": back.entity_id}, blocking=True,
            )
            assert receiver.frames == [vector("back_up", k1)] * 3 + [release] * 11
            receiver.events.clear()
            await hass.services.async_call(
                const.DOMAIN, "hold_control", {
                    "device_id": [device.id], "control": "combined_down", "duration": 0.23,
                }, blocking=True,
            )
            assert receiver.frames == [vector("combined_down", k1)] * 4 + [release] * 11
            assert all(event[-1] is not k1 for event in receiver.events if event[0] == "write")
            receiver.events.clear()
            with pytest.raises(ServiceValidationError):
                await hass.services.async_call(
                    const.DOMAIN, "hold_control", {
                        "device_id": [device.id], "control": "lock", "duration": 0.23,
                    }, blocking=True,
                )
            assert receiver.frames == []
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("end", ["cancel_before_refresh", "cancel_after_refresh", "replace"])
async def test_original_link_zero_tail_and_refresh_cadence(hass, end):
    receiver, replacement = Receiver(css=False), Receiver(k1=True, css=False)
    _, coordinator, controller, session = await attach(hass, receiver)
    writes = []

    async def write(char, data, *, response):
        await receiver.write(char, data, response=response)
        writes.append((round(clock.now * 1000), data))
        if len(writes) == 1 and end == "cancel_before_refresh":
            coordinator.cancel_command.set()
        elif len(writes) == 3 and end == "replace":
            coordinator._client = replacement.client

    try:
        await controller.async_on_connect(session)
        receiver.client.write_gatt_char.side_effect = write
        with virtual_clock() as clock:
            task = asyncio.create_task(controller.hold_control("legs_down", 5000))
            if end == "replace":
                with pytest.raises(BedNotConnectedError):
                    await task
                assert [t for t, _ in writes] == [0, 0, 90]
                assert receiver.frames == [vector("legs_down", False)] * 3
                replacement.client.write_gatt_char.assert_not_awaited()
            elif end == "cancel_before_refresh":
                await task
                assert [t for t, _ in writes] == [0, 0, *range(0, 901, 90)]
                assert receiver.frames == [vector("legs_down", False)] + [vector("release", False)] * 12
            else:
                await asyncio.sleep(120 / 1000)
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
                assert [t for t, _ in writes] == [0, 0, 90, 120, *range(180, 991, 90)]
                assert receiver.frames == [vector("legs_down", False)] * 3 + [vector("release", False)] * 11
    finally:
        await coordinator.async_shutdown()


async def test_hold_ceiling_and_release_tail_after_a_rejected_zero(hass):
    receiver = Receiver(css=False)
    _, coordinator, controller, session = await attach(hass, receiver)
    idle = vector("release", False)
    idle_at = []

    async def write(char, data, *, response):
        await receiver.write(char, data, response=response)
        if data == idle:
            idle_at.append(round(clock.now * 1000))
            if len(idle_at) == 1:
                raise BleakError("First zero rejected")

    try:
        await controller.async_on_connect(session)
        receiver.client.write_gatt_char.side_effect = write
        with virtual_clock() as clock:
            with pytest.raises(ServiceValidationError):
                await controller.hold_control("back_up", HOLD_CEILING_MS + 1)
            assert receiver.frames == []
            await controller.hold_control("back_up", HOLD_CEILING_MS)
            assert idle_at[0] == HOLD_CEILING_MS
            assert len(idle_at) == 11
            assert receiver.frames[-11:] == [idle] * 11
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize(
    ("bed_type", "label", "invalid_role"),
    [(FLEX, "Flex Remote app", role) for role in (None, "peer", "write", "cccd")]
    + [(AIRELOOM, "Aireloom Remote", role) for role in (None, "write")],
)
async def test_public_setup_verifies_and_saves_only_exact_roles(
    hass, enable_custom_integrations, bed_type, label, invalid_role,
):
    receiver = Receiver()
    if invalid_role == "peer":
        receiver.client.address = "AA:BB:CC:DD:EE:00"
    elif invalid_role == "write":
        receiver.key_service.characteristics.remove(receiver.writer)
        receiver.css_service.characteristics.append(receiver.writer)
    elif invalid_role == "cccd":
        receiver.notifier.descriptors = []
    with ExitStack() as stack:
        establish = bluetooth_patches(stack, receiver.client)
        receiver.client._connected_scanner = SimpleNamespace(source=config_flow.client_source(receiver.client))
        manager = hass.config_entries.flow
        result = await manager.async_init(const.DOMAIN, context={"source": "user"})
        flow_id = result["flow_id"]
        result = await manager.async_configure(flow_id, {CONF_ADDRESS: "select_by_app"})
        result = await manager.async_configure(flow_id, {const.CONF_BED_TYPE: label})
        assert result["step_id"] == "manual_entry"
        result = await manager.async_configure(flow_id, {CONF_ADDRESS: ADDRESS})
        assert result["step_id"] == "finish_settings"
        result = await manager.async_configure(flow_id, {CONF_NAME: "Flex bed"})
        result = await finish_check(hass, result)
        assert result["step_id"] == "verify_connection"
        assert establish.await_args.kwargs["use_services_cache"] is False
        assert not receiver.events
        if invalid_role is None:
            result = await manager.async_configure(flow_id, {})
            assert result["type"] == FlowResultType.CREATE_ENTRY
            assert result["data"][const.CONF_BED_TYPE] == bed_type
        else:
            assert "needs a writable key channel" in result["description_placeholders"]["capabilities"]
            with pytest.raises(InvalidData):
                await manager.async_configure(flow_id, {"action": "finish"})
            assert not hass.config_entries.async_entries(const.DOMAIN)
            manager.async_abort(flow_id)



@pytest.mark.parametrize("error", [BleakGATTProtocolError(3), TimeoutError()])
async def test_css_setup_continues_only_after_a_definite_write_rejection(hass, error):
    receiver = Receiver()
    _, coordinator, controller, session = await attach(hass, receiver)
    receiver.client.write_gatt_char.side_effect = error
    try:
        if isinstance(error, TimeoutError):
            with pytest.raises(TimeoutError):
                await controller.async_on_connect(session)
            assert receiver.callbacks.keys() == {receiver.css_notify.handle}
        else:
            await controller.async_on_connect(session)
            assert receiver.callbacks.keys() == {receiver.css_notify.handle, receiver.notifier.handle}
            await controller.async_validate_linked_readiness()
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("matching_handle", [True, False])
async def test_proxy_css_requires_a_rejection_for_its_exact_handle(hass, matching_handle):
    receiver = Receiver(k1=True)
    proxy_address = int(ADDRESS.replace(":", ""), 16)
    backend = Mock(spec=ESPHomeClient, _source="proxy", _address_as_int=proxy_address, _client=object())
    backend.is_connected = True
    receiver.client._backend = backend
    _, coordinator, controller, session = await attach(hass, receiver)

    async def write(char, data, *, response):
        await receiver.write(char, data, response=response)
        rejected = receiver.css_write if matching_handle else receiver.writer
        error = BluetoothGATTError.from_dict({"address": proxy_address, "handle": rejected.handle, "error": 3})
        raise BleakError("ATT write rejected") from BluetoothGATTAPIError(error)

    async def disconnect():
        backend.is_connected = False
        await receiver.disconnect()

    receiver.client.write_gatt_char.side_effect = write
    backend.disconnect = AsyncMock(side_effect=disconnect)
    lock = async_get_connect_lock(hass, ADDRESS)
    try:
        if matching_handle:
            await controller.async_on_connect(session)
            assert receiver.callbacks.keys() == {receiver.css_notify.handle, receiver.notifier.handle}
            assert not lock.proxy_disconnect_pending
        else:
            with pytest.raises(BleakError):
                await controller.async_on_connect(session)
            assert receiver.callbacks.keys() == {receiver.css_notify.handle}
            assert lock.proxy_disconnect_pending
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("k1", [False, True])
@pytest.mark.parametrize("service", ["timed_move", "hold_control", "leased_hold"])
@pytest.mark.parametrize("bed_type", [FLEX, AIRELOOM])
async def test_registered_concurrent_controls_release_only_the_ending_key(hass, k1, service, bed_type):
    receiver = Receiver(k1=k1, css=False)
    entry, coordinator, controller, session = await attach(hass, receiver, bed_type)
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator
    entry.mock_state(hass, ConfigEntryState.LOADED)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(const.DOMAIN, ADDRESS)},
    )
    await async_register_services(hass)
    await controller.async_on_connect(session)
    coordinator._link_ready = True
    back = vector("back_up", k1)
    legs = vector("legs_up", k1)
    chord = bytes.fromhex(VECTORS["combined"][0][4 if k1 else 3])
    idle = vector("release", k1)

    async def move(motor, duration_ms):
        data = {"device_id": [device.id]}
        if service == "timed_move":
            data.update(motor=motor, direction="up", duration_ms=duration_ms)
        else:
            data.update(control=f"{motor}_up", duration=duration_ms / 1000)
        actual_service = service
        if service == "leased_hold":
            actual_service = "hold_control"
            data.update(duration=0.7, hold_owner=motor, hold_generation=1)
        await hass.services.async_call(const.DOMAIN, actual_service, data, blocking=True)

    async def release(motor):
        await hass.services.async_call(
            const.DOMAIN, "stop_all",
            {"device_id": [device.id], "hold_owner": motor, "hold_generation": 1},
            blocking=True,
        )

    try:
        with virtual_clock():
            first = asyncio.create_task(move("back", 300))
            await asyncio.sleep(0.12)
            second = asyncio.create_task(move("legs", 400))
            if service == "leased_hold":
                await asyncio.sleep(0.12)
                await release("back")
            await first
            assert not second.done()
            if service == "leased_hold":
                await asyncio.sleep(0.12)
                await release("legs")
            await second
            frames = receiver.frames
            start_chord = frames.index(chord)
            end_chord = max(i for i, data in enumerate(frames) if data == chord)
            assert set(frames[:start_chord]) == {back}
            assert set(frames[start_chord:end_chord + 1]) == {chord}
            assert set(frames[end_chord + 1:-11]) == {legs}
            assert frames[-11:] == [idle] * 11
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize(("late_at", "stop_at"), [(1.2, None), (None, 0.18), (None, 0.85), (None, 2.1)])
async def test_proxy_keeps_late_response_with_its_movement_or_fences_handle(hass, late_at, stop_at):
    receiver = Receiver(css=False)
    proxy = _Proxy()
    proxy.address = proxy.backend._address_as_int = int(ADDRESS.replace(":", ""), 16)
    backend = Mock(spec=ESPHomeClient, **vars(proxy.backend), _source="proxy", is_connected=True)

    async def disconnect():
        backend.is_connected = False
        await receiver.disconnect()

    backend.disconnect = AsyncMock(side_effect=disconnect)
    receiver.client._backend = backend
    entry, coordinator, controller, session = await attach(hass, receiver)
    await controller.async_on_connect(session)
    coordinator._link_ready = True
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator
    entry.mock_state(hass, ConfigEntryState.LOADED)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(const.DOMAIN, ADDRESS)},
    )
    await async_register_services(hass)
    past_movement_ack = []
    idle = vector("release", False)

    def reply():
        packet = BluetoothGATTWriteResponse(address=proxy.address, handle=receiver.writer.handle)
        proxy.connection.process_packet(83, packet.SerializeToString())

    async def write(char, data, *, response):
        await receiver.write(char, data, response=response)
        if past_movement_ack:
            asyncio.get_running_loop().call_soon(reply)
        await ESPHomeClient.write_gatt_char(proxy.backend, char, data, response)

    receiver.client.write_gatt_char.side_effect = write

    async def late_movement_ack():
        await asyncio.sleep(late_at)
        past_movement_ack.extend(receiver.frames)
        reply()

    try:
        with virtual_clock():
            signal = asyncio.create_task(late_movement_ack()) if late_at else None
            if signal is not None:
                try:
                    await controller.hold_control("back_up", 180)
                finally:
                    await signal
                assert past_movement_ack == [vector("back_up", False)]
                assert receiver.frames[1:] == [idle] * 12
            else:
                hold = asyncio.create_task(hass.services.async_call(const.DOMAIN, "hold_control", {
                    "device_id": [device.id], "control": "back_up", "duration": 0.7,
                    "hold_owner": "card-back", "hold_generation": 1,
                }, blocking=True))
                await asyncio.sleep(stop_at)
                stop = asyncio.create_task(hass.services.async_call(const.DOMAIN, "stop_all", {
                    "device_id": [device.id], "hold_owner": "card-back", "hold_generation": 1,
                }, blocking=True))
                if stop_at < 2:
                    await asyncio.sleep(0.02)
                    assert not stop.done(), "The scoped STOP must join the original settled operation"
                with pytest.raises(BedNotConnectedError) as failure:
                    await stop
                assert failure.value.translation_key == "bed_stop_unconfirmed"
                with pytest.raises(BedNotConnectedError) as failure:
                    await hold
                assert failure.value.translation_key == "bed_stop_unconfirmed"
                with pytest.raises(BedNotConnectedError) as failure:
                    await hass.services.async_call(const.DOMAIN, "stop_all", {
                        "device_id": [device.id],
                    }, blocking=True)
                assert failure.value.translation_key == "bed_stop_unconfirmed"
                # The hold's release and the later STOP both went out on this link.
                sent = [vector("back_up", False)] + [idle] * 24
                assert receiver.frames == sent
                with pytest.raises(BedNotConnectedError):
                    await controller.hold_control("back_up", 90)
                assert receiver.frames == sent
                lock = async_get_connect_lock(hass, ADDRESS)
                assert lock.proxy_disconnect_pending

                # A fresh controller on the same peer cannot clear an unresolved
                # old proxy by changing its response mode or characteristic handle.
                replacement = Receiver(k1=True, css=False)
                coord2 = AdjustableBedCoordinator(hass, coordinator.entry)
                coord2._client = replacement.client
                next_controller = await create_controller(coord2, FLEX, "auto", replacement.client)
                coord2._controller = next_controller
                next_session = _ConnectSession(coord2, replacement.client, {}, coord2.connection_generation)
                with pytest.raises(BedNotConnectedError):
                    await next_controller.async_on_connect(next_session)
                replacement.client.write_gatt_char.assert_not_awaited()

                await lock.async_confirm_proxy_disconnect()
                backend.disconnect.assert_awaited_once()
                with pytest.raises(BedNotConnectedError) as failure:
                    await next_controller.async_on_connect(next_session)
                assert failure.value.translation_key == "bed_stop_unconfirmed"
                replacement.client.write_gatt_char.assert_not_awaited()

                replacement.writer.properties = ["write"]
                await next_controller.async_on_connect(next_session)
                assert replacement.frames == [vector("release", True)]
                await next_controller.hold_control("back_up", 90)
                assert replacement.frames[1:3] == [vector("back_up", True)] * 2
                await coord2.async_shutdown()
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("acknowledge_first_zero", [False, True], ids=["all_rejected", "repeat_lost"])
@pytest.mark.parametrize(("control", "stop_at"), [("back_up", 0.85), ("combined_up", 0.85), ("combined_up", 2.1)])
async def test_scoped_stop_reports_original_zero_result(hass, acknowledge_first_zero, control, stop_at):
    receiver = Receiver(css=False)
    address_int = int(ADDRESS.replace(":", ""), 16)
    backend = Mock(
        spec=ESPHomeClient, _client=object(), _source="proxy",
        _address_as_int=address_int, is_connected=True,
    )

    async def disconnect():
        backend.is_connected = False
        await receiver.disconnect()

    backend.disconnect = AsyncMock(side_effect=disconnect)
    receiver.client._backend = backend
    entry, coordinator, controller, session = await attach(hass, receiver)
    await controller.async_on_connect(session)
    coordinator._link_ready = True
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator
    entry.mock_state(hass, ConfigEntryState.LOADED)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(const.DOMAIN, ADDRESS)},
    )
    await async_register_services(hass)
    idle = vector("release", False)
    zero_count = 0

    async def write(char, data, *, response):
        nonlocal zero_count
        await receiver.write(char, data, response=response)
        if data != idle:
            return
        zero_count += 1
        if acknowledge_first_zero:
            if zero_count > 1:
                await asyncio.Event().wait()
            return
        error = BluetoothGATTError.from_dict({
            "address": address_int, "handle": receiver.writer.handle, "error": 3,
        })
        raise BleakError("ATT write rejected") from BluetoothGATTAPIError(error)

    receiver.client.write_gatt_char.side_effect = write
    lease = {"device_id": [device.id], "hold_owner": "card", "hold_generation": 1}
    try:
        with virtual_clock():
            hold = asyncio.create_task(hass.services.async_call(const.DOMAIN, "hold_control", {
                **lease, "control": control, "duration": 0.7,
            }, blocking=True))
            await asyncio.sleep(stop_at)
            cleanup_pending = not hold.done()
            assert cleanup_pending is (stop_at == 0.85 or acknowledge_first_zero)
            stop = asyncio.create_task(hass.services.async_call(
                const.DOMAIN, "stop_all", lease, blocking=True,
            ))
            await asyncio.sleep(0.02)
            if cleanup_pending:
                assert not stop.done()
            hold_result, stop_result = await asyncio.gather(hold, stop, return_exceptions=True)
            assert isinstance(hold_result, BedNotConnectedError)
            assert hold_result.translation_key == "bed_stop_unconfirmed"
            if acknowledge_first_zero:
                assert stop_result is None
                assert async_get_connect_lock(hass, ADDRESS).proxy_disconnect_pending
                # The lost repeat does not hold back the rest of the release.
                assert zero_count == 11
                await hass.services.async_call(const.DOMAIN, "stop_all", lease, blocking=True)
            else:
                assert isinstance(stop_result, BedNotConnectedError)
                assert stop_result.translation_key == "bed_stop_unconfirmed"
                assert zero_count == 11
                assert not async_get_connect_lock(hass, ADDRESS).proxy_disconnect_pending
                with pytest.raises(BedNotConnectedError) as failure:
                    await hass.services.async_call(const.DOMAIN, "stop_all", lease, blocking=True)
                assert failure.value.translation_key == "bed_stop_unconfirmed"
            first_zero = receiver.frames.index(idle)
            assert set(receiver.frames[:first_zero]) == {vector(control, False)}
            assert receiver.frames[first_zero:] == [idle] * zero_count

            if control == "combined_up" and stop_at == 2.1 and not acknowledge_first_zero:
                # Recover on the same receiver, then start a new generation.
                # Its success cannot rewrite the old scoped STOP receipt.
                receiver.client.write_gatt_char.side_effect = receiver.write
                await hass.services.async_call(
                    const.DOMAIN, "stop_all", {"device_id": [device.id]}, blocking=True,
                )
                receiver.events.clear()
                renewed = {**lease, "hold_generation": 2}
                new_hold = asyncio.create_task(hass.services.async_call(const.DOMAIN, "hold_control", {
                    **renewed, "control": control, "duration": 0.7,
                }, blocking=True))
                await asyncio.sleep(0.15)
                before_old_stop = receiver.frames
                assert before_old_stop and set(before_old_stop) == {vector(control, False)}
                with pytest.raises(BedNotConnectedError) as failure:
                    await hass.services.async_call(const.DOMAIN, "stop_all", lease, blocking=True)
                assert failure.value.translation_key == "bed_stop_unconfirmed"
                assert receiver.frames == before_old_stop
                assert not new_hold.done()

                await hass.services.async_call(const.DOMAIN, "stop_all", renewed, blocking=True)
                await new_hold
                assert receiver.frames == before_old_stop + [idle] * 11
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("reject_zeros", [False, True], ids=["accepted", "all_rejected"])
async def test_scoped_stop_waits_for_neutral_when_survivor_expires_in_write_lane(hass, reject_zeros):
    receiver = Receiver(css=False)
    entry, coordinator, controller, session = await attach(hass, receiver)
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator
    entry.mock_state(hass, ConfigEntryState.LOADED)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(const.DOMAIN, ADDRESS)},
    )
    await async_register_services(hass)
    await controller.async_on_connect(session)
    coordinator._link_ready = True
    legs, idle = (vector(control, False) for control in ("legs_up", "release"))
    chord = bytes.fromhex(VECTORS["combined"][0][3])
    reduced_mask = asyncio.Event()
    first_zero = asyncio.Event()
    finish_zero = asyncio.Event()
    write_mask = controller._write_stream_mask

    async def observe_mask(stream, members, *, refresh):
        if not refresh:
            assert tuple(member.motor for member in members) == ("legs",)
            reduced_mask.set()
        return await write_mask(stream, members, refresh=refresh)

    async def write(char, data, *, response):
        await receiver.write(char, data, response=response)
        if data == idle:
            first_zero.set()
            await finish_zero.wait()
            if reject_zeros:
                raise BleakError("Neutral rejected")

    receiver.client.write_gatt_char.side_effect = write

    def call(service, owner, **data):
        return hass.services.async_call(const.DOMAIN, service, {
            "device_id": [device.id], "hold_owner": owner, "hold_generation": 1, **data,
        }, blocking=True)

    try:
        with virtual_clock(), patch.object(controller, "_write_stream_mask", observe_mask):
            back_hold = asyncio.create_task(call("hold_control", "back", control="back_up", duration=0.7))
            await asyncio.sleep(0.3)
            legs_hold = asyncio.create_task(call("hold_control", "legs", control="legs_up", duration=0.7))
            await asyncio.sleep(0.12)
            assert receiver.frames[-1] == chord
            async with controller._ble_lock:
                stop = asyncio.create_task(call("stop_all", "back"))
                await asyncio.wait_for(reduced_mask.wait(), timeout=0.1)
                await asyncio.sleep(0.6)  # Legs expires while its reduced mask waits for the lane.
                assert not stop.done()
                assert receiver.frames[-1] == chord
            await asyncio.wait_for(first_zero.wait(), timeout=0.1)
            legs_stop = asyncio.create_task(call("stop_all", "legs"))
            try:
                await asyncio.sleep(0.02)
                both_pending = not stop.done() and not legs_stop.done()
            finally:
                finish_zero.set()
                results = await asyncio.gather(
                    back_hold, legs_hold, stop, legs_stop, return_exceptions=True,
                )
            assert both_pending
            assert legs not in receiver.frames
            assert receiver.frames[-11:] == [idle] * 11
            if reject_zeros:
                for result in results:
                    assert isinstance(result, BedNotConnectedError)
                    assert result.translation_key == "bed_stop_unconfirmed"
            else:
                assert results == [None] * 4
    finally:
        finish_zero.set()
        await coordinator.async_shutdown()


@pytest.mark.parametrize("outcome", ["accepted", "rejected", "expired_in_lane", "stopped_in_lane"])
async def test_scoped_stop_waits_for_new_survivor_after_combined_write(hass, outcome):
    receiver = Receiver(css=False)
    entry, coordinator, controller, session = await attach(hass, receiver)
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator
    entry.mock_state(hass, ConfigEntryState.LOADED)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(const.DOMAIN, ADDRESS)},
    )
    await async_register_services(hass)
    await controller.async_on_connect(session)
    coordinator._link_ready = True
    back, legs, idle = (vector(control, False) for control in ("back_up", "legs_up", "release"))
    chord = bytes.fromhex(VECTORS["combined"][0][3])
    submitted = {frame: asyncio.Event() for frame in (chord, legs, idle)}
    reply = {frame: asyncio.Event() for frame in submitted}

    async def write(char, data, *, response):
        await receiver.write(char, data, response=response)
        if data in submitted:
            submitted[data].set()
            await reply[data].wait()
        if outcome == "rejected" and data in (legs, idle):
            raise BleakError("New survivor rejected" if data == legs else "Neutral rejected")

    receiver.client.write_gatt_char.side_effect = write

    def call(service, owner, generation=1, **data):
        return asyncio.create_task(hass.services.async_call(const.DOMAIN, service, {
            "device_id": [device.id], "hold_owner": owner, "hold_generation": generation, **data,
        }, blocking=True))

    try:
        with virtual_clock():
            back_hold = call("hold_control", "back", control="back_up", duration=1.5)
            await asyncio.sleep(0.12)
            old_legs = call("hold_control", "legs", control="legs_up", duration=0.2)
            tasks = [back_hold, old_legs]
            try:
                await asyncio.wait_for(submitted[chord].wait(), timeout=0.1)
                await asyncio.sleep(0.22)  # Original Legs expires while the chord write settles.
                new_legs = call("hold_control", "legs", 2, control="legs_up", duration=0.7)
                tasks.append(new_legs)
                await asyncio.sleep(0.02)
                back_stop = call("stop_all", "back")
                tasks.append(back_stop)
                await asyncio.sleep(0.02)
                assert not back_stop.done()
                assert set(receiver.frames[:-1]) == {back}
                assert receiver.frames[-1] == chord

                reply[chord].set()
                if outcome.endswith("_in_lane"):
                    async with controller._ble_lock:
                        await asyncio.sleep(0.02)
                        assert not back_stop.done()
                        if outcome == "stopped_in_lane":
                            tasks.append(call("stop_all", "legs", 2))
                            await asyncio.sleep(0.02)
                        else:
                            await asyncio.sleep(0.7)
                        assert receiver.frames[-1] == chord
                else:
                    await asyncio.wait_for(submitted[legs].wait(), timeout=0.1)
                    await asyncio.sleep(0.02)
                    assert not back_stop.done()
                    assert receiver.frames[-2:] == [chord, legs]
                    reply[legs].set()

                if outcome == "accepted":
                    await asyncio.wait_for(asyncio.shield(back_stop), timeout=0.1)
                    await asyncio.sleep(0.12)
                    assert not new_legs.done()
                    assert not submitted[idle].is_set()
                    assert receiver.frames[-2:] == [legs, legs]
                    tasks.append(call("stop_all", "legs", 2))

                await asyncio.wait_for(submitted[idle].wait(), timeout=0.1)
                await asyncio.sleep(0.02)
                if outcome != "accepted":
                    assert not back_stop.done()
                reply[idle].set()

                results = await asyncio.gather(*tasks, return_exceptions=True)
                if outcome == "rejected":
                    for result in results[:3]:
                        assert isinstance(result, BedCommandFailedError)
                        assert str(result.__cause__) == "New survivor rejected"
                    assert isinstance(results[3], BedNotConnectedError)
                    assert results[3].translation_key == "bed_stop_unconfirmed"
                    with pytest.raises(BedNotConnectedError) as failure:
                        await call("stop_all", "back")
                    assert failure.value.translation_key == "bed_stop_unconfirmed"
                else:
                    assert results == [None] * len(tasks)
                chord_end = receiver.frames.index(chord) + 1
                assert set(receiver.frames[chord_end:-11]) == (
                    set() if outcome.endswith("_in_lane") else {legs}
                )
                assert receiver.frames[-11:] == [idle] * 11
            finally:
                for event in reply.values():
                    event.set()
                await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize("expired", [False, True], ids=["active", "expired"])
@pytest.mark.parametrize(
    "fallback", ["all_rejected", "ack_then_timeout", "replaced_link", "replaced_bluez_link"],
)
async def test_scoped_stop_waits_for_neutral_after_rejected_survivor(hass, expired, fallback):
    receiver, replacement = Receiver(css=False), Receiver(k1=True, css=False)
    address_int = int(ADDRESS.replace(":", ""), 16)
    native = fallback == "replaced_bluez_link"
    replaced = native or fallback == "replaced_link"
    if not native:
        receiver.client._backend = Mock(
            spec=ESPHomeClient, _client=object(), _source="proxy",
            _address_as_int=address_int, is_connected=True,
        )
    entry, coordinator, controller, session = await attach(hass, receiver)
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = coordinator
    entry.mock_state(hass, ConfigEntryState.LOADED)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(const.DOMAIN, ADDRESS)},
    )
    await async_register_services(hass)
    await controller.async_on_connect(session)
    coordinator._link_ready = True
    back, legs, idle = (vector(control, False) for control in ("back_up", "legs_up", "release"))
    chord = bytes.fromhex(VECTORS["combined"][0][3])
    first_zero = asyncio.Event()
    finish_zero = asyncio.Event()
    zero_writes = 0

    async def write(char, data, *, response):
        nonlocal zero_writes
        await receiver.write(char, data, response=response)
        if data == idle:
            zero_writes += 1
            if zero_writes == 1:
                first_zero.set()
                await finish_zero.wait()
            if replaced:
                return  # The old ACK arrives after the connection changes.
            if fallback == "ack_then_timeout":
                if zero_writes > 1:
                    await asyncio.Event().wait()
                return
        elif data != legs:
            return
        error = BluetoothGATTError.from_dict({
            "address": address_int, "handle": receiver.writer.handle, "error": 3,
        })
        reason = "Survivor rejected" if data == legs else "Neutral rejected"
        raise BleakError(reason) from BluetoothGATTAPIError(error)

    if native:
        async def bus_call(message):
            await write(receiver.writer, bytes(message.body[0]), response=True)
            return SimpleNamespace(error_name=None, message_type=MessageType.METHOD_RETURN)

        receiver.writer.obj = ("/org/bluez/hci0/dev_AA_BB_CC_DD_EE_FF/char0002",)
        receiver.client._backend = Mock(
            spec=BleakClientBlueZDBus, _bus=SimpleNamespace(call=AsyncMock(side_effect=bus_call)),
        )
    else:
        receiver.client.write_gatt_char.side_effect = write
    back_lease = {"device_id": [device.id], "hold_owner": "back", "hold_generation": 1}
    legs_lease = {**back_lease, "hold_owner": "legs"}

    def call(service, lease, **data):
        return hass.services.async_call(const.DOMAIN, service, {**lease, **data}, blocking=True)

    try:
        with virtual_clock():
            hold_back = asyncio.create_task(call("hold_control", back_lease, control="back_up", duration=0.7))
            await asyncio.sleep(0.3)
            hold_legs = asyncio.create_task(call("hold_control", legs_lease, control="legs_up", duration=0.7))
            await asyncio.sleep(0.12)
            assert receiver.frames and receiver.frames[-1] == chord
            if expired:
                # Back expires on its own while Legs is still held.
                await asyncio.wait_for(first_zero.wait(), timeout=0.35)
            stop = asyncio.create_task(call("stop_all", back_lease))
            await asyncio.wait_for(first_zero.wait(), timeout=0.1)
            try:
                await asyncio.sleep(0.02)
                assert not stop.done()
                assert not hold_back.done()
                assert not hold_legs.done()
                chord_start = receiver.frames.index(chord)
                assert receiver.frames[:chord_start] and set(receiver.frames[:chord_start]) == {back}
                assert set(receiver.frames[chord_start:-2]) == {chord}
                assert receiver.frames[-2:] == [legs, idle]
                if replaced:
                    coordinator._client = replacement.client
            finally:
                finish_zero.set()
                left, right, stopped = await asyncio.gather(
                    hold_back, hold_legs, stop, return_exceptions=True,
                )

            for result in (left, right):
                assert isinstance(result, BedCommandFailedError)
                assert str(result.__cause__) == "Survivor rejected"
            lock = async_get_connect_lock(hass, ADDRESS)
            assert lock.proxy_disconnect_pending is (not native and fallback != "all_rejected")
            if fallback == "ack_then_timeout":
                assert stopped is None
                assert zero_writes == 11
                await call("stop_all", back_lease)
            else:
                assert isinstance(stopped, BedNotConnectedError)
                assert stopped.translation_key == "bed_stop_unconfirmed"
                assert zero_writes == (1 if replaced else 11)
                with pytest.raises(BedNotConnectedError) as failure:
                    await call("stop_all", back_lease)
                assert failure.value.translation_key == "bed_stop_unconfirmed"
            assert receiver.frames[receiver.frames.index(legs) + 1:] == [idle] * zero_writes
            replacement.client.write_gatt_char.assert_not_awaited()
    finally:
        await coordinator.async_shutdown()


@pytest.mark.parametrize(
    ("bed_type", "phase"), [(FLEX, "setup"), (FLEX, "reconfigure"), (FLEX, "runtime"), (AIRELOOM, "runtime")],
)
@pytest.mark.parametrize("route", [
    "refreshed", "uncached", "clearing_unsupported", "initial_peer", "initial_source",
    "fresh_peer", "fresh_source", "fresh_missing_cccd", "native_reroute",
])
async def test_public_flex_paths_qualify_only_the_fresh_proxy(
    hass, monkeypatch, enable_custom_integrations, mock_coordinator_connected,
    mock_establish_connection, bed_type, phase, route,
):
    source = "selected-proxy"
    evidence, device = _fresh_gate(source, -54, TransportClass.PROXY)
    device.address, device.name = ADDRESS, "Flex bed"
    old, fresh = Receiver(css=False), Receiver(k1=True, css=False)
    flags = BluetoothProxyFeature.REMOTE_CACHING | BluetoothProxyFeature.CACHE_CLEARING
    if route == "uncached":
        flags = BluetoothProxyFeature(0)
    elif route == "clearing_unsupported":
        flags = BluetoothProxyFeature.REMOTE_CACHING
    for selector, receiver in (("initial", old), ("fresh", fresh)):
        connected_source = "other-proxy" if route == f"{selector}_source" else source
        receiver.client._connected_scanner = SimpleNamespace(source=connected_source)
        receiver.client._backend = Mock(spec=ESPHomeClient, _feature_flags=flags.value)
        receiver.client.clear_cache = AsyncMock(return_value=True)
        if route == f"{selector}_peer":
            receiver.client.address = "AA:BB:CC:DD:EE:00"
    if route == "fresh_missing_cccd":
        fresh.notifier.descriptors.clear()
    if route == "native_reroute":
        old.client._backend = object()
        old.client._connected_scanner.source = "hci0"

    def path_for_source(_hass, actual_source, **_kwargs):
        if actual_source == "hci0":
            return replace(evidence.path, source=actual_source, transport=TransportClass.LOCAL)
        return replace(evidence.path, source=actual_source)

    accepted = route in {"refreshed", "uncached"}
    reconnect = route in {"refreshed", "fresh_peer", "fresh_source", "fresh_missing_cccd"}
    connects = (old.client, fresh.client) if reconnect else (old.client,)
    if phase == "runtime":
        entry = entry_for(hass, {const.CONF_BED_TYPE: bed_type})
        coordinator = AdjustableBedCoordinator(hass, entry)
        coordinator._max_retries = 1
        connection = mock_establish_connection
        connection.side_effect = connects
        monkeypatch.setattr(coordinator_connection, "async_check_advertisement", lambda *_a, **_k: evidence)
        monkeypatch.setattr(coordinator_connection, "async_path_for_source", path_for_source)
        monkeypatch.setattr(coordinator_connection, "select_adapter", AsyncMock(
            return_value=AdapterSelectionResult(device, source, -54, True, [source]),
        ))
        monkeypatch.setattr(coordinator_connection, "discover_services", AsyncMock())
        try:
            with virtual_clock():
                assert await coordinator.async_connect() is accepted
            if accepted:
                ready = fresh if reconnect else old
                assert ready.events[0] == ("subscribe", ready.notifier)
                assert coordinator.controller.protocol_diagnostics["wire_mode"] == (
                    "K1" if reconnect else "K0"
                )
        finally:
            await coordinator.async_shutdown()
    else:
        manager = hass.config_entries.flow
        with ExitStack() as stack:
            connection = bluetooth_patches(stack, old.client)
            connection.side_effect = connects
            stack.enter_context(patch.object(config_flow, "client_source", client_source))
            stack.enter_context(patch.object(config_flow, "async_path_for_source", path_for_source))
            stack.enter_context(patch.object(config_flow, "async_wait_for_advertisement", AsyncMock(
                return_value=(evidence, device),
            )))
            stack.enter_context(patch.object(
                config_flow, "async_gate_connection", return_value=(evidence, device),
            ))
            if phase == "setup":
                result = await manager.async_init(const.DOMAIN, context={"source": "user"})
                flow_id = result["flow_id"]
                await manager.async_configure(flow_id, {CONF_ADDRESS: "select_by_app"})
                await manager.async_configure(flow_id, {const.CONF_BED_TYPE: "Flex Remote app"})
                await manager.async_configure(flow_id, {CONF_ADDRESS: ADDRESS})
                result = await manager.async_configure(flow_id, {CONF_NAME: "Flex bed"})
                result = await finish_check(hass, result)
                assert result["step_id"] == "verify_connection"
                if accepted:
                    result = await manager.async_configure(flow_id, {})
                    assert result["type"] == FlowResultType.CREATE_ENTRY
                    assert result["data"][const.CONF_BED_TYPE] == FLEX
                else:
                    assert result["data_schema"].schema["action"].config["options"] == ["retry", "change_app"]
                    with pytest.raises(InvalidData):
                        await manager.async_configure(flow_id, {"action": "finish"})
                    assert not hass.config_entries.async_entries(const.DOMAIN)
                    manager.async_abort(flow_id)
            else:
                entry = entry_for(hass, {const.CONF_BED_TYPE: const.BED_TYPE_DIAGNOSTIC})
                result = await manager.async_init(
                    const.DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id},
                )
                result = await manager.async_configure(
                    result["flow_id"], {const.CONF_BED_TYPE: "Flex Remote app"},
                )
                result = await finish_check(hass, result)
                if accepted:
                    assert result["step_id"] == "migration_confirm"
                    result = await manager.async_configure(result["flow_id"], {"action": "apply"})
                    assert result["reason"] == "migration_applied"
                    assert entry.data[const.CONF_BED_TYPE] == FLEX
                else:
                    assert result["step_id"] == "migration_check_failed"
                    assert entry.data[const.CONF_BED_TYPE] == const.BED_TYPE_DIAGNOSTIC
                    manager.async_abort(result["flow_id"])
    assert old.client.clear_cache.await_count == int(reconnect)
    assert fresh.client.clear_cache.await_count == 0
    assert connection.await_count == len(connects)
    assert all(call.kwargs["use_services_cache"] is False for call in connection.await_args_list)
    if phase != "runtime" or route != "uncached":
        assert old.events == []
    if phase != "runtime" or not accepted:
        assert fresh.events == []
