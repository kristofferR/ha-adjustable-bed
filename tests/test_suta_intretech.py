"""Tests for the SUTA (Intretech) integration, controller and services."""

from __future__ import annotations

import asyncio
import contextvars
from datetime import datetime
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from bleak.backends.characteristic import BleakGATTCharacteristic
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed import _async_ensure_paired_device_registry
from custom_components.adjustable_bed.alarm import AlarmRequest
from custom_components.adjustable_bed.beds.suta_intretech.controller import (
    BED_COUNT,
    CONTROLLED_SIDE,
    DIAG_LEFT_CONTROL_BOX,
    DIAG_LEFT_LUMBAR,
    DIAG_RIGHT_HEAD,
    FIRMWARE_VERSION,
    LEGACY_TIMER_MINUTES,
    LUMBAR_EXTENSION,
    SutaIntretechController,
)
from custom_components.adjustable_bed.beds.suta_intretech.services import (
    SERVICE_SUTA_INTRETECH_ALARM,
    SERVICE_SUTA_INTRETECH_CHANGE_PIN,
)
from custom_components.adjustable_bed.codec import suta_intretech as wire
from custom_components.adjustable_bed.const import (
    BED_TYPE_SUTA,
    BED_TYPE_SUTA_INTRETECH,
    CONF_BED_TYPE,
    CONF_BLE_DEVICE_NAME,
    CONF_DISABLE_ANGLE_SENSING,
    CONF_HAS_MASSAGE,
    CONF_MOTOR_COUNT,
    CONF_PROTOCOL_VARIANT,
    CONF_SUTA_INTRETECH_PIN,
    DOMAIN,
    SIDE_BOTH,
    SIDE_LEFT,
    SIDE_RIGHT,
    SUTA_SERVICE_UUID,
)
from custom_components.adjustable_bed.controller_factory import create_controller
from custom_components.adjustable_bed.controller_state import sided
from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator
from custom_components.adjustable_bed.detection import detect_bed_type, detect_bed_type_detailed
from custom_components.adjustable_bed.errors import BedNotConnectedError
from custom_components.adjustable_bed.paired_coordinator import SingleAddressPairedCoordinator
from custom_components.adjustable_bed.paired_devices import side_identifier
from custom_components.adjustable_bed.pairing import (
    build_single_address_pair_entry_data,
    single_address_pairing_needs_proof,
    supports_single_address_pairing,
)
from custom_components.adjustable_bed.position_seek import PositionFeedbackError
from custom_components.adjustable_bed.profiles import suta_intretech as app
from custom_components.adjustable_bed.redaction import REDACTED, redact_bundle, redact_data
from custom_components.adjustable_bed.setup_questions import setup_profile
from custom_components.adjustable_bed.state_keys import (
    AUTOMATIC_LIGHT,
    MASSAGE_TIMER_MINUTES,
    UNDER_BED_LIGHTS_ON,
    massage_intensity,
)

INTRETECH_ADDR = "A4:0D:BC:11:22:33"
LEGACY_ADDR = "AA:BB:CC:11:22:33"


def _rx_frame(rx_type: int, payload: bytes) -> bytes:
    body = bytes((wire.RX_HEAD, (len(payload) + 2) & 0xFF, rx_type & 0xFF, len(payload) & 0xFF)) + payload
    return body + bytes((wire.ones_complement_checksum(body),))


def _pos_rx(
    *,
    bed: int = wire.BED_LEFT,
    head_pct: int = 50,
    foot_pct: int = 25,
    waist_pct: int = 100,
    back_pct: int = 50,
    head_shake: int = 2,
    foot_shake: int = 1,
    light_on: bool = True,
) -> bytes:
    shake_mask = wire.encode_alarm_shake_mask(head_shake, foot_shake)
    payload = bytes(
        (
            bed,
            head_pct,
            foot_pct,
            waist_pct,
            back_pct,
            0,
            10,
            0,
            15,
            0,
            8,
            0,
            20,
            shake_mask,
            1 if light_on else 0,
        )
    )
    return _rx_frame(wire.RX_BED_POSITION, payload)


class _FakeSutaClient:
    """In-memory Bleak client simulating Intretech or Legacy SUTA receivers."""

    def __init__(
        self,
        address: str,
        *,
        intretech: bool = True,
        pin: str = "123456",
        bed_count: int = 2,
        fw_major: int = 1,
        fw_minor: int = 22,
        light_on: bool = True,
        side_light_on: dict[int, bool] | None = None,
        side_back_pct: dict[int, int] | None = None,
        position_reply_delay_s: float = 0.0,
        drop_position_reply: bool = False,
        alarm_ack_delay_s: float = 0.0,
        sensor_on: bool = True,
        reject_pin: bool = False,
        drop_pin_reply: bool = False,
        reject_rename: bool = False,
        reject_alarm: bool = False,
        drop_alarm_ack: bool = False,
        reject_pin_change: bool = False,
        fail_reset_ack: bool = False,
        fail_release_once: bool = False,
    ) -> None:
        self.address = address
        self.is_connected = True
        self.intretech = intretech
        self.pin = pin
        self.bed_count = bed_count
        self.fw_major = fw_major
        self.fw_minor = fw_minor
        self.side_light_on: dict[int, bool] = (
            dict(side_light_on)
            if side_light_on is not None
            else {wire.BED_LEFT: light_on, wire.BED_RIGHT: light_on}
        )
        self.side_back_pct: dict[int, int] = (
            dict(side_back_pct)
            if side_back_pct is not None
            else {wire.BED_LEFT: 50, wire.BED_RIGHT: 50}
        )
        self.position_reply_delay_s = position_reply_delay_s
        self.drop_position_reply = drop_position_reply
        self.alarm_ack_delay_s = alarm_ack_delay_s
        self.sensor_on = sensor_on
        self.reject_pin = reject_pin
        self.drop_pin_reply = drop_pin_reply
        self.reject_rename = reject_rename
        self.reject_alarm = reject_alarm
        self.drop_alarm_ack = drop_alarm_ack
        self.reject_pin_change = reject_pin_change
        self.fail_reset_ack = fail_reset_ack
        self.fail_release_once = fail_release_once
        self.writes: list[tuple[str, bytes, bool]] = []
        self._notify_cb = None

        self.writer = MagicMock(spec=BleakGATTCharacteristic)
        self.writer.uuid = wire.WRITE_CHAR_UUID
        self.writer.handle = 12
        self.writer.properties = ["write", "write-without-response"]
        self.notifier = MagicMock(spec=BleakGATTCharacteristic)
        self.notifier.uuid = wire.NOTIFY_CHAR_UUID
        self.notifier.handle = 14
        self.notifier.properties = ["notify"]

        service = MagicMock()
        service.uuid = wire.SERVICE_UUID
        service.characteristics = [self.writer, self.notifier]
        service.get_characteristic.side_effect = lambda uuid: (
            self.writer
            if uuid.lower() == wire.WRITE_CHAR_UUID
            else self.notifier
            if uuid.lower() == wire.NOTIFY_CHAR_UUID
            else None
        )
        self.services = [service]

    async def start_notify(self, char, callback) -> None:
        assert char is self.notifier
        self._notify_cb = callback

    async def stop_notify(self, char) -> None:
        self._notify_cb = None

    async def disconnect(self) -> None:
        self.is_connected = False

    def emit(self, payload: bytes) -> None:
        if self._notify_cb is not None:
            # Dispatch in an independent context, matching real Bleak/D-Bus callbacks.
            contextvars.Context().run(self._notify_cb, self.notifier, bytearray(payload))

    async def write_gatt_char(self, char, data: bytes, response: bool = False) -> None:
        uuid = char.uuid if hasattr(char, "uuid") else str(char)
        raw = bytes(data)
        self.writes.append((uuid, raw, response))
        if not self.intretech:
            if raw[2:] == b"\x02\x00\x00":
                self.emit(bytes.fromhex("1002"))
            return

        if len(raw) < 6 or raw[0] != wire.TX_HEAD:
            return
        cmd_type = raw[3]
        subcmd = raw[4]
        if cmd_type == wire.CMD_MODIFY and subcmd == wire.SUBCMD_TEST_PIN:
            if self.drop_pin_reply:
                return
            supplied = int.from_bytes(raw[6:10], "big")
            ok = (not self.reject_pin) and (supplied == int(self.pin, 10))
            self.emit(_rx_frame(wire.RX_TEST_PIN, bytes((1 if ok else 0,))))
        elif cmd_type == wire.CMD_MODIFY and subcmd == wire.SUBCMD_MODIFY_PIN:
            if not self.reject_pin_change:
                self.pin = f"{int.from_bytes(raw[6:10], 'big'):06d}"
            self.emit(_rx_frame(wire.RX_MODIFY_PIN, bytes((0 if self.reject_pin_change else 1,))))
        elif cmd_type == wire.CMD_MODIFY and subcmd == wire.SUBCMD_MODIFY_NAME:
            self.emit(_rx_frame(wire.RX_RENAME, bytes((0 if self.reject_rename else 1,))))
        elif cmd_type == wire.CMD_RESET_ACK and subcmd == wire.SUBCMD_RESET_BLE:
            if self.fail_reset_ack:
                raise ConnectionError("BLE reset disconnect")
        elif cmd_type == wire.CMD_APP and subcmd == wire.SUBCMD_GET_BED_COUNT:
            self.emit(_rx_frame(wire.RX_BED_COUNT, bytes((self.bed_count,))))
        elif cmd_type == wire.CMD_APP and subcmd == wire.SUBCMD_GET_BED_POSITION:
            if self.drop_position_reply:
                return
            bed = raw[6]
            reply = _pos_rx(
                bed=bed,
                back_pct=self.side_back_pct.get(bed, 50),
                light_on=self.side_light_on.get(bed, True),
            )
            if self.position_reply_delay_s > 0:
                asyncio.get_running_loop().call_later(
                    self.position_reply_delay_s, self.emit, reply
                )
            else:
                self.emit(reply)
        elif cmd_type == wire.CMD_APP and subcmd == wire.SUBCMD_SYNC_TIME:
            # Bed streams a stored alarm on time sync.
            self.emit(
                _rx_frame(
                    wire.RX_ALARM_DATA,
                    bytes((wire.BED_LEFT, 0, 30, 7, 0x1F, wire.ALARM_POS_ZEROG, 0x12, wire.ALARM_TYPE_REPEAT)),
                )
            )
        elif cmd_type == wire.CMD_APP and subcmd == wire.SUBCMD_GET_BED_VERSION:
            self.emit(_rx_frame(wire.RX_BED_VERSION, bytes((self.fw_minor, self.fw_major))))
        elif cmd_type == wire.CMD_APP and subcmd == wire.SUBCMD_GET_SENSOR_STATUS:
            self.emit(_rx_frame(wire.RX_SENSOR_STATUS, bytes((1 if self.sensor_on else 0,))))
        elif cmd_type == wire.CMD_APP and subcmd == wire.SUBCMD_SET_SENSOR_STATUS:
            self.sensor_on = raw[7] == 1
            self.emit(_rx_frame(wire.RX_SENSOR_STATUS, bytes((1 if self.sensor_on else 0,))))
        elif cmd_type == wire.CMD_APP and subcmd == wire.SUBCMD_GET_BED_STATUS:
            self.emit(_rx_frame(wire.RX_BED_STATUS, bytes((1, 1, 1, 0, 1, 1, 1, 1, 0, 1, 1, 1))))
        elif cmd_type == wire.CMD_APP and subcmd == wire.SUBCMD_SET_ALARM:
            if self.drop_alarm_ack:
                return
            ack_id = 0xFF if self.reject_alarm else raw[7]
            reply = _rx_frame(wire.RX_ALARM_ACK, bytes((raw[6], ack_id)))
            if self.alarm_ack_delay_s > 0:
                asyncio.get_running_loop().call_later(
                    self.alarm_ack_delay_s, self.emit, reply
                )
            else:
                self.emit(reply)
        elif cmd_type == wire.CMD_APP and subcmd == wire.KEY_FLAT:
            bed = raw[6]
            targets = (wire.BED_LEFT, wire.BED_RIGHT) if bed == wire.BED_BOTH else (bed,)
            for target_bed in targets:
                self.side_back_pct[target_bed] = 0
        elif cmd_type == wire.CMD_APP and subcmd in (wire.KEY_BACK_UP, wire.KEY_BACK_DOWN):
            bed, is_action = raw[6], raw[7]
            if is_action == 0 and self.fail_release_once:
                self.fail_release_once = False
                raise ConnectionError("Transient release write error")
            if is_action == 1:
                delta = 10 if subcmd == wire.KEY_BACK_UP else -10
                targets = (wire.BED_LEFT, wire.BED_RIGHT) if bed == wire.BED_BOTH else (bed,)
                for target_bed in targets:
                    cur = self.side_back_pct.get(target_bed, 50)
                    self.side_back_pct[target_bed] = max(0, min(100, cur + delta))
        elif cmd_type == wire.CMD_APP and subcmd == wire.KEY_LIGHT:
            bed = raw[6]
            targets = (wire.BED_LEFT, wire.BED_RIGHT) if bed == wire.BED_BOTH else (bed,)
            for target_bed in targets:
                self.side_light_on[target_bed] = not self.side_light_on.get(target_bed, True)
                self.emit(
                    _pos_rx(
                        bed=target_bed,
                        back_pct=self.side_back_pct.get(target_bed, 50),
                        light_on=self.side_light_on[target_bed],
                    )
                )
        elif cmd_type == wire.CMD_APP and subcmd == wire.KEY_TIMER:
            self.emit(_rx_frame(wire.RX_TIMER, bytes((1,))))


