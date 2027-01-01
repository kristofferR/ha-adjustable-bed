"""BLE connection lifecycle for the bed coordinator."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import time
import traceback
from collections.abc import AsyncGenerator, Callable, Coroutine, Generator
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING, Any, TypedDict

from bleak import BleakClient
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import (
    BleakAbortedError,
    close_stale_connections_by_address,
    establish_connection,
)
from habluetooth.wrappers import HaBleakClientWrapper
from homeassistant.components import bluetooth
from homeassistant.helpers import device_registry as dr

from .adapter import (
    AdapterSelectionResult,
    detect_esphome_proxy,
    discover_services,
    get_ble_device_with_fallback,
    get_discovered_service_info,
    read_ble_device_info,
    select_adapter,
)
from .address_lock import async_get_connect_lock
from .bed_traits import bed_traits
from .beds.cancellation import settled
from .beds.gmmotor.sessions import LIVE_ENABLED as GMMOTOR_LIVE_ENABLED
from .beds.gmmotor.sessions import sleep_intent
from .beds.proxy_write import (
    PROXY_DISCONNECT_TIMEOUT,
    close_proxy_link,
    proxy_disconnect_confirmation,
)
from .ble_auth import is_ble_authentication_error as _is_ble_authentication_error
from .bluetooth_diagnostics import connection_reachability, seen_by_connectable_scanner
from .bluetooth_freshness import async_check_advertisement, async_gate_connection
from .bluetooth_transport import (
    FreshProxyBleakClient,
    TransportClass,
    advertised_local_name,
    async_clear_proxy_gatt_cache,
    async_connection_paths,
    async_last_advertised_local_name,
    async_last_advertised_name,
    async_path_for_source,
    async_prepare_fresh_proxy_gatt,
    client_source,
    client_uses_esphome_proxy,
    esphome_backend,
    is_esphome_proxy_path,
    require_fresh_proxy_device,
    require_fresh_proxy_reconnect,
)
from .bond_verification import BondVerificationStatus
from .command_scheduler import ALL_COMMAND_RESOURCES, CommandOutcome, command_frames_not_counted
from .const import (
    ADAPTER_AUTO,
    APP_PROFILE_DR_OZ,
    BED_TYPE_ADJUSTABLE_LIFT_BED,
    BED_TYPE_ADJUSTABLE_LUMBAR,
    BED_TYPE_AEROFLEX,
    BED_TYPE_AEROFLEX_BED,
    BED_TYPE_AI_MATTRESS,
    BED_TYPE_AMINACH_CONTROL,
    BED_TYPE_ATLAS_LIFT,
    BED_TYPE_AVOCADO_2,
    BED_TYPE_AVOCADO_PLUS,
    BED_TYPE_AXIS,
    BED_TYPE_BEYOSA,
    BED_TYPE_CASPER_BASE,
    BED_TYPE_CHEERS_SMART_BUTLER,
    BED_TYPE_COMFORT_BED,
    BED_TYPE_COMFORTBASE_ORE,
    BED_TYPE_DANDY_HOME,
    BED_TYPE_DEWERT_SMART_REMOTE,
    BED_TYPE_DUNLOPILLO_OFFLINE,
    BED_TYPE_DUROFLEX_WAVE,
    BED_TYPE_EASY_REST,
    BED_TYPE_EMMA_MOTION,
    BED_TYPE_EMONS,
    BED_TYPE_ERGO_WELLNESS,
    BED_TYPE_FURNIMOVE,
    BED_TYPE_GMMOTOR_SLEEP_MM,
    BED_TYPE_GMMOTOR_SLEEP_SXB,
    BED_TYPE_HARLEQUIN,
    BED_TYPE_HASTENS,
    BED_TYPE_HILDING_ANDERS,
    BED_TYPE_HOMELINK,
    BED_TYPE_JD_JINGZAO,
    BED_TYPE_JENSEN,
    BED_TYPE_JEROME_ADJUSTABLE_BASE,
    BED_TYPE_KEESON,
    BED_TYPE_LACE_SMART_BED,
    BED_TYPE_LATTOFLEX,
    BED_TYPE_LEGGETT_GEN2,
    BED_TYPE_LEGGETT_OKIN,
    BED_TYPE_LEGGETT_PLATT,
    BED_TYPE_LIMOSS_REMOTE,
    BED_TYPE_LP_COMFORT,
    BED_TYPE_LUFFABENZPRO3,
    BED_TYPE_LUNA,
    BED_TYPE_M_FIRM_900,
    BED_TYPE_MALOUF_APP,
    BED_TYPE_MATTRESS1ST,
    BED_TYPE_MEDELI,
    BED_TYPE_MOBE_MOTIONBED,
    BED_TYPE_MORPHEUS,
    BED_TYPE_MPE_V2,
    BED_TYPE_NEUMA,
    BED_TYPE_OKIN_COWAY,
    BED_TYPE_OKIN_REMOTE_BTS,
    BED_TYPE_OKIN_RF_ECO_BT,
    BED_TYPE_OKIN_UUID,
    BED_TYPE_ORTHO_TITAN,
    BED_TYPE_ORTHO_TITAN_10,
    BED_TYPE_POWER_BOB_ULTRA,
    BED_TYPE_QMS_TRIMIX,
    BED_TYPE_REVERIE_PAIRLINK,
    BED_TYPE_RIZE_AVIADA,
    BED_TYPE_SAATVA_SOLAIRE,
    BED_TYPE_SENSAI,
    BED_TYPE_SHUS,
    BED_TYPE_SLEEP_NUMBER,
    BED_TYPE_SLEEP_NUMBER_MCR,
    BED_TYPE_SLEEP_SPA,
    BED_TYPE_SLEEPYS_BOX25,
    BED_TYPE_SLEEPYS_ELITE_APP,
    BED_TYPE_SMART_AIR_BED,
    BED_TYPE_SMART_MATTRESS_PRO,
    BED_TYPE_SMARTLIFE,
    BED_TYPE_SMARTOFFICE,
    BED_TYPE_SMATIC,
    BED_TYPE_SOFTIDE_335,
    BED_TYPE_STAREEP,
    BED_TYPE_TEC_MOON,
    BED_TYPE_TEMPUR_CHINA,
    BED_TYPE_TSI_RFP,
    BED_TYPE_VIBRA_SONIC,
    BED_TYPE_VIBRADORM_APP,
    BED_TYPE_VIBRASONIC,
    BED_TYPE_VISPRING,
    BED_TYPE_VMATBASIC,
    BED_TYPE_ZINUS,
    CONF_BLE_DEVICE_NAME,
    CONF_MALOUF_APP_PROFILE,
    CONF_PAIRLINK_ROLE,
    CONF_VIBRADORM_APP_PROFILE,
    CONNECTION_MODE_ALWAYS,
    CONNECTION_MODE_IDLE,
    CONNECTION_MODE_RELEASE,
    DOMAIN,
    IDLE_DISCONNECT_KEEP_CONNECTED,
    IFLEX_RECEIVER_KEYS,
    JIECANG_MOTION_APPS,
    LOWRIDER_CODEC_BED_TYPES,
    MOTECK_ADAPTER_BED_TYPES,
    OKIMAT_SERVICE_UUID,
    OKIN_GATEWAY_APP_TYPES,
    OKIN_KEY_REMOTE_BED_TYPES,
    OKIN_LEGACY_REMOTE_BED_TYPES,
    ORE_CHECKED_VARIANTS,
    PAIRLINK_ROLE_PERIPHERAL,
    PURPLE_SMART_BASE_CHOICES,
    PV20_BED_TYPES,
    SONIC_RECEIVER_TYPES,
    STRICT_IFLEX_RECEIVER_TYPES,
    VIBRADORM_APP_ONBOARDING_TIMEOUT_SECONDS,
    VIBRADORM_NORDIC_APPS,
    VIBRADORM_VMAT_ONBOARDING_TIMEOUT_SECONDS,
    YZM_BED_TYPES,
    grants_one_connection_per_pairing_window,
    requires_pairing,
    uses_route_native_bond,
)
from .controller_factory import create_controller
from .detection import (
    refine_dewertokin_star_protocol_from_name,
    refine_dot_receiver_from_gatt,
    refine_malouf_protocol_from_gatt,
    refine_nordic_uart_protocol_from_device_info,
    refine_okin_shared_uuid_protocol_from_gatt,
    refine_qrrm_protocol_from_device_info,
)
from .diagnostic_payloads import new_connection_attempt_details, public_manufacturer_data
from .errors import (
    BedGattAccessDeniedError,
    BedModelMismatchError,
    BedNotConnectedError,
    ComfortBaseManagementBackendError,
    EmonsManagementBackendError,
    HildingAndersResponseBackendError,
    SmartOfficeSlotUnavailable,
)
from .import_executor import async_import_modules
from .position_estimate import notify_connection_lost as notify_position_estimate_connection_lost
from .profiles import richmat_blbm, svenson
from .profiles.axisdrive import is_axisdrive
from .profiles.harlequin import receiver_advertisement as harlequin_receiver_advertisement
from .profiles.keeson_qualified import RECEIVERS as QUALIFIED_KEESON_RECEIVERS
from .profiles.smart_base import VERIFIED_APPS as VERIFIED_A8RM_APPS
from .profiles.tec_moon import TEC_MOON
from .redaction import REDACTED
from .runtime_data import DomainKey, domain_registry
from .support_proxy_logs import capture_proxy_logs
from .unsupported import delete_pairing_required_issue

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .beds.bedgear.adjustable_lift_bed import LiftBedRoute
    from .beds.moteck_tba5.connection import MoteckTba5ConnectOptions
    from .beds.power_bob_ultra_connection import PowerBobConnectOptions, PowerBobRoute
    from .beds.reverie.pairlink_runtime import PairlinkRuntime
    from .beds.sleep_assistant.softide_335_link import ScannerRoute
    from .command_scheduler import CommandContext
    from .coordinator import AdjustableBedCoordinator

# Log under the coordinator's own logger, as before the split.
_LOGGER = logging.getLogger(f"{__package__}.coordinator")

# Share a connection across rapid taps, then give the physical remote back its link.
_COMMAND_BURST_GRACE_SECONDS = 1.0
_PAIRING_RELEASE_RESTORE_TIMEOUT = 5.0
# Weaker than this, a connect that times out is explained by range alone.
_STALL_MIN_RSSI = -70
# Delay before recovering a link the bed or adapter dropped.
_AUTO_RECONNECT_DELAY_SECONDS = 5.0
# A bed that asks for recovery is retried half as often after each failure,
# down to once in this many seconds, until it connects or a command arrives.
_RECOVERY_RETRY_MAX_SECONDS = 300.0
# Outages already reported, by entry and bed. Every setup retry builds a new
# coordinator, so the record lives beside them.
_REPORTED_OUTAGES: DomainKey[set[tuple[str, str]]] = DomainKey("reported_outages")


class ConnectionSettings(TypedDict):
    """Effective Bluetooth connection behavior, as diagnostics report it."""

    mode: str
    idle_seconds: int | None
    reads_positions: bool


class PairingOnlyConnectionActiveError(RuntimeError):
    """Raised when pair takeover would consume a receiver's one-use link."""


class _HoldPreparationAttempt:
    """Own the gesture that can complete on this transport attempt."""

    def __init__(self) -> None:
        self.owner: CommandContext | None = None

    def bind(self, context: CommandContext) -> None:
        if context.hold_preparation_started_at is None:
            return
        if context.hold_connection_attempt_started:
            context.invalidate_hold_preparation()
        else:
            context.hold_connection_attempt_started = True
            self.owner = context


class _HoldPreparationClient(HaBleakClientWrapper):
    """Track each connect call, including retries that reuse this client."""

    def __init__(
        self,
        device: BLEDevice,
        *,
        observe_attempt: Callable[[], contextlib.AbstractContextManager[Callable[[BleakClient], None]]],
        **kwargs: Any,
    ) -> None:
        super().__init__(device, **kwargs)
        self._observe_attempt = observe_attempt

    async def connect(self, **kwargs: Any) -> None:
        with self._observe_attempt() as disconnected:
            self.set_disconnected_callback(disconnected)
            await super().connect(**kwargs)


