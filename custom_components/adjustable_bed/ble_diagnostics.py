"""BLE diagnostic runner for capturing device protocol data."""

from __future__ import annotations

import asyncio
import contextlib
import functools
import json
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable, Coroutine, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from bleak import BleakClient
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import establish_connection
from homeassistant.components import bluetooth
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant

from .adapter import (
    find_service_info_by_address,
    get_service_info_snapshots_by_address,
    select_adapter,
)
from .address_lock import async_get_connect_lock
from .beds.kaidi.protocol import extract_kaidi_advertisement, kaidi_advertisement_to_dict
from .bluetooth_transport import advertised_local_name, async_last_advertised_name
from .codec import adaptiq, aireloom_adapt, auping, auto_pilot_2, cnzxa
from .codec import ativita as ativita_codec
from .codec import cheerssleep as cheerssleep_codec
from .codec import emma_motion as emma_motion_codec
from .codec import fitbed as fitbed_codec
from .codec import heka as heka_codec
from .codec import massage_mattress as massage_mattress_codec
from .codec import medeli_lace as medeli_lace_codec
from .codec import mline as mline_codec
from .codec import relax_remote as relax_remote_codec
from .codec import richmat as richmat_codec
from .codec import shus as shus_codec
from .codec import sleep_assistant as sleep_assistant_codec
from .codec import smartlife as smartlife_codec
from .codec import sofasis as sofasis_codec
from .codec import stagehands as stagehands_codec
from .codec import stareep_mi as stareep_codec
from .codec import suta as suta_codec
from .codec import tec_moon as tec_moon_codec
from .codec import zleep as zleep_codec
from .codec.keeson import parse_json_indication
from .codec.smart_zone_bed import PumpIdRedactor
from .const import (
    ADAPTER_AUTO,
    BED_TYPE_AI_BED,
    BED_TYPE_AVOCADO_2,
    BED_TYPE_AVOCADO_PLUS,
    BED_TYPE_DIAGNOSTIC,
    BED_TYPE_ERGO_WELLNESS,
    BED_TYPE_MASSAGE_MATTRESS,
    BED_TYPE_MEISE_MOTION,
    BED_TYPE_MLINE,
    BED_TYPE_MPE_V2,
    BED_TYPE_OKIN_CST,
    BED_TYPE_OKIN_RF_ECO_BT,
    BED_TYPE_OKIN_UUID,
    BED_TYPE_RICHMAT,
    BED_TYPE_SINCA_COMFORT,
    BED_TYPE_SMARTLIFE,
    BED_TYPE_STAGEHANDS,
    BED_TYPE_STAREEP,
    COMFORT_MOTION_BTNAME_CHAR_UUID,
    COMFORT_MOTION_LIERDA3_BTNAME_CHAR_UUID,
    CONF_BED_TYPE,
    CONF_PREFERRED_ADAPTER,
    CONF_PROTOCOL_VARIANT,
    CONF_RMCONTROL_PRODUCT,
    DEVICE_INFO_CHARS,
    DEVICE_INFO_SERVICE_UUID,
    DOMAIN,
    KEESON_JSON_NOTIFY_CHAR_UUID,
    KEESON_JSON_WRITE_CHAR_UUID,
    PV20_BED_TYPES,
    SUPPORTED_BED_TYPES,
)
from .detection import (
    OKIN_SHARED_UUID_GATT_REFINABLE_TYPES,
    detect_bed_type_detailed,
    detect_bed_type_from_gatt_services,
    is_okimat_bed_model,
    is_richmat_receiver_name,
    refine_okin_shared_uuid_protocol_from_gatt,
)
from .diagnostic_payloads import (
    format_mapping_payloads,
    format_payload,
    new_connection_attempt_details,
    payload_ascii_preview,
    private_advertisement_identity,
    private_identity_addresses,
    private_receiver_name,
    public_advertisement_records,
    public_manufacturer_data,
    scan_hints,
    summarize_repeated_payloads,
)
from .errors import BedNotConnectedError
from .profiles import (
    ai_bed,
    ai_zhimian,
    avocado_plus,
    bryte,
    delavender,
    ergo_wellness,
    heka,
    king_care,
    medeli_lace,
    sensai,
    sleep_assist_pro,
    sleepyq,
    smart_zone_bed,
    smartlife,
)
from .profiles.tec_moon import TEC_MOON
from .redaction import (
    CREDENTIAL_PAYLOAD,
    REDACTED,
    SLEEPTRACKER_SECRET_CHARACTERISTICS,
    STAGEHANDS_SECRET_CHARACTERISTICS,
    STAGEHANDS_UNIQUE_SERVICES,
    configured_ergo_wellness_ids,
)

if TYPE_CHECKING:
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.service import BleakGATTService

    from .beds.base import BedController
    from .beds.richmat.avocado_plus import AvocadoPlusController
    from .paired_coordinator import BedChild

_LOGGER = logging.getLogger(__name__)
_PRIVATE_CHARACTERISTICS = {
    *SLEEPTRACKER_SECRET_CHARACTERISTICS,
    *STAGEHANDS_SECRET_CHARACTERISTICS,
    *aireloom_adapt.PRIVATE,
    *auping.PRIVATE,
    *auto_pilot_2.PRIVATE,
    *emma_motion_codec.PRIVATE,
    *sofasis_codec.PRIVATE,
    # SHUS and YZM P1 share a status channel that can return either sleeper's vital signs.
    shus_codec.NOTIFY_UUID,
    # King Care's wrapped alarms and sleep records. Its plain route is Smartlife's channel.
    king_care.WRAPPED.notify,
    king_care.WRAPPED.write,
    COMFORT_MOTION_BTNAME_CHAR_UUID,
    COMFORT_MOTION_LIERDA3_BTNAME_CHAR_UUID,
}
_RICHMAT_PRIVATE_SERVICES = frozenset(
    richmat_codec.TRANSPORTS[key].service_uuid for key in avocado_plus.PROFILE.transports
)
_RICHMAT_WILINKE_FEE9_SERVICES = frozenset(
    richmat_codec.TRANSPORTS[key].service_uuid for key in ("w1", "w2")
)


def _has_private_json_data(value: object, identifiers: set[str]) -> bool:
    """Check decoded names, values and keys before exporting a JSON packet."""
    if isinstance(value, str):
        return any(identifier in value for identifier in identifiers)
    if isinstance(value, Mapping):
        return any(
            key.lower() in {"dvid", "ssid", "pswd", "password", "passwd", "pwd"}
            or _has_private_json_data(key, identifiers)
            or _has_private_json_data(item, identifiers)
            for key, item in value.items()
        )
    if isinstance(value, list):
        return any(_has_private_json_data(item, identifiers) for item in value)
    return False

def _is_private_doublesleep_notification(payload: bytes) -> bool:
    """Return True for DoubleSleep binary/JSON live vitals and compressed sleep reports."""
    if payload.startswith(b"\xea\x00\x00\x07"):
        return True
    if len(payload) >= 5 and payload[:4] == b"\x2a\x00\x00\x07" and payload[4] in (132, 133, 134, 135):
        return True
    if len(payload) >= 15:
        if payload[2] > 1:
            return payload[7:12] == b"\x11\x03YDY"
        body = payload[14:]
        if body.lstrip().startswith(b"{"):
            try:
                doc = json.loads(body.decode("latin1"))
            except (ValueError, RecursionError):
                return b"q_realtime" in body
            return isinstance(doc, Mapping) and doc.get("cmd") == "q_realtime"
    return False


# Connection settings
CONNECTION_TIMEOUT = 30.0
DEFAULT_CAPTURE_DURATION = 120  # 2 minutes
MAX_CAPTURED_NOTIFICATIONS = 5000
MAX_RECONNECT_ATTEMPTS = 2
MAX_DIAGNOSTIC_QUERY_PREEMPTIONS = 3
GATT_OPERATION_TIMEOUT = 5.0
GATT_READ_BUDGET = 30.0

_SKIPPED_READ_ERROR = "Skipped: connection lost during service enumeration"

# Timestamps above this value (approx. 2001-09-09) are treated as Unix epoch seconds
_EPOCH_SECONDS_THRESHOLD = 1_000_000_000


@dataclass
class CapturedNotification:
    """A captured BLE notification."""

    characteristic: str
    timestamp: str
    data_hex: str


@dataclass
class DescriptorInfo:
    """Information about a BLE descriptor."""

    uuid: str
    handle: int | None = None

    def to_dict(self) -> dict[str, Any]:
        """Convert descriptor info to a dictionary."""
        return {
            "uuid": self.uuid,
            "handle": self.handle,
        }


@dataclass
class CharacteristicInfo:
    """Information about a BLE characteristic."""

    uuid: str
    handle: int | None
    properties: list[str]
    read_result: dict[str, Any] | None = None
    read_error: str | None = None
    notify_subscription: dict[str, Any] = field(default_factory=dict)
    descriptors: list[DescriptorInfo] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Convert characteristic info to a dictionary."""
        return {
            "uuid": self.uuid,
            "handle": self.handle,
            "properties": self.properties,
            "read_result": self.read_result,
            "read_error": self.read_error,
            "notify_subscription": self.notify_subscription,
            "descriptors": [descriptor.to_dict() for descriptor in self.descriptors],
        }


@dataclass
class ServiceInfo:
    """Information about a BLE service."""

    uuid: str
    handle: int | None = None
    characteristics: list[CharacteristicInfo] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Convert service info to a dictionary."""
        return {
            "uuid": self.uuid,
            "handle": self.handle,
            "characteristics": [characteristic.to_dict() for characteristic in self.characteristics],
        }