class _FakeSession:
    def __init__(self, coordinator: AdjustableBedCoordinator, controller: SutaIntretechController) -> None:
        self._coordinator = coordinator
        self._controller = controller
        self.persisted: list[dict[str, object] | None] = []

    @property
    def hass(self) -> HomeAssistant:
        return self._coordinator.hass

    @property
    def entry_id(self) -> str:
        return self._coordinator.entry.entry_id

    @property
    def address(self) -> str:
        return self._coordinator.address

    @property
    def name(self) -> str:
        return self._coordinator.name

    @property
    def model(self) -> str:
        return "SUTA (Intretech)"

    @property
    def client(self):
        return self._coordinator.client

    @property
    def angle_sensing_disabled(self) -> bool:
        return self._coordinator.disable_angle_sensing

    def disable_angle_sensing(self) -> None:
        pass

    def is_current(self) -> bool:
        return self._coordinator.is_connected

    async def async_start_notify(self) -> None:
        await self._controller.start_notify(self._coordinator._handle_position_update)

    async def async_require_native_bond(self) -> None:
        pass

    async def async_record_verified_bond(self) -> None:
        pass

    def persist_capability_snapshot(self, *, reconcile: bool = False) -> None:
        del reconcile
        self.persisted.append(self._controller.capability_snapshot())

    def store_device_info(self, manufacturer: str | None, model: str | None, *, update_registry: bool = False) -> None:
        pass


