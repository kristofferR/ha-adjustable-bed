"""Fixtures for Adjustable Bed tests."""

from __future__ import annotations

import asyncio
import binascii
import contextlib
import json
import os
import struct
import warnings
from collections.abc import AsyncGenerator, Callable, Generator
from types import MethodType
from unittest.mock import AsyncMock, MagicMock, patch

import psutil
import pytest
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry

from custom_components.adjustable_bed.codec import jmc
from custom_components.adjustable_bed.const import (
    BED_TYPE_LINAK,
    BEDTECH_SERVICE_UUID,
    CONF_BED_TYPE,
    CONF_DISABLE_ANGLE_SENSING,
    CONF_HAS_MASSAGE,
    CONF_MOTOR_COUNT,
    CONF_PREFERRED_ADAPTER,
    DOMAIN,
    JENSEN_CHAR_UUID,
    JENSEN_SERVICE_UUID,
    KEESON_BASE_SERVICE_UUID,
    LEGGETT_GEN2_SERVICE_UUID,
    LINAK_CONTROL_SERVICE_UUID,
    MALOUF_NEW_OKIN_ADVERTISED_SERVICE_UUID,
    OCTO_STAR2_SERVICE_UUID,
    OKIMAT_SERVICE_UUID,
    REMACRO_SERVICE_UUID,
    REVERIE_NIGHTSTAND_SERVICE_UUID,
    REVERIE_SERVICE_UUID,
    RICHMAT_NORDIC_SERVICE_UUID,
    RICHMAT_WILINKE_SERVICE_UUIDS,
    RONDURE_SERVICE_UUID,
    SLEEP_NUMBER_AUTH_CHAR_UUID,
    SLEEP_NUMBER_BAMKEY_CHAR_UUID,
    SLEEP_NUMBER_MCR_RX_CHAR_UUID,
    SLEEP_NUMBER_MCR_TX_CHAR_UUID,
    SOLACE_SERVICE_UUID,
    SVANE_HEAD_SERVICE_UUID,
    VIBRADORM_SERVICE_UUID,
)
from tests.pair_mode import CONF_PAIR_CONNECTION_MODE

# Test constants
TEST_ADDRESS = "AA:BB:CC:DD:EE:FF"
TEST_NAME = "Test Bed"


def make_controller_mock(**overrides: object) -> MagicMock:
    """Return a controller mock that honors BedController's declared defaults.

    A bare ``MagicMock()`` answers every capability probe with a truthy Mock, so
    a test that doesn't set a capability silently exercises the capability-enabled
    path, and Mock objects leak into numeric comparisons (seek tolerances, stall
    thresholds). Seeding the abstract base's real defaults keeps the mock faithful
    to the contract that production code type-checks against.

    Defaults are read from ``BedController`` itself rather than duplicated here, so
    adding a capability to the base automatically covers every mock. Properties
    that need real coordinator or client state are left as plain Mocks.

    Pass keyword overrides for the capabilities a given test actually cares about.
    """
    from custom_components.adjustable_bed.bed_traits import BedTraits
    from custom_components.adjustable_bed.beds.base import BedController
    from custom_components.adjustable_bed.position_seek import PositionSeekPolicy

    controller = MagicMock(
        prepare_for_position_read=AsyncMock(),
        prepare_for_movement=AsyncMock(),
        static_traits=BedTraits(),
    )
    for name, member in vars(BedController).items():
        if not isinstance(member, property) or member.fget is None:
            continue
        try:
            default = member.fget(controller)
        except Exception:
            continue
        # The default seek policy is seeded as one instance, so a test can tune
        # it in place or replace it.
        if isinstance(
            default,
            bool | int | float | str | tuple | list | dict | None | PositionSeekPolicy,
        ):
            setattr(controller, name, default)
    # Connection lifecycle hooks keep the base behavior (start notifications).
    for name in (
        "async_discover_capabilities",
        "async_on_connect",
        "async_after_connect",
        "async_read_device_info",
        "async_refresh_auth",
        "async_resume_session",
        "stop_keepalive",
    ):
        setattr(controller, name, MethodType(getattr(BedController, name), controller))
    for name, value in overrides.items():
        setattr(controller, name, value)
    return controller


@pytest.fixture
def controller_mock() -> Callable[..., MagicMock]:
    """Return the :func:`make_controller_mock` factory."""
    return make_controller_mock


@pytest.fixture
def hass_config_dir(hass_tmp_config_dir: str) -> str:
    """Keep HA files private to each test."""
    return hass_tmp_config_dir


_WORKER_MEMORY_BYTES = 512 * 1024 * 1024


@pytest.hookimpl(tryfirst=True)
def pytest_xdist_auto_num_workers(config: pytest.Config) -> int | None:
    """Size automatic parallelism to the machine's cores and free memory."""
    if config.option.numprocesses != "auto":
        return None

    configured_workers = os.environ.get("PYTEST_XDIST_AUTO_NUM_WORKERS")
    if configured_workers is not None:
        try:
            worker_count = int(configured_workers)
            if worker_count >= 0:
                return worker_count
        except ValueError:
            pass
        warnings.warn(
            "PYTEST_XDIST_AUTO_NUM_WORKERS must be a non-negative integer; "
            "using the project default.",
            stacklevel=2,
        )

    usable_workers = os.process_cpu_count() or 1
    physical_workers = psutil.cpu_count(logical=False) or usable_workers
    # Workers peak around 450 MiB, so memory-starved laptops get fewer of them.
    memory_workers = psutil.virtual_memory().available // _WORKER_MEMORY_BYTES
    return max(1, min(physical_workers, usable_workers, memory_workers))