class _ConnectSession:
    """The ``ControllerSession`` one controller startup runs with."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        client: BleakClient | None,
        attempt_details: dict[str, Any],
        generation: int,
    ) -> None:
        self._coordinator = coordinator
        self._client = client
        self._attempt_details = attempt_details
        self._generation = generation

    @property
    def hass(self) -> HomeAssistant:
        return self._coordinator.hass

    @property
    def entry_id(self) -> str:
        return self._coordinator.entry.entry_id

    @property
    def address(self) -> str:
        return self._coordinator._address

    @property
    def name(self) -> str:
        return self._coordinator._name

    @property
    def model(self) -> str:
        return self._coordinator._ble_model or self._coordinator._get_model()

    @property
    def client(self) -> BleakClient | None:
        return self._client

    @property
    def angle_sensing_disabled(self) -> bool:
        return self._coordinator._disable_angle_sensing

    def disable_angle_sensing(self) -> None:
        self._coordinator._disable_angle_sensing = True

    def is_current(self) -> bool:
        client = self._client
        return (
            client is not None
            and self._coordinator._client is client
            and client.is_connected
            and self._coordinator.connection_generation == self._generation
        )

    async def async_start_notify(self) -> None:
        await self._coordinator.async_start_notify()

    async def async_require_native_bond(self) -> None:
        if not self.is_current():
            raise ConnectionError("The pairing connection changed")
        if await self._coordinator._async_observe_native_bond({}):
            return
        if not self.is_current():
            raise ConnectionError("The pairing connection changed")
        from .bluetooth_transport import TransportClass
        from .errors import invalid
        path = self._coordinator._connection_path
        if path is None or path.transport not in (TransportClass.LOCAL, TransportClass.PROXY):
            raise invalid("ar_connect_native_bond_required")
        # Proxies keep their own bonds. Await their explicit pairing operation,
        # but never turn its return into host-native or authenticated-read proof.
        client = self._client
        assert client is not None
        if (
            path.transport is TransportClass.PROXY
            and self._coordinator._ble_bond_established
            and path.source != "unknown"
            and path.source == self._coordinator.entry.data.get("ble_bond_attempted_source")
            and self._coordinator._unverified_marker_applies(path.source)
        ):
            return
        self._coordinator._attempt_used_pairing = True
        self._coordinator._persist_bond_flags(established=False)
        async with asyncio.timeout(30):
            paired = await client.pair()
        if paired is False:
            raise invalid("ar_connect_native_bond_required")
        if not self.is_current() or self._coordinator._connection_path != path:
            raise invalid("bed_changed")
        if path.transport is TransportClass.LOCAL:
            if not await self._coordinator._async_observe_native_bond({}):
                raise invalid("ar_connect_native_bond_required")
            if not self.is_current():
                raise invalid("bed_changed")
        else:
            self._coordinator._record_native_bond_attempt(path.source)

    async def async_record_verified_bond(self) -> None:
        await self._coordinator._async_record_verified_bond(self._attempt_details)

    def persist_capability_snapshot(self, *, reconcile: bool = False) -> None:
        coordinator = self._coordinator
        coordinator._persist_capability_snapshot()
        if reconcile and coordinator._link_ready and coordinator._reconciles_live_entities():
            coordinator._schedule_pending_capability_reload()

    def store_device_info(
        self, manufacturer: str | None, model: str | None, *, update_registry: bool = False,
    ) -> None:
        self._coordinator._store_ble_device_info(manufacturer, model)
        if not update_registry:
            return
        registry = dr.async_get(self.hass)
        device = registry.async_get_device_by_identifier((DOMAIN, self.address), self.entry_id)
        if device is not None:
            registry.async_update_device(
                device.id,
                manufacturer=manufacturer if self._coordinator._is_useful_ble_value(manufacturer) else device.manufacturer,
                model=model if self._coordinator._is_useful_ble_value(model) else device.model,
            )


class CoordinatorConnectionMixin:
    """Connecting, reconnecting, idle disconnect and connection ownership."""

    @contextlib.asynccontextmanager
    async def async_connection_operation_guard(
        self: AdjustableBedCoordinator,
    ) -> AsyncGenerator[Callable[[str], Coroutine[object, object, bool]]]:
        """Keep the connection lane idle and expose its locked disconnect."""
        async with self._lock:
            yield self._async_disconnect_locked

    def _capability_reload_blocks_connection(self: AdjustableBedCoordinator) -> bool:
        """Return whether a deferred entity reload owns the next disconnected state."""
        link_is_up = self._client is not None and self._client.is_connected
        return (
            (self._pending_capability_reload or self._capability_reload_scheduled)
            and not self._capability_reload_deferrals
            and not link_is_up
        )

    @property
    def is_connected(self: AdjustableBedCoordinator) -> bool:
        """Return whether we are currently connected to the bed."""
        return self._client is not None and self._client.is_connected

    @property
    def is_shutting_down(self: AdjustableBedCoordinator) -> bool:
        """Whether the runtime has stopped admitting deferred controller work."""
        return self._shutting_down

    @property
    def is_connecting(self: AdjustableBedCoordinator) -> bool:
        """Return whether we are currently connecting to the bed."""
        return self._connecting

    @property
    def last_connected(self: AdjustableBedCoordinator) -> datetime | None:
        """Return the last connection timestamp."""
        return self._last_connected

    @property
    def last_disconnected(self: AdjustableBedCoordinator) -> datetime | None:
        """Return the last disconnection timestamp."""
        return self._last_disconnected

    @property
    def last_disconnect_reason(self: AdjustableBedCoordinator) -> str | None:
        """Return why the bed last disconnected (for diagnostics/UI).

        Common values: ``idle_timeout``, ``intentional``,
        ``authentication_failed``, ``unexpected``. Intentional/idle reasons mean
        the bed is fine and will reconnect on demand on the next command.
        """
        return self._last_disconnect_reason

    @property
    def connection_source(self: AdjustableBedCoordinator) -> str | None:
        """Return the adapter/source used for the current connection."""
        return self._connection_source

    @property
    def connection_rssi(self: AdjustableBedCoordinator) -> int | None:
        """Return the RSSI at connection time."""
        return self._connection_rssi

    @property
    def client(self: AdjustableBedCoordinator) -> BleakClient | None:
        """Return the BLE client (for diagnostics)."""
        return self._client

    @property
    def connection_history(self: AdjustableBedCoordinator) -> dict[str, Any]:
        """Return connection history for diagnostics."""
        return {
            "attempt_count": self._connection_attempt_count,
            "success_count": self._connection_success_count,
            "last_attempt": self._last_connection_attempt.isoformat()
            if self._last_connection_attempt
            else None,
            "last_error": self._last_connection_error,
            "last_error_type": self._last_connection_error_type,
            "last_disconnect_reason": self._last_disconnect_reason,
        }

    @property
    def adapter_details(self: AdjustableBedCoordinator) -> dict[str, Any]:
        """Return adapter selection details for diagnostics."""
        return {
            "preferred": self._preferred_adapter,
            "actual": self._actual_adapter,
            "available": self._available_adapters,
        }

    @property
    def connection_attempt_details(self: AdjustableBedCoordinator) -> list[dict[str, Any]]:
        """Return detailed recent connection attempts."""
        return list(self._connection_attempt_details)

    @property
    def refused_outside_pairing_window(self: AdjustableBedCoordinator) -> bool:
        """Return whether the last connection failure fits a closed pairing window.

        A bed with a pairing window at power-on ignores connection attempts
        from an adapter it has not paired with: it keeps advertising and the
        attempt is aborted before a link comes up. A bed that is off times out
        instead, and a proxy without a free slot reports that. Weak signal
        aborts the same way, which is why the messages built from this say
        "usually".
        """
        if not bed_traits(self._bed_type, self._protocol_variant).pairing_window_at_power_on:
            return False
        attempts = self.connection_attempt_details
        last = attempts[-1] if attempts else {}
        return (
            last.get("result") == "failed"
            and last.get("error_type") == BleakAbortedError.__name__
            and async_check_advertisement(self.hass, self._address).is_fresh
        )

    @property
    def stalls_on_host_adapter(self: AdjustableBedCoordinator) -> bool:
        """Return whether the last connection failure points at the host adapter.

        The bed is advertising with a strong signal and only adapters in the Home
        Assistant host can reach it, yet the connect timed out before a link came
        up. Power and range are then not the problem: either a phone holds the
        link, or this adapter cannot complete a link to this bed (#633), which a
        Bluetooth proxy sidesteps.
        """
        attempts = self.connection_attempt_details
        last = attempts[-1] if attempts else {}
        if (
            last.get("result") != "failed"
            or last.get("error_category") != "CONNECTION TIMEOUT"
            # A link came up, so its startup or pairing failed, not the adapter.
            or last.get("link_up")
        ):
            return False
        paths = async_connection_paths(self.hass, self._address)
        if not paths or any(path.transport is not TransportClass.LOCAL for path in paths):
            return False
        for path in paths:
            evidence = async_check_advertisement(self.hass, self._address, source=path.source)
            if evidence.is_fresh and evidence.rssi is not None and evidence.rssi >= _STALL_MIN_RSSI:
                return True
        return False

    @property
    def connection_settings(self: AdjustableBedCoordinator) -> ConnectionSettings:
        """Return how this bed actually connects, after defaults and bed requirements."""
        if self._disconnect_after_operation_enabled():
            mode = CONNECTION_MODE_RELEASE
        elif self._uses_persistent_connection():
            mode = CONNECTION_MODE_ALWAYS
        else:
            mode = CONNECTION_MODE_IDLE
        return {
            "mode": mode,
            "idle_seconds": (
                self._idle_disconnect_seconds if mode == CONNECTION_MODE_IDLE else None
            ),
            "reads_positions": not self._disable_angle_sensing,
        }

    @property
    def connection_attempt_count(self: AdjustableBedCoordinator) -> int:
        """Return the monotonic number of connection attempts."""
        return self._connection_attempt_count

    async def async_connect(self: AdjustableBedCoordinator) -> bool:
        """Connect to the bed."""
        _LOGGER.debug("async_connect called for %s", self._address)
        async with self._lock:
            return await self._async_connect_locked()

    def _uses_persistent_connection(self: AdjustableBedCoordinator) -> bool:
        """Return True when this controller should stay connected indefinitely.

        Resolution order:
        1. The live controller's ``requires_persistent_connection`` (authoritative).
        2. The value cached from the last resolved controller — needed because
           ``_on_disconnect`` clears the controller *before* the reconnect
           decision runs, so an Okin/MlRM bed must still be recognised as
           non-persistent and get its reconnect timer.
        3. Before the first connect, the bed type's static ``persistent_connection``
           trait.

        The "always connected" mode opts any bed into the same lifecycle
        (issue #700). Like persistent
        controllers, a dropped link then reconnects on the next command rather
        than on a timer, so receivers that drop idle links cannot storm.
        """
        if (
            self._idle_disconnect_seconds == IDLE_DISCONNECT_KEEP_CONNECTED
            and not self._disconnect_after_command
        ):
            return True
        controller = self._controller
        if controller is not None:
            return controller.requires_persistent_connection or (
                self._reconnect_stalled and controller.holds_link_after_stalled_reconnect
            )
        if self._persistent_connection_resolved is not None:
            return self._persistent_connection_resolved or (
                self._reconnect_stalled and self._holds_link_after_stall_resolved
            )
        return bed_traits(self._bed_type, self._protocol_variant).persistent_connection

    def _cache_persistent_connection_policy(self: AdjustableBedCoordinator) -> None:
        """Cache the live controller's persistence for decisions after a drop."""
        controller = self._controller
        if controller is None:
            return
        self._persistent_connection_resolved = controller.requires_persistent_connection
        self._holds_link_after_stall_resolved = controller.holds_link_after_stalled_reconnect

    def _disconnect_after_operation_enabled(self: AdjustableBedCoordinator) -> bool:
        """Return True when completed commands should promptly release the connection."""
        return self._disconnect_after_command and not self._uses_persistent_connection()

    async def _async_release_command_connection(self: AdjustableBedCoordinator) -> None:
        """Allow a short command burst before releasing the physical remote's link."""
        self._reset_disconnect_timer()

    def _idle_disconnect_delay(self: AdjustableBedCoordinator) -> float:
        """Keep the remote handoff short when disconnect-after-command is enabled."""
        if self._disconnect_after_operation_enabled():
            return _COMMAND_BURST_GRACE_SECONDS
        return self._idle_disconnect_seconds

    @contextlib.contextmanager
    def hold_command_connection(self: AdjustableBedCoordinator) -> Generator[None]:
        """Start the idle timeout only after every side of a linked action settles."""
        if self._uses_persistent_connection():
            yield
            return
        self._command_connection_holds += 1
        self._note_command_demand()
        self._cancel_disconnect_timer()
        try:
            yield
        finally:
            self._command_connection_holds -= 1
            if not self._command_connection_holds and self.is_connected and not self._intentional_disconnect and not self._shutting_down:
                self._reset_disconnect_timer()

    def _auto_reconnect_delay(self: AdjustableBedCoordinator) -> float:
        delay = bed_traits(self._bed_type, self._protocol_variant).reconnect_delay
        return _AUTO_RECONNECT_DELAY_SECONDS if delay is None else delay

    def _auto_reconnect_enabled(self: AdjustableBedCoordinator) -> bool:
        """Return True when an unexpected disconnect should schedule a reconnect timer."""
        controller = self.capability_controller
        if controller is not None and controller.requests_connection_recovery is True:
            return True

        # disconnect_after_command beds intentionally drop the link after each command
        # (and on idle), so an unexpected disconnect is expected behaviour, not a fault.
        # Scheduling a reconnect there causes a storm: some receivers (e.g. Keeson
        # BT40SA) require GATT activity within ~12s or they drop the link, and after a
        # few reconnect cycles enter a protection mode where they stop advertising
        # entirely until power-cycled (#369). The next user command reconnects on
        # demand, so no reconnect timer is needed for these beds.
        if self._disconnect_after_operation_enabled():
            return False

        if self._uses_persistent_connection():
            return self._persistent_link_recovers_on_timer()

        # "Stay connected for a while" holds the link for a while after a
        # command. Recovering every drop with a fresh window would hold it
        # forever and lock out the remote and app, and storms receivers that
        # drop idle links (#369). Recover only for pending work, or once within
        # the window the last command opened: a link a recovery opened is not
        # recovered again, even if the controller's own startup commands opened
        # a new window on it.
        return self._command_needs_link() or (
            self._idle_window_allows_recovery(self._auto_reconnect_delay())
            and not self._link_from_recovery
        )

    def _persistent_link_recovers_on_timer(self: AdjustableBedCoordinator) -> bool:
        """Return True when a held link should be recovered without waiting for a command.

        Other persistent links (such as Sleep Number MCR and "Always stay
        connected") reconnect on the next command instead.
        """
        # These receivers can recover a held link without repeatedly dropping it idle.
        if self._bed_type in (
            BED_TYPE_CASPER_BASE,
            BED_TYPE_OKIN_RF_ECO_BT,
            BED_TYPE_FURNIMOVE,
            BED_TYPE_GMMOTOR_SLEEP_MM,
            BED_TYPE_GMMOTOR_SLEEP_SXB,
        ):
            return True

        # LP Comfort Connect's bond makes an unexpected drop recoverable, so a
        # held link reconnects promptly. The automatic Leggett & Platt setup
        # counts while its controller is Gen2 or not yet known.
        if self._bed_type == BED_TYPE_LEGGETT_GEN2:
            return True
        if self._bed_type == BED_TYPE_LEGGETT_PLATT:
            resolved = self.capability_controller
            return resolved is None or resolved.holds_link_after_stalled_reconnect
        return False

    def _command_needs_link(self: AdjustableBedCoordinator) -> bool:
        """Return True while a command runs, waits, or holds the link."""
        return bool(
            self._command_demand
            or (self._command_lock.locked() and not self._link_read_active)
            or self._command_connection_holds
            or self._command_scheduler.has_pending
        )

    @contextlib.asynccontextmanager
    async def _command_demand_scope(
        self: AdjustableBedCoordinator, demand: bool = True
    ) -> AsyncGenerator[None]:
        """Count a command as needing the link from before it waits for the lock."""
        if not demand:
            yield
            return
        self._command_demand += 1
        self._note_command_demand()
        try:
            yield
        finally:
            self._command_demand -= 1

    @contextlib.asynccontextmanager
    async def _link_read_scope(
        self: AdjustableBedCoordinator, link_read: bool
    ) -> AsyncGenerator[None]:
        """Mark the command lock's holder as a read for the duration."""
        self._link_read_active = link_read
        try:
            yield
        finally:
            self._link_read_active = False

    def _idle_window_allows_recovery(
        self: AdjustableBedCoordinator, delay: float = 0.0
    ) -> bool:
        """Return True when a reconnect after ``delay`` lands inside the idle window."""
        deadline = self._idle_deadline
        return deadline is not None and self.hass.loop.time() + delay < deadline

    def _idle_recovery_is_bounded(self: AdjustableBedCoordinator) -> bool:
        """Return True when a reconnect must stay inside the current idle window."""
        controller = self.capability_controller
        if controller is not None and controller.requests_connection_recovery is True:
            return False
        return not (
            self._uses_persistent_connection()
            or self._disconnect_after_operation_enabled()
            or self._command_needs_link()
        )

    def _hold_link_for_command(self: AdjustableBedCoordinator) -> None:
        """Stop the idle timer while a command owns the link.

        The command's end opens a new idle window, even on a recovered link.
        """
        self._recovered_link_window = False
        self._note_command_demand()
        self._cancel_disconnect_timer()

    def _note_command_demand(self: AdjustableBedCoordinator) -> None:
        """Mark that a command wants the link.

        A recovery still connecting finishes for the command instead of being
        cancelled at the window's end and connected again from scratch.
        """
        self._command_link_generation += 1
        # Someone wants the bed now: retry a recovery soon again.
        self._recovery_retry_delay = self._auto_reconnect_delay()
        window = self._recovery_connect_window
        if window is not None and not window.expired():
            window.reschedule(None)

    def _record_dropped_connection(
        self: AdjustableBedCoordinator, stage: str, attempt_details: dict[str, Any], attempt_start: float
    ) -> None:
        """Record a connect attempt whose link dropped before startup finished."""
        # Part of one outage: its summary warns once with this error.
        _LOGGER.debug("Connection to %s dropped during %s", self._address, stage)
        self._connecting = False
        self._last_connection_error = f"Connection dropped during {stage}"
        self._last_connection_error_type = ConnectionError.__name__
        # A failed (re)connect is not an intentional/idle disconnect; clear the
        # prior reason so the connectivity sensor doesn't keep reporting "idle"
        # after the attempt failed (issue #385 review).
        self._last_disconnect_reason = "connect_failed"
        attempt_details["total_elapsed_seconds"] = round(time.monotonic() - attempt_start, 3)
        attempt_details["result"] = "failed"
        attempt_details["error"] = self._last_connection_error
        attempt_details["error_type"] = self._last_connection_error_type
        attempt_details["error_category"] = "CONNECTION DROPPED"
        self._client = None
        self._link_ready = False
        self._controller = None
        self._notify_connection_state_change(False)
        self._connection_attempt_details.append(attempt_details)

    def _retain_unready_app_client(self: AdjustableBedCoordinator, client: BleakClient) -> None:
        """Quarantine a failed app link before another task can use its address."""
        self._link_ready = False
        self._vmat_unready_client = client
        async_get_connect_lock(self.hass, self._address).retain_setup_client(client)

    async def _async_cleanup_failed_connection(self: AdjustableBedCoordinator) -> None:
        """Release a failed-attempt client without scheduling auto-reconnect."""
        self._finish_hold_preparation_attempt(failed=True)
        await self._async_cancel_furnimove_bond_request()
        connect_lock = async_get_connect_lock(self.hass, self._address)
        if connect_lock.proxy_disconnect_pending:
            # A new request can recover this source after a verified disconnect.
            # Normal local teardown cannot clear its unresolved reply.
            return
        client = self._client or self._vmat_unready_client
        if client is None:
            return

        _LOGGER.debug("Cleaning up failed connection attempt...")
        self._intentional_disconnect = True
        try:
            # Hold the address lock across the teardown. The connect attempt
            # released it before this runs, so an unprotected disconnect here
            # could land inside a competing caller's connect and abort it —
            # the same hazard the lock was added to prevent (issue #385).
            # Reentrant, so a caller that still holds it is unaffected.
            if connect_lock.retained_setup_client is client:
                await connect_lock.async_release_setup_client(expected_client=client)
            else:
                async with connect_lock:
                    try:
                        await client.disconnect()
                    finally:
                        if self.entry.data.get(CONF_VIBRADORM_APP_PROFILE) in VIBRADORM_NORDIC_APPS and client.is_connected:
                            connect_lock.retain_setup_client(client)
            _LOGGER.debug("Disconnect cleanup successful")
        except Exception as disconnect_err:
            _LOGGER.debug(
                "Error during disconnect cleanup: %s (%s)",
                disconnect_err,
                type(disconnect_err).__name__,
            )
        finally:
            if self.entry.data.get(CONF_VIBRADORM_APP_PROFILE) in VIBRADORM_NORDIC_APPS and client.is_connected:
                self._client = client
                self._vmat_unready_client = client
            else:
                self._client = None
                self._link_ready = False
                if self._vmat_unready_client is client:
                    self._vmat_unready_client = None
            self._controller = None
            self._intentional_disconnect = False
            self._connection_creator_task = None

    async def _async_refresh_proxy_gatt_client(
        self: AdjustableBedCoordinator,
        device: BLEDevice,
        ble_device_callback: Callable[[], BLEDevice] | None,
        planned_source: str | None = None,
        *,
        power_bob_route: PowerBobRoute | None = None,
        softide_335_route: ScannerRoute | None = None,
        lift_bed_route: LiftBedRoute | None = None,
    ) -> None:
        """Refresh services on the proxy before handing its link to a controller."""
        client = self._client
        if client is None or not client.is_connected:
            raise ConnectionError("Bluetooth disconnected before service verification")
        axisdrive = is_axisdrive(self.entry.data)
        if axisdrive and client.address.casefold() != self.address.casefold():
            raise BedNotConnectedError("axisdrive_gatt")
        connection_class = BleakClient
        if power_bob_route is not None:
            power_bob_route.require_connected(self.hass, client)
            from .beds.power_bob_ultra_connection import PowerBobBleakClient

            connection_class = PowerBobBleakClient
        cheers = self._bed_type == BED_TYPE_CHEERS_SMART_BUTLER
        if cheers:
            await async_import_modules(self.hass, "beds.cheers_smart_butler.transport")
            from .beds.cheers_smart_butler.transport import require_selection

            require_selection(self.address, self.entry.data)
            if client.address.casefold() != self.address.casefold():
                raise BedNotConnectedError("cheers_smart_butler_gatt")
        if self._bed_type == BED_TYPE_EMONS and client.address.upper() != self._address.upper():
            raise BedNotConnectedError("emons_receiver")
        if self._bed_type == BED_TYPE_HILDING_ANDERS and client.address.upper() != self._address.upper():
            raise BedNotConnectedError("hilding_anders_receiver")
        if self._bed_type == BED_TYPE_DUROFLEX_WAVE and client.address.casefold() != self.address.casefold():
            raise BedNotConnectedError("duroflex_address")
        if (motion_app := JIECANG_MOTION_APPS.get(self._bed_type)) and client.address.casefold() != self.address.casefold():
            raise BedNotConnectedError(f"{motion_app}_address")
        if self._bed_type == BED_TYPE_AXIS:
            await async_import_modules(self.hass, "beds.keeson.axis")
            from .beds.keeson.axis import require_transport

            require_transport(
                self.hass, client, self.address, self.entry.data.get(CONF_BLE_DEVICE_NAME),
                allow_unknown_name=True,
            )
        if self._bed_type == BED_TYPE_SMARTLIFE and client.address.casefold() != self.address.casefold():
            raise BedNotConnectedError("smartlife_receiver")
        if self._bed_type == BED_TYPE_SMART_MATTRESS_PRO and client.address.casefold() != self.address.casefold():
            raise BedNotConnectedError("smart_mattress_pro_gatt")
        if self._bed_type == BED_TYPE_SMART_AIR_BED and client.address.casefold() != self.address.casefold():
            raise BedNotConnectedError("smart_air_bed_receiver")
        if self._bed_type in PV20_BED_TYPES and client.address.casefold() != self.address.casefold():
            raise BedNotConnectedError(
                "solaire_receiver" if self._bed_type == BED_TYPE_SAATVA_SOLAIRE else "smart_zone_bed_receiver"
            )
        if self._bed_type in (BED_TYPE_TSI_RFP, BED_TYPE_ZINUS) and client.address.casefold() != self.address.casefold():
            raise BedNotConnectedError(
                "zinus_receiver" if self._bed_type == BED_TYPE_ZINUS else "tsi_rfp_receiver"
            )
        if self._bed_type == BED_TYPE_AEROFLEX_BED and client.address.casefold() != self.address.casefold():
            raise BedNotConnectedError("aeroflex_peer")
        if self._bed_type == BED_TYPE_DEWERT_SMART_REMOTE and client.address.casefold() != self.address.casefold():
            raise BedNotConnectedError("dewert_smart_remote_receiver_mismatch")
        if self._bed_type == BED_TYPE_STAREEP and client.address.casefold() != self.address.casefold():
            raise BedNotConnectedError("stareep_gatt")
        softide_335_peer = None
        if softide_335_route is not None:
            from .beds.sleep_assistant import softide_335_link

            softide_335_route.require_connected(client)
            softide_335_peer = softide_335_link.require_peer(client, self.address)
        verify_okin_peer = None
        if self._bed_type == BED_TYPE_OKIN_REMOTE_BTS:
            await async_import_modules(self.hass, "beds.okin_remote_bts")
            from .beds.okin_remote_bts import require_peer as verify_okin_peer

            verify_okin_peer(client, self.address)
        if self._bed_type == BED_TYPE_DUNLOPILLO_OFFLINE:
            await async_import_modules(self.hass, "beds.furnimove.dunlopillo")
            from .beds.furnimove.dunlopillo import require_peer as require_dunlopillo_peer

            require_dunlopillo_peer(client, self.address)
        strict_iflex = self._bed_type in STRICT_IFLEX_RECEIVER_TYPES
        if strict_iflex and client.address.upper() != self.address.upper():
            raise BedNotConnectedError(IFLEX_RECEIVER_KEYS[self._bed_type])
        m_firm_scanner = None
        if self._bed_type == BED_TYPE_M_FIRM_900:
            from .beds.rize_contempo_iii import require_m_firm_900_scanner

            m_firm_scanner = require_m_firm_900_scanner(
                self.hass, self.address, client,
                source=self._preferred_adapter if self._preferred_adapter != ADAPTER_AUTO else None,
            )
        source = client_source(client)
        is_okin_key_remote = self._bed_type in OKIN_KEY_REMOTE_BED_TYPES
        is_svenson = svenson.is_route(self._bed_type, self._protocol_variant)
        is_blbm = richmat_blbm.is_route(self._bed_type, self._protocol_variant)
        if is_svenson and client.address.casefold() != self.address.casefold():
            raise BedNotConnectedError("svenson_receiver")
        check_cache_features = (
            self._bed_type in (BED_TYPE_AI_MATTRESS, BED_TYPE_SENSAI)
            or is_svenson
            or is_blbm
            or axisdrive
            or is_okin_key_remote
            or self._is_dr_oz_profile()
            or self._bed_type in (BED_TYPE_AVOCADO_2, BED_TYPE_AVOCADO_PLUS)
            or self._protocol_variant in ORE_CHECKED_VARIANTS
            or self._bed_type in (
                BED_TYPE_ADJUSTABLE_LIFT_BED, BED_TYPE_AEROFLEX_BED, BED_TYPE_AMINACH_CONTROL, BED_TYPE_AXIS, BED_TYPE_BEYOSA,
                BED_TYPE_CHEERS_SMART_BUTLER, BED_TYPE_DEWERT_SMART_REMOTE,
                BED_TYPE_DUNLOPILLO_OFFLINE, BED_TYPE_EMONS, BED_TYPE_HILDING_ANDERS,
                *LOWRIDER_CODEC_BED_TYPES, BED_TYPE_LUNA, BED_TYPE_MATTRESS1ST, BED_TYPE_MORPHEUS, BED_TYPE_OKIN_REMOTE_BTS, BED_TYPE_ORTHO_TITAN_10,
                BED_TYPE_SMARTLIFE, BED_TYPE_SMART_AIR_BED, BED_TYPE_SMART_MATTRESS_PRO, *PV20_BED_TYPES, BED_TYPE_SOFTIDE_335, BED_TYPE_STAREEP, BED_TYPE_TSI_RFP, BED_TYPE_VISPRING, BED_TYPE_NEUMA, BED_TYPE_ZINUS,
            )
        )
        receiver = QUALIFIED_KEESON_RECEIVERS.get(self._bed_type)
        strict = receiver is not None and receiver.strict_path
        # CHEERS qualifies the backend that answered, including an HA reroute
        # from a planned proxy to a direct adapter.
        path_source = source
        if path_source is None and not cheers and (check_cache_features or strict_iflex or strict):
            path_source = planned_source
        path = async_path_for_source(self.hass, path_source) if path_source else None
        if check_cache_features:
            source = await async_prepare_fresh_proxy_gatt(
                client, path,
                expected_peer=self.address if is_okin_key_remote or is_blbm else None,
                expected_source=planned_source if is_okin_key_remote else None,
            )
            if source is None:
                return
        else:
            if not (client_uses_esphome_proxy(client) or is_esphome_proxy_path(path)):
                return
            if m_firm_scanner is not None:
                from .beds.rize_contempo_iii import require_m_firm_900_scanner

                require_m_firm_900_scanner(
                    self.hass, self.address, client, expected_scanner=m_firm_scanner,
                )
            if not source or not await async_clear_proxy_gatt_cache(
                client, path, require_device_clear=True,
            ):
                raise ConnectionError("Could not refresh the Bluetooth proxy's GATT services")
        if self._bed_type == BED_TYPE_AXIS or is_blbm:
            device = require_fresh_proxy_device(self.hass, self.address, source)
            ble_device_callback = None
        # The first link never becomes ready. While connecting, its disconnect
        # callback cannot end command leases or start an automatic reconnect.
        await client.disconnect()
        if client.is_connected:
            if check_cache_features:
                raise BedNotConnectedError("fresh_gatt_proxy_cache")
            raise ConnectionError("Could not release the Bluetooth proxy connection")
        reconnect_client = connection_class
        reconnect_kwargs: dict[str, Any] = (
            {"power_bob_route": power_bob_route} if power_bob_route is not None else {}
        )
        if softide_335_route is not None:
            reconnect_client = softide_335_link.Softide335BleakClient
            reconnect_kwargs = {"softide_335_route": softide_335_route}
        elif lift_bed_route is not None:
            from .beds.bedgear.adjustable_lift_bed import LiftBedBleakClient

            reconnect_client = LiftBedBleakClient
            reconnect_kwargs = {"lift_bed_route": lift_bed_route}
        if self._bed_type in MOTECK_ADAPTER_BED_TYPES:
            from .beds.moteck_tba5.connection import MoteckTba5BleakClient, MoteckTba5Routing

            reconnect_client = MoteckTba5BleakClient
            reconnect_kwargs = {"tba5_routing": MoteckTba5Routing(self.hass, self.address, source)}
        if self._bed_type == BED_TYPE_AI_MATTRESS:
            from .beds.ai_mattress.transport import MattressBleakClient

            reconnect_client = MattressBleakClient
            reconnect_kwargs = {"source": source}
        if is_blbm:
            self._client = None
            reconnect_client = FreshProxyBleakClient
            reconnect_kwargs = {"source": source}
        if m_firm_scanner is not None:
            from .beds.m_firm_900 import MFirm900BleakClient, require_m_firm_900_device

            device = require_m_firm_900_device(
                self.hass, self._address, source, expected_scanner=m_firm_scanner,
            )
            reconnect_client = MFirm900BleakClient
            reconnect_kwargs = {"hass": self.hass, "source": source, "expected_scanner": m_firm_scanner}
        self._client = refreshed = await self._async_establish_connection(
            reconnect_client,
            device,
            self._name,
            max_attempts=1,
            timeout=self._connection_timeout,
            ble_device_callback=ble_device_callback,
            use_services_cache=False,
            **reconnect_kwargs,
        )
        if self._bed_type == BED_TYPE_MATTRESS1ST:
            from .beds.reverie.mattress1st import require_selected_route

            require_selected_route(refreshed, source)
        if lift_bed_route is not None:
            lift_bed_route.require_connected(refreshed)
        if m_firm_scanner is not None:
            from .beds.rize_contempo_iii import require_m_firm_900_scanner

            require_m_firm_900_scanner(
                self.hass, self.address, refreshed, expected_scanner=m_firm_scanner,
            )
        if verify_okin_peer is not None:
            verify_okin_peer(refreshed, self.address)
        if check_cache_features or strict_iflex or strict or self._bed_type == BED_TYPE_RIZE_AVIADA:
            require_fresh_proxy_reconnect(
                refreshed, client, source,
                expected_peer=self.address if is_okin_key_remote or is_blbm else None,
            )
            if cheers and refreshed.address.casefold() != self.address.casefold():
                raise BedNotConnectedError("cheers_smart_butler_gatt")
        elif (
            not refreshed.is_connected
            or client_source(refreshed) != source
            or not client_uses_esphome_proxy(refreshed)
        ):
            raise ConnectionError("Bluetooth proxy changed during service verification")
        if self._bed_type == BED_TYPE_AXIS and refreshed.address.casefold() != self.address.casefold():
            raise BedNotConnectedError("axis_device_id_mismatch")
        if self._bed_type == BED_TYPE_ORTHO_TITAN_10 and refreshed.address.casefold() != self.address.casefold():
            raise BedNotConnectedError("ortho_titan_10_address")
        if axisdrive and refreshed.address.casefold() != self.address.casefold():
            raise BedNotConnectedError("axisdrive_gatt")
        if softide_335_route is not None:
            softide_335_route.require_connected(refreshed)
            softide_335_link.require_proxy_peer(refreshed, self.address, softide_335_peer)
        if self._bed_type == BED_TYPE_DUNLOPILLO_OFFLINE:
            require_dunlopillo_peer(refreshed, self.address)
        if power_bob_route is not None:
            power_bob_route.require_connected(self.hass, refreshed)

    def _is_dr_oz_profile(self: AdjustableBedCoordinator) -> bool:
        return (
            self._bed_type == BED_TYPE_MALOUF_APP
            and self.entry.data.get(CONF_MALOUF_APP_PROFILE) == APP_PROFILE_DR_OZ
        )

    async def _async_connect_locked(self: AdjustableBedCoordinator, reset_timer: bool = True) -> bool:
        """Connect under ``self._lock``; startup writes are never a command's frames.

        A command that has to reconnect runs this inside its own context, so the
        link's notify setup, handshakes and session opens would otherwise count
        as the command having reached the bed.
        """
        if self._last_connection_error_type in (
            BedGattAccessDeniedError.__name__, ComfortBaseManagementBackendError.__name__,
            EmonsManagementBackendError.__name__, HildingAndersResponseBackendError.__name__,
        ):
            self._last_connection_error = self._last_connection_error_type = None
        self._last_bed_admission_error = None
        # A STOP or replacement leaves the shared cancel event set. With no
        # command holding the lock there is nothing left to cancel, so it must
        # not abort this link's startup.
        if not self._command_lock.locked():
            self._cancel_command.clear()
        with command_frames_not_counted():
            return await self._async_connect_link_locked(reset_timer)

    async def _async_connect_link_locked(
        self: AdjustableBedCoordinator, reset_timer: bool = True
    ) -> bool:
        """Allow automatic auth recovery before asking the user to re-pair."""
        if self._shutting_down:
            return False
        if self._pairing_transfer_active:
            _LOGGER.debug(
                "Skipping connection to %s while ownership transfers to a paired entry",
                self._address,
            )
            return False
        if (
            self._bed_type == BED_TYPE_HOMELINK
            or self._bed_type == BED_TYPE_REVERIE_PAIRLINK
            and self.entry.options.get(
                CONF_PAIRLINK_ROLE, self.entry.data.get(CONF_PAIRLINK_ROLE)
            ) == PAIRLINK_ROLE_PERIPHERAL
        ):
            controller = self._controller
            return bool(controller is not None and controller.disconnected_transport_ready)
        try:
            if self._bed_type == BED_TYPE_SMARTOFFICE and not self.is_connected:
                from .beds.smartoffice_discovery import observe_receiver

                with contextlib.ExitStack() as observations:
                    observations.callback(observe_receiver(self.hass, self._address))
                    return await self._async_connect_attempts_locked(reset_timer)
            if self._bed_type == BED_TYPE_SLEEP_NUMBER and (
                self._client is None or not self._client.is_connected or self._controller is None
            ):
                # A configured bed can pair and verify Auth here without going
                # through config flow. Keep that attempt for a later bundle.
                async with capture_proxy_logs(
                    self.hass, self._address, self._preferred_adapter, retain=True
                ):
                    return await self._async_connect_attempts_locked(reset_timer)
            return await self._async_connect_attempts_locked(reset_timer)
        finally:
            # A verified retry clears this evidence. An inconclusive retry,
            # exhausted attempts or cancellation must still surface the repair.
            if self._has_unresolved_auth_failure():
                await self._async_raise_pairing_issue()

    async def _async_connect_attempts_locked(
        self: AdjustableBedCoordinator, reset_timer: bool = True,
    ) -> bool:
        """Connect to the bed (must hold lock)."""
        a8rm_app = VERIFIED_A8RM_APPS.get(self._bed_type)
        connect_lock = async_get_connect_lock(self.hass, self._address)
        if connect_lock.proxy_disconnect_pending:
            if not await self._async_disconnect_locked("protocol_error") or self._shutting_down:
                return False
        if self._capability_reload_blocks_connection():
            _LOGGER.debug(
                "Deferring connection to %s until its capability reload completes",
                self._address,
            )
            return False
        # Clear any prior manual/idle disconnect marker before a fresh connect attempt.
        self._intentional_disconnect = False

        if self._vmat_unready_client is not None and not self._vmat_unready_client.is_connected:
            self._vmat_unready_client = None
        if self._vmat_unready_link_pending():
            await self._async_cleanup_failed_connection()
            if self._vmat_unready_link_pending():
                return False

        if self._client is not None and self._client.is_connected:
            if self._controller is not None:
                if (
                    self._retained_session_client is self._client
                    and not await self._async_restore_retained_session()
                ):
                    return False
                _LOGGER.debug("Already connected to %s, reusing connection", self._address)
                if reset_timer:
                    self._reset_disconnect_timer()
                return True
            # Connected but half-initialised. Release the orphan before making a
            # fresh attempt: establish_connection() would otherwise overwrite
            # self._client and leak this still-live link, and the
            # stale-connection cleanup only operates on BlueZ backends.
            _LOGGER.debug(
                "Releasing half-initialised connection to %s before reconnecting",
                self._address,
            )
            if not await self._async_disconnect_locked("incomplete_startup"):
                return False
            if self._shutting_down:
                return False

        # Routine reconnects after an intentional/idle disconnect are expected for
        # non-persistent beds and shouldn't spam the log. Only the first successful
        # connection of the entry's lifetime logs the happy path at INFO; subsequent
        # on-demand reconnects log at DEBUG (still captured with debug logging enabled).
        # Retries, warnings, and failures keep their levels regardless (see below).
        connect_log = _LOGGER.info if self._last_connected is None else _LOGGER.debug

        attempt_limit = self._max_retries
        multipath = (
            sum(path.can_connect for path in async_connection_paths(self.hass, self._address)) > 1
        )
        if multipath:
            # HA may spend several attempts penalizing a strong but unusable
            # proxy before selecting a weaker working one. Keep that fallback
            # inside this request instead of requiring another user action.
            attempt_limit = max(attempt_limit, 5)

        connect_log(
            "Initiating BLE connection to %s (max %d attempts)",
            self._address,
            attempt_limit,
        )
        overall_start = time.monotonic()
        # Track adapters that ran out of connection slots so we can try
        # alternatives on subsequent retries (issue #152).
        exhausted_adapters: set[str] = set()
        adapter_result: AdapterSelectionResult | None = None

        attempt = 0
        skip_retry_delay = False
        protocol_correction_pairing_retry_reserved = False
        stale_gatt_retry_extensions = 0
        # A pending source may come from a runtime command failure. It stays
        # pending until authentication has actually been exercised on that proxy.
        unverified_stale_gatt_source: str | None = None
        stale_gatt_pairing_reserved = False
        pairlink_transport_failed = False
        while True:
            if connect_lock.proxy_disconnect_pending:
                break
            # The cleared proxy's fresh handles still failed authentication, so
            # its bond really is gone and pairing is now justified.
            stale_gatt_verification_failed = bool(
                unverified_stale_gatt_source
                and self._auth_failure_source == unverified_stale_gatt_source
            )
            if unverified_stale_gatt_source and not stale_gatt_verification_failed:
                # The last attempt failed without authenticating on the cleared
                # proxy: it never connected, HA routed it elsewhere, or it broke
                # before the probe. That proxy still deserves its no-pair check,
                # even if another path just cleared its own cache, because it
                # holds the bond being recovered.
                self._stale_gatt_retry_source = unverified_stale_gatt_source
                self._skip_pair_next_attempt = True
            unverified_stale_gatt_source = None
            if attempt >= attempt_limit:
                # A stale proxy cache cleared on the last attempt still gets the
                # rediscovered, no-pair verification it was promised (#660).
                # Two extensions cover one reroute away from the cleared proxy
                # while keeping the loop bounded.
                # One more covers pairing after the verification proved the bond
                # missing, which the plain budget would otherwise have spent.
                if self._stale_gatt_retry_source and stale_gatt_retry_extensions < 2:
                    stale_gatt_retry_extensions += 1
                elif stale_gatt_verification_failed and not stale_gatt_pairing_reserved:
                    stale_gatt_pairing_reserved = True
                else:
                    break
                attempt_limit += 1
            stale_gatt_retry_source = self._stale_gatt_retry_source
            self._stale_gatt_retry_source = None
            unverified_stale_gatt_source = stale_gatt_retry_source
            self._auth_failure_source = None
            if self._vmat_unready_link_pending():
                break
            attempt_index = attempt
            attempt += 1
            attempt_number = attempt_index + 1
            pairlink_transport_failed = False
            attempt_start = time.monotonic()
            attempt_details = new_connection_attempt_details(
                attempt_number, self._preferred_adapter
            )
            # Track connection attempt for diagnostics (issue #168)
            self._connection_attempt_count += 1
            self._last_connection_attempt = datetime.now(UTC)

            # On retries, add a delay before attempting to give the Bluetooth stack time to reset
            if attempt_index > 0 and not skip_retry_delay:
                retry_exponent = attempt_index - 1
                if multipath:
                    retry_exponent = min(retry_exponent, 1)
                base_delay = self._retry_base_delay * (2**retry_exponent)
                jitter = random.uniform(1 - self._retry_jitter, 1 + self._retry_jitter)
                pre_retry_delay = base_delay * jitter
                _LOGGER.info(
                    "Waiting %.1fs before connection retry %d/%d to %s...",
                    pre_retry_delay,
                    attempt_number,
                    attempt_limit,
                    self._address,
                )
                await asyncio.sleep(pre_retry_delay)
            skip_retry_delay = False

            before_connect_cleanup: Callable[[], None] | None = None
            try:
                # A connection path belongs only to the link that established
                # it. If this attempt fails before establish_connection()
                # returns, retaining the previous path would attribute the
                # failure to an unrelated host adapter or proxy.
                self._connection_path = None
                _LOGGER.debug(
                    "Connection attempt %d/%d: Looking up device %s via HA Bluetooth (preferred adapter: %s)",
                    attempt_number,
                    attempt_limit,
                    self._address,
                    self._preferred_adapter,
                )

                # Log available Bluetooth adapters/scanners
                try:
                    scanner_count = bluetooth.async_scanner_count(self.hass, connectable=True)
                    _LOGGER.debug(
                        "Available Bluetooth scanners (connectable): %d",
                        scanner_count,
                    )
                    # Capture available adapters for diagnostics (issue #168)
                    try:
                        scanners = bluetooth.async_current_scanners(self.hass)
                        self._available_adapters = [
                            getattr(scanner, "source", "unknown") for scanner in scanners
                        ]
                    except Exception as exc:
                        _LOGGER.debug(
                            "Failed to capture adapters via bluetooth.async_current_scanners: %s",
                            exc,
                        )
                except Exception as err:
                    _LOGGER.debug("Could not get scanner count: %s", err)

                # Select best adapter and get device, excluding any adapters
                # that previously ran out of connection slots
                power_bob_route = None
                softide_335_route = None
                tba5_routing = None
                lift_bed_route = None
                smartoffice_route = None
                connection_class = BleakClient
                if self._bed_type == BED_TYPE_POWER_BOB_ULTRA:
                    await async_import_modules(self.hass, "beds.power_bob_ultra_connection")
                    from .beds.power_bob_ultra_connection import (
                        PowerBobBleakClient,
                        select_power_bob_route,
                    )

                    connection_class = PowerBobBleakClient
                    power_bob_route = select_power_bob_route(
                        self.hass, self._address, self._preferred_adapter, excluded=exhausted_adapters,
                    )
                    adapter_result = AdapterSelectionResult(
                        power_bob_route.packet.device, power_bob_route.source,
                        power_bob_route.packet.rssi, True, [power_bob_route.source],
                    ) if power_bob_route is not None else AdapterSelectionResult(
                        None, None, None, None, [],
                    )
                elif self._bed_type == BED_TYPE_SOFTIDE_335:
                    await async_import_modules(self.hass, "beds.sleep_assistant.softide_335_link")
                    from .beds.sleep_assistant import softide_335_link

                    variant = self._protocol_variant or ""
                    name = self.entry.data.get(CONF_BLE_DEVICE_NAME)
                    evidence, device = softide_335_link.gate_receiver(
                        self.hass, self._address, variant, name, self._preferred_adapter,
                        exclude_sources=exhausted_adapters,
                    )
                    adapter_result = AdapterSelectionResult(
                        device, evidence.source, evidence.rssi, True if device is not None else None,
                        [evidence.source] if evidence.source is not None else [],
                    )
                    if device is not None:
                        softide_335_route = softide_335_link.ScannerRoute.require(
                            self.hass, self._address, variant, name, evidence.source,
                        )
                        connection_class = softide_335_link.Softide335BleakClient
                elif self._bed_type in MOTECK_ADAPTER_BED_TYPES:
                    await async_import_modules(self.hass, "beds.moteck_tba5.connection")
                    from .beds.moteck_tba5.connection import (
                        MoteckTba5BleakClient,
                        MoteckTba5Routing,
                    )

                    connection_class = MoteckTba5BleakClient
                    tba5_routing = MoteckTba5Routing(
                        self.hass, self._address, self._preferred_adapter, frozenset(exhausted_adapters),
                    )
                    candidates = tba5_routing.candidates()
                    if candidates:
                        candidate = candidates[0]
                        adapter_result = AdapterSelectionResult(
                            candidate.device, candidate.scanner.source, candidate.evidence.rssi,
                            True, [route.scanner.source for route in candidates],
                        )
                    else:
                        adapter_result = AdapterSelectionResult(None, None, None, None, [])
                elif self._bed_type == BED_TYPE_AI_MATTRESS:
                    await async_import_modules(self.hass, "beds.ai_mattress.transport")
                    from .beds.ai_mattress.transport import MattressBleakClient
                    from .beds.ai_mattress.transport import gate_receiver as mattress_gate

                    connection_class = MattressBleakClient
                    evidence, device = mattress_gate(
                        self.hass, self._address, self.entry.data.get(CONF_BLE_DEVICE_NAME),
                        stale_gatt_retry_source or self._preferred_adapter, excluded=exhausted_adapters,
                    )
                    adapter_result = AdapterSelectionResult(
                        device, evidence.source, evidence.rssi, True if device is not None else None,
                        [evidence.source] if evidence.source is not None else [],
                    )
                    if device is None:
                        self._last_bed_admission_error = BedNotConnectedError("ai_mattress_receiver")
                elif self._bed_type == BED_TYPE_M_FIRM_900:
                    await async_import_modules(self.hass, "beds.rize_contempo_iii")
                    from .beds.rize_contempo_iii import matches_iflex_name

                    preferred = self._preferred_adapter
                    selected = preferred if preferred and preferred != ADAPTER_AUTO else stale_gatt_retry_source
                    evidence, device = async_gate_connection(
                        self.hass, self._address, source=selected,
                        raw_name_matches=matches_iflex_name, exclude_sources=exhausted_adapters,
                    )
                    adapter_result = AdapterSelectionResult(
                        device, evidence.source, evidence.rssi, True if device is not None else None,
                        [evidence.source] if evidence.source is not None else [],
                    )
                elif self._bed_type == BED_TYPE_ADJUSTABLE_LIFT_BED:
                    await async_import_modules(self.hass, "beds.bedgear.adjustable_lift_bed")
                    from .beds.bedgear.adjustable_lift_bed import (
                        LiftBedBleakClient,
                        LiftBedRoute,
                        gate_receiver,
                    )
                    from .profiles.adjustable_lift_bed import selected_name

                    name = selected_name(self.entry.data, self._address)
                    if name is None:
                        raise BedNotConnectedError("adjustable_lift_bed_receiver")
                    preferred = self._preferred_adapter
                    source = preferred if preferred and preferred != ADAPTER_AUTO else stale_gatt_retry_source
                    evidence, device = gate_receiver(
                        self.hass, self._address, name, source, excluded=exhausted_adapters,
                    )
                    adapter_result = AdapterSelectionResult(
                        device, evidence.source, evidence.rssi, True if device is not None else None,
                        [evidence.source] if evidence.source is not None else [],
                    )
                    if device is None:
                        self._last_bed_admission_error = BedNotConnectedError("adjustable_lift_bed_receiver")
                    else:
                        connection_class = LiftBedBleakClient
                        lift_bed_route = LiftBedRoute.require(self.hass, self._address, name, evidence.source)
                elif self._bed_type == BED_TYPE_TEC_MOON and TEC_MOON.updating(
                    async_last_advertised_name(self.hass, self._address)
                ):
                    adapter_result = AdapterSelectionResult(None, None, None, None, [])
                    self._last_bed_admission_error = BedNotConnectedError("tec_moon_update_mode")
                else:
                    adapter_result = await select_adapter(
                        self.hass,
                        self._address,
                        # Steer a stale-cache verification to the proxy that was
                        # cleared. HA can still reroute; that is handled below.
                        stale_gatt_retry_source or self._preferred_adapter,
                        exclude_adapters=exhausted_adapters or None,
                    )
                if self._bed_type == BED_TYPE_SMARTOFFICE:
                    from .beds.smartoffice_discovery import (
                        SmartOfficeBleakClient,
                        async_select_route,
                    )

                    smartoffice_route = await async_select_route(
                        self.hass, self._address, self._protocol_variant or "",
                        self.entry.data.get(CONF_BLE_DEVICE_NAME, ""), self._preferred_adapter,
                        excluded=exhausted_adapters,
                    )
                    if smartoffice_route is not None:
                        connection_class = SmartOfficeBleakClient
                        adapter_result = AdapterSelectionResult(
                            smartoffice_route.require_device(), smartoffice_route.scanner.source,
                            smartoffice_route.rssi, True, adapter_result.available_sources,
                        )
                attempt_details["selected_source"] = adapter_result.source
                attempt_details["selected_rssi"] = adapter_result.rssi
                attempt_details["selected_connectable"] = adapter_result.connectable
                attempt_details["non_connectable_fallback_used"] = (
                    adapter_result.connectable is False
                )
                attempt_details["visible_sources"] = list(adapter_result.available_sources)
                device = adapter_result.device

                if device is None:
                    lookup_elapsed = time.monotonic() - attempt_start
                    attempt_details["lookup_elapsed_seconds"] = round(lookup_elapsed, 3)
                    attempt_details["total_elapsed_seconds"] = round(lookup_elapsed, 3)
                    attempt_details["result"] = "device_not_found"
                    # Expected while the bed is off or out of range; the final
                    # failure below says so once.
                    _LOGGER.debug(
                        "Device %s not found in Bluetooth scanner after %.1fs (attempt %d/%d). "
                        "Bed may be powered off, out of range, or connected to another device.",
                        self._address,
                        lookup_elapsed,
                        attempt_number,
                        attempt_limit,
                    )
                    # Log what devices ARE visible
                    try:
                        discovered = get_discovered_service_info(
                            self.hass,
                            include_non_connectable=True,
                        )
                        if discovered:
                            _LOGGER.debug(
                                "Currently visible BLE devices (%d total):",
                                len(discovered),
                            )
                            for svc_info in discovered[:10]:  # Limit to first 10
                                _LOGGER.debug(
                                    "  - %s (name: %s, rssi: %s, source: %s, connectable: %s)",
                                    svc_info.address,
                                    svc_info.name or "Unknown",
                                    getattr(svc_info, "rssi", "N/A"),
                                    getattr(svc_info, "source", "N/A"),
                                    getattr(svc_info, "connectable", None),
                                )
                            if len(discovered) > 10:
                                _LOGGER.debug("  ... and %d more devices", len(discovered) - 10)
                        else:
                            _LOGGER.debug("No BLE devices currently visible")
                    except Exception as err:
                        _LOGGER.debug("Could not enumerate visible devices: %s", err)
                    self._connection_attempt_details.append(attempt_details)
                    # Don't sleep here - the retry backoff at loop start handles delays
                    continue

                # Log detailed device info including which adapter discovered it
                device_source = None
                if hasattr(device, "details") and isinstance(device.details, dict):
                    device_source = device.details.get("source")
                # Local BlueZ devices carry no "source" in their details.
                if (
                    self._bed_type == BED_TYPE_M_FIRM_900 or power_bob_route is not None
                    or softide_335_route is not None or tba5_routing is not None or smartoffice_route is not None
                ):
                    device_source = adapter_result.source
                else:
                    device_source = device_source or adapter_result.source

                lookup_elapsed = time.monotonic() - attempt_start
                attempt_details["lookup_elapsed_seconds"] = round(lookup_elapsed, 3)
                private_name = self._bed_type == BED_TYPE_SMART_MATTRESS_PRO
                connect_log(
                    "Device %s found in %.1fs (name: %s) via adapter: %s",
                    self._address,
                    lookup_elapsed,
                    REDACTED if private_name else device.name or "Unknown",
                    device_source or "unknown",
                )
                if adapter_result.connectable is False:
                    _LOGGER.warning(
                        "Device %s was recovered from a non-connectable scanner record. "
                        "This usually means the Bluetooth proxy or scanner classified the "
                        "advertisement incorrectly.",
                        self._address,
                    )
                _LOGGER.debug(
                    "Device details: address=%s, name=%s, details=%s",
                    device.address,
                    REDACTED if private_name else device.name,
                    REDACTED if private_name else getattr(device, "details", "N/A"),
                )
                if device.name:
                    self._record_observed_ble_device_name(device.name)

                if self._preferred_adapter and self._preferred_adapter != ADAPTER_AUTO:
                    if device_source == self._preferred_adapter:
                        _LOGGER.debug(
                            "Device discovered by preferred adapter: %s",
                            self._preferred_adapter,
                        )
                    else:
                        _LOGGER.debug(
                            "Device discovered by %s, but preferred adapter is %s; "
                            "the connection may use a different adapter",
                            device_source,
                            self._preferred_adapter,
                        )

                # Detect ESPHome proxy (logs info if detected)
                detect_esphome_proxy(self.hass, self._address)

                # Use bleak-retry-connector for reliable connection establishment
                # This handles ESPHome Bluetooth proxy connections properly
                # Using standard BleakClient (not cached) for better compatibility
                # with devices that have connection stability issues
                connect_start = time.monotonic()
                connect_log(
                    "Attempting BLE GATT connection to %s (timeout: %.0fs)...",
                    self._address,
                    self._connection_timeout,
                )

                # Always provide a callback so bleak-retry-connector can refresh the
                # BLEDevice between retries. In auto mode this prevents using a stale
                # device object from an older scan snapshot.
                target_source: str | None = None
                if self._preferred_adapter and self._preferred_adapter != ADAPTER_AUTO:
                    target_source = self._preferred_adapter
                elif adapter_result.source and adapter_result.source != "unknown":
                    target_source = adapter_result.source

                def _get_fresh_device_for_connection(
                    selected_source: str | None = target_source,
                    current_attempt: dict[str, Any] = attempt_details,
                ) -> BLEDevice:
                    """Return a fresh BLEDevice from the current scanner data."""
                    discovered = get_discovered_service_info(
                        self.hass,
                        include_non_connectable=True,
                    )
                    for svc_info in discovered:
                        if svc_info.address.upper() != self._address:
                            continue
                        svc_source = getattr(svc_info, "source", None)
                        if selected_source is None or svc_source == selected_source:
                            if isinstance(svc_source, str) and svc_source:
                                current_attempt["actual_source"] = svc_source
                            if svc_info.device.name:
                                self._record_observed_ble_device_name(svc_info.device.name)
                            _LOGGER.debug(
                                "ble_device_callback returning device from %s (RSSI: %s, connectable=%s)",
                                svc_source or "unknown",
                                getattr(svc_info, "rssi", "N/A"),
                                getattr(svc_info, "connectable", None),
                            )
                            return svc_info.device

                    if selected_source is not None:
                        _LOGGER.debug(
                            "Target adapter %s not currently seeing %s, falling back to default lookup",
                            selected_source,
                            self._address,
                        )

                    fallback, connectable = get_ble_device_with_fallback(
                        self.hass,
                        self._address,
                        allow_non_connectable=True,
                    )
                    if fallback is None:
                        raise BleakError(f"Device {self._address} not found")
                    fallback_details = getattr(fallback, "details", None)
                    fallback_source = (
                        fallback_details.get("source")
                        if isinstance(fallback_details, dict)
                        else None
                    )
                    if isinstance(fallback_source, str) and fallback_source:
                        current_attempt["actual_source"] = fallback_source
                    if fallback.name:
                        self._record_observed_ble_device_name(fallback.name)
                    if connectable is False:
                        _LOGGER.debug(
                            "ble_device_callback falling back to non-connectable record for %s",
                            self._address,
                        )
                    return fallback

                ble_device_callback: Callable[[], BLEDevice] | None = (
                    None
                    if self._bed_type in (BED_TYPE_AI_MATTRESS, BED_TYPE_M_FIRM_900, BED_TYPE_ADJUSTABLE_LIFT_BED)
                    or power_bob_route is not None or softide_335_route is not None or tba5_routing is not None
                    or smartoffice_route is not None
                    else _get_fresh_device_for_connection
                )
                connection_options: PowerBobConnectOptions = (
                    {"power_bob_route": power_bob_route} if power_bob_route is not None else {}
                )
                tba5_options: MoteckTba5ConnectOptions = (
                    {"tba5_routing": tba5_routing} if tba5_routing is not None else {}
                )

                # Determine if this bed type needs pairing and if pairing is supported.
                # Once the bed is bonded, future connections must skip pair=True:
                # some ESP-IDF/ESPHome stacks respond with auth error 82 and can
                # leave the proxy stuck in ESTABLISHED state when asked to re-pair
                # an already-bonded device.
                pairing_details = attempt_details["pairing"]
                (
                    bed_requires_pairing,
                    use_pairing,
                    pair_after_service_discovery,
                ) = self._prepare_pairing_attempt(
                    device,
                    pairing_details,
                    source=adapter_result.source,
                )
                keep_connecting_through_startup = self._uses_persistent_connection()
                if use_pairing:
                    _LOGGER.info(
                        "Pairing enabled for %s (bed type: %s, variant: %s, ordering: %s) - "
                        "GATT services cache disabled to force fresh discovery",
                        self._name,
                        self._bed_type,
                        self._protocol_variant,
                        pairing_details["ordering"],
                    )

                # Mark that we're connecting to suppress spurious disconnect warnings
                # during bleak's internal retry process
                self._connecting = True
                self._link_ready = False
                # Notify callbacks so binary sensor can show "connecting" state
                self._notify_connection_state_change(False)
                # Serialize with the config flow, repair flow and diagnostic so
                # an overlapping attempt cannot abort this one (issue #385). The
                # lock must cover the stale-connection cleanup below as well as
                # the connect itself: that cleanup disconnects the address, so
                # running it outside the lock would tear down a client another
                # caller is holding under lock protection.
                from .entry_hooks import entry_hooks

                hooks = entry_hooks(self._bed_type)
                if hooks.before_connect is not None:
                    before_connect_cleanup = await hooks.before_connect(self.hass, self)
                await connect_lock.acquire()
                try:
                    # Best-effort BlueZ cleanup. Some failed attempts leave stale
                    # pending connections behind, which can cause repeated
                    # connect timeouts.
                    try:
                        await close_stale_connections_by_address(self._address)
                    except (OSError, BleakError) as err:
                        _LOGGER.debug(
                            "Could not close stale connections for %s: %s",
                            self._address,
                            err,
                        )
                    except Exception:
                        _LOGGER.warning(
                            "Unexpected error closing stale connections for %s",
                            self._address,
                            exc_info=True,
                        )

                    # Use max_attempts=1 here since outer loop handles retries
                    # Disable the services cache to force fresh GATT discovery for
                    # every pairing-required bed, not just the pair=True attempt.
                    # ESPHome proxies ignore this and serve their cached table;
                    # an authentication failure clears that cache instead.
                    # These devices expose different services/characteristics
                    # depending on bond state, so a stale cache from a previous
                    # non-paired connection would make characteristic lookups (and
                    # the post-connect bond probe) fail. This also covers the
                    # no-pair verify retry after a failed pair attempt, which must
                    # see live services to confirm the bond instead of looping.
                    # FurniMove startup subscribes immediately. On BlueZ a
                    # cached collection can precede the live GATT objects (#633).
                    # Atlas, Comfort Bed and Harlequin validate roles on the live table.
                    receiver = QUALIFIED_KEESON_RECEIVERS.get(self._bed_type)
                    dr_oz = self._is_dr_oz_profile()
                    is_svenson = svenson.is_route(self._bed_type, self._protocol_variant)
                    axisdrive = is_axisdrive(self.entry.data)
                    app_checks_gatt = (
                        self._bed_type in (BED_TYPE_AI_MATTRESS, BED_TYPE_SENSAI) or dr_oz or is_svenson or axisdrive or self._protocol_variant in ORE_CHECKED_VARIANTS
                        or self._bed_type in (BED_TYPE_AVOCADO_2, BED_TYPE_AVOCADO_PLUS)
                        # BLBM selects its writer and counts startup writes from each new table.
                        or richmat_blbm.is_route(self._bed_type, self._protocol_variant)
                    )
                    disable_cache = receiver is not None or bed_requires_pairing or app_checks_gatt or self._bed_type in (
                        "topcare",
                        BED_TYPE_AEROFLEX_BED,
                        BED_TYPE_SOFTIDE_335,
                        BED_TYPE_QMS_TRIMIX,
                        BED_TYPE_ADJUSTABLE_LIFT_BED,
                        BED_TYPE_AMINACH_CONTROL,
                        BED_TYPE_ATLAS_LIFT,
                        BED_TYPE_AXIS,
                        BED_TYPE_SHUS,
                        *VERIFIED_A8RM_APPS,
                        *SONIC_RECEIVER_TYPES,
                        BED_TYPE_BEYOSA,
                        BED_TYPE_CHEERS_SMART_BUTLER,
                        BED_TYPE_COMFORT_BED,
                        BED_TYPE_COMFORTBASE_ORE,
                        BED_TYPE_DANDY_HOME,
                        BED_TYPE_DEWERT_SMART_REMOTE,
                        BED_TYPE_DUNLOPILLO_OFFLINE,
                        BED_TYPE_LACE_SMART_BED,
                        BED_TYPE_LATTOFLEX,
                        BED_TYPE_MEDELI,
                        BED_TYPE_OKIN_REMOTE_BTS,
                        *OKIN_LEGACY_REMOTE_BED_TYPES,
                        BED_TYPE_EASY_REST,
                        BED_TYPE_EMONS,
                        *OKIN_KEY_REMOTE_BED_TYPES,
                        BED_TYPE_FURNIMOVE,
                        BED_TYPE_HARLEQUIN,
                        BED_TYPE_STAREEP,
                        BED_TYPE_HASTENS,
                        BED_TYPE_HILDING_ANDERS,
                        *OKIN_GATEWAY_APP_TYPES,
                        BED_TYPE_JD_JINGZAO,
                        BED_TYPE_MATTRESS1ST,
                        BED_TYPE_LP_COMFORT,
                        *LOWRIDER_CODEC_BED_TYPES, BED_TYPE_LUNA,
                        *MOTECK_ADAPTER_BED_TYPES,
                        BED_TYPE_RIZE_AVIADA,
                        *IFLEX_RECEIVER_KEYS,
                        BED_TYPE_MPE_V2,
                        BED_TYPE_DUROFLEX_WAVE,
                        *JIECANG_MOTION_APPS,
                        BED_TYPE_ORTHO_TITAN,
                        BED_TYPE_ORTHO_TITAN_10,
                        BED_TYPE_AEROFLEX,
                        BED_TYPE_SMARTLIFE,
                        BED_TYPE_SMART_AIR_BED,
                        BED_TYPE_SMART_MATTRESS_PRO,
                        *PV20_BED_TYPES,
                        BED_TYPE_TSI_RFP,
                        BED_TYPE_MORPHEUS,
                        BED_TYPE_VISPRING, BED_TYPE_NEUMA, BED_TYPE_ZINUS,
                    )
                    onboarding_deadline = (
                        asyncio.get_running_loop().time() + (
                            VIBRADORM_VMAT_ONBOARDING_TIMEOUT_SECONDS
                            if self.entry.data.get(CONF_VIBRADORM_APP_PROFILE) in VIBRADORM_NORDIC_APPS
                            else VIBRADORM_APP_ONBOARDING_TIMEOUT_SECONDS
                        )
                        if self._bed_type == BED_TYPE_VIBRADORM_APP else None
                    )
                    connection_deadline = (
                        None if self._bed_type == BED_TYPE_VIBRADORM_APP
                        and self._ble_bond_established
                        and self._unverified_marker_applies(adapter_result.source)
                        else onboarding_deadline
                    )
                    live_link_bonded = False
                    try:
                        await self._async_cancel_furnimove_bond_request()
                        async with asyncio.timeout_at(connection_deadline):
                            connection_client = connection_class
                            connection_kwargs: dict[str, Any] = {}
                            if self._bed_type == BED_TYPE_AI_MATTRESS:
                                connection_kwargs["source"] = adapter_result.source
                            elif softide_335_route is not None:
                                connection_kwargs["softide_335_route"] = softide_335_route
                            elif lift_bed_route is not None:
                                connection_kwargs["lift_bed_route"] = lift_bed_route
                            elif smartoffice_route is not None:
                                connection_kwargs["smartoffice_route"] = smartoffice_route
                            if self._bed_type in STRICT_IFLEX_RECEIVER_TYPES:
                                address = self._address.upper()
                                confirmation_key = IFLEX_RECEIVER_KEYS[self._bed_type]
                                if (
                                    self.entry.data.get(confirmation_key) != address
                                    or device.address.upper() != address
                                ):
                                    raise BedNotConnectedError(confirmation_key)
                                await async_import_modules(self.hass, "beds.rize_contempo_iii")
                                from .beds.rize_contempo_iii import require_receiver

                                require_receiver(
                                    self.hass, self._address, bed_type=self._bed_type, source=device_source,
                                )
                                if self._bed_type == BED_TYPE_M_FIRM_900:
                                    if device_source is None:
                                        raise BedNotConnectedError(confirmation_key)
                                    await async_import_modules(self.hass, "beds.m_firm_900")
                                    from .beds.m_firm_900 import MFirm900BleakClient

                                    connection_client = MFirm900BleakClient
                                    connection_kwargs = {"hass": self.hass, "source": device_source}
                            if receiver is not None:
                                receiver.require_confirmation(
                                    receiver.is_confirmed(self.entry.data, self._address),
                                )
                                receiver.require_candidate(self.hass, self._address)
                                if (
                                    receiver.strict_path
                                    and device.address.upper() != self._address.upper()
                                ):
                                    raise BedNotConnectedError
                            if self._bed_type == BED_TYPE_QMS_TRIMIX:
                                await async_import_modules(self.hass, "beds.qms_trimix")
                                from .beds.qms_trimix import require_selection

                                require_selection(self.entry.data, self._address)
                                if device.address.casefold() != self._address.casefold():
                                    raise BedNotConnectedError("qms_trimix_receiver")
                            if self._bed_type == BED_TYPE_COMFORTBASE_ORE:
                                await async_import_modules(self.hass, "beds.hestia.comfortbase_ore")
                                from .beds.hestia.comfortbase_ore import (
                                    require_peer,
                                    require_selection,
                                )

                                require_selection(self.entry.data, self._address)
                                require_peer(self._address, device.address)
                            if self._bed_type == BED_TYPE_MATTRESS1ST:
                                await async_import_modules(self.hass, "beds.reverie.mattress1st")
                                from .beds.reverie import mattress1st

                                mattress1st.require_confirmation(self.entry.data, self._address)
                                mattress1st.require_name(self.hass, self._address, adapter_result.source)
                                if device.address.upper() != self._address.upper():
                                    raise BedNotConnectedError(mattress1st.RECEIVER_ERROR)
                            if self._bed_type == BED_TYPE_ORTHO_TITAN_10 and (
                                device.address.casefold() != self._address.casefold()
                            ):
                                raise BedNotConnectedError("ortho_titan_10_address")
                            self._client = await self._async_establish_connection(
                                connection_client,
                                device,
                                self._name,
                                max_attempts=1,
                                timeout=(
                                    5.0 if self.entry.data.get(CONF_VIBRADORM_APP_PROFILE) in VIBRADORM_NORDIC_APPS
                                    and not self._ble_bond_established else self._connection_timeout
                                ),
                                ble_device_callback=ble_device_callback,
                                pair=use_pairing and not pair_after_service_discovery,
                                use_services_cache=not disable_cache,
                                **connection_options,
                                **tba5_options,
                                **connection_kwargs,
                            )
                        if lift_bed_route is not None:
                            lift_bed_route.require_connected(self._client)
                        if self._bed_type == BED_TYPE_QMS_TRIMIX and (
                            self._client.address.casefold() != self._address.casefold()
                        ):
                            raise BedNotConnectedError("qms_trimix_receiver")
                        if self._bed_type == BED_TYPE_COMFORTBASE_ORE and (
                            self._client.address.casefold() != self._address.casefold()
                        ):
                            raise BedNotConnectedError("comfortbase_ore_peer")
                        if self._bed_type == BED_TYPE_JD_JINGZAO and (
                            self._client.address.casefold() != self._address.casefold()
                        ):
                            raise BedNotConnectedError("jd_jingzao_address")
                        if self._bed_type == BED_TYPE_RIZE_AVIADA and (
                            self._client.address.upper() != self._address.upper()
                        ):
                            raise BedNotConnectedError("rize_aviada_receiver")
                        if self._bed_type == BED_TYPE_ORTHO_TITAN_10 and (
                            self._client.address.casefold() != self._address.casefold()
                        ):
                            raise BedNotConnectedError("ortho_titan_10_address")
                        if receiver is not None:
                            receiver.require_peer(self._client, self._address)
                            if receiver.strict_path:
                                receiver.require_route(self._client, adapter_result.source)
                        if self._bed_type == BED_TYPE_MATTRESS1ST:
                            from .beds.reverie.mattress1st import require_selected_route

                            require_selected_route(self._client, adapter_result.source)
                            if not self._client.is_connected or self._client.address.upper() != self._address.upper():
                                raise BedNotConnectedError("mattress1st_receiver")
                            await self._async_refresh_proxy_gatt_client(
                                device, ble_device_callback, adapter_result.source,
                            )
                        if a8rm_app is not None:
                            if self._client.address.upper() != self._address.upper():
                                raise BedNotConnectedError(a8rm_app.receiver_error)
                            try:
                                await self._async_refresh_proxy_gatt_client(device, ble_device_callback)
                            except ConnectionError as err:
                                raise BedNotConnectedError(a8rm_app.gatt_error) from err
                        elif app_checks_gatt or self._bed_type in (
                            BED_TYPE_QMS_TRIMIX, BED_TYPE_AEROFLEX_BED, BED_TYPE_ADJUSTABLE_LIFT_BED,
                            BED_TYPE_AMINACH_CONTROL, BED_TYPE_AXIS, BED_TYPE_BEYOSA, BED_TYPE_CHEERS_SMART_BUTLER,
                            BED_TYPE_COMFORTBASE_ORE, BED_TYPE_DANDY_HOME, BED_TYPE_DEWERT_SMART_REMOTE,
                            BED_TYPE_DUNLOPILLO_OFFLINE, BED_TYPE_DUROFLEX_WAVE, BED_TYPE_EASY_REST,
                            BED_TYPE_EMONS, *OKIN_KEY_REMOTE_BED_TYPES, *JIECANG_MOTION_APPS,
                            BED_TYPE_HASTENS, BED_TYPE_HILDING_ANDERS, BED_TYPE_JD_JINGZAO, BED_TYPE_LATTOFLEX,
                            *LOWRIDER_CODEC_BED_TYPES, BED_TYPE_LUNA, *MOTECK_ADAPTER_BED_TYPES, BED_TYPE_MPE_V2, *OKIN_LEGACY_REMOTE_BED_TYPES,
                            BED_TYPE_MORPHEUS, BED_TYPE_OKIN_REMOTE_BTS, BED_TYPE_ORTHO_TITAN_10, BED_TYPE_RIZE_AVIADA,
                            BED_TYPE_SMARTLIFE, BED_TYPE_SMART_AIR_BED, BED_TYPE_SMART_MATTRESS_PRO, *PV20_BED_TYPES, BED_TYPE_SOFTIDE_335, BED_TYPE_STAREEP, BED_TYPE_TSI_RFP, BED_TYPE_VISPRING, BED_TYPE_NEUMA, BED_TYPE_ZINUS,
                            *IFLEX_RECEIVER_KEYS,
                            *QUALIFIED_KEESON_RECEIVERS,
                            *OKIN_GATEWAY_APP_TYPES,
                        ):
                            try:
                                await self._async_refresh_proxy_gatt_client(
                                    device, ble_device_callback, adapter_result.source,
                                    power_bob_route=power_bob_route,
                                    softide_335_route=softide_335_route,
                                    lift_bed_route=lift_bed_route,
                                )
                            except BedNotConnectedError as err:
                                if softide_335_route is not None:
                                    # A refresh must still belong to the scanner
                                    # that admitted this request.
                                    self._last_bed_admission_error = err
                                raise
                        if receiver is not None:
                            receiver.require_peer(self._client, self._address)
                        attempt_details["link_up"] = True
                        self._start_furnimove_bond_request(device)
                        if self._bed_type == BED_TYPE_VIBRADORM_APP:
                            # Pairing must use the path actually selected by HA,
                            # including a reroute away from the planned scanner.
                            actual_source = client_source(self._client) or "unknown"
                            self._connection_path = async_path_for_source(self.hass, actual_source)
                            self._last_bond_evidence = None
                        # LP Control and Sleep Number request the bond after the
                        # unbonded GATT link has reported SERVICES_DISCOVERED.
                        # establish_connection() returns after Bleak has loaded
                        # the service collection, so pairing here preserves that
                        # proven application ordering on BlueZ as well.
                        bond_created = True
                        if pair_after_service_discovery or self._bed_type == BED_TYPE_VIBRADORM_APP:
                            _LOGGER.info(
                                "Connected to %s and discovered services; "
                                "creating the BLE bond now",
                                self._address,
                            )
                            if self._bed_type == BED_TYPE_VIBRADORM_APP:
                                bond_created = await self._async_pair_on_live_link(
                                    pairing_details, onboarding_deadline=onboarding_deadline
                                )
                            else:
                                bond_created = await self._async_pair_on_live_link(pairing_details)
                            if self.entry.data.get(CONF_VIBRADORM_APP_PROFILE) in VIBRADORM_NORDIC_APPS:
                                if not bond_created:
                                    raise ConnectionError("This app requires verified native bond/address proof before control")
                                if (
                                    pairing_details.get("vmat_setup_started")
                                    or pairing_details.get("froli_setup_started")
                                ):
                                    # Setup closes its link. Start a distinct ordinary
                                    # control session and verify the route actually used.
                                    self._client = await self._async_establish_connection(
                                        BleakClient, device, self._name,
                                        max_attempts=1, timeout=10.0,
                                        ble_device_callback=ble_device_callback,
                                        use_services_cache=False,
                                    )
                                    actual_source = client_source(self._client) or "unknown"
                                    self._connection_path = async_path_for_source(self.hass, actual_source)
                                    if not await self._async_observe_native_bond(pairing_details):
                                        raise ConnectionError("VMAT control link has no verified native bond/address proof")
                        # If we get here with pairing enabled, mark it as supported
                        if self._bed_type == BED_TYPE_VIBRADORM_APP:
                            pairing_details["adapter_pairing_supported"] = self._pairing_supported
                            pairing_details["connection_result"] = pairing_details["native_pairing"]
                        elif use_pairing and bond_created:
                            self._pairing_supported = True
                            if self._bed_type not in (
                                BED_TYPE_SLEEP_NUMBER,
                                BED_TYPE_VIBRADORM_APP,
                            ):
                                self._mark_ble_bond_established()
                            pairing_details["adapter_pairing_supported"] = True
                            pairing_details["connection_result"] = "pairing_connection_succeeded"
                            live_link_bonded = (
                                pair_after_service_discovery
                                and self._bed_type != BED_TYPE_SLEEP_NUMBER
                            )
                            if live_link_bonded:
                                # An earlier session's auth failure is retired;
                                # the probe below records any fresh one.
                                self._last_bond_evidence = None
                        elif use_pairing:
                            # Advisory bond failed; the link is up and stays up.
                            # _async_pair_on_live_link already recorded whether
                            # the backend supports pairing at all.
                            pairing_details["connection_result"] = (
                                "advisory_bond_failed_link_retained"
                            )
                        else:
                            pairing_details["connection_result"] = "connected_without_pairing"
                    except (NotImplementedError, TypeError) as pair_err:
                        # NotImplementedError: ESPHome < 2024.3.0 doesn't support pairing
                        # TypeError: older bleak-retry-connector doesn't have pair kwarg
                        if use_pairing:
                            # A post-discovery pair() failure leaves a live
                            # unbonded client, unlike a failed pair=True connect.
                            # Release it before the compatibility retry.
                            if self._client is not None:
                                client = self._client
                                if self.entry.data.get(CONF_VIBRADORM_APP_PROFILE) in VIBRADORM_NORDIC_APPS:
                                    await self._async_cleanup_failed_connection()
                                    if client.is_connected:
                                        raise ConnectionError("The previous setup link is still connected") from pair_err
                                else:
                                    self._intentional_disconnect = True
                                    try:
                                        with contextlib.suppress(Exception):
                                            await client.disconnect()
                                    finally:
                                        self._client = None
                                        self._link_ready = False
                                        self._intentional_disconnect = False
                            _LOGGER.warning(
                                "Pairing not supported by Bluetooth adapter: %s. "
                                "If using ESPHome proxy, update to ESPHome >= 2024.3.0. "
                                "Retrying connection without pairing...",
                                pair_err,
                            )
                            # Remember that pairing isn't supported to avoid repeated warnings
                            self._pairing_supported = False
                            pairing_details["adapter_pairing_supported"] = False
                            pairing_details["connection_result"] = (
                                "pairing_unsupported_retry_without_pairing"
                            )
                            pairing_details["error"] = str(pair_err)
                            pairing_details["error_type"] = type(pair_err).__name__
                            # Retry without pairing but still disable cache since
                            # this bed type requires pairing and may have stale data
                            self._client = await self._async_establish_connection(
                                BleakClient,
                                device,
                                self._name,
                                max_attempts=1,
                                timeout=self._connection_timeout,
                                ble_device_callback=ble_device_callback,
                                use_services_cache=False,
                            )
                            pairing_details["connection_result"] = (
                                "pairing_unsupported_connected_without_pairing"
                            )
                            # The link that actually came up did not pair, so the
                            # bond probe must judge it as unpaired. Leaving the
                            # planned value here would stop the unreliable-marker
                            # latch from ever releasing on adapters that lack
                            # pair= support (ESPHome < 2024.3.0).
                            self._attempt_used_pairing = False
                            if (
                                self._bed_type == BED_TYPE_VIBRADORM_APP
                                and self.entry.data.get(CONF_VIBRADORM_APP_PROFILE) in VIBRADORM_NORDIC_APPS
                            ):
                                actual_source = client_source(self._client) or "unknown"
                                self._connection_path = async_path_for_source(self.hass, actual_source)
                                # Compatibility changes how we connect, never
                                # the proof required before control startup.
                                if not await self._async_observe_native_bond(pairing_details):
                                    raise ConnectionError("This app requires verified native bond/address proof before control") from pair_err
                        else:
                            raise
                    except (BleakError, TimeoutError, OSError) as pair_err:
                        pairlink_transport_failed = self._client is None or not self._client.is_connected
                        # If pairing was requested and the connection failed,
                        # a BLE bond may already exist from a previous session;
                        # re-pairing on top of an existing bond causes auth
                        # failures on some ESP-IDF stacks and leaves the ESPHome
                        # proxy connection stuck.  Skip pair=True on the *next*
                        # attempt only (transient, in-memory) so the outer retry
                        # loop can reconnect — but do NOT persist a bond marker,
                        # since the failure may simply mean the base was not in
                        # its pairing window.  The post-connect bond probe
                        # (_async_verify_bonded) then confirms whether the link
                        # is really bonded and re-pairs if not.
                        if use_pairing:
                            _LOGGER.warning(
                                "Connection with pairing failed for %s: %s. "
                                "Next attempt will connect without re-pairing; "
                                "bond state will be verified after connecting.",
                                self._name,
                                pair_err,
                            )
                            self._pairing_supported = True
                            self._skip_pair_next_attempt = True
                            pairing_details["adapter_pairing_supported"] = True
                            pairing_details["connection_result"] = "pairing_connection_failed"
                            pairing_details["error"] = str(pair_err)
                            pairing_details["error_type"] = type(pair_err).__name__
                            raise
                        raise
                except BaseException:
                    if (
                        self._bed_type == BED_TYPE_VIBRADORM_APP
                        and self.entry.data.get(CONF_VIBRADORM_APP_PROFILE) in VIBRADORM_NORDIC_APPS
                        and self._client is not None
                    ):
                        # Retain before releasing the lock, including cancellation.
                        self._retain_unready_app_client(self._client)
                    raise
                finally:
                    connect_lock.release()
                    if not keep_connecting_through_startup:
                        self._connecting = False
                    # Don't notify here - the connect success/failure paths will notify

                # Determine which adapter was actually used for connection.
                # Recorded here, immediately after the connect, because bond
                # verification runs before controller startup and must be able
                # to attribute a failure to the transport that carried it.
                actual_adapter = client_source(self._client) or "unknown"

                # Track successful connection for diagnostics (issue #168)
                guarded_session = self._bed_type in (BED_TYPE_RIZE_AVIADA, *IFLEX_RECEIVER_KEYS)
                if not guarded_session:
                    self._connection_success_count += 1
                self._actual_adapter = actual_adapter
                self._connection_path = async_path_for_source(self.hass, actual_adapter)
                self._last_connection_error = None
                self._last_connection_error_type = None
                self._last_bed_admission_error = None
                attempt_details["actual_source"] = actual_adapter

                connect_elapsed = time.monotonic() - connect_start
                total_elapsed = time.monotonic() - attempt_start
                attempt_details["connect_elapsed_seconds"] = round(connect_elapsed, 3)
                attempt_details["total_elapsed_seconds"] = round(total_elapsed, 3)
                attempt_details["result"] = "connected"
                connect_log(
                    "Connected to %s in %.1fs (GATT: %.1fs) via adapter: %s",
                    self._address,
                    total_elapsed,
                    connect_elapsed,
                    actual_adapter,
                )

                if self._preferred_adapter and self._preferred_adapter != ADAPTER_AUTO:
                    if actual_adapter == self._preferred_adapter:
                        _LOGGER.debug(
                            "Connection using preferred adapter: %s",
                            self._preferred_adapter,
                        )
                    elif actual_adapter != "unknown":
                        _LOGGER.debug(
                            "Connected via %s instead of preferred adapter %s",
                            actual_adapter,
                            self._preferred_adapter,
                        )

                # Small delay to let connection stabilize before operations.
                # Sleep Number MCR/Fuzion and Jensen beds disconnect quickly
                # if there is idle time after connect, so skip the delay for
                # bed types that need the notification channel established
                # immediately.
                if self._bed_type not in {
                    BED_TYPE_SLEEP_NUMBER_MCR,
                    BED_TYPE_SLEEP_NUMBER,
                    BED_TYPE_JENSEN,
                    BED_TYPE_SLEEPYS_ELITE_APP,
                    # Its clock is written immediately after role verification.
                    *QUALIFIED_KEESON_RECEIVERS,
                    BED_TYPE_VIBRADORM_APP,
                }:
                    await asyncio.sleep(self._post_connect_delay)

                # The bed may disconnect during the stabilisation delay
                # (the _on_disconnect callback clears self._client).
                if self._client is None or not self._client.is_connected:
                    _LOGGER.debug(
                        "Connection to %s dropped during post-connect stabilisation",
                        self._address,
                    )
                    self._connecting = False
                    self._last_connection_error = "Connection dropped during post-connect stabilisation"
                    self._connection_attempt_details.append(attempt_details)
                    continue

                # Avoid reading mtu_size unless debug logging is enabled,
                # as the BlueZ backend may emit a warning when accessed.
                if _LOGGER.isEnabledFor(logging.DEBUG):
                    _LOGGER.debug(
                        "BleakClient connected: is_connected=%s, mtu_size=%s",
                        self._client.is_connected,
                        getattr(self._client, "mtu_size", "N/A"),
                    )

                # Discover services and log hierarchy
                attempt_details["service_discovery"]["attempted"] = True
                service_discovery_success = await discover_services(self._client, self._address)
                attempt_details["service_discovery"]["success"] = service_discovery_success
                if a8rm_app is not None and not service_discovery_success:
                    raise BedNotConnectedError(a8rm_app.gatt_error)
                attempt_details["service_discovery"]["service_count"] = (
                    len(list(self._client.services)) if self._client.services else 0
                )

                # Validate expected services are present (for beds requiring pairing)
                if bed_requires_pairing and self._client.services:
                    discovered_uuids = {svc.uuid.lower() for svc in self._client.services}
                    _LOGGER.debug(
                        "Discovered service UUIDs for %s: %s",
                        self._name,
                        sorted(discovered_uuids),
                    )

                    # Get expected service UUID for this bed type
                    expected_service = OKIMAT_SERVICE_UUID.lower()
                    if (
                        self._bed_type
                        in (BED_TYPE_OKIN_UUID, BED_TYPE_LEGGETT_OKIN)
                        and expected_service not in discovered_uuids
                    ):
                        _LOGGER.warning(
                            "Expected OKIN service UUID %s not found in discovered "
                            "services for %s. This usually means pairing/bonding failed. "
                            "Discovered services: %s. Try removing and re-adding the "
                            "device with 'Pair Now' option.",
                            expected_service,
                            self._name,
                            sorted(discovered_uuids),
                        )

                # Actively verify the encrypted link is bonded for beds that
                # require pairing. A connection — even establish_connection with
                # pair=True — can succeed while the link is still unbonded: every
                # encrypted characteristic then fails with GATT error=5. Skip the
                # delay-sensitive bed types whose protocol handshake must run
                # first (Sleep Number, Jensen).
                if (
                    bed_requires_pairing
                    and self._client is not None
                    and self._client.services
                    and self._bed_type
                    not in (
                        BED_TYPE_SLEEP_NUMBER,
                        BED_TYPE_SLEEP_NUMBER_MCR,
                        BED_TYPE_JENSEN,
                        BED_TYPE_VIBRADORM_APP,
                    )
                    and not uses_route_native_bond(self._bed_type, self._protocol_variant)
                    and not await self._async_verify_bonded(
                        attempt_details, defer_pairing_issue=True
                    )
                ):
                    # _async_verify_bonded cleared the bond marker and
                    # disconnected. Retry before raising a repair; the next attempt
                    # requests pair=True again (the skip flag was consumed).
                    _LOGGER.warning(
                        "Bed %s connected but the BLE link is not bonded; retrying with pairing.",
                        self._address,
                    )
                    self._connecting = False
                    self._connection_attempt_details.append(attempt_details)
                    continue

                if live_link_bonded and (
                    self._last_bond_evidence is None
                    or self._last_bond_evidence.status is not BondVerificationStatus.AUTH_FAILED
                ):
                    # The bed accepted an explicit bond on this link and the
                    # probe saw no authentication failure: the same proof the
                    # pairing repair accepts. Without this, a bed whose probe is
                    # always inconclusive (LP Gen2 has no DIS) would keep an
                    # earlier session's repair open while working (issue #709).
                    await delete_pairing_required_issue(self.hass, self._address)

                # Some beds (Sleep Number MCR/Fuzion, Jensen) disconnect if
                # there is too much delay between the BLE connection and the
                # protocol handshake.  For those bed types we defer the
                # Device Information Service reads until after the
                # notification channel and handshake are established.
                _defer_device_info = self._bed_type in {
                    BED_TYPE_SLEEP_NUMBER_MCR,
                    BED_TYPE_SLEEP_NUMBER,
                    BED_TYPE_JENSEN,
                    BED_TYPE_SLEEPYS_ELITE_APP,
                }

                ble_manufacturer: str | None = None
                ble_model: str | None = None

                if (
                    not _defer_device_info
                    and not bed_traits(self._bed_type, self._protocol_variant).owns_device_info_reads
                    and self._bed_type not in {
                        BED_TYPE_VIBRADORM_APP,
                        BED_TYPE_VMATBASIC,
                        BED_TYPE_LIMOSS_REMOTE,
                        # Its controller performs the app's single raw 2A29 read.
                        BED_TYPE_ADJUSTABLE_LUMBAR,
                        # FurniMove owns its staggered reads after subscriptions.
                        BED_TYPE_FURNIMOVE,
                    }
                ):
                    if self._device_info_read_done:
                        ble_manufacturer = self._ble_manufacturer
                        ble_model = self._ble_model
                        _LOGGER.debug(
                            "Reusing cached device info for %s (manufacturer=%s, model=%s)",
                            self._address,
                            ble_manufacturer,
                            ble_model,
                        )
                    else:
                        ble_manufacturer, ble_model = await read_ble_device_info(
                            self._client, self._address
                        )
                        self._store_ble_device_info(ble_manufacturer, ble_model)

                # The awaited bond probe and device-info reads can lose the link,
                # and _on_disconnect then clears the client used below.
                if self._client is None or not self._client.is_connected:
                    self._record_dropped_connection(
                        "post-connect setup", attempt_details, attempt_start
                    )
                    continue

                previous_bed_type = self._bed_type
                observed_device_name = self._observed_ble_device_name or device.name
                corrected_bed_type = refine_malouf_protocol_from_gatt(
                    self._bed_type,
                    self._client.services,
                )
                corrected_bed_type = refine_okin_shared_uuid_protocol_from_gatt(
                    corrected_bed_type,
                    self._client.services,
                    self._protocol_variant,
                    ble_model,
                    observed_device_name,
                )
                corrected_bed_type = refine_dewertokin_star_protocol_from_name(
                    corrected_bed_type,
                    observed_device_name,
                )
                corrected_bed_type = refine_nordic_uart_protocol_from_device_info(
                    corrected_bed_type,
                    observed_device_name,
                    ble_manufacturer,
                    ble_model,
                )
                corrected_bed_type = refine_qrrm_protocol_from_device_info(
                    corrected_bed_type,
                    observed_device_name,
                    ble_model,
                )
                corrected_bed_type = refine_dot_receiver_from_gatt(
                    corrected_bed_type,
                    self._client.services,
                )
                bed_type_corrected = self._apply_runtime_bed_type_correction(corrected_bed_type)
                if (
                    bed_type_corrected
                    and not bed_requires_pairing
                    and requires_pairing(self._bed_type, self._protocol_variant)
                ):
                    _LOGGER.info(
                        "Runtime protocol correction for %s changed %s to pairing-required "
                        "%s; reconnecting so BLE pairing and bond verification run before "
                        "controller startup",
                        self._address,
                        previous_bed_type,
                        self._bed_type,
                    )
                    attempt_details["total_elapsed_seconds"] = round(
                        time.monotonic() - attempt_start, 3
                    )
                    attempt_details["result"] = "retry_with_pairing_after_protocol_correction"
                    self._connection_attempt_details.append(attempt_details)
                    await self._async_disconnect_locked(
                        reason="protocol_correction_requires_pairing"
                    )
                    if not protocol_correction_pairing_retry_reserved:
                        protocol_correction_pairing_retry_reserved = True
                        attempt_limit += 1
                    continue

                manufacturer_data: dict[int, bytes] | None = None
                if self._bed_type == BED_TYPE_AI_MATTRESS:
                    await async_import_modules(self.hass, "beds.ai_mattress.transport")
                    from .beds.ai_mattress.transport import fresh_selection

                    advertisement_local_name, manufacturer_data = fresh_selection(
                        self.hass, self._address, self._client, device.name
                    )
                    advertisement_name = advertisement_local_name
                elif self._bed_type == BED_TYPE_SLEEP_SPA:
                    await async_import_modules(self.hass, "beds.sleep_spa.transport")
                    from .beds.sleep_spa.transport import receiver_advertisement

                    advertisement_local_name, manufacturer_data = receiver_advertisement(
                        self.hass, self._address,
                    )
                    advertisement_name = advertisement_local_name
                elif self._bed_type == BED_TYPE_HARLEQUIN:
                    harlequin_advertisement = harlequin_receiver_advertisement(
                        self.hass, self._address, self._protocol_variant,
                    )
                    if harlequin_advertisement is None:
                        raise BedNotConnectedError("harlequin_receiver_mismatch")
                    advertisement_local_name, manufacturer_data = harlequin_advertisement
                    advertisement_name = advertisement_local_name
                elif self._bed_type in YZM_BED_TYPES:
                    # The YZM P1 builder inspects both scanner caches directly.
                    advertisement_name = None
                    advertisement_local_name = None
                else:
                    connectable_advertisement = bluetooth.async_last_service_info(
                        self.hass,
                        self._address,
                        connectable=True,
                    )
                    advertisement = connectable_advertisement
                    if advertisement is None or not advertisement.manufacturer_data:
                        # Proxies can misclassify an otherwise connectable receiver.
                        advertisement = bluetooth.async_last_service_info(
                            self.hass, self._address, connectable=False,
                        )
                    advertisement_name = advertisement.name if advertisement is not None else None
                    if self._bed_type == BED_TYPE_ERGO_WELLNESS:
                        advertisement_local_name = async_last_advertised_local_name(
                            self.hass, self._address
                        )
                    else:
                        advertisement_local_name = advertised_local_name(connectable_advertisement)
                        if not advertisement_local_name and advertisement is not connectable_advertisement:
                            advertisement_local_name = advertised_local_name(advertisement)
                    if advertisement and advertisement.manufacturer_data:
                        manufacturer_data = dict(advertisement.manufacturer_data)
                if manufacturer_data:
                    _LOGGER.debug(
                        "Using manufacturer data keys for controller creation: %s",
                        sorted(public_manufacturer_data(manufacturer_data)),
                    )

                # Decided before the new controller exists, so its own startup
                # commands cannot make a recovery's link look like a command's.
                # One recovery per window: if this link drops too, the next
                # command reconnects.
                self._link_from_recovery = (
                    self._recovery_generation is not None
                    and self._recovery_generation == self._command_link_generation
                )

                # Create the controller
                _LOGGER.debug("Creating %s controller...", self._bed_type)
                self._controller = await create_controller(
                    coordinator=self,
                    bed_type=self._bed_type,
                    protocol_variant=self._protocol_variant,
                    client=self._client,
                    device_name=device.name,
                    ble_manufacturer=ble_manufacturer,
                    ble_model=ble_model,
                    manufacturer_data=manufacturer_data,
                    advertisement_name=advertisement_name,
                    advertisement_local_name=advertisement_local_name,
                )
                if self._bed_type == BED_TYPE_SLEEPYS_BOX25:
                    dialect = type(self._controller)
                    if self._box25_dialect not in (None, dialect):
                        self._pending_capability_reload = True
                    self._box25_dialect = dialect
                await self._async_restore_app_state(self._controller)
                await self._controller.async_discover_capabilities()
                self._controller_state_refresh_retry_count = 0
                self._controller_state_refresh_completed = False
                # Position values retained across disconnects are last-known
                # state only. Give this controller session its own generation so
                # reconnect hydration and seeks can distinguish fresh feedback
                # from cached values.
                self._position_connection_generation += 1
                self._connection_creator_task = asyncio.current_task()
                controller_session_generation = self._position_connection_generation
                # Remember the resolved persistence so reconnect/idle decisions are
                # correct even after _on_disconnect clears the controller.
                self._cache_persistent_connection_policy()
                _LOGGER.debug("Controller created successfully")

                controller = self._controller
                session = _ConnectSession(
                    self, self._client, attempt_details, controller_session_generation
                )
                await controller.async_on_connect(session)

                # Startup discovery can change which work is safe to schedule.
                # In particular, an Octo Smart Control session that did not
                # complete must not leave capability-driven polling behind.
                self._refresh_passive_position_reconciliation_schedule()
                self._refresh_diagnostic_polling_schedule()

                # Beds with connect-time feature discovery/state hydration.
                await controller.async_after_connect(session)

                # Read deferred BLE Device Information now that the
                # notification channel and protocol handshake are done.
                if (
                    _defer_device_info
                    and self._client is not None
                    and self._client.is_connected
                    and not await controller.async_read_device_info(session)
                ):
                    if self._device_info_read_done:
                        ble_manufacturer = self._ble_manufacturer
                        ble_model = self._ble_model
                        _LOGGER.debug(
                            "Reusing cached device info for %s (manufacturer=%s, model=%s)",
                            self._address,
                            ble_manufacturer,
                            ble_model,
                        )
                    else:
                        ble_manufacturer, ble_model = await read_ble_device_info(
                            self._client, self._address
                        )
                        self._store_ble_device_info(ble_manufacturer, ble_model)

                if (
                    not controller.reads_light_state_on_connect
                    and self._should_refresh_readable_light_state(force=True)
                ):
                    await self._async_refresh_readable_light_state()

                if self._client is None or not self._client.is_connected:
                    self._record_dropped_connection(
                        "controller startup", attempt_details, attempt_start
                    )
                    continue

                if self._bed_type == BED_TYPE_HARLEQUIN and harlequin_receiver_advertisement(
                    self.hass, self._address, self._protocol_variant,
                ) is None:
                    raise BedNotConnectedError("harlequin_receiver_mismatch")

                # Startup reads can settle persistence (FurniMove's receiver model).
                self._cache_persistent_connection_policy()

                if reset_timer:
                    self._reset_disconnect_timer()

                # Store connection metadata for binary sensor
                self._connecting = False
                self._last_connected = datetime.now(UTC)
                self._connection_source = actual_adapter
                self._connection_path = async_path_for_source(
                    self.hass, actual_adapter, rssi=adapter_result.rssi
                )
                self._connection_rssi = adapter_result.rssi
                self._notify_connection_state_change(True)
                self._connection_attempt_details.append(attempt_details)

                # Background, and only for axes still unknown: a bed that could
                # not answer at setup gets another chance on every connect
                # instead of staying "unknown" until the user moves it.
                self._schedule_position_hydration()

                if not bed_requires_pairing and controller.startup_verifies_control_access and self._has_unresolved_auth_failure():
                    # Controller startup ran on this unpaired link, so the GATT
                    # access that failed earlier works and its repair is resolved.
                    self._last_bond_evidence = None
                await self.async_clear_obsolete_pairing_state()

                # Ready for commands: the next outage warns again.
                domain_registry(self.hass, _REPORTED_OUTAGES, set).discard(
                    (self.entry.entry_id, self._address)
                )
                self._recovery_retry_delay = self._auto_reconnect_delay()
                self._retained_session_client = None
                self._link_ready = True
                if guarded_session:
                    self._connection_success_count += 1
                if self._reconciles_live_entities():
                    self._schedule_pending_capability_reload()
                return True

            except asyncio.CancelledError:
                # The transport releases its own slot wait, but a cancellation
                # after establish_connection returned leaves our client and any
                # startup subscriptions/tasks owned by this coordinator.
                self._connecting = False
                self._last_disconnect_reason = "connect_cancelled"
                startup_controller = self._controller
                try:
                    await self._async_cancel_position_hydration()
                    # A cancelled startup can abandon an ESPHome write waiter.
                    # Preserve its fence for the next explicit recovery attempt.
                    if not connect_lock.proxy_disconnect_pending:
                        if connect_lock.retained_setup_client is self._client:
                            await self._async_disconnect_locked("connect_cancelled")
                        else:
                            async with connect_lock:
                                await self._async_disconnect_locked("connect_cancelled")
                except Exception:
                    _LOGGER.exception(
                        "Cleanup after cancelled connection to %s failed", self._address
                    )
                finally:
                    # Transport failure or another cancellation cannot commit startup.
                    if self._controller is startup_controller:
                        self._controller = None
                        self._link_ready = False
                        self._retained_session_client = None
                        if startup_controller is not None:
                            startup_controller.on_disconnect()
                    self._notify_connection_state_change(self.is_connected)
                raise
            except (BleakError, TimeoutError, OSError) as err:
                if isinstance(err, BleakError) and _is_ble_authentication_error(err):
                    # Authentication can first fail during controller startup,
                    # after a slow DIS probe was treated as inconclusive. Clear
                    # the stale marker here so the next retry requests pairing.
                    # Keep this best-effort: the handler usually disconnects the
                    # client, and disconnect cleanup can itself raise. Letting
                    # that escape would replace the original authentication error
                    # and abort the remaining retries. CancelledError is a
                    # BaseException, so cancellation still propagates.
                    try:
                        await self._async_handle_ble_authentication_error(
                            err,
                            holding_lock=True,
                            attempt_details=attempt_details,
                            defer_pairing_issue=True,
                        )
                    except Exception:
                        _LOGGER.debug(
                            "Authentication recovery cleanup failed for %s",
                            self._address,
                            exc_info=True,
                        )
                    if grants_one_connection_per_pairing_window(
                        self._bed_type, self._protocol_variant
                    ):
                        # Startup already failed, so the handler released the
                        # link (retain_link is False here): a link with no
                        # controller cannot drive the bed and would only block
                        # the physical remote. Retrying cannot recover either,
                        # because the box will not grant a second connection
                        # until it is power-cycled. Stop instead of burning the
                        # remaining attempts; the connect wrapper then raises
                        # the repair telling the user to re-pair.
                        _LOGGER.warning(
                            "Authentication failed for %s during startup. This "
                            "bed grants one connection per pairing window, so "
                            "further retries cannot succeed until it is "
                            "power-cycled; stopping reconnect attempts.",
                            self._address,
                        )
                        await self._async_cleanup_failed_connection()
                        self._connecting = False
                        attempt_details["total_elapsed_seconds"] = round(
                            time.monotonic() - attempt_start, 3
                        )
                        attempt_details["result"] = "failed"
                        attempt_details["error"] = str(err)
                        attempt_details["error_type"] = type(err).__name__
                        attempt_details["error_category"] = "AUTHENTICATION"
                        self._last_connection_error = str(err)
                        self._last_connection_error_type = type(err).__name__
                        self._connection_attempt_details.append(attempt_details)
                        break
                attempt_elapsed = time.monotonic() - attempt_start
                attempt_details["total_elapsed_seconds"] = round(attempt_elapsed, 3)
                attempt_details["result"] = "failed"
                attempt_details["error"] = str(err)
                attempt_details["error_type"] = type(err).__name__
                err_str = str(err).lower()
                # Categorize the error for clearer diagnostics
                if isinstance(err, BedGattAccessDeniedError) or _is_ble_authentication_error(err):
                    error_category = "AUTHENTICATION"
                elif isinstance(err, TimeoutError) or "timeout" in err_str:
                    error_category = "CONNECTION TIMEOUT"
                elif "refused" in err_str or "rejected" in err_str:
                    error_category = "CONNECTION REFUSED (another device may be connected)"
                else:
                    error_category = "BLE ERROR"
                attempt_details["error_category"] = error_category
                # A receiver that is visible but times out or aborts the connect
                # is stalling. "Not found" and refusals (another device holds the
                # link) are not stalls.
                if error_category == "CONNECTION TIMEOUT" or "abort" in err_str:
                    self._reconnect_stalled = True

                # Detect connection slot exhaustion and exclude the adapter
                # on subsequent retries so we try an alternative (issue #152).
                # HA's no-backend error words an unreachable receiver like a
                # full adapter. One no connectable scanner sees is unreachable (#1182).
                if isinstance(err, SmartOfficeSlotUnavailable):
                    exhausted_adapters.add(err.source)
                    skip_retry_delay = True
                elif (
                    "no backend with an available connection slot" in err_str
                    and not seen_by_connectable_scanner(self.hass, self._address)
                ):
                    attempt_details["no_connectable_scanner"] = True
                elif "connection slot" in err_str and adapter_result is not None:
                    failed_source = attempt_details.get("actual_source") or adapter_result.source
                    if isinstance(failed_source, str) and failed_source:
                        exhausted_adapters.add(failed_source)
                        _LOGGER.info(
                            "Adapter %s out of connection slots for %s, "
                            "will try alternative adapter on next retry",
                            failed_source,
                            self._address,
                        )

                # Track connection error for diagnostics (issue #168)
                self._connecting = False
                if isinstance(err, BedModelMismatchError) or (self._bed_type in (
                    BED_TYPE_ADJUSTABLE_LIFT_BED,
                    BED_TYPE_DUNLOPILLO_OFFLINE,
                    BED_TYPE_LUFFABENZPRO3,
                    BED_TYPE_OKIN_COWAY,
                    BED_TYPE_MATTRESS1ST,
                    BED_TYPE_TEC_MOON,
                    BED_TYPE_TEMPUR_CHINA,
                    BED_TYPE_EMMA_MOTION,
                    BED_TYPE_SMATIC,
                    BED_TYPE_MOBE_MOTIONBED,
                ) and isinstance(err, BedNotConnectedError)):
                    self._last_bed_admission_error = err
                self._last_connection_error = str(err)
                self._last_connection_error_type = type(err).__name__

                _LOGGER.debug(
                    "%s to %s after %.1fs (attempt %d/%d): %s",
                    error_category,
                    self._address,
                    attempt_elapsed,
                    attempt_number,
                    attempt_limit,
                    err,
                )
                _LOGGER.debug(
                    "Connection error details - type: %s, args: %s",
                    type(err).__name__,
                    err.args,
                )
                await self._async_cleanup_failed_connection()
                self._connection_attempt_details.append(attempt_details)
                if isinstance(err, (BedGattAccessDeniedError, BedModelMismatchError)) or (
                    self._bed_type == BED_TYPE_SOFTIDE_335 and self._last_bed_admission_error is err
                ):
                    break
                # Delay is handled at the start of the next iteration with progressive backoff
            except Exception as err:
                # Track connection error for diagnostics (issue #168)
                self._connecting = False
                self._last_connection_error = str(err)
                self._last_connection_error_type = type(err).__name__
                attempt_details["total_elapsed_seconds"] = round(
                    time.monotonic() - attempt_start, 3
                )
                attempt_details["result"] = "failed"
                attempt_details["error"] = str(err)
                attempt_details["error_type"] = type(err).__name__
                attempt_details["error_category"] = "UNEXPECTED ERROR"

                _LOGGER.debug(
                    "Unexpected error connecting to %s (attempt %d/%d): %s",
                    self._address,
                    attempt_number,
                    attempt_limit,
                    err,
                )
                _LOGGER.debug(
                    "Exception details - type: %s, args: %s",
                    type(err).__name__,
                    err.args,
                )
                # Log full traceback at debug level
                _LOGGER.debug("Full traceback:\n%s", traceback.format_exc())
                await self._async_cleanup_failed_connection()
                self._connection_attempt_details.append(attempt_details)
                # Delay is handled at the start of the next iteration with progressive backoff
            finally:
                if before_connect_cleanup is not None:
                    with contextlib.suppress(Exception):
                        before_connect_cleanup()
                self._finish_hold_preparation_attempt(failed=not self._link_ready)

        if (
            pairlink_transport_failed
            and self._bed_type == BED_TYPE_REVERIE_PAIRLINK
            and self._pairlink_runtime is not None
        ):
            # HA owns retries. Only an exhausted actual central connect failure
            # projects the source library's status6, never discovery absence.
            self._pairlink_runtime._on_central_library_status(
                6, source_mac=self._address
            )
        reason = connection_reachability(self.hass, self._address)
        if reason and self._connection_attempt_details:
            self._connection_attempt_details[-1]["reachability"] = reason
        total_elapsed = time.monotonic() - overall_start
        # All attempts failed: the bed is unreachable, not idle-disconnected, so
        # ensure the connectivity sensor reports "disconnected" rather than "idle"
        # (issue #385 review). Notify listeners so the sensor/card re-render now —
        # the device-not-found retries don't otherwise emit a state change, so a
        # previously published "idle" would linger until some later event.
        self._last_disconnect_reason = "connect_failed"
        self._notify_connection_state_change(False)
        # Warn once per outage, across setup retries too; repeats while the
        # bed stays unreachable are expected and go to debug.
        reported = domain_registry(self.hass, _REPORTED_OUTAGES, set)
        outage = (self.entry.entry_id, self._address)
        if self.refused_outside_pairing_window:
            advice = (
                "The bed is advertising but did not accept the connection, which usually "
                "means it has not paired with this Bluetooth adapter. It pairs only "
                "during the first 3 minutes after power-on: unplug it for 60 seconds, "
                "plug it back in, then use it within 3 minutes"
            )
        elif self.stalls_on_host_adapter:
            advice = (
                "The bed is advertising with a strong signal but the connection does "
                "not complete. Close any phone app connected to it. If none is, this "
                "Bluetooth adapter may not work with this bed: try an ESPHome "
                "Bluetooth proxy or another adapter near the bed"
            )
        else:
            advice = (
                "Check that the bed has power, close any phone app connected to it, "
                "and check that its Bluetooth adapter or proxy is online"
            )
        _LOGGER.log(
            logging.DEBUG if outage in reported else logging.WARNING,
            "Could not connect to %s after %d attempts (%.1fs, last error: %s). %s%s",
            self._address,
            attempt,
            total_elapsed,
            self._last_connection_error or "not found",
            advice,
            f" (Bluetooth reachability: {reason})" if reason else "",
        )
        reported.add(outage)
        self._schedule_pending_capability_reload()
        return False

    def _begin_hold_preparation_attempt(self: AdjustableBedCoordinator) -> _HoldPreparationAttempt:
        self._finish_hold_preparation_attempt(failed=True)
        attempt = self._hold_preparation_attempt = _HoldPreparationAttempt()
        if (active := self._command_scheduler.active) is not None:
            attempt.bind(active.context)
        return attempt

    def _finish_hold_preparation_attempt(self: AdjustableBedCoordinator, *, failed: bool) -> None:
        attempt, self._hold_preparation_attempt = self._hold_preparation_attempt, None
        if attempt is not None:
            owner, attempt.owner = attempt.owner, None
            if failed and owner is not None:
                owner.invalidate_hold_preparation()

    async def _async_establish_connection(
        self: AdjustableBedCoordinator,
        client_class: type[BleakClient],
        device: BLEDevice,
        name: str,
        **kwargs: Any,
    ) -> BleakClient:
        """Fence an opt-in gesture without changing Bluetooth retry behavior."""
        if self._bed_type == BED_TYPE_JEROME_ADJUSTABLE_BASE:
            # The retry connector passes its own timeout to client.connect().
            # Bound the attempt while letting the backend unwind on cancellation.
            async with asyncio.timeout(self._connection_timeout):
                return await establish_connection(
                    client_class, device, name, disconnected_callback=self._on_disconnect, **kwargs,
                )
        if self._bed_type not in (BED_TYPE_VIBRA_SONIC, BED_TYPE_VIBRASONIC) or client_class is not BleakClient:
            return await establish_connection(
                client_class, device, name, disconnected_callback=self._on_disconnect, **kwargs,
            )

        attempt = self._begin_hold_preparation_attempt()

        def fail(ended: _HoldPreparationAttempt) -> None:
            if self._hold_preparation_attempt is ended:
                self._finish_hold_preparation_attempt(failed=True)

        def disconnected(ended: _HoldPreparationAttempt, client: BleakClient) -> None:
            if ended is not attempt:
                return
            # GATT discovery can drop before the coordinator gets the client.
            fail(ended)
            self._on_disconnect(client)

        @contextlib.contextmanager
        def observe_attempt() -> Generator[Callable[[BleakClient], None]]:
            nonlocal attempt
            if self._hold_preparation_attempt is not attempt:
                attempt = self._begin_hold_preparation_attempt()
            current = attempt
            try:
                yield partial(disconnected, current)
            except (Exception, asyncio.CancelledError):
                # The connector backs off before calling connect() again.
                fail(current)
                raise

        try:
            return await establish_connection(
                _HoldPreparationClient, device, name,
                disconnected_callback=partial(disconnected, attempt), observe_attempt=observe_attempt,
                **kwargs,
            )
        except (Exception, asyncio.CancelledError):
            fail(attempt)
            raise

    def _on_disconnect(self: AdjustableBedCoordinator, client: BleakClient) -> None:
        """Handle disconnection callback."""
        if client is self._vmat_unready_client:
            if client.is_connected:
                return
            self._vmat_unready_client = None
        # Ignore stale disconnect callbacks from old clients
        if client is not self._client:
            _LOGGER.debug(
                "Ignoring stale disconnect callback from old client for %s",
                self._address,
            )
            return
        self._finish_hold_preparation_attempt(failed=True)
        self._connection_creator_task = None
        # Whether the dropped link had finished startup and accepted commands.
        ready, self._link_ready = self._link_ready, False
        self._retained_session_client = None

        if self._furnimove_bond_task is not None:
            if not self._furnimove_bond_task.done() and not self._intentional_disconnect:
                # The link dropped while the request was pending.
                self._furnimove_bond_declined = True
            self._furnimove_bond_task.cancel()

        # Publish the reason before controllers invalidate connection-owned state.
        # An intentional disconnect has already recorded its reason.
        if not self._intentional_disconnect and not self._connecting:
            self._last_disconnect_reason = "unexpected"
        # Invalidate connection-owned work even during Bleak initialization retries.
        controller = self._controller
        if controller is not None:
            controller.on_disconnect()
        # A tracked movement cut off by the link loss has no known stop time.
        notify_position_estimate_connection_lost(self)

        # If we're in the middle of connecting, this is likely bleak's internal retry
        # for le-connection-abort-by-local - don't log warnings or clear references
        if self._connecting:
            _LOGGER.debug(
                "Disconnect callback during connection establishment for %s (bleak internal retry)",
                self._address,
            )
            return

        # A held motion never resumes on a later link: end it and its
        # reservations now. Renewals for the ended generation are refused.
        self._command_scheduler.end_holds(CommandOutcome.DISCONNECTED)

        # Store disconnect timestamp for binary sensor
        self._cancel_diagnostic_polling()
        self._last_disconnected = datetime.now(UTC)

        # Stop keepalive task before clearing controller to prevent task leak
        if controller is not None:
            self._stop_keepalive_task = self.entry.async_create_background_task(
                self.hass,
                controller.stop_keepalive(),
                name=f"adjustable_bed_stop_keepalive_{self._address}",
            )

        # If this was an intentional disconnect (manual or idle timeout), don't auto-reconnect
        if self._intentional_disconnect:
            _LOGGER.debug(
                "Intentional disconnect from %s - skipping auto-reconnect",
                self._address,
            )
            self._client = None
            self._link_ready = False
            self._retained_session_client = None
            self._controller = None
            if self._vmat_unready_client is client:
                self._vmat_unready_client = None
            # Keep _position_data for last known state; entity availability handles offline
            # Flag is reset in _async_connect_locked when reconnecting
            self._notify_connection_state_change(False)
            self._schedule_pending_capability_reload()
            return

        # Many beds drop an idle link by design, and a drop while connecting is
        # part of an outage its summary reports. A drop of a ready link under a
        # running command is worth a warning.
        _LOGGER.log(
            logging.WARNING if ready and self._command_lock.locked() else logging.DEBUG,
            "Disconnected from %s by the bed or adapter. Client details: is_connected=%s, "
            "address=%s",
            self._address,
            getattr(client, "is_connected", "N/A"),
            getattr(client, "address", "N/A"),
        )
        _LOGGER.debug(
            "Disconnect callback triggered - clearing client and controller references for %s",
            self._address,
        )
        self._client = None
        self._link_ready = False
        self._controller = None
        # Keep _position_data for last known state; entity availability handles offline
        self._cancel_disconnect_timer()
        self._notify_connection_state_change(False)
        _LOGGER.debug("Disconnect cleanup complete for %s", self._address)
        self._schedule_pending_capability_reload()

        if not self._auto_reconnect_enabled():
            task = self._reconnect_task
            if task is None or task.done():
                # No recovery owns the link: the next connect opens a full window.
                self._recovered_link_window = False
            _LOGGER.debug(
                "Skipping auto-reconnect timer for %s (persistent connection, "
                "release after each command, or idle window ended); "
                "next command reconnects on demand",
                self._bed_type,
            )
            if self._reconnect_timer is not None:
                self._reconnect_timer.cancel()
                self._reconnect_timer = None
            return

        # Schedule automatic reconnection attempt
        # Cancel any existing reconnect timer first to prevent multiple concurrent reconnects
        if self._reconnect_timer is not None:
            self._reconnect_timer.cancel()
        self._reconnect_timer = self.hass.loop.call_later(
            self._auto_reconnect_delay(),
            self._schedule_auto_reconnect,
        )

    def _schedule_auto_reconnect(self: AdjustableBedCoordinator) -> None:
        """Launch the auto-reconnect task once the reconnect timer fires.

        The task is tied to the config entry so it is tracked by HA and
        cancelled automatically if the entry unloads before it finishes.
        """
        self._reconnect_timer = None
        if self._reconnect_task is not None and not self._reconnect_task.done():
            return
        task = self.entry.async_create_background_task(
            self.hass,
            self._async_auto_reconnect(),
            name=f"adjustable_bed_auto_reconnect_{self._address}",
        )
        self._reconnect_task = task
        task.add_done_callback(self._auto_reconnect_done)

    def _auto_reconnect_done(self: AdjustableBedCoordinator, task: asyncio.Task[None]) -> None:
        if self._reconnect_task is task:
            self._reconnect_task = None

    def _cancel_auto_reconnect(self: AdjustableBedCoordinator) -> None:
        """Cancel delayed and launched recovery without interrupting its own cleanup."""
        if self._reconnect_timer is not None:
            self._reconnect_timer.cancel()
            self._reconnect_timer = None
        task = self._reconnect_task
        if (
            task is not None
            and task is not asyncio.current_task()
            and not task.done()
            and not task.cancelling()
        ):
            task.cancel()

    async def _async_auto_reconnect(self: AdjustableBedCoordinator) -> None:
        """Attempt automatic reconnection after unexpected disconnect."""
        # Don't reconnect if we're already connected or connecting
        if self._connecting or (self._client is not None and self._client.is_connected):
            _LOGGER.debug("Skipping auto-reconnect: already connected or connecting")
            return

        # Clear a leftover STOP before waiting for the connection too: a command
        # that takes the lock meanwhile would keep _async_connect_locked from it.
        if not self._command_lock.locked():
            self._cancel_command.clear()

        bounded = self._idle_recovery_is_bounded()
        if bounded and (
            not self._idle_window_allows_recovery()
            # A drop under a command scheduled this; the command is gone now.
            or self._link_from_recovery
        ):
            _LOGGER.debug(
                "Skipping auto-reconnect for %s: the idle window has ended or "
                "already had its recovery",
                self._address,
            )
            return

        _LOGGER.debug("Attempting automatic reconnection to %s", self._address)
        # A bounded recovery re-arms the idle timer for what is left of the
        # window the last command opened, never a new one.
        deadline = self._idle_deadline
        generation = self._command_link_generation
        try:
            if bounded:
                connected = await self._async_connect_within_window(deadline, generation)
                if connected is None:
                    return
            else:
                self._recovered_link_window = False
                connected = await self.async_connect()
            if connected:
                _LOGGER.debug("Auto-reconnection successful for %s", self._address)
                if bounded and generation == self._command_link_generation:
                    # Retries or a drop during startup may have re-armed the
                    # timer. Unless a command took the link meanwhile, the
                    # window still ends when it would have, possibly now.
                    self._recovered_link_window = True
                    self._idle_deadline = deadline
                    self._reset_disconnect_timer()
                # Note: async_start_notify is called automatically in _async_connect_locked
            else:
                self._recovered_link_window = False
                _LOGGER.debug(
                    "Auto-reconnection failed for %s. Will retry on next command.",
                    self._address,
                )
        except Exception as err:
            self._recovered_link_window = False
            _LOGGER.warning(
                "Auto-reconnection error for %s: %s",
                self._address,
                err,
            )
        finally:
            controller = self.capability_controller
            if (
                not self._shutting_down
                and not self._intentional_disconnect
                and not self.is_connected
                and controller is not None
                and controller.requests_connection_recovery is True
                and self._reconnect_timer is None
            ):
                delay = self._recovery_retry_delay
                self._recovery_retry_delay = min(delay * 2, _RECOVERY_RETRY_MAX_SECONDS)
                self._reconnect_timer = self.hass.loop.call_later(
                    delay, self._schedule_auto_reconnect
                )

    async def _async_connect_within_window(
        self: AdjustableBedCoordinator, deadline: float | None, generation: int
    ) -> bool | None:
        """Connect for a bounded recovery; return None when there was nothing to do.

        That is when another connect won the lock or the window ran out. A
        command that takes the link meanwhile lifts the deadline, so the
        connect finishes for it. Otherwise cleanup runs under the same
        connection lock as the attempt, so a command queued on it never sees
        the abandoned link and connects on demand afterwards.
        """
        async with self._lock:
            if self._client is not None and self._client.is_connected:
                # An explicit connect or a command got there first.
                return None
            # A command that arrived while this waited for the lock owns the link.
            command_arrived = generation != self._command_link_generation
            self._recovered_link_window = not command_arrived
            window = asyncio.timeout_at(None if command_arrived else deadline)
            self._recovery_connect_window = window
            self._recovery_generation = generation
            try:
                async with window:
                    return await self._async_connect_locked()
            except TimeoutError:
                if not window.expired():
                    raise
            finally:
                self._recovery_connect_window = None
                self._recovery_generation = None
            _LOGGER.debug("Auto-reconnect for %s outlasted the idle window", self._address)
            self._recovered_link_window = False
            # A cancelled startup error handler can leave a half-open link.
            if generation == self._command_link_generation or not self._link_ready:
                await self._async_disconnect_locked("idle_timeout")
            return None

    async def async_disconnect(
        self: AdjustableBedCoordinator,
        reason: str = "intentional",
        *,
        serialize_with_commands: bool = False,
        expected_session: Callable[[], bool] | None = None,
    ) -> bool:
        """Disconnect from the bed.

        Args:
            reason: The reason for disconnecting (for diagnostics).
                    Common values: "intentional", "idle_timeout"
            serialize_with_commands: Take the command lock first so the teardown
                    cannot land in the middle of a command. Required for
                    externally triggered disconnects (the Disconnect button, the
                    idle timer); must stay False for callers that already hold
                    the command lock, such as disconnect-after-command.
            expected_session: Optional ownership guard, checked under the
                    connection lock before changing or disconnecting the link.
        """
        if expected_session is not None:
            # A deferred, session-owned release waits without pre-empting a
            # replacement session's commands. Recheck ownership under the same
            # connection lock that protects teardown and connection replacement.
            if serialize_with_commands:
                async with self._command_lock, self._lock:
                    if not expected_session():
                        return False
                    return await self._async_disconnect_locked(reason)
            async with self._lock:
                if not expected_session():
                    return False
                return await self._async_disconnect_locked(reason)
        _LOGGER.debug("async_disconnect called for %s", self._address)
        if reason == "intentional":
            # A user releasing the link (e.g. for the bed's phone app) wants the
            # configured handoff again until another connect stalls.
            self._reconnect_stalled = False
        # Stop recovery before waiting for the connection lane it may already own.
        self._cancel_auto_reconnect()
        self._recovered_link_window = False
        if (
            reason == "sequential_switch"
            and self._bed_type == BED_TYPE_KEESON
            and self._protocol_variant in PURPLE_SMART_BASE_CHOICES
            and not serialize_with_commands
        ):
            return await self._async_release_purple_sequential_link()
        if (
            reason == "sequential_switch"
            and (controller := self.controller) is not None
            and controller.sequential_stop_on_current_link is True
        ):
            # A preempted phase may finish with failed neutral writes. Its
            # already admitted STOP still owns the link for a bounded fallback.
            await self._command_scheduler.async_drain_admitted_stops()
        if serialize_with_commands:
            # Without this, a disconnect requested while a connect is in flight
            # queues on self._lock and then tears the link down in the same tick
            # that the command which triggered the reconnect issues its first
            # GATT write, so the command fails (issue #368).
            disconnect_epoch = self._command_scheduler.request_stop(ALL_COMMAND_RESOURCES)
            try:
                self._interrupt_diagnostic_poll()
                await self._command_scheduler.async_drain_admitted_stops()
                async with self._command_lock, self._lock:
                    return await self._async_disconnect_locked(reason)
            finally:
                # Drop commands admitted while teardown held the wire lock too.
                # These two synchronous calls form one event-loop transition, so
                # a post-disconnect command cannot slip between invalidation and
                # release of the scheduler safety lane.
                self._command_scheduler.request_cancel(
                    ALL_COMMAND_RESOURCES, outcome=CommandOutcome.STOPPED
                )
                self._command_scheduler.finish_stop(disconnect_epoch)

        async with self._lock:
            return await self._async_disconnect_locked(reason)

    async def _async_release_purple_sequential_link(self: AdjustableBedCoordinator) -> bool:
        """Keep the current link open for STOP through notification teardown."""
        scheduler = self._command_scheduler
        client, controller = self._client, self._controller
        await scheduler.async_drain_admitted_stops()
        async with self._lock:
            if self._client is not client or self._controller is not controller:
                return not self.is_connected
            connect_lock = async_get_connect_lock(self.hass, self._address)
            if connect_lock.proxy_write_in_flight or connect_lock.retained_setup_operation is not None:
                return False
            if client is not None and controller is not None:
                self._cancel_diagnostic_polling()
                try:
                    await controller.stop_notify()
                except Exception as err:
                    _LOGGER.debug("Error stopping notifications: %s", err)

        # STOP needs the command lane. Drain with neither lock held, then
        # recheck admission after taking both locks in their normal order.
        while True:
            await scheduler.async_drain_admitted_stops()
            async with self._command_lock, self._lock:
                if self._client is not client or self._controller is not controller:
                    return not self.is_connected
                if scheduler.has_admitted_stops:
                    continue
                with scheduler.suspend_stop_admission():
                    return await self._async_disconnect_locked("sequential_switch")

    async def async_recover_unresponsive_session(
        self: AdjustableBedCoordinator, expected_session: Callable[[], bool]
    ) -> None:
        """Close a silent link after its admitted command has finished, then apply recovery policy."""
        async with self._command_lock, self._lock:
            if self._shutting_down or not self._link_ready or not expected_session():
                return
            if not await self._async_disconnect_locked("notification_timeout"):
                return
        # Taking the command lock ourselves must not count as command demand.
        if not self._shutting_down and self._auto_reconnect_enabled():
            self._reconnect_timer = self.hass.loop.call_later(
                _AUTO_RECONNECT_DELAY_SECONDS, self._schedule_auto_reconnect
            )

    async def async_release_for_pairing_transfer(
        self: AdjustableBedCoordinator, *, expected_pairlink_runtime: PairlinkRuntime | None = None,
    ) -> bool:
        """Release this standalone link for takeover by a paired entry.

        Pairing-window-only receivers must be checked after any command or
        automatic reconnect already using the connection lane has completed.
        Holding both lanes through teardown keeps that check atomic.
        """
        async with self._command_lock, self._lock:
            if (
                expected_pairlink_runtime is not None
                and self._pairlink_runtime is not expected_pairlink_runtime
            ):
                raise ConnectionError("Pairlink source runtime changed before transfer")
            controller = self._controller
            if (
                self.is_connected
                and controller is not None
                and controller.manual_disconnect_strands_connection
            ):
                raise PairingOnlyConnectionActiveError
            self._pairing_transfer_active = True
            try:
                runtime = self._pairlink_runtime
                if (
                    self._bed_type == BED_TYPE_REVERIE_PAIRLINK
                    and controller is not None
                    and controller.requires_disconnected_transport is True
                ):
                    if runtime is None or not runtime.is_peripheral_role_active:
                        raise ConnectionError("Local source runtime is unavailable for transfer")
                    controller.on_disconnect()
                    try:
                        await runtime.async_shutdown()
                    finally:
                        self._pairlink_runtime = None
                        self._controller = None
                        self._offline_controller = None
                        self._last_disconnected = datetime.now(UTC)
                        self._notify_connection_state_change(False)
                    released = True
                else:
                    released = await self._async_disconnect_locked(
                        "absorbed_by_pair", restore_when_cancelled=False
                    )
            except asyncio.CancelledError:
                try:
                    await self._async_restore_cancelled_pairing_release()
                finally:
                    self._pairing_transfer_active = False
                raise
            except Exception:
                self._pairing_transfer_active = False
                raise
            if not released:
                self._pairing_transfer_active = False
            return released

    async def _async_restore_cancelled_pairing_release(self: AdjustableBedCoordinator) -> None:
        """Restore controller tasks when a bounded pairing release is cancelled."""
        controller = self._controller
        if not self.is_connected or controller is None:
            return
        await self._async_restore_retained_session()
        if self._link_ready:
            self._reset_disconnect_timer()

    async def _async_restore_retained_session(self: AdjustableBedCoordinator) -> bool:
        """Admit reuse only after a retained link's controller tasks recover."""
        client, controller = self._client, self._controller
        if self._shutting_down or client is None or not client.is_connected or controller is None:
            return False
        if self._link_ready and self._retained_session_client is None:
            # Nothing was stopped, or an earlier restore already finished.
            return True
        try:
            with command_frames_not_counted():
                async with asyncio.timeout(_PAIRING_RELEASE_RESTORE_TIMEOUT):
                    if controller.restore_notifications_after_cancel:
                        await self.async_start_notify()
                    if (
                        self._shutting_down
                        or self._client is not client
                        or self._controller is not controller
                        or not client.is_connected
                    ):
                        return False
                    await controller.async_resume_session()
            if (
                self._shutting_down
                or self._client is not client
                or self._controller is not controller
                or not client.is_connected
            ):
                return False
            self._refresh_diagnostic_polling_schedule()
            self._link_ready = True
            self._retained_session_client = None
            return True
        except Exception:
            _LOGGER.exception("Could not restore the retained controller for %s", self._address)
            return False

    def finish_pairing_transfer(self: AdjustableBedCoordinator) -> None:
        """Allow standalone reconnects after pair setup absorbs or releases us."""
        self._pairing_transfer_active = False
        self._schedule_pending_capability_reload()

    @contextlib.asynccontextmanager
    async def async_transport_operation(
        self: AdjustableBedCoordinator, operation: str, *, proxy_disconnect_timeout: float | None = None,
    ) -> AsyncGenerator[None]:
        """Hold the bed out of use for the whole of a transport operation.

        Removing or recreating a Bluetooth bond must not race a command or a
        reconnect, and it is not enough to disconnect and then let go: the
        removal itself has to happen while everything else is still excluded.
        So this is a context manager rather than a "prepare" call, and the locks
        stay held until the caller's transaction finishes.

        The locks are taken in the coordinator's established order - command
        lock, then connection lock - because an unpair that grabbed the address
        lock first could deadlock against a command that already holds the
        command lock and is waiting for the address.

        Inside the block the bed is disconnected with its idle and reconnect
        timers cancelled. Failing to reach that state raises, so a caller can
        refuse to touch the bond rather than remove it blindly.

        A proxy disconnect timeout requires confirmation from the original
        ESPHome backend before a setup probe can use the address.
        """
        _LOGGER.info("Releasing %s for a %s operation", self._address, operation)
        # Command lock, then connection lock, then the per-address connect lock:
        # the coordinator's established order. Excluding our own commands is not
        # enough - a config or repair flow connecting to the same address during
        # a bond removal is exactly what the address lock exists to prevent, and
        # taking it last is what keeps this from deadlocking against a command
        # that already holds the command lock and is waiting for the address.
        connect_lock = async_get_connect_lock(self.hass, self._address)
        async with (
            self._command_lock,
            self._lock,
            connect_lock,
        ):
            client = self._client
            verify_proxy = proxy_disconnect_timeout is not None or self._bed_type in (
                BED_TYPE_MEDELI, BED_TYPE_LACE_SMART_BED,
            )
            try:
                released = await self._async_disconnect_locked(
                    f"transport_operation_{operation}", proxy_disconnect_timeout=proxy_disconnect_timeout,
                )
            except Exception as err:
                if verify_proxy and connect_lock.proxy_disconnect_pending:
                    raise BedNotConnectedError("setup_connection_still_connected") from err
                # An unexpected error can bypass the ordinary disconnect cleanup.
                await self._async_force_close(client)
                raise
            if verify_proxy and connect_lock.proxy_disconnect_pending:
                raise BedNotConnectedError("setup_connection_still_connected")
            if client is not None and client.is_connected:
                # The link outlived the disconnect, either because bleak raised
                # or because it returned without actually closing the link.
                # Force it closed before raising, or nothing ever will:
                # stale-connection cleanup only operates on BlueZ backends.
                await self._async_force_close(client)
                if client.is_connected:
                    raise RuntimeError(
                        f"Could not release the Bluetooth connection to {self._address}"
                    )
                if not released:
                    # A failed disconnect keeps the live client so callers can
                    # see the link is still up. The fallback closed it, so
                    # finish the teardown that was left half-done.
                    self._client = None
                    self._link_ready = False
                    self._controller = None
                    self._last_disconnected = datetime.now(UTC)
                    self._notify_connection_state_change(False)
            yield

    async def _async_force_close(self: AdjustableBedCoordinator, client: BleakClient | None) -> None:
        """Close a link the ordinary teardown left connected, and keep it closed.

        The teardown clears ``_intentional_disconnect`` on its way out, so a
        disconnect callback from this close would be read as an unexpected drop
        and schedule the auto-reconnect. That timer fires after the gate has
        released its locks, which for an unpair means reconnecting and creating
        the very bond the user just asked to remove.
        """
        if client is not None and client.is_connected:
            self._intentional_disconnect = True
            try:
                with contextlib.suppress(Exception):
                    await client.disconnect()
            finally:
                self._intentional_disconnect = False
        # A callback that landed before the flag was set may have queued a
        # reconnect already. This gate promises the bed stays released for the
        # whole operation, so nothing may be waiting to undo that.
        self._cancel_auto_reconnect()

    async def _async_disconnect_locked(
        self: AdjustableBedCoordinator,
        reason: str = "intentional",
        *,
        restore_when_cancelled: bool = True,
        proxy_disconnect_timeout: float | None = None,
    ) -> bool:
        """Disconnect from the bed. The caller MUST already hold ``self._lock``.

        A cancellation during the disconnect is raised after the bookkeeping.
        A link that stayed up is restored first, unless the caller restores it
        in its own rollback (``restore_when_cancelled=False``).

        Used by the bond-verification path, which runs inside
        ``_async_connect_locked`` (lock already held) and would otherwise
        deadlock on the public ``async_disconnect`` re-acquiring the lock.
        """
        connect_lock = async_get_connect_lock(self.hass, self._address)
        if connect_lock.proxy_write_in_flight:
            return False
        if connect_lock.retained_setup_operation is not None:
            # The repair stopped waiting; its native RPC/teardown still owns
            # this link. A public retry must not issue a second operation.
            return False
        if self._bed_type in (BED_TYPE_GMMOTOR_SLEEP_MM, BED_TYPE_GMMOTOR_SLEEP_SXB):
            # An explicit release also stops monitoring when a prior BLE drop
            # already discarded the live controller and client.
            sleep_intent(
                self.hass, self._address, sxb=self._bed_type == BED_TYPE_GMMOTOR_SLEEP_SXB
            ).live_enabled = False
            self.handle_controller_state_update(GMMOTOR_LIVE_ENABLED, False)

        reserved_teardown = None
        if self._bed_type in (BED_TYPE_MEDELI, BED_TYPE_LACE_SMART_BED):
            if proxy_disconnect_timeout is None:
                proxy_disconnect_timeout = PROXY_DISCONNECT_TIMEOUT
            if (
                (client := self._client) is not None
                and not connect_lock.proxy_disconnect_pending
                and (proxy := esphome_backend(client)) is not None
            ):
                reserved_teardown = proxy_disconnect_confirmation(
                    client, proxy, error_key="setup_connection_still_connected",
                    timeout=proxy_disconnect_timeout,
                )
                # Keep the original peer even if a callback retires its client
                # while we stop polling or unsubscribe.
                if not connect_lock.reserve_proxy_write(reserved_teardown, caller=asyncio.current_task()):
                    return False
        try:
            await self._async_prepare_connection_release(reason)
        except BaseException:
            if reserved_teardown is not None:
                connect_lock.finish_proxy_write(reserved_teardown, settled=False)
            raise

        controller = self._controller
        cancelled: asyncio.CancelledError | None = None
        if self._client is not None or connect_lock.proxy_disconnect_pending:
            # Intentional disconnects (manual, idle timeout, disconnect-after-command)
            # are routine for non-persistent beds; keep them at DEBUG so normal use
            # doesn't spam the log. The reason is preserved in _last_disconnect_reason.
            _LOGGER.debug("Disconnecting from bed at %s (reason: %s)", self._address, reason)
            # Mark as intentional so _on_disconnect doesn't trigger auto-reconnect
            self._intentional_disconnect = True
            # Track disconnect reason for diagnostics (issue #168)
            self._last_disconnect_reason = reason
            client = self._client
            confirm_proxy = None
            if (
                proxy_disconnect_timeout is not None
                and client is not None
                and not connect_lock.proxy_disconnect_pending
                and (proxy := esphome_backend(client)) is not None
            ):
                confirm_proxy = proxy_disconnect_confirmation(
                    client, proxy, error_key="setup_connection_still_connected",
                    timeout=proxy_disconnect_timeout,
                )
            resumable = self._link_ready or self._retained_session_client is self._client
            try:
                try:
                    # The physical link stays visible while its session is unusable.
                    self._link_ready = False
                    self._retained_session_client = client if resumable else None
                    # Stop keep-alive and notifications before disconnecting
                    if controller is not None:
                        try:
                            await controller.stop_keepalive()
                        except Exception as err:
                            _LOGGER.debug("Error stopping keep-alive: %s", err)
                        try:
                            await controller.stop_notify()
                        except Exception as err:
                            _LOGGER.debug("Error stopping notifications: %s", err)
                        if (
                            resumable and not connect_lock.proxy_disconnect_pending
                            and self._controller is controller
                            and client is not None and self._client is client and client.is_connected
                        ):
                            try:
                                await controller.async_prepare_disconnect(client)
                            except Exception as err:
                                _LOGGER.debug("Error preparing protocol disconnect: %s", err)
                    if reserved_teardown is not None:
                        connect_lock.finish_proxy_write(reserved_teardown, settled=False)
                    if connect_lock.proxy_disconnect_pending:
                        await connect_lock.async_confirm_proxy_disconnect()
                    elif confirm_proxy is not None:
                        await close_proxy_link(
                            connect_lock, confirm_proxy, error_key="setup_connection_still_connected",
                        )
                    elif client is not None and connect_lock.retained_setup_client is client:
                        await connect_lock.async_release_setup_client(expected_client=client)
                    elif client is not None:
                        await client.disconnect()
                    _LOGGER.debug("Successfully disconnected from %s", self._address)
                except (BleakError, TimeoutError, BedNotConnectedError) as err:
                    _LOGGER.debug("Error during disconnect from %s: %s", self._address, err)
                except asyncio.CancelledError as err:
                    # Finish the bookkeeping first; the cancellation is raised afterwards.
                    cancelled = err
                finally:
                    if reserved_teardown is not None:
                        connect_lock.finish_proxy_write(reserved_teardown, settled=False)
                    # A link that never finished startup does not keep its controller.
                    if not resumable and controller is not None and self._controller is controller:
                        self._controller = None
                        controller.on_disconnect()
                # Bleak may fail to close the link. Keep the intentional flag
                # through restoration: a delayed close callback is still ours.
                if connect_lock.proxy_disconnect_pending and (
                    proxy_disconnect_timeout is None or (client is not None and client.is_connected)
                ):
                    if cancelled is not None:
                        raise cancelled
                    return False
                if client is not None and client.is_connected:
                    self._client = client
                    _LOGGER.warning("Disconnect from %s did not release the BLE link", self._address)
                    kept = controller is not None and self._controller is controller
                    # A cancelled pairing transfer restores and re-arms in its own rollback.
                    if cancelled is not None and not restore_when_cancelled:
                        kept = False
                    if kept:
                        try:
                            await settled(self._async_restore_retained_session())
                        except asyncio.CancelledError as err:
                            # The restore finished; raise once the link is accounted for.
                            cancelled = cancelled or err
                    # Restoration awaits the OS. It may have closed the link
                    # meanwhile, with or without delivering its callback.
                    if client.is_connected:
                        if kept and resumable and not self._shutting_down:
                            # The link idles out again, so the disconnect is retried
                            # even when its session could not be restored.
                            self._reset_disconnect_timer()
                        if cancelled is not None:
                            raise cancelled
                        return False
            finally:
                if (
                    self._shutting_down
                    and self.entry.data.get(CONF_VIBRADORM_APP_PROFILE) == "froli"
                    and client is not None and client.is_connected
                ):
                    self._retain_unready_app_client(client)
                self._intentional_disconnect = False
            # Some Bleak backends do not emit the disconnect callback for an
            # intentional close. Preserve the same physical-session invalidation
            # by notifying the controller when the callback did not already own it.
            if controller is not None and self._controller is controller:
                controller.on_disconnect()
            self._client = None
            self._link_ready = False
            self._retained_session_client = None
            self._controller = None
            if self._vmat_unready_client is client:
                self._vmat_unready_client = None
            # Update disconnect timestamp and notify state change (don't rely on
            # _on_disconnect, which may not fire after a clean disconnect).
            self._last_disconnected = datetime.now(UTC)
            self._notify_connection_state_change(False)
        # The live controller may be gone: a link can drop while this waits for a lock.
        remembered = self.capability_controller
        if (
            remembered is not None
            and remembered.owes_stop is True
            and reason in ("idle_timeout", "intentional")
            and not self._shutting_down
        ):
            self._reconnect_timer = self.hass.loop.call_later(
                self._auto_reconnect_delay(), self._schedule_auto_reconnect
            )
        self._schedule_pending_capability_reload()
        if cancelled is not None:
            raise cancelled
        return proxy_disconnect_timeout is None or not connect_lock.proxy_disconnect_pending

    async def _async_prepare_connection_release(self: AdjustableBedCoordinator, reason: str) -> None:
        """Stop pending session work even when the physical link has dropped."""
        for controller in (self._controller, self._offline_controller):
            if controller is not None:
                controller.on_connection_release(reason)
        # Recovery may have launched while this caller waited for the lock.
        self._cancel_auto_reconnect()
        await self._async_cancel_furnimove_bond_request()
        self._cancel_diagnostic_polling()
        self._cancel_disconnect_timer()
        self._cancel_controller_state_refresh_retry()
        if self._controller_state_refresh_task is not None:
            self._controller_state_refresh_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._controller_state_refresh_task
            self._controller_state_refresh_task = None

    def _reset_disconnect_timer(self: AdjustableBedCoordinator) -> None:
        """Reset the disconnect timer."""
        if self._command_connection_holds:
            self._cancel_disconnect_timer()
            return
        if self._uses_persistent_connection():
            self._cancel_disconnect_timer()
            self._idle_deadline = None
            _LOGGER.debug(
                "Skipping idle disconnect timer for persistent connection on %s",
                self._address,
            )
            return

        self._cancel_disconnect_timer()
        now = self.hass.loop.time()
        if self._recovered_link_window and self._idle_deadline is not None:
            # A recovered link keeps the window the last command opened.
            delay = max(0.0, self._idle_deadline - now)
        else:
            delay = self._idle_disconnect_delay()
            self._idle_deadline = now + delay
        _LOGGER.debug(
            "Setting idle disconnect timer for %s (%.1f seconds)",
            self._address,
            delay,
        )
        self._disconnect_timer = self.hass.loop.call_later(
            delay,
            self._schedule_idle_disconnect,
        )

    def _schedule_idle_disconnect(self: AdjustableBedCoordinator) -> None:
        """Launch the idle-disconnect task once the idle timer fires.

        The task is tied to the config entry so it is tracked by HA and
        cancelled automatically if the entry unloads before it finishes.
        """
        # The handle has run, so drop it: _async_idle_disconnect uses a non-None
        # _disconnect_timer to mean "a command re-armed the timer while I waited
        # for the command lock", which only works if a fired handle is cleared.
        self._disconnect_timer = None
        self.entry.async_create_background_task(
            self.hass,
            self._async_idle_disconnect(),
            name=f"adjustable_bed_idle_disconnect_{self._address}",
        )

    def _cancel_disconnect_timer(self: AdjustableBedCoordinator) -> None:
        """Cancel the disconnect timer."""
        if self._disconnect_timer is not None:
            _LOGGER.debug("Cancelling idle disconnect timer for %s", self._address)
            self._disconnect_timer.cancel()
            self._disconnect_timer = None

    def pause_disconnect_timer(self: AdjustableBedCoordinator) -> None:
        """Pause the disconnect timer (for external use like diagnostics).

        Call resume_disconnect_timer() when done to restart the timer.
        """
        self._cancel_disconnect_timer()
        _LOGGER.debug("Disconnect timer paused for %s", self._address)

    def resume_disconnect_timer(self: AdjustableBedCoordinator) -> None:
        """Resume the disconnect timer after pausing.

        This resets the timer, giving a full idle timeout from now.
        """
        if self._client is not None and self._client.is_connected:
            self._reset_disconnect_timer()
            _LOGGER.debug("Disconnect timer resumed for %s", self._address)

    def _idle_disconnect_superseded(self: AdjustableBedCoordinator) -> bool:
        """A batch, a position read or a fresh timer now owns the connection."""
        if self._command_connection_holds:
            return True
        if self._position_hydration_running:
            # The last hydration attempt starts a fresh timer.
            _LOGGER.debug("Skipping idle disconnect during position hydration for %s", self._address)
            return True
        if self._disconnect_timer is not None:
            _LOGGER.debug("Skipping stale idle disconnect for %s: the timer was re-armed", self._address)
            return True
        return False

    async def _async_idle_disconnect(self: AdjustableBedCoordinator) -> None:
        """Disconnect after idle timeout."""
        # Expected for non-persistent beds: we drop the link so the physical remote
        # can take over, and reconnect on demand on the next command. Logged at DEBUG
        # to avoid spamming the log during normal use.
        _LOGGER.debug(
            "Idle timeout reached (%.1f seconds), disconnecting from %s",
            self._idle_disconnect_delay(),
            self._address,
        )
        if self._disconnect_timer is None:
            self._interrupt_diagnostic_poll()
        async with self._command_lock:
            if self._idle_disconnect_superseded():
                return
            async with self._lock:
                # Save preflight can reserve a ready link while we wait here.
                if self._idle_disconnect_superseded():
                    return
                if self._command_scheduler.has_pending_stop:
                    # STOP may be admitted while teardown waits for either lock.
                    self._reset_disconnect_timer()
                    return
                self._recovered_link_window = False
                await self._async_disconnect_locked("idle_timeout")

    async def async_ensure_connected(self: AdjustableBedCoordinator, reset_timer: bool = True) -> bool:
        """Ensure we are connected to the bed."""
        async with self._lock:
            if self._shutting_down:
                return False
            if async_get_connect_lock(self.hass, self._address).proxy_disconnect_pending:
                return await self._async_connect_locked(reset_timer=reset_timer)
            if self.entry.data.get(CONF_VIBRADORM_APP_PROFILE) in VIBRADORM_NORDIC_APPS and (
                self._shutting_down or self._vmat_unready_link_pending() or self._controller is None
            ):
                return await self._async_connect_locked(reset_timer=reset_timer)
            if self._client is not None and self._client.is_connected:
                if self._controller is None:
                    return await self._async_connect_locked(reset_timer=reset_timer)
                if self._shutting_down or (
                    self._retained_session_client is self._client
                    and not await self._async_restore_retained_session()
                ):
                    return False
                _LOGGER.debug("Connection check: already connected to %s", self._address)
                if reset_timer:
                    self._reset_disconnect_timer()
                return True
            _LOGGER.debug("Connection check: reconnecting to %s", self._address)
            return await self._async_connect_locked(reset_timer=reset_timer)

    def register_connection_state_callback(
        self: AdjustableBedCoordinator, callback_fn: Callable[[bool], None]
    ) -> Callable[[], None]:
        """Register a callback for connection state changes."""
        self._connection_state_callbacks.add(callback_fn)

        def unregister() -> None:
            self._connection_state_callbacks.discard(callback_fn)

        return unregister

    def _notify_connection_state_change(self: AdjustableBedCoordinator, connected: bool) -> None:
        """Notify all registered callbacks of a connection state change."""
        if not connected:
            self._connection_creator_task = None
        for callback_fn in list(self._connection_state_callbacks):
            try:
                callback_fn(connected)
            except Exception as err:
                _LOGGER.warning("Connection state callback error: %s", err)