@pytest.fixture
def fast_suta_timing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Compress sleep constants so handshake and pacing tests finish in milliseconds."""
    monkeypatch.setattr(app, "SAVED_PIN_DELAY_S", 0.0)
    monkeypatch.setattr(app, "INIT_BED_COUNT_DELAY_S", 0.0)
    monkeypatch.setattr(app, "INIT_POSITION_DELAY_S", 0.0)
    monkeypatch.setattr(app, "INIT_BED_COUNT_RETRY_DELAY_S", 0.0)
    monkeypatch.setattr(app, "INIT_SYNC_TIME_DELAY_S", 0.0)
    monkeypatch.setattr(app, "INIT_VERSION_DELAY_S", 0.0)
    monkeypatch.setattr(app, "MIN_INTER_FRAME_MS", 0)
    monkeypatch.setattr(app, "ACK_TIMEOUT_S", 0.05)


async def _make_connected(
    hass: HomeAssistant,
    *,
    address: str = INTRETECH_ADDR,
    ble_name: str = "SUTA 900i",
    variant: str = "auto",
    pin: str = "",
    client_kwargs: dict[str, object] | None = None,
) -> tuple[AdjustableBedCoordinator, SutaIntretechController, _FakeSutaClient, _FakeSession]:
    intretech = app.is_intretech_mac(address)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=ble_name,
        data={
            CONF_ADDRESS: address,
            CONF_NAME: ble_name,
            CONF_BED_TYPE: BED_TYPE_SUTA_INTRETECH,
            CONF_PROTOCOL_VARIANT: variant,
            CONF_BLE_DEVICE_NAME: ble_name,
            CONF_SUTA_INTRETECH_PIN: pin,
            CONF_MOTOR_COUNT: 4,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: not intretech,
        },
        unique_id=address,
    )
    entry.add_to_hass(hass)
    coordinator = AdjustableBedCoordinator(hass, entry)
    fake_client = _FakeSutaClient(address, intretech=intretech, **(client_kwargs or {}))
    coordinator._client = cast(Any, fake_client)
    controller = await create_controller(
        coordinator,
        BED_TYPE_SUTA_INTRETECH,
        variant,
        cast(Any, fake_client),
        device_name=ble_name,
    )
    assert isinstance(controller, SutaIntretechController)
    coordinator._controller = controller
    session = _FakeSession(coordinator, controller)
    await controller.async_on_connect(session)
    return coordinator, controller, fake_client, session


# ---------------------------------------------------------------------------
# Detection, setup, validation & redaction
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "expected_model"),
    [
        ("SUTA 200i", app.MODEL_200I),
        ("SUTA i200", app.MODEL_200I),
        ("SUTA 500i", app.MODEL_500I),
        ("SUTA 800l", app.MODEL_800L),
        ("SUTA 800h", app.MODEL_800H),
        ("SUTA 900i", app.MODEL_900I),
    ],
)
def test_detection_exact_model_prefixes(name: str, expected_model: str) -> None:
    info = MagicMock()
    info.name = name
    info.address = INTRETECH_ADDR
    info.service_uuids = [wire.SERVICE_UUID]
    info.manufacturer_data = {}
    info.service_data = {}

    result = detect_bed_type_detailed(info)
    assert result.bed_type == BED_TYPE_SUTA_INTRETECH
    assert result.confidence == 0.9
    assert app.model_key_for_name(name, intretech=True) == expected_model


@pytest.mark.parametrize("voice_name", ["SUTA Voice", "suta voice 01", "SUTA VOICE BOX"])
def test_detection_excludes_suta_voice(voice_name: str) -> None:
    info = MagicMock()
    info.name = voice_name
    info.address = INTRETECH_ADDR
    info.service_uuids = [wire.SERVICE_UUID]
    info.manufacturer_data = {}
    info.service_data = {}

    result = detect_bed_type_detailed(info)
    assert result.bed_type is None
    assert "excluded:suta_voice" in result.signals


def test_detection_does_not_interfere_with_suta_smart_home() -> None:
    info = MagicMock()
    info.name = "SUTA-B803"
    info.address = "AA:11:22:33:44:55"
    info.service_uuids = [SUTA_SERVICE_UUID]
    info.manufacturer_data = {}
    info.service_data = {}

    result = detect_bed_type_detailed(info)
    assert result.bed_type == BED_TYPE_SUTA
    assert BED_TYPE_SUTA_INTRETECH not in (result.ambiguous_types or ())
    assert detect_bed_type(info) == BED_TYPE_SUTA


def test_detection_general_suta_name_candidate() -> None:
    info = MagicMock()
    info.name = "suta bedroom"
    info.address = INTRETECH_ADDR
    info.service_uuids = []
    info.manufacturer_data = {}
    info.service_data = {}

    result = detect_bed_type_detailed(info)
    assert result.bed_type == BED_TYPE_SUTA_INTRETECH
    assert result.confidence == 0.5


def test_setup_profile_derivation_and_pin_validation(hass: HomeAssistant) -> None:
    profile = setup_profile(BED_TYPE_SUTA_INTRETECH)
    assert profile is not None
    assert profile.validate is not None
    assert profile.normalize is not None
    assert profile.derive is not None
    assert profile.seed is not None
    assert profile.validate({CONF_SUTA_INTRETECH_PIN: ""}) == {}
    assert profile.validate({CONF_SUTA_INTRETECH_PIN: "123456"}) == {}
    assert profile.validate({CONF_SUTA_INTRETECH_PIN: "12345"}) == {
        CONF_SUTA_INTRETECH_PIN: "suta_intretech_invalid_pin"
    }
    assert profile.validate({CONF_SUTA_INTRETECH_PIN: "12ab56"}) == {
        CONF_SUTA_INTRETECH_PIN: "suta_intretech_invalid_pin"
    }
    assert profile.normalize({}, {CONF_SUTA_INTRETECH_PIN: " 654321 "})[CONF_SUTA_INTRETECH_PIN] == "654321"

    discovered = MagicMock()
    discovered.name = "SUTA 200i"
    discovered.advertisement = MagicMock(local_name="SUTA 200i")
    seeded = profile.seed(hass, {CONF_ADDRESS: INTRETECH_ADDR, CONF_PROTOCOL_VARIANT: "auto"}, discovered)
    assert seeded[CONF_BLE_DEVICE_NAME] == "SUTA 200i"
    assert profile.derive(seeded) == {
        CONF_MOTOR_COUNT: 2,
        CONF_HAS_MASSAGE: False,
    }

    derived_200 = profile.derive(
        {CONF_ADDRESS: INTRETECH_ADDR, CONF_PROTOCOL_VARIANT: app.MODEL_200I}
    )
    assert derived_200 == {
        CONF_MOTOR_COUNT: 2,
        CONF_HAS_MASSAGE: False,
    }
    derived_legacy = profile.derive(
        {CONF_ADDRESS: LEGACY_ADDR, CONF_PROTOCOL_VARIANT: app.MODEL_800L}
    )
    # Legacy RemoteOldFragment falls 800l through to 900i (4 motors, massage).
    assert derived_legacy == {
        CONF_MOTOR_COUNT: 4,
        CONF_HAS_MASSAGE: True,
    }


def test_pin_and_rename_redaction() -> None:
    sample = {
        CONF_SUTA_INTRETECH_PIN: "654321",
        "suta_intretech_pin_confirmation": "654321",
    }
    assert redact_data(sample) == {
        CONF_SUTA_INTRETECH_PIN: REDACTED,
        "suta_intretech_pin_confirmation": REDACTED,
    }
    assert redact_bundle(sample) == {
        CONF_SUTA_INTRETECH_PIN: REDACTED,
        "suta_intretech_pin_confirmation": REDACTED,
    }


# ---------------------------------------------------------------------------
# Intretech protocol tests (A4:0D:BC)
# ---------------------------------------------------------------------------


async def test_intretech_handshake_positions_diagnostics_and_lamp_sensor(
    hass: HomeAssistant, fast_suta_timing: None
) -> None:
    coordinator, controller, client, session = await _make_connected(hass)

    assert controller.is_intretech is True
    assert controller.supports_position_feedback is True
    assert controller.supports_automatic_light is True
    assert controller.supports_light_state_feedback is True
    assert controller.supports_clock_sync is True
    assert controller.supports_device_rename is True
    assert controller.supports_stop_all is False
    assert [spec.key for spec in controller.position_number_specs] == [
        "head_position",
        "back_position",
        "legs_position",
    ]
    assert coordinator.position_data == {
        "back": 32.5,
        "legs": 10.0,
        "head": 28.0,
        "left_back": 32.5,
        "left_legs": 10.0,
        "left_head": 28.0,
    }
    assert coordinator.controller_state.get(LUMBAR_EXTENSION) == 9.0
    assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is True
    assert coordinator.controller_state.get(AUTOMATIC_LIGHT) is True
    assert coordinator.controller_state.get(FIRMWARE_VERSION) == "V1.22"
    assert coordinator.controller_state.get(BED_COUNT) == 2
    assert coordinator.controller_state.get(massage_intensity("head")) == 2
    assert coordinator.controller_state.get(massage_intensity("foot")) == 1
    assert session.persisted == [{"bed_count": 2, "fw_minor": 22}]

    # Verify PIN and rename frames are redacted from command traces.
    assert controller._format_command_trace_payload(wire.pin_frame(wire.SUBCMD_TEST_PIN, "123456")) is None
    assert controller._format_command_trace_payload(wire.rename_frame("MYBED1")) is None
    assert controller._format_command_trace_payload(wire.key_frame(wire.KEY_FLAT)) is not None

    # Refresh electronic diagnostics (0x55).
    report = await controller.refresh_electronic_diagnostics()
    assert report is not None
    assert coordinator.controller_state.get(DIAG_LEFT_CONTROL_BOX) is False
    assert coordinator.controller_state.get(DIAG_LEFT_LUMBAR) is True
    assert coordinator.controller_state.get(DIAG_RIGHT_HEAD) is True

    # Automatic light toggle sends 0x72 targeting BED_BOTH (0x23).
    client.writes.clear()
    await controller.set_automatic_light(False)
    assert client.writes[-1][1][4:8] == bytes((wire.SUBCMD_SET_SENSOR_STATUS, 0x02, wire.BED_BOTH, 0x00))
    assert coordinator.controller_state.get(AUTOMATIC_LIGHT) is False

    # Feedback-backed light queries any missing side, then toggles only when state differs.
    client.writes.clear()
    await controller.lights_on()
    assert [w[1][4] for w in client.writes] == [wire.SUBCMD_GET_BED_POSITION]
    assert client.writes[0][1][6] == wire.BED_RIGHT
    client.writes.clear()
    await controller.lights_off()
    assert len(client.writes) == 1
    assert client.writes[0][1][4:7] == bytes((wire.KEY_LIGHT, 0x02, wire.BED_BOTH))
    assert coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is False


async def test_intretech_lamp_sensor_gated_by_firmware_minor(
    hass: HomeAssistant, fast_suta_timing: None
) -> None:
    _coordinator, controller, client, _session = await _make_connected(
        hass, client_kwargs={"fw_minor": 21}
    )
    assert controller.supports_automatic_light is False
    assert not any(w[1][4] == wire.SUBCMD_GET_SENSOR_STATUS for w in client.writes)


async def test_intretech_pin_rejected_and_timeout(
    hass: HomeAssistant, fast_suta_timing: None
) -> None:
    with pytest.raises(BedNotConnectedError) as exc:
        await _make_connected(hass, client_kwargs={"reject_pin": True})
    assert exc.value.translation_key == "suta_intretech_pin_rejected"

    with pytest.raises(BedNotConnectedError) as timeout_exc:
        await _make_connected(hass, client_kwargs={"drop_pin_reply": True})
    assert timeout_exc.value.translation_key == "suta_intretech_pin_timeout"


async def test_intretech_motors_presets_memories_500i_and_side_routing(
    hass: HomeAssistant, fast_suta_timing: None
) -> None:
    # 500i model uses distinct KEY_MEMORY/KEY_SAVE_MEMORY and 500i massage keys.
    coordinator, controller, client, _session = await _make_connected(
        hass, ble_name="SUTA 500i", variant=app.MODEL_500I, client_kwargs={"bed_count": 1}
    )
    assert controller.memory_slot_count == 1
    assert controller.supports_lights is False
    assert controller.controller_select_specs == ()  # single bed locks to Left (0x21)
    assert coordinator.controller_state.get(CONTROLLED_SIDE) == SIDE_LEFT

    client.writes.clear()
    await controller.move_back_up()
    assert len(client.writes) == 2
    assert client.writes[0][1][4:8] == bytes((wire.KEY_BACK_UP, 0x02, wire.BED_LEFT, 0x01))
    assert client.writes[1][1][4:8] == bytes((wire.KEY_BACK_UP, 0x02, wire.BED_LEFT, 0x00))

    with pytest.raises(ServiceValidationError):
        await controller.program_memory(1)
    with pytest.raises(ServiceValidationError):
        await controller.program_zero_g()

    client.writes.clear()
    await controller.preset_memory(1)
    await controller.program_memory_confirmed(1)
    await controller.program_zero_g_confirmed()
    await controller.massage_head_toggle()
    await controller.massage_foot_toggle()
    await controller.set_500i_massage_intensity("low")
    await controller.set_500i_massage_intensity("medium")
    await controller.set_500i_massage_intensity("high")
    await controller.massage_timer_step()
    sent_keys = [w[1][4] for w in client.writes]
    assert sent_keys == [
        wire.KEY_MEMORY,
        wire.KEY_SAVE_MEMORY,
        wire.KEY_SAVE_ZEROG,
        wire.KEY_HEAD_SHAKE_SWITCH,
        wire.KEY_FOOT_SHAKE_SWITCH,
        wire.KEY_INTENSITY_LOW,
        wire.KEY_INTENSITY_MEDIUM,
        wire.KEY_INTENSITY_HIGH,
        wire.KEY_TIMER,
    ]
    assert coordinator.controller_state.get(MASSAGE_TIMER_MINUTES) == 20


async def test_intretech_split_side_select_and_single_address_side_scope(
    hass: HomeAssistant, fast_suta_timing: None
) -> None:
    _coordinator, controller, client, _session = await _make_connected(
        hass, ble_name="SUTA 900i", client_kwargs={"bed_count": 2}
    )
    assert [s.key for s in controller.controller_select_specs] == ["suta_intretech_controlled_side"]

    client.writes.clear()
    await controller.select_controlled_side(SIDE_RIGHT)
    # Switching side queries position for Right (0x22).
    assert client.writes[-1][1][4:8] == bytes((wire.SUBCMD_GET_BED_POSITION, 0x02, wire.BED_RIGHT, 0x01))

    client.writes.clear()
    await controller.preset_flat()
    assert client.writes[-1][1][4:8] == bytes((wire.KEY_FLAT, 0x02, wire.BED_RIGHT, 0x01))

    # Single-address pairing command_side overrides standalone select and hides select entity.
    client.writes.clear()
    with controller.side_scope(SIDE_LEFT):
        assert controller.controller_select_specs == ()
        await controller.preset_zero_g()
    assert client.writes[-1][1][4:8] == bytes((wire.KEY_ZEROG, 0x02, wire.BED_LEFT, 0x01))


async def test_intretech_clock_alarms_rename_and_change_pin(
    hass: HomeAssistant, fast_suta_timing: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    coordinator, controller, client, _session = await _make_connected(
        hass, ble_name="SUTA 900i", client_kwargs={"bed_count": 1}
    )
    fixed_now = datetime(2026, 12, 22, 14, 30, 45, tzinfo=ZoneInfo("UTC"))
    monkeypatch.setattr("homeassistant.util.dt.now", lambda: fixed_now)

    # Clock sync
    client.writes.clear()
    await controller.sync_clock()
    assert client.writes[-1][1][4:15] == bytes((0x50, 0x09, 0x23, 26, 12, 22, 2, 14, 30, 45, 0x01))

    # Configure alarm via AlarmRequest
    client.writes.clear()
    await controller.configure_alarm(
        AlarmRequest(
            enabled=True,
            hour=7,
            minute=30,
            weekdays=(0, 1, 2, 3, 4),
            slot=1,
            wake_action="zero_g",
            head_massage_level=1,
            foot_massage_level=0,
            reference_time=fixed_now,
        )
    )
    assert client.writes[-1][1][4:14] == bytes((0x51, 0x08, 0x21, 0, 30, 7, 0x1F, 0, 0x12, 2))

    # List & delete alarm
    alarms = await controller.list_alarms(refresh=True)
    assert len(alarms) == 1
    assert alarms[0]["slot"] == 1
    assert alarms[0]["wake_action"] == "zero_g"

    client.writes.clear()
    await controller.delete_alarm(1)
    assert client.writes[-1][1][4:14][-1] == 0xFF

    # BLE rename validation & write
    with pytest.raises(ServiceValidationError):
        controller.validate_device_rename("TOOLONG1")
    with pytest.raises(ServiceValidationError):
        controller.validate_device_rename("BAD-1")
    client.writes.clear()
    await controller.rename_device("MYBED1")
    assert client.writes[-1][1][4:12] == bytes((wire.SUBCMD_MODIFY_NAME, 0x06)) + b"MYBED1"

    # Change PIN sends 0x44/0x30 followed by 0x66/0x44 reset BLE ACK.
    client.writes.clear()
    await controller.change_pin("654321")
    assert len(client.writes) == 2
    assert client.writes[0][1][3:6] == bytes((wire.CMD_MODIFY, wire.SUBCMD_MODIFY_PIN, 0x04))
    assert client.writes[1][1][3:8] == bytes((wire.CMD_RESET_ACK, wire.SUBCMD_RESET_BLE, 0x02, wire.BED_LEFT, 0x01))
    assert client.pin == "654321"


async def test_intretech_services_change_pin_and_alarm(
    hass: HomeAssistant, fast_suta_timing: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from custom_components.adjustable_bed.services import async_register_services

    coordinator, controller, client, _session = await _make_connected(
        hass, ble_name="SUTA 900i", client_kwargs={"bed_count": 1}
    )
    cast(Any, coordinator.entry).mock_state(hass, ConfigEntryState.LOADED)
    hass.data.setdefault(DOMAIN, {})[coordinator.entry.entry_id] = coordinator
    dev_reg = dr.async_get(hass)
    device = dev_reg.async_get_or_create(
        config_entry_id=coordinator.entry.entry_id,
        identifiers={(DOMAIN, INTRETECH_ADDR)},
        name="SUTA 900i",
    )
    await async_register_services(hass)

    # Mock disconnect so service finishes cleanly without real Bleak teardown.
    cast(Any, coordinator).async_disconnect = AsyncMock()

    # Alarm list service returns response dict with stream_complete_confirmed=False.
    listed = await hass.services.async_call(
        DOMAIN,
        SERVICE_SUTA_INTRETECH_ALARM,
        {"device_id": device.id, "action": "list"},
        blocking=True,
        return_response=True,
    )
    assert isinstance(listed, dict)
    assert listed["stream_complete_confirmed"] is False
    assert len(listed["alarms"]) == 1

    # Alarm delete without confirmation fails.
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SUTA_INTRETECH_ALARM,
            {"device_id": device.id, "action": "delete", "slot": 1, "confirmed": False},
            blocking=True,
        )

    # Alarm delete with confirmation succeeds.
    await hass.services.async_call(
        DOMAIN,
        SERVICE_SUTA_INTRETECH_ALARM,
        {"device_id": device.id, "action": "delete", "slot": 1, "confirmed": True},
        blocking=True,
    )

    # Change PIN persists new PIN and disconnects.
    await hass.services.async_call(
        DOMAIN,
        SERVICE_SUTA_INTRETECH_CHANGE_PIN,
        {
            "device_id": device.id,
            CONF_SUTA_INTRETECH_PIN: "654321",
            "suta_intretech_pin_confirmation": "654321",
            "confirmed": True,
        },
        blocking=True,
    )
    assert coordinator.entry.data[CONF_SUTA_INTRETECH_PIN] == "654321"
    coordinator.async_disconnect.assert_awaited_once()
    assert client.pin == "654321"


# ---------------------------------------------------------------------------
# Legacy 5-byte protocol tests (non-A4:0D:BC MAC)
# ---------------------------------------------------------------------------


async def test_legacy_protocol_commands_release_timer_and_capabilities(
    hass: HomeAssistant, fast_suta_timing: None
) -> None:
    coordinator, controller, client, _session = await _make_connected(
        hass, address=LEGACY_ADDR, ble_name="SUTA 900i"
    )
    assert controller.is_intretech is False
    assert controller.supports_position_feedback is False
    assert controller.position_number_specs == ()
    assert controller.supports_stop_all is True
    assert controller.supports_clock_sync is False
    assert controller.alarm_capability is None
    assert controller.supports_device_rename is False
    assert controller.supports_automatic_light is False
    assert controller.supports_light_toggle_control is True
    assert controller.supports_light_state_feedback is False
    assert controller.exposes_assumed_toggle_light is True
    assert client.writes == []  # No PIN or startup queries on Legacy!

    # Motor press + mandatory zero release frame (Both = 0x00).
    await controller.move_back_up()
    assert [w[1] for w in client.writes] == [
        bytes.fromhex("0100000040"),
        bytes.fromhex("0100000000"),
    ]

    # Non-motor buttons also send release frame, and Timer arms legacy timer RX.
    client.writes.clear()
    await controller.massage_timer_step()
    assert [w[1] for w in client.writes] == [
        bytes.fromhex("0100020000"),
        bytes.fromhex("0100000000"),
    ]
    assert coordinator.controller_state.get(LEGACY_TIMER_MINUTES) == 30

    # Local side select updates bed byte on subsequent frames.
    select_spec = controller.controller_select_specs[0]
    assert select_spec.local_select_fn is not None
    select_spec.local_select_fn(SIDE_LEFT)
    client.writes.clear()
    await controller.lights_toggle()
    await controller.stop_all()
    assert [w[1] for w in client.writes] == [
        bytes.fromhex("0101040000"),
        bytes.fromhex("0101000000"),
        bytes.fromhex("0101000000"),
    ]


async def test_legacy_500i_intensity_and_200i_layout(
    hass: HomeAssistant, fast_suta_timing: None
) -> None:
    _coord, ctrl_500, client_500, _sess = await _make_connected(
        hass, address=LEGACY_ADDR, ble_name="SUTA 500i", variant=app.MODEL_500I
    )
    await ctrl_500.set_500i_massage_intensity("low")
    await ctrl_500.set_500i_massage_intensity("medium")
    await ctrl_500.set_500i_massage_intensity("high")
    assert [w[1] for w in client_500.writes] == [
        bytes.fromhex("0100100000"),
        bytes.fromhex("0100000000"),
        bytes.fromhex("0100000400"),
        bytes.fromhex("0100000000"),
        bytes.fromhex("0100400000"),
        bytes.fromhex("0100000000"),
    ]

    _coord2, ctrl_200, _client_200, _sess2 = await _make_connected(
        hass, address=LEGACY_ADDR, ble_name="SUTA 200i", variant=app.MODEL_200I
    )
    assert ctrl_200.memory_slot_count == 0
    assert ctrl_200.supports_massage is False
    assert ctrl_200.supports_light_toggle_control is False
    assert [spec.key for spec in ctrl_200.motor_control_specs] == ["back", "legs"]


# ---------------------------------------------------------------------------
# Per-side feedback, paired seek, delayed read, light & pairing regressions
# ---------------------------------------------------------------------------


async def test_intretech_paired_positions_and_seek_are_side_isolated(
    hass: HomeAssistant, fast_suta_timing: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Single-address paired sides keep positions isolated and seek Both independently."""
    from custom_components.adjustable_bed import position_seek

    monkeypatch.setattr(position_seek, "POSITION_CHECK_INTERVAL", 0.005)
    monkeypatch.setattr(position_seek.PositionSeekPolicy, "check_interval", 0.005)

    single_data = {
        CONF_ADDRESS: INTRETECH_ADDR,
        CONF_NAME: "SUTA 900i",
        CONF_BED_TYPE: BED_TYPE_SUTA_INTRETECH,
        CONF_PROTOCOL_VARIANT: app.MODEL_900I,
        CONF_BLE_DEVICE_NAME: "SUTA 900i",
        CONF_SUTA_INTRETECH_PIN: "",
        CONF_MOTOR_COUNT: 4,
        CONF_HAS_MASSAGE: True,
        CONF_DISABLE_ANGLE_SENSING: False,
        "capabilities": {BED_TYPE_SUTA_INTRETECH: {"bed_count": 2, "fw_minor": 22}},
    }
    paired_data = build_single_address_pair_entry_data(
        single_data, name="SUTA 900i"
    )
    entry = MockConfigEntry(
        domain=DOMAIN, title="SUTA 900i", data=paired_data, unique_id=INTRETECH_ADDR
    )
    entry.add_to_hass(hass)

    inner = AdjustableBedCoordinator(hass, entry)
    client = _FakeSutaClient(
        INTRETECH_ADDR,
        bed_count=2,
        side_back_pct={wire.BED_LEFT: 60, wire.BED_RIGHT: 10},
    )
    inner._client = cast(Any, client)
    controller = await create_controller(
        inner, BED_TYPE_SUTA_INTRETECH, app.MODEL_900I, cast(Any, client), device_name="SUTA 900i"
    )
    assert isinstance(controller, SutaIntretechController)
    inner._controller = controller
    session = _FakeSession(inner, controller)
    await controller.async_on_connect(session)

    paired = SingleAddressPairedCoordinator(hass, entry, inner)
    left_child = paired.children[SIDE_LEFT]
    right_child = paired.children[SIDE_RIGHT]

    with patch.object(inner, "async_ensure_connected", AsyncMock(return_value=True)):
        await left_child.async_read_initial_positions()
        await right_child.async_read_initial_positions()
        assert left_child.position_data["back"] == 39.0
        assert right_child.position_data["back"] == 6.5

        # Seeking Right to Left's current angle (39.0) must drive BED_RIGHT up,
        # never declare ALREADY_AT_TARGET from Left's feedback.
        client.writes.clear()
        await paired.async_seek_position(
            "back",
            39.0,
            lambda c: c.move_back_up(),
            lambda c: c.move_back_down(),
            lambda c: c.move_back_stop(),
            side=SIDE_RIGHT,
        )
        right_moves = [
            (w[1][4], w[1][6], w[1][7])
            for w in client.writes
            if w[1][4] in (wire.KEY_BACK_UP, wire.KEY_BACK_DOWN)
        ]
        right_queries = [
            w[1][6] for w in client.writes if w[1][4] == wire.SUBCMD_GET_BED_POSITION
        ]
        assert right_moves
        assert all(key == wire.KEY_BACK_UP and bed == wire.BED_RIGHT for key, bed, _ in right_moves)
        assert right_queries and all(bed == wire.BED_RIGHT for bed in right_queries)
        assert right_child.position_data["back"] == 39.0
        assert left_child.position_data["back"] == 39.0

        # Seeking Both when Left (6.5) is below target (32.5) and Right (52.0) is
        # above target must seek each side independently in opposite directions.
        client.side_back_pct = {wire.BED_LEFT: 10, wire.BED_RIGHT: 80}
        await left_child.async_read_initial_positions()
        await right_child.async_read_initial_positions()
        assert left_child.position_data["back"] == 6.5
        assert right_child.position_data["back"] == 52.0

        client.writes.clear()
        await paired.async_seek_position(
            "back",
            32.5,
            lambda c: c.move_back_up(),
            lambda c: c.move_back_down(),
            lambda c: c.move_back_stop(),
            side=SIDE_BOTH,
        )
        left_moves = [
            w[1][4]
            for w in client.writes
            if w[1][4] in (wire.KEY_BACK_UP, wire.KEY_BACK_DOWN) and w[1][6] == wire.BED_LEFT
        ]
        right_both_moves = [
            w[1][4]
            for w in client.writes
            if w[1][4] in (wire.KEY_BACK_UP, wire.KEY_BACK_DOWN) and w[1][6] == wire.BED_RIGHT
        ]
        both_moves = [
            w[1][4]
            for w in client.writes
            if w[1][4] in (wire.KEY_BACK_UP, wire.KEY_BACK_DOWN) and w[1][6] == wire.BED_BOTH
        ]
        assert left_moves and all(k == wire.KEY_BACK_UP for k in left_moves)
        assert right_both_moves and all(k == wire.KEY_BACK_DOWN for k in right_both_moves)
        assert both_moves == []
        assert left_child.position_data["back"] == 32.5
        assert right_child.position_data["back"] == 32.5

    inner._cancel_disconnect_timer()


