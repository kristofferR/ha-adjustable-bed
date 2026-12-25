"""Tests for Stagehands (Ceily and Wally) integration, controller, services, and redaction."""

from __future__ import annotations

import asyncio
import struct
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest
from bleak.exc import BleakError
from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS, CONF_DEVICE_ID, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.bed_traits import DeviceKind, bed_traits
from custom_components.adjustable_bed.beds.builder import BuildContext
from custom_components.adjustable_bed.beds.stagehands.controller import (
    CLOSED_STATE,
    EMERGENCY_STOP,
    FAULT,
    FIRMWARE,
    HEAD_LIGHT_ON,
    MAIN_LIGHT_BRIGHTNESS,
    MAIN_LIGHT_ON,
    MOOD_LIGHT_BRIGHTNESS,
    MOOD_LIGHT_ON,
    MOOD_PRESET,
    MOTION_STATE,
    REGISTERED_USERS,
    StagehandsController,
    build_controller,
)
from custom_components.adjustable_bed.beds.stagehands.services import (
    SERVICE_STAGEHANDS_REGISTER_USER,
)
from custom_components.adjustable_bed.beds.stagehands.services import (
    register_services as register_stagehands_services,
)
from custom_components.adjustable_bed.ble_diagnostics import BLEDiagnosticRunner
from custom_components.adjustable_bed.bluetooth_freshness import advertisement_time_marker
from custom_components.adjustable_bed.codec import stagehands as wire
from custom_components.adjustable_bed.command_scheduler import (
    _CURRENT_COMMAND_CONTEXT,
    CommandContext,
    CommandKind,
)
from custom_components.adjustable_bed.const import (
    BED_TYPE_LINAK,
    BED_TYPE_STAGEHANDS,
    CONF_BED_TYPE,
    CONF_BLE_BOND_ATTEMPTED_SOURCE,
    CONF_BLE_BOND_ESTABLISHED,
    CONF_BLE_DEVICE_NAME,
    CONF_PROTOCOL_VARIANT,
    CONNECTION_MODE_IDLE,
    DOMAIN,
    LINAK_CONTROL_SERVICE_UUID,
    OFFLINE_CAPABILITY_SAFE_BED_TYPES,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import (
    PRODUCT_QUESTION_BED_TYPES,
    detect_bed_type_detailed,
)
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.light import LIGHT_DESCRIPTION, AdjustableBedLight
from custom_components.adjustable_bed.pairing import standalone_only_app
from custom_components.adjustable_bed.profiles import stagehands as app
from custom_components.adjustable_bed.redaction import REDACTED, redact_stagehands_secrets
from custom_components.adjustable_bed.setup_questions import setup_profile
from custom_components.adjustable_bed.state_keys import (
    LIGHT_LEVEL,
    UNDER_BED_LIGHTS_ON,
    UNDER_BED_LIGHTS_RGB,
)


@dataclass
class _FakeChar:
    uuid: str
    properties: list[str]
    handle: int = 1
    descriptors: list[Any] = field(default_factory=list)


@dataclass
class _FakeService:
    uuid: str
    characteristics: list[_FakeChar]
    handle: int = 1

    def get_characteristic(self, uuid: str) -> _FakeChar | None:
        target = uuid.lower()
        for char in self.characteristics:
            if char.uuid.lower() == target:
                return char
        return None


class _FakeServices(list[_FakeService]):
    def get_service(self, uuid: str) -> _FakeService | None:
        target = uuid.lower()
        for svc in self:
            if svc.uuid.lower() == target:
                return svc
        return None


@dataclass
class _FakeClient:
    services: _FakeServices
    reads: dict[str, bytes] = field(default_factory=dict)
    is_connected: bool = True
    address: str = "AA:BB:CC:DD:EE:01"
    writes: list[tuple[str, bytes, bool]] = field(default_factory=list)
    notify_callbacks: dict[str, Any] = field(default_factory=dict)
    stopped_notifies: list[str] = field(default_factory=list)
    notify_on_subscribe: dict[str, bytes] = field(default_factory=dict)
    pair: AsyncMock = field(default_factory=lambda: AsyncMock(return_value=True))
    require_pair_for_notify: bool = False
    on_disconnect_cb: Any = None

    async def read_gatt_char(self, char: _FakeChar | str) -> bytes:
        uuid = char.uuid.lower() if isinstance(char, _FakeChar) else char.lower()
        return self.reads[uuid]

    async def write_gatt_char(
        self, char: _FakeChar | str, data: bytes, response: bool = False
    ) -> None:
        uuid = char.uuid.lower() if isinstance(char, _FakeChar) else char.lower()
        self.writes.append((uuid, bytes(data), response))

    async def start_notify(self, char: _FakeChar | str, callback: Any) -> None:
        if self.require_pair_for_notify and self.pair.await_count == 0:
            raise BleakError("Insufficient authentication")
        uuid = char.uuid.lower() if isinstance(char, _FakeChar) else char.lower()
        self.notify_callbacks[uuid] = callback
        if uuid in self.notify_on_subscribe:
            callback(char, bytearray(self.notify_on_subscribe[uuid]))

    async def stop_notify(self, char: _FakeChar | str) -> None:
        uuid = char.uuid.lower() if isinstance(char, _FakeChar) else char.lower()
        self.stopped_notifies.append(uuid)
        self.notify_callbacks.pop(uuid, None)

    async def disconnect(self) -> None:
        if self.on_disconnect_cb is not None:
            self.on_disconnect_cb()
        self.is_connected = False

    def push_notify(self, uuid: str, payload: bytes) -> None:
        cb = self.notify_callbacks[uuid.lower()]
        cb(_FakeChar(uuid.lower(), ["notify"]), bytearray(payload))


def _make_p2_client(
    *,
    fw_rev: bytes = b"v2.1.0-abc123-p2",
    serial: bytes = b"CEILY-0001\x00",
    nonce: bytes = bytes.fromhex("00112233445566778899aabbccddeeff"),
    auth_status: bytes = b"\x01",
    led_status: bytes | None = None,
    device_status: bytes | None = None,
    v2_write_props: list[str] | None = None,
) -> _FakeClient:
    if led_status is None:
        led_status = bytes(
            [0, 102, 1, 1, 204, 1, 2, 153, 1, 3, 255, 1, 0, 255, 255, 255, 255, 220, 180, 255, 128, 77, 0]
        )
    if device_status is None:
        device_status = bytes([0x01, 0x01, 0x01, 0x03, wire.MotionCode.OPEN, 0x00, 100])
    services = _FakeServices(
        [
            _FakeService(
                wire.UNIFIED_V2_SERVICE,
                [
                    _FakeChar(
                        wire.UNIFIED_V2_WRITE,
                        list(v2_write_props)
                        if v2_write_props is not None
                        else ["write", "write-without-response"],
                        1,
                    )
                ],
            ),
            _FakeService(
                wire.LED_SERVICE,
                [
                    _FakeChar(wire.LED_WRITE, ["write"], 2),
                    _FakeChar(wire.LED_STATUS, ["read", "notify"], 3),
                ],
            ),
            _FakeService(
                wire.DEVICE_STATUS_SERVICE,
                [_FakeChar(wire.DEVICE_STATUS, ["read", "notify"], 4)],
            ),
            _FakeService(
                wire.EVENT_LOG_SERVICE,
                [_FakeChar(wire.EVENT_LOG_NOTIFY, ["notify"], 5)],
            ),
            _FakeService(
                wire.AUTH_USER_SERVICE,
                [
                    _FakeChar(wire.USER_NAME_WRITE, ["write"], 6),
                    _FakeChar(wire.USER_LIST_NOTIFY, ["notify"], 7),
                    _FakeChar(wire.AUTH_NONCE_READ, ["read"], 8),
                    _FakeChar(wire.AUTH_HMAC_WRITE, ["write"], 9),
                    _FakeChar(wire.AUTH_STATUS_READ, ["read"], 10),
                ],
            ),
            _FakeService(
                wire.DIS_SERVICE,
                [
                    _FakeChar(wire.DIS_SERIAL, ["read"], 11),
                    _FakeChar(wire.DIS_FW_REV, ["read"], 12),
                ],
            ),
        ]
    )
    return _FakeClient(
        services=services,
        reads={
            wire.DIS_FW_REV: fw_rev,
            wire.DIS_SERIAL: serial,
            wire.AUTH_NONCE_READ: nonce,
            wire.AUTH_STATUS_READ: auth_status,
            wire.LED_STATUS: led_status,
            wire.DEVICE_STATUS: device_status,
        },
    )


def _make_p1_client(
    *,
    fw_rev: bytes = b"1.0.7-def456-p1",
    led_status: bytes | None = None,
    device_status: bytes | None = None,
    notify_only_status: bool = False,
    motor_write_props: list[str] | None = None,
    led_write_props: list[str] | None = None,
) -> _FakeClient:
    if led_status is None:
        led_status = bytes([0, 40, 0, 1, 80, 0, 2, 60, 0, 3, 0, 0, 0])
    if device_status is None:
        device_status = bytes([0x01, 0x01, 0x01, 0x03, wire.MotionCode.OPEN, 0x00, 100])
    status_props = ["notify"] if notify_only_status else ["read", "notify"]
    services = _FakeServices(
        [
            _FakeService(
                wire.MOTOR_V1_SERVICE,
                [
                    _FakeChar(
                        wire.MOTOR_V1_WRITE,
                        list(motor_write_props) if motor_write_props is not None else ["write"],
                        1,
                    )
                ],
            ),
            _FakeService(
                wire.LED_SERVICE,
                [
                    _FakeChar(
                        wire.LED_WRITE,
                        list(led_write_props) if led_write_props is not None else ["write"],
                        2,
                    ),
                    _FakeChar(wire.LED_STATUS, ["read", "notify"], 3),
                ],
            ),
            _FakeService(
                wire.DEVICE_STATUS_SERVICE,
                [_FakeChar(wire.DEVICE_STATUS, status_props, 4)],
            ),
            _FakeService(
                wire.EVENT_LOG_SERVICE,
                [_FakeChar(wire.EVENT_LOG_NOTIFY, ["notify"], 5)],
            ),
            _FakeService(
                wire.AUTH_USER_SERVICE,
                [
                    _FakeChar(wire.USER_NAME_WRITE, ["write"], 6),
                    _FakeChar(wire.USER_LIST_NOTIFY, ["notify"], 7),
                ],
            ),
            _FakeService(
                wire.DIS_SERVICE,
                [_FakeChar(wire.DIS_FW_REV, ["read"], 8)],
            ),
        ]
    )
    reads = {wire.DIS_FW_REV: fw_rev, wire.LED_STATUS: led_status}
    notify_on_subscribe: dict[str, bytes] = {}
    if notify_only_status:
        notify_on_subscribe[wire.DEVICE_STATUS] = device_status
    else:
        reads[wire.DEVICE_STATUS] = device_status
    return _FakeClient(
        services=services, reads=reads, notify_on_subscribe=notify_on_subscribe
    )


def _make_coordinator(
    client: _FakeClient,
    *,
    variant: str = app.MODEL_CEILY,
    ble_name: str = "Ceily-01",
    address: str = "AA:BB:CC:DD:EE:01",
    hass: Any | None = None,
) -> tuple[Any, dict[str, Any], dict[str, float], list[tuple[str, bytes, bool]]]:
    state: dict[str, Any] = {}
    positions: dict[str, float] = {}
    traces: list[tuple[str, bytes, bool]] = []
    coord = MagicMock()
    coord.hass = SimpleNamespace(data={}) if hass is None else hass
    coord.address = address
    coord.name = "Stagehands Test"
    coord.bed_type = BED_TYPE_STAGEHANDS
    coord.client = client
    coord.is_connected = True
    coord.connection_generation = 1
    coord.cancel_command = asyncio.Event()
    coord.disable_angle_sensing = False
    coord.motor_pulse_count = 1
    coord.motor_pulse_delay_ms = 0
    coord.entry = MagicMock()
    coord.entry.data = {
        CONF_BED_TYPE: BED_TYPE_STAGEHANDS,
        CONF_PROTOCOL_VARIANT: variant,
        CONF_BLE_DEVICE_NAME: ble_name,
    }
    coord.controller_state = state
    coord.position_data = positions

    def handle_state(*updates: Any) -> None:
        for update in updates:
            state[update.key] = update.value

    def handle_single_state(key: Any, value: Any) -> None:
        state[key] = value

    def handle_pos(key: str, value: float) -> None:
        positions[key] = value

    def record_trace(
        *,
        payload: dict[str, Any] | None = None,
        characteristic_uuid: str = "",
        **_kw: Any,
    ) -> None:
        redacted = bool(payload and payload.get("redacted"))
        raw = bytes.fromhex(payload["hex"]) if payload and "hex" in payload else b""
        traces.append((characteristic_uuid.lower(), raw, redacted))

    coord.handle_controller_state_updates.side_effect = handle_state
    coord.handle_controller_state_update.side_effect = handle_single_state
    coord.handle_position_update.side_effect = handle_pos
    coord.record_command_trace.side_effect = record_trace
    return coord, state, positions, traces


async def _connect(
    ctrl: StagehandsController,
    client: _FakeClient,
    positions: dict[str, float],
    *,
    require_native_bond: AsyncMock | None = None,
    events: list[str] | None = None,
) -> Any:
    async def start_notify() -> None:
        if events is not None:
            events.append("notify")
        await ctrl.start_notify(lambda key, val: positions.__setitem__(key, val))

    if require_native_bond is None:
        async def _bond() -> None:
            if events is not None:
                events.append("bond")

        bond_mock = AsyncMock(side_effect=_bond)
    else:
        bond_mock = require_native_bond

    session = SimpleNamespace(
        coordinator=ctrl._coordinator,
        controller=ctrl,
        client=client,
        generation=1,
        is_current=lambda: True,
        async_start_notify=start_notify,
        async_require_native_bond=bond_mock,
        async_read_positions=ctrl.read_positions,
        async_update_stored_capabilities=AsyncMock(),
        async_update_entry_data=AsyncMock(),
        notify_entity_discovery=lambda: None,
    )
    await ctrl.async_on_connect(session)  # type: ignore[arg-type]
    return session


def _service_info(
    *,
    name: str | None,
    service_uuids: list[str] | None = None,
    manufacturer_data: dict[int, bytes] | None = None,
    address: str = "AA:BB:CC:DD:EE:01",
    time: float | None = None,
    raw: bytes | None = None,
) -> Any:
    mfg = manufacturer_data or {}
    seen_at = advertisement_time_marker() if time is None else time
    return SimpleNamespace(
        name=name,
        address=address,
        rssi=-55,
        time=seen_at,
        raw=raw,
        manufacturer_data=mfg,
        service_data={},
        service_uuids=service_uuids or [],
        source="local",
        device=SimpleNamespace(name=name, address=address),
        advertisement=SimpleNamespace(
            local_name=name,
            manufacturer_data=mfg,
            service_data={},
            service_uuids=service_uuids or [],
            rssi=-55,
        ),
    )


def test_detection_traits_and_setup_profile() -> None:
    # Unique LED service + Wally name -> confidence 1.0, variant wally
    res = detect_bed_type_detailed(
        _service_info(name="Wally-Living", service_uuids=[wire.LED_SERVICE])
    )
    assert res.bed_type == BED_TYPE_STAGEHANDS
    assert res.confidence == 1.0
    assert res.variant == app.MODEL_WALLY

    # Substring Ceily name only -> confidence 0.9, variant ceily
    res_ceily = detect_bed_type_detailed(_service_info(name="Bedroom CEILY 02"))
    assert res_ceily.bed_type == BED_TYPE_STAGEHANDS
    assert res_ceily.confidence == 0.9
    assert res_ceily.variant == app.MODEL_CEILY

    # LED service with custom name -> confidence 1.0, variant None
    res_custom = detect_bed_type_detailed(
        _service_info(name="CustomUnit", service_uuids=[wire.LED_SERVICE])
    )
    assert res_custom.bed_type == BED_TYPE_STAGEHANDS
    assert res_custom.confidence == 1.0
    assert res_custom.variant is None

    # Service-based bed named like Wally keeps its confident service detection and offers Stagehands as an explicit hint.
    from custom_components.adjustable_bed.config_flow import _confident_auto_detect

    res_linak_named_wally = detect_bed_type_detailed(
        _service_info(name="Wally's bed", service_uuids=[LINAK_CONTROL_SERVICE_UUID])
    )
    assert res_linak_named_wally.bed_type == BED_TYPE_LINAK
    assert res_linak_named_wally.confidence == 1.0
    assert res_linak_named_wally.variant is None
    assert BED_TYPE_STAGEHANDS in (res_linak_named_wally.ambiguous_types or ())
    assert _confident_auto_detect(res_linak_named_wally) == BED_TYPE_LINAK

    # Stagehands is listed as a product-question app in setup.
    assert BED_TYPE_STAGEHANDS in PRODUCT_QUESTION_BED_TYPES

    # Traits and device kinds
    ceily_traits = bed_traits(BED_TYPE_STAGEHANDS, app.MODEL_CEILY)
    wally_traits = bed_traits(BED_TYPE_STAGEHANDS, app.MODEL_WALLY)
    assert ceily_traits.kind is DeviceKind.LIFT
    assert wally_traits.kind is DeviceKind.WALL_BED
    assert ceily_traits.position_feedback is True
    assert ceily_traits.percentage_positions is True
    assert ceily_traits.angle_sensors is False
    assert ceily_traits.connection_mode == CONNECTION_MODE_IDLE
    assert BED_TYPE_STAGEHANDS in OFFLINE_CAPABILITY_SAFE_BED_TYPES
    assert standalone_only_app(BED_TYPE_STAGEHANDS) == "Stagehands"

    # Setup profile seed pre-fills wally from BLE name, but does not guess for an unknown name.
    profile = setup_profile(BED_TYPE_STAGEHANDS)
    assert profile is not None and profile.seed is not None
    seeded = profile.seed(
        MagicMock(),
        {CONF_BED_TYPE: BED_TYPE_STAGEHANDS},
        _service_info(name="Wally-07"),  # type: ignore[arg-type]
    )
    assert seeded[CONF_PROTOCOL_VARIANT] == app.MODEL_WALLY
    assert seeded[CONF_BLE_DEVICE_NAME] == "Wally-07"
    seeded_unknown = profile.seed(
        MagicMock(),
        {CONF_BED_TYPE: BED_TYPE_STAGEHANDS},
        _service_info(name="CustomUnit"),  # type: ignore[arg-type]
    )
    assert CONF_PROTOCOL_VARIANT not in seeded_unknown


async def test_p2_auth_success_and_failures() -> None:
    client = _make_p2_client()
    coord, state, positions, traces = _make_coordinator(client, variant=app.MODEL_CEILY)
    ctrl = await build_controller(
        BuildContext(
            coordinator=coord,
            bed_type=BED_TYPE_STAGEHANDS,
            variant=app.MODEL_CEILY,
            client=client,  # type: ignore[arg-type]
        )
    )
    await _connect(ctrl, client, positions)

    # HMAC-SHA256 write matches frozen V19 vector and is redacted in command trace.
    expected_hmac = bytes.fromhex(
        "0232f9c68746889ed924dc3c728823dc2059830675a5b7359eb9962692423cfe"
    )
    assert client.writes == [(wire.AUTH_HMAC_WRITE, expected_hmac, True)]
    assert traces == [(wire.AUTH_HMAC_WRITE, b"", True)]
    assert state[FIRMWARE] == "v2.1.0-abc123-p2"
    assert positions["lift"] == 100.0
    assert state[CLOSED_STATE] is False

    # Normal single-shot Open/Close/Stop writes are NOT redacted and send no release frame.
    await ctrl.send_motor(wire.MotorCommand.OPEN)
    assert client.writes[-1] == (wire.UNIFIED_V2_WRITE, bytes.fromhex("0100000001"), True)
    assert traces[-1] == (wire.UNIFIED_V2_WRITE, bytes.fromhex("0100000001"), False)

    # Explicit stop_all ignores an already-set cancel_command event.
    coord.cancel_command.set()
    await ctrl.stop_all()
    assert client.writes[-1] == (wire.UNIFIED_V2_WRITE, bytes.fromhex("0100000000"), True)

    with pytest.raises(ServiceValidationError):
        ctrl.validate_timed_movement("lift", "up", 500)

    # Auth failure: empty serial, wrong nonce length, and status != 1 all raise & clean up.
    for bad_kwargs in (
        {"serial": b"\x00\x00"},
        {"nonce": b"\x01\x02"},
        {"auth_status": b"\x00"},
    ):
        bad_client = _make_p2_client(**bad_kwargs)
        bad_coord, _st, bad_pos, _tr = _make_coordinator(bad_client, variant=app.MODEL_CEILY)
        bad_ctrl = StagehandsController(bad_coord, app.CEILY)
        with pytest.raises(BedNotConnectedError):
            await _connect(bad_ctrl, bad_client, bad_pos)
        assert wire.EVENT_LOG_NOTIFY in bad_client.stopped_notifies
        assert wire.LED_STATUS in bad_client.stopped_notifies
        with pytest.raises(BedNotConnectedError):
            await bad_ctrl.send_motor(wire.MotorCommand.OPEN)


async def test_p1_none_fw_restore_and_ceily_main_light_coupling() -> None:
    client = _make_p1_client(
        fw_rev=b"1.0.7-def456-p1",
        led_status=bytes([0, 40, 0, 1, 80, 0, 2, 60, 0, 3, 0, 0, 0]),
        device_status=bytes([0x01, 0x01, 0x01, 0x03, wire.MotionCode.OPEN, 0x00, 100]),
    )
    coord, state, positions, _traces = _make_coordinator(client, variant=app.MODEL_CEILY)
    ctrl = StagehandsController(coord, app.CEILY)
    await _connect(ctrl, client, positions)

    # Ceily open (raw 100 -> app pos 0.0) -> Main Light tracks DIRECT (80%).
    assert state[MAIN_LIGHT_ON] is True
    assert state[MAIN_LIGHT_BRIGHTNESS] == 80
    assert state[HEAD_LIGHT_ON] is False
    assert state[MOOD_LIGHT_BRIGHTNESS] == 40

    # All-lights OFF on NONE FW sends 02 ff 00; ON restores unequal levels (HEAD 0 -> 100) then 01 ff 01.
    await ctrl.lights_off()
    assert client.writes[-1] == (wire.LED_WRITE, bytes.fromhex("02ff00"), True)
    client.writes.clear()
    await ctrl.lights_on()
    assert [data.hex() for _, data, _ in client.writes] == [
        "020150",
        "02023c",
        "020364",
        "020028",
        "01ff01",
    ]

    # Move Ceily to mid-travel (raw 50 -> app pos 0.5) via Event Log Type 2.
    evt_mid = struct.pack(">IHB", 1_700_000_000, 2, 8) + bytes([0, wire.MotionCode.CLOSING, 0, 50, 0, 0, 0, 0])
    client.push_notify(wire.EVENT_LOG_NOTIFY, evt_mid)
    assert positions["lift"] == 50.0
    assert state[MOTION_STATE] == "closing"
    # Individual Main Light OFF on NONE FW still emits plain 01 ch 00 for BOTH DIRECT and CEILING!
    client.writes.clear()
    await ctrl.set_channel_power("main", False)
    assert [data.hex() for _, data, _ in client.writes] == ["010100", "010200"]

    # Move Ceily closed (raw 0 -> app pos 1.0): Main Light switches to CEILING (brightness 60).
    evt_closed = struct.pack(">IHB", 1_700_000_001, 2, 8) + bytes([0, wire.MotionCode.CLOSED, 0, 0, 0, 0, 0, 0])
    client.push_notify(wire.EVENT_LOG_NOTIFY, evt_closed)
    assert state[CLOSED_STATE] is True
    assert state[MAIN_LIGHT_BRIGHTNESS] == 60
    client.writes.clear()
    await ctrl.set_channel_brightness("main", 0)
    assert [data.hex() for _, data, _ in client.writes] == ["020200"]


async def test_notify_only_status_unsubscribe_events_and_black_rgb_telemetry() -> None:
    # 23B LED status with non-black RGB (10, 20, 30) on index 0, followed by black (0, 0, 0),
    # followed by 13B status with no RGB bytes (which preserves the prior color).
    initial_23b = bytes(
        [0, 128, 0x80, 1, 255, 0x80, 2, 0, 0, 3, 0, 0, 0, 10, 20, 30, 0, 0, 0, 0, 0, 0, 0]
    )
    black_23b = bytes(
        [0, 128, 0x80, 1, 255, 0x80, 2, 0, 0, 3, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
    )
    no_rgb_13b = bytes([0, 50, 0x80, 1, 100, 0x80, 2, 0, 0, 3, 0, 0, 0])
    client = _make_p1_client(
        fw_rev=b"1.0.8-def456-p1",
        led_status=initial_23b,
        device_status=bytes([0x01, 0x01, 0x01, 0x03, wire.MotionCode.OPEN, 0x00, 100]),
        notify_only_status=True,
    )
    coord, state, positions, _traces = _make_coordinator(client, variant=app.MODEL_WALLY, ble_name="Wally-02")
    ctrl = StagehandsController(coord, app.WALLY)
    await _connect(ctrl, client, positions)
    await asyncio.sleep(0)

    # Notify-only Device Status unsubscribed automatically after the first valid frame.
    assert wire.DEVICE_STATUS in client.stopped_notifies
    assert positions["wall_bed"] == 100.0
    assert state[UNDER_BED_LIGHTS_RGB] == (10, 20, 30)
    assert state[UNDER_BED_LIGHTS_ON] is True
    assert state[LIGHT_LEVEL] == 75

    # Valid black (0, 0, 0) telemetry updates reported_mood_rgb instead of keeping stale RGB.
    client.push_notify(wire.LED_STATUS, black_23b)
    assert state[UNDER_BED_LIGHTS_RGB] == (0, 0, 0)

    # 13B status omits RGB bytes and preserves the previously reported color.
    client.push_notify(wire.LED_STATUS, no_rgb_13b)
    assert state[UNDER_BED_LIGHTS_RGB] == (0, 0, 0)

    # Mood preset custom still falls back to #FF804D (0xFFFF804D) since color_index was 0.
    client.writes.clear()
    await ctrl.set_mood_preset(app.MOOD_PRESET_CUSTOM)
    assert client.writes[-1] == (wire.LED_WRITE, bytes.fromhex("0402ff804d"), True)
    assert state[MOOD_PRESET] == app.MOOD_PRESET_CUSTOM
    assert state[UNDER_BED_LIGHTS_RGB] == (255, 128, 77)

    # Black custom slot (color_index=2, RGB=(0, 0, 0)) is remembered as custom_mood_rgb.
    custom_black_23b = bytes(
        [0, 128, 0x80, 1, 255, 0x80, 2, 0, 0, 3, 0, 0, 2, 255, 255, 255, 255, 220, 180, 0, 0, 0, 0]
    )
    client.push_notify(wire.LED_STATUS, custom_black_23b)
    assert state[UNDER_BED_LIGHTS_RGB] == (0, 0, 0)
    client.writes.clear()
    await ctrl.set_mood_preset(app.MOOD_PRESET_CUSTOM)
    assert client.writes[-1] == (wire.LED_WRITE, bytes.fromhex("0402000000"), True)

    # Event Log Type 2 unclamped position (120) -> cover clamped to 100, fault updated.
    evt_err = struct.pack(">IHB", 1_700_000_010, 2, 8) + bytes(
        [0, wire.MotionCode.OPENING, wire.ErrorCode.OBJECT_DETECTED, 120, 0, 0, 0, 0]
    )
    client.push_notify(wire.EVENT_LOG_NOTIFY, evt_err)
    assert positions["wall_bed"] == 100.0
    assert state[FAULT] == "object_detected"
    assert state.get(EMERGENCY_STOP) is not True

    # Event Log Type 10 activates E-stop; Type 2 with ErrorCode.NONE clears it.
    evt_estop = struct.pack(">IHB", 1_700_000_011, 10, 0) + bytes(8)
    client.push_notify(wire.EVENT_LOG_NOTIFY, evt_estop)
    assert state[EMERGENCY_STOP] is True
    assert state[FAULT] == "estop_activated"

    evt_clear = struct.pack(">IHB", 1_700_000_012, 2, 8) + bytes(
        [0, wire.MotionCode.OPEN, wire.ErrorCode.NONE, 100, 0, 0, 0, 0]
    )
    client.push_notify(wire.EVENT_LOG_NOTIFY, evt_clear)
    assert state[EMERGENCY_STOP] is False
    assert state[FAULT] == "none"

    # User List TLV updates count without crashing or exposing PII in controller state.
    u_tlv = bytes([0x01, 4]) + b"Kris" + bytes.fromhex("aabbccddeeff") + bytes([1]) + struct.pack("<I", 1_700_000_200)
    client.push_notify(wire.USER_LIST_NOTIFY, u_tlv)
    assert state[REGISTERED_USERS] == 1

    # Out-of-range brightness/RGB validation.
    with pytest.raises(ServiceValidationError):
        await ctrl.set_light_level(101)
    with pytest.raises(ServiceValidationError):
        await ctrl.set_light_color((256, 0, 0))


async def test_register_user_service_and_validation(hass: HomeAssistant) -> None:
    register_stagehands_services(hass)
    client = _make_p1_client()
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Ceily-01",
        data={
            CONF_ADDRESS: "AA:BB:CC:DD:EE:01",
            CONF_NAME: "Ceily-01",
            CONF_BED_TYPE: BED_TYPE_STAGEHANDS,
            CONF_PROTOCOL_VARIANT: app.MODEL_CEILY,
            CONF_BLE_DEVICE_NAME: "Ceily-01",
        },
        unique_id="AA:BB:CC:DD:EE:01",
    )
    entry.add_to_hass(hass)
    entry.mock_state(hass, ConfigEntryState.LOADED)
    dev_reg = dr.async_get(hass)
    device = dev_reg.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "AA:BB:CC:DD:EE:01")},
        name="Ceily-01",
    )

    coordinator = AdjustableBedCoordinator(hass, entry)
    ctrl = StagehandsController(coordinator, app.CEILY)
    coordinator._client = client  # type: ignore[assignment]
    coordinator._controller = ctrl
    positions: dict[str, float] = {}
    await _connect(ctrl, client, positions)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    await hass.services.async_call(
        DOMAIN,
        SERVICE_STAGEHANDS_REGISTER_USER,
        {CONF_DEVICE_ID: device.id, CONF_NAME: "Pixel 9"},
        blocking=True,
    )
    assert client.writes[-1] == (wire.USER_NAME_WRITE, b"Pixel 9", True)

    # Reject blank and >32 UTF-8 bytes (multi-byte characters counted in UTF-8 bytes).
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_STAGEHANDS_REGISTER_USER,
            {CONF_DEVICE_ID: device.id, CONF_NAME: "   "},
            blocking=True,
        )
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_STAGEHANDS_REGISTER_USER,
            {CONF_DEVICE_ID: device.id, CONF_NAME: "é" * 17},  # 34 UTF-8 bytes
            blocking=True,
        )

    # Reject non-Stagehands device.
    other_entry = MockConfigEntry(
        domain=DOMAIN,
        title="Linak Bed",
        data={
            CONF_ADDRESS: "AA:BB:CC:DD:EE:99",
            CONF_NAME: "Linak Bed",
            CONF_BED_TYPE: BED_TYPE_LINAK,
        },
        unique_id="AA:BB:CC:DD:EE:99",
    )
    other_entry.add_to_hass(hass)
    other_entry.mock_state(hass, ConfigEntryState.LOADED)
    other_dev = dev_reg.async_get_or_create(
        config_entry_id=other_entry.entry_id,
        identifiers={(DOMAIN, "AA:BB:CC:DD:EE:99")},
        name="Linak Bed",
    )
    other_coord = AdjustableBedCoordinator(hass, other_entry)
    hass.data.setdefault(DOMAIN, {})[other_entry.entry_id] = other_coord
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_STAGEHANDS_REGISTER_USER,
            {CONF_DEVICE_ID: other_dev.id, CONF_NAME: "Alice"},
            blocking=True,
        )


