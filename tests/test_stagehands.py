"""Tests for Stagehands (Ceily and Wally) integration, controller, services, and redaction."""

from __future__ import annotations

import asyncio
import struct
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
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
from custom_components.adjustable_bed.codec import stagehands as wire
from custom_components.adjustable_bed.const import (
    BED_TYPE_LINAK,
    BED_TYPE_STAGEHANDS,
    CONF_BED_TYPE,
    CONF_BLE_DEVICE_NAME,
    CONF_PROTOCOL_VARIANT,
    CONNECTION_MODE_IDLE,
    DOMAIN,
    OFFLINE_CAPABILITY_SAFE_BED_TYPES,
)
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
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


@dataclass
class _FakeService:
    uuid: str
    characteristics: list[_FakeChar]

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
    writes: list[tuple[str, bytes, bool]] = field(default_factory=list)
    notify_callbacks: dict[str, Any] = field(default_factory=dict)
    stopped_notifies: list[str] = field(default_factory=list)
    notify_on_subscribe: dict[str, bytes] = field(default_factory=dict)

    async def read_gatt_char(self, char: _FakeChar | str) -> bytes:
        uuid = char.uuid.lower() if isinstance(char, _FakeChar) else char.lower()
        return self.reads[uuid]

    async def write_gatt_char(
        self, char: _FakeChar | str, data: bytes, response: bool = False
    ) -> None:
        uuid = char.uuid.lower() if isinstance(char, _FakeChar) else char.lower()
        self.writes.append((uuid, bytes(data), response))

    async def start_notify(self, char: _FakeChar | str, callback: Any) -> None:
        uuid = char.uuid.lower() if isinstance(char, _FakeChar) else char.lower()
        self.notify_callbacks[uuid] = callback
        if uuid in self.notify_on_subscribe:
            callback(char, bytearray(self.notify_on_subscribe[uuid]))

    async def stop_notify(self, char: _FakeChar | str) -> None:
        uuid = char.uuid.lower() if isinstance(char, _FakeChar) else char.lower()
        self.stopped_notifies.append(uuid)
        self.notify_callbacks.pop(uuid, None)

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
                [_FakeChar(wire.UNIFIED_V2_WRITE, ["write", "write-without-response"], 1)],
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
                [_FakeChar(wire.MOTOR_V1_WRITE, ["write"], 1)],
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
) -> tuple[Any, dict[str, Any], dict[str, float], list[tuple[str, bytes, bool]]]:
    state: dict[str, Any] = {}
    positions: dict[str, float] = {}
    traces: list[tuple[str, bytes, bool]] = []
    coord = MagicMock()
    coord.hass = SimpleNamespace(data={})
    coord.address = "AA:BB:CC:DD:EE:01"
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
) -> Any:
    async def start_notify() -> None:
        await ctrl.start_notify(lambda key, val: positions.__setitem__(key, val))

    session = SimpleNamespace(
        coordinator=ctrl._coordinator,
        controller=ctrl,
        client=client,
        generation=1,
        is_current=lambda: True,
        async_start_notify=start_notify,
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
    address: str = "AA:BB:CC:DD:EE:01",
) -> Any:
    return SimpleNamespace(
        name=name,
        address=address,
        rssi=-55,
        manufacturer_data={},
        service_data={},
        service_uuids=service_uuids or [],
        source="local",
        device=SimpleNamespace(name=name, address=address),
        advertisement=SimpleNamespace(
            local_name=name,
            manufacturer_data={},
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

    # Setup profile seed pre-fills wally from BLE name
    profile = setup_profile(BED_TYPE_STAGEHANDS)
    assert profile is not None and profile.seed is not None
    seeded = profile.seed(
        MagicMock(),
        {CONF_BED_TYPE: BED_TYPE_STAGEHANDS},
        _service_info(name="Wally-07"),  # type: ignore[arg-type]
    )
    assert seeded[CONF_PROTOCOL_VARIANT] == app.MODEL_WALLY
    assert seeded[CONF_BLE_DEVICE_NAME] == "Wally-07"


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


async def test_notify_only_status_unsubscribe_events_and_zero_rgb_guard() -> None:
    # 23B LED status with all-zero palette RGB (0, 0, 0) should NOT clobber reported_mood_rgb.
    zero_rgb_23b = bytes(
        [0, 128, 0x80, 1, 255, 0x80, 2, 0, 0, 3, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
    )
    client = _make_p1_client(
        fw_rev=b"1.0.8-def456-p1",
        led_status=zero_rgb_23b,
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
    assert UNDER_BED_LIGHTS_RGB not in state
    assert state[UNDER_BED_LIGHTS_ON] is True
    assert state[LIGHT_LEVEL] == 75

    # Mood preset custom falls back to #FF804D (0xFFFF804D).
    client.writes.clear()
    await ctrl.set_mood_preset(app.MOOD_PRESET_CUSTOM)
    assert client.writes[-1] == (wire.LED_WRITE, bytes.fromhex("0402ff804d"), True)
    assert state[MOOD_PRESET] == app.MOOD_PRESET_CUSTOM
    assert state[UNDER_BED_LIGHTS_RGB] == (255, 128, 77)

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
            wire.AUTH_STATUS_READ,
            wire.DIS_SERIAL,
            wire.EVENT_LOG_NOTIFY,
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