async def test_intretech_read_positions_awaits_delayed_notification(
    hass: HomeAssistant, fast_suta_timing: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """read_positions() waits for a 0x54 reply delivered after write_gatt_char returns."""
    from custom_components.adjustable_bed import position_seek

    monkeypatch.setattr(position_seek, "POSITION_CHECK_INTERVAL", 0.005)
    monkeypatch.setattr(position_seek.PositionSeekPolicy, "check_interval", 0.005)

    coordinator, controller, client, _session = await _make_connected(
        hass,
        ble_name="SUTA 900i",
        client_kwargs={
            "bed_count": 2,
            "side_back_pct": {wire.BED_LEFT: 20, wire.BED_RIGHT: 60},
            "position_reply_delay_s": 0.01,
        },
    )
    coordinator.clear_position_feedback(
        ("back", "legs", "head", "left_back", "left_legs", "left_head")
    )
    assert coordinator.position_data == {}

    # A stale/unsolicited Left report arriving while waiting for Right must not
    # satisfy Right's read.
    await controller.select_controlled_side(SIDE_RIGHT)
    coordinator.clear_position_feedback(("back", "legs", "head"))
    asyncio.get_running_loop().call_later(
        0.002, client.emit, _pos_rx(bed=wire.BED_LEFT, back_pct=10)
    )
    await controller.read_positions()
    assert coordinator.position_data["back"] == 39.0

    # Seek succeeds even when every 0x54 arrives asynchronously after the write.
    with patch.object(coordinator, "async_ensure_connected", AsyncMock(return_value=True)):
        await coordinator.async_seek_position(
            "back",
            45.5,
            lambda c: c.move_back_up(),
            lambda c: c.move_back_down(),
            lambda c: c.move_back_stop(),
        )
    assert coordinator.position_data["back"] == 45.5
    coordinator._cancel_disconnect_timer()


async def test_intretech_per_side_light_state_and_mixed_both_toggle(
    hass: HomeAssistant, fast_suta_timing: None
) -> None:
    """Per-side light feedback keeps Left/Right toggles independent and handles mixed Both."""
    coordinator, controller, client, _session = await _make_connected(
        hass,
        ble_name="SUTA 900i",
        client_kwargs={
            "bed_count": 2,
            "side_light_on": {wire.BED_LEFT: True, wire.BED_RIGHT: False},
        },
    )
    assert coordinator.controller_state.get(sided(UNDER_BED_LIGHTS_ON, SIDE_LEFT)) is True

    # Right is OFF while Left is ON: Right turn_on must query Right and toggle BED_RIGHT.
    client.writes.clear()
    with controller.side_scope(SIDE_RIGHT):
        await controller.lights_on()
    assert [w[1][4:7] for w in client.writes] == [
        bytes((wire.SUBCMD_GET_BED_POSITION, 0x02, wire.BED_RIGHT)),
        bytes((wire.KEY_LIGHT, 0x02, wire.BED_RIGHT)),
    ]
    assert client.side_light_on == {wire.BED_LEFT: True, wire.BED_RIGHT: True}

    # Mixed state on Both: Left=ON, Right=OFF -> Both lights_on toggles ONLY Right.
    client.side_light_on = {wire.BED_LEFT: True, wire.BED_RIGHT: False}
    client.emit(_pos_rx(bed=wire.BED_LEFT, light_on=True))
    client.emit(_pos_rx(bed=wire.BED_RIGHT, light_on=False))
    client.writes.clear()
    await controller.lights_on()
    assert [w[1][4:7] for w in client.writes] == [bytes((wire.KEY_LIGHT, 0x02, wire.BED_RIGHT))]
    assert client.side_light_on == {wire.BED_LEFT: True, wire.BED_RIGHT: True}

    # Mixed state on Both: Left=ON, Right=OFF -> Both lights_off toggles ONLY Left.
    client.side_light_on = {wire.BED_LEFT: True, wire.BED_RIGHT: False}
    client.emit(_pos_rx(bed=wire.BED_LEFT, light_on=True))
    client.emit(_pos_rx(bed=wire.BED_RIGHT, light_on=False))
    client.writes.clear()
    await controller.lights_off()
    assert [w[1][4:7] for w in client.writes] == [bytes((wire.KEY_LIGHT, 0x02, wire.BED_LEFT))]
    assert client.side_light_on == {wire.BED_LEFT: False, wire.BED_RIGHT: False}


@pytest.mark.parametrize(
    ("bed_count", "expected_error"),
    [(1, "single_address_pairing_unsupported"), (2, None)],
)
async def test_single_address_pairing_gates_framed_one_bed_and_probes_unknown(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    fast_suta_timing: None,
    bed_count: int,
    expected_error: str | None,
) -> None:
    """Framed single-bed receivers cannot pair; unknown count probes live."""
    # Pure pairing helper rules
    assert supports_single_address_pairing(BED_TYPE_SUTA_INTRETECH, address=LEGACY_ADDR) is True
    assert single_address_pairing_needs_proof(BED_TYPE_SUTA_INTRETECH, "auto", address=LEGACY_ADDR) is False
    assert (
        supports_single_address_pairing(
            BED_TYPE_SUTA_INTRETECH,
            address=INTRETECH_ADDR,
            capabilities={BED_TYPE_SUTA_INTRETECH: {"bed_count": 1}},
        )
        is False
    )
    assert (
        supports_single_address_pairing(
            BED_TYPE_SUTA_INTRETECH,
            address=INTRETECH_ADDR,
            capabilities={BED_TYPE_SUTA_INTRETECH: {"bed_count": 2}},
        )
        is True
    )
    assert (
        single_address_pairing_needs_proof(
            BED_TYPE_SUTA_INTRETECH,
            "auto",
            address=INTRETECH_ADDR,
            capabilities={BED_TYPE_SUTA_INTRETECH: {"bed_count": 2}},
        )
        is False
    )
    assert (
        single_address_pairing_needs_proof(
            BED_TYPE_SUTA_INTRETECH, "auto", address=INTRETECH_ADDR
        )
        is True
    )

    entry = MockConfigEntry(
        domain=DOMAIN,
        title="SUTA 900i",
        data={
            CONF_ADDRESS: INTRETECH_ADDR,
            CONF_NAME: "SUTA 900i",
            CONF_BED_TYPE: BED_TYPE_SUTA_INTRETECH,
            CONF_PROTOCOL_VARIANT: app.MODEL_900I,
            CONF_BLE_DEVICE_NAME: "SUTA 900i",
        },
        unique_id=INTRETECH_ADDR,
    )
    entry.add_to_hass(hass)
    with pytest.raises(ValueError, match="two-bed"):
        build_single_address_pair_entry_data(entry.data, name="SUTA 900i")

    coordinator = AdjustableBedCoordinator(hass, entry)
    fake_client = _FakeSutaClient(INTRETECH_ADDR, bed_count=bed_count)
    controller = await create_controller(
        coordinator, BED_TYPE_SUTA_INTRETECH, app.MODEL_900I, None, device_name="SUTA 900i"
    )
    assert isinstance(controller, SutaIntretechController)
    assert controller.supports_single_address_pairing is False
    coordinator._capability_controller = controller
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    async def fake_connect(reset_timer: bool = True) -> bool:
        del reset_timer
        coordinator._client = cast(Any, fake_client)
        coordinator._controller = controller
        await controller.async_on_connect(_FakeSession(coordinator, controller))
        return True

    with patch.object(coordinator, "async_ensure_connected", side_effect=fake_connect) as ensure:
        menu = await hass.config_entries.options.async_init(entry.entry_id)
        assert "pair_sides" in menu["menu_options"]
        progress = await hass.config_entries.options.async_configure(
            menu["flow_id"], {"next_step_id": "pair_sides"}
        )
        assert progress["type"] == FlowResultType.SHOW_PROGRESS
        await hass.async_block_till_done()
        result = await hass.config_entries.options.async_configure(progress["flow_id"])

    ensure.assert_awaited_once()
    assert result["step_id"] == "pair_sides"
    assert controller.supports_single_address_pairing is (bed_count == 2)
    assert result.get("errors") == ({"base": expected_error} if expected_error else None)
    coordinator._cancel_disconnect_timer()


async def test_intretech_alarm_service_rejects_conflicting_paired_side(
    hass: HomeAssistant, fast_suta_timing: None
) -> None:
    """Targeting a paired child device rejects a conflicting bed_side before any write."""
    from custom_components.adjustable_bed.services import async_register_services

    single_data = {
        CONF_ADDRESS: INTRETECH_ADDR,
        CONF_NAME: "SUTA 900i",
        CONF_BED_TYPE: BED_TYPE_SUTA_INTRETECH,
        CONF_PROTOCOL_VARIANT: app.MODEL_900I,
        CONF_BLE_DEVICE_NAME: "SUTA 900i",
        "capabilities": {BED_TYPE_SUTA_INTRETECH: {"bed_count": 2, "fw_minor": 22}},
    }
    paired_data = build_single_address_pair_entry_data(single_data, name="SUTA 900i")
    entry = MockConfigEntry(
        domain=DOMAIN, title="SUTA 900i", data=paired_data, unique_id=INTRETECH_ADDR
    )
    entry.add_to_hass(hass)
    cast(Any, entry).mock_state(hass, ConfigEntryState.LOADED)

    inner = AdjustableBedCoordinator(hass, entry)
    client = _FakeSutaClient(INTRETECH_ADDR, bed_count=2)
    inner._client = cast(Any, client)
    controller = await create_controller(
        inner, BED_TYPE_SUTA_INTRETECH, app.MODEL_900I, cast(Any, client), device_name="SUTA 900i"
    )
    assert isinstance(controller, SutaIntretechController)
    inner._controller = controller
    await controller.async_on_connect(_FakeSession(inner, controller))

    paired = SingleAddressPairedCoordinator(hass, entry, inner)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = paired
    _async_ensure_paired_device_registry(hass, entry, paired)
    await async_register_services(hass)

    dev_reg = dr.async_get(hass)
    left_device = dev_reg.async_get_child_device_by_identifier(
        side_identifier(paired, SIDE_LEFT), entry.entry_id
    )
    assert left_device is not None

    # Conflicting bed_side ("right") against the Left child device must fail with zero writes.
    client.writes.clear()
    with pytest.raises(ServiceValidationError) as exc:
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SUTA_INTRETECH_ALARM,
            {
                "device_id": left_device.id,
                "action": "delete",
                "slot": 1,
                "bed_side": SIDE_RIGHT,
                "confirmed": True,
            },
            blocking=True,
        )
    assert exc.value.translation_key == "side_selection_conflict"
    assert client.writes == []

    # Omitting bed_side honors the Left child's resolved side (BED_LEFT = 0x21).
    with patch.object(inner, "async_ensure_connected", AsyncMock(return_value=True)):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SUTA_INTRETECH_ALARM,
            {
                "device_id": left_device.id,
                "action": "delete",
                "slot": 1,
                "confirmed": True,
            },
            blocking=True,
        )
    alarm_writes = [w[1][4:8] for w in client.writes if w[1][4] == wire.SUBCMD_SET_ALARM]
    assert alarm_writes == [bytes((wire.SUBCMD_SET_ALARM, 0x08, wire.BED_LEFT, 0))]
    inner._cancel_disconnect_timer()