def test_stagehands_privacy_redaction_and_exclusions() -> None:
    ctrl = StagehandsController(MagicMock(), app.CEILY)
    assert ctrl.diagnostic_read_exclusions == frozenset(
        {
            wire.AUTH_NONCE_READ,
            wire.AUTH_HMAC_WRITE,
            wire.AUTH_STATUS_READ,
            wire.DIS_SERIAL,
            wire.EVENT_LOG_NOTIFY,
            wire.USER_NAME_WRITE,
            wire.USER_LIST_NOTIFY,
            wire.WIFI_CHAR,
        }
    )

    # Unconfigured (address-only) capture recognized via Stagehands GATT service UUIDs.
    report: dict[str, Any] = {
        "detection": {},
        "integration": {},
        "device_information": {"serial_number": "CEILY-SECRET-99", "firmware_revision": "v2.1.0"},
        "gatt_services": [
            {
                "uuid": wire.AUTH_USER_SERVICE,
                "characteristics": [
                    {"uuid": wire.AUTH_NONCE_READ, "read_result": {"hex": "00112233", "ascii_preview": "abcd"}},
                    {"uuid": wire.AUTH_STATUS_READ, "read_result": {"hex": "01", "ascii_preview": "."}},
                    {"uuid": wire.USER_NAME_WRITE, "read_result": {"hex": "416c696365", "ascii_preview": "Alice"}},
                ],
            },
            {
                "uuid": wire.DIS_SERVICE,
                "characteristics": [
                    {"uuid": wire.DIS_SERIAL, "read_result": {"hex": "4345494c59", "ascii_preview": "CEILY"}},
                    {"uuid": wire.DIS_FW_REV, "read_result": {"hex": "76322e31", "ascii_preview": "v2.1"}},
                ],
            },
            {
                "uuid": wire.WIFI_SERVICE,
                "characteristics": [
                    {"uuid": wire.WIFI_CHAR, "read_result": {"hex": "73736964", "ascii_preview": "ssid"}},
                ],
            },
        ],
        "notifications": [
            {"characteristic": wire.USER_LIST_NOTIFY, "data_hex": "01044b726973"},
            {"characteristic": wire.LED_STATUS, "data_hex": "002801"},
        ],
        "notification_summary": {
            "by_characteristic": {
                wire.USER_LIST_NOTIFY: {"top_repeated_payloads": ["0104"], "ascii_previews": ["Kris"]},
                wire.LED_STATUS: {"top_repeated_payloads": ["002801"], "ascii_previews": ["("]},
            }
        },
    }
    redact_stagehands_secrets(report)
    assert report["device_information"]["serial_number"] == REDACTED
    assert report["device_information"]["firmware_revision"] == "v2.1.0"
    assert report["gatt_services"][0]["characteristics"][0]["read_result"]["hex"] == REDACTED
    assert report["gatt_services"][0]["characteristics"][0]["read_result"]["ascii_preview"] is None
    assert report["gatt_services"][0]["characteristics"][2]["read_result"]["hex"] == REDACTED
    assert report["gatt_services"][1]["characteristics"][0]["read_result"]["hex"] == REDACTED
    assert report["gatt_services"][1]["characteristics"][1]["read_result"]["hex"] == "76322e31"
    assert report["gatt_services"][2]["characteristics"][0]["read_result"]["hex"] == REDACTED
    assert report["notifications"][0]["data_hex"] == REDACTED
    assert report["notifications"][1]["data_hex"] == "002801"
    assert report["notification_summary"]["by_characteristic"][wire.USER_LIST_NOTIFY]["top_repeated_payloads"] == []
    assert report["notification_summary"]["by_characteristic"][wire.LED_STATUS]["top_repeated_payloads"] == ["002801"]

    # Non-Stagehands report keeps DIS serial intact.
    other_report: dict[str, Any] = {
        "detection": {"bed_type": BED_TYPE_LINAK},
        "integration": {"bed_type": BED_TYPE_LINAK},
        "device_information": {"serial_number": "LINAK-123"},
        "gatt_services": [
            {
                "uuid": wire.DIS_SERVICE,
                "characteristics": [
                    {"uuid": wire.DIS_SERIAL, "read_result": {"hex": "4c494e", "ascii_preview": "LIN"}},
                ],
            }
        ],
        "notifications": [],
        "notification_summary": {"by_characteristic": {}},
    }
    redact_stagehands_secrets(other_report)
    assert other_report["device_information"]["serial_number"] == "LINAK-123"
    assert other_report["gatt_services"][0]["characteristics"][0]["read_result"]["hex"] == "4c494e"