@pytest.fixture(autouse=True)
def _shorten_unanswered_probe_timeouts(monkeypatch: pytest.MonkeyPatch) -> None:
    """Expire discovery probes that mocked beds never answer.

    Tests that deliver replies, or need a specific deadline, patch these again.
    """
    monkeypatch.setattr("custom_components.adjustable_bed.beds.octo.controller.OCTO_FEATURE_TIMEOUT", 0.01)
    monkeypatch.setattr("custom_components.adjustable_bed.beds.octo.controller.OCTO_SESSION_RESPONSE_TIMEOUT", 0.01)
    monkeypatch.setattr("custom_components.adjustable_bed.beds.rmcontrol.controller._CAPABILITY_TIMEOUT", 0.01)
    # A mocked bed never moves, so following its move would only wait. Tests of
    # the follow set their own bound.
    monkeypatch.setattr("custom_components.adjustable_bed.beds.base._FOLLOW_BOUND_SECONDS", 0)


@pytest.fixture
def instant_vmat_settle(monkeypatch: pytest.MonkeyPatch) -> None:
    """Skip the VMAT settle wait; mocked beds need none before notifications."""
    monkeypatch.setattr("custom_components.adjustable_bed.beds.vibradorm.vmat_setup.VMAT_SETTLE_S", 0)
    from custom_components.adjustable_bed.beds.vibradorm import froli_setup

    monkeypatch.setattr(froli_setup, "VMAT_SETTLE_S", 0)
    monkeypatch.setattr(froli_setup, "FROLI_QUERY_STAGES", tuple(
        # DIS reads cross native-task boundaries before the first posted request.
        (*stage[:3], 0.01 if index == 0 else 0.001)
        for index, stage in enumerate(froli_setup.FROLI_QUERY_STAGES)
    ))