async def test_intretech_standalone_both_seek_drives_each_side_independently(
    hass: HomeAssistant, fast_suta_timing: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Standalone Both seek seeks Left and Right independently instead of driving Both."""
    from custom_components.adjustable_bed import position_seek

    monkeypatch.setattr(position_seek, "POSITION_CHECK_INTERVAL", 0.005)
    monkeypatch.setattr(position_seek.PositionSeekPolicy, "check_interval", 0.005)

    coordinator, controller, client, _session = await _make_connected(
        hass,
        ble_name="SUTA 900i",
        client_kwargs={
            "bed_count": 2,
            "side_back_pct": {wire.BED_LEFT: 10, wire.BED_RIGHT: 80},
        },
    )
    assert controller.standalone_seek_sides() == (SIDE_LEFT, SIDE_RIGHT)

    client.writes.clear()
    with patch.object(coordinator, "async_ensure_connected", AsyncMock(return_value=True)):
        await coordinator.async_seek_position(
            "back",
            32.5,
            lambda c: c.move_back_up(),
            lambda c: c.move_back_down(),
            lambda c: c.move_back_stop(),
        )
    left_moves = [
        w[1][4]
        for w in client.writes
        if w[1][4] in (wire.KEY_BACK_UP, wire.KEY_BACK_DOWN) and w[1][6] == wire.BED_LEFT
    ]
    right_moves = [
        w[1][4]
        for w in client.writes
        if w[1][4] in (wire.KEY_BACK_UP, wire.KEY_BACK_DOWN) and w[1][6] == wire.BED_RIGHT
    ]
    both_moves = [
        w[1][4]
        for w in client.writes
        if w[1][4] in (wire.KEY_BACK_UP, wire.KEY_BACK_DOWN) and w[1][6] == wire.BED_BOTH
    ]
    assert left_moves and all(k == wire.KEY_BACK_UP for k in left_moves)
    assert right_moves and all(k == wire.KEY_BACK_DOWN for k in right_moves)
    assert both_moves == []
    assert client.side_back_pct == {wire.BED_LEFT: 50, wire.BED_RIGHT: 50}

    # Even when Left is already at target (32.5) and Right is at 100% (65.0),
    # Right must still seek down to 32.5.
    client.side_back_pct = {wire.BED_LEFT: 50, wire.BED_RIGHT: 100}
    client.writes.clear()
    with patch.object(coordinator, "async_ensure_connected", AsyncMock(return_value=True)):
        await coordinator.async_seek_position(
            "back",
            32.5,
            lambda c: c.move_back_up(),
            lambda c: c.move_back_down(),
            lambda c: c.move_back_stop(),
        )
    assert client.side_back_pct == {wire.BED_LEFT: 50, wire.BED_RIGHT: 50}
    assert not any(
        w[1][4] in (wire.KEY_BACK_UP, wire.KEY_BACK_DOWN) and w[1][6] != wire.BED_RIGHT
        for w in client.writes
    )
    coordinator._cancel_disconnect_timer()


async def test_intretech_paired_parent_services_and_both_refresh(
    hass: HomeAssistant, fast_suta_timing: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Paired parent supports set_position/set_positions, Both refresh, alarm, and PIN change."""
    from custom_components.adjustable_bed import position_seek
    from custom_components.adjustable_bed.services import (
        SERVICE_SET_POSITION,
        SERVICE_SET_POSITIONS,
        async_register_services,
    )

    monkeypatch.setattr(position_seek, "POSITION_CHECK_INTERVAL", 0.005)
    monkeypatch.setattr(position_seek.PositionSeekPolicy, "check_interval", 0.005)

    single_data = {
        CONF_ADDRESS: INTRETECH_ADDR,
        CONF_NAME: "SUTA 900i",
        CONF_BED_TYPE: BED_TYPE_SUTA_INTRETECH,
        CONF_PROTOCOL_VARIANT: app.MODEL_900I,
        CONF_BLE_DEVICE_NAME: "SUTA 900i",
        CONF_SUTA_INTRETECH_PIN: "",
        CONF_MOTOR_COUNT: 4,
        CONF_HAS_MASSAGE: True,
        CONF_DISABLE_ANGLE_SENSING: False,
        "capabilities": {BED_TYPE_SUTA_INTRETECH: {"bed_count": 2, "fw_minor": 22}},
    }
    paired_data = build_single_address_pair_entry_data(single_data, name="SUTA 900i")
    entry = MockConfigEntry(
        domain=DOMAIN, title="SUTA 900i", data=paired_data, unique_id=INTRETECH_ADDR
    )
    entry.add_to_hass(hass)
    cast(Any, entry).mock_state(hass, ConfigEntryState.LOADED)

    inner = AdjustableBedCoordinator(hass, entry)
    client = _FakeSutaClient(
        INTRETECH_ADDR,
        bed_count=2,
        side_back_pct={wire.BED_LEFT: 10, wire.BED_RIGHT: 80},
    )
    inner._client = cast(Any, client)
    controller = await create_controller(
        inner, BED_TYPE_SUTA_INTRETECH, app.MODEL_900I, cast(Any, client), device_name="SUTA 900i"
    )
    assert isinstance(controller, SutaIntretechController)
    inner._controller = controller
    await controller.async_on_connect(_FakeSession(inner, controller))

    paired = SingleAddressPairedCoordinator(hass, entry, inner)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = paired
    _async_ensure_paired_device_registry(hass, entry, paired)
    await async_register_services(hass)

    dev_reg = dr.async_get(hass)
    parent_device = dev_reg.async_get_device_by_identifier(
        (DOMAIN, INTRETECH_ADDR), entry.entry_id
    )
    assert parent_device is not None

    left_child = paired.children[SIDE_LEFT]
    right_child = paired.children[SIDE_RIGHT]

    with patch.object(inner, "async_ensure_connected", AsyncMock(return_value=True)):
        # set_position targeting the paired parent splits Both and moves each side independently.
        client.writes.clear()
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SET_POSITION,
            {"device_id": parent_device.id, "motor": "back", "position": 32.5},
            blocking=True,
        )
        assert left_child.position_data["back"] == 32.5
        assert right_child.position_data["back"] == 32.5
        assert client.side_back_pct == {wire.BED_LEFT: 50, wire.BED_RIGHT: 50}

        # set_positions targeting the paired parent also uses split targets cleanly.
        client.side_back_pct = {wire.BED_LEFT: 20, wire.BED_RIGHT: 70}
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SET_POSITIONS,
            {
                "device_id": parent_device.id,
                "positions": [{"motor": "back", "position": 39.0}],
            },
            blocking=True,
        )
        assert left_child.position_data["back"] == 39.0
        assert right_child.position_data["back"] == 39.0

        # Native Both command refreshes BOTH Left and Right feedback afterward.
        client.writes.clear()
        await paired.async_execute_controller_command(
            lambda c: c.preset_flat(), side=SIDE_BOTH
        )
        pos_queries = [
            w[1][6] for w in client.writes if w[1][4] == wire.SUBCMD_GET_BED_POSITION
        ]
        assert pos_queries == [wire.BED_LEFT, wire.BED_RIGHT]
        assert left_child.position_data["back"] == 0.0
        assert right_child.position_data["back"] == 0.0

        # Stored-alarm list and delete work against the paired parent and preserve bed_side.
        listed = await hass.services.async_call(
            DOMAIN,
            SERVICE_SUTA_INTRETECH_ALARM,
            {"device_id": parent_device.id, "action": "list"},
            blocking=True,
            return_response=True,
        )
        assert isinstance(listed, dict)
        assert listed["stream_complete_confirmed"] is False
        assert len(listed["alarms"]) == 1

        client.writes.clear()
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SUTA_INTRETECH_ALARM,
            {
                "device_id": parent_device.id,
                "action": "delete",
                "slot": 1,
                "bed_side": SIDE_RIGHT,
                "confirmed": True,
            },
            blocking=True,
        )
        assert [w[1][4:8] for w in client.writes if w[1][4] == wire.SUBCMD_SET_ALARM] == [
            bytes((wire.SUBCMD_SET_ALARM, 0x08, wire.BED_RIGHT, 0))
        ]

        # PIN change works against the paired parent, persists to the config entry,
        # and does not issue post-reset position queries (0x53).
        client.writes.clear()
        cast(Any, inner).async_disconnect = AsyncMock()
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SUTA_INTRETECH_CHANGE_PIN,
            {
                "device_id": parent_device.id,
                CONF_SUTA_INTRETECH_PIN: "654321",
                "suta_intretech_pin_confirmation": "654321",
                "confirmed": True,
            },
            blocking=True,
        )
        assert entry.data[CONF_SUTA_INTRETECH_PIN] == "654321"
        assert client.pin == "654321"
        assert not any(w[1][4] == wire.SUBCMD_GET_BED_POSITION for w in client.writes)
        inner.async_disconnect.assert_awaited_once()

    inner._cancel_disconnect_timer()