@dataclass
class DiagnosticReport:
    """Complete diagnostic report for a BLE device."""

    metadata: dict[str, Any]
    device: dict[str, Any]
    advertisement: dict[str, Any]
    advertisements_by_source: list[dict[str, Any]]
    detection: dict[str, Any]
    gatt_services: list[dict[str, Any]]
    gatt_summary: dict[str, Any]
    device_information: dict[str, str | None]
    notifications: list[dict[str, str]]
    notification_summary: dict[str, Any]
    adapter_details: dict[str, Any]
    connection_history: dict[str, Any]
    connection_attempt_details: list[dict[str, Any]]
    command_trace: list[dict[str, Any]]
    errors: list[str]
    command_timing: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Convert report to dictionary for JSON serialization."""
        return {
            "metadata": self.metadata,
            "device": self.device,
            "advertisement": self.advertisement,
            "advertisements_by_source": self.advertisements_by_source,
            "detection": self.detection,
            "gatt_services": self.gatt_services,
            "gatt_summary": self.gatt_summary,
            "device_information": self.device_information,
            "notifications": self.notifications,
            "notification_summary": self.notification_summary,
            "adapter_details": self.adapter_details,
            "connection_history": self.connection_history,
            "connection_attempt_details": self.connection_attempt_details,
            "command_trace": self.command_trace,
            "command_timing": self.command_timing,
            "errors": self.errors,
        }


class BLEDiagnosticRunner:
    """Runner for BLE device diagnostics."""

    def __init__(
        self,
        hass: HomeAssistant,
        address: str,
        capture_duration: int = DEFAULT_CAPTURE_DURATION,
        coordinator: BedChild | None = None,
    ) -> None:
        """Initialize the diagnostic runner."""
        if capture_duration < 0:
            raise ValueError("capture_duration must be non-negative")

        self.hass = hass
        self.address = address.upper()
        self.capture_duration = capture_duration
        self.coordinator = coordinator

        self._client: BleakClient | None = None
        self._aireloom_capture = coordinator is not None and coordinator.bed_type in {
            "aireloom_adapt", "auto_pilot_2", "ibedflex"
        }
        self._adaptiq_capture = coordinator is not None and coordinator.bed_type == "adaptiq"
        self._iobed_capture = (
            coordinator is not None
            and coordinator.bed_type == BED_TYPE_SMARTLIFE
            and coordinator.entry.data.get(CONF_PROTOCOL_VARIANT) == smartlife.IOBED
        )
        self._bryte_private_channels: set[str] = set()
        self._using_coordinator_connection: bool = False
        self._notifications: deque[CapturedNotification] = deque(maxlen=MAX_CAPTURED_NOTIFICATIONS)
        self._errors: list[str] = []
        self._notification_lock = asyncio.Lock()
        self._diagnostic_notifications_started: bool = False
        self._notification_payloads: dict[str, deque[bytes]] = {}
        self._pump_id_capture: tuple[BleakClient | None, PumpIdRedactor | None] | None = None
        self._richmat_capture: dict[str, richmat_codec.PrivateRecordFilter] = {}
        self._smartlife_capture: dict[str, smartlife_codec.PrivateText] = {}
        self._richmat_reads: dict[str, richmat_codec.PrivateRecordFilter] = {}
        self._stareep_capture: dict[str, stareep_codec.PrivateReports] = {}
        self._medeli_capture: dict[str, medeli_lace_codec.PrivateReports] = {}
        self._mline_capture: tuple[BleakClient | None, dict[str, mline_codec.Assembler]] | None = (
            None
        )
        self._connection_attempt_details: list[dict[str, Any]] = []
        self._private_advertisement = False
        self._advertisement_snapshots: list[tuple[Any, bool]] = []
        self._selected_source: str | None = None
        self._selected_rssi: int | None = None
        self._selected_connectable: bool | None = None
        self._actual_source: str | None = None
        self._selected_ble_device: BLEDevice | None = None
        self._using_non_connectable_fallback: bool = False
        self._connection_path: str = "standalone"
        self._configured_connection_attempt_details: list[dict[str, Any]] = []
        self._background_tasks: set[asyncio.Task[None]] = set()
        self._reconnect_count: int = 0
        self._read_deadline: float | None = None

    def _avocado_controller(self) -> AvocadoPlusController | None:
        owner = self.coordinator
        if (
            not self._using_coordinator_connection
            or owner is None
            or owner.address.upper() != self.address
            or owner.bed_type not in (BED_TYPE_AVOCADO_2, BED_TYPE_AVOCADO_PLUS)
        ):
            return None

        from .beds.richmat.avocado_plus import AvocadoPlusController

        controller = owner.controller
        return controller if isinstance(controller, AvocadoPlusController) else None

    def _private_zxa_channel(
        self, uuid: str, payload: bytes, *, read_target: BleakGATTCharacteristic | None = None
    ) -> bool:
        # Continuations can be headerless, including on a raw address capture.
        if uuid != cnzxa.NOTIFY:
            return False
        if (
            self.coordinator and self.coordinator.address.upper() == self.address
            and self.coordinator.bed_type in ("cnzxa", "smart_mattress_pro")
        ):
            return True
        services = self._safe_services()
        if not services:
            return True
        if not any(s.uuid.lower() == cnzxa.SERVICE for s in services):
            return False
        controller = self._avocado_controller()
        return not (
            controller is not None
            and self._client is not None
            and controller.is_public_w4_reply(self._client, payload, read_target=read_target)
        )

    def _private_sensai_channel(self, uuid: str) -> bool:
        # A raw capture cannot distinguish SensAI health data from an adaptive AI Bed.
        if uuid not in (sensai.NOTIFY, sensai.WRITE):
            return False
        return not (
            self.coordinator is not None
            and self.coordinator.address.upper() == self.address
            and self.coordinator.bed_type in (BED_TYPE_AI_BED, BED_TYPE_MPE_V2)
            and self.coordinator.entry.data.get(CONF_PROTOCOL_VARIANT) in ai_bed.ADAPTIVE_MODELS
        )

    @staticmethod
    def _private_sleep_assist_pro_channel(uuid: str, service_uuid: object) -> bool:
        # 00EE/FF02 can carry headerless sleep fragments. FF02 is shared by other services.
        transport = sleep_assist_pro.EE00
        return uuid == transport.notify_uuid and (
            not isinstance(service_uuid, str)
            or not service_uuid
            or service_uuid.lower() == transport.service_uuid
        )

    def _capture_names(self) -> list[str]:
        """The selected name can differ from a packet or an earlier scanner's name."""
        names = [
            getattr(self._selected_ble_device, "name", None),
            getattr(self._extract_backend_device(), "name", None),
            getattr(self.coordinator, "observed_ble_device_name", None),
        ]
        for snapshot, _ in self._advertisement_snapshots:
            names.extend((
                getattr(snapshot, "name", None),
                getattr(getattr(snapshot, "device", None), "name", None),
                advertised_local_name(snapshot),
            ))
        return [name for name in names if isinstance(name, str)]

    def _private_medeli_lace_channel(self, uuid: str, service_uuid: object, payload: bytes) -> bool:
        # Roles are property-selected. A capture can start on a headerless
        # continuation even when the selected receiver has no config entry.
        if self.coordinator is not None and self.coordinator.bed_type != BED_TYPE_DIAGNOSTIC:
            return self.coordinator.bed_type in medeli_lace.PROFILES
        # AI-Thinker is also a HEKA name. The exception applies only to
        # this reply, never subsequent fragments on the same connection.
        public_heka = (
            uuid == heka.IO and isinstance(service_uuid, str)
            and service_uuid.lower() == heka.SERVICE and heka_codec.public_reply(payload)
        )
        return any(
            any(profile.matches(name) for profile in medeli_lace.PROFILES.values())
            and not (public_heka and heka.advertised(name) == "ai")
            for name in self._capture_names()
        )

    def _private_sleepyq_channel(self, uuid: str) -> bool:
        """SleepyQ and AI智眠 carry private readings on these shared channels."""
        if uuid not in (sleepyq.codec.NOTIFY_UUID, sleepyq.codec.WRITE_UUID):
            return False
        return self.coordinator is not None and self.coordinator.bed_type == "sleepyq" or any(
            name.startswith((sleepyq.PREFIX, *sleepyq.OTHER_NAMES))
            or name.upper().startswith(ai_zhimian.PREFIXES)
            for name in self._capture_names()
        )

    @functools.cached_property
    def _ergo_wellness_capture(self) -> bool:
        """Resolve a configured profile at this exact address in either capture mode."""
        from .pairing import iter_children

        if (
            self.coordinator is not None
            and self.coordinator.bed_type == BED_TYPE_ERGO_WELLNESS
            and self.coordinator.address.upper() == self.address
        ):
            return True
        return any(
            config.get(CONF_BED_TYPE) == BED_TYPE_ERGO_WELLNESS
            and isinstance(address := config.get(CONF_ADDRESS), str)
            and address.upper() == self.address
            for entry in self.hass.config_entries.async_entries(DOMAIN)
            for config in (entry.data, *iter_children(entry.data))
        )

    async def run_diagnostics(self) -> DiagnosticReport:
        """Run full diagnostic capture on the device."""
        _LOGGER.info(
            "Starting BLE diagnostics for %s (capture duration: %ds)",
            self.address,
            self.capture_duration,
        )

        start_time = datetime.now(UTC)
        services_info: list[ServiceInfo] = []
        device_information: dict[str, str | None] = {}
        self._advertisement_snapshots = get_service_info_snapshots_by_address(
            self.hass,
            self.address,
            allow_non_connectable=True,
        )

        # Hold the address lock for the whole capture only when this runner owns
        # the connection. A concurrent setup retry would otherwise run
        # close_stale_connections_by_address() and disconnect our client
        # mid-capture (issue #385), and leaving the block always releases it.
        #
        # With a coordinator we must NOT hold it: if the shared link drops,
        # _on_disconnect() schedules _async_auto_reconnect() in a *separate*
        # task, and the lock is only reentrant within one task. Holding it for
        # the capture would block that reconnect for the whole capture window,
        # losing every later notification and leaving the bed offline until
        # cleanup. The coordinator owns that link, so let it manage it; the
        # standalone fallback inside _connect() still takes the lock narrowly.
        async with contextlib.AsyncExitStack() as stack:
            if self.coordinator is None:
                await stack.enter_async_context(
                    async_get_connect_lock(self.hass, self.address)
                )
            else:
                stack.callback(self.coordinator.resume_position_hydration)
                await self.coordinator.async_pause_position_hydration()
            try:
                await self._connect()

                if self._client and self._client.is_connected:
                    async def _collect_device_details() -> tuple[
                        list[ServiceInfo], dict[str, str | None]
                    ]:
                        return (
                            await self._enumerate_services(),
                            await self._read_device_information(),
                        )

                    services_info, device_information = (
                        await self._async_execute_diagnostic_query(
                            _collect_device_details
                        )
                    )

                async def _prepare_notification_capture() -> bool:
                    return await self._ensure_connected()

                if await self._async_execute_diagnostic_query(
                    _prepare_notification_capture
                ):
                    try:
                        await self._subscribe_to_notifications(services_info)

                        _LOGGER.info(
                            "Capturing notifications for %d seconds. "
                            "Operate the physical remote to generate data.",
                            self.capture_duration,
                        )
                        await asyncio.sleep(self.capture_duration)
                    finally:
                        await self._unsubscribe_from_notifications(services_info)
                else:
                    message = (
                        "Skipped notification capture: connection lost and "
                        "could not be re-established"
                    )
                    _LOGGER.warning(message)
                    self._errors.append(message)

            except asyncio.CancelledError:
                raise
            except Exception as err:
                error_msg = f"Diagnostic error: {err}"
                _LOGGER.exception(error_msg)
                self._errors.append(error_msg)
            finally:
                await self._disconnect()

        end_time = datetime.now(UTC)
        best_snapshot = self._best_snapshot()
        # Scanners can see different parts of one receiver's advertisement.
        best_info = best_snapshot[0] if best_snapshot else None
        self._private_advertisement = best_info is not None and private_advertisement_identity(best_info)
        detection = self._build_detection_section(
            delavender.without_receiver_id(best_info)
            if best_info is not None and self.hide_manufacturer_data else best_info,
            services_info,
            device_information,
        )

        adapter_details: dict[str, Any] = self.coordinator.adapter_details if self.coordinator else {}
        connection_history: dict[str, Any] = (
            self.coordinator.connection_history if self.coordinator else {}
        )
        connection_attempt_details = [
            *self._configured_connection_attempt_details,
            *[
                {
                    **details,
                    "diagnostic_connection_path": self._connection_path,
                }
                for details in self._connection_attempt_details
            ],
        ]
        if not connection_attempt_details and self.coordinator is not None:
            connection_attempt_details = self.coordinator.connection_attempt_details

        command_trace = self.coordinator.command_trace if self.coordinator else []
        command_timing = self.coordinator.command_timing if self.coordinator else {}

        advertisement = self._build_best_advertisement(best_snapshot)
        by_source = self._build_advertisements_by_source()
        for row in (advertisement, *by_source):
            if "delavender_scan" in row and services_info:
                row["delavender_scan"]["shared_gatt_match"] = any(
                    service.uuid.lower() == delavender.SERVICE
                    and {delavender.NOTIFY, delavender.WRITE}
                    <= {char.uuid.lower() for char in service.characteristics}
                    for service in services_info
                )

        return DiagnosticReport(
            metadata={
                "version": "2.0",
                "timestamp": start_time.isoformat(),
                "end_timestamp": end_time.isoformat(),
                "capture_duration_seconds": self.capture_duration,
                "integration_domain": DOMAIN,
            },
            device=self._build_device_section(best_info),
            advertisement=advertisement,
            advertisements_by_source=by_source,
            detection=detection,
            gatt_services=[service.to_dict() for service in services_info],
            gatt_summary=self._build_gatt_summary(services_info),
            device_information=device_information,
            notifications=[
                {
                    "characteristic": notification.characteristic,
                    "timestamp": notification.timestamp,
                    "data_hex": notification.data_hex,
                }
                for notification in self._notifications
            ],
            notification_summary=self._build_notification_summary(),
            adapter_details=adapter_details,
            connection_history=connection_history,
            connection_attempt_details=connection_attempt_details,
            command_trace=command_trace,
            errors=self._errors,
            command_timing=command_timing,
        )

    async def _async_execute_diagnostic_query[T](
        self,
        query: Callable[[], Awaitable[T]],
    ) -> T:
        """Serialize shared-client diagnostics with coordinator operations."""
        coordinator = self.coordinator
        if not self._using_coordinator_connection or coordinator is None:
            return await query()

        async def _execute(_controller: BedController) -> T:
            # Preparation may have reconnected the coordinator after the runner
            # last observed its client.
            self._client = coordinator.client
            return await query()

        for attempt in range(MAX_DIAGNOSTIC_QUERY_PREEMPTIONS):
            try:
                try:
                    return await coordinator.async_execute_controller_query(
                        _execute,
                        cancel_running=False,
                        skip_disconnect=True,
                        preemptible=True,
                    )
                except asyncio.CancelledError:
                    current_task = asyncio.current_task()
                    if current_task is not None and current_task.cancelling():
                        raise
                    if attempt + 1 == MAX_DIAGNOSTIC_QUERY_PREEMPTIONS:
                        raise RuntimeError(
                            "Diagnostic query was repeatedly preempted by commands"
                        ) from None
                    _LOGGER.debug(
                        "Diagnostic query was preempted by a controller command; retrying"
                    )
            finally:
                # Serialized queries normally restart the idle timer. Diagnostics
                # own the shared link until _disconnect() resumes it after capture.
                coordinator.pause_disconnect_timer()
        raise RuntimeError("Diagnostic query preemption retry limit is invalid")

    async def _async_execute_diagnostic_command(
        self,
        command: Callable[[BedController], Coroutine[Any, Any, None]],
    ) -> None:
        """Serialize a shared-client diagnostic state change."""
        coordinator = self.coordinator
        if not self._using_coordinator_connection or coordinator is None:
            raise RuntimeError("Diagnostic command requires a coordinator connection")

        try:
            await coordinator.async_execute_controller_query(
                command,
                cancel_running=False,
                skip_disconnect=True,
                preemptible=False,
            )
        finally:
            coordinator.pause_disconnect_timer()

    async def _connect(self) -> None:
        """Connect to the BLE device."""
        if self.coordinator and self.coordinator.client and self.coordinator.is_connected:
            _LOGGER.info("Using existing connection from coordinator")
            self._connection_path = "existing_coordinator"
            self._client = self.coordinator.client
            self._using_coordinator_connection = True
            self._selected_source = self.coordinator.connection_source
            self._actual_source = self.coordinator.connection_source
            self._selected_rssi = self.coordinator.connection_rssi
            self._selected_connectable = True
            self.coordinator.pause_disconnect_timer()
            return

        if self.coordinator is not None:
            _LOGGER.info(
                "Connecting through the coordinator so diagnostics use the configured "
                "adapter, pairing, and controller startup path"
            )
            try:
                connected = await self.coordinator.async_ensure_connected(reset_timer=False)
            except Exception as err:
                connected = False
                message = f"Coordinator connection failed before diagnostics: {err}"
                _LOGGER.warning(message)
                self._errors.append(message)

            if connected and self.coordinator.client and self.coordinator.is_connected:
                self._connection_path = "coordinator_connected_for_diagnostics"
                self._client = self.coordinator.client
                self._using_coordinator_connection = True
                self._selected_source = self.coordinator.connection_source
                self._actual_source = self.coordinator.connection_source
                self._selected_rssi = self.coordinator.connection_rssi
                self._selected_connectable = True
                self.coordinator.pause_disconnect_timer()
                return

            self._connection_path = "standalone_after_coordinator_failure"
            self._configured_connection_attempt_details = [
                {
                    **details,
                    "diagnostic_connection_path": "configured_coordinator",
                }
                for details in self.coordinator.connection_attempt_details
            ]
            message = (
                "Coordinator could not establish the configured connection; "
                "continuing with a standalone diagnostic connection"
            )
            _LOGGER.warning(message)
            self._errors.append(message)

        _LOGGER.info("Establishing new BLE connection to %s", self.address)
        self._using_coordinator_connection = False

        preferred_adapter = ADAPTER_AUTO
        if self.coordinator is not None:
            preferred_adapter = self.coordinator.entry.data.get(
                CONF_PREFERRED_ADAPTER,
                ADAPTER_AUTO,
            )

        for attempt in range(2):
            attempt_start = time.monotonic()
            attempt_details = new_connection_attempt_details(attempt + 1, preferred_adapter)

            adapter_result = await select_adapter(
                self.hass,
                self.address,
                preferred_adapter,
            )
            attempt_details["selected_source"] = adapter_result.source
            attempt_details["selected_rssi"] = adapter_result.rssi
            attempt_details["selected_connectable"] = adapter_result.connectable
            attempt_details["non_connectable_fallback_used"] = adapter_result.connectable is False
            attempt_details["visible_sources"] = list(adapter_result.available_sources)
            attempt_details["lookup_elapsed_seconds"] = round(
                time.monotonic() - attempt_start, 3
            )

            device = adapter_result.device
            if device is None:
                error = f"Device {self.address} not found in Bluetooth scanner"
                attempt_details["total_elapsed_seconds"] = attempt_details["lookup_elapsed_seconds"]
                attempt_details["error"] = error
                attempt_details["error_type"] = "BleakError"
                attempt_details["error_category"] = "DEVICE NOT FOUND"
                attempt_details["result"] = "device_not_found"
                self._connection_attempt_details.append(attempt_details)
                self._errors.append(error)
                raise BleakError(error)

            self._selected_ble_device = device
            self._selected_source = adapter_result.source
            self._selected_rssi = adapter_result.rssi
            self._selected_connectable = adapter_result.connectable
            self._using_non_connectable_fallback = adapter_result.connectable is False

            if adapter_result.connectable is False:
                warning = (
                    f"Using non-connectable scanner record for {self.address}; "
                    "the Bluetooth proxy may be misclassifying the advertisement"
                )
                _LOGGER.warning(warning)
                self._errors.append(warning)

            try:
                connect_start = time.monotonic()
                # Narrow lock around our own connect. When run_diagnostics()
                # already holds it for this capture, the reentrant lock makes
                # this a no-op for the same task.
                async with async_get_connect_lock(self.hass, self.address):
                    if TEC_MOON.never_connect(
                        async_last_advertised_name(self.hass, self.address),
                        self.address,
                        self.coordinator.bed_type if self.coordinator is not None else None,
                    ):
                        raise BedNotConnectedError("tec_moon_update_mode")
                    self._client = await establish_connection(
                        BleakClient,
                        device,
                        f"diagnostic_{self.address}",
                        max_attempts=1,
                        timeout=CONNECTION_TIMEOUT,
                        # Cached BlueZ objects may not exist on the live link yet.
                        use_services_cache=False,
                    )
                attempt_details["connect_elapsed_seconds"] = round(
                    time.monotonic() - connect_start, 3
                )
                attempt_details["service_discovery"]["attempted"] = True
                get_services = getattr(self._client, "get_services", None)
                if get_services is not None:
                    await get_services()
                attempt_details["service_discovery"]["success"] = True
                attempt_details["service_discovery"]["service_count"] = (
                    len(list(self._client.services)) if self._client.services else 0
                )
                attempt_details["total_elapsed_seconds"] = round(
                    time.monotonic() - attempt_start, 3
                )
                attempt_details["result"] = "connected"
                self._actual_source = self._extract_client_source(self._client) or self._selected_source
                attempt_details["actual_source"] = self._actual_source
                self._connection_attempt_details.append(attempt_details)
                _LOGGER.info("Connected to %s", self.address)
                return
            except Exception as err:
                attempt_details["connect_elapsed_seconds"] = round(
                    time.monotonic() - attempt_start, 3
                )
                attempt_details["total_elapsed_seconds"] = round(
                    time.monotonic() - attempt_start, 3
                )
                attempt_details["error"] = str(err)
                attempt_details["error_type"] = type(err).__name__
                attempt_details["error_category"] = "BLE ERROR"
                attempt_details["result"] = "failed"
                if attempt_details["service_discovery"]["attempted"]:
                    attempt_details["service_discovery"]["success"] = False
                self._connection_attempt_details.append(attempt_details)

                if self._client is not None:
                    # Take the address lock for the teardown too. With a
                    # coordinator the capture deliberately does not hold it, so
                    # an unprotected disconnect here could land inside a
                    # competing caller's connect (issue #385). Reentrant, so it
                    # is a no-op when the standalone capture already holds it.
                    async with async_get_connect_lock(self.hass, self.address):
                        with contextlib.suppress(Exception):
                            await self._client.disconnect()
                    self._client = None

                if attempt == 1:
                    error = f"Failed to connect: {err}"
                    self._errors.append(error)
                    raise

                await asyncio.sleep(1)

    async def _disconnect(self) -> None:
        """Disconnect from the BLE device."""
        if self._using_coordinator_connection:
            _LOGGER.debug("Leaving coordinator connection intact")
            if self.coordinator:
                self.coordinator.resume_disconnect_timer()
            self._client = None
            return

        if self._client and self._client.is_connected:
            _LOGGER.info("Disconnecting from %s", self.address)
            try:
                await self._client.disconnect()
            except Exception as err:
                _LOGGER.debug("Error during disconnect: %s", err)
            self._client = None
            self._using_coordinator_connection = False

    async def _enumerate_services(self) -> list[ServiceInfo]:
        """Enumerate all GATT services and characteristics."""
        services_collection = self._safe_services()
        if services_collection is None:
            return []

        # The standard serial UUID is shared. Identify raw-address captures
        # before a read or queued callback can outlive the service collection.
        self._aireloom_capture = self._aireloom_capture or any(
            char.uuid.lower() in aireloom_adapt.PRIVATE or char.uuid.lower() in auto_pilot_2.PRIVATE
            for service in services_collection for char in service.characteristics
        )
        self._adaptiq_capture = self._adaptiq_capture or any(
            char.uuid.lower() in adaptiq.MATTRESS_CHARACTERISTICS
            for service in services_collection
            for char in service.characteristics
        )
        self._remember_bryte_channels(services_collection)
        enumeration_client = self._client
        self._read_deadline = time.monotonic() + GATT_READ_BUDGET
        services: list[ServiceInfo] = []
        reads_aborted = False

        for service in services_collection:
            service_info = ServiceInfo(
                uuid=service.uuid,
                handle=getattr(service, "handle", None),
            )

            for char in service.characteristics:
                char_info = CharacteristicInfo(
                    uuid=char.uuid,
                    handle=getattr(char, "handle", None),
                    properties=list(char.properties),
                    notify_subscription={
                        "attempted": False,
                        "success": None,
                        "method": None,
                        "error": None,
                    },
                    descriptors=[
                        DescriptorInfo(
                            uuid=descriptor.uuid,
                            handle=getattr(descriptor, "handle", None),
                        )
                        for descriptor in getattr(char, "descriptors", [])
                    ],
                )

                if "read" in char.properties:
                    if reads_aborted:
                        char_info.read_error = _SKIPPED_READ_ERROR
                    else:
                        reads_aborted = not await self._read_characteristic(
                            char,
                            char_info,
                            enumeration_client,
                        )

                service_info.characteristics.append(char_info)

            services.append(service_info)

        _LOGGER.info("Enumerated %d GATT services", len(services))
        return services

    async def _read_characteristic(
        self,
        char: Any,
        char_info: CharacteristicInfo,
        enumeration_client: BleakClient | None,
    ) -> bool:
        """Read one characteristic value into char_info.

        Returns False when the connection is lost and cannot be restored, so
        the caller can skip the remaining reads.
        """
        if not await self._ensure_connected() or self._client is None:
            char_info.read_error = _SKIPPED_READ_ERROR
            return False

        # After a reconnect the enumerated characteristic objects are stale;
        # re-resolve against the new client's service collection.
        target: Any = char
        if self._client is not enumeration_client:
            target = self._find_current_characteristic(char_info)
            if target is None:
                char_info.read_error = "Characteristic not found after reconnect"
                return True

        controller = self.coordinator.controller if self.coordinator is not None else None
        uuid = char_info.uuid.lower()
        if (
            self._using_coordinator_connection
            and controller is not None
            and uuid in controller.diagnostic_read_exclusions
        ):
            char_info.read_error = "Skipped: reads are owned by the active controller"
            return True
        if self._stagehands_excluded_read(uuid):
            char_info.read_error = "Skipped: excluded sensitive characteristic"
            return True

        try:
            # An entire private record can arrive while this read is in flight.
            avocado = self._avocado_controller() if uuid == cnzxa.NOTIFY else None
            revision = avocado.privacy_revision if avocado is not None else None
            richmat_privacy = self._richmat_filter(uuid, self._richmat_reads, char_info.properties)
            raw_value = await self._read_gatt_char(target)
            value = (
                self._redact_pump_id(uuid, raw_value)
                if uuid in smart_zone_bed.NOTIFIERS
                else raw_value
            )
            control_uuid = controller.control_characteristic_uuid.lower() if controller else None
            if (
                self._private_sensai_channel(uuid)
                or self._private_sleepyq_channel(uuid)
                or self._private_sleep_assist_pro_channel(uuid, getattr(target, "service_uuid", None))
                # Track private fragments even when the shared channel already hides them.
                or (richmat_privacy is not None and richmat_privacy.feed(bytes(value), fragmented=False))
                or (avocado is not None and avocado.privacy_revision != revision)
                or self._private_zxa_channel(uuid, bytes(value), read_target=target)
                or self._private_mattress_value(uuid)
                or (uuid == massage_mattress_codec.NOTIFY and massage_mattress_codec.private_history(bytes(value)))
                or uuid in _PRIVATE_CHARACTERISTICS
                or (
                    uuid == heka.IO
                    and (heka_codec.private(bytes(value)) or fitbed_codec.private(bytes(value)))
                )
                or self._private_property_channel(uuid)
                or self._private_relax_remote_value(uuid, bytes(value))
                or uuid == smartlife.CHANNEL
                or suta_codec.private_notification(bytes(value))
                or (uuid == tec_moon_codec.NOTIFY and tec_moon_codec.private(bytes(value)))
                or self._private_iobed_value(bytes(value), smartlife_codec.PrivateText())
                or self._private_stareep_value(bytes(value), stareep_codec.PrivateReports())
                or (
                    "notify" in char_info.properties
                    and self._private_medeli_lace_channel(uuid, getattr(target, "service_uuid", None), bytes(value))
                )
                or medeli_lace_codec.PrivateReports().feed(bytes(value))
                or self._private_bryte_channel(uuid)
                or (
                    uuid in {KEESON_JSON_WRITE_CHAR_UUID, KEESON_JSON_NOTIFY_CHAR_UUID}
                    and self._ergo_wellness_capture
                )
            ):
                char_info.read_result = {
                    "hex": REDACTED,
                    "length": len(value),
                    "ascii_preview": None,
                }
            elif controller is not None and uuid == control_uuid:
                # A command characteristic can read back the last frame written,
                # such as a PIN: redact it as the command trace does.
                char_info.read_result = controller._format_command_trace_payload(bytes(value))
            else:
                char_info.read_result = format_payload(value)
        except asyncio.CancelledError:
            raise
        except Exception as err:
            char_info.read_error = str(err) or type(err).__name__
            _LOGGER.debug(
                "Could not read characteristic %s: %s",
                char_info.uuid,
                err,
            )
        return True

    async def _read_gatt_char(self, target: Any) -> bytearray:
        """Bound each read and the total enumeration/device-information reads."""
        if self._client is None:
            raise BleakError("Not connected")
        timeout = GATT_OPERATION_TIMEOUT
        if self._read_deadline is not None:
            remaining = self._read_deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Skipped: diagnostic read budget exhausted")
            timeout = min(timeout, remaining)
        try:
            async with asyncio.timeout(timeout):
                return await self._client.read_gatt_char(target)
        except TimeoutError as err:
            raise TimeoutError(f"Read timed out after {timeout:g}s") from err

    def _find_current_characteristic(self, char_info: CharacteristicInfo) -> Any | None:
        """Look up a characteristic in the current client's service collection."""
        services_collection = self._safe_services()
        if services_collection is None:
            return None

        if char_info.handle is not None:
            characteristic = services_collection.get_characteristic(char_info.handle)
            if characteristic is not None:
                return characteristic

        for service in services_collection:
            for characteristic in service.characteristics:
                if characteristic.uuid == char_info.uuid:
                    return characteristic
        return None

    def _remember_bryte_channels(
        self, services: Iterable[BleakGATTService | ServiceInfo]
    ) -> None:
        # A queued notification can outlive the GATT table that identifies its channel.
        for service in services:
            if service.uuid not in (bryte.V4.service, bryte.V3.service):
                continue
            channels = {char.uuid.lower() for char in service.characteristics}
            if service.uuid == bryte.V4.service or bryte.V3.broadcast in channels:
                self._bryte_private_channels.update(channels)
                self._bryte_private_channels.add(bryte.V3.reads[1])

    def _private_bryte_channel(self, uuid: str) -> bool:
        if uuid in (bryte.V4.writer, bryte.V4.response, bryte.V4.broadcast, bryte.V4.reads[1]):
            return True
        if uuid not in self._bryte_private_channels and (services := self._safe_services()):
            self._remember_bryte_channels(services)
        return uuid in self._bryte_private_channels

    def _safe_services(self) -> Any | None:
        """Return the client's GATT service collection, or None if unavailable.

        Accessing BleakClient.services raises BleakError once a disconnect
        clears the backend's discovered services.
        """
        if self._client is None:
            return None
        try:
            services = getattr(self._client, "services", None)
        except BleakError:
            return None
        return services or None

    async def _ensure_connected(self) -> bool:
        """Return True if the client is connected, reconnecting when possible."""
        if self._client is not None and self._client.is_connected:
            return True
        return await self._reconnect()

    async def _reconnect(self) -> bool:
        """Re-establish a connection that dropped mid-diagnostics."""
        if (
            self._using_coordinator_connection
            and self.coordinator
            and self.coordinator.client
            and self.coordinator.is_connected
        ):
            # The coordinator already auto-reconnected on its own; adopt its client.
            self._client = self.coordinator.client
            return True

        if self._reconnect_count >= MAX_RECONNECT_ATTEMPTS:
            _LOGGER.debug(
                "Max reconnect attempts (%d) reached; not reconnecting",
                MAX_RECONNECT_ATTEMPTS,
            )
            return False

        self._reconnect_count += 1
        message = (
            f"Device disconnected during diagnostics; reconnecting "
            f"(attempt {self._reconnect_count}/{MAX_RECONNECT_ATTEMPTS})"
        )
        _LOGGER.warning(message)
        self._errors.append(message)

        try:
            if self._using_coordinator_connection:
                if self.coordinator is None:
                    return False
                # Reconnect through the coordinator so we never open a
                # competing connection; leave its disconnect timer paused
                # until the diagnostics run finishes.
                if not await self.coordinator.async_ensure_connected(reset_timer=False):
                    self._errors.append("Reconnect failed: coordinator could not reconnect")
                    return False
                self._client = self.coordinator.client
                return self._client is not None and self._client.is_connected

            if self._client is not None:
                with contextlib.suppress(Exception):
                    await self._client.disconnect()
                self._client = None

            await self._connect()
        except asyncio.CancelledError:
            raise
        except Exception as err:
            self._errors.append(f"Reconnect failed: {str(err) or type(err).__name__}")
            return False

        return self._client is not None and self._client.is_connected

    async def _read_device_information(self) -> dict[str, str | None]:
        """Read standard Device Information Service if available."""
        if not await self._ensure_connected():
            return {}

        services_collection = self._safe_services()
        if not self._client or services_collection is None:
            return {}

        info: dict[str, str | None] = {}

        has_device_info = any(
            service.uuid.lower() == DEVICE_INFO_SERVICE_UUID for service in services_collection
        )
        if not has_device_info:
            _LOGGER.debug("Device Information Service not found")
            return info

        controller = self.coordinator.controller if self.coordinator is not None else None
        controller_exclusions = (
            controller.diagnostic_read_exclusions
            if self._using_coordinator_connection and controller is not None
            else frozenset()
        )
        for name, uuid in DEVICE_INFO_CHARS.items():
            lower_uuid = uuid.lower()
            if (
                self._private_mattress_value(uuid)
                or self._private_bryte_channel(uuid)
                or lower_uuid in controller_exclusions
                or self._stagehands_excluded_read(lower_uuid)
            ):
                info[name] = REDACTED
                continue
            try:
                value = await self._read_gatt_char(uuid)
                try:
                    info[name] = value.decode("utf-8").rstrip("\x00")
                except UnicodeDecodeError:
                    info[name] = value.hex()
            except Exception as err:
                _LOGGER.debug("Could not read %s: %s", name, err)
                info[name] = None

        return info

    def _raw_notify_callback(self, characteristic_uuid: str, data: bytes) -> None:
        """Handle raw notification from coordinator's controller."""
        service_uuid = None
        if characteristic_uuid.lower() == sleep_assist_pro.EE00.notify_uuid:
            # The controller reports only the UUID. Resolve ownership before the
            # queued callback can outlive this connection's service table.
            owners = {
                service.uuid.lower()
                for service in self._safe_services() or ()
                if any(
                    char.uuid.lower() == sleep_assist_pro.EE00.notify_uuid
                    for char in service.characteristics
                )
            }
            if len(owners) == 1:
                (service_uuid,) = owners
        task = asyncio.create_task(
            self._handle_notification(characteristic_uuid, data, service_uuid=service_uuid)
        )
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    async def _subscribe_to_notifications(self, services: list[ServiceInfo]) -> None:
        """Subscribe to all notifiable characteristics."""
        self._remember_bryte_channels(services)
        if not self._client:
            return

        if self._using_coordinator_connection:
            if self.coordinator is not None:
                coordinator = self.coordinator

                async def _subscribe(controller: BedController) -> None:
                    _LOGGER.debug(
                        "Registering raw notification callback with coordinator"
                    )
                    if coordinator.bed_type in (BED_TYPE_AVOCADO_2, BED_TYPE_AVOCADO_PLUS):
                        from .beds.richmat.avocado_plus import AvocadoPlusController

                        if isinstance(controller, AvocadoPlusController) and (state := controller.capture_filter()):
                            uuid, privacy = state
                            self._richmat_capture[uuid] = privacy
                    elif coordinator.bed_type == BED_TYPE_RICHMAT:
                        from .beds.rmcontrol.controller import RmcontrolController

                        if isinstance(controller, RmcontrolController) and (state := controller.capture_filter()):
                            uuid, privacy = state
                            self._richmat_capture[uuid] = privacy
                    coordinator.set_raw_notify_callback(self._raw_notify_callback)
                    if (
                        coordinator.disable_angle_sensing
                        and not controller.requires_notification_channel
                    ):
                        _LOGGER.info(
                            "Angle sensing disabled - starting notifications "
                            "for diagnostic capture"
                        )
                        await coordinator.async_start_notify_for_diagnostics()
                        self._diagnostic_notifications_started = True

                await self._async_execute_diagnostic_command(_subscribe)

            for service in services:
                for char in service.characteristics:
                    if "notify" in char.properties or "indicate" in char.properties:
                        char.notify_subscription.update(
                            {
                                "attempted": False,
                                "success": None,
                                "method": "shared_connection",
                                "error": (
                                    "Direct per-characteristic subscription skipped while "
                                    "reusing the coordinator connection"
                                ),
                            }
                        )
            return

        services_collection = self._safe_services()
        for service in services:
            bleak_service = (
                services_collection.get_service(service.uuid)
                if services_collection is not None
                else None
            )
            for char in service.characteristics:
                if "notify" not in char.properties and "indicate" not in char.properties:
                    continue

                char.notify_subscription["attempted"] = True
                char.notify_subscription["method"] = "direct_subscription"

                bleak_characteristic = None
                if bleak_service is not None:
                    for candidate in bleak_service.characteristics:
                        if getattr(candidate, "handle", None) == char.handle:
                            bleak_characteristic = candidate
                            break
                if bleak_characteristic is None:
                    bleak_characteristic = char.uuid

                # Use the enumerated service even if a queued callback outlives the GATT table.
                service_uuid = service.uuid.lower()
                if self.coordinator is None and service_uuid in _RICHMAT_PRIVATE_SERVICES:
                    recognized = service_uuid in self._raw_richmat_services
                    self._richmat_capture[char.uuid.lower()] = richmat_codec.PrivateRecordFilter(
                        hide_unknown_fragments=recognized,
                        check_initial_alarm_body=not recognized,
                        check_alarm_commands=True,
                    )
                try:
                    handler = functools.partial(self._notification_handler_sync, char.uuid)
                    async with asyncio.timeout(GATT_OPERATION_TIMEOUT):
                        await self._client.start_notify(bleak_characteristic, handler)
                    char.notify_subscription["success"] = True
                except Exception as err:
                    detail = str(err) or type(err).__name__
                    error = f"Failed to subscribe to {char.uuid}: {detail}"
                    char.notify_subscription["success"] = False
                    char.notify_subscription["error"] = detail
                    _LOGGER.debug(error)
                    self._errors.append(error)

    def _notification_handler_sync(self, uuid: str, sender: object, data: bytearray) -> None:
        """Synchronous notification handler that schedules async processing."""
        task = self.hass.async_create_task(
            self._handle_notification(uuid, bytes(data), service_uuid=getattr(sender, "service_uuid", None))
        )
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)

    async def _unsubscribe_from_notifications(self, services: list[ServiceInfo]) -> None:
        """Unsubscribe from all notifiable characteristics."""
        if self._using_coordinator_connection:
            if self.coordinator is not None:
                coordinator = self.coordinator

                async def _unsubscribe(controller: BedController) -> None:
                    if (
                        self._diagnostic_notifications_started
                        and self._client
                        and self._client.is_connected
                    ):
                        _LOGGER.debug(
                            "Stopping diagnostic notifications that were "
                            "started for capture"
                        )
                        await controller.stop_notify()

                try:
                    await self._async_execute_diagnostic_command(_unsubscribe)
                finally:
                    # Authentication or reconnect preparation can fail before
                    # the serialized cleanup callback runs. Never leave the
                    # diagnostic callback attached to a live controller.
                    _LOGGER.debug(
                        "Clearing raw notification callback from coordinator"
                    )
                    coordinator.set_raw_notify_callback(None)
                    self._diagnostic_notifications_started = False
            return

        if not self._client or not self._client.is_connected:
            return

        services_collection = self._safe_services()
        for service in services:
            bleak_service = (
                services_collection.get_service(service.uuid)
                if services_collection is not None
                else None
            )
            for char in service.characteristics:
                if "notify" not in char.properties and "indicate" not in char.properties:
                    continue
                try:
                    bleak_characteristic = None
                    if bleak_service is not None:
                        for candidate in bleak_service.characteristics:
                            if getattr(candidate, "handle", None) == char.handle:
                                bleak_characteristic = candidate
                                break
                    async with asyncio.timeout(GATT_OPERATION_TIMEOUT):
                        await self._client.stop_notify(bleak_characteristic or char.uuid)
                except Exception as err:
                    _LOGGER.debug(
                        "Error unsubscribing from %s: %s",
                        char.uuid,
                        err,
                    )

    def _private_property_channel(self, uuid: str) -> bool:
        """Sleep readings share these channels. A controller filters its own messages first."""
        return uuid in zleep_codec.ROLES.values() and not self._using_coordinator_connection

    @staticmethod
    def _private_relax_remote_value(uuid: str, payload: bytes) -> bool:
        return cheerssleep_codec.matches_characteristic(uuid, "3589") and (
            cheerssleep_codec.private_notification(payload)
            or relax_remote_codec.private_notification(payload)
        )

    def _private_mattress_value(self, uuid: str) -> bool:
        if self._aireloom_capture and (uuid in aireloom_adapt.SERVICES or uuid in auto_pilot_2.PRIVATE or uuid in DEVICE_INFO_CHARS.values()):
            return True
        return uuid in adaptiq.PRIVATE and (uuid != adaptiq.SERIAL or self._adaptiq_capture)

    def _snapshot_with_services(self, snapshot: Any, extra_uuids: Iterable[str]) -> Any:
        """Clone an advertisement snapshot with connected GATT service UUIDs merged in."""
        snapshot_uuids = [
            str(uuid).lower() for uuid in (getattr(snapshot, "service_uuids", ()) or ())
        ]
        merged_uuids = list(
            dict.fromkeys([*snapshot_uuids, *(str(uuid).lower() for uuid in extra_uuids)])
        )
        return SimpleNamespace(
            name=getattr(snapshot, "name", None),
            address=getattr(snapshot, "address", self.address),
            rssi=getattr(snapshot, "rssi", -127),
            manufacturer_data=getattr(snapshot, "manufacturer_data", None) or {},
            service_data=getattr(snapshot, "service_data", None) or {},
            service_uuids=merged_uuids,
            source=getattr(snapshot, "source", ""),
            device=getattr(snapshot, "device", None),
            advertisement=getattr(snapshot, "advertisement", None),
            raw=getattr(snapshot, "raw", None),
        )

    def _is_stagehands_capture(self) -> bool:
        """Return True when capturing a configured or GATT/advertised Stagehands unit."""
        if self.coordinator is not None and self.coordinator.bed_type == BED_TYPE_STAGEHANDS:
            return True
        live_service_uuids: tuple[str, ...] = ()
        if (services := self._safe_services()) is not None:
            live_service_uuids = tuple(service.uuid.lower() for service in services)
            if any(uuid in STAGEHANDS_UNIQUE_SERVICES for uuid in live_service_uuids):
                return True
        if any(
            str(uuid).lower() in STAGEHANDS_UNIQUE_SERVICES
            for snapshot, _ in self._advertisement_snapshots
            for uuid in (getattr(snapshot, "service_uuids", ()) or ())
        ):
            return True
        if self.coordinator is not None and self.coordinator.bed_type != BED_TYPE_DIAGNOSTIC:
            return False
        for snapshot, _ in self._advertisement_snapshots:
            candidate = (
                self._snapshot_with_services(snapshot, live_service_uuids)
                if live_service_uuids
                else snapshot
            )
            if detect_bed_type_detailed(candidate).bed_type == BED_TYPE_STAGEHANDS:
                return True
        return False

    def _stagehands_excluded_read(self, uuid: str) -> bool:
        """Return True for Stagehands characteristics that diagnostics must never read."""
        if uuid in STAGEHANDS_SECRET_CHARACTERISTICS or uuid == stagehands_codec.EVENT_LOG_NOTIFY:
            return True
        return uuid == stagehands_codec.DIS_SERIAL and self._is_stagehands_capture()

    def _private_keeson_indication(self, payload: bytes) -> bool:
        """Apply the shared JSON privacy policy and the scoped Wellness allowlist."""
        try:
            document = parse_json_indication(payload, require_unique_keys=True)
        except RecursionError:
            return True
        return (
            document is None
            or (self._ergo_wellness_capture and not ergo_wellness.is_timer_capture_reply(document))
            or _has_private_json_data(document, configured_ergo_wellness_ids(self.hass))
        )

    async def _handle_notification(
        self, characteristic_uuid: str, data: bytes | bytearray, *, service_uuid: object = None
    ) -> None:
        """Handle an incoming notification."""
        timestamp = datetime.now(UTC).isoformat()
        payload = bytes(data)
        uuid = characteristic_uuid.lower()
        async with self._notification_lock:
            richmat_privacy = self._richmat_filter(uuid, self._richmat_capture)
            payloads = (payload,) if richmat_privacy is None else richmat_privacy.assemble_genesis(payload)
            for packet in payloads:
                self._record_notification(
                    characteristic_uuid, uuid, timestamp, packet, richmat_privacy,
                    service_uuid=service_uuid,
                )

    def _record_notification(
        self,
        characteristic_uuid: str,
        uuid: str,
        timestamp: str,
        payload: bytes,
        richmat_privacy: richmat_codec.PrivateRecordFilter | None,
        *,
        service_uuid: object,
    ) -> None:
        """Filter and retain one capture payload while holding the notification lock."""
        sensitive = (
            self._private_mattress_value(uuid)
            or (uuid == massage_mattress_codec.NOTIFY and massage_mattress_codec.private_history(payload))
            or uuid in _PRIVATE_CHARACTERISTICS
            or self._private_sleep_assist_pro_channel(uuid, service_uuid)
            or (
                uuid == heka.IO
                and (heka_codec.private(payload) or fitbed_codec.private(payload))
            )
            or self._private_property_channel(uuid)
            or self._private_bryte_channel(uuid)
            or uuid == smartlife.CHANNEL
            or suta_codec.private_notification(payload)
            or (uuid == tec_moon_codec.NOTIFY and tec_moon_codec.private(payload))
            or (uuid == ativita_codec.CHARACTERISTIC and payload.startswith(ativita_codec.RENAME))
            or (uuid == sleep_assistant_codec.NOTIFY and sleep_assistant_codec.private_notification(payload))
            or self._private_relax_remote_value(uuid, payload)
            or self._private_zxa_channel(uuid, payload)
            or self._private_sensai_channel(uuid)
            or self._private_sleepyq_channel(uuid)
            # Both capture modes: a raw-address capture bypasses the controller.
            or CREDENTIAL_PAYLOAD.search(payload) is not None
            # The JSON channel can carry private identifiers and provisioning fragments.
            or (
                uuid == KEESON_JSON_NOTIFY_CHAR_UUID
                and self._private_keeson_indication(payload)
            )
        )
        if richmat_privacy is not None and richmat_privacy.feed(payload):
            sensitive = True
        if self._private_mline_notification(uuid, payload):
            sensitive = True
        if self._private_iobed_value(
            payload, self._smartlife_capture.setdefault(uuid, smartlife_codec.PrivateText())
        ):
            sensitive = True
        if self._private_stareep_value(
            payload, self._stareep_capture.setdefault(uuid, stareep_codec.PrivateReports())
        ):
            sensitive = True
        reports = self._medeli_capture.setdefault(uuid, medeli_lace_codec.PrivateReports())
        if reports.feed(payload) or self._private_medeli_lace_channel(uuid, service_uuid, payload):
            sensitive = True
        if uuid in smart_zone_bed.NOTIFIERS:
            payload = self._redact_pump_id(uuid, payload)
        if sensitive:
            payload = bytes(len(payload))
        notification = CapturedNotification(
            characteristic=characteristic_uuid,
            timestamp=timestamp,
            data_hex=REDACTED if sensitive else payload.hex(),
        )
        self._notifications.append(notification)
        if characteristic_uuid not in self._notification_payloads:
            self._notification_payloads[characteristic_uuid] = deque(maxlen=MAX_CAPTURED_NOTIFICATIONS)
        self._notification_payloads[characteristic_uuid].append(payload)

        _LOGGER.debug(
            "Notification on %s: %s",
            characteristic_uuid,
            REDACTED if sensitive else payload.hex(),
        )

    def _private_iobed_value(self, payload: bytes, text: smartlife_codec.PrivateText) -> bool:
        """The iOBED app picks its characteristics at run time, so no UUID names them."""
        private = text.feed(payload)
        return private or self._iobed_capture

    def _private_stareep_value(self, payload: bytes, reports: stareep_codec.PrivateReports) -> bool:
        """The Stareep app picks its characteristics at run time too. Another bed's are its own."""
        configured = self.coordinator.bed_type if self.coordinator is not None else BED_TYPE_STAREEP
        return configured == BED_TYPE_STAREEP and reports.feed(payload)

    @functools.cached_property
    def _raw_richmat_services(self) -> frozenset[str]:
        """Require receiver evidence on transports shared with unrelated protocols."""
        devices = (
            self._selected_ble_device,
            *(snapshot for snapshot, _ in self._advertisement_snapshots),
        )
        if any(
            isinstance(name := getattr(device, "name", None), str) and is_richmat_receiver_name(name)
            for device in devices
        ):
            return _RICHMAT_PRIVATE_SERVICES
        return _RICHMAT_WILINKE_FEE9_SERVICES

    def _richmat_filter(
        self,
        uuid: str,
        streams: dict[str, richmat_codec.PrivateRecordFilter],
        read_properties: list[str] | None = None,
    ) -> richmat_codec.PrivateRecordFilter | None:
        # The notifier can have any UUID. A read must not consume the remaining
        # private bytes of a fragmented notification (or vice versa).
        if uuid not in streams:
            services = self._safe_services()
            matching = {
                service.uuid.lower()
                for service in services or ()
                if service.uuid.lower() in _RICHMAT_PRIVATE_SERVICES
                and any(char.uuid.lower() == uuid for char in service.characteristics)
            }
            if services and not matching:
                return None
            coordinator = self.coordinator
            if coordinator is None:
                recognized = bool(matching & self._raw_richmat_services)
            else:
                recognized = (
                    bool(matching)
                    and coordinator.bed_type == BED_TYPE_RICHMAT
                    and bool(coordinator.entry.data.get(CONF_RMCONTROL_PRODUCT))
                )
            is_notifier = read_properties is None or any(
                role in read_properties for role in ("notify", "indicate")
            )
            can_read_back_command = read_properties is not None and any(
                role in read_properties for role in ("notify", "indicate", "write", "write-without-response")
            )
            shared_transport = coordinator is None and bool(matching) and not recognized
            streams[uuid] = richmat_codec.PrivateRecordFilter(
                hide_unknown_fragments=recognized and is_notifier,
                command_readback=recognized and can_read_back_command,
                check_initial_alarm_body=shared_transport and is_notifier,
                check_alarm_commands=(
                    (recognized or shared_transport) and (read_properties is None or can_read_back_command)
                ),
            )
        return streams[uuid]

    def _private_mline_notification(self, uuid: str, payload: bytes) -> bool:
        """Hide M Line / meise.motion / Sinca physiological 0xA6 frames and continuations."""
        if uuid not in (mline_codec.NORDIC_NOTIFY, mline_codec.FFE_NOTIFY):
            return False
        if self._mline_capture is None or self._mline_capture[0] is not self._client:
            self._mline_capture = (self._client, {})
        assemblers = self._mline_capture[1]
        assembler = assemblers.setdefault(uuid, mline_codec.Assembler())
        pending_is_a6 = assembler.pending is not None and assembler.pending[:1] == b"\xa6"
        configured = self.coordinator.bed_type if self.coordinator is not None else None
        is_private_header = (
            payload[:2] in (b"\xa6\x30", b"\xa6\x31")
            or payload[:3] in (b"\xa6\x10\x03", b"\xa6\x11\x06", b"\xa6\x3f\x02", b"\xa6\xfe\x16")
            or (uuid == mline_codec.NORDIC_NOTIFY and _is_private_doublesleep_notification(payload))
            or (
                configured in (BED_TYPE_MLINE, BED_TYPE_MEISE_MOTION, BED_TYPE_SINCA_COMFORT)
                and payload[:1] == b"\xa6"
            )
        )
        assembler.feed(payload)
        if pending_is_a6 and len(payload) < 3:
            assembler.pending = None
        return pending_is_a6 or is_private_header

    def _redact_pump_id(self, uuid: str, payload: bytes | bytearray) -> bytes:
        """Recognize private reply framing on either role before retaining bytes."""
        if self._pump_id_capture is None or self._pump_id_capture[0] is not self._client:
            self._pump_id_capture = (
                self._client,
                PumpIdRedactor(smart_zone_bed.NOTIFIERS) if self._protect_pump_ids() else None,
            )
        _, redactor = self._pump_id_capture
        raw = bytes(payload)
        return redactor.redact(uuid, raw) if redactor is not None else raw

    def _protect_pump_ids(self) -> bool:
        configured = self.coordinator.bed_type if self.coordinator is not None else None
        device = self._selected_ble_device
        if (
            configured in PV20_BED_TYPES
            or smart_zone_bed.is_receiver_name(device.name if device is not None else None)
            or any(
                smart_zone_bed.is_receiver_name(snapshot.name)
                for snapshot, _ in self._advertisement_snapshots
            )
        ):
            return True
        if (
            self._using_coordinator_connection
            and configured in SUPPORTED_BED_TYPES
            and configured != BED_TYPE_DIAGNOSTIC
        ):
            return False
        for snapshot, _ in self._advertisement_snapshots:
            result = detect_bed_type_detailed(snapshot)
            if (
                result.bed_type in SUPPORTED_BED_TYPES
                and result.bed_type not in (*PV20_BED_TYPES, BED_TYPE_DIAGNOSTIC)
                and not set(PV20_BED_TYPES).intersection(result.ambiguous_types or ())
                and not result.requires_characteristic_check
                and (
                    result.confidence >= 0.9
                    # A named receiver can have several app profiles sharing FFE0.
                    or (result.confidence >= 0.6 and f"name:{result.bed_type}" in result.signals)
                )
            ):
                return False
        return True

    def _build_gatt_summary(self, services: list[ServiceInfo]) -> dict[str, Any]:
        """Build GATT summary from enumerated services."""
        if not services:
            return {
                "available": False,
                "service_count": 0,
                "characteristic_count": 0,
                "descriptor_count": 0,
                "notifiable_characteristics": [],
                "writable_characteristics": [],
                "readable_characteristics": [],
            }

        char_count = 0
        descriptor_count = 0
        notifiable_chars: list[str] = []
        writable_chars: list[str] = []
        readable_chars: list[str] = []

        for service in services:
            for char in service.characteristics:
                char_count += 1
                descriptor_count += len(char.descriptors)
                if "notify" in char.properties or "indicate" in char.properties:
                    notifiable_chars.append(char.uuid)
                if "write" in char.properties or "write-without-response" in char.properties:
                    writable_chars.append(char.uuid)
                if "read" in char.properties:
                    readable_chars.append(char.uuid)

        return {
            "available": True,
            "service_count": len(services),
            "characteristic_count": char_count,
            "descriptor_count": descriptor_count,
            "notifiable_characteristics": sorted(notifiable_chars),
            "writable_characteristics": sorted(writable_chars),
            "readable_characteristics": sorted(readable_chars),
        }

    def _build_detection_section(
        self,
        service_info: Any | None,
        gatt_services: list[ServiceInfo] | None = None,
        device_information: dict[str, str | None] | None = None,
    ) -> dict[str, Any]:
        """Build a detection reasoning section."""
        connected_device = self._extract_backend_device()
        connected_device_name = getattr(connected_device, "name", None)
        if not isinstance(connected_device_name, str):
            connected_device_name = None
        observed_device_name = (
            self.coordinator.observed_ble_device_name if self.coordinator is not None else None
        ) or connected_device_name
        gatt_detection = detect_bed_type_from_gatt_services(
            gatt_services,
            observed_device_name or getattr(service_info, "name", None),
        )
        if gatt_detection.bed_type is not None:
            model_number = (device_information or {}).get("model_number")
            configured_bed_type = (
                self.coordinator.bed_type if self.coordinator is not None else None
            )
            configured_protocol_variant = (
                self.coordinator.entry.data.get(CONF_PROTOCOL_VARIANT)
                if self.coordinator is not None
                else None
            )
            refinement_seed = gatt_detection.bed_type
            if (
                gatt_detection.bed_type
                in {BED_TYPE_OKIN_CST, BED_TYPE_OKIN_RF_ECO_BT}
                and configured_bed_type in OKIN_SHARED_UUID_GATT_REFINABLE_TYPES
            ):
                # CSS plus Nordic DFU cannot distinguish CST from RF ECO BT.
                # Seed the same configured profile that runtime refinement uses
                # so a support bundle does not contradict the active controller.
                refinement_seed = configured_bed_type
            bed_type_without_model = None
            if model_number:
                bed_type_without_model = refine_okin_shared_uuid_protocol_from_gatt(
                    refinement_seed,
                    gatt_services,
                    protocol_variant=configured_protocol_variant,
                    device_name=observed_device_name or getattr(service_info, "name", None),
                    _log_correction=False,
                )
            bed_type = refine_okin_shared_uuid_protocol_from_gatt(
                refinement_seed,
                gatt_services,
                protocol_variant=configured_protocol_variant,
                ble_model=model_number,
                device_name=observed_device_name or getattr(service_info, "name", None),
            )
            signals = list(gatt_detection.signals)
            confidence = gatt_detection.confidence
            ambiguous_types = list(gatt_detection.ambiguous_types or [])
            # An OKIMAT model confirms the Okimat route even when the
            # configured profile alone would have kept it.
            model_confirms_okimat = bed_type in {
                BED_TYPE_OKIN_UUID,
            } and is_okimat_bed_model(model_number)
            if bed_type != gatt_detection.bed_type:
                if bed_type_without_model is not None and (
                    bed_type != bed_type_without_model or model_confirms_okimat
                ):
                    signals.append("device_info:model_number")
                    confidence = max(confidence, 0.95)
                    ambiguous_types = []
                elif bed_type == refinement_seed and refinement_seed != gatt_detection.bed_type:
                    signals.append("configured_profile:shared_okin_uuid")
            return {
                "bed_type": bed_type,
                "confidence": confidence,
                "signals": signals,
                "ambiguous_types": ambiguous_types,
                "requires_characteristic_check": gatt_detection.requires_characteristic_check,
                "detected_remote": gatt_detection.detected_remote,
                "supported_match": bed_type in SUPPORTED_BED_TYPES,
                "manufacturer_id": gatt_detection.manufacturer_id,
            }

        if service_info is None:
            return {
                "bed_type": None,
                "confidence": 0.0,
                "signals": [],
                "ambiguous_types": [],
                "requires_characteristic_check": False,
                "detected_remote": None,
                "supported_match": False,
            }

        detection = detect_bed_type_detailed(service_info)
        if (
            detection.bed_type == BED_TYPE_STAGEHANDS
            and "service:stagehands" not in detection.signals
            and gatt_services
        ):
            gatt_uuids = tuple(service.uuid.lower() for service in gatt_services)
            if not any(uuid in STAGEHANDS_UNIQUE_SERVICES for uuid in gatt_uuids):
                merged_detection = detect_bed_type_detailed(
                    self._snapshot_with_services(service_info, gatt_uuids)
                )
                if merged_detection.bed_type not in (None, BED_TYPE_STAGEHANDS):
                    detection = merged_detection
        return {
            "bed_type": detection.bed_type,
            "confidence": detection.confidence,
            "signals": list(detection.signals),
            "ambiguous_types": list(detection.ambiguous_types or []),
            "requires_characteristic_check": detection.requires_characteristic_check,
            "detected_remote": detection.detected_remote,
            "supported_match": detection.bed_type in SUPPORTED_BED_TYPES
            if detection.bed_type is not None
            else False,
            "manufacturer_id": detection.manufacturer_id,
        }

    def _build_best_advertisement(
        self,
        best_snapshot: tuple[Any, bool] | None,
    ) -> dict[str, Any]:
        """Build the best current advertisement snapshot."""
        if best_snapshot is None:
            return {
                "captured_at": datetime.now(UTC).isoformat(),
                "address": self.address,
                "name": None,
                "rssi": None,
                "source": self._selected_source,
                "connectable": self._selected_connectable,
                "service_uuids": [],
                "manufacturer_data": {},
                "service_data": {},
                "selected_for_connection": False,
                "non_connectable_fallback_used": self._using_non_connectable_fallback,
            }

        service_info, connectable = best_snapshot
        return self._service_info_snapshot_to_dict(
            service_info,
            connectable,
            selected_for_connection=True,
        )

    def _build_advertisements_by_source(self) -> list[dict[str, Any]]:
        """Build one advertisement row per current scanner source."""
        if not self._advertisement_snapshots:
            return []

        rows = [
            self._service_info_snapshot_to_dict(
                service_info,
                connectable,
                selected_for_connection=(
                    getattr(service_info, "source", None) == self._actual_source
                    or getattr(service_info, "source", None) == self._selected_source
                ),
            )
            for service_info, connectable in self._advertisement_snapshots
        ]

        rows.sort(
            key=lambda row: (
                row["selected_for_connection"],
                row["connectable"],
                row["rssi"] if isinstance(row["rssi"], int) else -999,
            ),
            reverse=True,
        )
        return rows

    @property
    def hide_manufacturer_data(self) -> bool:
        """Carry the decision into later scans even if the identifying scanner disappears."""
        return (
            self._private_advertisement
            or getattr(self.coordinator, "bed_type", None) == BED_TYPE_MASSAGE_MATTRESS
            or self.address in private_identity_addresses(self.hass)
            or any(map(private_receiver_name, self._capture_names()))
        )

    def _service_info_snapshot_to_dict(
        self,
        service_info: Any,
        connectable: bool,
        *,
        selected_for_connection: bool,
    ) -> dict[str, Any]:
        """Convert a Bluetooth service snapshot to a dictionary."""
        records = {} if self.hide_manufacturer_data else public_advertisement_records(service_info)
        snapshot = {
            **scan_hints(service_info),
            "captured_at": datetime.now(UTC).isoformat(),
            "address": service_info.address.upper(),
            "name": service_info.name,
            "source": getattr(service_info, "source", None),
            "rssi": getattr(service_info, "rssi", None),
            "connectable": connectable,
            "service_uuids": [str(uuid) for uuid in (service_info.service_uuids or [])],
            "manufacturer_data": format_mapping_payloads(records),
            "service_data": format_mapping_payloads(service_info.service_data),
            "scanner_time": self._serialize_scanner_time(getattr(service_info, "time", None)),
            "selected_for_connection": selected_for_connection,
            "non_connectable_fallback_used": (
                selected_for_connection and self._using_non_connectable_fallback
            ),
        }
        kaidi_advertisement = extract_kaidi_advertisement(records)
        if kaidi_advertisement is not None:
            snapshot["kaidi"] = kaidi_advertisement_to_dict(kaidi_advertisement)
        return snapshot

    def _build_device_section(self, service_info: Any | None) -> dict[str, Any]:
        """Build enriched device and backend info."""
        backend_device = self._extract_backend_device()
        details = self._extract_backend_details(
            backend_device.details if backend_device is not None else None
        )
        if self._selected_ble_device is not None:
            details.setdefault(
                "ble_device_details",
                self._extract_backend_details(self._selected_ble_device.details),
            )

        pairing = self._extract_pairing_info(details)
        visible_sources = [
            getattr(snapshot, "source", None)
            for snapshot, _ in self._advertisement_snapshots
            if getattr(snapshot, "source", None) is not None
        ]

        return {
            "address": self.address,
            "name": service_info.name if service_info is not None else None,
            "rssi": getattr(service_info, "rssi", None) if service_info is not None else None,
            "selected_source": self._selected_source,
            "actual_source": self._actual_source,
            "connectable": self._selected_connectable,
            "non_connectable_fallback_used": self._using_non_connectable_fallback,
            "connection_path": self._connection_path,
            "backend_details": details,
            "pairing": pairing,
            "scanner_count": self._get_scanner_count(),
            "visible_sources": visible_sources,
        }

    def _build_notification_summary(self) -> dict[str, Any]:
        """Build an aggregated notification summary."""
        summary: dict[str, Any] = {
            "total_notifications": len(self._notifications),
            "by_characteristic": {},
        }

        if not self._notifications:
            return summary

        notifications_by_characteristic: dict[str, list[CapturedNotification]] = {}
        for notification in self._notifications:
            notifications_by_characteristic.setdefault(notification.characteristic, []).append(
                notification
            )

        for characteristic, notifications in notifications_by_characteristic.items():
            payloads = self._notification_payloads.get(characteristic, [])
            summary["by_characteristic"][characteristic] = {
                "count": len(notifications),
                "first_timestamp": notifications[0].timestamp,
                "last_timestamp": notifications[-1].timestamp,
                "observed_payload_lengths": sorted({len(payload) for payload in payloads}),
                "ascii_previews": sorted(
                    {
                        preview
                        for preview in (
                            payload_ascii_preview(payload) for payload in payloads
                        )
                        if preview is not None
                    }
                )[:5],
                "top_repeated_payloads": summarize_repeated_payloads(payloads),
            }

        return summary

    def _best_snapshot(self) -> tuple[Any, bool] | None:
        """Return the best current advertisement snapshot."""
        if not self._advertisement_snapshots:
            service_info, connectable = find_service_info_by_address(
                self.hass,
                self.address,
                allow_non_connectable=True,
            )
            if service_info is None:
                self._errors.append("No advertisement data available")
                return None
            return service_info, connectable

        for snapshot in self._advertisement_snapshots:
            source = getattr(snapshot[0], "source", None)
            if source is not None and source in {self._actual_source, self._selected_source}:
                return snapshot

        return self._advertisement_snapshots[0]

    def _extract_backend_device(self) -> BLEDevice | None:
        """Return the backend BLEDevice when available."""
        if self._client is None:
            return self._selected_ble_device

        backend = getattr(self._client, "_backend", None)
        backend_device = getattr(backend, "_device", None)
        if isinstance(backend_device, BLEDevice):
            return backend_device
        return self._selected_ble_device

    def _extract_client_source(self, client: BleakClient | None) -> str | None:
        """Return the connected client source when available."""
        backend: Any = getattr(client, "_backend", None)
        backend_device: Any = getattr(backend, "_device", None)
        details = getattr(backend_device, "details", None)
        if isinstance(details, dict):
            source = details.get("source")
            if isinstance(source, str):
                return source
        return None

    def _extract_backend_details(self, details: Any) -> dict[str, Any]:
        """Serialize backend details into a JSON-friendly structure."""
        if not isinstance(details, dict):
            return {}
        result = {}
        for key, value in details.items():
            # BlueZ duplicates the advertisement under props. Only retain
            # recognizable records here, never opaque backend objects.
            if str(key).lower().replace("_", "") == "manufacturerdata":
                if self.hide_manufacturer_data or not isinstance(value, dict):
                    continue
                value = public_manufacturer_data({
                    company: bytes(payload) for company, payload in value.items()
                    if isinstance(company, int) and isinstance(payload, (bytes, bytearray))
                })
            result[str(key)] = self._serialize_value(value)
        return result

    def _extract_pairing_info(self, details: dict[str, Any]) -> dict[str, Any]:
        """Extract pairing-related flags from backend details."""
        props = details.get("props", {})
        if not isinstance(props, dict):
            props = {}

        def _get_field(name: str, fallback_name: str | None = None) -> Any:
            if name in props:
                return props[name]
            if name in details:
                return details[name]
            if fallback_name and fallback_name in details:
                return details[fallback_name]
            return None

        return {
            "paired": _get_field("Paired", "paired"),
            "bonded": _get_field("Bonded", "bonded"),
            "trusted": _get_field("Trusted", "trusted"),
            "address_type": _get_field("AddressType", "address_type"),
        }

    def _get_scanner_count(self) -> int | None:
        """Return current connectable scanner count."""
        try:
            return bluetooth.async_scanner_count(self.hass, connectable=True)
        except Exception as err:
            self._errors.append(f"Could not read scanner count: {err}")
            return None

    def _serialize_scanner_time(self, raw_time: Any) -> str | float | int | None:
        """Serialize scanner timestamps when available."""
        if raw_time is None:
            return None
        if isinstance(raw_time, datetime):
            return raw_time.isoformat()
        if isinstance(raw_time, (int, float)):
            if raw_time > _EPOCH_SECONDS_THRESHOLD:
                return datetime.fromtimestamp(raw_time, tz=UTC).isoformat()
            return raw_time
        return str(raw_time)

    def _serialize_value(self, value: Any) -> Any:
        """Serialize nested backend values into JSON-safe structures."""
        if value is None or isinstance(value, (bool, int, float, str)):
            return value
        if isinstance(value, bytes):
            return format_payload(value)
        if isinstance(value, datetime):
            return value.isoformat()
        if isinstance(value, dict):
            return self._extract_backend_details(value)
        if isinstance(value, (list, tuple, set)):
            return [self._serialize_value(item) for item in value]
        return str(value)
