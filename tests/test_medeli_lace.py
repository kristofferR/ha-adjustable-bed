"""Setup, entity routes and command lifetimes for both iPhone apps."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import voluptuous as vol
from aioesphomeapi import APIVersion, DeviceInfo
from aioesphomeapi.api_pb2 import BluetoothGATTWriteResponse  # ty: ignore[missing-module-member]
from aioesphomeapi.core import APIConnectionError
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_esphome.backend.client import ESPHomeClient, ESPHomeClientData
from bleak_esphome.backend.device import ESPHomeBluetoothDevice
from homeassistant.const import CONF_ADDRESS, CONF_DEVICE_ID, CONF_NAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import const
from custom_components.adjustable_bed.address_lock import async_get_connect_lock
from custom_components.adjustable_bed.beds.medeli_lace.controller import (
    LEG_LEVEL,
    MODE,
    REPORT_ACTIVE,
    SNORE_TOTAL,
)
from custom_components.adjustable_bed.beds.medeli_lace.link import probe_layout, resolve_roles
from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner
from custom_components.adjustable_bed.bluetooth_transport import TransportClass
from custom_components.adjustable_bed.codec.medeli_lace import Group, key
from custom_components.adjustable_bed.config_flow import AdjustableBedConfigFlow
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed, detect_new_bed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.pairing import get_child
from custom_components.adjustable_bed.profile_migration import reconfigure_context
from custom_components.adjustable_bed.profiles import medeli_lace as app
from custom_components.adjustable_bed.runtime_data import entry_runtime
from scripts.wire_beds.medeli_lace import NOTIFY, WRITER, Bed, reply
from tests.test_config_flow import (
    _advance_progress,
    _past_app_question,
    _patch_gate,
    _typed_address,
    _vindo_probe_client,
)
from tests.test_detection import _make_service_info
from tests.test_dynasty_base_a_esphome import _Proxy
from tests.test_medeli_lace_vectors import LACE, MEDELI, key_frames
from tests.test_paired_receiver_questions import LEFT, RIGHT, pair_entry

ADDRESS = "AA:BB:CC:DD:EE:7A"
MEDELI_TYPE, LACE_TYPE = const.BED_TYPE_MEDELI, const.BED_TYPE_LACE_SMART_BED
DOMAIN = const.DOMAIN
LAYOUTS = [(route, motors) for route in (MEDELI_TYPE, LACE_TYPE) for motors in (2, 3)]


def char(uuid, handle, *properties):
    return SimpleNamespace(uuid=uuid, handle=handle, properties=properties, descriptors=[])


class Link:
    def __init__(
        self,
        route: str,
        motors: int,
        on_disconnect: Callable | None = None,
        *,
        address: str = ADDRESS,
    ):
        self.model = Bed(route, motors)
        self.address = address
        self.is_connected = True
        self.mtu_size = 185
        self.notify = char(NOTIFY, 2, "notify")
        self.writer = char(WRITER, 3, "write", "write-without-response")
        self.services = [
            SimpleNamespace(
                handle=1,
                uuid="first_service",
                characteristics=[char("old", 1, "write", "notify"), self.notify],
            ),
            SimpleNamespace(
                handle=2,
                uuid="second_service",
                characteristics=[self.writer, char("indicate", 4, "indicate")],
            ),
        ]
        self.on_disconnect = on_disconnect
        self.receiver = None
        self.writes: list[tuple[bytes, bool]] = []
        self.sent = asyncio.Event()
        self.ignore_echo = False
        self.notify_errors = 0
        self.subscriptions = 0

    async def start_notify(self, target, receive):
        self.subscriptions += 1
        if self.notify_errors:
            self.notify_errors -= 1
            raise BleakError("Subscription refused")
        assert target is self.notify
        self.receiver = receive

    async def stop_notify(self, target):
        assert target is self.notify
        self.receiver = None

    async def write_gatt_char(self, target, data, response):
        assert target is self.writer and self.is_connected
        assert ("write" if response else "write-without-response") in target.properties
        self.writes.append((bytes(data), response))
        self.sent.set()
        group = int.from_bytes(data[8:10], "big")
        if group != 1 or not self.ignore_echo:
            self.model.respond("write", WRITER, bytes(data), 0, self.publish)

    def publish(self, uuid: str, frame: bytes) -> None:
        assert uuid == NOTIFY
        if self.receiver is not None:
            self.receiver(self.notify, bytearray(frame))

    async def disconnect(self):
        self.is_connected = False
        if self.on_disconnect is not None:
            self.on_disconnect(self)

    @property
    def keys(self):
        return [frame for frame, _ in self.writes if frame[8:10] == b"\x00\x01"]

    @property
    def groups(self):
        return [int.from_bytes(frame[8:10], "big") for frame, _ in self.writes]


class ProxyLink(Link):
    def __init__(
        self,
        route: str,
        motors: int,
        disconnect: AsyncMock,
        *,
        source: str = "esphome-proxy",
        address: str = ADDRESS,
    ):
        self._backend = ESPHomeClient(
            BLEDevice(address, "Bed", {"source": source, "address_type": 0}),
            client_data=ESPHomeClientData(
                bluetooth_device=ESPHomeBluetoothDevice(source, "00:00:00:00:00:01"),
                client=SimpleNamespace(bluetooth_device_disconnect=disconnect),
                device_info=DeviceInfo(),
                api_version=APIVersion(1, 10),
                title="Test proxy",
                scanner=None,
            ),
        )
        self._backend._bluetooth_device.ble_connections_free = 1
        super().__init__(route, motors, address=address)

    @property
    def is_connected(self) -> bool:
        return self._backend.is_connected

    @is_connected.setter
    def is_connected(self, value: bool) -> None:
        self._backend._is_connected = value

    async def disconnect(self):
        await self._backend.disconnect()


def entity(hass, domain, key):
    if domain in {"number", "switch", "sensor"}:
        key = f"controller_{domain}_{key}"
    found = er.async_get(hass).async_get_entity_id(domain, DOMAIN, f"{ADDRESS}_{key}")
    assert found is not None, (domain, key)
    return found


async def act(hass, domain, action, key, **data):
    await hass.services.async_call(
        domain,
        action,
        {"entity_id": entity(hass, domain, key), **data},
        blocking=True,
    )


class Receivers(list[Link]):
    layout: tuple[str, int] = (MEDELI_TYPE, 2)


@pytest.fixture
def receiver(mock_coordinator_connected, monkeypatch):
    links = Receivers()

    def connect(_cls, device, _name, disconnected_callback=None, **_kwargs):
        route, motors = links.layout
        link = Link(route, motors, disconnected_callback)
        links.append(link)
        return link

    links.layout = (MEDELI_TYPE, 2)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.coordinator_connection.establish_connection",
        AsyncMock(side_effect=connect),
    )
    return links


async def setup(hass, route, motors, receiver):
    receiver.layout = (route, motors)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Bed",
        unique_id=ADDRESS,
        data={
            CONF_ADDRESS: ADDRESS,
            CONF_NAME: "Bed",
            const.CONF_BED_TYPE: route,
            const.CONF_MOTOR_COUNT: motors,
            const.CONF_DISABLE_ANGLE_SENSING: True,
            const.CONF_HAS_MASSAGE: True,
            const.CONF_CONNECTION_MODE: "idle",
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    runtime = entry_runtime(hass, entry.entry_id)
    assert await runtime.async_ensure_connected()
    assert receiver
    return entry, runtime, receiver[-1]


@pytest.mark.parametrize(
    ("name", "apps"),
    [
        ("Model m-D l -- 2 M", {MEDELI_TYPE}),
        ("MDL-3M", {MEDELI_TYPE}),
        ("LS-2M", {LACE_TYPE}),
        ("Demo LS-3M-TW", {LACE_TYPE}),
        ("ai-Thinker", {MEDELI_TYPE, LACE_TYPE, "heka"}),
    ],
)
def test_name_candidates_are_independent_of_motor_layout(name, apps):
    result = detect_bed_type_detailed(_make_service_info(name=name))
    assert {result.bed_type, *(result.ambiguous_types or [])} == apps
    assert result.confidence < 0.7


def test_medeli_prefers_packet_name_and_lace_uses_platform_name():
    info = _make_service_info(name="LS-2M")
    info.advertisement.local_name = "MDL-3M"
    result = detect_bed_type_detailed(info)
    assert {result.bed_type, *(result.ambiguous_types or [])} == {MEDELI_TYPE, LACE_TYPE}


@pytest.mark.parametrize("detect", [detect_bed_type_detailed, detect_new_bed])
def test_ai_thinker_keeps_heka_as_primary(detect):
    result = detect(_make_service_info(name="ai-Thinker"))
    assert result.bed_type == const.BED_TYPE_HEKA
    assert {MEDELI_TYPE, LACE_TYPE} <= set(result.ambiguous_types or ())


async def select_setup_app(hass, route):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    flow = result["flow_id"]
    await hass.config_entries.flow.async_configure(flow, {CONF_ADDRESS: "select_by_app"})
    return await hass.config_entries.flow.async_configure(flow, {const.CONF_BED_TYPE: route})


@pytest.mark.parametrize(("route", "motors"), LAYOUTS)
async def test_setup_saves_motor_query_and_releases_link(
    hass, enable_custom_integrations, route, motors
):
    link = Link(route, motors)
    result = await select_setup_app(hass, route)
    flow = result["flow_id"]
    with (
        patch.object(AdjustableBedConfigFlow, "_verification_possible", return_value=False),
        _patch_gate("hci0", -55),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=link)),
        patch(
            "custom_components.adjustable_bed.config_flow.discover_services",
            AsyncMock(return_value=True),
        ),
    ):
        result = await _typed_address(hass, result, ADDRESS, {})
        result = await _advance_progress(hass, result)
        assert result["step_id"] == "verify_connection", result
        assert not link.is_connected and link.groups == [4]
        result = await hass.config_entries.flow.async_configure(flow, {})
    assert result["type"] == FlowResultType.CREATE_ENTRY, result
    assert result["data"][const.CONF_MOTOR_COUNT] == motors


@pytest.mark.parametrize("route", [MEDELI_TYPE, LACE_TYPE])
@pytest.mark.parametrize("fails_with_error", [False, True])
async def test_setup_retries_release_before_connecting_again(
    hass,
    enable_custom_integrations,
    route,
    fails_with_error,
):
    first, replacement = Link(route, 3), Link(route, 3)
    disconnect = first.disconnect
    first.disconnect = AsyncMock(
        side_effect=BleakError("Disconnect refused") if fails_with_error else None
    )
    result = await select_setup_app(hass, route)
    flow = result["flow_id"]

    async def connect(*args, **kwargs):
        if connector.await_count == 1:
            return first
        assert not first.is_connected
        return replacement

    connector = AsyncMock(side_effect=connect)
    with (
        _patch_gate("hci0", -55),
        patch("bleak_retry_connector.establish_connection", connector),
        patch(
            "custom_components.adjustable_bed.config_flow.discover_services",
            AsyncMock(return_value=True),
        ),
    ):
        result = await _advance_progress(hass, await _typed_address(hass, result, ADDRESS, {}))
        assert result["step_id"] == "verify_connection"
        assert result["data_schema"]({}) == {"action": "retry"}
        assert first.is_connected and first.groups == [4]
        assert async_get_connect_lock(hass, ADDRESS).retained_setup_client is first
        assert not hass.config_entries.async_entries(DOMAIN)

        # The next probe can connect only after its predecessor actually closes.
        first.disconnect = disconnect
        result = await _advance_progress(
            hass,
            await hass.config_entries.flow.async_configure(flow, {"action": "retry"}),
        )
        assert result["step_id"] == "verify_connection"
        assert async_get_connect_lock(hass, ADDRESS).retained_setup_client is None
        assert not replacement.is_connected and replacement.groups == [4]
        result = await hass.config_entries.flow.async_configure(flow, {})
    assert result["type"] == FlowResultType.CREATE_ENTRY, result
    assert result["data"][const.CONF_MOTOR_COUNT] == 3


@pytest.mark.parametrize(("route", "motors"), LAYOUTS)
async def test_setup_reserves_proxy_until_disconnect_confirmed(
    hass,
    enable_custom_integrations,
    route,
    motors,
):
    refuse_disconnect = AsyncMock(side_effect=APIConnectionError("No disconnect reply"))
    next_disconnect = AsyncMock()
    first, replacement = (
        ProxyLink(route, motors, refuse_disconnect),
        ProxyLink(route, motors, next_disconnect),
    )
    address_lock = async_get_connect_lock(hass, ADDRESS)
    result = await select_setup_app(hass, route)
    flow = result["flow_id"]

    async def connect(*args, **kwargs):
        if connector.await_count == 1:
            return first
        assert refuse_disconnect.await_count == 3
        assert not address_lock.proxy_disconnect_pending
        return replacement

    connector = AsyncMock(side_effect=connect)
    with (
        _patch_gate("esphome-proxy", -55, TransportClass.PROXY),
        patch("bleak_retry_connector.establish_connection", connector),
        patch(
            "custom_components.adjustable_bed.config_flow.discover_services",
            AsyncMock(return_value=True),
        ),
    ):
        result = await _advance_progress(hass, await _typed_address(hass, result, ADDRESS, {}))
        assert result["step_id"] == "verify_connection"
        assert not first.is_connected and first.groups == [4]
        assert address_lock.proxy_disconnect_pending
        assert address_lock.retained_setup_client is None
        with pytest.raises(vol.Invalid):
            result["data_schema"]({"action": "change_app"})
        with pytest.raises(ConnectionError, match="proxy has not confirmed disconnection"):
            await address_lock.acquire()
        with patch(
            "custom_components.adjustable_bed.config_flow.async_wait_for_advertisement",
            side_effect=AssertionError(
                "Retry must release the link before looking for an advertisement"
            ),
        ):
            result = await _advance_progress(
                hass,
                await hass.config_entries.flow.async_configure(flow, {"action": "retry"}),
            )
        assert result["type"] == FlowResultType.FORM
        assert result["data_schema"]({}) == {"action": "retry"}
        assert address_lock.proxy_disconnect_pending
        assert not hass.config_entries.async_entries(DOMAIN)
        connector.assert_awaited_once()
        assert refuse_disconnect.await_count == 2

        refuse_disconnect.side_effect = None
        result = await _advance_progress(
            hass,
            await hass.config_entries.flow.async_configure(flow, {"action": "retry"}),
        )
        assert result["step_id"] == "verify_connection"
        assert not replacement.is_connected and replacement.groups == [4]
        next_disconnect.assert_awaited_once()
        assert not address_lock.proxy_disconnect_pending
        result = await hass.config_entries.flow.async_configure(flow, {})
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"][const.CONF_MOTOR_COUNT] == motors


@pytest.mark.parametrize("proxy", [False, True])
async def test_reconfigure_retries_teardown_before_reserving_transport(
    hass,
    enable_custom_integrations,
    proxy,
):
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Bed",
        unique_id=ADDRESS,
        version=5,
        data={CONF_ADDRESS: ADDRESS, const.CONF_BED_TYPE: MEDELI_TYPE, const.CONF_MOTOR_COUNT: 2},
    )
    entry.add_to_hass(hass)
    lock = async_get_connect_lock(hass, ADDRESS)
    if proxy:
        release = None
        disconnect = AsyncMock(side_effect=APIConnectionError("No disconnect reply"))
        first, second = ProxyLink(LACE_TYPE, 3, disconnect), ProxyLink(LACE_TYPE, 3, AsyncMock())
        connector = AsyncMock(side_effect=[first, second])
    else:
        # An abandoned flow left this client with the address lock. This
        # flow's operation guard has no client of its own to release.
        first, second = Link(LACE_TYPE, 3), Link(LACE_TYPE, 3)
        release = first.disconnect
        disconnect = AsyncMock(side_effect=BleakError("Still connected"))
        first.disconnect = disconnect
        lock.retain_setup_client(first)
        connector = AsyncMock(return_value=second)
    flows = hass.config_entries.flow

    with (
        _patch_gate("esphome-proxy", -55, TransportClass.PROXY) if proxy else _patch_gate("hci0", -55),
        patch("bleak_retry_connector.establish_connection", connector),
        patch(
            "custom_components.adjustable_bed.config_flow.discover_services",
            AsyncMock(return_value=True),
        ),
    ):
        result = await flows.async_init(DOMAIN, context=reconfigure_context(entry))
        flow = result["flow_id"]
        result = await _advance_progress(
            hass, await flows.async_configure(flow, {const.CONF_BED_TYPE: LACE_TYPE})
        )
        assert result["step_id"] == "migration_check_failed"
        assert entry.data[const.CONF_BED_TYPE] == MEDELI_TYPE
        if proxy:
            assert not first.is_connected and lock.proxy_disconnect_pending
        else:
            connector.assert_not_awaited()
            disconnect.assert_awaited_once()
            assert lock.retained_setup_client is first
        disconnect.side_effect = release
        result = await _advance_progress(
            hass, await flows.async_configure(flow, {"action": "retry"})
        )
        assert result["step_id"] == "migration_confirm"
        assert lock.retained_setup_client is None and not lock.proxy_disconnect_pending
        assert entry.data[const.CONF_MOTOR_COUNT] == 2
        result = await flows.async_configure(flow, {"action": "apply"})
    assert result["reason"] == "migration_applied"
    assert entry.data[const.CONF_BED_TYPE] == LACE_TYPE
    assert entry.data[const.CONF_MOTOR_COUNT] == 3


async def test_reconfigure_waits_for_loaded_proxys_disconnect(hass, receiver, monkeypatch):
    disconnect_a = AsyncMock(side_effect=APIConnectionError("Proxy A lost its disconnect reply"))
    original = ProxyLink(MEDELI_TYPE, 2, disconnect_a, source="proxy-a")
    next_link = ProxyLink(LACE_TYPE, 3, AsyncMock(), source="proxy-b")
    receiver.append(original)
    runtime_connect = AsyncMock(return_value=original)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.coordinator_connection.establish_connection",
        runtime_connect,
    )
    entry, runtime, _ = await setup(hass, MEDELI_TYPE, 2, receiver)
    assert runtime.is_connected and original.is_connected
    lock = async_get_connect_lock(hass, ADDRESS)

    async def connect_to_b(*args, **kwargs):
        assert disconnect_a.await_count == 2 and not lock.proxy_disconnect_pending
        return next_link

    probe = AsyncMock(side_effect=connect_to_b)
    flows = hass.config_entries.flow
    with (
        _patch_gate("proxy-b", -55, TransportClass.PROXY),
        patch("bleak_retry_connector.establish_connection", probe),
        patch(
            "custom_components.adjustable_bed.config_flow.discover_services",
            AsyncMock(return_value=True),
        ),
    ):
        result = await flows.async_init(DOMAIN, context=reconfigure_context(entry))
        flow = result["flow_id"]
        result = await _advance_progress(
            hass,
            await flows.async_configure(flow, {const.CONF_BED_TYPE: LACE_TYPE}),
        )
        assert result["step_id"] == "migration_check_failed"
        probe.assert_not_awaited()
        assert not original.is_connected and lock.proxy_disconnect_pending
        assert entry.data[const.CONF_BED_TYPE] == MEDELI_TYPE

        disconnect_a.side_effect = None
        result = await _advance_progress(
            hass, await flows.async_configure(flow, {"action": "retry"})
        )
        assert result["step_id"] == "migration_confirm"
        probe.assert_awaited_once()
        runtime_connect.return_value = Link(LACE_TYPE, 3)
        result = await flows.async_configure(flow, {"action": "apply"})
        await hass.async_block_till_done()

    assert result["reason"] == "migration_applied"
    assert entry.data[const.CONF_BED_TYPE] == LACE_TYPE
    assert entry.data[const.CONF_MOTOR_COUNT] == 3
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("mode", ["direct", "paired", "offline", "ordinary", "ordinary_race"])
async def test_switch_from_medeli_to_vindo_waits_for_original_proxy(
    hass,
    receiver,
    mock_async_ble_device_from_address,
    monkeypatch,
    mode,
):
    paired = mode == "paired"
    ordinary = mode in ("ordinary", "ordinary_race")
    address = LEFT if paired else ADDRESS
    started = asyncio.Event()
    drop_reply = asyncio.Event()

    async def lose_reply(_peer):
        if mode == "ordinary_race" and disconnect_a.await_count == 1:
            original._backend._async_ble_device_disconnected()
            started.set()
            await drop_reply.wait()
        raise APIConnectionError("Proxy A did not confirm disconnect")

    disconnect_a = AsyncMock(side_effect=lose_reply)
    original = ProxyLink(MEDELI_TYPE, 2, disconnect_a, source="proxy-a", address=address)
    other = Link(MEDELI_TYPE, 2, address=RIGHT)
    links = {address: original, RIGHT: other}
    mock_async_ble_device_from_address.side_effect = lambda _hass, address, *args, **kwargs: (
        BLEDevice(address, "Bed", {"source": "local"})
    )

    async def connect_saved(_cls, device, _name, disconnected_callback=None, **kwargs):
        link = links[device.address]
        link.on_disconnect = disconnected_callback
        if link is original and disconnected_callback is not None:
            original._backend.set_disconnected_callback(lambda: disconnected_callback(original))
        return link

    monkeypatch.setattr(
        "custom_components.adjustable_bed.coordinator_connection.establish_connection",
        connect_saved,
    )
    if paired:
        side_data = {
            const.CONF_BED_TYPE: MEDELI_TYPE,
            const.CONF_MOTOR_COUNT: 2,
            const.CONF_CONNECTION_MODE: "idle",
            const.CONF_DISABLE_ANGLE_SENSING: True,
        }
        entry = pair_entry(hass, side_data, side_data)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        runtime = entry_runtime(hass, entry.entry_id)
        for side in const.PAIR_SIDES:
            assert await runtime.child_for_side(side).async_ensure_connected()
    else:
        receiver.append(original)
        entry, runtime, _ = await setup(hass, MEDELI_TYPE, 2, receiver)
    assert original.is_connected
    lock = async_get_connect_lock(hass, address)
    flows = hass.config_entries.flow
    probed = []
    flow_started = asyncio.Event()

    async def connect_probe(_cls, _device, receiver_address, **kwargs):
        assert disconnect_a.await_count == (3 if ordinary else 2)
        assert not lock.proxy_disconnect_pending
        probed.append(receiver_address)
        candidate = _vindo_probe_client("compatible")
        candidate.address = receiver_address
        candidate.disconnect.side_effect = lambda: setattr(candidate, "is_connected", False)
        return candidate

    async def choose_vindo():
        result = await flows.async_init(DOMAIN, context=reconfigure_context(entry))
        result = await flows.async_configure(
            result["flow_id"], {const.CONF_BED_TYPE: const.BED_TYPE_VINDO}
        )
        result = await _past_app_question(hass, result)
        flow_started.set()
        return await _advance_progress(hass, result)

    with (
        _patch_gate("proxy-b", -55, TransportClass.PROXY),
        patch.object(
            AdjustableBedConfigFlow, "_verification_possible", return_value=mode != "offline"
        ),
        patch("bleak_retry_connector.establish_connection", side_effect=connect_probe),
        patch(
            "custom_components.adjustable_bed.config_flow.discover_services",
            AsyncMock(return_value=True),
        ),
    ):
        if mode == "ordinary_race":
            assert isinstance(runtime, AdjustableBedCoordinator)
            release = asyncio.create_task(runtime.async_disconnect(serialize_with_commands=True))
            changing_profile = None
            try:
                await asyncio.wait_for(started.wait(), 1)
                assert lock.proxy_disconnect_pending and not original.is_connected
                assert runtime.client is None
                changing_profile = asyncio.create_task(choose_vindo())
                await asyncio.wait_for(flow_started.wait(), 1)
                assert not probed
            finally:
                drop_reply.set()
                assert not await release
            assert changing_profile is not None
            result = await changing_profile
        else:
            if ordinary:
                assert isinstance(runtime, AdjustableBedCoordinator)
                assert not await runtime.async_disconnect(serialize_with_commands=True)
                assert lock.proxy_disconnect_pending and not original.is_connected
            result = await choose_vindo()
        assert not probed
        assert lock.proxy_disconnect_pending and not original.is_connected
        if paired:
            assert other.is_connected
            assert all(
                get_child(entry.data, side)[const.CONF_BED_TYPE] == MEDELI_TYPE
                for side in const.PAIR_SIDES
            )
        else:
            assert entry.data[const.CONF_BED_TYPE] == MEDELI_TYPE

        disconnect_a.side_effect = None
        if mode == "offline":
            assert result["reason"] == "setup_connection_still_connected"
            result = await choose_vindo()
        else:
            assert result["step_id"] == "migration_check_failed"
            result = await _advance_progress(
                hass,
                await flows.async_configure(result["flow_id"], {"action": "retry"}),
            )
        assert result["step_id"] == "migration_confirm"
        assert probed == ([LEFT, RIGHT] if paired else [] if mode == "offline" else [ADDRESS])
        flows.async_abort(result["flow_id"])
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_switch_without_probe_leaves_the_native_link_for_apply(hass, receiver):
    entry, _, link = await setup(hass, MEDELI_TYPE, 2, receiver)
    flows = hass.config_entries.flow
    with (
        patch.object(AdjustableBedConfigFlow, "_verification_possible", return_value=False),
        patch("bleak_retry_connector.establish_connection", AsyncMock()) as probe,
    ):
        result = await flows.async_init(DOMAIN, context=reconfigure_context(entry))
        result = await flows.async_configure(
            result["flow_id"],
            {const.CONF_BED_TYPE: const.BED_TYPE_VINDO},
        )
        result = await _advance_progress(hass, await _past_app_question(hass, result))
        assert result["step_id"] == "migration_confirm"
        probe.assert_not_awaited()
        assert link.is_connected
        flows.async_abort(result["flow_id"])
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("route", [MEDELI_TYPE, LACE_TYPE])
async def test_setup_rejected_query_offers_retry_or_change_app(
    hass, enable_custom_integrations, route
):
    link = Link(route, 3)
    link.write_gatt_char = AsyncMock(side_effect=BleakError("Motor query rejected"))
    result = await select_setup_app(hass, route)
    with (
        _patch_gate("hci0", -55),
        patch("bleak_retry_connector.establish_connection", AsyncMock(return_value=link)),
        patch(
            "custom_components.adjustable_bed.config_flow.discover_services",
            AsyncMock(return_value=True),
        ),
    ):
        result = await _advance_progress(hass, await _typed_address(hass, result, ADDRESS, {}))
    assert result["step_id"] == "verify_connection"
    assert result["data_schema"]({"action": "change_app"}) == {"action": "change_app"}
    assert "Motor query rejected" in result["description_placeholders"]["capabilities"]
    assert not link.is_connected and not hass.config_entries.async_entries(DOMAIN)


@pytest.mark.parametrize("route", [MEDELI_TYPE, LACE_TYPE])
async def test_submitted_query_without_reply_falls_back_to_two_motors(route, monkeypatch):
    link = Link(route, 3)
    link.publish = lambda _uuid, _frame: None
    monkeypatch.setattr(app, "QUERY_TIMEOUT", 0.02)
    assert await probe_layout(link, ADDRESS, app.PROFILES[route]) == 2
    assert link.groups == [4]


@pytest.mark.parametrize("route", [MEDELI_TYPE, LACE_TYPE])
async def test_layout_reply_must_begin_after_submission(route):
    link = Link(route, 2)
    stale = reply(4, b"\x03")
    subscribe, write = link.start_notify, link.write_gatt_char

    async def notify(*args):
        await subscribe(*args)
        link.publish(NOTIFY, stale[:-1])

    async def finish_stale_then_write(*args, **kwargs):
        link.publish(NOTIFY, stale[-1:])
        await write(*args, **kwargs)

    link.start_notify = notify
    link.write_gatt_char = finish_stale_then_write
    assert await probe_layout(link, ADDRESS, app.PROFILES[route]) == 2
    assert link.groups == [4]


@pytest.mark.parametrize(("route", "motors"), LAYOUTS)
async def test_every_control_reaches_its_frozen_key(hass, receiver, route, motors):
    entry, _, link = await setup(hass, route, motors, receiver)
    profile = app.PROFILES[route]
    frames = key_frames(MEDELI if route == MEDELI_TYPE else LACE)
    assert link.groups.count(9) == link.groups.count(0xFAFD) == 3
    assert link.groups.count(4) == int(route == LACE_TYPE)
    assert entity(hass, "cover", "back")
    assert (
        er.async_get(hass).async_get_entity_id("cover", DOMAIN, f"{ADDRESS}_lumbar") is not None
    ) == (motors == 3)
    prefix = "preset_"
    standard = {"flat", "zero_g", "anti_snore", "tv"}
    for preset in profile.presets:
        link.writes.clear()
        key = f"{prefix}{preset.name}" if preset.name in standard else preset.name
        await act(hass, "button", "press", key)
        assert link.keys == [frames[preset.key]], key
    for axis, keys in app.MOTORS.items():
        if axis == "lumbar" and motors == 2:
            continue
        for action, code in zip(("open_cover", "close_cover"), keys, strict=True):
            link.writes.clear()
            await act(hass, "cover", action, axis)
            assert link.keys == [frames[code]]
    for action, code in (("turn_on", 0x28), ("turn_off", 0x29)):
        link.writes.clear()
        await act(hass, "light", action, "under_bed_lights")
        assert link.keys == [frames[code]]
    zones = {"leg": app.LEG_LEVELS}
    if route == LACE_TYPE:
        zones["back"] = app.BACK_LEVELS
    else:
        assert (
            er.async_get(hass).async_get_entity_id(
                "number", DOMAIN, f"{ADDRESS}_controller_number_back_massage_level"
            )
            is None
        )
    for zone, keys in zones.items():
        for level, code in enumerate(keys):
            link.writes.clear()
            await act(hass, "number", "set_value", f"{zone}_massage_level", value=level)
            assert link.keys == [frames[code]]
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("profile", [app.MEDELI, app.LACE], ids=["medeli", "lace"])
async def test_discovered_writer_mode_and_notify_policy(profile, monkeypatch):
    route = MEDELI_TYPE if profile is app.MEDELI else LACE_TYPE
    link = Link(route, 3)
    link.writer.properties = ("write",)
    if profile is app.MEDELI:
        assert await probe_layout(link, ADDRESS, profile) == 3
        assert link.groups == [4] and link.writes[0][1] is True
    else:
        with pytest.raises(BedNotConnectedError, match="without a response"):
            await probe_layout(link, ADDRESS, profile)
        assert not link.writes
    with pytest.raises(BedNotConnectedError):
        resolve_roles(link, "AA:BB:CC:DD:EE:FF", profile)
    link.writer.properties = ("write-without-response",)
    link.notify_errors = 1
    monkeypatch.setattr(app, "ECHO_TIMEOUT", 0)
    if profile is app.LACE:
        with pytest.raises(BedNotConnectedError):
            await probe_layout(link, ADDRESS, profile)
    else:
        assert await probe_layout(link, ADDRESS, profile) == 3
        assert link.subscriptions == 3


@pytest.mark.parametrize("route", [MEDELI_TYPE, LACE_TYPE])
def test_bluez_role_selection_uses_att_handle_order(route):
    link = Link(route, 2)
    old = char("old-notify", 12, "notify")
    notify = char("new-notify", 13, "notify")
    writer = char("new-writer", 18, "write-without-response")
    link.services = [
        SimpleNamespace(
            handle=15,
            obj=("/service15", {"Primary": True}),
            characteristics=[writer, char("old-writer", 16, "write")],
        ),
        SimpleNamespace(
            handle=10,
            obj=("/service10", {"Primary": True}),
            characteristics=[notify, old, char("earliest-writer", 11, "write")],
        ),
    ]
    roles = resolve_roles(link, ADDRESS, app.PROFILES[route])
    assert roles.writer is writer and roles.notify is notify


def test_lace_ignores_an_included_service_medeli_visits():
    link = Link(LACE_TYPE, 2)
    include = char("included", 10, "write")
    link.services[0].obj = ("/service1", {"Primary": True, "Includes": ["/included"]})
    link.services.append(
        SimpleNamespace(handle=10, characteristics=[include], obj=("/included", {"Primary": True})),
    )
    assert resolve_roles(link, ADDRESS, app.LACE).writer is link.writer
    assert resolve_roles(link, ADDRESS, app.MEDELI).writer is include


@pytest.mark.parametrize(("route", "motors"), LAYOUTS)
async def test_schedules_report_and_light_feedback(hass, receiver, monkeypatch, route, motors):
    monkeypatch.setattr(app, "REPORT_START", 0.001)
    monkeypatch.setattr(app, "REPORT_INTERVAL", 0.02)
    entry, runtime, link = await setup(hass, route, motors, receiver)
    device_id = er.async_get(hass).async_get(entity(hass, "cover", "back")).device_id
    light = entity(hass, "light", "under_bed_lights")
    assert hass.states.get(light).state == "off"
    await act(hass, "light", "turn_on", "under_bed_lights")
    assert hass.states.get(light).state == ("on" if route == MEDELI_TYPE else "off")
    status = bytes((0x12, 0x11)) if route == MEDELI_TYPE else bytes((0x12, 0x11)) + bytes(10)
    link.publish(NOTIFY, reply(3, status))
    await hass.async_block_till_done()
    assert hass.states.get(light).state == "on"
    for action, group, at in (("wake_up", 0x20, "07:30:00"), ("flat", 0x21, "22:30:00")):
        await hass.services.async_call(
            DOMAIN,
            "set_alarm",
            {
                CONF_DEVICE_ID: [device_id],
                "enabled": True,
                "time": at,
                "wake_action": action,
            },
            blocking=True,
        )
        assert link.groups[-1] == group
    await hass.services.async_call(
        DOMAIN,
        "medeli_lace_anti_snore",
        {
            CONF_DEVICE_ID: [device_id],
            "enabled": True,
            "start_time": time(23),
            "end_time": time(5),
            "sensitivity": "high",
        },
        blocking=True,
    )
    assert link.writes[-1][0].hex() == "585a00150100000300220001000601170005000213"
    await act(hass, "switch", "turn_on", "medeli_lace_report")
    await asyncio.sleep(0.03)
    from custom_components.adjustable_bed.beds.medeli_lace.controller import (
        SNORE_HOURLY,
        SNORE_TOTAL,
    )

    assert runtime.controller_state.get(SNORE_TOTAL) == 4
    hours = runtime.controller_state.get(SNORE_HOURLY)
    assert hours is not None and hours[0] == (0, 7, 8, 59)
    assert len(hours) == (1 if route == MEDELI_TYPE else 12)
    assert link.groups.count(0x23) >= 2
    await act(hass, "switch", "turn_off", "medeli_lace_report")
    writes = link.groups.count(0x23)
    await asyncio.sleep(0.03)
    assert link.groups.count(0x23) == writes
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("route", "light_attempts", "massage_attempts"), [(MEDELI_TYPE, 1, 2), (LACE_TYPE, 3, 3)]
)
async def test_only_proved_echo_retries(
    hass, receiver, monkeypatch, route, light_attempts, massage_attempts
):
    monkeypatch.setattr(app, "ECHO_TIMEOUT", 0.01)
    entry, _, link = await setup(hass, route, 2, receiver)
    link.ignore_echo = True
    await act(hass, "light", "turn_on", "under_bed_lights")
    assert len(link.keys) == light_attempts
    link.writes.clear()
    await act(hass, "number", "set_value", "leg_massage_level", value=1)
    assert len(link.keys) == massage_attempts
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(("route", "attempts"), [(MEDELI_TYPE, 1), (LACE_TYPE, 3)])
async def test_light_echo_must_begin_after_submission(hass, receiver, monkeypatch, route, attempts):
    monkeypatch.setattr(app, "ECHO_TIMEOUT", 0.01)
    entry, _, link = await setup(hass, route, 2, receiver)
    old_echo = reply(1, b"\x28")
    link.ignore_echo = True
    link.publish(NOTIFY, old_echo[:-1])
    write = link.write_gatt_char

    async def finish_echo(*args, **kwargs):
        await write(*args, **kwargs)
        if len(link.keys) == 1:
            link.publish(NOTIFY, old_echo[-1:])

    link.write_gatt_char = finish_echo
    await act(hass, "light", "turn_on", "under_bed_lights")
    assert hass.states.get(entity(hass, "light", "under_bed_lights")).state == "off"
    assert len(link.keys) == attempts
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("route", [MEDELI_TYPE, LACE_TYPE])
async def test_fragmented_unsolicited_status_survives_key_submission(hass, receiver, route):
    entry, _, link = await setup(hass, route, 2, receiver)
    status = reply(3, b"\x12\x01" + bytes(10))
    link.publish(NOTIFY, status[:-1])
    write = link.write_gatt_char

    async def complete_status(*args, **kwargs):
        link.publish(NOTIFY, status[-1:])
        await write(*args, **kwargs)

    link.write_gatt_char = complete_status
    await act(hass, "button", "press", "preset_flat")
    assert hass.states.get(entity(hass, "light", "under_bed_lights")).state == "on"
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("route", [MEDELI_TYPE, LACE_TYPE])
async def test_schedule_acknowledgement_must_begin_after_submission(
    hass, receiver, monkeypatch, route
):
    monkeypatch.setattr(app, "QUERY_TIMEOUT", 0.08)
    entry, _, link = await setup(hass, route, 2, receiver)
    device_id = er.async_get(hass).async_get(entity(hass, "cover", "back")).device_id
    old_ack = reply(0x20, b"\x01")
    write = link.write_gatt_char
    wakes = 0

    async def split_reply(target, data, response):
        nonlocal wakes
        if data[8:10] != b"\x00\x20":
            await write(target, data, response)
            return
        wakes += 1
        link.publish(NOTIFY, (old_ack[:-1], old_ack[-1:], old_ack)[wakes - 1])

    link.write_gatt_char = split_reply

    async def wake_at(at):
        await hass.services.async_call(
            DOMAIN,
            "set_alarm",
            {CONF_DEVICE_ID: [device_id], "enabled": True, "time": at, "wake_action": "wake_up"},
            blocking=True,
        )

    for at in ("07:30:00", "08:45:00"):
        with pytest.raises(HomeAssistantError):
            await wake_at(at)
    await wake_at("08:45:00")
    assert wakes == 3
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_rejected_medeli_preset_keeps_selected_mode(hass, receiver):
    entry, runtime, link = await setup(hass, MEDELI_TYPE, 2, receiver)
    await act(hass, "button", "press", "preset_flat")
    assert runtime.controller_state.get(MODE) == "Flat"
    writes = link.keys
    link.write_gatt_char = AsyncMock(side_effect=BleakError("Preset rejected"))
    with pytest.raises(HomeAssistantError):
        await act(hass, "button", "press", "preset_tv")
    assert link.keys == writes
    assert runtime.controller_state.get(MODE) == "Flat"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_late_proxy_response_cannot_publish_next_preset(hass, receiver, monkeypatch):
    wire = _Proxy()
    wire.address = int(ADDRESS.replace(":", ""), 16)
    second_attempt = asyncio.Event()
    finish_disconnect = asyncio.Event()

    async def unconfirmed_disconnect(_address):
        second_attempt.set()
        await finish_disconnect.wait()
        raise APIConnectionError("No disconnect reply")

    disconnect = AsyncMock(side_effect=unconfirmed_disconnect)
    monkeypatch.setattr(wire.api, "bluetooth_device_disconnect", disconnect)
    link = ProxyLink(MEDELI_TYPE, 2, disconnect)
    link.writer.properties = ("write",)
    receiver.append(link)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.coordinator_connection.establish_connection",
        AsyncMock(return_value=link),
    )
    entry, runtime, _ = await setup(hass, MEDELI_TYPE, 2, receiver)
    assert link.groups == [Group.CLOCK] * app.CLOCK_WRITES
    link._backend._client = wire.api
    monkeypatch.setattr(app, "QUERY_TIMEOUT", 0.1)
    writes = []

    async def write(target, data, response):
        assert target is link.writer and response
        writes.append(data)
        await link._backend.write_gatt_char(target, data, response)
        link.publish(NOTIFY, reply(Group.KEY, data[14:15]))

    link.write_gatt_char = write
    lock = async_get_connect_lock(hass, ADDRESS)
    try:
        with pytest.raises(HomeAssistantError):
            await act(hass, "button", "press", "preset_flat")
        wire.transport.on_request = second_attempt.set
        movie = asyncio.create_task(act(hass, "button", "press", "preset_tv"))
        try:
            await asyncio.wait_for(second_attempt.wait(), 1)
            late_response = BluetoothGATTWriteResponse(
                address=wire.address, handle=link.writer.handle
            )
            for handler in tuple(
                wire.connection._message_handlers.get(BluetoothGATTWriteResponse, ())
            ):
                handler(late_response)
        finally:
            finish_disconnect.set()
        with pytest.raises(HomeAssistantError):
            await movie
        assert writes == [key(0x12)]
        assert lock.proxy_disconnect_pending
        assert runtime.controller_state.get(MODE) != "Movie"
    finally:
        disconnect.side_effect = None
        await lock.async_confirm_proxy_disconnect()
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("route", [MEDELI_TYPE, LACE_TYPE])
async def test_status_cadence_starts_with_initial_query(hass, receiver, monkeypatch, route):
    monkeypatch.setattr(app, "HEARTBEAT", 0.5)
    monkeypatch.setattr(app, "ECHO_TIMEOUT", 0.1)
    monkeypatch.setattr(app, "REFRESH", 0.01)
    monkeypatch.setattr(app, "ACTION_RESUME", 0.015)
    polls = []
    write = Link.write_gatt_char

    async def record_poll(self, target, data, response):
        if data[8:10] == b"\x00\x03":
            polls.append(asyncio.get_running_loop().time())
        await write(self, target, data, response)

    monkeypatch.setattr(Link, "write_gatt_char", record_poll)
    entry, _, link = await setup(hass, route, 2, receiver)
    async with asyncio.timeout(2):
        while len(polls) < 2:
            link.sent.clear()
            await link.sent.wait()
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert polls[1] - polls[0] == pytest.approx(app.HEARTBEAT, abs=0.13)


@pytest.mark.parametrize(("route", "motors"), LAYOUTS)
async def test_bed_feedback_continues_between_reports(hass, receiver, monkeypatch, route, motors):
    monkeypatch.setattr(app, "REPORT_START", 0.001)
    monkeypatch.setattr(app, "ACTION_RESUME", 0.02)
    entry, runtime, link = await setup(hass, route, motors, receiver)
    await act(hass, "switch", "turn_on", "medeli_lace_report")
    await act(hass, "light", "turn_on", "under_bed_lights")
    await act(hass, "number", "set_value", "leg_massage_level", value=2)
    async with asyncio.timeout(1):
        # An earlier status may predate either control. Only the bed reports this level.
        while runtime.controller_state.get(LEG_LEVEL) != 2:
            link.sent.clear()
            await link.sent.wait()
    await hass.async_block_till_done()
    assert runtime.controller_state.get(REPORT_ACTIVE) is True
    assert hass.states.get(entity(hass, "light", "under_bed_lights")).state == "on"
    assert float(hass.states.get(entity(hass, "number", "leg_massage_level")).state) == 2
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(("cut", "extra"), [(6, 0), (17, 0), (23, 0), (17, 1), (17, 6), (0, 18)])
async def test_light_echo_after_interrupted_report(hass, receiver, monkeypatch, cut, extra):
    """A new key reply can arrive before the history transfer times out."""
    monkeypatch.setattr(app, "REPORT_START", 0.001)
    monkeypatch.setattr(app, "ECHO_TIMEOUT", 0.02)
    entry, runtime, link = await setup(hass, MEDELI_TYPE, 2, receiver)
    publish = link.publish
    continuation = b""

    def interrupt_history(uuid, frame):
        nonlocal continuation
        if frame[8:10] == b"\x00\x23":
            if cut:
                publish(uuid, frame[:cut])
            continuation = frame[cut : cut + extra]
        elif frame[8:10] == b"\x00\x01":
            publish(uuid, continuation + frame[:1])
            publish(uuid, frame[1:])
        else:
            publish(uuid, frame)

    link.publish = interrupt_history
    await act(hass, "switch", "turn_on", "medeli_lace_report")
    await act(hass, "light", "turn_on", "under_bed_lights")
    assert link.groups[-1] == Group.KEY
    assert runtime.controller_state.get(SNORE_TOTAL) is None
    assert hass.states.get(entity(hass, "light", "under_bed_lights")).state == "on"
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("route", [MEDELI_TYPE, LACE_TYPE])
async def test_shared_capture_records_fragments_without_snore_data(hass, receiver, caplog, route):
    entry, runtime, link = await setup(hass, route, 2, receiver)
    runner = BLEDiagnosticRunner(hass, ADDRESS, capture_duration=0, coordinator=runtime)
    await runner._connect()
    await runner._subscribe_to_notifications([])
    history = reply(Group.SNORE_HISTORY, b"\x00\x81\x01" + bytes(105))
    pieces = [history[:17], history[17:]]
    with caplog.at_level(logging.DEBUG, logger="custom_components.adjustable_bed"):
        for data in pieces:
            link.publish(NOTIFY, data)
        await asyncio.gather(*runner._background_tasks)
    await runner._unsubscribe_from_notifications([])
    await runner._disconnect()
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert [event.data_hex for event in runner._notifications] == ["**REDACTED**"] * 2
    assert list(runner._notification_payloads[NOTIFY]) == [bytes(len(data)) for data in pieces]
    assert all(data.hex() not in caplog.text for data in pieces)


def test_lace_keeps_a_split_echo_after_two_coalesced_preamble_bytes():
    echo = reply(Group.KEY, b"\x28")
    buffer = app.LACE.buffer()
    buffer.mark_report_query()
    buffer.mark_submission()
    assert not buffer.push(b"\x58" + echo[:1])
    (received,) = buffer.push(echo[1:])
    assert received.data == echo and not received.began_before_submission


def test_intact_history_can_contain_a_key_header_at_submission():
    echo = reply(Group.KEY, b"\x28")
    history = reply(Group.SNORE_HISTORY, bytes(3) + echo + bytes(89))
    buffer = app.MEDELI.buffer()
    buffer.mark_report_query()
    assert not buffer.push(history[:17])
    buffer.mark_submission()
    frames = buffer.push(history[17:] + echo)
    assert [(f.data, f.began_before_submission) for f in frames] == [
        (history, True), (echo, False),
    ]


@pytest.mark.parametrize("route", [MEDELI_TYPE, LACE_TYPE])
async def test_incomplete_report_only_pauses_status_until_timeout(hass, receiver, monkeypatch, route):
    entry, runtime, link = await setup(hass, route, 2, receiver)
    monkeypatch.setattr(app, "REPORT_START", 0.001)
    monkeypatch.setattr(app, "ACTION_RESUME", 0.01)
    monkeypatch.setattr(app, "QUERY_TIMEOUT", 0.1)
    publish = link.publish
    received = {}

    def truncate_report(uuid, frame):
        group = int.from_bytes(frame[8:10], "big")
        received[group] = asyncio.get_running_loop().time()
        publish(uuid, frame[:17] if group == Group.SNORE_HISTORY else frame)

    link.publish = truncate_report
    link.model.light = True
    await act(hass, "switch", "turn_on", "medeli_lace_report")
    async with asyncio.timeout(1):
        while Group.STATUS not in received:
            link.sent.clear()
            await link.sent.wait()
    await hass.async_block_till_done()
    assert received[Group.STATUS] - received[Group.SNORE_HISTORY] >= app.QUERY_TIMEOUT - 0.01
    assert runtime.controller_state.get(REPORT_ACTIVE) is True
    assert hass.states.get(entity(hass, "light", "under_bed_lights")).state == "on"
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("route", [MEDELI_TYPE, LACE_TYPE])
async def test_snore_report_switch_clears_when_link_drops(hass, receiver, monkeypatch, route):
    monkeypatch.setattr(app, "REPORT_START", 0.001)
    monkeypatch.setattr(app, "REPORT_INTERVAL", 0.02)
    entry, runtime, link = await setup(hass, route, 2, receiver)
    await act(hass, "switch", "turn_on", "medeli_lace_report")
    assert runtime.controller_state.get(REPORT_ACTIVE) is True
    monkeypatch.setattr(
        "custom_components.adjustable_bed.coordinator_connection.establish_connection",
        AsyncMock(side_effect=BleakError("Receiver unreachable")),
    )
    await link.disconnect()
    await hass.async_block_till_done()
    assert runtime.controller_state.get(REPORT_ACTIVE) is False
    writes = link.groups.count(0x23)
    await asyncio.sleep(0.03)
    assert link.groups.count(0x23) == writes
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("route", [MEDELI_TYPE, LACE_TYPE])
async def test_old_snore_report_fragment_is_ignored_after_restarting(
    hass, receiver, monkeypatch, route
):
    monkeypatch.setattr(app, "REPORT_START", 0.01)
    entry, runtime, link = await setup(hass, route, 2, receiver)
    await act(hass, "switch", "turn_on", "medeli_lace_report")
    assert runtime.controller_state.get(SNORE_TOTAL) == 4
    await act(hass, "switch", "turn_off", "medeli_lace_report")

    old = reply(Group.SNORE_HISTORY, b"\x00\x01" + bytes(106))
    controller = runtime.controller
    query, write = controller._query, link.write_gatt_char

    async def deliver_first_fragment(group, **kwargs):
        if group is Group.SNORE_HISTORY:
            link.publish(NOTIFY, old[:-1])
        await query(group, **kwargs)

    async def deliver_final_byte(target, data, response):
        if data[8:10] == b"\x00\x23":
            link.publish(NOTIFY, old[-1:])
        else:
            await write(target, data, response)

    controller._query = deliver_first_fragment
    link.write_gatt_char = deliver_final_byte
    await act(hass, "switch", "turn_on", "medeli_lace_report")
    assert runtime.controller_state.get(SNORE_TOTAL) == 4
    link.publish(NOTIFY, reply(Group.SNORE_HISTORY, b"\x00\x07" + bytes(106)))
    assert runtime.controller_state.get(SNORE_TOTAL) == 3
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("route", [MEDELI_TYPE, LACE_TYPE])
async def test_restarting_snore_report_keeps_split_light_status(hass, receiver, monkeypatch, route):
    monkeypatch.setattr(app, "REPORT_START", 0.01)
    entry, _, link = await setup(hass, route, 2, receiver)
    light = entity(hass, "light", "under_bed_lights")
    await act(hass, "switch", "turn_on", "medeli_lace_report")
    await act(hass, "switch", "turn_off", "medeli_lace_report")
    assert hass.states.get(light).state == "off"

    status = reply(Group.STATUS, b"\x12\x01" + bytes(10))
    link.publish(NOTIFY, status[:-1])
    write = link.write_gatt_char

    async def complete_status(target, data, response):
        if data[8:10] == b"\x00\x23":
            link.publish(NOTIFY, status[-1:])
        await write(target, data, response)

    link.write_gatt_char = complete_status
    await act(hass, "switch", "turn_on", "medeli_lace_report")
    assert hass.states.get(light).state == "on"
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("route", "prefix_length", "status_split"),
    [
        (MEDELI_TYPE, 6, 1),  # Report ends before its group is available.
        (MEDELI_TYPE, 36, 17),
        (MEDELI_TYPE, 122, 1),
        (LACE_TYPE, 1, 1),  # Each notification carries just its first preamble byte.
        (LACE_TYPE, 36, 17),
    ],
)
async def test_old_report_prefix_does_not_consume_split_status_or_fresh_report(
    hass,
    receiver,
    monkeypatch,
    route,
    prefix_length,
    status_split,
):
    monkeypatch.setattr(app, "REPORT_START", 0.01)
    entry, runtime, link = await setup(hass, route, 2, receiver)
    light = entity(hass, "light", "under_bed_lights")
    await act(hass, "switch", "turn_on", "medeli_lace_report")
    assert runtime.controller_state.get(SNORE_TOTAL) == 4
    await act(hass, "switch", "turn_off", "medeli_lace_report")
    assert hass.states.get(light).state == "off"

    old_payload = b"\x00\x01" + bytes(106)
    if prefix_length == 122:
        # The status preamble byte can look like the missing report checksum.
        old_checksum = reply(Group.SNORE_HISTORY, old_payload)[-1]
        old_payload = old_payload[:-1] + bytes(((0x58 - old_checksum) % 256,))
    old = reply(Group.SNORE_HISTORY, old_payload)
    status = reply(Group.STATUS, b"\x12\x01" + bytes(10))
    fresh = reply(Group.SNORE_HISTORY, b"\x00\x07" + bytes(106))
    link.publish(NOTIFY, old[:prefix_length])
    link.publish(NOTIFY, status[:status_split])

    async def finish_stream(target, data, response):
        # Hold the heartbeat reply so this test exercises the split status.
        assert target is link.writer
        if data[8:10] == b"\x00\x23":
            link.publish(NOTIFY, status[status_split:] + fresh)

    link.write_gatt_char = finish_stream
    await act(hass, "switch", "turn_on", "medeli_lace_report")
    assert hass.states.get(light).state == "on"
    assert runtime.controller_state.get(SNORE_TOTAL) == 3
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("ending", ["expiry", "stop", "replace", "task_cancel", "disconnect"])
async def test_refresh_terminates_with_its_owner(hass, receiver, monkeypatch, ending):
    monkeypatch.setattr(app, "REFRESH", 0.025)
    entry, runtime, link = await setup(hass, LACE_TYPE, 3, receiver)
    starts = asyncio.Event()

    async def move(controller):
        starts.set()
        await controller.hold_control("back_up", 90 if ending == "expiry" else 1000)

    task = asyncio.create_task(runtime.async_execute_controller_command(move))
    await starts.wait()
    if ending == "task_cancel":
        # Cancellation before the initial hold delay is never a short-tap write.
        task.cancel()
    else:
        await asyncio.wait_for(link.sent.wait(), 1)
        while len(link.keys) < 2:
            link.sent.clear()
            await asyncio.wait_for(link.sent.wait(), 1)
        if ending == "stop":
            await act(hass, "cover", "stop_cover", "back")
        elif ending == "replace":
            await act(hass, "cover", "close_cover", "back")
        elif ending == "disconnect":
            await link.disconnect()
    await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 2)
    sent = list(link.keys)
    await asyncio.sleep(0.08)
    up, down = (key_frames(LACE)[key] for key in (1, 2))
    assert link.keys == sent
    if ending == "task_cancel":
        assert sent == []
    elif ending == "replace":
        first_down = sent.index(down)
        assert set(sent[:first_down]) == {up}
        assert set(sent[first_down:]) == {down}
    else:
        assert len(sent) >= 2 and set(sent) == {up}
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(("route", "count"), [(MEDELI_TYPE, 4), (LACE_TYPE, 0)])
async def test_unrecognized_layout_count_keeps_two_motors(route, count):
    assert await probe_layout(Link(route, count), ADDRESS, app.PROFILES[route]) == 2


@pytest.mark.parametrize("route", (MEDELI_TYPE, LACE_TYPE))
async def test_service_write_modes_are_admitted_per_key(hass, receiver, route):
    from homeassistant.exceptions import ServiceValidationError

    entry, _, link = await setup(hass, route, 2, receiver)
    link.writer.properties = ("write",)
    link.writes.clear()
    with pytest.raises(ServiceValidationError, match="without a response"):
        await act(hass, "cover", "open_cover", "back")
    assert not link.writes
    await act(hass, "light", "turn_on", "under_bed_lights")
    assert link.writes == [(key_frames(LACE if route == LACE_TYPE else MEDELI)[0x28], True)]
    assert await hass.config_entries.async_unload(entry.entry_id)