async def test_intretech_set_position_preflight_uses_model_specs(
    hass: HomeAssistant, fast_suta_timing: None
) -> None:
    """set_position/set_positions preflight only allows axes declared in position_number_specs."""
    from custom_components.adjustable_bed.services import (
        SERVICE_SET_POSITION,
        SERVICE_SET_POSITIONS,
        async_register_services,
    )

    await async_register_services(hass)
    dev_reg = dr.async_get(hass)

    # 900i has head/back/legs (never feet): set_positions must fail before moving back.
    coord_900, _ctrl_900, client_900, _ = await _make_connected(
        hass, ble_name="SUTA 900i", variant=app.MODEL_900I, client_kwargs={"bed_count": 1}
    )
    cast(Any, coord_900.entry).mock_state(hass, ConfigEntryState.LOADED)
    hass.data.setdefault(DOMAIN, {})[coord_900.entry.entry_id] = coord_900
    dev_900 = dev_reg.async_get_or_create(
        config_entry_id=coord_900.entry.entry_id,
        identifiers={(DOMAIN, INTRETECH_ADDR)},
        name="SUTA 900i",
    )
    client_900.writes.clear()
    with pytest.raises(ServiceValidationError) as exc_900:
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SET_POSITIONS,
            {
                "device_id": dev_900.id,
                "positions": [
                    {"motor": "back", "position": 20.0},
                    {"motor": "feet", "position": 10.0},
                ],
            },
            blocking=True,
        )
    assert exc_900.value.translation_key == "invalid_motor_for_bed_type"
    assert client_900.writes == []

    # 800l has back/legs only (no head, no feet) despite having 3 motors (back/lumbar/legs).
    addr_800l = "A4:0D:BC:44:55:66"
    coord_800l, _ctrl_800l, client_800l, _ = await _make_connected(
        hass,
        address=addr_800l,
        ble_name="SUTA 800l",
        variant=app.MODEL_800L,
        client_kwargs={"bed_count": 1},
    )
    cast(Any, coord_800l.entry).mock_state(hass, ConfigEntryState.LOADED)
    hass.data.setdefault(DOMAIN, {})[coord_800l.entry.entry_id] = coord_800l
    dev_800l = dev_reg.async_get_or_create(
        config_entry_id=coord_800l.entry.entry_id,
        identifiers={(DOMAIN, addr_800l)},
        name="SUTA 800l",
    )
    client_800l.writes.clear()
    with pytest.raises(ServiceValidationError) as exc_800l:
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SET_POSITION,
            {"device_id": dev_800l.id, "motor": "head", "position": 15.0},
            blocking=True,
        )
    assert exc_800l.value.translation_key == "invalid_motor_for_bed_type"
    assert client_800l.writes == []

    # Legacy SUTA does not support position feedback even if angle sensing were enabled.
    coord_leg, _ctrl_leg, _client_leg, _ = await _make_connected(
        hass, address=LEGACY_ADDR, ble_name="SUTA 900i", variant=app.MODEL_900I
    )
    coord_leg._disable_angle_sensing = False
    cast(Any, coord_leg.entry).mock_state(hass, ConfigEntryState.LOADED)
    hass.data.setdefault(DOMAIN, {})[coord_leg.entry.entry_id] = coord_leg
    dev_leg = dev_reg.async_get_or_create(
        config_entry_id=coord_leg.entry.entry_id,
        identifiers={(DOMAIN, LEGACY_ADDR)},
        name="SUTA Legacy",
    )
    with pytest.raises(ServiceValidationError) as exc_leg:
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SET_POSITION,
            {"device_id": dev_leg.id, "motor": "back", "position": 20.0},
            blocking=True,
        )
    assert exc_leg.value.translation_key == "position_feedback_not_supported"