@pytest.fixture(autouse=True)
def _pair_starting_mode_from_test_data(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Let a test start a pair in an explicit connection mode.

    A pair always starts automatic and switches to sequential only when the
    adapter runs out of connection slots. Tests that exercise the sequential
    topology through a full setup put ``pair_connection_mode`` in the entry's
    data; the integration itself never reads that key, and schema 5.6 drops it
    everywhere except here.
    """
    import custom_components.adjustable_bed as integration
    from custom_components.adjustable_bed.paired_coordinator import PairedBedCoordinator

    if request.module.__name__.rsplit(".", 1)[-1] != "test_entry_migration":
        monkeypatch.setattr(
            integration,
            "V5_6_REMOVED_KEYS",
            integration.V5_6_REMOVED_KEYS - {CONF_PAIR_CONNECTION_MODE},
        )

    original_init = PairedBedCoordinator.__init__

    def _init(self, hass, entry, children, *, connection_mode=None):
        stored = {**entry.data, **getattr(entry, "options", {})}.get(
            CONF_PAIR_CONNECTION_MODE
        )
        original_init(self, hass, entry, children, connection_mode=connection_mode or stored)

    monkeypatch.setattr(PairedBedCoordinator, "__init__", _init)


@pytest.fixture(autouse=True)
async def _shutdown_coordinators(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
    verify_cleanup: None,
    hass_storage: dict[str, object],
) -> AsyncGenerator[None]:
    """Shut down every coordinator created during a test.

    Cancels idle-disconnect/reconnect timers armed by connects so the
    lingering-timer check in pytest-homeassistant passes
    without each test having to disconnect manually. Depending on
    verify_cleanup orders this teardown before the lingering-timer check;
    hass_storage keeps persistence mocked until coordinator shutdown finishes.

    Also zeroes the connection retry backoff and post-connect settle delay so
    mock connects do not sleep for real; mark a test ``real_connect_delays``
    to keep the profile values.
    """
    from custom_components.adjustable_bed.coordinator import AdjustableBedCoordinator

    instances: list[AdjustableBedCoordinator] = []
    original_init = AdjustableBedCoordinator.__init__
    keep_delays = request.node.get_closest_marker("real_connect_delays") is not None

    def _tracking_init(self: AdjustableBedCoordinator, *args: object, **kwargs: object) -> None:
        original_init(self, *args, **kwargs)
        if not keep_delays:
            self._retry_base_delay = 0
            self._post_connect_delay = 0
        instances.append(self)

    monkeypatch.setattr(AdjustableBedCoordinator, "__init__", _tracking_init)
    yield
    for coordinator in instances:
        with contextlib.suppress(Exception):
            async with asyncio.timeout(5):
                await coordinator.async_shutdown()
        # Cancel timers directly too - tests may have stubbed async_disconnect,
        # which normally performs this cleanup.
        coordinator._cancel_disconnect_timer()
        if coordinator._reconnect_timer is not None:
            coordinator._reconnect_timer.cancel()
            coordinator._reconnect_timer = None


@pytest.fixture
def mock_config_entry_data() -> dict:
    """Return mock config entry data."""
    return {
        CONF_ADDRESS: TEST_ADDRESS,
        CONF_NAME: TEST_NAME,
        CONF_BED_TYPE: BED_TYPE_LINAK,
        CONF_MOTOR_COUNT: 2,
        CONF_HAS_MASSAGE: False,
        CONF_DISABLE_ANGLE_SENSING: True,
        CONF_PREFERRED_ADAPTER: "auto",
    }


@pytest.fixture
def mock_config_entry(hass: HomeAssistant, mock_config_entry_data: dict) -> MockConfigEntry:
    """Return a mock config entry."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=TEST_NAME,
        data=mock_config_entry_data,
        unique_id=TEST_ADDRESS,
        entry_id="test_entry_id",
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
def mock_bleak_client() -> MagicMock:
    """Mock BleakClient."""
    from bleak import BleakClient

    mcr_sync = b"\x16\x16"
    mcr_write_buffer = bytearray()
    sleep_number_preamble = b"fUzIoN"
    client = MagicMock(spec=BleakClient)
    notify_callbacks: dict[str, Callable[..., None]] = {}
    sleep_number_session = bytes.fromhex("00112233445566778899aabbccddeeff")
    readable_values: dict[str, bytes] = {SLEEP_NUMBER_AUTH_CHAR_UUID: sleep_number_session}
    sleep_number_write_buffer = bytearray()
    sleep_number_state: dict[str, object] = {
        "underbed_light_level": "high",
        "underbed_light_timer": 15,
        "left": {
            "sleep_number": 45,
            "bed_presence": "in",
            "footwarming_present": True,
            "footwarming_level": "medium",
            "footwarming_remaining": 90,
            "footwarming_total": 120,
            "frosty_present": True,
            "frosty_mode": "cooling_pull_low",
            "frosty_remaining": 120,
            "heidi_present": True,
            "heidi_mode": "heating_push_low",
            "heidi_remaining": 120,
        },
        "right": {
            "sleep_number": 65,
            "bed_presence": "out",
            "footwarming_present": True,
            "footwarming_level": "off",
            "footwarming_remaining": 0,
            "footwarming_total": 0,
            "frosty_present": True,
            "frosty_mode": "off",
            "frosty_remaining": 0,
            "heidi_present": True,
            "heidi_mode": "off",
            "heidi_remaining": 0,
        },
    }
    sleep_number_mcr_state = {
        "left_sleep_number": 35,
        "right_sleep_number": 65,
        "underbed_light_on": True,
        # 0.4.x BAM firmware on the tested i8 returns only 4 bytes here.
        "chamber_payload": b"\x01\x00\x01\x00",
    }

    def _build_sleep_number_blob(payload: str) -> bytes:
        encoded = payload.encode("utf-8")
        total_length = len(sleep_number_preamble) + 4 + len(encoded) + 4
        header = sleep_number_preamble + struct.pack("<I", total_length)
        checksum = binascii.crc32(header + encoded) & 0xFFFFFFFF
        return header + encoded + struct.pack("<I", checksum)

    def _mcr_crc(data: bytes) -> int:
        s, r = 0, 0
        for value in data:
            s += value
            r += s
        return r & 0xFFFF

    def _build_mcr_frame(
        *,
        command_type: int,
        target: int,
        sub_address: int,
        status: int,
        echo: int,
        function_code: int,
        side: int,
        payload: bytes = b"",
    ) -> bytes:
        header = bytes(
            [
                command_type,
                (target >> 8) & 0xFF,
                target & 0xFF,
                (sub_address >> 8) & 0xFF,
                sub_address & 0xFF,
                status,
                (echo >> 8) & 0xFF,
                echo & 0xFF,
                function_code,
                ((side & 0x0F) << 4) | (len(payload) & 0x0F),
            ]
        )
        body = header + payload
        return mcr_sync + body + struct.pack(">H", _mcr_crc(body))

    def _parse_mcr_frame(data: bytes) -> dict[str, int | bytes] | None:
        if len(data) < 14 or not data.startswith(mcr_sync):
            return None

        body = data[2:-2]
        payload_length = body[9] & 0x0F
        if len(data) != 14 + payload_length:
            return None
        if struct.unpack(">H", data[-2:])[0] != _mcr_crc(body):
            return None

        return {
            "command_type": body[0],
            "target": (body[1] << 8) | body[2],
            "sub_address": (body[3] << 8) | body[4],
            "status": body[5],
            "echo": (body[6] << 8) | body[7],
            "function_code": body[8] & 0x7F,
            "side": (body[9] >> 4) & 0x0F,
            "payload": body[10 : 10 + payload_length],
        }

    def _build_mcr_response(request: dict[str, int | bytes]) -> bytes | None:
        function_code = int(request["function_code"])
        side = int(request["side"])
        payload = bytes(request["payload"])

        node = int(request["command_type"])
        response_payload = b""
        if function_code == 0:
            response_payload = bytes(8) + b"\x12\x34"
        elif node == 0x72 and function_code == 0x12:
            response_payload = bytes((1, 0x31, 0x41, 0x51))
        elif node == 0x42 and function_code == 0x25:
            response_payload = bytes((2, 45, 75, 30, 1, 0, 0))
        elif node == 0x42 and function_code == 0x12:
            response_payload = bytes((64, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0x44))
        elif node == 0x42 and function_code == 0x1A:
            response_payload = bytes(11)
        elif node == 0x42 and function_code == 0x2A:
            response_payload = bytes(3)
        elif node == 2 and function_code == 17 and len(payload) >= 2:
            key = "right_sleep_number" if side == 0 else "left_sleep_number"
            sleep_number_mcr_state[key] = payload[1]
        elif node == 2 and function_code == 18:
            response_payload = bytes(
                (
                    1,
                    int(sleep_number_mcr_state["right_sleep_number"]),
                    int(sleep_number_mcr_state["left_sleep_number"]),
                    0,
                    0,
                )
            )
        elif node == 2 and function_code == 20:
            response_payload = bytes((65, 35))
        elif node == 0x42 and function_code == 19 and payload:
            sleep_number_mcr_state["underbed_light_on"] = bool(payload[0])
        elif node == 0x42 and function_code == 20:
            response_payload = bytes(
                (1 if sleep_number_mcr_state["underbed_light_on"] else 0, 0, 0)
            )
        elif function_code == 97:
            response_payload = bytes(sleep_number_mcr_state["chamber_payload"])
        elif node == 0x52 and function_code == 0x1C:
            response_payload = bytes((0,))
        if node == 2 and function_code == 18:
            side = 1  # Pump reports DUAL chambers independently of requested selector.
        return _build_mcr_frame(
            command_type=node,
            target=0x5678 if function_code == 0 else int(request["sub_address"]),
            sub_address=int(request["echo"]),
            status=int(request["status"]),
            echo=int(request["sub_address"]),
            function_code=function_code | 0x80,
            side=side,
            payload=response_payload,
        )

    def _decode_sleep_number_payload(data: bytes) -> str | None:
        if data.startswith(sleep_number_preamble):
            total_length = struct.unpack("<I", data[6:10])[0]
            if total_length != len(data):
                return None
            expected_crc = struct.unpack("<I", data[-4:])[0]
            if binascii.crc32(data[:-4]) & 0xFFFFFFFF != expected_crc:
                return None
            return data[10:-4].decode("utf-8", errors="ignore").strip()

        decoded = data.decode("utf-8", errors="ignore").strip()
        return decoded or None

    client.is_connected = True
    client.address = TEST_ADDRESS
    client.mtu_size = 23
    client.services = MagicMock()
    default_characteristic = client.services.get_characteristic.return_value
    default_characteristic.properties = ["read", "write", "write-without-response", "notify"]
    mcr_characteristic = MagicMock()
    mcr_characteristic.properties = ["write", "write-without-response"]
    client.services.get_characteristic.side_effect = lambda uuid: (
        mcr_characteristic if str(uuid) == SLEEP_NUMBER_MCR_RX_CHAR_UUID else default_characteristic
    )
    default_characteristic.max_write_without_response_size = 20
    client.services.__iter__ = lambda self: iter([])
    client.services.__len__ = lambda self: 0
    # Return None for service lookups to avoid false positives in variant detection
    client.services.get_service = MagicMock(return_value=None)

    async def _start_notify(char_uuid: str, callback) -> None:
        notify_callbacks[char_uuid] = callback

    async def _stop_notify(char_uuid: str) -> None:
        notify_callbacks.pop(char_uuid, None)

    async def _write_gatt_char(char_uuid: str, data: bytes, response: bool = False) -> None:
        del response
        if str(char_uuid) == SLEEP_NUMBER_BAMKEY_CHAR_UUID:
            sleep_number_write_buffer.extend(data)
            if len(sleep_number_write_buffer) < 10:
                return
            total_length = struct.unpack("<I", sleep_number_write_buffer[6:10])[0]
            if len(sleep_number_write_buffer) < total_length:
                return
            data = bytes(sleep_number_write_buffer)
            sleep_number_write_buffer.clear()
        if str(char_uuid) == SLEEP_NUMBER_MCR_RX_CHAR_UUID:
            mcr_write_buffer.extend(data)
            if len(mcr_write_buffer) < 12:
                return
            length = 14 + (mcr_write_buffer[11] & 15)
            if len(mcr_write_buffer) < length:
                return
            data = bytes(mcr_write_buffer[:length])
            del mcr_write_buffer[:length]
            request = _parse_mcr_frame(data)
            callback = notify_callbacks.get(SLEEP_NUMBER_MCR_TX_CHAR_UUID)
            if request is None or callback is None:
                return
            response_frame = _build_mcr_response(request)
            if response_frame is None:
                return
            if len(response_frame) > 20:
                callback(SLEEP_NUMBER_MCR_TX_CHAR_UUID, bytearray(response_frame[:20]))
                callback(SLEEP_NUMBER_MCR_TX_CHAR_UUID, bytearray(response_frame[20:]))
                return
            callback(SLEEP_NUMBER_MCR_TX_CHAR_UUID, bytearray(response_frame))
            return

        if str(char_uuid).lower() == JENSEN_CHAR_UUID.lower() and data == jmc.command(
            jmc.POSITION_QUERY
        ):
            callback = notify_callbacks.get(char_uuid)
            if callback is not None:
                # A flat JMC400 report: head and foot at raw 30000 (u16 LE).
                callback(
                    MagicMock(),
                    bytearray([0x10, 0xFF, 0x30, 0x75, 0x30, 0x75]),
                )
            return

        decoded_payload = _decode_sleep_number_payload(data)
        callback = notify_callbacks.get(char_uuid)
        if decoded_payload is None:
            return

        response_text: str | None = None
        if decoded_payload == "SYCG":
            response_text = (
                "PASS:dual yes yes yes yes heat_cool yes yes yes yes yes yes yes yes yes yes"
            )
        elif decoded_payload == "SPRG":
            response_text = f"PASS:{sleep_number_state.get('privacy', 'active')}"
        elif decoded_payload.startswith("SPRS "):
            sleep_number_state["privacy"] = decoded_payload.split(" ")[1]
            response_text = "PASS:ACK"
        elif decoded_payload.startswith("LRAG "):
            side_state = sleep_number_state[decoded_payload.split(" ")[1]]
            assert isinstance(side_state, dict)
            response_text = f"PASS:{side_state.get('responsive_air', '0')}"
        elif decoded_payload.startswith("LRAS "):
            _, side, enabled = decoded_payload.split(" ")
            side_state = sleep_number_state[side]
            assert isinstance(side_state, dict)
            side_state["responsive_air"] = enabled
            response_text = "PASS:ACK"
        elif decoded_payload == "UBAG":
            response_text = (
                f"PASS:{sleep_number_state.get('automatic_light', 'false')} "
                f"{sleep_number_state.get('automatic_light_level', 'low')}"
            )
        elif decoded_payload.startswith("UBAS "):
            _, enabled, level = decoded_payload.split(" ")
            sleep_number_state["automatic_light"] = enabled
            sleep_number_state["automatic_light_level"] = level
            response_text = "PASS:ACK"
        elif decoded_payload.startswith("SNCG "):
            side = decoded_payload.split(" ")[1]
            side_state = sleep_number_state[side]
            assert isinstance(side_state, dict)
            response_text = f"PASS:0 {side_state['sleep_number']} {side_state['sleep_number']}"
        elif decoded_payload == "UBLG":
            response_text = (
                "PASS:"
                f"{sleep_number_state['underbed_light_level']} "
                f"{sleep_number_state['underbed_light_timer']}"
            )
        elif decoded_payload.startswith("UBLS "):
            _, level, timer = decoded_payload.split(" ", maxsplit=2)
            sleep_number_state["underbed_light_level"] = level
            sleep_number_state["underbed_light_timer"] = int(timer)
            response_text = "PASS:ACK"
        elif decoded_payload.startswith("PSNG "):
            _, side = decoded_payload.split(" ", maxsplit=1)
            side_state = sleep_number_state[side]
            assert isinstance(side_state, dict)
            response_text = f"PASS:{side_state['sleep_number']}"
        elif decoded_payload.startswith("PSNS "):
            _, side, value = decoded_payload.split(" ", maxsplit=2)
            side_state = sleep_number_state[side]
            assert isinstance(side_state, dict)
            side_state["sleep_number"] = int(value)
            response_text = "PASS:ACK"
        elif decoded_payload.startswith("FWPG "):
            _, side = decoded_payload.split(" ", maxsplit=1)
            side_state = sleep_number_state[side]
            assert isinstance(side_state, dict)
            response_text = "PASS:1" if side_state["footwarming_present"] else "PASS:0"
        elif decoded_payload.startswith("FWTG "):
            _, side = decoded_payload.split(" ", maxsplit=1)
            side_state = sleep_number_state[side]
            assert isinstance(side_state, dict)
            response_text = (
                "PASS:"
                f"{side_state['footwarming_level']} "
                f"{side_state['footwarming_remaining']} "
                f"{side_state['footwarming_total']}"
            )
        elif decoded_payload.startswith("FWTS "):
            _, side, level, timer = decoded_payload.split(" ", maxsplit=3)
            timer_minutes = int(timer)
            side_state = sleep_number_state[side]
            assert isinstance(side_state, dict)
            side_state["footwarming_level"] = level
            side_state["footwarming_remaining"] = 0 if level == "off" else timer_minutes
            side_state["footwarming_total"] = 0 if level == "off" else timer_minutes
            response_text = "PASS:ACK"
        elif decoded_payload.startswith("CLPG "):
            _, side = decoded_payload.split(" ", maxsplit=1)
            side_state = sleep_number_state[side]
            assert isinstance(side_state, dict)
            response_text = "PASS:true" if side_state["frosty_present"] else "PASS:false"
        elif decoded_payload.startswith("CLMG "):
            _, side = decoded_payload.split(" ", maxsplit=1)
            side_state = sleep_number_state[side]
            assert isinstance(side_state, dict)
            response_text = f"PASS:{side_state['frosty_mode']} {side_state['frosty_remaining']}"
        elif decoded_payload.startswith("CLMS "):
            _, side, mode, timer = decoded_payload.split(" ", maxsplit=3)
            timer_minutes = int(timer)
            side_state = sleep_number_state[side]
            assert isinstance(side_state, dict)
            side_state["frosty_mode"] = mode
            side_state["frosty_remaining"] = 0 if mode == "off" else timer_minutes
            response_text = "PASS:ACK"
        elif decoded_payload.startswith("THPG "):
            _, side = decoded_payload.split(" ", maxsplit=1)
            side_state = sleep_number_state[side]
            assert isinstance(side_state, dict)
            response_text = "PASS:true" if side_state["heidi_present"] else "PASS:false"
        elif decoded_payload.startswith("THMG "):
            _, side = decoded_payload.split(" ", maxsplit=1)
            side_state = sleep_number_state[side]
            assert isinstance(side_state, dict)
            response_text = f"PASS:{side_state['heidi_mode']} {side_state['heidi_remaining']}"
        elif decoded_payload.startswith("THMS "):
            _, side, mode, timer = decoded_payload.split(" ", maxsplit=3)
            timer_minutes = int(timer)
            side_state = sleep_number_state[side]
            assert isinstance(side_state, dict)
            side_state["heidi_mode"] = mode
            side_state["heidi_remaining"] = 0 if mode == "off" else timer_minutes
            response_text = "PASS:ACK"
        elif decoded_payload.startswith("BAMG "):
            payload = decoded_payload.removeprefix("BAMG ").strip()
            queries = json.loads(payload)
            grouped_values: list[str] = []
            for query in queries:
                if query["bamkey"] != "LBPG":
                    grouped_values.append("FAIL:0")
                    continue
                side = query["args"]
                side_state = sleep_number_state[side]
                assert isinstance(side_state, dict)
                grouped_values.append(f"PASS:{side_state['bed_presence']}")
            response_text = f"PASS:{json.dumps(grouped_values, separators=(',', ':'))}"

        if response_text is None:
            return

        response_payload = _build_sleep_number_blob(response_text)
        readable_values[char_uuid] = response_payload
        if callback is not None:
            callback(char_uuid, bytearray(sleep_number_session))

    async def _read_gatt_char(target) -> bytes:
        return readable_values.get(str(target), b"")

    async def _disconnect() -> None:
        client.is_connected = False

    async def _connect() -> bool:
        client.is_connected = True
        return True

    client.connect = AsyncMock(side_effect=_connect)
    client.disconnect = AsyncMock(side_effect=_disconnect)
    client.write_gatt_char = AsyncMock(side_effect=_write_gatt_char)
    client.read_gatt_char = AsyncMock(side_effect=_read_gatt_char)
    client.start_notify = AsyncMock(side_effect=_start_notify)
    client.stop_notify = AsyncMock(side_effect=_stop_notify)

    return client


@pytest.fixture
def mock_bluetooth_service_info() -> MagicMock:
    """Return mock Bluetooth service info for a Linak bed."""
    service_info = MagicMock()
    service_info.name = TEST_NAME
    service_info.address = TEST_ADDRESS
    service_info.rssi = -60
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = [LINAK_CONTROL_SERVICE_UUID]
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info


@pytest.fixture
def mock_bluetooth_service_info_unknown() -> MagicMock:
    """Return mock Bluetooth service info for an unknown device."""
    service_info = MagicMock()
    service_info.name = "Unknown Device"
    service_info.address = "11:22:33:44:55:66"
    service_info.rssi = -70
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = ["00001800-0000-1000-8000-00805f9b34fb"]  # Generic Access
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info


@pytest.fixture
def mock_bluetooth_service_info_richmat() -> MagicMock:
    """Return mock Bluetooth service info for a Richmat bed (Nordic variant)."""
    service_info = MagicMock()
    service_info.name = "Richmat Bed"
    service_info.address = "22:33:44:55:66:77"
    service_info.rssi = -60
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = [RICHMAT_NORDIC_SERVICE_UUID]
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info


@pytest.fixture
def mock_bluetooth_service_info_richmat_wilinke() -> MagicMock:
    """Return mock Bluetooth service info for a Richmat bed (WiLinke variant)."""
    service_info = MagicMock()
    service_info.name = "Richmat WiLinke"
    service_info.address = "33:44:55:66:77:88"
    service_info.rssi = -60
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = [RICHMAT_WILINKE_SERVICE_UUIDS[0]]
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info


@pytest.fixture
def mock_bluetooth_service_info_keeson() -> MagicMock:
    """Return mock Bluetooth service info for a Keeson bed."""
    service_info = MagicMock()
    service_info.name = "Keeson Bed"
    service_info.address = "44:55:66:77:88:99"
    service_info.rssi = -60
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = [KEESON_BASE_SERVICE_UUID]
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info


@pytest.fixture
def mock_bluetooth_service_info_motosleep() -> MagicMock:
    """Return mock Bluetooth service info for a MotoSleep bed (HHC controller)."""
    service_info = MagicMock()
    service_info.name = "HHC3611243CDEF"  # Name starts with HHC
    service_info.address = "66:77:88:99:AA:BB"
    service_info.rssi = -60
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = [SOLACE_SERVICE_UUID]  # Same UUID as Solace
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info


@pytest.fixture
def mock_bluetooth_service_info_leggett() -> MagicMock:
    """Return mock Bluetooth service info for a Leggett & Platt bed (Gen2)."""
    service_info = MagicMock()
    service_info.name = "Leggett Bed"
    service_info.address = "77:88:99:AA:BB:CC"
    service_info.rssi = -60
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = [LEGGETT_GEN2_SERVICE_UUID]
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info


@pytest.fixture
def mock_bluetooth_service_info_reverie() -> MagicMock:
    """Return mock Bluetooth service info for a Reverie bed."""
    service_info = MagicMock()
    service_info.name = "Reverie Bed"
    service_info.address = "88:99:AA:BB:CC:DD"
    service_info.rssi = -60
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = [REVERIE_SERVICE_UUID]
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info


@pytest.fixture
def mock_bluetooth_service_info_okimat() -> MagicMock:
    """Return mock Bluetooth service info for an Okimat bed."""
    service_info = MagicMock()
    service_info.name = "Okimat Bed"
    service_info.address = "99:AA:BB:CC:DD:EE"
    service_info.rssi = -60
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = [OKIMAT_SERVICE_UUID]
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info


@pytest.fixture
def mock_establish_connection(
    mock_bleak_client: MagicMock, monkeypatch: pytest.MonkeyPatch,
) -> AsyncMock:
    """Patch the coordinator on the same stack as test-specific overrides."""
    async def establish(*_args, **_kwargs):
        mock_bleak_client.is_connected = True
        return mock_bleak_client

    mock = AsyncMock(side_effect=establish)
    monkeypatch.setattr(
        "custom_components.adjustable_bed.coordinator_connection.establish_connection", mock,
    )
    return mock


@pytest.fixture
def mock_async_ble_device_from_address() -> Generator[MagicMock]:
    """Mock bluetooth.async_ble_device_from_address."""
    with patch(
        "custom_components.adjustable_bed.coordinator.bluetooth.async_ble_device_from_address"
    ) as mock:
        device = MagicMock()
        device.address = TEST_ADDRESS
        device.name = TEST_NAME
        device.details = {"source": "local"}
        mock.return_value = device
        yield mock


@pytest.fixture(autouse=True)
def mock_bluetooth_api() -> Generator[None]:
    """Keep HA's Bluetooth stack from starting and stub the API the integration reads.

    The plugin's own autouse ``mock_bluetooth_adapters`` only fakes the host
    adapters for a real stack. Tests that need other answers patch these again.
    """
    patches = [
        patch("homeassistant.components.bluetooth.async_register_callback"),
        patch(
            "custom_components.adjustable_bed.coordinator.bluetooth.async_scanner_count",
            return_value=1,
        ),
        patch(
            "custom_components.adjustable_bed.coordinator.bluetooth.async_discovered_service_info",
            return_value=[],
        ),
        patch(
            "custom_components.adjustable_bed.coordinator.bluetooth.async_last_service_info",
            return_value=None,
        ),
        patch(
            "homeassistant.components.bluetooth.async_register_advertisement_callback",
            return_value=lambda: None,
        ),
        patch(
            "homeassistant.components.bluetooth.async_setup",
            new=AsyncMock(return_value=True),
        ),
        patch(
            "homeassistant.components.bluetooth_adapters.async_setup",
            new=AsyncMock(return_value=True),
        ),
        # Bluetooth depends on usb, whose real setup starts a USB watcher and
        # registers a process-wide serial URI scheme: a setup cut short by a
        # test's shutdown would leak both into every later test on the worker.
        patch("homeassistant.components.usb.async_setup", new=AsyncMock(return_value=True)),
    ]

    for p in patches:
        p.start()
    try:
        yield
    finally:
        for p in patches:
            p.stop()


@pytest.fixture
def mock_coordinator_connected(
    mock_establish_connection: AsyncMock,
    mock_async_ble_device_from_address: MagicMock,
    mock_bluetooth_api: None,
) -> None:
    """Provide all mocks needed for a connected coordinator.

    The fixture parameters are used for dependency injection only - pytest activates
    these fixtures when mock_coordinator_connected is used, even though the parameters
    aren't accessed directly in this function body.
    """
    # Fixtures are activated via dependency injection - no explicit usage needed
    del mock_establish_connection, mock_async_ble_device_from_address, mock_bluetooth_api
    return None


@pytest.fixture
def mock_octo_ready_transport(
    mock_coordinator_connected: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Provide an authoritative, already-ready Standard Octo transport session."""
    del mock_coordinator_connected
    from custom_components.adjustable_bed.beds.octo.controller import OctoController

    async def discover(controller: OctoController) -> bool:
        controller._session_ready = True
        controller._features_loaded.set()
        controller._features_complete.set()
        controller._capability_records_authoritative = True
        controller._pin_feature_active = True
        controller._has_pin = False
        controller._pin_locked = False
        controller._has_lights = False
        controller._memory_count = 0
        controller._discovered_motor_count = 2
        controller._has_synchro = False
        return True

    monkeypatch.setattr(OctoController, "discover_features", discover)


@pytest.fixture
def mock_bluetooth_service_info_ergomotion() -> MagicMock:
    """Return mock Bluetooth service info for an Ergomotion bed."""
    service_info = MagicMock()
    service_info.name = "Ergomotion Bed"
    service_info.address = "AA:00:11:22:33:44"
    service_info.rssi = -60
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = []
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info


@pytest.fixture
def mock_bluetooth_service_info_jiecang() -> MagicMock:
    """Return mock Bluetooth service info for a Jiecang bed."""
    service_info = MagicMock()
    service_info.name = "JC-35TK1WT"  # Typical Jiecang name
    service_info.address = "BB:00:11:22:33:44"
    service_info.rssi = -60
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = []
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info


@pytest.fixture
def mock_bluetooth_service_info_dewertokin() -> MagicMock:
    """Return mock Bluetooth service info for a DewertOkin bed."""
    service_info = MagicMock()
    service_info.name = "A H Beard Bed"  # A H Beard uses DewertOkin
    service_info.address = "CC:00:11:22:33:44"
    service_info.rssi = -60
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = []
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info


@pytest.fixture
def mock_bluetooth_service_info_serta() -> MagicMock:
    """Return mock Bluetooth service info for a Serta bed."""
    service_info = MagicMock()
    service_info.name = "Serta Motion Perfect"
    service_info.address = "DD:00:11:22:33:44"
    service_info.rssi = -60
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = []
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info


@pytest.fixture
def mock_bluetooth_service_info_octo() -> MagicMock:
    """Return mock Bluetooth service info for an Octo bed."""
    service_info = MagicMock()
    service_info.name = "Octo Smart Bed"
    service_info.address = "EE:00:11:22:33:44"
    service_info.rssi = -60
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = [SOLACE_SERVICE_UUID]  # Shares UUID with Solace
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info


@pytest.fixture
def mock_bluetooth_service_info_octo_rc2() -> MagicMock:
    """Return mock Bluetooth service info for an Octo RC2 receiver.

    This tests the scenario from issue #73 where devices named "RC2"
    should be detected as Octo (not Solace) since they share the same UUID.
    """
    service_info = MagicMock()
    service_info.name = "RC2"
    service_info.address = "EE:00:11:22:33:55"
    service_info.rssi = -60
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = [SOLACE_SERVICE_UUID]  # Shares UUID with Solace
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info


@pytest.fixture
def mock_bluetooth_service_info_unproven_solace_name() -> MagicMock:
    """Return shared-UUID service info with an unproven marketing name."""
    service_info = MagicMock()
    service_info.name = "Solace Smart Bed"
    service_info.address = "EE:00:11:22:33:66"
    service_info.rssi = -60
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = [SOLACE_SERVICE_UUID]
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info


@pytest.fixture
def mock_bluetooth_service_info_solace_pattern() -> MagicMock:
    """Return mock Bluetooth service info for a Solace bed with pattern name.

    Solace devices use naming convention like "S4-Y-192-461000AD".
    """
    service_info = MagicMock()
    service_info.name = "S4-Y-192-461000AD"
    service_info.address = "EE:00:11:22:33:77"
    service_info.rssi = -60
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = [SOLACE_SERVICE_UUID]
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info


@pytest.fixture
def mock_bluetooth_service_info_octo_star2() -> MagicMock:
    """Return mock Bluetooth service info for an Octo Star2 bed."""
    service_info = MagicMock()
    service_info.name = "Star2 Bed"  # Name doesn't contain "octo"
    service_info.address = "FF:00:11:22:33:44"
    service_info.rssi = -60
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = [OCTO_STAR2_SERVICE_UUID]  # Detected by service UUID
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info


@pytest.fixture
def mock_bluetooth_service_info_leggett_platt_richmat() -> MagicMock:
    """Return mock Bluetooth service info for a Leggett & Platt MlRM variant bed.

    These beds use Richmat WiLinke hardware with the "MlRM" name prefix.
    They are detected as BED_TYPE_LEGGETT_PLATT; variant (mlrm) is detected
    at controller instantiation time based on the WiLinke service UUID.
    """
    service_info = MagicMock()
    service_info.name = "MlRM157052"  # Name starts with MlRM prefix
    service_info.address = "FF:11:22:33:44:55"
    service_info.rssi = -60
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = [RICHMAT_WILINKE_SERVICE_UUIDS[1]]  # fee9 UUID
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info


@pytest.fixture
def mock_bluetooth_service_info_jensen() -> MagicMock:
    """Return mock Bluetooth service info for a Jensen bed."""
    service_info = MagicMock()
    service_info.name = "JMC400"
    service_info.address = "11:22:33:44:55:66"
    service_info.rssi = -60
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = [JENSEN_SERVICE_UUID]
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info


@pytest.fixture
def mock_bluetooth_service_info_vibradorm() -> MagicMock:
    """Return mock Bluetooth service info for a Vibradorm bed."""
    service_info = MagicMock()
    service_info.name = "VMAT12345"
    service_info.address = "22:33:44:55:66:77"
    service_info.rssi = -60
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = [VIBRADORM_SERVICE_UUID]
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info


@pytest.fixture
def mock_bluetooth_service_info_svane() -> MagicMock:
    """Return mock Bluetooth service info for a Svane bed."""
    service_info = MagicMock()
    service_info.name = "Svane Bed"
    service_info.address = "33:44:55:66:77:88"
    service_info.rssi = -60
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = [SVANE_HEAD_SERVICE_UUID]
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info


@pytest.fixture
def mock_bluetooth_service_info_malouf() -> MagicMock:
    """Return mock Bluetooth service info for a Malouf NEW_OKIN bed."""
    service_info = MagicMock()
    service_info.name = "Malouf Base"
    service_info.address = "44:55:66:77:88:99"
    service_info.rssi = -60
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = [MALOUF_NEW_OKIN_ADVERTISED_SERVICE_UUID]
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info


@pytest.fixture
def mock_bluetooth_service_info_sleepys() -> MagicMock:
    """Return mock Bluetooth service info for a Sleepy's Elite bed (BOX15, FFE5)."""
    service_info = MagicMock()
    service_info.name = "Sleepy's Elite"
    service_info.address = "55:66:77:88:99:AA"
    service_info.rssi = -60
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = [KEESON_BASE_SERVICE_UUID]  # FFE5 for BOX15
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info


@pytest.fixture
def mock_bluetooth_service_info_bedtech() -> MagicMock:
    """Return mock Bluetooth service info for a BedTech bed."""
    service_info = MagicMock()
    service_info.name = "BedTech Comfort"
    service_info.address = "66:77:88:99:AA:BB"
    service_info.rssi = -60
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = [BEDTECH_SERVICE_UUID]
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info


@pytest.fixture
def mock_bluetooth_service_info_rondure() -> MagicMock:
    """Return mock Bluetooth service info for a Rondure/1500 Tilt Base bed."""
    service_info = MagicMock()
    service_info.name = "1500 Tilt Base"
    service_info.address = "77:88:99:AA:BB:CC"
    service_info.rssi = -60
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = [RONDURE_SERVICE_UUID]
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info


@pytest.fixture
def mock_bluetooth_service_info_remacro() -> MagicMock:
    """Return mock Bluetooth service info for a Remacro/CheersSleep bed."""
    service_info = MagicMock()
    service_info.name = "CheersSleep Base"
    service_info.address = "88:99:AA:BB:CC:DD"
    service_info.rssi = -60
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = [REMACRO_SERVICE_UUID]
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info


@pytest.fixture
def mock_bluetooth_service_info_reverie_nightstand() -> MagicMock:
    """Return mock Bluetooth service info for a Reverie Nightstand bed."""
    service_info = MagicMock()
    service_info.name = "Reverie Nightstand"
    service_info.address = "99:AA:BB:CC:DD:EE"
    service_info.rssi = -60
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = [REVERIE_NIGHTSTAND_SERVICE_UUID]
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info


@pytest.fixture
def mock_bluetooth_service_info_ambiguous_okin() -> MagicMock:
    """Return mock Bluetooth service info for ambiguous OKIN detection.

    Uses the OKIN service UUID (62741523) with a generic name, which triggers
    the disambiguation flow since this UUID is shared by Okimat, Leggett Okin,
    and OKIN 64-bit beds.
    """
    service_info = MagicMock()
    service_info.name = "Okin Device"  # Generic name, not matching any specific bed pattern
    service_info.address = "AA:BB:CC:DD:EE:00"
    service_info.rssi = -60
    service_info.manufacturer_data = {}
    service_info.service_data = {}
    service_info.service_uuids = [OKIMAT_SERVICE_UUID]  # 62741523 - shared by multiple types
    service_info.source = "local"
    service_info.device = MagicMock()
    service_info.advertisement = MagicMock()
    service_info.connectable = True
    service_info.time = 0
    service_info.tx_power = None
    return service_info