async def test_light_turn_on_rgb_powers_on_when_off(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    # P2 explicit FW starting with all channels off (mode=0).
    off_led_23b = bytes(
        [0, 102, 0, 1, 204, 0, 2, 153, 0, 3, 255, 0, 0, 255, 255, 255, 255, 220, 180, 255, 128, 77, 0]
    )
    client = _make_p2_client(led_status=off_led_23b)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Ceily-RGB",
        data={
            CONF_ADDRESS: "AA:BB:CC:DD:EE:11",
            CONF_NAME: "Ceily-RGB",
            CONF_BED_TYPE: BED_TYPE_STAGEHANDS,
            CONF_PROTOCOL_VARIANT: app.MODEL_CEILY,
            CONF_BLE_DEVICE_NAME: "Ceily-RGB",
        },
        unique_id="AA:BB:CC:DD:EE:11",
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    ctrl = StagehandsController(coordinator, app.CEILY)
    coordinator._client = client  # type: ignore[assignment]
    coordinator._controller = ctrl
    positions: dict[str, float] = {}
    await _connect(ctrl, client, positions)

    light = AdjustableBedLight(coordinator, LIGHT_DESCRIPTION)
    monkeypatch.setattr(light, "async_write_ha_state", Mock())
    unsub = coordinator.register_controller_state_callback(light._handle_light_state)
    light._handle_light_state(coordinator.controller_state)
    assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is False

    # RGB-only turn_on from off sends power-on first, then custom RGB, and reports power on.
    client.writes.clear()
    await light.async_turn_on(rgb_color=(17, 34, 51))
    assert [(uuid, data.hex()) for uuid, data, _ in client.writes] == [
        (wire.UNIFIED_V2_WRITE, "0200000001ff01"),
        (wire.UNIFIED_V2_WRITE, "020000000402112233"),
    ]
    assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is True
    assert coordinator.controller_state[UNDER_BED_LIGHTS_RGB] == (17, 34, 51)
    assert light.is_on is True
    assert light.rgb_color == (17, 34, 51)

    # RGB-only turn_on while already on sends only the color frame.
    client.writes.clear()
    await light.async_turn_on(rgb_color=(40, 50, 60))
    assert [(uuid, data.hex()) for uuid, data, _ in client.writes] == [
        (wire.UNIFIED_V2_WRITE, "02000000040228323c"),
    ]

    # Direct mood preset selection does NOT power lights on when off.
    await ctrl.lights_off()
    client.writes.clear()
    await ctrl.set_mood_preset(app.MOOD_PRESET_CUSTOM)
    assert [(uuid, data.hex()) for uuid, data, _ in client.writes] == [
        (wire.UNIFIED_V2_WRITE, "02000000040228323c"),
    ]
    assert coordinator.controller_state[UNDER_BED_LIGHTS_ON] is False

    # Turn on with no args after black (0, 0, 0) telemetry while off still powers on first.
    black_off_23b = bytes(
        [0, 102, 0, 1, 204, 0, 2, 153, 0, 3, 255, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
    )
    client.push_notify(wire.LED_STATUS, black_off_23b)
    assert light.is_on is False
    assert light.rgb_color == (0, 0, 0)
    client.writes.clear()
    await light.async_turn_on()
    assert [(uuid, data.hex()) for uuid, data, _ in client.writes] == [
        (wire.UNIFIED_V2_WRITE, "0200000001ff01"),
        (wire.UNIFIED_V2_WRITE, "020000000402ff804d"),
    ]
    assert light.is_on is True
    assert light.rgb_color == (255, 128, 77)

    # Invalid RGB raises before writing any power-on frame.
    client.writes.clear()
    with pytest.raises(ServiceValidationError):
        await ctrl.lights_on_rgb((256, 0, 0), None)
    assert client.writes == []

    unsub()
    await coordinator.async_shutdown()


async def test_none_fw_restore_persists_across_idle_disconnect_and_reconnect() -> None:
    # Shared hass holds the process-local app_session across controller recreations.
    shared_hass = SimpleNamespace(data={})
    addr = "AA:BB:CC:DD:EE:22"
    first_client = _make_p1_client(
        fw_rev=b"1.0.7-def456-p1",
        led_status=bytes([0, 40, 0, 1, 80, 0, 2, 60, 0, 3, 25, 0, 0]),
    )
    coord1, _st1, pos1, _tr1 = _make_coordinator(
        first_client, variant=app.MODEL_CEILY, address=addr, hass=shared_hass
    )
    ctrl1 = StagehandsController(coord1, app.CEILY)
    await _connect(ctrl1, first_client, pos1)

    # Turn off on NONE FW (sends 02 ff 00) and simulate default idle disconnect.
    await ctrl1.lights_off()
    assert first_client.writes[-1] == (wire.LED_WRITE, bytes.fromhex("02ff00"), True)
    ctrl1.on_disconnect()

    # Reconnect with a fresh controller instance; device reports all channels at 0 (off).
    second_client = _make_p1_client(
        fw_rev=b"1.0.7-def456-p1",
        led_status=bytes([0, 0, 0, 1, 0, 0, 2, 0, 0, 3, 0, 0, 0]),
    )
    coord2, st2, pos2, _tr2 = _make_coordinator(
        second_client, variant=app.MODEL_CEILY, address=addr, hass=shared_hass
    )
    ctrl2 = StagehandsController(coord2, app.CEILY)
    await _connect(ctrl2, second_client, pos2)
    assert st2[UNDER_BED_LIGHTS_ON] is False

    # Turning back on restores each zone's saved level (not 100%) then sends 01 ff 01.
    second_client.writes.clear()
    await ctrl2.lights_on()
    assert [data.hex() for _, data, _ in second_client.writes] == [
        "020150",
        "02023c",
        "020319",
        "020028",
        "01ff01",
    ]

    # RGB-only turn_on from off after reconnect also restores NONE-FW levels before RGB.
    await ctrl2.lights_off()
    second_client.writes.clear()
    await ctrl2.lights_on_rgb((17, 34, 51), None)
    assert [data.hex() for _, data, _ in second_client.writes] == [
        "020150",
        "02023c",
        "020319",
        "020028",
        "01ff01",
        "0402112233",
    ]
    assert st2[UNDER_BED_LIGHTS_ON] is True
    assert st2[UNDER_BED_LIGHTS_RGB] == (17, 34, 51)


async def test_pairing_active_requests_native_bond_before_subscriptions() -> None:
    # PAIRING_ACTIVE (0xFFFF: 01) triggers session.async_require_native_bond() before subscribe.
    client = _make_p2_client()
    coord, _state, positions, _traces = _make_coordinator(client, variant=app.MODEL_CEILY)
    ctrl = StagehandsController(coord, app.CEILY)
    events: list[str] = []
    pairing_info = _service_info(
        name="Ceily-01",
        manufacturer_data={wire.MANUFACTURER_ID: b"\x01"},
        raw=bytes([0x04, 0xFF, 0xFF, 0xFF, 0x01]),
    )
    with patch.object(bluetooth, "async_last_service_info", return_value=pairing_info):
        session = await _connect(ctrl, client, positions, events=events)
    session.async_require_native_bond.assert_awaited_once()
    assert events == ["bond", "notify"]
    assert ctrl.protocol_diagnostics["pairing_mode"] == "pairing_active"

    # Bond failure aborts connect before subscriptions and cleans up link state.
    fail_client = _make_p2_client()
    fail_coord, _st, fail_pos, _tr = _make_coordinator(fail_client, variant=app.MODEL_CEILY)
    fail_ctrl = await build_controller(
        BuildContext(
            coordinator=fail_coord,
            bed_type=BED_TYPE_STAGEHANDS,
            variant=app.MODEL_CEILY,
            client=fail_client,  # type: ignore[arg-type]
            manufacturer_data={wire.MANUFACTURER_ID: b"\x01"},
        )
    )
    with (
        patch.object(bluetooth, "async_last_service_info", return_value=None),
        pytest.raises(ServiceValidationError),
    ):
        await _connect(
            fail_ctrl,
            fail_client,
            fail_pos,
            require_native_bond=AsyncMock(side_effect=ServiceValidationError("bond failed")),
        )
    assert fail_client.notify_callbacks == {}
    with pytest.raises(BedNotConnectedError):
        await fail_ctrl.send_motor(wire.MotorCommand.OPEN)

    # LOCKED (0xFFFF: 00) and LEGACY (absent) do NOT invoke native bonding.
    for mfg in ({wire.MANUFACTURER_ID: b"\x00"}, {}):
        normal_client = _make_p1_client()
        normal_coord, _st2, normal_pos, _tr2 = _make_coordinator(
            normal_client, variant=app.MODEL_WALLY
        )
        normal_ctrl = StagehandsController(normal_coord, app.WALLY)
        info = _service_info(name="Wally-01", manufacturer_data=mfg)
        with patch.object(bluetooth, "async_last_service_info", return_value=info):
            normal_session = await _connect(normal_ctrl, normal_client, normal_pos)
        normal_session.async_require_native_bond.assert_not_awaited()

    # Newer all-scanner PAIRING_ACTIVE beats an older connectable LOCKED cache entry.
    now = advertisement_time_marker()
    newer_client = _make_p2_client()
    newer_coord, _st3, newer_pos, _tr3 = _make_coordinator(newer_client, variant=app.MODEL_CEILY)
    newer_ctrl = StagehandsController(newer_coord, app.CEILY)
    older_locked = _service_info(
        name="Ceily-01",
        manufacturer_data={wire.MANUFACTURER_ID: b"\x00"},
        time=now - 30.0,
        raw=bytes([0x04, 0xFF, 0xFF, 0xFF, 0x00]),
    )
    newer_pairing = _service_info(
        name="Ceily-01",
        manufacturer_data={wire.MANUFACTURER_ID: b"\x01"},
        time=now - 15.0,
        raw=bytes([0x04, 0xFF, 0xFF, 0xFF, 0x01]),
    )
    with patch.object(
        bluetooth,
        "async_last_service_info",
        side_effect=lambda _hass, _addr, connectable=True: (
            older_locked if connectable else newer_pairing
        ),
    ):
        newer_session = await _connect(newer_ctrl, newer_client, newer_pos)
    newer_session.async_require_native_bond.assert_awaited_once()
    assert newer_ctrl.protocol_diagnostics["pairing_mode"] == "pairing_active"

    # Conversely, a newer connectable LOCKED entry beats an older all-scanner PAIRING_ACTIVE entry.
    locked_client = _make_p2_client()
    locked_coord, _st4, locked_pos, _tr4 = _make_coordinator(locked_client, variant=app.MODEL_CEILY)
    locked_ctrl = StagehandsController(locked_coord, app.CEILY)
    newer_locked = _service_info(
        name="Ceily-01",
        manufacturer_data={wire.MANUFACTURER_ID: b"\x00"},
        time=now - 5.0,
        raw=bytes([0x04, 0xFF, 0xFF, 0xFF, 0x00]),
    )
    with patch.object(
        bluetooth,
        "async_last_service_info",
        side_effect=lambda _hass, _addr, connectable=True: (
            newer_locked if connectable else newer_pairing
        ),
    ):
        locked_session = await _connect(locked_ctrl, locked_client, locked_pos)
    locked_session.async_require_native_bond.assert_not_awaited()
    assert locked_ctrl.protocol_diagnostics["pairing_mode"] == "locked"


async def test_proxy_bond_record_survives_startup_and_skips_same_proxy_repair(
    hass: HomeAssistant,
) -> None:
    from custom_components.adjustable_bed.bluetooth_transport import (
        ConnectionPath,
        TransportClass,
    )

    address = "AA:BB:CC:DD:EE:33"
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Ceily-Proxy",
        data={
            CONF_ADDRESS: address,
            CONF_NAME: "Ceily-Proxy",
            CONF_BED_TYPE: BED_TYPE_STAGEHANDS,
            CONF_PROTOCOL_VARIANT: app.MODEL_CEILY,
            CONF_BLE_DEVICE_NAME: "Ceily-Proxy",
        },
        unique_id=address,
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)

    active_source = "proxy-1"
    clients: list[_FakeClient] = []

    def _adapter_result() -> Any:
        res = MagicMock()
        res.device = MagicMock()
        res.device.address = address
        res.device.name = "Ceily-Proxy"
        res.device.details = {"source": active_source}
        res.source = active_source
        res.rssi = -58
        res.connectable = True
        res.available_sources = [active_source]
        return res

    async def _establish(*_args: Any, **_kwargs: Any) -> _FakeClient:
        client = _make_p2_client()
        client.address = address
        clients.append(client)
        return client

    pairing_info = _service_info(
        name="Ceily-Proxy",
        address=address,
        manufacturer_data={wire.MANUFACTURER_ID: b"\x01"},
        raw=bytes([0x04, 0xFF, 0xFF, 0xFF, 0x01]),
    )

    with (
        patch(
            "custom_components.adjustable_bed.coordinator_connection.select_adapter",
            new_callable=AsyncMock,
            side_effect=lambda *_a, **_kw: _adapter_result(),
        ),
        patch(
            "custom_components.adjustable_bed.coordinator_connection.establish_connection",
            side_effect=_establish,
        ),
        patch(
            "custom_components.adjustable_bed.coordinator_connection.client_source",
            side_effect=lambda _client: active_source,
        ),
        patch(
            "custom_components.adjustable_bed.coordinator_connection.async_path_for_source",
            side_effect=lambda _hass, source, **_kw: ConnectionPath(
                source, TransportClass.PROXY
            ),
        ),
        patch.object(
            bluetooth,
            "async_last_service_info",
            return_value=pairing_info,
        ),
        patch.object(
            AdjustableBedCoordinator,
            "_async_observe_native_bond",
            new_callable=AsyncMock,
            return_value=False,
        ),
    ):
        # First connect via proxy-1 pairs once and preserves the proxy-scoped bond record.
        assert await coordinator.async_connect() is True
        await hass.async_block_till_done()
        assert len(clients) == 1
        assert clients[0].pair.await_count == 1
        assert entry.data.get(CONF_BLE_BOND_ESTABLISHED) is True
        assert entry.data.get(CONF_BLE_BOND_ATTEMPTED_SOURCE) == "proxy-1"

        # Same-proxy reconnect while PAIRING_ACTIVE stays advertised skips calling pair() again.
        await coordinator.async_disconnect()
        assert await coordinator.async_connect() is True
        await hass.async_block_till_done()
        assert len(clients) == 2
        assert clients[1].pair.await_count == 0
        assert entry.data.get(CONF_BLE_BOND_ESTABLISHED) is True
        assert entry.data.get(CONF_BLE_BOND_ATTEMPTED_SOURCE) == "proxy-1"

        # Switching to a different proxy while PAIRING_ACTIVE pairs on that new proxy.
        await coordinator.async_disconnect()
        active_source = "proxy-2"
        assert await coordinator.async_connect() is True
        await hass.async_block_till_done()
        assert len(clients) == 3
        assert clients[2].pair.await_count == 1
        assert entry.data.get(CONF_BLE_BOND_ATTEMPTED_SOURCE) == "proxy-2"

    await coordinator.async_shutdown()


async def test_pairing_mode_uses_newest_per_scanner_advertisement(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A weaker scanner's newer PAIRING_ACTIVE beats a stronger scanner's older LOCKED."""
    from habluetooth import (
        BaseHaRemoteScanner,
        BluetoothManager,
        HaBluetoothConnector,
    )
    from habluetooth.central_manager import CentralBluetoothManager
    from homeassistant.components.bluetooth import api as bluetooth_api
    from homeassistant.components.bluetooth.const import DATA_MANAGER

    address = "AA:BB:CC:DD:EE:44"
    manager = BluetoothManager()
    monkeypatch.setattr(CentralBluetoothManager, "manager", manager)
    monkeypatch.setitem(hass.data, DATA_MANAGER, manager)
    for api_name in ("async_last_service_info", "async_scanner_devices_by_address"):
        monkeypatch.setattr(bluetooth, api_name, getattr(bluetooth_api, api_name))

    strong = BaseHaRemoteScanner(
        "strong-proxy",
        "strong-proxy",
        HaBluetoothConnector(Mock(), "strong-proxy", lambda: True),
        connectable=True,
    )
    weak = BaseHaRemoteScanner(
        "weak-proxy",
        "weak-proxy",
        HaBluetoothConnector(Mock(), "weak-proxy", lambda: True),
        connectable=True,
    )
    remove_strong = manager.async_register_scanner(strong)
    remove_weak = manager.async_register_scanner(weak)
    try:
        # Stronger scanner sees older raw LOCKED; weaker scanner sees newer raw PAIRING_ACTIVE.
        now = advertisement_time_marker()
        strong._async_on_raw_advertisement(
            address,
            -45,
            bytes([0x04, 0xFF, 0xFF, 0xFF, 0x00]),
            {},
            now - 30.0,
        )
        weak._async_on_raw_advertisement(
            address,
            -82,
            bytes([0x04, 0xFF, 0xFF, 0xFF, 0x01]),
            {},
            now - 15.0,
        )
        # Confirm HA's merged caches both still serve the stronger scanner's older LOCKED advert.
        merged_conn = bluetooth.async_last_service_info(hass, address, connectable=True)
        merged_all = bluetooth.async_last_service_info(hass, address, connectable=False)
        assert merged_conn is not None and merged_conn.manufacturer_data[wire.MANUFACTURER_ID] == b"\x00"
        assert merged_all is not None and merged_all.manufacturer_data[wire.MANUFACTURER_ID] == b"\x00"

        client = _make_p2_client()
        coord, _state, positions, _traces = _make_coordinator(
            client, variant=app.MODEL_CEILY, address=address, hass=hass
        )
        ctrl = StagehandsController(coord, app.CEILY)
        session = await _connect(ctrl, client, positions)
        session.async_require_native_bond.assert_awaited_once()
        assert ctrl.protocol_diagnostics["pairing_mode"] == "pairing_active"

        # Once the stronger scanner hears a newer raw LOCKED advert, pairing is skipped again.
        strong._async_on_raw_advertisement(
            address,
            -45,
            bytes([0x04, 0xFF, 0xFF, 0xFF, 0x00]),
            {},
            now - 5.0,
        )
        client2 = _make_p2_client()
        coord2, _st2, pos2, _tr2 = _make_coordinator(
            client2, variant=app.MODEL_CEILY, address=address, hass=hass
        )
        ctrl2 = StagehandsController(coord2, app.CEILY)
        session2 = await _connect(ctrl2, client2, pos2)
        session2.async_require_native_bond.assert_not_awaited()
        assert ctrl2.protocol_diagnostics["pairing_mode"] == "locked"
    finally:
        remove_weak()
        remove_strong()


async def test_pairing_mode_local_scanner_and_raw_carry_forward(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Watcher captures pre-arbitration packets across weaker local, parsed, and raw scanners."""
    from bleak.backends.device import BLEDevice
    from bleak.backends.scanner import AdvertisementData
    from habluetooth import (
        BaseHaRemoteScanner,
        BluetoothManager,
        BluetoothScanningMode,
        HaBluetoothConnector,
        HaScanner,
    )
    from habluetooth.central_manager import CentralBluetoothManager
    from homeassistant.components.bluetooth import api as bluetooth_api
    from homeassistant.components.bluetooth.const import DATA_MANAGER

    from custom_components.adjustable_bed.beds.stagehands.pairing import watch_pairing_mode
    from custom_components.adjustable_bed.bluetooth_freshness import advertisement_time_marker
    from custom_components.adjustable_bed.entry_hooks import entry_hooks

    assert entry_hooks(BED_TYPE_STAGEHANDS).watch is watch_pairing_mode

    manager = BluetoothManager()
    monkeypatch.setattr(CentralBluetoothManager, "manager", manager)
    monkeypatch.setitem(hass.data, DATA_MANAGER, manager)
    for api_name in (
        "async_last_service_info",
        "async_scanner_devices_by_address",
        "async_register_advertisement_callback",
    ):
        monkeypatch.setattr(bluetooth, api_name, getattr(bluetooth_api, api_name))

    def _watch_address(addr: str) -> Any:
        unloads: list[Any] = []
        fake_entry = SimpleNamespace(async_on_unload=unloads.append)
        coord = SimpleNamespace(hass=hass, address=addr)
        watch_pairing_mode(hass, fake_entry, coord)  # type: ignore[arg-type]
        return lambda: [cb() for cb in unloads]

    # Part 1 (S3): Weaker local Bleak scanner's newer PAIRING_ACTIVE beats stronger proxy's older LOCKED,
    # even when BOTH HA merged caches still retain the stronger proxy's older LOCKED packet.
    addr_local = "AA:BB:CC:DD:EE:45"
    unwatch1 = _watch_address(addr_local)
    host = HaScanner(BluetoothScanningMode.ACTIVE, "hci0", "hci0")
    proxy = BaseHaRemoteScanner(
        "p1", "p1", HaBluetoothConnector(Mock(), "p1", lambda: True), connectable=True
    )
    remove_host = manager.async_register_scanner(host)
    remove_proxy = manager.async_register_scanner(proxy)
    try:
        recent_past = advertisement_time_marker() - 5.0
        proxy._async_on_raw_advertisement(
            addr_local, -45, bytes([0x04, 0xFF, 0xFF, 0xFF, 0x00]), {}, recent_past
        )
        host._async_detection_callback(
            BLEDevice(addr_local, "Ceily-01", {"source": "hci0"}),
            AdvertisementData(
                local_name="Ceily-01",
                manufacturer_data={wire.MANUFACTURER_ID: b"\x01"},
                service_data={},
                service_uuids=[wire.LED_SERVICE],
                rssi=-85,
                tx_power=None,
                platform_data=(),
            ),
        )
        # Confirm weaker local scanner lost HA arbitration in both merged caches.
        merged_conn = bluetooth.async_last_service_info(hass, addr_local, connectable=True)
        merged_all = bluetooth.async_last_service_info(hass, addr_local, connectable=False)
        assert merged_conn is not None and merged_conn.manufacturer_data[wire.MANUFACTURER_ID] == b"\x00"
        assert merged_all is not None and merged_all.manufacturer_data[wire.MANUFACTURER_ID] == b"\x00"

        client = _make_p2_client()
        coord, _st, positions, _tr = _make_coordinator(
            client, variant=app.MODEL_CEILY, address=addr_local, hass=hass
        )
        ctrl = StagehandsController(coord, app.CEILY)
        session = await _connect(ctrl, client, positions)
        session.async_require_native_bond.assert_awaited_once()
        assert ctrl.protocol_diagnostics["pairing_mode"] == "pairing_active"
    finally:
        unwatch1()
        remove_proxy()
        remove_host()

    # Part 2 (S8): Parsed proxy (raw=None) carrying forward stale PAIRING_ACTIVE on a name-only
    # update at t=30 preserves its t=10 observation time and loses to a newer LOCKED at t=20.
    addr_parsed = "AA:BB:CC:DD:EE:46"
    unwatch2 = _watch_address(addr_parsed)
    p1 = BaseHaRemoteScanner(
        "p1", "p1", HaBluetoothConnector(Mock(), "p1", lambda: True), connectable=True
    )
    p2 = BaseHaRemoteScanner(
        "p2", "p2", HaBluetoothConnector(Mock(), "p2", lambda: True), connectable=True
    )
    remove_p1 = manager.async_register_scanner(p1)
    remove_p2 = manager.async_register_scanner(p2)
    try:
        base_t = advertisement_time_marker() - 30.0
        p2._async_on_advertisement(
            addr_parsed, -50, "Ceily-01", [wire.LED_SERVICE], {}, {wire.MANUFACTURER_ID: b"\x01"}, None, {}, base_t
        )
        p1._async_on_advertisement(
            addr_parsed, -70, "Ceily-01", [wire.LED_SERVICE], {}, {wire.MANUFACTURER_ID: b"\x00"}, None, {}, base_t + 10.0
        )
        # Parsed carry-forward update on stronger p2 at base_t+20 with raw=None and stale 0xFFFF=0x01.
        p2._async_on_advertisement(
            addr_parsed, -50, "Ceily-01", [wire.LED_SERVICE], {}, {wire.MANUFACTURER_ID: b"\x01"}, None, {}, base_t + 20.0
        )
        merged2 = bluetooth.async_last_service_info(hass, addr_parsed, connectable=True)
        assert merged2 is not None and merged2.raw is None and merged2.time == base_t + 20.0
        assert merged2.manufacturer_data[wire.MANUFACTURER_ID] == b"\x01"

        client2 = _make_p2_client()
        coord2, _st2, pos2, _tr2 = _make_coordinator(
            client2, variant=app.MODEL_CEILY, address=addr_parsed, hass=hass
        )
        ctrl2 = StagehandsController(coord2, app.CEILY)
        session2 = await _connect(ctrl2, client2, pos2)
        session2.async_require_native_bond.assert_not_awaited()
        assert ctrl2.protocol_diagnostics["pairing_mode"] == "locked"
    finally:
        unwatch2()
        remove_p2()
        remove_p1()

    # Part 3 (S10): A raw name-only packet on r1 at t+20 retains r1's prior LOCKED at t+10
    # rather than demoting it to untimed so r2's older raw PAIRING_ACTIVE at t cannot win.
    addr_raw_retain = "AA:BB:CC:DD:EE:47"
    unwatch3 = _watch_address(addr_raw_retain)
    r1 = BaseHaRemoteScanner(
        "r1", "r1", HaBluetoothConnector(Mock(), "r1", lambda: True), connectable=True
    )
    r2 = BaseHaRemoteScanner(
        "r2", "r2", HaBluetoothConnector(Mock(), "r2", lambda: True), connectable=True
    )
    remove_r1 = manager.async_register_scanner(r1)
    remove_r2 = manager.async_register_scanner(r2)
    try:
        base_r = advertisement_time_marker() - 30.0
        r2._async_on_raw_advertisement(
            addr_raw_retain, -70, bytes([0x04, 0xFF, 0xFF, 0xFF, 0x01]), {}, base_r
        )
        r1._async_on_raw_advertisement(
            addr_raw_retain, -50, bytes([0x04, 0xFF, 0xFF, 0xFF, 0x00]), {}, base_r + 10.0
        )
        r1._async_on_raw_advertisement(
            addr_raw_retain, -50, bytes([0x09, 0x09]) + b"Ceily-01", {}, base_r + 20.0
        )

        client3 = _make_p2_client()
        coord3, _st3, pos3, _tr3 = _make_coordinator(
            client3, variant=app.MODEL_CEILY, address=addr_raw_retain, hass=hass
        )
        ctrl3 = StagehandsController(coord3, app.CEILY)
        session3 = await _connect(ctrl3, client3, pos3)
        session3.async_require_native_bond.assert_not_awaited()
        assert ctrl3.protocol_diagnostics["pairing_mode"] == "locked"
    finally:
        unwatch3()
        remove_r2()
        remove_r1()


async def test_pairing_mode_prewatcher_and_parsed_ambiguity_requires_confirmation(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ambiguous pre-watcher caches and parsed repeats expire stale data and require confirmation."""
    from bleak.backends.device import BLEDevice
    from bleak.backends.scanner import AdvertisementData
    from habluetooth import (
        BaseHaRemoteScanner,
        BluetoothManager,
        BluetoothScanningMode,
        HaBluetoothConnector,
        HaScanner,
    )
    from habluetooth.central_manager import CentralBluetoothManager
    from homeassistant.components.bluetooth import api as bluetooth_api
    from homeassistant.components.bluetooth.const import DATA_MANAGER

    from custom_components.adjustable_bed.beds.stagehands import pairing as stagehands_pairing
    from custom_components.adjustable_bed.entry_hooks import entry_hooks

    assert entry_hooks(BED_TYPE_STAGEHANDS).before_connect is (
        stagehands_pairing.async_confirm_pairing_mode
    )
    monkeypatch.setattr(stagehands_pairing, "PAIRING_CONFIRM_TIMEOUT_S", 0.05)

    manager = BluetoothManager()
    monkeypatch.setattr(CentralBluetoothManager, "manager", manager)
    monkeypatch.setitem(hass.data, DATA_MANAGER, manager)
    for api_name in (
        "async_last_service_info",
        "async_scanner_devices_by_address",
        "async_register_advertisement_callback",
    ):
        monkeypatch.setattr(bluetooth, api_name, getattr(bluetooth_api, api_name))

    def _watch_address(addr: str) -> Any:
        unloads: list[Any] = []
        fake_entry = SimpleNamespace(async_on_unload=unloads.append)
        coord = SimpleNamespace(hass=hass, address=addr)
        stagehands_pairing.watch_pairing_mode(hass, fake_entry, coord)  # type: ignore[arg-type]
        return lambda: [cb() for cb in unloads]

    # Case 1 (Pre-watcher S3 + BlueZ carry-forward):
    # - A BlueZ D-Bus name-only PropertiesChanged on a local HaScanner carries forward cached
    #   ManufacturerData without packet-level proof and MUST NOT change LOCKED to PAIRING_ACTIVE.
    # - Packet-level raw evidence on a weaker local HaScanner (Linux MGMT side-channel
    #   _async_on_raw_advertisement) confirms PAIRING_ACTIVE both pre-watcher and live even when
    #   the stronger proxy stays silent and holds older LOCKED in both merged HA caches.
    from bleak.backends.bluezdbus.manager import BlueZManager
    from bleak.backends.bluezdbus.scanner import BleakScannerBlueZDBus
    from dbus_fast import Message, Variant

    addr_s3_bluez = "AA:BB:CC:DD:EE:48"
    host_s3 = HaScanner(BluetoothScanningMode.ACTIVE, "hci0", "hci0")
    proxy_s3 = BaseHaRemoteScanner(
        "p-s3", "p-s3", HaBluetoothConnector(Mock(), "p-s3", lambda: True), connectable=True
    )
    remove_host_s3 = manager.async_register_scanner(host_s3)
    remove_proxy_s3 = manager.async_register_scanner(proxy_s3)
    unwatch_s3_bluez = None
    try:
        t0 = advertisement_time_marker()
        proxy_s3._async_on_raw_advertisement(
            addr_s3_bluez, -45, bytes([0x04, 0xFF, 0xFF, 0xFF, 0x00]), {}, t0 - 10.0
        )
        bluez_cache: dict[str, tuple[BLEDevice, AdvertisementData]] = {}
        host_s3.scanner = SimpleNamespace(  # type: ignore[assignment]
            discovered_devices_and_advertisement_data=bluez_cache
        )

        def _deliver_bluez(dev: BLEDevice, adv: AdvertisementData) -> None:
            bluez_cache[dev.address] = (dev, adv)
            host_s3._async_detection_callback(dev, adv)

        backend = BleakScannerBlueZDBus(_deliver_bluez, None, "active", bluez={})
        bluez = BlueZManager()
        adapter_path = "/org/bluez/hci0"
        dev_path = f"{adapter_path}/dev_{addr_s3_bluez.replace(':', '_')}"
        dev_iface = "org.bluez.Device1"
        bluez._advertisement_callbacks[adapter_path].append(backend._handle_advertising_data)
        bluez._properties[dev_path] = {
            dev_iface: {
                "Address": addr_s3_bluez,
                "Adapter": adapter_path,
                "Alias": "Ceily-BlueZ",
                "RSSI": -85,
                "ManufacturerData": {wire.MANUFACTURER_ID: b"\x01"},
            }
        }
        bluez._run_advertisement_callbacks(dev_path, bluez._properties[dev_path][dev_iface])
        unwatch_s3_bluez = _watch_address(addr_s3_bluez)

        # BlueZ name-only PropertiesChanged replays cached 0xFFFF=0x01; must remain LOCKED.
        name_signal = Message.new_signal(
            dev_path,
            "org.freedesktop.DBus.Properties",
            "PropertiesChanged",
            "sa{sv}as",
            [dev_iface, {"Name": Variant("s", "Ceily-LateName")}, []],
        )
        bluez._parse_msg(name_signal)
        client_s3_bluez = _make_p2_client()
        coord_s3_bluez, _st, pos_s3_bluez, _tr = _make_coordinator(
            client_s3_bluez, variant=app.MODEL_CEILY, address=addr_s3_bluez, hass=hass
        )
        await stagehands_pairing.async_confirm_pairing_mode(hass, coord_s3_bluez)  # type: ignore[arg-type]
        ctrl_s3_bluez = StagehandsController(coord_s3_bluez, app.CEILY)
        session_s3_bluez = await _connect(ctrl_s3_bluez, client_s3_bluez, pos_s3_bluez)
        session_s3_bluez.async_require_native_bond.assert_not_awaited()
        assert ctrl_s3_bluez.protocol_diagnostics["pairing_mode"] == "locked"

        # Now the weaker local HaScanner receives packet-level raw PAIRING_ACTIVE (MGMT side
        # channel) during before_connect while proxy_s3 stays silent -> confirms and bonds.
        client_s3_live = _make_p2_client()
        coord_s3_live, _st, pos_s3_live, _tr = _make_coordinator(
            client_s3_live, variant=app.MODEL_CEILY, address=addr_s3_bluez, hass=hass
        )

        async def _emit_local_raw_pairing() -> None:
            await asyncio.sleep(0.01)
            host_s3._async_on_raw_advertisement(
                addr_s3_bluez,
                -85,
                bytes([0x04, 0xFF, 0xFF, 0xFF, 0x01]),
                {},
                advertisement_time_marker(),
            )

        emit_task = asyncio.create_task(_emit_local_raw_pairing())
        await stagehands_pairing.async_confirm_pairing_mode(hass, coord_s3_live)  # type: ignore[arg-type]
        await emit_task

        ctrl_s3_live = StagehandsController(coord_s3_live, app.CEILY)
        session_s3_live = await _connect(ctrl_s3_live, client_s3_live, pos_s3_live)
        session_s3_live.async_require_native_bond.assert_awaited_once()
        assert ctrl_s3_live.protocol_diagnostics["pairing_mode"] == "pairing_active"

        # Also verify that if host_s3 receives raw PAIRING_ACTIVE followed by a raw name-only
        # packet while host_s3.scanner's Bleak cache still holds stale LOCKED, cache folding uses
        # the coherent MGMT snapshot instead of mixing stale Bleak LOCKED with the raw scan-rsp.
        addr_s3_mgmt_mix = "AA:BB:CC:DD:EE:46"
        stale_bleak_dev = BLEDevice(addr_s3_mgmt_mix, "Ceily-Mix", {"source": "hci0"})
        stale_bleak_adv = AdvertisementData(
            local_name="Ceily-Mix",
            manufacturer_data={wire.MANUFACTURER_ID: b"\x00"},
            service_data={},
            service_uuids=[wire.LED_SERVICE],
            rssi=-85,
            tx_power=None,
            platform_data=(),
        )
        host_s3.scanner = SimpleNamespace(  # type: ignore[assignment]
            discovered_devices_and_advertisement_data={
                addr_s3_mgmt_mix: (stale_bleak_dev, stale_bleak_adv)
            }
        )
        unwatch_s3_mix = _watch_address(addr_s3_mgmt_mix)
        try:
            host_s3._async_on_raw_advertisement(
                addr_s3_mgmt_mix,
                -85,
                bytes([0x04, 0xFF, 0xFF, 0xFF, 0x01]),
                {},
                advertisement_time_marker(),
            )
            host_s3._async_on_raw_advertisement(
                addr_s3_mgmt_mix,
                -85,
                bytes([0x09, 0x09]) + b"Ceily-Mix",
                {},
                advertisement_time_marker() + 0.01,
            )
            client_s3_mix = _make_p2_client()
            coord_s3_mix, _st, pos_s3_mix, _tr = _make_coordinator(
                client_s3_mix, variant=app.MODEL_CEILY, address=addr_s3_mgmt_mix, hass=hass
            )
            await stagehands_pairing.async_confirm_pairing_mode(hass, coord_s3_mix)  # type: ignore[arg-type]
            ctrl_s3_mix = StagehandsController(coord_s3_mix, app.CEILY)
            session_s3_mix = await _connect(ctrl_s3_mix, client_s3_mix, pos_s3_mix)
            session_s3_mix.async_require_native_bond.assert_awaited_once()
            assert ctrl_s3_mix.protocol_diagnostics["pairing_mode"] == "pairing_active"
        finally:
            unwatch_s3_mix()

        # Pre-watcher weaker local HaScanner with packet-level raw PAIRING_ACTIVE (MGMT side
        # channel) beats stronger proxy's older raw LOCKED immediately, even without Bleak cache.
        addr_s3_raw = "AA:BB:CC:DD:EE:47"
        host_s3.scanner = None
        proxy_s3._async_on_raw_advertisement(
            addr_s3_raw, -45, bytes([0x04, 0xFF, 0xFF, 0xFF, 0x00]), {}, t0 - 10.0
        )
        host_s3._async_on_raw_advertisement(
            addr_s3_raw, -85, bytes([0x04, 0xFF, 0xFF, 0xFF, 0x01]), {}, t0 - 5.0
        )
        unwatch_s3_raw = _watch_address(addr_s3_raw)
        try:
            client_s3_raw = _make_p2_client()
            coord_s3_raw, _st, pos_s3_raw, _tr = _make_coordinator(
                client_s3_raw, variant=app.MODEL_CEILY, address=addr_s3_raw, hass=hass
            )
            await stagehands_pairing.async_confirm_pairing_mode(hass, coord_s3_raw)  # type: ignore[arg-type]
            ctrl_s3_raw = StagehandsController(coord_s3_raw, app.CEILY)
            session_s3_raw = await _connect(ctrl_s3_raw, client_s3_raw, pos_s3_raw)
            session_s3_raw.async_require_native_bond.assert_awaited_once()
            assert ctrl_s3_raw.protocol_diagnostics["pairing_mode"] == "pairing_active"
        finally:
            unwatch_s3_raw()

        # Restored MGMT PAIRING_ACTIVE snapshot followed by Bleak fallback LOCKED on the same
        # HaScanner (strictly newer parsed service-info report) must return LOCKED, not bond.
        addr_s3_fallback = "AA:BB:CC:DD:EE:52"
        host_s3._async_on_raw_advertisement(
            addr_s3_fallback,
            -70,
            bytes([0x04, 0xFF, 0xFF, 0xFF, 0x01]),
            {},
            t0 - 10.0,
        )
        fb_dev = BLEDevice(addr_s3_fallback, "Ceily-Fallback", {"source": "hci0"})
        fb_adv = AdvertisementData(
            local_name="Ceily-Fallback",
            manufacturer_data={wire.MANUFACTURER_ID: b"\x00"},
            service_data={},
            service_uuids=[wire.LED_SERVICE],
            rssi=-70,
            tx_power=None,
            platform_data=(),
        )
        host_s3.scanner = SimpleNamespace(  # type: ignore[assignment]
            discovered_devices_and_advertisement_data={addr_s3_fallback: (fb_dev, fb_adv)}
        )
        host_s3._async_detection_callback(fb_dev, fb_adv)
        unwatch_s3_fb = _watch_address(addr_s3_fallback)
        try:
            client_s3_fb = _make_p2_client()
            coord_s3_fb, _st, pos_s3_fb, _tr = _make_coordinator(
                client_s3_fb, variant=app.MODEL_CEILY, address=addr_s3_fallback, hass=hass
            )
            await stagehands_pairing.async_confirm_pairing_mode(hass, coord_s3_fb)  # type: ignore[arg-type]
            ctrl_s3_fb = StagehandsController(coord_s3_fb, app.CEILY)
            session_s3_fb = await _connect(ctrl_s3_fb, client_s3_fb, pos_s3_fb)
            session_s3_fb.async_require_native_bond.assert_not_awaited()
            assert ctrl_s3_fb.protocol_diagnostics["pairing_mode"] == "locked"
        finally:
            unwatch_s3_fb()

        # Restored MGMT PAIRING_ACTIVE snapshot + Bleak fallback LOCKED on the weaker local
        # HaScanner while a stronger connectable proxy owns BOTH HA merged caches with older
        # PAIRING_ACTIVE: order is unknown, so startup requires fresh packet-level confirmation
        # (failing safe to LOCKED without it, and bonding once a fresh raw PAIRING_ACTIVE arrives).
        addr_s3_proxy_own = "AA:BB:CC:DD:EE:53"
        proxy_s3._async_on_raw_advertisement(
            addr_s3_proxy_own,
            -45,
            bytes([0x04, 0xFF, 0xFF, 0xFF, 0x01]),
            {},
            t0 - 20.0,
        )
        host_s3._async_on_raw_advertisement(
            addr_s3_proxy_own,
            -85,
            bytes([0x04, 0xFF, 0xFF, 0xFF, 0x01]),
            {},
            t0 - 10.0,
        )
        fb_own_dev = BLEDevice(addr_s3_proxy_own, "Ceily-ProxyOwn", {"source": "hci0"})
        fb_own_adv = AdvertisementData(
            local_name="Ceily-ProxyOwn",
            manufacturer_data={wire.MANUFACTURER_ID: b"\x00"},
            service_data={},
            service_uuids=[wire.LED_SERVICE],
            rssi=-85,
            tx_power=None,
            platform_data=(),
        )
        host_s3.scanner = SimpleNamespace(  # type: ignore[assignment]
            discovered_devices_and_advertisement_data={
                addr_s3_proxy_own: (fb_own_dev, fb_own_adv)
            }
        )
        host_s3._async_detection_callback(fb_own_dev, fb_own_adv)
        # Confirm stronger proxy owns both HA merged caches with PAIRING_ACTIVE.
        merged_own_conn = bluetooth.async_last_service_info(hass, addr_s3_proxy_own, connectable=True)
        merged_own_all = bluetooth.async_last_service_info(hass, addr_s3_proxy_own, connectable=False)
        assert merged_own_conn is not None and merged_own_conn.source == "p-s3"
        assert merged_own_all is not None and merged_own_all.source == "p-s3"

        unwatch_s3_own = _watch_address(addr_s3_proxy_own)
        try:
            # Without fresh packet-level confirmation, Bleak/MGMT disagreement fails safe to LOCKED.
            client_own_no = _make_p2_client()
            coord_own_no, _st, pos_own_no, _tr = _make_coordinator(
                client_own_no, variant=app.MODEL_CEILY, address=addr_s3_proxy_own, hass=hass
            )
            await stagehands_pairing.async_confirm_pairing_mode(hass, coord_own_no)  # type: ignore[arg-type]
            ctrl_own_no = StagehandsController(coord_own_no, app.CEILY)
            session_own_no = await _connect(ctrl_own_no, client_own_no, pos_own_no)
            session_own_no.async_require_native_bond.assert_not_awaited()
            assert ctrl_own_no.protocol_diagnostics["pairing_mode"] == "locked"

            # Once a fresh raw PAIRING_ACTIVE packet arrives during confirmation, bonding succeeds.
            client_own_yes = _make_p2_client()
            coord_own_yes, _st, pos_own_yes, _tr = _make_coordinator(
                client_own_yes, variant=app.MODEL_CEILY, address=addr_s3_proxy_own, hass=hass
            )

            async def _emit_fresh_raw_active() -> None:
                await asyncio.sleep(0.01)
                host_s3._async_on_raw_advertisement(
                    addr_s3_proxy_own,
                    -85,
                    bytes([0x04, 0xFF, 0xFF, 0xFF, 0x01]),
                    {},
                    advertisement_time_marker(),
                )

            confirm_own = asyncio.create_task(_emit_fresh_raw_active())
            await stagehands_pairing.async_confirm_pairing_mode(hass, coord_own_yes)  # type: ignore[arg-type]
            await confirm_own
            ctrl_own_yes = StagehandsController(coord_own_yes, app.CEILY)
            session_own_yes = await _connect(ctrl_own_yes, client_own_yes, pos_own_yes)
            session_own_yes.async_require_native_bond.assert_awaited_once()
            assert ctrl_own_yes.protocol_diagnostics["pairing_mode"] == "pairing_active"
        finally:
            unwatch_s3_own()

        # Round 12 case A: Both MGMT and Bleak caches present on host_s3 — MGMT holds LOCKED,
        # Bleak cache already holds PAIRING_ACTIVE. A BlueZ name-only PropertiesChanged replays
        # Bleak's cached PAIRING_ACTIVE and must compare against the previous Bleak payload
        # (not MGMT's LOCKED), staying LOCKED instead of falsely confirming PAIRING_ACTIVE.
        addr_r12_a = "AA:BB:CC:DD:EE:54"
        host_s3._async_on_raw_advertisement(
            addr_r12_a, -75, bytes([0x04, 0xFF, 0xFF, 0xFF, 0x00]), {}, t0 - 10.0
        )
        r12a_cache: dict[str, tuple[BLEDevice, AdvertisementData]] = {}
        host_s3.scanner = SimpleNamespace(  # type: ignore[assignment]
            discovered_devices_and_advertisement_data=r12a_cache
        )

        def _deliver_r12a(dev: BLEDevice, adv: AdvertisementData) -> None:
            r12a_cache[dev.address] = (dev, adv)
            host_s3._async_detection_callback(dev, adv)

        backend_r12a = BleakScannerBlueZDBus(_deliver_r12a, None, "active", bluez={})
        bluez_r12a = BlueZManager()
        r12a_path = f"{adapter_path}/dev_{addr_r12_a.replace(':', '_')}"
        bluez_r12a._advertisement_callbacks[adapter_path].append(
            backend_r12a._handle_advertising_data
        )
        bluez_r12a._properties[r12a_path] = {
            dev_iface: {
                "Address": addr_r12_a,
                "Adapter": adapter_path,
                "Alias": "Ceily-R12A",
                "RSSI": -75,
                "ManufacturerData": {wire.MANUFACTURER_ID: b"\x01"},
            }
        }
        bluez_r12a._run_advertisement_callbacks(r12a_path, bluez_r12a._properties[r12a_path][dev_iface])
        unwatch_r12_a = _watch_address(addr_r12_a)
        try:
            bluez_r12a._parse_msg(
                Message.new_signal(
                    r12a_path,
                    "org.freedesktop.DBus.Properties",
                    "PropertiesChanged",
                    "sa{sv}as",
                    [dev_iface, {"Name": Variant("s", "Ceily-R12A-LateName")}, []],
                )
            )
            client_r12a = _make_p2_client()
            coord_r12a, _st, pos_r12a, _tr = _make_coordinator(
                client_r12a, variant=app.MODEL_CEILY, address=addr_r12_a, hass=hass
            )
            await stagehands_pairing.async_confirm_pairing_mode(hass, coord_r12a)  # type: ignore[arg-type]
            ctrl_r12a = StagehandsController(coord_r12a, app.CEILY)
            session_r12a = await _connect(ctrl_r12a, client_r12a, pos_r12a)
            session_r12a.async_require_native_bond.assert_not_awaited()
            assert ctrl_r12a.protocol_diagnostics["pairing_mode"] == "locked"
        finally:
            unwatch_r12_a()

        # Round 12 case B: Both MGMT and Bleak caches present on host_s3 — MGMT holds
        # PAIRING_ACTIVE while Bleak cache holds LOCKED. A genuine Bleak transition from LOCKED
        # to PAIRING_ACTIVE compares against Bleak's prior LOCKED payload (not MGMT's
        # PAIRING_ACTIVE), confirming PAIRING_ACTIVE and bonding.
        addr_r12_b = "AA:BB:CC:DD:EE:55"
        host_s3._async_on_raw_advertisement(
            addr_r12_b, -75, bytes([0x04, 0xFF, 0xFF, 0xFF, 0x01]), {}, t0 - 10.0
        )
        r12b_dev = BLEDevice(addr_r12_b, "Ceily-R12B", {"source": "hci0"})
        r12b_locked_adv = AdvertisementData(
            local_name="Ceily-R12B",
            manufacturer_data={wire.MANUFACTURER_ID: b"\x00"},
            service_data={},
            service_uuids=[wire.LED_SERVICE],
            rssi=-75,
            tx_power=None,
            platform_data=(),
        )
        r12b_active_adv = AdvertisementData(
            local_name="Ceily-R12B",
            manufacturer_data={wire.MANUFACTURER_ID: b"\x01"},
            service_data={},
            service_uuids=[wire.LED_SERVICE],
            rssi=-75,
            tx_power=None,
            platform_data=(),
        )
        host_s3.scanner = SimpleNamespace(  # type: ignore[assignment]
            discovered_devices_and_advertisement_data={addr_r12_b: (r12b_dev, r12b_locked_adv)}
        )
        unwatch_r12_b = _watch_address(addr_r12_b)
        try:
            client_r12b = _make_p2_client()
            coord_r12b, _st, pos_r12b, _tr = _make_coordinator(
                client_r12b, variant=app.MODEL_CEILY, address=addr_r12_b, hass=hass
            )

            async def _emit_bleak_transition() -> None:
                await asyncio.sleep(0.01)
                host_s3.scanner = SimpleNamespace(  # type: ignore[assignment]
                    discovered_devices_and_advertisement_data={
                        addr_r12_b: (r12b_dev, r12b_active_adv)
                    }
                )
                host_s3._async_detection_callback(r12b_dev, r12b_active_adv)

            trans_task = asyncio.create_task(_emit_bleak_transition())
            await stagehands_pairing.async_confirm_pairing_mode(hass, coord_r12b)  # type: ignore[arg-type]
            await trans_task

            ctrl_r12b = StagehandsController(coord_r12b, app.CEILY)
            session_r12b = await _connect(ctrl_r12b, client_r12b, pos_r12b)
            session_r12b.async_require_native_bond.assert_awaited_once()
            assert ctrl_r12b.protocol_diagnostics["pairing_mode"] == "pairing_active"
        finally:
            unwatch_r12_b()
    finally:
        if unwatch_s3_bluez is not None:
            unwatch_s3_bluez()
        remove_proxy_s3()
        remove_host_s3()

    # Case 2 (Pre-watcher S8): Parsed proxy carried forward stale PAIRING_ACTIVE on a name-only
    # update BEFORE watcher started while raw proxy held newer LOCKED. Without live confirmation,
    # startup refuses to bond (even if another parsed carry-forward arrives during confirmation).
    addr_s8 = "AA:BB:CC:DD:EE:49"
    p_parsed = BaseHaRemoteScanner(
        "p-parsed", "p-parsed", HaBluetoothConnector(Mock(), "p-parsed", lambda: True), connectable=True
    )
    p_raw = BaseHaRemoteScanner(
        "p-raw", "p-raw", HaBluetoothConnector(Mock(), "p-raw", lambda: True), connectable=True
    )
    remove_parsed = manager.async_register_scanner(p_parsed)
    remove_raw = manager.async_register_scanner(p_raw)
    unwatch_s8 = None
    try:
        t0 = advertisement_time_marker()
        p_parsed._async_on_advertisement(
            addr_s8, -50, "Ceily-S8", [wire.LED_SERVICE], {}, {wire.MANUFACTURER_ID: b"\x01"}, None, {}, t0 - 30.0
        )
        p_raw._async_on_raw_advertisement(
            addr_s8, -70, bytes([0x04, 0xFF, 0xFF, 0xFF, 0x00]), {}, t0 - 20.0
        )
        # Name-only carry-forward before watcher starts bumps parsed proxy's timestamp to t0 - 5.
        p_parsed._async_on_advertisement(
            addr_s8, -50, "Ceily-S8-Named", [], {}, {}, None, {}, t0 - 5.0
        )
        unwatch_s8 = _watch_address(addr_s8)

        client_s8 = _make_p2_client()
        coord_s8, _st, pos_s8, _tr = _make_coordinator(
            client_s8, variant=app.MODEL_CEILY, address=addr_s8, hass=hass
        )

        # Even if parsed proxy sends another carry-forward during confirmation, it cannot confirm.
        async def _emit_carry_forward() -> None:
            await asyncio.sleep(0.01)
            p_parsed._async_on_advertisement(
                addr_s8,
                -50,
                "Ceily-S8-Named",
                [],
                {},
                {},
                None,
                {},
                advertisement_time_marker(),
            )

        emit_cf = asyncio.create_task(_emit_carry_forward())
        await stagehands_pairing.async_confirm_pairing_mode(hass, coord_s8)  # type: ignore[arg-type]
        await emit_cf

        ctrl_s8 = StagehandsController(coord_s8, app.CEILY)
        session_s8 = await _connect(ctrl_s8, client_s8, pos_s8)
        session_s8.async_require_native_bond.assert_not_awaited()
        assert ctrl_s8.protocol_diagnostics["pairing_mode"] == "locked"
    finally:
        if unwatch_s8 is not None:
            unwatch_s8()
        remove_raw()
        remove_parsed()

    # Case 3 (Pre-watcher S10): Raw proxy received LOCKED then raw name-only BEFORE watcher started
    # while another raw proxy held older PAIRING_ACTIVE. Ambiguous without confirmation -> no bond.
    addr_s10 = "AA:BB:CC:DD:EE:4A"
    r1 = BaseHaRemoteScanner(
        "r1-s10", "r1-s10", HaBluetoothConnector(Mock(), "r1-s10", lambda: True), connectable=True
    )
    r2 = BaseHaRemoteScanner(
        "r2-s10", "r2-s10", HaBluetoothConnector(Mock(), "r2-s10", lambda: True), connectable=True
    )
    remove_r1 = manager.async_register_scanner(r1)
    remove_r2 = manager.async_register_scanner(r2)
    unwatch_s10 = None
    try:
        t0 = advertisement_time_marker()
        r2._async_on_raw_advertisement(
            addr_s10, -70, bytes([0x04, 0xFF, 0xFF, 0xFF, 0x01]), {}, t0 - 30.0
        )
        r1._async_on_raw_advertisement(
            addr_s10, -50, bytes([0x04, 0xFF, 0xFF, 0xFF, 0x00]), {}, t0 - 20.0
        )
        r1._async_on_raw_advertisement(
            addr_s10, -50, bytes([0x09, 0x09]) + b"Ceily-10", {}, t0 - 5.0
        )
        unwatch_s10 = _watch_address(addr_s10)

        client_s10 = _make_p2_client()
        coord_s10, _st, pos_s10, _tr = _make_coordinator(
            client_s10, variant=app.MODEL_CEILY, address=addr_s10, hass=hass
        )
        await stagehands_pairing.async_confirm_pairing_mode(hass, coord_s10)  # type: ignore[arg-type]
        ctrl_s10 = StagehandsController(coord_s10, app.CEILY)
        session_s10 = await _connect(ctrl_s10, client_s10, pos_s10)
        session_s10.async_require_native_bond.assert_not_awaited()
        assert ctrl_s10.protocol_diagnostics["pairing_mode"] == "locked"
    finally:
        if unwatch_s10 is not None:
            unwatch_s10()
        remove_r2()
        remove_r1()

    # Case 4 (Live S11 + TTL expiry): Watcher is running. Parsed proxy A sees LOCKED, proxy B sees
    # PAIRING_ACTIVE, then parsed proxy A receives a fresh LOCKED. Ambiguity prevents bonding
    # unless PAIRING_ACTIVE is freshly confirmed. Also verify stale observations expire past TTL
    # without letting a later carried-forward parsed packet masquerade as a first sighting.
    addr_s11 = "AA:BB:CC:DD:EE:4B"
    unwatch_s11 = _watch_address(addr_s11)
    p_a = BaseHaRemoteScanner(
        "pA-s11", "pA-s11", HaBluetoothConnector(Mock(), "pA-s11", lambda: True), connectable=True
    )
    p_b = BaseHaRemoteScanner(
        "pB-s11", "pB-s11", HaBluetoothConnector(Mock(), "pB-s11", lambda: True), connectable=True
    )
    remove_pa = manager.async_register_scanner(p_a)
    remove_pb = manager.async_register_scanner(p_b)
    try:
        t0 = advertisement_time_marker()
        p_a._async_on_advertisement(
            addr_s11, -55, "Ceily-11", [wire.LED_SERVICE], {}, {wire.MANUFACTURER_ID: b"\x00"}, None, {}, t0 - 30.0
        )
        p_b._async_on_raw_advertisement(
            addr_s11, -60, bytes([0x04, 0xFF, 0xFF, 0xFF, 0x01]), {}, t0 - 20.0
        )
        p_a._async_on_advertisement(
            addr_s11, -55, "Ceily-11", [wire.LED_SERVICE], {}, {wire.MANUFACTURER_ID: b"\x00"}, None, {}, t0 - 5.0
        )

        client_s11 = _make_p2_client()
        coord_s11, _st, pos_s11, _tr = _make_coordinator(
            client_s11, variant=app.MODEL_CEILY, address=addr_s11, hass=hass
        )
        await stagehands_pairing.async_confirm_pairing_mode(hass, coord_s11)  # type: ignore[arg-type]
        ctrl_s11 = StagehandsController(coord_s11, app.CEILY)
        session_s11 = await _connect(ctrl_s11, client_s11, pos_s11)
        session_s11.async_require_native_bond.assert_not_awaited()
        assert ctrl_s11.protocol_diagnostics["pairing_mode"] == "locked"

        # If pB's old PAIRING_ACTIVE is expired (> TTL), pA's fresh LOCKED stands unambiguously.
        # And if pA had an expired PAIRING_ACTIVE, a later carried-forward parsed packet keeps
        # its original exact_seen_at rather than pretending to be a brand-new live sighting.
        addr_ttl = "AA:BB:CC:DD:EE:4C"
        unwatch_ttl = _watch_address(addr_ttl)
        try:
            p_a._async_on_advertisement(
                addr_ttl,
                -55,
                "Ceily-TTL",
                [wire.LED_SERVICE],
                {},
                {wire.MANUFACTURER_ID: b"\x01"},
                None,
                {},
                t0 - 120.0,
            )
            p_b._async_on_raw_advertisement(
                addr_ttl, -60, bytes([0x04, 0xFF, 0xFF, 0xFF, 0x00]), {}, t0 - 10.0
            )
            # Carried-forward parsed repeat from p_a at t0 - 2 does NOT promote to exact_seen_at.
            p_a._async_on_advertisement(
                addr_ttl,
                -55,
                "Ceily-TTL",
                [wire.LED_SERVICE],
                {},
                {wire.MANUFACTURER_ID: b"\x01"},
                None,
                {},
                t0 - 2.0,
            )
            client_ttl = _make_p2_client()
            coord_ttl, _st2, pos_ttl, _tr2 = _make_coordinator(
                client_ttl, variant=app.MODEL_CEILY, address=addr_ttl, hass=hass
            )
            await stagehands_pairing.async_confirm_pairing_mode(hass, coord_ttl)  # type: ignore[arg-type]
            ctrl_ttl = StagehandsController(coord_ttl, app.CEILY)
            session_ttl = await _connect(ctrl_ttl, client_ttl, pos_ttl)
            session_ttl.async_require_native_bond.assert_not_awaited()
            assert ctrl_ttl.protocol_diagnostics["pairing_mode"] == "locked"
        finally:
            unwatch_ttl()
    finally:
        unwatch_s11()
        remove_pb()
        remove_pa()

    # Case 5 (S12): A cached pre-connect PAIRING_ACTIVE decision (both from unambiguous
    # evaluation and from live confirmation wait) is superseded when a newer raw LOCKED
    # packet arrives before controller startup (with or without an active watcher).
    addr_s12 = "AA:BB:CC:DD:EE:4D"
    p_s12_a = BaseHaRemoteScanner(
        "p12-a", "p12-a", HaBluetoothConnector(Mock(), "p12-a", lambda: True), connectable=True
    )
    p_s12_b = BaseHaRemoteScanner(
        "p12-b", "p12-b", HaBluetoothConnector(Mock(), "p12-b", lambda: True), connectable=True
    )
    remove_12a = manager.async_register_scanner(p_s12_a)
    remove_12b = manager.async_register_scanner(p_s12_b)
    unwatch_s12 = None
    try:
        # Subcase 5a: Unambiguous pre-connect PAIRING_ACTIVE followed by newer raw LOCKED.
        t0 = advertisement_time_marker()
        p_s12_a._async_on_raw_advertisement(
            addr_s12, -55, bytes([0x04, 0xFF, 0xFF, 0xFF, 0x01]), {}, t0 - 5.0
        )
        unwatch_s12 = _watch_address(addr_s12)
        client_12a = _make_p2_client()
        coord_12a, _st, pos_12a, _tr = _make_coordinator(
            client_12a, variant=app.MODEL_CEILY, address=addr_s12, hass=hass
        )
        await stagehands_pairing.async_confirm_pairing_mode(hass, coord_12a)  # type: ignore[arg-type]
        # Newer raw LOCKED arrives before async_on_connect runs.
        p_s12_b._async_on_raw_advertisement(
            addr_s12, -60, bytes([0x04, 0xFF, 0xFF, 0xFF, 0x00]), {}, advertisement_time_marker() + 0.05
        )
        ctrl_12a = StagehandsController(coord_12a, app.CEILY)
        session_12a = await _connect(ctrl_12a, client_12a, pos_12a)
        session_12a.async_require_native_bond.assert_not_awaited()
        assert ctrl_12a.protocol_diagnostics["pairing_mode"] == "locked"
    finally:
        if unwatch_s12 is not None:
            unwatch_s12()
        remove_12b()
        remove_12a()

    # Subcase 5b: Ambiguous pre-watcher state confirmed as PAIRING_ACTIVE during before_connect
    # (temporary tracker, no watcher), then superseded by a newer raw LOCKED in scanner cache
    # before async_on_connect runs (even while an untimed scanner keeps the cache conflicted).
    addr_s12b = "AA:BB:CC:DD:EE:4E"
    r_12a = BaseHaRemoteScanner(
        "r12-a", "r12-a", HaBluetoothConnector(Mock(), "r12-a", lambda: True), connectable=True
    )
    r_12b = BaseHaRemoteScanner(
        "r12-b", "r12-b", HaBluetoothConnector(Mock(), "r12-b", lambda: True), connectable=True
    )
    r_12c = BaseHaRemoteScanner(
        "r12-c", "r12-c", HaBluetoothConnector(Mock(), "r12-c", lambda: True), connectable=True
    )
    remove_r12a = manager.async_register_scanner(r_12a)
    remove_r12b = manager.async_register_scanner(r_12b)
    remove_r12c = manager.async_register_scanner(r_12c)
    try:
        t0 = advertisement_time_marker()
        # r_12a has untimed LOCKED (raw LOCKED followed by raw name-only); r_12b has older PAIRING_ACTIVE.
        r_12b._async_on_raw_advertisement(
            addr_s12b, -65, bytes([0x04, 0xFF, 0xFF, 0xFF, 0x01]), {}, t0 - 20.0
        )
        r_12a._async_on_raw_advertisement(
            addr_s12b, -55, bytes([0x04, 0xFF, 0xFF, 0xFF, 0x00]), {}, t0 - 15.0
        )
        r_12a._async_on_raw_advertisement(
            addr_s12b, -55, bytes([0x09, 0x09]) + b"Ceily-12", {}, t0 - 5.0
        )
        client_12b = _make_p2_client()
        coord_12b, _st, pos_12b, _tr = _make_coordinator(
            client_12b, variant=app.MODEL_CEILY, address=addr_s12b, hass=hass
        )

        async def _emit_confirm_then_locked() -> None:
            await asyncio.sleep(0.01)
            r_12b._async_on_raw_advertisement(
                addr_s12b,
                -65,
                bytes([0x04, 0xFF, 0xFF, 0xFF, 0x01]),
                {},
                advertisement_time_marker() + 0.01,
            )

        confirm_task = asyncio.create_task(_emit_confirm_then_locked())
        await stagehands_pairing.async_confirm_pairing_mode(hass, coord_12b)  # type: ignore[arg-type]
        await confirm_task

        # After before_connect resolves PAIRING_ACTIVE (temporary watcher stays active), a newer
        # raw LOCKED followed by a raw name-only packet on the confirming source itself supersedes
        # PAIRING_ACTIVE and cleans up the temporary watcher once read_pairing_mode runs.
        r_12b._async_on_raw_advertisement(
            addr_s12b,
            -65,
            bytes([0x04, 0xFF, 0xFF, 0xFF, 0x00]),
            {},
            advertisement_time_marker() + 0.05,
        )
        r_12b._async_on_raw_advertisement(
            addr_s12b,
            -65,
            bytes([0x09, 0x09]) + b"Ceily-12",
            {},
            advertisement_time_marker() + 0.06,
        )
        ctrl_12b = StagehandsController(coord_12b, app.CEILY)
        session_12b = await _connect(ctrl_12b, client_12b, pos_12b)
        session_12b.async_require_native_bond.assert_not_awaited()
        assert ctrl_12b.protocol_diagnostics["pairing_mode"] == "locked"
        trackers_map = stagehands_pairing.domain_value(hass, stagehands_pairing._PAIRING_TRACKERS)
        assert trackers_map is None or addr_s12b not in trackers_map

        # Cleanup callback returned by before_connect tears down temporary watcher on connect
        # failure or cancellation before read_pairing_mode is ever reached.
        cleanup_12 = await stagehands_pairing.async_confirm_pairing_mode(hass, coord_12b)  # type: ignore[arg-type]
        assert cleanup_12 is not None
        assert addr_s12b in (
            stagehands_pairing.domain_value(hass, stagehands_pairing._PAIRING_TRACKERS) or {}
        )
        cleanup_12()
        assert addr_s12b not in (
            stagehands_pairing.domain_value(hass, stagehands_pairing._PAIRING_TRACKERS) or {}
        )

        # End-to-end through coordinator.async_connect(): connect failure cleans up temporary
        # watcher in coordinator_connection.py's finally block.
        fail_entry = MockConfigEntry(
            domain=DOMAIN,
            title="Ceily-12-Cleanup",
            data={
                CONF_ADDRESS: addr_s12b,
                CONF_NAME: "Ceily-12-Cleanup",
                CONF_BED_TYPE: BED_TYPE_STAGEHANDS,
                CONF_PROTOCOL_VARIANT: app.MODEL_CEILY,
                CONF_BLE_DEVICE_NAME: "Ceily-12-Cleanup",
            },
            unique_id=addr_s12b,
        )
        fail_entry.add_to_hass(hass)
        fail_coord = AdjustableBedCoordinator(hass, fail_entry)
        fake_adapter = MagicMock()
        fake_adapter.device = BLEDevice(addr_s12b, "Ceily-12-Cleanup", {"source": "r12-a"})
        fake_adapter.source = "r12-a"
        fake_adapter.rssi = -55
        fake_adapter.connectable = True
        fake_adapter.available_sources = ["r12-a"]
        with (
            patch(
                "custom_components.adjustable_bed.coordinator_connection.select_adapter",
                new_callable=AsyncMock,
                return_value=fake_adapter,
            ),
            patch(
                "custom_components.adjustable_bed.coordinator_connection.establish_connection",
                new_callable=AsyncMock,
                side_effect=asyncio.CancelledError,
            ),
            pytest.raises(asyncio.CancelledError),
        ):
            await fail_coord.async_connect()
        assert addr_s12b not in (
            stagehands_pairing.domain_value(hass, stagehands_pairing._PAIRING_TRACKERS) or {}
        )
        assert not manager._advertisement_callbacks.get(addr_s12b)
        await fail_coord.async_shutdown()
    finally:
        remove_r12c()
        remove_r12b()
        remove_r12a()

    # Subcase 5c (S8 regression guard): After a parsed scanner changes in cache from LOCKED to
    # stale PAIRING_ACTIVE carried forward by a name-only update, cache folding keeps it inexact
    # so it cannot override a newer raw LOCKED on another scanner.
    addr_s8_reg = "AA:BB:CC:DD:EE:50"
    p_reg_parsed = BaseHaRemoteScanner(
        "p-reg-parsed",
        "p-reg-parsed",
        HaBluetoothConnector(Mock(), "p-reg-parsed", lambda: True),
        connectable=True,
    )
    p_reg_raw = BaseHaRemoteScanner(
        "p-reg-raw",
        "p-reg-raw",
        HaBluetoothConnector(Mock(), "p-reg-raw", lambda: True),
        connectable=True,
    )
    remove_reg_parsed = manager.async_register_scanner(p_reg_parsed)
    remove_reg_raw = manager.async_register_scanner(p_reg_raw)
    try:
        t0 = advertisement_time_marker()
        p_reg_parsed._async_on_advertisement(
            addr_s8_reg, -55, "Ceily-Reg", [wire.LED_SERVICE], {}, {wire.MANUFACTURER_ID: b"\x00"}, None, {}, t0 - 30.0
        )
        by_source_reg: dict[str, Any] = {}
        stagehands_pairing._record_observation(
            by_source_reg,
            source="p-reg-parsed",
            raw=None,
            mfg_data={wire.MANUFACTURER_ID: b"\x00"},
            seen_at=t0 - 30.0,
            connectable=True,
            live=True,
            now=t0,
        )
        # Parsed scanner receives older PAIRING_ACTIVE, raw scanner receives newer LOCKED, then
        # parsed scanner receives a name-only carry-forward with timestamp newer than raw LOCKED.
        p_reg_parsed._async_on_advertisement(
            addr_s8_reg, -55, "Ceily-Reg", [wire.LED_SERVICE], {}, {wire.MANUFACTURER_ID: b"\x01"}, None, {}, t0 - 20.0
        )
        p_reg_raw._async_on_raw_advertisement(
            addr_s8_reg, -65, bytes([0x04, 0xFF, 0xFF, 0xFF, 0x00]), {}, t0 - 10.0
        )
        p_reg_parsed._async_on_advertisement(
            addr_s8_reg, -55, "Ceily-Reg-Named", [], {}, {}, None, {}, t0 - 2.0
        )
        stagehands_pairing._collect_cache_observations(hass, addr_s8_reg, by_source_reg, now=t0)
        assert by_source_reg["p-reg-parsed"].exact_seen_at is None
        assessment_reg = stagehands_pairing._evaluate(by_source_reg, t0)
        assert assessment_reg.mode is not wire.PairingMode.PAIRING_ACTIVE
    finally:
        remove_reg_raw()
        remove_reg_parsed()

    # Case 6 (S13): Single parsed scanner with 120s-old PAIRING_ACTIVE mode evidence cannot be
    # revived by a fresh name-only update carrying forward 0xFFFF=0x01 — both when watched and
    # when watch_pairing_mode starts AFTER the name-only update. Fresh mode evidence (such as a
    # LOCKED -> PAIRING_ACTIVE transition) is required before bonding again.
    addr_s13 = "AA:BB:CC:DD:EE:4F"
    p_s13 = BaseHaRemoteScanner(
        "p-s13", "p-s13", HaBluetoothConnector(Mock(), "p-s13", lambda: True), connectable=True
    )
    remove_s13 = manager.async_register_scanner(p_s13)
    unwatch_s13 = _watch_address(addr_s13)
    unwatch_s13_pre = None
    try:
        t0 = advertisement_time_marker()
        p_s13._async_on_advertisement(
            addr_s13,
            -55,
            "Ceily-13",
            [wire.LED_SERVICE],
            {},
            {wire.MANUFACTURER_ID: b"\x01"},
            None,
            {},
            t0 - 120.0,
        )
        # Name-only update (empty manufacturer_data) makes habluetooth carry forward 0xFFFF=0x01.
        p_s13._async_on_advertisement(
            addr_s13,
            -55,
            "Ceily-13-Named",
            [],
            {},
            {},
            None,
            {},
            t0 - 2.0,
        )
        merged_13 = bluetooth.async_last_service_info(hass, addr_s13, connectable=True)
        assert merged_13 is not None
        assert merged_13.manufacturer_data[wire.MANUFACTURER_ID] == b"\x01"
        assert merged_13.time == t0 - 2.0

        client_13 = _make_p2_client()
        coord_13, _st, pos_13, _tr = _make_coordinator(
            client_13, variant=app.MODEL_CEILY, address=addr_s13, hass=hass
        )
        await stagehands_pairing.async_confirm_pairing_mode(hass, coord_13)  # type: ignore[arg-type]
        ctrl_13 = StagehandsController(coord_13, app.CEILY)
        session_13 = await _connect(ctrl_13, client_13, pos_13)
        session_13.async_require_native_bond.assert_not_awaited()
        assert ctrl_13.protocol_diagnostics["pairing_mode"] == "locked"

        # Pre-watcher S13: watcher starts AFTER the 120s-old PAIRING_ACTIVE + name-only update.
        addr_s13_pre = "AA:BB:CC:DD:EE:51"
        p_s13._async_on_advertisement(
            addr_s13_pre,
            -55,
            "Ceily-13-Pre",
            [wire.LED_SERVICE],
            {},
            {wire.MANUFACTURER_ID: b"\x01"},
            None,
            {},
            t0 - 120.0,
        )
        p_s13._async_on_advertisement(
            addr_s13_pre,
            -55,
            "Ceily-13-Pre-Named",
            [],
            {},
            {},
            None,
            {},
            t0 - 2.0,
        )
        unwatch_s13_pre = _watch_address(addr_s13_pre)
        client_13_pre = _make_p2_client()
        coord_13_pre, _st, pos_13_pre, _tr = _make_coordinator(
            client_13_pre, variant=app.MODEL_CEILY, address=addr_s13_pre, hass=hass
        )
        await stagehands_pairing.async_confirm_pairing_mode(hass, coord_13_pre)  # type: ignore[arg-type]
        ctrl_13_pre = StagehandsController(coord_13_pre, app.CEILY)
        session_13_pre = await _connect(ctrl_13_pre, client_13_pre, pos_13_pre)
        session_13_pre.async_require_native_bond.assert_not_awaited()
        assert ctrl_13_pre.protocol_diagnostics["pairing_mode"] == "locked"

        # Round 13: Remote proxy restoring expired raw PAIRING_ACTIVE (120s old) and then
        # receiving a parsed name-only update shares one remote history and must stay LOCKED.
        addr_r13 = "AA:BB:CC:DD:EE:56"
        p_s13._async_on_raw_advertisement(
            addr_r13,
            -55,
            bytes([0x04, 0xFF, 0xFF, 0xFF, 0x01]),
            {},
            t0 - 120.0,
        )
        unwatch_r13 = _watch_address(addr_r13)
        try:
            p_s13._async_on_advertisement(
                addr_r13,
                -55,
                "Ceily-R13-Named",
                [],
                {},
                {},
                None,
                {},
                t0 - 2.0,
            )
            client_r13 = _make_p2_client()
            coord_r13, _st, pos_r13, _tr = _make_coordinator(
                client_r13, variant=app.MODEL_CEILY, address=addr_r13, hass=hass
            )
            await stagehands_pairing.async_confirm_pairing_mode(hass, coord_r13)  # type: ignore[arg-type]
            ctrl_r13 = StagehandsController(coord_r13, app.CEILY)
            session_r13 = await _connect(ctrl_r13, client_r13, pos_r13)
            session_r13.async_require_native_bond.assert_not_awaited()
            assert ctrl_r13.protocol_diagnostics["pairing_mode"] == "locked"
        finally:
            unwatch_r13()

        # Fresh mode transition (LOCKED -> PAIRING_ACTIVE) restores fresh evidence and bonds.
        p_s13._async_on_advertisement(
            addr_s13, -55, "Ceily-13", [wire.LED_SERVICE], {}, {wire.MANUFACTURER_ID: b"\x00"}, None, {}, t0 - 1.0
        )
        p_s13._async_on_advertisement(
            addr_s13, -55, "Ceily-13", [wire.LED_SERVICE], {}, {wire.MANUFACTURER_ID: b"\x01"}, None, {}, t0
        )
        client_13b = _make_p2_client()
        coord_13b, _st, pos_13b, _tr = _make_coordinator(
            client_13b, variant=app.MODEL_CEILY, address=addr_s13, hass=hass
        )
        await stagehands_pairing.async_confirm_pairing_mode(hass, coord_13b)  # type: ignore[arg-type]
        ctrl_13b = StagehandsController(coord_13b, app.CEILY)
        session_13b = await _connect(ctrl_13b, client_13b, pos_13b)
        session_13b.async_require_native_bond.assert_awaited_once()
        assert ctrl_13b.protocol_diagnostics["pairing_mode"] == "pairing_active"
    finally:
        if unwatch_s13_pre is not None:
            unwatch_s13_pre()
        unwatch_s13()
        remove_s13()


async def test_proxy_auth_failure_invalidates_marker_and_repairs_on_retry(
    hass: HomeAssistant,
) -> None:
    """Lost proxy bond fails subscription with auth error, clears marker, and re-pairs on retry."""
    from custom_components.adjustable_bed.address_lock import async_get_connect_lock
    from custom_components.adjustable_bed.bluetooth_transport import (
        ConnectionPath,
        TransportClass,
    )

    address = "AA:BB:CC:DD:EE:55"
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Ceily-LostBond",
        data={
            CONF_ADDRESS: address,
            CONF_NAME: "Ceily-LostBond",
            CONF_BED_TYPE: BED_TYPE_STAGEHANDS,
            CONF_PROTOCOL_VARIANT: app.MODEL_CEILY,
            CONF_BLE_DEVICE_NAME: "Ceily-LostBond",
            CONF_BLE_BOND_ESTABLISHED: True,
            CONF_BLE_BOND_ATTEMPTED_SOURCE: "proxy-1",
        },
        unique_id=address,
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)

    clients: list[_FakeClient] = []
    connect_lock = async_get_connect_lock(hass, address)
    disconnect_lock_states: list[bool] = []

    def _adapter_result() -> Any:
        res = MagicMock()
        res.device = MagicMock()
        res.device.address = address
        res.device.name = "Ceily-LostBond"
        res.device.details = {"source": "proxy-1"}
        res.source = "proxy-1"
        res.rssi = -60
        res.connectable = True
        res.available_sources = ["proxy-1"]
        return res

    async def _establish(*_args: Any, **_kwargs: Any) -> _FakeClient:
        client = _make_p2_client()
        client.address = address
        client.require_pair_for_notify = True
        client.on_disconnect_cb = lambda: disconnect_lock_states.append(connect_lock.locked())
        clients.append(client)
        return client

    pairing_info = _service_info(
        name="Ceily-LostBond",
        address=address,
        manufacturer_data={wire.MANUFACTURER_ID: b"\x01"},
        raw=bytes([0x04, 0xFF, 0xFF, 0xFF, 0x01]),
    )

    with (
        patch(
            "custom_components.adjustable_bed.coordinator_connection.select_adapter",
            new_callable=AsyncMock,
            side_effect=lambda *_a, **_kw: _adapter_result(),
        ),
        patch(
            "custom_components.adjustable_bed.coordinator_connection.establish_connection",
            side_effect=_establish,
        ),
        patch(
            "custom_components.adjustable_bed.coordinator_connection.client_source",
            return_value="proxy-1",
        ),
        patch(
            "custom_components.adjustable_bed.coordinator_connection.async_path_for_source",
            return_value=ConnectionPath("proxy-1", TransportClass.PROXY),
        ),
        patch.object(
            bluetooth,
            "async_last_service_info",
            return_value=pairing_info,
        ),
        patch.object(
            AdjustableBedCoordinator,
            "_async_observe_native_bond",
            new_callable=AsyncMock,
            return_value=False,
        ),
    ):
        assert await coordinator.async_connect() is True
        await hass.async_block_till_done()

    # Attempt 1 trusted the stale marker, hit Insufficient authentication, cleared the marker,
    # and disconnected under the per-address connect lock via failed-startup cleanup.
    # Attempt 2 saw the invalidated marker, paired on proxy-1, and succeeded.
    assert len(clients) == 2
    assert clients[0].pair.await_count == 0
    assert clients[1].pair.await_count == 1
    assert disconnect_lock_states == [True]
    assert entry.data.get(CONF_BLE_BOND_ESTABLISHED) is True
    assert entry.data.get(CONF_BLE_BOND_ATTEMPTED_SOURCE) == "proxy-1"

    await coordinator.async_shutdown()


async def test_write_type_follows_advertised_characteristic_properties() -> None:
    # Write-without-response-only P2 endpoint uses response=False.
    no_resp_client = _make_p2_client(v2_write_props=["write-without-response"])
    coord1, _st1, pos1, _tr1 = _make_coordinator(no_resp_client, variant=app.MODEL_CEILY)
    ctrl1 = StagehandsController(coord1, app.CEILY)
    await _connect(ctrl1, no_resp_client, pos1)
    # Auth HMAC char advertises ["write"] -> response=True; V2 control char -> response=False.
    assert no_resp_client.writes[0][0] == wire.AUTH_HMAC_WRITE
    assert no_resp_client.writes[0][2] is True
    no_resp_client.writes.clear()
    await ctrl1.send_motor(wire.MotorCommand.OPEN)
    await ctrl1.lights_off()
    assert no_resp_client.writes == [
        (wire.UNIFIED_V2_WRITE, bytes.fromhex("0100000001"), False),
        (wire.UNIFIED_V2_WRITE, bytes.fromhex("0200000001ff00"), False),
    ]

    # Characteristic advertising both write and write-without-response prefers response=True.
    both_client = _make_p2_client(v2_write_props=["write", "write-without-response"])
    coord2, _st2, pos2, _tr2 = _make_coordinator(both_client, variant=app.MODEL_CEILY)
    ctrl2 = StagehandsController(coord2, app.CEILY)
    await _connect(ctrl2, both_client, pos2)
    both_client.writes.clear()
    await ctrl2.send_motor(wire.MotorCommand.OPEN)
    assert both_client.writes == [(wire.UNIFIED_V2_WRITE, bytes.fromhex("0100000001"), True)]

    # P1 mixed properties: motor write-without-response only, LED write-with-response.
    p1_client = _make_p1_client(
        motor_write_props=["write-without-response"],
        led_write_props=["write"],
    )
    coord3, _st3, pos3, _tr3 = _make_coordinator(p1_client, variant=app.MODEL_WALLY)
    ctrl3 = StagehandsController(coord3, app.WALLY)
    await _connect(ctrl3, p1_client, pos3)
    await ctrl3.send_motor(wire.MotorCommand.OPEN)
    await ctrl3.set_mood_preset(app.MOOD_PRESET_WARM)
    assert p1_client.writes == [
        (wire.MOTOR_V1_WRITE, b"\x01", False),
        (wire.LED_WRITE, bytes.fromhex("0301"), True),
    ]


async def test_ceily_main_light_position_change_mid_write_not_overwritten() -> None:
    """Position changes during a lighting write must not be overwritten with stale Main light."""
    # Start Ceily open (raw 100 -> app position 0.0 -> Main = DIRECT).
    # DIRECT is ON at 80%, CEILING is OFF at 20%, MOOD is OFF at 40%, HEAD is OFF at 50%.
    led_13 = bytes([0, 40, 0, 1, 80, 1, 2, 20, 0, 3, 50, 0, 0])
    dev_open = bytes([0x01, 0x01, 0x01, 0x03, wire.MotionCode.OPEN, 0x00, 100])
    client = _make_p2_client(led_status=led_13, device_status=dev_open)
    coord, states, positions, _tr = _make_coordinator(client, variant=app.MODEL_CEILY)
    ctrl = StagehandsController(coord, app.CEILY)
    await _connect(ctrl, client, positions)
    assert states[MAIN_LIGHT_ON] is True
    assert states[MAIN_LIGHT_BRIGHTNESS] == 80
    assert states[MOOD_LIGHT_ON] is False

    # During Mood light turn-on write, deliver a closing event (raw 0 -> app position 1.0 -> Main = CEILING).
    closed_event = struct.pack(">IHB", 100, 2, 4) + bytes([0, wire.MotionCode.CLOSED, 0, 0]) + bytes(4)
    orig_write = client.write_gatt_char

    async def write_with_mid_position_switch(
        char: _FakeChar | str, data: bytes, response: bool = False
    ) -> None:
        client.push_notify(wire.EVENT_LOG_NOTIFY, closed_event)
        await orig_write(char, data, response)

    client.write_gatt_char = write_with_mid_position_switch  # type: ignore[method-assign]
    await ctrl.set_channel_power("mood", True)
    assert states[MOOD_LIGHT_ON] is True
    # Main light must remain Ceiling's OFF/20% state published by _apply_motion_and_position.
    assert states[MAIN_LIGHT_ON] is False
    assert states[MAIN_LIGHT_BRIGHTNESS] == 20

    # Now reopen (Main = DIRECT, ON 80%) and trigger all-lights off while position switches back to Closed (CEILING, 20%).
    open_event = struct.pack(">IHB", 101, 2, 4) + bytes([0, wire.MotionCode.OPEN, 0, 100]) + bytes(4)
    client.push_notify(wire.EVENT_LOG_NOTIFY, open_event)
    assert states[MAIN_LIGHT_ON] is True
    assert states[MAIN_LIGHT_BRIGHTNESS] == 80

    await ctrl.lights_off()
    # Delivery settled while Closed (Main = CEILING): brightness reflects CEILING (20%), not DIRECT (80%).
    assert states[MAIN_LIGHT_ON] is False
    assert states[MAIN_LIGHT_BRIGHTNESS] == 20

    # Turn Main light on while Open (targets DIRECT only), but position switches to Closed (CEILING still OFF) mid-write.
    client.push_notify(wire.EVENT_LOG_NOTIFY, open_event)
    assert states[MAIN_LIGHT_ON] is False
    assert states[MAIN_LIGHT_BRIGHTNESS] == 80
    await ctrl.set_channel_power("main", True)
    # Only DIRECT was commanded; Main light is now CEILING which stayed OFF at 20%.
    assert states[MAIN_LIGHT_ON] is False
    assert states[MAIN_LIGHT_BRIGHTNESS] == 20
    assert states[UNDER_BED_LIGHTS_ON] is True


async def test_partial_led_delivery_updates_channel_cache_per_frame() -> None:
    """When STOP cancels after frame 1, link.channel_state keeps the delivered frame's effect."""
    # Mid-travel Ceily (raw 50 -> app position 0.5 -> Main targets DIRECT + CEILING).
    # Both DIRECT (60%) and CEILING (80%) start ON.
    led_13 = bytes([0, 40, 0, 1, 60, 1, 2, 80, 1, 3, 50, 0, 0])
    dev_mid = bytes([0x01, 0x01, 0x01, 0x03, wire.MotionCode.OPENING, 0x00, 50])
    client = _make_p2_client(led_status=led_13, device_status=dev_mid)
    coord, states, positions, _tr = _make_coordinator(client, variant=app.MODEL_CEILY)
    ctrl = StagehandsController(coord, app.CEILY)
    await _connect(ctrl, client, positions)
    client.writes.clear()

    orig_write = client.write_gatt_char

    async def cancel_after_first_write(
        char: _FakeChar | str, data: bytes, response: bool = False
    ) -> None:
        await orig_write(char, data, response)
        coord.cancel_command.set()

    client.write_gatt_char = cancel_after_first_write  # type: ignore[method-assign]
    ctx_token = _CURRENT_COMMAND_CONTEXT.set(
        CommandContext(
            scheduler_token=object(),
            cancel_event=coord.cancel_command,
            admitted_stop_epoch=0,
            intent_id="stagehands_light",
            kind=CommandKind.COMMAND,
            group_id=None,
            resources=frozenset({"lighting"}),
        )
    )
    try:
        await ctrl.set_channel_power("main", False)
    finally:
        _CURRENT_COMMAND_CONTEXT.reset(ctx_token)

    # Frame 1 (DIRECT off) delivered; frame 2 (CEILING off) skipped due to cancel.
    assert len(client.writes) == 1
    assert ctrl._link is not None
    assert ctrl._link.channel_state[wire.LightChannel.DIRECT] == (False, 60)
    assert ctrl._link.channel_state[wire.LightChannel.CEILING] == (True, 80)
    # Public Main light state became unknown on partial delivery, while Mood stayed intact.
    assert states[MAIN_LIGHT_ON] is None
    assert states[MOOD_LIGHT_ON] is False

    # Subsequent brightness write sees DIRECT is OFF and emits power-on for DIRECT, not CEILING.
    coord.cancel_command.clear()
    client.write_gatt_char = orig_write  # type: ignore[method-assign]
    client.writes.clear()
    await ctrl.set_channel_brightness("main", 50)
    sent_payloads = [data for _, data, _ in client.writes]
    assert sent_payloads == [
        wire.led_brightness(wire.LightChannel.DIRECT, 50, v2=True),
        wire.led_power(wire.LightChannel.DIRECT, True, v2=True),
        wire.led_brightness(wire.LightChannel.CEILING, 50, v2=True),
    ]

    # Explicit FW set_light_level(60) from OFF cancelled after frame 1 (brightness) keeps is_on=False.
    await ctrl.lights_off()
    client.writes.clear()
    client.write_gatt_char = cancel_after_first_write  # type: ignore[method-assign]
    await ctrl.set_light_level(60)
    assert len(client.writes) == 1
    assert ctrl._link.channel_state[wire.LightChannel.DIRECT] == (False, 60)

    coord.cancel_command.clear()
    client.write_gatt_char = orig_write  # type: ignore[method-assign]
    client.writes.clear()
    await ctrl.set_light_level(70)
    assert [data for _, data, _ in client.writes] == [
        wire.led_brightness(wire.LightChannel.ALL, 70, v2=True),
        wire.led_power(wire.LightChannel.ALL, True, v2=True),
    ]


async def test_diagnostic_runner_skips_stagehands_reads_in_both_modes(
    hass: HomeAssistant,
) -> None:
    """BLEDiagnosticRunner never reads Stagehands secret/excluded chars or DIS serial."""
    read_uuids: list[str] = []

    def _make_diag_client(*, stagehands: bool) -> _FakeClient:
        if stagehands:
            services = _FakeServices(
                [
                    _FakeService(
                        wire.AUTH_USER_SERVICE,
                        [
                            _FakeChar(wire.USER_NAME_WRITE, ["read", "write"], 1),
                            _FakeChar(wire.USER_LIST_NOTIFY, ["read", "notify"], 2),
                            _FakeChar(wire.AUTH_NONCE_READ, ["read"], 3),
                            _FakeChar(wire.AUTH_HMAC_WRITE, ["read", "write"], 4),
                            _FakeChar(wire.AUTH_STATUS_READ, ["read"], 5),
                        ],
                        handle=1,
                    ),
                    _FakeService(
                        wire.EVENT_LOG_SERVICE,
                        [_FakeChar(wire.EVENT_LOG_NOTIFY, ["read", "notify"], 6)],
                        handle=2,
                    ),
                    _FakeService(
                        wire.WIFI_SERVICE,
                        [_FakeChar(wire.WIFI_CHAR, ["read", "write"], 7)],
                        handle=3,
                    ),
                    _FakeService(
                        wire.DIS_SERVICE,
                        [
                            _FakeChar(wire.DIS_SERIAL, ["read"], 8),
                            _FakeChar(wire.DIS_FW_REV, ["read"], 9),
                        ],
                        handle=4,
                    ),
                ]
            )
            reads = {
                wire.USER_NAME_WRITE: b"Alice",
                wire.USER_LIST_NOTIFY: b"\x01\x03Bob",
                wire.AUTH_NONCE_READ: b"\x11" * 16,
                wire.AUTH_HMAC_WRITE: b"\x22" * 32,
                wire.AUTH_STATUS_READ: b"\x01",
                wire.EVENT_LOG_NOTIFY: b"\x00" * 15,
                wire.WIFI_CHAR: b"MySSID",
                wire.DIS_SERIAL: b"CEILY-SECRET-99",
                wire.DIS_FW_REV: b"v2.1.0",
            }
        else:
            services = _FakeServices(
                [
                    _FakeService(
                        LINAK_CONTROL_SERVICE_UUID,
                        [],
                        handle=1,
                    ),
                    _FakeService(
                        wire.DIS_SERVICE,
                        [
                            _FakeChar(wire.DIS_SERIAL, ["read"], 2),
                            _FakeChar(wire.DIS_FW_REV, ["read"], 3),
                        ],
                        handle=2,
                    ),
                ]
            )
            reads = {
                wire.DIS_SERIAL: b"LINAK-123",
                wire.DIS_FW_REV: b"1.0.0",
            }
        client = _FakeClient(services=services, reads=reads)
        orig_read = client.read_gatt_char

        async def tracking_read(char: _FakeChar | str) -> bytes:
            uuid = char.uuid.lower() if isinstance(char, _FakeChar) else char.lower()
            read_uuids.append(uuid)
            return await orig_read(char)

        client.read_gatt_char = tracking_read  # type: ignore[method-assign]
        return client

    excluded = {
        wire.USER_NAME_WRITE,
        wire.USER_LIST_NOTIFY,
        wire.AUTH_NONCE_READ,
        wire.AUTH_HMAC_WRITE,
        wire.AUTH_STATUS_READ,
        wire.EVENT_LOG_NOTIFY,
        wire.WIFI_CHAR,
        wire.DIS_SERIAL,
    }

    # 1. Configured Stagehands unit (reusing coordinator connection)
    read_uuids.clear()
    cfg_client = _make_diag_client(stagehands=True)
    cfg_coord, _st, _pos, _tr = _make_coordinator(cfg_client, variant=app.MODEL_CEILY, hass=hass)
    cfg_coord._controller = StagehandsController(cfg_coord, app.CEILY)
    cfg_coord.controller = cfg_coord._controller
    cfg_runner = BLEDiagnosticRunner(
        hass, "AA:BB:CC:DD:EE:01", capture_duration=0, coordinator=cfg_coord  # type: ignore[arg-type]
    )
    cfg_runner._client = cfg_client  # type: ignore[assignment]
    cfg_runner._using_coordinator_connection = True
    await cfg_runner._enumerate_services()
    cfg_dev_info = await cfg_runner._read_device_information()
    assert wire.DIS_FW_REV in read_uuids
    assert excluded.isdisjoint(read_uuids)
    assert cfg_dev_info["serial_number"] == REDACTED
    assert cfg_dev_info["firmware_revision"] == "v2.1.0"

    # 2. Address-only capture of an unconfigured Stagehands unit
    read_uuids.clear()
    addr_client = _make_diag_client(stagehands=True)
    addr_runner = BLEDiagnosticRunner(
        hass, "AA:BB:CC:DD:EE:02", capture_duration=0, coordinator=None
    )
    addr_runner._client = addr_client  # type: ignore[assignment]
    await addr_runner._enumerate_services()
    addr_dev_info = await addr_runner._read_device_information()
    assert wire.DIS_FW_REV in read_uuids
    assert excluded.isdisjoint(read_uuids)
    assert addr_dev_info["serial_number"] == REDACTED
    assert addr_dev_info["firmware_revision"] == "v2.1.0"

    # 3. Legacy P1 Stagehands unit detected by name (no 128-bit Stagehands GATT services) still skips DIS serial.
    read_uuids.clear()
    legacy_services = _FakeServices(
        [
            _FakeService(wire.MOTOR_V1_SERVICE, [_FakeChar(wire.MOTOR_V1_WRITE, ["write"], 1)], handle=1),
            _FakeService(
                wire.DIS_SERVICE,
                [
                    _FakeChar(wire.DIS_SERIAL, ["read"], 2),
                    _FakeChar(wire.DIS_FW_REV, ["read"], 3),
                ],
                handle=2,
            ),
        ]
    )
    legacy_client = _FakeClient(
        services=legacy_services,
        reads={wire.DIS_SERIAL: b"WALLY-LEGACY-7", wire.DIS_FW_REV: b"1.0.7"},
    )
    orig_legacy_read = legacy_client.read_gatt_char

    async def track_legacy_read(char: _FakeChar | str) -> bytes:
        uuid = char.uuid.lower() if isinstance(char, _FakeChar) else char.lower()
        read_uuids.append(uuid)
        return await orig_legacy_read(char)

    legacy_client.read_gatt_char = track_legacy_read  # type: ignore[method-assign]
    legacy_runner = BLEDiagnosticRunner(
        hass, "AA:BB:CC:DD:EE:04", capture_duration=0, coordinator=None
    )
    legacy_runner._client = legacy_client  # type: ignore[assignment]
    legacy_runner._advertisement_snapshots = [
        (_service_info(name="Wally-Living", service_uuids=[wire.MOTOR_V1_SERVICE]), True)
    ]
    await legacy_runner._enumerate_services()
    legacy_dev_info = await legacy_runner._read_device_information()
    assert wire.DIS_FW_REV in read_uuids
    assert wire.DIS_SERIAL not in read_uuids
    assert legacy_dev_info["serial_number"] == REDACTED
    assert legacy_dev_info["firmware_revision"] == "1.0.7"

    # 4. Non-Stagehands address-only capture (even named like Wally advertising only its name,
    # with Linak control service present in the connected GATT table) still reads DIS serial
    # and reports Linak (not Stagehands) in the support bundle detection section.
    read_uuids.clear()
    linak_client = _make_diag_client(stagehands=False)
    linak_runner = BLEDiagnosticRunner(
        hass, "AA:BB:CC:DD:EE:03", capture_duration=0, coordinator=None
    )
    linak_runner._client = linak_client  # type: ignore[assignment]
    linak_snapshot = _service_info(name="Wally's bed", service_uuids=[])
    linak_runner._advertisement_snapshots = [(linak_snapshot, True)]
    linak_services = await linak_runner._enumerate_services()
    linak_dev_info = await linak_runner._read_device_information()
    assert wire.DIS_SERIAL in read_uuids
    assert linak_dev_info["serial_number"] == "LINAK-123"
    linak_detection = linak_runner._build_detection_section(
        linak_snapshot, linak_services, linak_dev_info
    )
    assert linak_detection["bed_type"] == BED_TYPE_LINAK
    linak_report: dict[str, Any] = {
        "detection": linak_detection,
        "integration": {},
        "device_information": dict(linak_dev_info),
        "gatt_services": [svc.to_dict() for svc in linak_services],
        "notifications": [],
        "notification_summary": {"by_characteristic": {}},
    }
    redact_stagehands_secrets(linak_report)
    assert linak_report["device_information"]["serial_number"] == "LINAK-123"

    # 5. Misconfigured non-Stagehands coordinator whose advertisement carries a unique Stagehands
    # service still skips DIS serial even if the connected GATT table omits that service.
    read_uuids.clear()
    mis_client = _make_diag_client(stagehands=False)
    mis_coord, _mst, _mpos, _mtr = _make_coordinator(mis_client, variant=app.MODEL_CEILY, hass=hass)
    mis_coord.bed_type = BED_TYPE_LINAK
    mis_runner = BLEDiagnosticRunner(
        hass, "AA:BB:CC:DD:EE:05", capture_duration=0, coordinator=mis_coord  # type: ignore[arg-type]
    )
    mis_runner._client = mis_client  # type: ignore[assignment]
    mis_runner._advertisement_snapshots = [
        (_service_info(name="CustomUnit", service_uuids=[wire.LED_SERVICE]), True)
    ]
    await mis_runner._enumerate_services()
    mis_dev_info = await mis_runner._read_device_information()
    assert wire.DIS_SERIAL not in read_uuids
    assert mis_dev_info["serial_number"] == REDACTED


async def test_status_notification_between_led_frames_still_applies_later_frame() -> None:
    """An LED status notification after frame 1 must not block frame 2 from updating cache/state."""
    # Mid-travel Ceily: DIRECT (60%) and CEILING (80%) start ON; MOOD and HEAD OFF.
    led_initial = bytes([0, 40, 0, 1, 60, 1, 2, 80, 1, 3, 50, 0, 0])
    dev_mid = bytes([0x01, 0x01, 0x01, 0x03, wire.MotionCode.OPENING, 0x00, 50])
    client = _make_p2_client(led_status=led_initial, device_status=dev_mid)
    coord, states, positions, _tr = _make_coordinator(client, variant=app.MODEL_CEILY)
    ctrl = StagehandsController(coord, app.CEILY)
    await _connect(ctrl, client, positions)
    client.writes.clear()

    # Bed pushes LED status after frame 1 (DIRECT off) showing DIRECT=OFF, CEILING=ON 80%.
    led_after_first = bytes([0, 40, 0, 1, 60, 0, 2, 80, 1, 3, 50, 0, 0])
    orig_write = client.write_gatt_char
    write_idx = 0

    async def notify_after_first_frame(
        char: _FakeChar | str, data: bytes, response: bool = False
    ) -> None:
        nonlocal write_idx
        await orig_write(char, data, response)
        write_idx += 1
        if write_idx == 1:
            client.push_notify(wire.LED_STATUS, led_after_first)

    client.write_gatt_char = notify_after_first_frame  # type: ignore[method-assign]
    await ctrl.set_channel_power("main", False)

    assert len(client.writes) == 2
    assert ctrl._link is not None
    assert ctrl._link.channel_state[wire.LightChannel.DIRECT] == (False, 60)
    assert ctrl._link.channel_state[wire.LightChannel.CEILING] == (False, 80)
    assert states[MAIN_LIGHT_ON] is False
    assert states[UNDER_BED_LIGHTS_ON] is False
    assert states[LIGHT_LEVEL] == 0

    # A notification arriving DURING frame 2's write still supersedes frame 2's optimistic state
    # (notification reports Ceiling OFF at 75% while frame 2 is trying to turn Ceiling ON).
    led_during_second = bytes([0, 40, 0, 1, 60, 1, 2, 75, 0, 3, 50, 0, 0])
    write_idx = 0

    async def notify_during_second_frame(
        char: _FakeChar | str, data: bytes, response: bool = False
    ) -> None:
        nonlocal write_idx
        write_idx += 1
        if write_idx == 2:
            client.push_notify(wire.LED_STATUS, led_during_second)
        await orig_write(char, data, response)

    client.write_gatt_char = notify_during_second_frame  # type: ignore[method-assign]
    await ctrl.set_channel_power("main", True)
    assert ctrl._link.channel_state[wire.LightChannel.CEILING] == (False, 75)
    assert states[UNDER_BED_LIGHTS_ON] is True
    assert states[LIGHT_LEVEL] == 60