async def test_intretech_position_waiter_ignores_report_during_pacing(
    hass: HomeAssistant, fast_suta_timing: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pre-query 0x54 arriving during inter-frame pacing must not satisfy the new query."""
    coordinator, controller, client, _session = await _make_connected(
        hass,
        ble_name="SUTA 900i",
        client_kwargs={
            "bed_count": 1,
            "side_back_pct": {wire.BED_LEFT: 70},
            "position_reply_delay_s": 0.005,
        },
    )
    assert controller._link is not None
    monkeypatch.setattr(app, "MIN_INTER_FRAME_MS", 30)
    monkeypatch.setattr(app, "ACK_TIMEOUT_S", 0.2)
    controller._link.last_write_time = asyncio.get_running_loop().time()

    # Deliver a stale Left report 5 ms into the 30 ms pacing wait (before 0x53 is written).
    asyncio.get_running_loop().call_later(
        0.005, client.emit, _pos_rx(bed=wire.BED_LEFT, back_pct=10)
    )
    await controller.read_positions()
    # Must reflect the real post-write reply (70% -> 45.5°), not the pre-query 10% (6.5°).
    assert coordinator.position_data["back"] == 45.5


async def test_intretech_alarm_ack_matches_side_and_slot_and_handles_reject(
    hass: HomeAssistant, fast_suta_timing: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Alarm ACKs ignore mismatched side/slot replies and still catch explicit rejections."""
    _coordinator, controller, client, _session = await _make_connected(
        hass,
        ble_name="SUTA 900i",
        client_kwargs={"bed_count": 2, "alarm_ack_delay_s": 0.015},
    )
    monkeypatch.setattr(app, "ACK_TIMEOUT_S", 0.2)
    fixed_now = datetime(2026, 12, 22, 14, 30, 45, tzinfo=ZoneInfo("UTC"))

    # Inject a wrong-side ACK (BED_RIGHT, slot 0) and a wrong-slot ACK (BED_LEFT, slot 1)
    # before the real (BED_LEFT, slot 0) ACK arrives.
    loop = asyncio.get_running_loop()
    loop.call_later(0.002, client.emit, _rx_frame(wire.RX_ALARM_ACK, bytes((wire.BED_RIGHT, 0))))
    loop.call_later(0.005, client.emit, _rx_frame(wire.RX_ALARM_ACK, bytes((wire.BED_LEFT, 1))))

    with controller.side_scope(SIDE_LEFT):
        await controller.configure_alarm(
            AlarmRequest(
                enabled=True,
                hour=7,
                minute=30,
                weekdays=(0, 1, 2, 3, 4),
                slot=1,
                wake_action="zero_g",
                head_massage_level=1,
                foot_massage_level=0,
                reference_time=fixed_now,
            )
        )
    assert (wire.BED_LEFT, 0) in controller._alarms

    # Explicit rejection for another side is ignored; rejection for the addressed side fails.
    client.reject_alarm = True
    loop.call_later(0.002, client.emit, _rx_frame(wire.RX_ALARM_ACK, bytes((wire.BED_RIGHT, 0xFF))))
    with (
        controller.side_scope(SIDE_LEFT),
        pytest.raises(ServiceValidationError) as exc,
    ):
        await controller.delete_alarm(1)
    assert exc.value.translation_key == "suta_intretech_alarm_rejected"
    assert (wire.BED_LEFT, 0) in controller._alarms


async def test_intretech_seek_rejects_stale_pacing_report_when_query_drops(
    hass: HomeAssistant, fast_suta_timing: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pre-submit report updates display state, but a timed-out seek query must fail."""
    coordinator, controller, client, _session = await _make_connected(
        hass,
        ble_name="SUTA 900i",
        client_kwargs={"bed_count": 1, "side_back_pct": {wire.BED_LEFT: 50}},
    )
    assert controller._link is not None
    client.drop_position_reply = True
    monkeypatch.setattr(app, "MIN_INTER_FRAME_MS", 30)
    monkeypatch.setattr(app, "ACK_TIMEOUT_S", 0.04)
    controller._link.last_write_time = asyncio.get_running_loop().time()

    # Deliver an unsolicited Left report at target angle (65.0) during the pacing sleep.
    asyncio.get_running_loop().call_later(
        0.005, client.emit, _pos_rx(bed=wire.BED_LEFT, back_pct=100)
    )
    with (
        patch.object(coordinator, "async_ensure_connected", AsyncMock(return_value=True)),
        pytest.raises(PositionFeedbackError) as exc,
    ):
        await coordinator.async_seek_position(
            "back",
            65.0,
            lambda c: c.move_back_up(),
            lambda c: c.move_back_down(),
            lambda c: c.move_back_stop(),
        )
    assert exc.value.translation_key == "position_feedback_missing"
    # Display state still reflects the unsolicited report.
    assert coordinator.position_data["back"] == 65.0
    coordinator._cancel_disconnect_timer()


async def test_intretech_seek_blocks_same_side_after_timed_out_query_until_reconnect(
    hass: HomeAssistant, fast_suta_timing: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A delayed 0x54 from an earlier timed-out query cannot satisfy a later seek."""
    from custom_components.adjustable_bed import position_seek

    monkeypatch.setattr(position_seek, "POSITION_CHECK_INTERVAL", 0.005)
    monkeypatch.setattr(position_seek.PositionSeekPolicy, "check_interval", 0.005)

    coordinator, controller, client, _session = await _make_connected(
        hass,
        ble_name="SUTA 900i",
        client_kwargs={"bed_count": 2, "side_back_pct": {wire.BED_LEFT: 50, wire.BED_RIGHT: 50}},
    )
    await controller.select_controlled_side(SIDE_LEFT)

    # First read_positions() times out after submitting 0x53 for BED_LEFT.
    client.drop_position_reply = True
    monkeypatch.setattr(app, "ACK_TIMEOUT_S", 0.02)
    await controller.read_positions()
    assert controller._link is not None
    assert wire.BED_LEFT in controller._link.tainted_seek_beds

    # Even if an unrelated same-side notification clears pending_position_queries
    # back to 0 before the seek starts, the timeout taint must still block the seek.
    client.emit(_pos_rx(bed=wire.BED_LEFT, back_pct=50))
    assert controller._link.pending_position_queries.get(wire.BED_LEFT, 0) == 0

    # The bed is still at 32.5° (50%), the seek's own query gets no reply, and
    # the delayed 65.0° (100%) reply arrives during the seek.
    asyncio.get_running_loop().call_later(
        0.005, client.emit, _pos_rx(bed=wire.BED_LEFT, back_pct=100)
    )
    with (
        patch.object(coordinator, "async_ensure_connected", AsyncMock(return_value=True)),
        pytest.raises(PositionFeedbackError) as exc,
    ):
        await coordinator.async_seek_position(
            "back",
            65.0,
            lambda c: c.move_back_up(),
            lambda c: c.move_back_down(),
            lambda c: c.move_back_stop(),
        )
    assert exc.value.translation_key == "position_feedback_missing"

    # Wait for the delayed 65.0° notification to drain; same-side seek stays blocked
    # on this connection even after the late reply arrives.
    await asyncio.sleep(0.02)
    client.drop_position_reply = False
    with (
        patch.object(coordinator, "async_ensure_connected", AsyncMock(return_value=True)),
        pytest.raises(PositionFeedbackError) as exc_still_blocked,
    ):
        await coordinator.async_seek_position(
            "back",
            65.0,
            lambda c: c.move_back_up(),
            lambda c: c.move_back_down(),
            lambda c: c.move_back_stop(),
        )
    assert exc_still_blocked.value.translation_key == "position_feedback_missing"

    # Reconnecting establishes a fresh BLE link, clearing the taint so seek works.
    controller.on_disconnect()
    await controller.async_on_connect(_FakeSession(coordinator, controller))
    client.side_back_pct[wire.BED_LEFT] = 50
    with patch.object(coordinator, "async_ensure_connected", AsyncMock(return_value=True)):
        await coordinator.async_seek_position(
            "back",
            45.5,
            lambda c: c.move_back_up(),
            lambda c: c.move_back_down(),
            lambda c: c.move_back_stop(),
        )
    assert client.side_back_pct[wire.BED_LEFT] == 70
    assert coordinator.position_data["back"] == 45.5

    # An unanswered startup 0x53 also blocks same-side seeks on that connection.
    controller.on_disconnect()
    client.drop_position_reply = True
    await controller.async_on_connect(_FakeSession(coordinator, controller))
    client.drop_position_reply = False
    with (
        patch.object(coordinator, "async_ensure_connected", AsyncMock(return_value=True)),
        pytest.raises(PositionFeedbackError) as exc_startup,
    ):
        await coordinator.async_seek_position(
            "back",
            45.5,
            lambda c: c.move_back_up(),
            lambda c: c.move_back_down(),
            lambda c: c.move_back_stop(),
        )
    assert exc_startup.value.translation_key == "position_feedback_missing"
    coordinator._cancel_disconnect_timer()


async def test_intretech_failed_release_retains_active_key_for_stop_all(
    hass: HomeAssistant, fast_suta_timing: None
) -> None:
    """If motor release raises on an open link, active_key stays set so stop_all retries."""
    coordinator, controller, client, _session = await _make_connected(
        hass,
        ble_name="SUTA 900i",
        client_kwargs={"bed_count": 1, "fail_release_once": True},
    )
    assert controller._link is not None

    # Pre-submit cancellation must not record active_key.
    coordinator.cancel_command.set()
    await controller.move_back_up()
    assert controller._link.active_key is None
    coordinator.cancel_command.clear()

    # Transient failure on release write leaves active_key/active_bed intact.
    client.writes.clear()
    with pytest.raises(ConnectionError, match="Transient release"):
        await controller.move_back_up()
    assert controller._link.active_key == wire.KEY_BACK_UP
    assert controller._link.active_bed == wire.BED_LEFT

    # Follow-up stop_all retries the release frame and clears active_key upon success.
    client.writes.clear()
    await controller.stop_all()
    assert len(client.writes) == 1
    assert client.writes[0][1][4:8] == bytes((wire.KEY_BACK_UP, 0x02, wire.BED_LEFT, 0x00))
    assert controller._link.active_key is None
    assert controller._link.active_bed is None
    coordinator._cancel_disconnect_timer()


async def test_intretech_alarm_service_rejects_fractional_slot_and_stopped_execution(
    hass: HomeAssistant, fast_suta_timing: None
) -> None:
    """Alarm service rejects fractional slots and surfaces action_stopped when preempted."""
    from custom_components.adjustable_bed.services import async_register_services

    coordinator, _controller, client, _session = await _make_connected(
        hass, ble_name="SUTA 900i", client_kwargs={"bed_count": 1}
    )
    cast(Any, coordinator.entry).mock_state(hass, ConfigEntryState.LOADED)
    hass.data.setdefault(DOMAIN, {})[coordinator.entry.entry_id] = coordinator
    dev_reg = dr.async_get(hass)
    device = dev_reg.async_get_or_create(
        config_entry_id=coordinator.entry.entry_id,
        identifiers={(DOMAIN, INTRETECH_ADDR)},
        name="SUTA 900i",
    )
    await async_register_services(hass)

    # Fractional slot must be rejected rather than truncated to slot 1.
    client.writes.clear()
    with pytest.raises(ServiceValidationError) as slot_exc:
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SUTA_INTRETECH_ALARM,
            {"device_id": device.id, "action": "delete", "slot": 1.9, "confirmed": True},
            blocking=True,
        )
    assert slot_exc.value.translation_key == "whole_number_required"
    assert client.writes == []

    # If _execute_sided returns early without running the callback (STOP/preempt), fail.
    with (
        patch(
            "custom_components.adjustable_bed.beds.suta_intretech.services._execute_sided",
            AsyncMock(return_value=None),
        ),
        pytest.raises(ServiceValidationError) as exc,
    ):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SUTA_INTRETECH_ALARM,
            {"device_id": device.id, "action": "list"},
            blocking=True,
            return_response=True,
        )
    assert exc.value.translation_key == "action_stopped"
    coordinator._cancel_disconnect_timer()


async def test_intretech_change_pin_persists_before_reset_ack_and_checks_entry_first(
    hass: HomeAssistant, fast_suta_timing: None
) -> None:
    """New PIN persists upon 0x44/0x30 acceptance even if 0x66/0x44 fails; bad entry aborts early."""
    from custom_components.adjustable_bed.services import async_register_services

    coordinator, controller, client, _session = await _make_connected(
        hass,
        ble_name="SUTA 900i",
        client_kwargs={"bed_count": 1, "fail_reset_ack": True},
    )
    cast(Any, coordinator.entry).mock_state(hass, ConfigEntryState.LOADED)
    hass.data.setdefault(DOMAIN, {})[coordinator.entry.entry_id] = coordinator
    dev_reg = dr.async_get(hass)
    device = dev_reg.async_get_or_create(
        config_entry_id=coordinator.entry.entry_id,
        identifiers={(DOMAIN, INTRETECH_ADDR)},
        name="SUTA 900i",
    )
    await async_register_services(hass)

    # Reset ACK (0x66/0x44) fails, but PIN was already persisted when 0x44/0x30 succeeded.
    with pytest.raises(ConnectionError, match="BLE reset disconnect"):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SUTA_INTRETECH_CHANGE_PIN,
            {
                "device_id": device.id,
                CONF_SUTA_INTRETECH_PIN: "654321",
                "suta_intretech_pin_confirmation": "654321",
                "confirmed": True,
            },
            blocking=True,
        )
    assert coordinator.entry.data[CONF_SUTA_INTRETECH_PIN] == "654321"
    assert controller._pin == "654321"

    # Non-persistable entry rejects before sending any PIN modify frame.
    client.writes.clear()
    fake_entry = MagicMock()
    with (
        patch.object(coordinator, "entry", fake_entry),
        pytest.raises(ServiceValidationError) as exc,
    ):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SUTA_INTRETECH_CHANGE_PIN,
            {
                "device_id": device.id,
                CONF_SUTA_INTRETECH_PIN: "111222",
                "suta_intretech_pin_confirmation": "111222",
                "confirmed": True,
            },
            blocking=True,
        )
    assert exc.value.translation_key == "pin_not_saved"
    assert client.writes == []
    coordinator._cancel_disconnect_timer()


async def test_intretech_single_bed_refuses_paired_right_and_both_side_fallback(
    hass: HomeAssistant, fast_suta_timing: None
) -> None:
    """When bed_count != 2, paired Right/Both must never silently route to BED_LEFT."""
    coordinator, controller, client, _session = await _make_connected(
        hass, ble_name="SUTA 900i", client_kwargs={"bed_count": 1}
    )
    client.writes.clear()

    with controller.side_scope(SIDE_RIGHT):
        with pytest.raises(ServiceValidationError):
            await controller.preset_flat()
        with pytest.raises(ServiceValidationError):
            await controller.move_back_up()
        with pytest.raises(ServiceValidationError):
            await controller.delete_alarm(1)
        # Background reads return cleanly without querying Left.
        await controller.read_positions()
        assert await controller.async_read_confirmed_position("right_back") is None

    with controller.side_scope(SIDE_BOTH), pytest.raises(ServiceValidationError):
        await controller.preset_flat()

    assert client.writes == []
    coordinator._cancel_disconnect_timer()


async def test_intretech_alarm_timeout_taints_bed_until_reconnect_and_list_checks_cancel(
    hass: HomeAssistant, fast_suta_timing: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Timed-out alarm writes taint that bed until reconnect; list_alarms surfaces cancel/drop."""
    coordinator, controller, client, _session = await _make_connected(
        hass, ble_name="SUTA 900i", client_kwargs={"bed_count": 2}
    )
    monkeypatch.setattr(app, "ACK_TIMEOUT_S", 0.02)
    fixed_now = datetime(2026, 12, 22, 14, 30, 45, tzinfo=ZoneInfo("UTC"))
    req = AlarmRequest(
        enabled=True,
        hour=7,
        minute=30,
        weekdays=(0, 1, 2, 3, 4),
        slot=1,
        wake_action="zero_g",
        head_massage_level=1,
        foot_massage_level=0,
        reference_time=fixed_now,
    )

    # First write on Left times out -> BED_LEFT is tainted on this link.
    client.drop_alarm_ack = True
    with controller.side_scope(SIDE_LEFT), pytest.raises(BedNotConnectedError) as timeout_exc:
        await controller.configure_alarm(req)
    assert timeout_exc.value.translation_key == "suta_intretech_alarm_timeout"

    # Subsequent write on Left is refused even after ACKs resume, while Right still works.
    client.drop_alarm_ack = False
    client.writes.clear()
    with controller.side_scope(SIDE_LEFT), pytest.raises(BedNotConnectedError) as tainted_exc:
        await controller.delete_alarm(1)
    assert tainted_exc.value.translation_key == "suta_intretech_alarm_ambiguous"
    assert client.writes == []

    with controller.side_scope(SIDE_RIGHT):
        await controller.configure_alarm(req)
    assert (wire.BED_RIGHT, 0) in controller._alarms

    # Reconnect clears the taint so Left alarms work again.
    controller.on_disconnect()
    await controller.async_on_connect(_FakeSession(coordinator, controller))
    with controller.side_scope(SIDE_LEFT):
        await controller.configure_alarm(req)
    assert (wire.BED_LEFT, 0) in controller._alarms

    # list_alarms cancelled before submit preserves cached alarms and raises action_stopped.
    coordinator.cancel_command.set()
    with pytest.raises(ServiceValidationError) as pre_cancel_exc:
        await controller.list_alarms(refresh=True)
    assert pre_cancel_exc.value.translation_key == "action_stopped"
    assert (wire.BED_LEFT, 0) in controller._alarms
    coordinator.cancel_command.clear()

    # list_alarms cancelled during settle window raises action_stopped.
    monkeypatch.setattr(
        "custom_components.adjustable_bed.beds.suta_intretech.controller._ALARM_LIST_SETTLE_S",
        0.1,
    )
    asyncio.get_running_loop().call_later(0.01, coordinator.cancel_command.set)
    with pytest.raises(ServiceValidationError) as settle_cancel_exc:
        await controller.list_alarms(refresh=True)
    assert settle_cancel_exc.value.translation_key == "action_stopped"
    coordinator.cancel_command.clear()

    # list_alarms disconnected during settle window raises BedNotConnectedError.
    asyncio.get_running_loop().call_later(0.01, controller.on_disconnect)
    with pytest.raises(BedNotConnectedError):
        await controller.list_alarms(refresh=True)
    coordinator._cancel_disconnect_timer()


async def test_intretech_paired_both_seek_preempts_inflight_right_and_both_seeks(
    hass: HomeAssistant, fast_suta_timing: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Split Both seeks preempt an in-flight Right seek and an in-flight Both seek."""
    from custom_components.adjustable_bed import position_seek

    monkeypatch.setattr(position_seek, "POSITION_CHECK_INTERVAL", 0.005)
    monkeypatch.setattr(position_seek.PositionSeekPolicy, "check_interval", 0.005)

    single_data = {
        CONF_ADDRESS: INTRETECH_ADDR,
        CONF_NAME: "SUTA 900i",
        CONF_BED_TYPE: BED_TYPE_SUTA_INTRETECH,
        CONF_PROTOCOL_VARIANT: app.MODEL_900I,
        CONF_BLE_DEVICE_NAME: "SUTA 900i",
        CONF_SUTA_INTRETECH_PIN: "",
        CONF_MOTOR_COUNT: 4,
        CONF_HAS_MASSAGE: True,
        CONF_DISABLE_ANGLE_SENSING: False,
        "capabilities": {BED_TYPE_SUTA_INTRETECH: {"bed_count": 2, "fw_minor": 22}},
    }
    paired_data = build_single_address_pair_entry_data(single_data, name="SUTA 900i")
    entry = MockConfigEntry(
        domain=DOMAIN, title="SUTA 900i", data=paired_data, unique_id=INTRETECH_ADDR
    )
    entry.add_to_hass(hass)

    inner = AdjustableBedCoordinator(hass, entry)
    client = _FakeSutaClient(
        INTRETECH_ADDR,
        bed_count=2,
        side_back_pct={wire.BED_LEFT: 30, wire.BED_RIGHT: 30},
    )
    inner._client = cast(Any, client)
    controller = await create_controller(
        inner, BED_TYPE_SUTA_INTRETECH, app.MODEL_900I, cast(Any, client), device_name="SUTA 900i"
    )
    assert isinstance(controller, SutaIntretechController)
    inner._controller = controller
    await controller.async_on_connect(_FakeSession(inner, controller))

    paired = SingleAddressPairedCoordinator(hass, entry, inner)

    # Case 1: Right seek is actively holding Right; a Both seek must cancel Right immediately.
    right_started = asyncio.Event()
    right_cancelled = asyncio.Event()

    async def slow_right_seek(ctrl: SutaIntretechController) -> None:
        if ctrl.command_side == SIDE_RIGHT and not right_started.is_set():
            right_started.set()
            await inner.cancel_command.wait()
            right_cancelled.set()
            return
        await ctrl.move_back_up()

    with patch.object(inner, "async_ensure_connected", AsyncMock(return_value=True)):
        right_task = asyncio.create_task(
            paired.async_seek_position(
                "back",
                65.0,
                cast(Any, slow_right_seek),
                lambda c: c.move_back_down(),
                lambda c: c.move_back_stop(),
                side=SIDE_RIGHT,
            )
        )
        await asyncio.wait_for(right_started.wait(), timeout=2.0)

        both_task = asyncio.create_task(
            paired.async_seek_position(
                "back",
                26.0,
                lambda c: c.move_back_up(),
                lambda c: c.move_back_down(),
                lambda c: c.move_back_stop(),
                side=SIDE_BOTH,
            )
        )
        await asyncio.wait_for(right_cancelled.wait(), timeout=5.0)
        await asyncio.wait_for(asyncio.gather(right_task, both_task), timeout=5.0)
        assert paired.children[SIDE_LEFT].position_data["back"] == 26.0
        assert paired.children[SIDE_RIGHT].position_data["back"] == 26.0

        # Case 2: Both seek #1 is actively seeking Right; Both seek #2 must cancel it.
        client.side_back_pct = {wire.BED_LEFT: 60, wire.BED_RIGHT: 40}
        both_right_started = asyncio.Event()
        both_right_cancelled = asyncio.Event()

        async def slow_both_right(ctrl: SutaIntretechController) -> None:
            if ctrl.command_side == SIDE_RIGHT and not both_right_started.is_set():
                both_right_started.set()
                await inner.cancel_command.wait()
                both_right_cancelled.set()
                return
            await ctrl.move_back_up()

        both1 = asyncio.create_task(
            paired.async_seek_position(
                "back",
                39.0,
                cast(Any, slow_both_right),
                lambda c: c.move_back_down(),
                lambda c: c.move_back_stop(),
                side=SIDE_BOTH,
            )
        )
        await asyncio.wait_for(both_right_started.wait(), timeout=5.0)

        both2 = asyncio.create_task(
            paired.async_seek_position(
                "back",
                32.5,
                lambda c: c.move_back_up(),
                lambda c: c.move_back_down(),
                lambda c: c.move_back_stop(),
                side=SIDE_BOTH,
            )
        )
        await asyncio.wait_for(both_right_cancelled.wait(), timeout=5.0)
        await asyncio.wait_for(asyncio.gather(both1, both2), timeout=5.0)
        assert paired.children[SIDE_LEFT].position_data["back"] == 32.5
        assert paired.children[SIDE_RIGHT].position_data["back"] == 32.5

    inner._cancel_disconnect_timer()
