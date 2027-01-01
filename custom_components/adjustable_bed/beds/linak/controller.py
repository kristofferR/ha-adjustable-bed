"""Linak bed controller implementation.

Reverse engineering by jascdk and Richard Hopton (smartbed-mqtt).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from time import monotonic
from typing import TYPE_CHECKING, Any, Final

from bleak.exc import BleakError
from homeassistant.components import bluetooth
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmError, AlarmRequest
from ...bluetooth_transport import async_path_for_source, client_source, is_esphome_proxy_path
from ...card import CARD_MASSAGE
from ...codec.linak import (
    ArtifactParseError,
    configuration_frame,
    control_frame,
    selected_sections_frame,
    timer_info,
    timer_notification,
)
from ...command_scheduler import (
    command_frames_not_counted,
    current_command_context,
    note_frame_skipped,
)
from ...const import (
    LINAK_BACK_MAX_POSITION,
    LINAK_CONFIG_CHAR_UUID,
    LINAK_CONTROL_CHAR_UUID,
    LINAK_DEVICE_NAME_UUID,
    LINAK_ERROR_CHAR_UUID,
    LINAK_FEET_MAX_POSITION,
    LINAK_HEAD_MAX_POSITION,
    LINAK_LEG_MAX_POSITION,
    LINAK_POSITION_BACK_UUID,
    LINAK_POSITION_BASE_UUID,
    LINAK_POSITION_FEET_UUID,
    LINAK_POSITION_HEAD_UUID,
    LINAK_POSITION_LEG_UUID,
    LINAK_POSITION_MASK_UUID,
    LINAK_POSITION_SERVICE_UUID,
    LINAK_TIMER_CHAR_UUID,
    LINAK_TIMER_SERVICE_UUID,
    LINAK_VARIANT_AA_CONTROL_MY_BED,
    LINAK_VARIANT_CARPE_DIEM,
    LINAK_VARIANT_ILOOM,
    LINAK_VARIANT_PERFORMANCE,
)
from ...controller_state import AnyStateKey, StateKey
from ...errors import BedNotConnectedError, invalid
from ...execution import ExecutionCapabilities
from ...position_seek import PositionSeekPolicy, SeekSample
from ...profiles.linak import CARPE_DIEM, TEMPUR_RELAX, LinakAppProfile
from ...runtime_data import DomainKey, domain_registry
from ...state_keys import LINAK_AUTOMATIC_DRIVE, LINAK_MODEL_VARIANT
from ..base import BedController, require_controller
from ..builder import BuildContext
from ..entity_specs import (
    POSITION_AXIS_COMMANDS,
    POSITION_UNIT_DEGREES,
    ControllerButtonSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
    PositionNumberSpec,
    build_position_number_spec,
)
from ..lifecycle import CapabilitySnapshotPolicy
from .protocol import (
    LINAK_AXIS_MASKS,
    LINAK_ERROR_NAMES,
    LinakAlarmAction,
    LinakAlarmStep,
    LinakCapabilitySnapshot,
    LinakModelVariant,
    LinakProfile,
    LinakReferenceState,
    LinakTimerState,
    advertises_pairing_window,
    build_automatic_drive,
    build_simultaneous_command,
    build_timer_event,
    build_timer_recurrence,
    decode_error,
    decode_reference,
    decode_timer,
)

if TYPE_CHECKING:
    from bleak import BleakClient

    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)

PROFILE: Final = StateKey[str]("linak_profile")
ACTUATOR_MASK: Final = StateKey[int | None]("linak_actuator_mask")
POSITION_AXES: Final = StateKey[list[str]]("linak_position_axes")
ALARM_SUPPORTED: Final = StateKey[bool]("linak_alarm_supported")
PROTOCOL_ERROR: Final = StateKey[str]("linak_protocol_error")
PROTOCOL_ERROR_CODE: Final = StateKey[int | None]("linak_protocol_error_code")
PROTOCOL_ERROR_PAYLOAD: Final = StateKey[str]("linak_protocol_error_payload")
ALARM_STATUS: Final = StateKey[str | None]("linak_alarm_status")
ALARM_TIMER_INDEX: Final = StateKey[int | None]("linak_alarm_timer_index")
ALARM_ENABLED: Final = StateKey[bool | None]("linak_alarm_enabled")
ALARM_SECONDS: Final = StateKey[int | None]("linak_alarm_seconds")
ALARM_FIRST_ACTION: Final = StateKey[str | None]("linak_alarm_first_action")
ALARM_LIFETIME: Final = StateKey[int | None]("linak_alarm_lifetime")
ALARM_PAUSE: Final = StateKey[int | None]("linak_alarm_pause")
ALARM_ERROR_CODE: Final = StateKey[int | None]("linak_alarm_error_code")
POSITION_FEEDBACK_FAULT: Final = StateKey[bool]("linak_position_feedback_fault")
FAULT_AXES: Final = StateKey[list[str]]("linak_fault_axes")


@dataclass(frozen=True, slots=True)
class _AxisKeys:
    """Controller-state keys of one axis's reference output."""

    reported_speed: StateKey[float]
    raw_speed: StateKey[int]
    speed_direction: StateKey[str]
    extension: StateKey[float]
    status_flags: StateKey[int]
    sls: StateKey[bool]
    end_position_up: StateKey[bool]
    end_position_down: StateKey[bool]
    position_lost: StateKey[bool]

    @classmethod
    def of(cls, axis: str) -> _AxisKeys:
        prefix = f"linak_{axis}"
        return cls(
            StateKey[float](f"{prefix}_reported_speed"),
            StateKey[int](f"{prefix}_raw_speed"),
            StateKey[str](f"{prefix}_speed_direction"),
            StateKey[float](f"{prefix}_extension"),
            StateKey[int](f"{prefix}_status_flags"),
            StateKey[bool](f"{prefix}_sls"),
            StateKey[bool](f"{prefix}_end_position_up"),
            StateKey[bool](f"{prefix}_end_position_down"),
            StateKey[bool](f"{prefix}_position_lost"),
        )

    @property
    def attributes(self) -> tuple[AnyStateKey, ...]:
        """The speed sensor's attributes."""
        return (
            self.raw_speed,
            self.speed_direction,
            self.extension,
            self.status_flags,
            self.sls,
            self.end_position_up,
            self.end_position_down,
            self.position_lost,
        )


# Live proxy connections can need more than six seconds before accepting writes.
LINAK_CONTROL_READY_TIMEOUT_S = 15.0
LINAK_CONTROL_READY_RETRY_DELAY_S = 0.75
# A proxy that holds the bond encrypts in 0.2 to 0.3 seconds. A slower or failed
# request falls back to the readiness retry.
LINAK_LINK_ENCRYPTION_TIMEOUT_S = 5.0
# Measured on two Advanced controllers: pairing mode lasts 180 seconds from power-on.
LINAK_PAIRING_WINDOW_S = 180.0
# When each ESPHome proxy last had its stored bond with a bed removed: (bed, proxy).
_RENEWED_PROXY_BONDS: DomainKey[dict[tuple[str, str], float]] = DomainKey(
    "linak_renewed_proxy_bonds"
)
LINAK_PROTOCOL_READ_TIMEOUT_S = 0.75
# Some controllers never answer the mask read over a proxy (issue #714). Without
# a bound, the proxy's own 30 s read timeout stalls every connect.
LINAK_CAPABILITY_MASK_READ_TIMEOUT_S = 2.0
LINAK_INITIAL_POSITION_RETRY_ATTEMPTS = 3
LINAK_INITIAL_POSITION_RETRY_DELAY_S = 0.75
LINAK_PASSIVE_POSITION_RECONCILIATION_INTERVAL_S = 120.0
LINAK_POSITION_SEEK_TOLERANCE = 0.3
LINAK_POSITION_SEEK_STALL_COUNT = 1
LINAK_POSITION_SEEK_REFRESH_INTERVAL_S = 0.1
LINAK_POSITION_SEEK_STALL_THRESHOLD = 0.2
LINAK_POSITION_SEEK_CACHED_FEEDBACK_MAX_AGE_S = 0.5
LINAK_DOWNWARD_STOP_LEAD_TIME_S = 0.4
LINAK_MAX_DOWNWARD_STOP_LEAD_DEGREES = 1.5
LINAK_LOWER_ENDPOINT_MAX_ANGLE_DEGREES = 1.1
LINAK_LOWER_ENDPOINT_STALL_CONFIRMATIONS = 2
LINAK_MIN_OBSERVED_EXTENSION_COUNT = -3
LINAK_MEMORY_RECALL_DURATION_S = 30
LINAK_PERFORMANCE_HOLD_INTERVAL_MS = 300
LINAK_BED_CONTROL_HOLD_INTERVAL_MS = 100
LINAK_MASSAGE_ZONE_GAP_S = 0.1


@dataclass(frozen=True, slots=True)
class LinakPositionSpec:
    """Describe a Linak position characteristic and the logical axis it backs."""

    axis_name: str
    source_name: str
    uuid: str
    max_position: int
    max_angle: float


class LinakPositionSeekPolicy(PositionSeekPolicy):
    """Seek with held-command refresh and Linak's non-zero lower endpoint."""

    tolerance = LINAK_POSITION_SEEK_TOLERANCE
    # Faster reissue so held refreshes chain smoothly.
    stall_count = LINAK_POSITION_SEEK_STALL_COUNT
    # Bed Control's 100 ms held-command refresh cadence.
    check_interval = LINAK_POSITION_SEEK_REFRESH_INTERVAL_S
    stall_threshold = LINAK_POSITION_SEEK_STALL_THRESHOLD
    # Keep refreshing while the motor advances, until feedback enters the band.
    chains_steps_while_moving = True
    chain_min_remaining_distance = LINAK_POSITION_SEEK_TOLERANCE
    # Each step is a whole pulse, so reversing on overshoot hunts.
    reverses_on_overshoot = False
    # Reference-output notifications arrive throughout motion; fall back to an
    # explicit read if they stop.
    prefers_cached_position_feedback = True
    cached_position_feedback_max_age = LINAK_POSITION_SEEK_CACHED_FEEDBACK_MAX_AGE_S

    def __init__(self, controller: LinakController) -> None:
        super().__init__(controller)
        self._linak = controller
        self._last_lower_endpoint_stall: float | None = None
        self._lower_endpoint_stall_confirmations = 0

    @staticmethod
    def _is_observed_lower_endpoint(sample: SeekSample) -> bool:
        """Return whether a sample sits on the lower travel limit of a 0° seek."""
        return (
            sample.target == 0.0
            and not sample.moving_up
            and 0.0 <= sample.current <= LINAK_LOWER_ENDPOINT_MAX_ANGLE_DEGREES
        )

    def _reset_lower_endpoint_stall(self) -> None:
        """Discard endpoint evidence after progress or an out-of-scope sample."""
        self._last_lower_endpoint_stall = None
        self._lower_endpoint_stall_confirmations = 0

    def accepts_position(self, sample: SeekSample) -> bool:
        """Apply endpoint bookkeeping and downward coast compensation."""
        previous_stall = self._last_lower_endpoint_stall
        if previous_stall is not None and (
            not self._is_observed_lower_endpoint(sample)
            or abs(sample.current - previous_stall) >= self.stall_threshold
        ):
            self._reset_lower_endpoint_stall()
        if super().accepts_position(sample):
            return True

        if sample.moving_up or sample.current <= sample.target:
            return False
        # A 0° seek cannot overshoot: the frame bottoms out on its end stop, so
        # releasing early only leaves it sitting a degree above flat.
        if sample.target <= 0.0:
            return False
        stop_lead = self._linak.downward_stop_lead(sample.position_key)
        if stop_lead is None:
            return False
        return sample.remaining <= min(stop_lead, LINAK_MAX_DOWNWARD_STOP_LEAD_DEGREES)

    def stall_completes_near_endpoint(self, sample: SeekSample) -> bool:
        """Accept only a persistent stall near the requested 0° hard limit."""
        if not self._is_observed_lower_endpoint(sample):
            self._reset_lower_endpoint_stall()
            return False

        previous_stall = self._last_lower_endpoint_stall
        if previous_stall is None or abs(sample.current - previous_stall) >= self.stall_threshold:
            self._lower_endpoint_stall_confirmations = 1
        else:
            self._lower_endpoint_stall_confirmations += 1
        self._last_lower_endpoint_stall = sample.current

        return self._lower_endpoint_stall_confirmations >= LINAK_LOWER_ENDPOINT_STALL_CONFIRMATIONS


    async def async_issue_step(
        self,
        position_key: str,
        moving_up: bool,
        default_step: Callable[[], Awaitable[None]],
    ) -> None:
        """Refresh one held movement without releasing between samples.

        Bed Control refreshes a held command every 100 ms and writes one STOP
        only when the gesture ends. The seek runner provides that cadence and
        owns the terminal STOP, allowing one continuous motor movement.
        """
        del default_step
        command = {
            ("back", True): LinakCommands.MOVE_BACK_UP,
            ("back", False): LinakCommands.MOVE_BACK_DOWN,
            ("legs", True): LinakCommands.MOVE_LEGS_UP,
            ("legs", False): LinakCommands.MOVE_LEGS_DOWN,
            ("head", True): LinakCommands.MOVE_HEAD_UP,
            ("head", False): LinakCommands.MOVE_HEAD_DOWN,
            ("feet", True): LinakCommands.MOVE_FEET_UP,
            ("feet", False): LinakCommands.MOVE_FEET_DOWN,
        }.get((position_key, moving_up))
        if command is None:
            raise ValueError(f"Unsupported position key for seek step: {position_key}")
        await self._linak.write_command(command)

class LinakCommands:
    """Linak command constants."""

    # Presets
    PRESET_MEMORY_1 = control_frame(0x0E)
    PRESET_MEMORY_2 = control_frame(0x0F)
    PRESET_MEMORY_3 = control_frame(0x0C)
    PRESET_MEMORY_4 = control_frame(0x44)

    # Program presets
    PROGRAM_MEMORY_1 = control_frame(0x38)
    PROGRAM_MEMORY_2 = control_frame(0x39)
    PROGRAM_MEMORY_3 = control_frame(0x3A)
    PROGRAM_MEMORY_4 = control_frame(0x45)

    # Under-bed lights
    LIGHTS_ON = control_frame(0x92)
    LIGHTS_OFF = control_frame(0x93)
    LIGHTS_TOGGLE = control_frame(0x94)

    # Massage - all
    MASSAGE_ALL_OFF = control_frame(0x80)
    MASSAGE_ALL_UP = control_frame(0xA8)
    MASSAGE_ALL_DOWN = control_frame(0xA9)

    # Massage - head
    MASSAGE_HEAD_UP = control_frame(0x8D)
    MASSAGE_HEAD_DOWN = control_frame(0x8E)

    # Massage - foot
    MASSAGE_FOOT_UP = control_frame(0x8F)
    MASSAGE_FOOT_DOWN = control_frame(0x90)

    # Massage mode
    MASSAGE_MODE_STEP = control_frame(0x81)
    MASSAGE_WAVE_FREQUENCY_UP = control_frame(0x87)
    MASSAGE_WAVE_FREQUENCY_DOWN = control_frame(0x88)
    MASSAGE_ZONE_1_ON = control_frame(0x89)
    MASSAGE_ZONE_1_OFF = control_frame(0x8A)
    MASSAGE_ZONE_2_ON = control_frame(0x8B)
    MASSAGE_ZONE_2_OFF = control_frame(0x8C)
    # Legacy Performance profile massage start/toggle frame.
    MASSAGE_PERFORMANCE_START = control_frame(0x91)
    IMPULSE_TOGGLE = control_frame(0x4D)
    # AA Control My Bed 4.0.5 starts or stops massage with one frame.
    MASSAGE_POWER_BACK = control_frame(0xA6)
    MASSAGE_POWER_LEGS = control_frame(0xA7)
    RESET_DEFAULTS = control_frame(0x4E)
    FACTORY_RESET = bytes([0x7F, 0x3E, 0x80])
    # AA Control My Bed 4.0.5 uses its own configuration code.
    AA_FACTORY_RESET = configuration_frame(0x18, write=True)
    WAKE = control_frame(0xFE)
    # Bed Control alarm transaction terminator.
    TIMER_COMMIT = bytes([0x20])
    TIMER_CLEAR = bytes([0x40])

    # Motor movement commands
    # Note: 0x00 is INITIALIZE_DOWN, not stop. 0xFF is the correct stop command.
    # Using 0x00 can cause a brief reverse movement.
    MOVE_STOP = control_frame(0xFF)
    # Legacy Performance uses the same release opcode as a one-byte frame.
    PERFORMANCE_RELEASE = bytes([0xFF])
    MOVE_ALL_DOWN = control_frame(0x00)
    MOVE_ALL_UP = control_frame(0x01)
    MOVE_BASE_DOWN = control_frame(0x06)
    MOVE_BASE_UP = control_frame(0x07)

    # Individual motor control
    MOVE_HEAD_UP = control_frame(0x03)
    MOVE_HEAD_DOWN = control_frame(0x02)
    MOVE_FEET_UP = control_frame(0x05)
    MOVE_FEET_DOWN = control_frame(0x04)
    MOVE_LEGS_UP = control_frame(0x09)
    MOVE_LEGS_DOWN = control_frame(0x08)
    MOVE_BACK_UP = control_frame(0x0B)
    MOVE_BACK_DOWN = control_frame(0x0A)


class LinakController(BedController):
    """Controller for Linak beds."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        profile: LinakProfile = LinakProfile.BED_CONTROL,
        capability_snapshot: Mapping[str, Any] | None = None,
    ) -> None:
        """Initialize the Linak controller."""
        super().__init__(coordinator)
        self._profile = profile
        self._raw_protocol_data: dict[str, str] = {}
        self._carpe_timer_diagnostics: dict[str, object] = {}
        self._capabilities = LinakCapabilitySnapshot.from_mapping(
            None if profile in {LinakProfile.CARPE_DIEM, LinakProfile.TEMPUR_RELAX} else capability_snapshot,
            profile=profile,
        )
        if profile is LinakProfile.PERFORMANCE:
            self._capabilities = LinakCapabilitySnapshot(
                profile=profile,
                discovery_complete=True,
            )
        self._notify_callback: Callable[[str, float], None] | None = None
        self._notify_handles: dict[str, int] = {}
        self._active_position_notifications: set[str] = set()
        self._deferred_position_notifications: set[str] = set()
        self._resolved_two_motor_secondary_spec: LinakPositionSpec | None = None
        self._session_ready = False
        self._session_started_monotonic = monotonic()
        self._link_encryption_requested = False
        self._protocol_notification_uuids: set[str] = set()
        self._protocol_notification_clients: dict[str, BleakClient] = {}
        self._deferred_protocol_notifications: set[str] = set()
        self._capability_discovery_deferred = False
        self._timer_candidate = False
        self._mask_client: BleakClient | None = None
        self._aa_timer_client: BleakClient | None = None
        self._aa_timer_event: LinakTimerState | None = None
        self._aa_massage_selection: str | None = None
        self._timer_revision = 0
        self._performance_wave_active = False
        self._publish_capability_state()
        _LOGGER.debug(
            "LinakController initialized (motor_count: %d, profile: %s)",
            coordinator.motor_count,
            profile.value,
        )

    @property
    def _uses_raw_references(self) -> bool:
        return self._profile in {
            LinakProfile.CARPE_DIEM, LinakProfile.TEMPUR_RELAX, LinakProfile.BED_CONTROL_6_2,
        }

    @property
    def _app_timing(self) -> LinakAppProfile:
        return TEMPUR_RELAX if self._profile is LinakProfile.TEMPUR_RELAX else CARPE_DIEM

    @property
    def execution(self) -> ExecutionCapabilities:
        """Bed Control refreshes held motion every 100 ms, Performance every 300 ms (#483)."""
        return ExecutionCapabilities(hold="stream")

    @property
    def supports_single_address_pairing(self) -> bool:
        return not self._uses_raw_references

    async def _write_carpe(
        self, command: bytes, client: BleakClient | None, repeat_count: int = 1,
        repeat_delay_ms: int = 300, cancel_event: asyncio.Event | None = None,
        before_write: Callable[[], None] | None = None,
        characteristic_uuid: str | None = None,
        on_write: Callable[[], None] | None = None,
        track_command_write: bool = True,
        log_errors: bool = True,
        ordered: bool = True,
    ) -> None:
        if client is None or self.client is not client or not client.is_connected:
            raise BedNotConnectedError
        # Preserve the discovered write mode. With both modes, HA uses acknowledgements.
        uuid = characteristic_uuid or self.control_characteristic_uuid
        context = current_command_context()
        if (ordered and track_command_write and cancel_event is None
                and uuid == self.control_characteristic_uuid
                and context is not None and context.paired_frame is not None):
            async def frame() -> None:
                await self._write_carpe(
                    command, client, cancel_event=cancel_event, before_write=before_write,
                    characteristic_uuid=characteristic_uuid, on_write=on_write,
                    track_command_write=track_command_write, log_errors=log_errors, ordered=False,
                )
            for index in range(repeat_count):
                if self._coordinator.cancel_command.is_set():
                    note_frame_skipped()
                    return
                try:
                    await context.paired_frame(frame)
                    if index < repeat_count - 1:
                        await asyncio.sleep(repeat_delay_ms / 1000)
                except BaseException:
                    if index < repeat_count - 1:
                        note_frame_skipped()
                    raise
            return
        characteristic = client.services.get_characteristic(uuid)
        properties = getattr(characteristic, "properties", ())
        response = not (
            isinstance(properties, (list, tuple, set))
            and "write-without-response" in properties and "write" not in properties
        )
        await self._write_gatt_with_retry(
            uuid, command, repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms, cancel_event=cancel_event,
            expected_client=client, before_write=before_write, settle_write=True,
            wall_clock_pacing=self._profile is LinakProfile.CARPE_DIEM, response=response,
            on_write=on_write, track_command_write=track_command_write,
            log_errors=log_errors,
        )

    async def _move_with_stop(self, command: bytes) -> None:
        if self._uses_raw_references:
            await self._carpe_move(command)
            return
        await super()._move_with_stop(command)

    async def _carpe_move(
        self, command: bytes, *, duration_ms: int | None = None, favorite: bool = False,
    ) -> None:
        """Release an admitted HA gesture once, on its original link, after delivery settles."""
        client = self.client
        release_command = self._raw_release_command(favorite=favorite)
        attempted = False
        released = False

        def mark_attempted() -> None:
            nonlocal attempted
            attempted = True

        def mark_released() -> None:
            nonlocal released
            released = True

        async def release() -> None:
            if attempted and not released and self.client is client and client is not None and client.is_connected:
                if release_command is None:
                    return
                await self._write_carpe(
                    release_command, client, cancel_event=asyncio.Event(),
                    before_write=mark_released,
                )

        if (context := current_command_context()) is not None and context.group_id is not None:
            async def paired_release(_operation: object) -> None:
                await release()
            context.paired_abort_stop = paired_release

        count, interval = self.motor_pulse_settings()
        if favorite:
            interval = self._app_timing.favorite_interval_ms
            # HA's default bound; an explicitly held favorite owns its duration.
            duration_ms = 30_000 if duration_ms is None else duration_ms
        if duration_ms is not None:
            count = self.timed_move_repeat_count(duration_ms, interval)
        timeout = asyncio.timeout(None if duration_ms is None else duration_ms / 1000)
        async with self.releasing(release):
            try:
                async with timeout:
                    if favorite and self._app_timing.favorite_initial_delay_ms:
                        await self._write_carpe(command, client, before_write=mark_attempted)
                        await asyncio.sleep(self._app_timing.favorite_initial_delay_ms / 1000)
                    await self._write_carpe(
                        command, client, count, interval, before_write=mark_attempted,
                    )
            except TimeoutError:
                if not timeout.expired():
                    raise

    def _raw_release_command(self, *, favorite: bool) -> bytes | None:
        return self._stop_command

    async def move_selected_sections(
        self, sections: frozenset[str], up: bool, duration_ms: int | None = None,
    ) -> None:
        if not self._uses_raw_references:
            raise self.not_supported("selected-section movement")
        if sections.difference(self.simultaneous_movement_axes):
            raise self.not_supported("the selected motor sections")
        await self._carpe_move(selected_sections_frame(sections, up), duration_ms=duration_ms)

    async def _start_carpe_notifications(self) -> None:
        """Read exact reference fields without deriving angles or mattress state."""
        client = self.client
        if client is None or not client.is_connected:
            return
        carpe_diem = self._profile is LinakProfile.CARPE_DIEM
        if carpe_diem and not self._capabilities.discovery_complete:
            raise BedNotConnectedError()

        def raw_handler(uuid: str) -> Callable[[Any, bytearray], None]:
            def handle(_: Any, data: bytearray) -> None:
                if self.client is client:
                    self.forward_raw_notification(uuid, bytes(data))
                    self._raw_protocol_data[uuid] = data.hex()
                    if uuid == LINAK_TIMER_CHAR_UUID:
                        self._handle_timer_data(data)
                    elif uuid == LINAK_CONFIG_CHAR_UUID:
                        self._handle_config_data(bytes(data))
            return handle

        async def subscribe(uuid: str) -> bool:
            return await self._subscribe_protocol_characteristic(uuid, raw_handler(uuid), expected_client=client)

        async def subscribe_timer() -> None:
            if not (self._timer_candidate and self._capabilities.actuator_mask):
                return
            try:
                ready = await subscribe(LINAK_TIMER_CHAR_UUID)
            except TimeoutError:
                if not carpe_diem:
                    raise
                _LOGGER.debug("Carpe Diem timer notification setup timed out")
                return
            if ready:
                self._capabilities = replace(
                    self._capabilities, model_variant=LinakModelVariant.ADVANCED_WITH_ALARM, timer_supported=True,
                )
                self._publish_capability_state()

        if carpe_diem:
            await subscribe_timer()
            if not await subscribe(LINAK_CONFIG_CHAR_UUID):
                raise BedNotConnectedError()
        name = await self._read_protocol_characteristic(
            LINAK_DEVICE_NAME_UUID,
            lambda data: raw_handler(LINAK_DEVICE_NAME_UUID)(None, bytearray(data)),
            expected_client=client,
        )
        if carpe_diem:
            if name is None:
                raise BedNotConnectedError()
            position_specs = (
                [self._back_position_spec(), self._legs_position_spec(), self._head_position_spec(),
                 self._feet_position_spec(), self._base_position_spec()]
                if self._capabilities.actuator_mask else []
            )
        else:
            await subscribe(LINAK_CONFIG_CHAR_UUID)
            await subscribe_timer()
            position_specs = self._build_position_characteristics(self._coordinator.motor_count)
        for spec in position_specs:
            def handle(_: Any, data: bytearray, axis: str = spec.source_name, uuid: str = spec.uuid) -> None:
                if self.client is not client:
                    return
                self.forward_raw_notification(uuid, bytes(data))
                reference = decode_reference(data, carpe_diem=True)
                keys = _AxisKeys.of(axis)
                self.forward_controller_state_updates(
                    keys.extension(reference.extension), keys.reported_speed(reference.speed),
                    keys.raw_speed(reference.raw_speed), keys.status_flags(reference.status_flags),
                    keys.sls(reference.sls), keys.end_position_up(reference.end_position_up),
                    keys.end_position_down(reference.end_position_down),
                    keys.position_lost(reference.position_lost),
                )
            ready = await self._subscribe_protocol_characteristic(spec.uuid, handle, expected_client=client)
            if carpe_diem and not ready:
                raise BedNotConnectedError()
            await self._read_protocol_characteristic(
                spec.uuid, lambda data: handle(None, bytearray(data)), expected_client=client,
            )
        if self._capabilities.model_variant in {LinakModelVariant.ADVANCED, LinakModelVariant.ADVANCED_WITH_ALARM}:
            def error(_: Any, data: bytearray) -> None:
                if self.client is client:
                    self.forward_raw_notification(LINAK_ERROR_CHAR_UUID, bytes(data))
                    self._handle_error_data(data)
            ready = await self._subscribe_protocol_characteristic(
                LINAK_ERROR_CHAR_UUID, error, expected_client=client,
            )
            if carpe_diem and not ready:
                raise BedNotConnectedError()
            await self._read_protocol_characteristic(
                LINAK_ERROR_CHAR_UUID, lambda data: error(None, bytearray(data)), expected_client=client,
            )

    @property
    def supports_preset_flat(self) -> bool:
        """Return True for the app's native held flat/init-down command."""
        return True

    @property
    def supports_lights(self) -> bool:
        """Return True - Linak beds support under-bed lighting."""
        return True

    @property
    def light_state_starts_off(self) -> bool:
        return not self._uses_raw_references

    @property
    def supports_discrete_light_control(self) -> bool:
        """Expose hardware-verified AUX on/off for the modern profile (issue #615)."""
        return self._profile is LinakProfile.BED_CONTROL

    @property
    def supports_explicit_light_on_control(self) -> bool:
        """The older AA and Tempur apps switch the light with separate on and off frames.

        Their choices keep the toggle button of the current apps; the opt-in
        light entity sends these frames instead of guessing with a toggle.
        """
        return self.supports_discrete_light_control or self._profile in {
            LinakProfile.AA_CONTROL_MY_BED, LinakProfile.TEMPUR_RELAX,
        }

    @property
    def supports_explicit_light_off_control(self) -> bool:
        return self.supports_explicit_light_on_control

    @property
    def supports_memory_presets(self) -> bool:
        """Return whether the resolved app profile exposes memory recall."""
        return self.memory_slot_count > 0

    @property
    def auto_stops_on_idle(self) -> bool:
        """Require the selected profile's movement cleanup.

        Bed Control uses FF00; Tempur selects STOP or wake from primary flags.
        0000 is all-down, so it must never be substituted for cleanup.
        """
        return False

    @property
    def position_seek_policy(self) -> PositionSeekPolicy:
        """Return Linak's lower-endpoint-aware seek policy."""
        return LinakPositionSeekPolicy(self)

    @property
    def passive_position_reconciliation_interval(self) -> float | None:
        """Return a low-frequency idle read interval for out-of-band movement."""
        if not self.supports_position_feedback:
            return None
        return LINAK_PASSIVE_POSITION_RECONCILIATION_INTERVAL_S

    @property
    def allow_position_polling_during_commands(self) -> bool:
        """Return False - position reads can interrupt Linak's pulse stream."""
        return False

    @property
    def memory_slot_count(self) -> int:
        """Return the resolved app-visible memory capacity."""
        return self._capabilities.memory_slots

    @property
    def supports_memory_programming(self) -> bool:
        """Return True - Linak beds support programming memory positions."""
        return self.memory_slot_count > 0

    @property
    def supports_position_feedback(self) -> bool:
        """Return whether an advanced Bed Control mask selected reference outputs."""
        return (
            not self._uses_raw_references
            and super().supports_position_feedback
            and bool(self._capabilities.position_axes)
        )

    @property
    def requires_notification_channel(self) -> bool:
        """Keep protocol error/timer notifications active without angle sensing."""
        return True

    @property
    def supports_preset_both_up(self) -> bool:
        """Return True for the native held all-up command."""
        return self._profile is not LinakProfile.PERFORMANCE

    @property
    def supports_massage(self) -> bool:
        """Return True because both reachable Linak app profiles expose massage."""
        return True

    @property
    def auto_enable_massage(self) -> bool:
        """Legacy Performance is a massage-specific profile; Bed Control is configured."""
        return self._profile is LinakProfile.PERFORMANCE

    @property
    def supports_massage_off_control(self) -> bool:
        """Return whether the selected app profile defines an all-off command."""
        return self._profile is not LinakProfile.PERFORMANCE

    @property
    def supports_massage_toggle_control(self) -> bool:
        """Return True because both app profiles expose a start/toggle action."""
        return True

    @property
    def supports_massage_intensity_step_control(self) -> bool:
        """Return whether the profile exposes all-zone intensity steps."""
        return self._profile is not LinakProfile.PERFORMANCE

    @property
    def supports_head_massage_toggle_control(self) -> bool:
        """Return whether the profile exposes app-reachable zone selection."""
        return self._profile is not LinakProfile.PERFORMANCE

    @property
    def supports_foot_massage_toggle_control(self) -> bool:
        """Return whether the profile exposes app-reachable zone selection."""
        return self._profile is not LinakProfile.PERFORMANCE

    @property
    def supports_massage_mode_step_control(self) -> bool:
        """Return True for the wave-mode toggle reachable in both profiles."""
        return True

    @property
    def supports_massage_wave_frequency_control(self) -> bool:
        """Return whether legacy Performance exposes wave-frequency steps."""
        return self._profile is LinakProfile.PERFORMANCE

    @property
    def supports_impulse_control(self) -> bool:
        """Return whether legacy Performance exposes impulse mode."""
        return self._profile is LinakProfile.PERFORMANCE

    @property
    def supports_reset_defaults(self) -> bool:
        """Return True because both BLE app profiles expose reset."""
        return True

    @property
    def supports_factory_reset(self) -> bool:
        """Return whether the direct-BLE Bed Connect path exposes factory reset."""
        return self._profile is LinakProfile.BED_CONTROL

    @property
    def supports_wake_control(self) -> bool:
        """Return whether modern Bed Control exposes its wake command."""
        return self._profile is LinakProfile.BED_CONTROL

    @property
    def supports_automatic_drive(self) -> bool:
        """Return whether this route exposes automatic-drive config."""
        if self._profile is LinakProfile.AA_CONTROL_MY_BED:
            return self.supports_alarm
        return self._profile is LinakProfile.BED_CONTROL

    @property
    def has_bed_height_support(self) -> bool:
        """Return whether the advanced mask exposes the BASE actuator."""
        return not self._uses_raw_references and "base" in self._capabilities.position_axes

    @property
    def supports_alarm(self) -> bool:
        """Return whether timer subscription promoted this advanced model."""
        return not self._uses_raw_references and self._capabilities.timer_supported

    @property
    def supports_device_rename(self) -> bool:
        """Return whether the modern Bed Control profile exposes Generic Access rename."""
        return self._profile not in {LinakProfile.PERFORMANCE, LinakProfile.CARPE_DIEM}

    @property
    def disconnects_after_rename(self) -> bool:
        """The AA controller releases its own writing session."""
        return self._profile is not LinakProfile.AA_CONTROL_MY_BED

    def validate_device_rename(self, name: str) -> None:
        if self._profile is LinakProfile.AA_CONTROL_MY_BED:
            if not name or len(name.encode("utf-16-le")) // 2 > 17:
                raise ValueError("Use a name of 1 to 17 UTF-16 code units")
            return
        if not name or len(name.encode()) > 17:
            raise ValueError("Use a name of 1 to 17 characters. Accented letters and symbols count as two or more")

    @property
    def supports_simultaneous_movement(self) -> bool:
        """Return whether the profile exposes two-section movement."""
        if self._uses_raw_references:
            return len(self.simultaneous_movement_axes) >= 2
        if self._profile is LinakProfile.AA_CONTROL_MY_BED:
            return self._capabilities.discovery_complete and (
                self._capabilities.model_variant is LinakModelVariant.STANDARD or self._has_resolved_mask
            )
        return self._profile is LinakProfile.BED_CONTROL

    @property
    def _has_resolved_mask(self) -> bool:
        return (
            self._capabilities.actuator_mask is not None
            and not self._capabilities.actuator_mask_inferred
        )

    @property
    def simultaneous_movement_axes(self) -> tuple[str, ...]:
        """Return only axes exposed by the resolved model or configured layout."""
        if self._uses_raw_references:
            return tuple(spec.key for spec in super().motor_control_specs)
        if not self.supports_simultaneous_movement:
            return ()
        if self._profile is LinakProfile.AA_CONTROL_MY_BED:
            # A receiver without reported axes moves the configured motors.
            axes = self._capabilities.position_axes or tuple(
                spec.key for spec in super().motor_control_specs
            )
            return ("back", "legs", *(axis for axis in axes if axis not in {"back", "legs"}))
        if self._capabilities.position_axes:
            return self._capabilities.position_axes
        return tuple(
            "base" if spec.key == "bed_height" else spec.key for spec in super().motor_control_specs
        )

    def validate_simultaneous_directions(self, first_up: bool, second_up: bool) -> None:
        """Enforce the AA app's same-direction movement table."""
        if self._uses_raw_references and first_up != second_up:
            raise self.not_supported("opposite-direction grouped movement")
        if self._profile is LinakProfile.AA_CONTROL_MY_BED and first_up != second_up:
            raise invalid("linak_aa_same_direction")

    async def prepare_simultaneous_movement(self) -> None:
        """Finish authentication-deferred AA discovery before capability checks."""
        if self._profile is LinakProfile.AA_CONTROL_MY_BED and self._capability_discovery_deferred:
            async def prepare(controller: BedController) -> None:
                if controller is not self:
                    raise BedNotConnectedError
                await self._await_control_ready(expected_client=self.client)

            # Readiness sends STOP probes, so it must share the movement lane.
            await self._coordinator.async_execute_controller_query(
                prepare, skip_disconnect=True,
            )

    @property
    def binds_grouped_abort_to_session(self) -> bool:
        """Whether paired grouped-motion cleanup requires the admitted session."""
        return self._uses_raw_references or self._profile is LinakProfile.AA_CONTROL_MY_BED

    @property
    def paired_abort_requires_registered_stop(self) -> bool:
        """Carpe cleanup is a no-op until its own movement attempts a write."""
        return self._uses_raw_references

    @property
    def _stop_command(self) -> bytes:
        """Return the profile-specific release frame."""
        if self._profile is LinakProfile.PERFORMANCE:
            return LinakCommands.PERFORMANCE_RELEASE
        return LinakCommands.MOVE_STOP

    def motor_pulse_settings(self) -> tuple[int, int]:
        """Use the legacy app's 300 ms cadence without changing hold duration."""
        if self._uses_raw_references:
            refresh = self._app_timing.hold_interval_ms
            return self.leased_hold_refreshes(refresh) or super().motor_pulse_settings()[0], refresh
        refresh = (
            LINAK_PERFORMANCE_HOLD_INTERVAL_MS
            if self._profile is LinakProfile.PERFORMANCE
            else LINAK_BED_CONTROL_HOLD_INTERVAL_MS
        )
        if (count := self.leased_hold_refreshes(refresh)) is not None:
            return count, refresh
        pulse_count, pulse_delay = super().motor_pulse_settings()
        if self._profile is not LinakProfile.PERFORMANCE:
            return pulse_count, pulse_delay
        duration_ms = max(0, pulse_count - 1) * pulse_delay
        adjusted_count = max(
            1,
            (duration_ms + LINAK_PERFORMANCE_HOLD_INTERVAL_MS - 1)
            // LINAK_PERFORMANCE_HOLD_INTERVAL_MS
            + 1,
        )
        return adjusted_count, LINAK_PERFORMANCE_HOLD_INTERVAL_MS

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        """Return the resolved profile, model variant, mask, and alarm state."""
        event = self._aa_timer_event
        return {
            **self._capabilities.as_dict(),
            "position_axes": list(self._capabilities.position_axes),
            "timer_candidate": self._timer_candidate,
            **({"raw_gatt": dict(self._raw_protocol_data)} if self._uses_raw_references else {}),
            **({"timer": dict(self._carpe_timer_diagnostics)} if self._carpe_timer_diagnostics else {}),
            **({"timer_event": {
                "status": event.status, "timer_index": event.timer_index, "error_code": event.error_code,
            }} if event is not None else {}),
        }

    @property
    def persisted_app_state(self) -> Mapping[str, object] | None:
        if self._profile is not LinakProfile.AA_CONTROL_MY_BED:
            return None
        selection = self._aa_massage_selection
        return {"massage_selection": selection} if selection is not None else {}

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        selection = state.get("massage_selection")
        self._aa_massage_selection = selection if isinstance(selection, str) and selection in {
            "back", "legs", "both",
        } else None

    async def async_on_connect(self, session: ControllerSession) -> None:
        """Subscribe, then persist a model resolution the subscription completed."""
        await session.async_start_notify()
        session.persist_capability_snapshot()

    @property
    def capability_snapshot_policy(self) -> CapabilitySnapshotPolicy:
        # A cold link can defer its actuator mask and timer channel until the
        # first command, so the snapshot is also reconciled after operations.
        return CapabilitySnapshotPolicy(
            after_operations=True,
            deferred_reload=self._profile is LinakProfile.AA_CONTROL_MY_BED,
        )

    def capability_snapshot(self) -> dict[str, Any] | None:
        """Return a serializable snapshot for offline entity gating, once resolved."""
        if self._uses_raw_references:
            return None
        snapshot = self._capabilities.as_dict()
        return snapshot if snapshot.get("discovery_complete") is True else None

    @property
    def controller_entity_discovery_complete(self) -> bool:
        """Return whether model-dependent entity capabilities are resolved."""
        return self._capabilities.discovery_complete

    def _publish_capability_state(self) -> None:
        """Publish capability state used by diagnostics entities."""
        self.forward_controller_state_updates(
            PROFILE(self._profile.value),
            LINAK_MODEL_VARIANT(
                self._profile.value
                if self._profile is LinakProfile.PERFORMANCE
                else self._capabilities.model_variant.value
            ),
            ACTUATOR_MASK(self._capabilities.actuator_mask),
            POSITION_AXES(list(self._capabilities.position_axes)),
            ALARM_SUPPORTED(self._capabilities.timer_supported),
        )

    def _has_service(self, uuid: str) -> bool:
        """Return whether the connected GATT collection contains a service UUID."""
        if self.client is None or self.client.services is None:
            return False
        services = self.client.services
        getter = getattr(services, "get_service", None)
        if callable(getter):
            try:
                return getter(uuid) is not None
            except KeyError, BleakError:
                pass
        return any(
            str(getattr(service, "uuid", "")).lower() == uuid.lower() for service in services
        )

    def _has_characteristic(self, uuid: str) -> bool:
        """Return whether the connected GATT collection contains a characteristic UUID."""
        if self.client is None or self.client.services is None:
            return False
        try:
            return self.client.services.get_characteristic(uuid) is not None
        except BleakError:
            # Duplicate UUIDs across services still prove the characteristic exists.
            return True

    def _inferred_capabilities(self) -> LinakCapabilitySnapshot:
        """Infer reference axes from the configured motor layout, as 3.x did.

        Used only when the controller has the position service but its mask
        read fails. Both mask outcomes for that service (TD3 and Advanced)
        expose four memories, so only the axis set is an inference.
        """
        motor_count = self._coordinator.motor_count
        axes = ["back", "legs"]
        if motor_count >= 3:
            axes.append("head")
        if motor_count >= 4:
            axes.append("feet")
        uuids = {
            "back": LINAK_POSITION_BACK_UUID,
            "legs": LINAK_POSITION_LEG_UUID,
            "head": LINAK_POSITION_HEAD_UUID,
            "feet": LINAK_POSITION_FEET_UUID,
        }
        mask = 0
        for axis in axes:
            if self._has_characteristic(uuids[axis]):
                mask |= LINAK_AXIS_MASKS[axis]
        return LinakCapabilitySnapshot(
            profile=self._profile,
            model_variant=LinakModelVariant.ADVANCED if mask else LinakModelVariant.TD3,
            actuator_mask=mask,
            discovery_complete=True,
            actuator_mask_inferred=True,
        )

    def _handle_unreadable_mask(self, err: Exception) -> None:
        """Keep a mask-backed cache, otherwise fall back to the motor layout."""
        if self._uses_raw_references:
            self._capabilities = LinakCapabilitySnapshot(profile=self._profile)
            self._capability_discovery_deferred = True
            return
        cached = self._capabilities
        # Timer promotion can complete a snapshot without any mask read.
        if (
            cached.discovery_complete
            and cached.actuator_mask is not None
            and not cached.actuator_mask_inferred
        ):
            _LOGGER.warning(
                "Could not read Linak capability mask for %s; retaining cached capabilities: %s",
                self._coordinator.address,
                err,
            )
            return
        self._capabilities = self._inferred_capabilities()
        _LOGGER.warning(
            "Could not read Linak capability mask for %s (%s); using configured "
            "%d-motor layout with position axes: %s",
            self._coordinator.address,
            str(err) or type(err).__name__,
            self._coordinator.motor_count,
            ", ".join(self._capabilities.position_axes) or "none",
        )

    async def _async_encrypt_proxy_link(self) -> None:
        """Have an ESPHome proxy encrypt the link instead of waiting for the bed.

        The controller refuses every read, write and subscription until the
        link is encrypted. An ESP32 proxy holding the bond encrypts only when
        the controller asks. Measured on two Advanced controllers, it asks about
        two seconds after a connect, about ten seconds after a disconnect when
        the reconnect is quick, and not at all while its under-bed light is on.
        Asked directly, the proxy encrypts in 0.2 to 0.3 seconds in every case.
        Other adapters keep the readiness retry.

        With a stored bond the proxy only re-encrypts. A controller that no
        longer lists the proxy then keeps refusing it once its pairing window
        closes, however often the bed is power-cycled. So the first connection
        inside a window removes the stored bond, which makes the proxy drop the
        link, and the retry pairs anew. The controller accepts a new pairing
        from any adapter that can connect.
        """
        client = self.client
        if self._link_encryption_requested or client is None or not client.is_connected:
            return
        path = async_path_for_source(self._coordinator.hass, client_source(client))
        if not is_esphome_proxy_path(path):
            return
        self._link_encryption_requested = True
        started = monotonic()
        if self._proxy_bond_needs_renewal(path.source):
            try:
                async with asyncio.timeout(LINAK_LINK_ENCRYPTION_TIMEOUT_S):
                    await client.unpair()
            except (BleakError, TimeoutError, NotImplementedError, TypeError):
                # Nothing was stored, so the request below pairs anew.
                pass
            else:
                raise BleakError(
                    f"Removed the proxy's stored bond with {self._coordinator.address} "
                    "inside its pairing window; reconnecting to pair anew"
                )
        try:
            async with asyncio.timeout(LINAK_LINK_ENCRYPTION_TIMEOUT_S):
                await client.pair()
        except (BleakError, TimeoutError, NotImplementedError, TypeError) as err:
            # The controller may still ask for encryption itself, which the
            # readiness retry waits for.
            _LOGGER.debug(
                "Proxy did not encrypt the link to %s after %.2fs: %s",
                self._coordinator.address,
                monotonic() - started,
                str(err) or type(err).__name__,
            )
            return
        _LOGGER.debug(
            "Proxy encrypted the link to %s in %.2fs",
            self._coordinator.address,
            monotonic() - started,
        )

    def _proxy_bond_needs_renewal(self, source: str) -> bool:
        """Return whether this proxy should pair anew: once per pairing window."""
        hass = self._coordinator.hass
        address = self._coordinator.address
        info = bluetooth.async_last_service_info(hass, address, connectable=True)
        if info is None or not advertises_pairing_window(info.raw):
            return False
        renewed = domain_registry(hass, _RENEWED_PROXY_BONDS, dict)
        now = monotonic()
        last = renewed.get((address, source))
        if last is not None and now - last < LINAK_PAIRING_WINDOW_S:
            return False
        renewed[(address, source)] = now
        return True

    async def async_discover_capabilities(self) -> None:
        """Resolve Standard, TD3, and Advanced from services and mask byte 0."""
        # The controller refuses the mask read below on an unencrypted link.
        if self._profile is not LinakProfile.CARPE_DIEM:
            await self._async_encrypt_proxy_link()
        if self._profile is LinakProfile.PERFORMANCE:
            self._capability_discovery_deferred = False
            self._publish_capability_state()
            return
        client = self.client
        if client is None or not client.is_connected:
            return

        self._capability_discovery_deferred = False
        self._mask_client = None
        self._aa_timer_client = None
        self._aa_timer_event = None
        if not self._has_service(LINAK_POSITION_SERVICE_UUID):
            self._capabilities = LinakCapabilitySnapshot(
                profile=self._profile,
                model_variant=LinakModelVariant.STANDARD,
                discovery_complete=True,
            )
            if self._profile is LinakProfile.AA_CONTROL_MY_BED:
                self._mask_client = client
            self._timer_candidate = False
            self._publish_capability_state()
            return

        self._timer_candidate = self._has_service(LINAK_TIMER_SERVICE_UUID)
        try:
            async with asyncio.timeout(LINAK_CAPABILITY_MASK_READ_TIMEOUT_S):
                async with self._ble_lock:
                    if self.client is not client:
                        return
                    data = await client.read_gatt_char(LINAK_POSITION_MASK_UUID)
            if not data:
                raise ValueError("Linak capability mask is empty")
        except asyncio.CancelledError:
            if self.client is client:
                self._capability_discovery_deferred = True
            raise
        except BleakError as err:
            if self._is_authentication_window_error(err):
                self._capability_discovery_deferred = True
                _LOGGER.debug(
                    "Deferring Linak capability-mask discovery until control is ready: %s",
                    err,
                )
            else:
                self._handle_unreadable_mask(err)
            self._publish_capability_state()
            return
        except (TimeoutError, ValueError) as err:
            self._handle_unreadable_mask(err)
            self._publish_capability_state()
            return

        if self.client is not client:
            return
        self._mask_client = client
        mask = data[0]
        self._capabilities = LinakCapabilitySnapshot(
            profile=self._profile,
            model_variant=(LinakModelVariant.TD3 if mask == 0 else LinakModelVariant.ADVANCED),
            actuator_mask=mask,
            discovery_complete=True,
        )
        self._publish_capability_state()

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        """Expose parsed speed, errors, and timer state."""
        specs: list[ControllerStateSensorSpec] = []
        if self._profile is not LinakProfile.PERFORMANCE:
            specs.append(
                ControllerStateSensorSpec(
                    key="linak_protocol_error",
                    translation_key="linak_protocol_error",
                    state_key=PROTOCOL_ERROR,
                    icon="mdi:alert-circle-outline",
                    attribute_keys=(
                        PROTOCOL_ERROR_CODE,
                        PROTOCOL_ERROR_PAYLOAD,
                    ),
                    entity_registry_enabled_default=False,
                )
            )
        for axis in self._capabilities.position_axes:
            specs.append(
                ControllerStateSensorSpec(
                    key=f"linak_{axis}_reported_speed",
                    translation_key=f"linak_{axis}_reported_speed",
                    state_key=_AxisKeys.of(axis).reported_speed,
                    icon="mdi:speedometer",
                    attribute_keys=(
                        tuple(key for key in _AxisKeys.of(axis).attributes if key != _AxisKeys.of(axis).speed_direction)
                        if self._uses_raw_references else _AxisKeys.of(axis).attributes
                    ),
                    entity_registry_enabled_default=False,
                    suggested_display_precision=3,
                )
            )
        if self.supports_alarm:
            specs.append(
                ControllerStateSensorSpec(
                    key="linak_alarm_status",
                    translation_key="linak_alarm_status",
                    state_key=ALARM_STATUS,
                    icon="mdi:alarm",
                    attribute_keys=(
                        ALARM_TIMER_INDEX,
                        ALARM_ENABLED,
                        ALARM_SECONDS,
                        ALARM_FIRST_ACTION,
                        ALARM_LIFETIME,
                        ALARM_PAUSE,
                        ALARM_ERROR_CODE,
                    ),
                    entity_registry_enabled_default=False,
                )
            )
        return tuple(specs)

    @property
    def controller_state_binary_sensor_specs(
        self,
    ) -> tuple[ControllerStateBinarySensorSpec, ...]:
        """Expose one aggregate position-lost diagnostic."""
        if self._uses_raw_references or not self._capabilities.position_axes:
            return ()
        return (
            ControllerStateBinarySensorSpec(
                key="linak_position_feedback_fault",
                translation_key="linak_position_feedback_fault",
                state_key=POSITION_FEEDBACK_FAULT,
                icon="mdi:alert",
                attribute_keys=(FAULT_AXES,),
                entity_registry_enabled_default=True,
            ),
        )

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        """Return sliders only for reference-output axes with calibrated angles."""
        if self._uses_raw_references:
            return ()
        return tuple(
            build_position_number_spec(
                axis,
                max_value=self._coordinator.get_max_angle(axis),
                unit=POSITION_UNIT_DEGREES,
            )
            for axis in self._capabilities.position_axes
            if axis in {"back", "legs", "head", "feet"}
        )

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        """Use the app layout or live mask, preserving controller-owned timed release."""
        if self._uses_raw_references:
            specs: list[MotorControlSpec] = []
            for spec in super().motor_control_specs:
                async def timed_move(
                    controller: BedController, up: bool, duration_ms: int, *, axis: str = spec.key,
                ) -> None:
                    if not isinstance(controller, LinakController):
                        raise BedNotConnectedError
                    await controller.move_selected_sections(frozenset({axis}), up, duration_ms)

                specs.append(replace(spec, timed_move_fn=timed_move))
            return tuple(specs)
        if not self._capabilities.position_axes:
            return super().motor_control_specs
        specs: list[MotorControlSpec] = []
        for axis in self._capabilities.position_axes:
            if axis == "base":
                specs.append(
                    MotorControlSpec(
                        key="bed_height",
                        translation_key="bed_height",
                        open_fn=lambda ctrl: ctrl.move_bed_height_up(),
                        close_fn=lambda ctrl: ctrl.move_bed_height_down(),
                        stop_fn=lambda ctrl: ctrl.move_bed_height_stop(),
                    )
                )
                continue
            open_fn, close_fn, stop_fn = POSITION_AXIS_COMMANDS[axis]
            specs.append(
                MotorControlSpec(
                    key=axis,
                    translation_key=axis,
                    open_fn=open_fn,
                    close_fn=close_fn,
                    stop_fn=stop_fn,
                    position_key=axis,
                    max_angle=self._coordinator.get_max_angle(axis),
                )
            )
        return tuple(specs)

    @property
    def control_characteristic_uuid(self) -> str:
        """Return the UUID of the control characteristic."""
        return LINAK_CONTROL_CHAR_UUID

    @staticmethod
    def _is_authentication_window_error(err: BleakError) -> bool:
        """Return True when Linak rejects writes during early session setup."""
        message = str(err).lower()
        return "insufficient authentication" in message or "error=5" in message

    def _make_position_handler(self, spec: LinakPositionSpec) -> Callable[[Any, bytearray], None]:
        """Build a notification callback for a Linak position characteristic."""

        def handler(_: Any, data: bytearray) -> None:
            angle = self._decode_position_data(
                spec.source_name,
                data,
                spec.max_position,
                spec.max_angle,
            )
            if angle is None:
                return

            _LOGGER.debug(
                "Notification received for %s: raw_data=%s (%d bytes)",
                spec.source_name,
                data.hex(),
                len(data),
            )
            self.forward_raw_notification(spec.uuid, bytes(data))
            self._maybe_resolve_two_motor_secondary_notification(spec)
            if self._notify_callback:
                self._notify_callback(spec.axis_name, angle)

        return handler

    def _handle_error_data(self, data: bytes | bytearray) -> None:
        """Parse and publish the control-error characteristic."""
        if self._uses_raw_references:
            self._raw_protocol_data[LINAK_ERROR_CHAR_UUID] = data.hex()
            if len(data) >= 3 and int.from_bytes(data[:2], "little") == 1:
                code = int.from_bytes(data[2:3], "little", signed=True)
                self.forward_controller_state_updates(
                    PROTOCOL_ERROR(str(code) if code else "none"),
                    PROTOCOL_ERROR_CODE(code), PROTOCOL_ERROR_PAYLOAD(bytes(data[2:]).hex()),
                )
            return

        try:
            error = decode_error(data)
        except ValueError as err:
            _LOGGER.warning("Ignoring invalid Linak error payload %s: %s", bytes(data).hex(), err)
            return
        if error is None:
            self.forward_controller_state_updates(
                PROTOCOL_ERROR("none"),
                PROTOCOL_ERROR_CODE(0),
                PROTOCOL_ERROR_PAYLOAD(""),
            )
            return
        self.forward_controller_state_updates(
            PROTOCOL_ERROR(error.name),
            PROTOCOL_ERROR_CODE(error.code),
            PROTOCOL_ERROR_PAYLOAD(error.payload.hex()),
        )

    def _make_error_handler(self) -> Callable[[Any, bytearray], None]:
        """Build the control-error notification handler."""
        client = self.client

        def handler(_: Any, data: bytearray) -> None:
            aa_control = self._profile is LinakProfile.AA_CONTROL_MY_BED
            if aa_control and self.client is not client:
                return
            self.forward_raw_notification(LINAK_ERROR_CHAR_UUID, bytes(data))
            if aa_control and len(data) >= 2 and int.from_bytes(data[:2], "little") != 1:
                # AA Control My Bed 4.0.5 reports a fault it cannot name.
                self.forward_controller_state_updates(
                    PROTOCOL_ERROR("unspecified_fault"),
                    PROTOCOL_ERROR_CODE(None),
                    PROTOCOL_ERROR_PAYLOAD(bytes(data).hex()),
                )
                return
            if aa_control and len(data) >= 3 and data[2] not in LINAK_ERROR_NAMES:
                # A code the app does not know ends the fault, like code zero.
                data = bytearray(b"\x01\x00\x00")
            self._handle_error_data(data)

        return handler

    def _make_performance_notify_handler(self) -> Callable[[Any, bytearray], None]:
        """Forward legacy notifications without inventing payload semantics."""

        def handler(_: Any, data: bytearray) -> None:
            self.forward_raw_notification(LINAK_ERROR_CHAR_UUID, bytes(data))

        return handler

    def _handle_config_data(self, data: bytes) -> None:
        """Profile hook for received configuration bytes."""

    def _make_config_handler(self) -> Callable[[Any, bytearray], None]:
        """Build the raw configuration notification handler."""

        def handler(_: Any, data: bytearray) -> None:
            self.forward_raw_notification(LINAK_CONFIG_CHAR_UUID, bytes(data))

        return handler

    def _handle_timer_data(self, data: bytes | bytearray) -> None:
        """Parse and publish timer info and lifecycle events."""
        if self._profile is LinakProfile.CARPE_DIEM:
            if data:
                self._record_carpe_timer(bytes(data))
            return
        aa_control = self._profile is LinakProfile.AA_CONTROL_MY_BED
        try:
            timer = decode_timer(data, signed_info=aa_control)
        except ValueError as err:
            _LOGGER.warning("Ignoring invalid Linak timer payload %s: %s", bytes(data).hex(), err)
            return
        if aa_control and timer.enabled is None:
            self._aa_timer_event = timer
            return
        self._publish_timer_state(timer)

    def _publish_timer_state(self, timer: LinakTimerState) -> None:
        self._timer_revision += 1
        first_action = timer.first_action
        self.forward_controller_state_updates(
            ALARM_STATUS(timer.status),
            ALARM_TIMER_INDEX(timer.timer_index),
            ALARM_ENABLED(timer.enabled),
            ALARM_SECONDS(timer.seconds),
            ALARM_FIRST_ACTION(first_action.action.value if first_action is not None else None),
            ALARM_LIFETIME(first_action.lifetime if first_action is not None else None),
            ALARM_PAUSE(first_action.pause if first_action is not None else None),
            ALARM_ERROR_CODE(timer.error_code),
        )

    def _record_carpe_timer(self, data: bytes) -> None:
        try:
            event = timer_notification(data)
            if event["kind"] == "GET_TIMER1":
                self._carpe_timer_diagnostics["info"] = timer_info(data)
            else:
                self._carpe_timer_diagnostics["event"] = event
        except ArtifactParseError as error:
            self._carpe_timer_diagnostics["parse_error"] = error.kind
        else:
            self._carpe_timer_diagnostics.pop("parse_error", None)

    def _make_timer_handler(self) -> Callable[[Any, bytearray], None]:
        """Build the timer notification handler."""

        client = self.client

        def handler(_: Any, data: bytearray) -> None:
            if self._profile is LinakProfile.AA_CONTROL_MY_BED and (self.client is not client or not data):
                return
            self.forward_raw_notification(LINAK_TIMER_CHAR_UUID, bytes(data))
            self._handle_timer_data(data)

        return handler

    async def _subscribe_protocol_characteristic(
        self,
        uuid: str,
        handler: Callable[[Any, bytearray], None],
        *,
        expected_client: BleakClient | None = None,
    ) -> bool:
        """Subscribe once to a non-position protocol characteristic."""
        if uuid in self._protocol_notification_uuids and (
            expected_client is None
            or (
                (self._uses_raw_references or self._profile is LinakProfile.AA_CONTROL_MY_BED)
                and self._protocol_notification_clients.get(uuid) is expected_client
            )
        ):
            return True
        if self.client is None or not self.client.is_connected:
            return False
        try:
            async with self._ble_lock:
                if expected_client is not None and self.client is not expected_client:
                    return False
                await self.client.start_notify(uuid, handler)
        except BleakError as err:
            if self._is_authentication_window_error(err):
                self._deferred_protocol_notifications.add(uuid)
                _LOGGER.debug(
                    "Deferring Linak characteristic %s until control is ready: %s",
                    uuid,
                    err,
                )
                return False
            self._deferred_protocol_notifications.discard(uuid)
            _LOGGER.debug("Could not subscribe to Linak characteristic %s: %s", uuid, err)
            return False
        if expected_client is not None and self.client is not expected_client:
            return False
        self._protocol_notification_uuids.add(uuid)
        if expected_client is not None:
            self._protocol_notification_clients[uuid] = expected_client
        self._deferred_protocol_notifications.discard(uuid)
        return True

    async def _read_protocol_characteristic(
        self,
        uuid: str,
        handler: Callable[[bytes | bytearray], None] | None = None,
        *,
        expected_client: BleakClient | None = None,
    ) -> bytes | bytearray | None:
        """Make a bounded, best-effort protocol read."""
        client = expected_client or self.client
        if client is None or not client.is_connected:
            return None
        try:
            async with asyncio.timeout(LINAK_PROTOCOL_READ_TIMEOUT_S):
                async with self._ble_lock:
                    if self.client is not client:
                        return None
                    data = await client.read_gatt_char(uuid)
        except (BleakError, TimeoutError) as err:
            _LOGGER.debug("Could not read Linak characteristic %s: %s", uuid, err)
            return None
        if self.client is not client:
            return None
        if data and handler is not None:
            handler(data)
        return data

    async def _start_protocol_notifications(self) -> None:
        """Start mandatory error/config and conditional timer channels."""
        aa_control = self._profile is LinakProfile.AA_CONTROL_MY_BED
        client = self.client
        error_handler = (
            self._make_performance_notify_handler()
            if self._profile is LinakProfile.PERFORMANCE
            else self._make_error_handler()
        )
        error_ready = await self._subscribe_protocol_characteristic(
            LINAK_ERROR_CHAR_UUID,
            error_handler,
            expected_client=client if aa_control else None,
        )
        # AA Control My Bed reads the report only on Advanced receivers.
        reads_error = self._profile is not LinakProfile.PERFORMANCE and (
            not aa_control
            or self._mask_client is client and self._capabilities.model_variant in {
                LinakModelVariant.ADVANCED, LinakModelVariant.ADVANCED_WITH_ALARM,
            }
        )
        if error_ready and reads_error:
            await self._read_protocol_characteristic(
                LINAK_ERROR_CHAR_UUID,
                self._handle_error_data,
                expected_client=client if aa_control else None,
            )

        if self._profile is not LinakProfile.PERFORMANCE:
            await self._subscribe_protocol_characteristic(
                LINAK_CONFIG_CHAR_UUID,
                self._make_config_handler(),
            )

        if not self._timer_candidate:
            return
        if aa_control and (
            client is None
            or self._mask_client is not client
            or self._capability_discovery_deferred
            or not self._capabilities.actuator_mask
        ):
            return
        timer_ready = await self._subscribe_protocol_characteristic(
            LINAK_TIMER_CHAR_UUID,
            self._make_timer_handler(),
            expected_client=client if aa_control else None,
        )
        if not timer_ready:
            return
        if aa_control:
            self._aa_timer_client = client
        self._capabilities = LinakCapabilitySnapshot(
            profile=self._profile,
            model_variant=LinakModelVariant.ADVANCED_WITH_ALARM,
            actuator_mask=self._capabilities.actuator_mask,
            timer_supported=True,
            discovery_complete=True,
            actuator_mask_inferred=self._capabilities.actuator_mask_inferred,
        )
        self._publish_capability_state()
        await self._read_protocol_characteristic(
            LINAK_TIMER_CHAR_UUID,
            self._handle_timer_data,
            expected_client=client if aa_control else None,
        )

    def _back_position_spec(self) -> LinakPositionSpec:
        """Return the Linak back/rest position characteristic."""
        return LinakPositionSpec(
            axis_name="back",
            source_name="back",
            uuid=LINAK_POSITION_BACK_UUID,
            max_position=LINAK_BACK_MAX_POSITION,
            max_angle=self._coordinator.back_max_angle,
        )

    def _base_position_spec(self) -> LinakPositionSpec:
        """Return BASE reference output as raw bed-height feedback."""
        return LinakPositionSpec(
            axis_name="base",
            source_name="base",
            uuid=LINAK_POSITION_BASE_UUID,
            max_position=0xFFFF,
            max_angle=0,
        )

    def _legs_position_spec(self) -> LinakPositionSpec:
        """Return the default Linak legs/rest position characteristic."""
        return LinakPositionSpec(
            axis_name="legs",
            source_name="legs",
            uuid=LINAK_POSITION_LEG_UUID,
            max_position=LINAK_LEG_MAX_POSITION,
            max_angle=self._coordinator.legs_max_angle,
        )

    def _head_position_spec(self) -> LinakPositionSpec:
        """Return the Linak head/rest position characteristic."""
        return LinakPositionSpec(
            axis_name="head",
            source_name="head",
            uuid=LINAK_POSITION_HEAD_UUID,
            max_position=LINAK_HEAD_MAX_POSITION,
            max_angle=self._coordinator.head_max_angle,
        )

    def _feet_position_spec(self) -> LinakPositionSpec:
        """Return the Linak foot/rest position characteristic."""
        return LinakPositionSpec(
            axis_name="feet",
            source_name="feet",
            uuid=LINAK_POSITION_FEET_UUID,
            max_position=LINAK_FEET_MAX_POSITION,
            max_angle=self._coordinator.feet_max_angle,
        )

    def _two_motor_secondary_spec(self) -> LinakPositionSpec:
        """Return the currently resolved second actuator for a 2-motor bed."""
        return self._resolved_two_motor_secondary_spec or self._legs_position_spec()

    def _two_motor_secondary_candidates(self) -> list[LinakPositionSpec]:
        """Return candidate Linak reference outputs for the second 2-motor actuator."""
        return [
            self._legs_position_spec(),
            LinakPositionSpec(
                axis_name="legs",
                source_name="feet",
                uuid=LINAK_POSITION_FEET_UUID,
                max_position=LINAK_FEET_MAX_POSITION,
                max_angle=self._coordinator.legs_max_angle,
            ),
            LinakPositionSpec(
                axis_name="legs",
                source_name="head",
                uuid=LINAK_POSITION_HEAD_UUID,
                max_position=LINAK_HEAD_MAX_POSITION,
                max_angle=self._coordinator.legs_max_angle,
            ),
        ]

    def downward_stop_lead(self, position_key: str) -> float | None:
        """Estimate downward coast from the live signed reference speed."""
        specs = {
            "back": self._back_position_spec(),
            "legs": self._two_motor_secondary_spec(),
            "head": self._head_position_spec(),
            "feet": self._feet_position_spec(),
        }
        spec = specs.get(position_key)
        if spec is None or spec.max_position <= 0:
            return None
        raw_speed = self._coordinator.controller_state.get(_AxisKeys.of(spec.source_name).raw_speed)
        if isinstance(raw_speed, bool) or not isinstance(raw_speed, (int, float)):
            return None
        if raw_speed >= 0:
            return None
        angular_speed = abs(float(raw_speed)) * spec.max_angle / spec.max_position
        return max(
            LINAK_POSITION_SEEK_TOLERANCE,
            angular_speed * LINAK_DOWNWARD_STOP_LEAD_TIME_S,
        )

    def _build_position_characteristics(self, motor_count: int) -> list[LinakPositionSpec]:
        """Return the exact reference outputs selected by capability mask."""
        del motor_count
        specs = {
            "base": self._base_position_spec(),
            "feet": self._feet_position_spec(),
            "head": self._head_position_spec(),
            "legs": self._legs_position_spec(),
            "back": self._back_position_spec(),
        }
        return [specs[axis] for axis in self._capabilities.position_axes]

    def _build_notification_characteristics(self, motor_count: int) -> list[LinakPositionSpec]:
        """Return Linak position characteristics to subscribe for live updates."""
        return self._build_position_characteristics(motor_count)

    def _maybe_resolve_two_motor_secondary_notification(self, spec: LinakPositionSpec) -> None:
        """Lock onto the reporting second actuator for 2-motor Linak beds."""
        if self._coordinator.motor_count > 2:
            return
        if spec.axis_name != "legs":
            return
        if spec.uuid == self._two_motor_secondary_spec().uuid:
            return

        self._coordinator.hass.async_create_task(self._set_two_motor_secondary_spec(spec))

    async def _set_two_motor_secondary_spec(self, spec: LinakPositionSpec) -> None:
        """Persist the resolved second actuator for a 2-motor Linak bed."""
        current_spec = self._two_motor_secondary_spec()
        if current_spec.uuid == spec.uuid:
            return

        _LOGGER.info(
            "Resolved Linak secondary actuator for %s to %s (%s)",
            self._coordinator.address,
            spec.source_name,
            spec.uuid,
        )
        self._resolved_two_motor_secondary_spec = spec

        if self.client is None or not self.client.is_connected:
            return

        for candidate in self._two_motor_secondary_candidates():
            if candidate.uuid == spec.uuid:
                continue
            if candidate.uuid in self._active_position_notifications:
                with contextlib.suppress(BleakError):
                    await self.client.stop_notify(candidate.uuid)
            self._active_position_notifications.discard(candidate.uuid)
            self._deferred_position_notifications.discard(candidate.uuid)

        await self._ensure_position_notifications_started()

    async def _start_missing_position_notifications(
        self,
    ) -> tuple[list[str], list[str], list[str]]:
        """Start any Linak position notifications that are not already active."""
        successful: list[str] = []
        deferred: list[str] = []
        failed: list[str] = []

        if self.client is None or not self.client.is_connected:
            return successful, deferred, failed

        for spec in self._build_notification_characteristics(self._coordinator.motor_count):
            if spec.uuid in self._active_position_notifications:
                continue

            _LOGGER.debug(
                "Attempting to start notifications for %s (UUID: %s)...",
                spec.source_name,
                spec.uuid,
            )

            try:
                async with self._ble_lock:
                    await self.client.start_notify(
                        spec.uuid,
                        self._make_position_handler(spec),
                    )
            except BleakError as err:
                if self._is_authentication_window_error(err):
                    self._deferred_position_notifications.add(spec.uuid)
                    deferred.append(spec.source_name)
                    _LOGGER.debug(
                        "Deferring Linak %s notifications until control is ready: %s",
                        spec.source_name,
                        err,
                    )
                    continue

                _LOGGER.debug(
                    "Could not start notifications for %s position (UUID: %s): %s (type: %s)",
                    spec.source_name,
                    spec.uuid,
                    err,
                    type(err).__name__,
                )
                failed.append(spec.source_name)
                continue

            self._active_position_notifications.add(spec.uuid)
            self._deferred_position_notifications.discard(spec.uuid)
            successful.append(spec.source_name)
            _LOGGER.debug(
                "Successfully started notifications for %s position (UUID: %s, max_pos: %d, max_angle: %.1f°)",
                spec.source_name,
                spec.uuid,
                spec.max_position,
                spec.max_angle,
            )

        return successful, deferred, failed

    async def _ensure_position_notifications_started(self) -> None:
        """Start Linak position notifications, retrying deferred auth-window attempts."""
        if self._notify_callback is None:
            return

        successful, deferred, failed = await self._start_missing_position_notifications()

        if successful:
            _LOGGER.info(
                "Position notifications active for: %s",
                ", ".join(successful),
            )

        if deferred:
            _LOGGER.debug(
                "Linak position notifications deferred until control is ready: %s",
                ", ".join(deferred),
            )

        if failed:
            _LOGGER.warning(
                "Position notifications unavailable for: %s (bed may not support position feedback for these motors)",
                ", ".join(failed),
            )

    async def _await_control_ready(
        self, cancel_event: asyncio.Event | None = None, *, expected_client: BleakClient | None = None
    ) -> None:
        """Wait until Linak accepts control writes after a fresh BLE connect."""
        if self._profile is LinakProfile.TEMPUR_RELAX:
            expected_client = expected_client or self.client
            if expected_client is None or self.client is not expected_client or not expected_client.is_connected:
                raise BedNotConnectedError
        if self._uses_raw_references and not (
            self._profile is LinakProfile.TEMPUR_RELAX
            and (self._capability_discovery_deferred or self._deferred_protocol_notifications)
        ):
            if self.client is None or not self.client.is_connected:
                raise BedNotConnectedError
            if expected_client is not None and self.client is not expected_client:
                raise BedNotConnectedError
            return
        if self._session_ready:
            await self._finish_control_setup()
            return

        effective_cancel = cancel_event or self._coordinator.cancel_command
        # A query can be cancelled during startup, or the first command can
        # arrive long after connection. Give this request its own retry budget.
        wait_started = monotonic()
        deadline = wait_started + LINAK_CONTROL_READY_TIMEOUT_S
        attempt = 0

        def mark_ready() -> None:
            # The write helper also returns normally when cancelled without
            # writing. Only an acknowledged probe proves that control is ready.
            self._session_ready = True

        while True:
            if effective_cancel is not None and effective_cancel.is_set():
                _LOGGER.debug(
                    "Cancelled Linak readiness wait for %s",
                    self._coordinator.address,
                )
                return

            attempt += 1
            session_age = monotonic() - self._session_started_monotonic
            _LOGGER.debug(
                "Probing Linak control readiness for %s (attempt %d, session age %.2fs)",
                self._coordinator.address,
                attempt,
                session_age,
            )

            if self._deferred_position_notifications:
                await self._ensure_position_notifications_started()

            try:
                if self._profile is LinakProfile.TEMPUR_RELAX:
                    client = expected_client or self.client
                    await self._write_carpe(
                        self._stop_command, client, repeat_delay_ms=0,
                        cancel_event=cancel_event, on_write=mark_ready,
                        track_command_write=False, log_errors=False,
                    )
                    if self.client is not client or client is None or not client.is_connected:
                        self._session_ready = False
                        raise BedNotConnectedError
                else:
                    await self._write_gatt_with_retry(
                        self.control_characteristic_uuid,
                        self._stop_command,
                        repeat_count=1,
                        repeat_delay_ms=0,
                        cancel_event=cancel_event,
                        log_errors=False,
                        on_write=mark_ready,
                        expected_client=expected_client,
                        # A readiness probe only prepares the link.
                        track_command_write=False,
                    )
            except BleakError as err:
                if not self._is_authentication_window_error(err):
                    raise

                remaining = deadline - monotonic()
                if remaining <= 0:
                    _LOGGER.error(
                        "Linak control stayed unavailable for %s after %.2fs",
                        self._coordinator.address,
                        monotonic() - wait_started,
                    )
                    raise

                delay = min(LINAK_CONTROL_READY_RETRY_DELAY_S, remaining)
                _LOGGER.debug(
                    "Linak control not ready for %s yet: %s; retrying in %.2fs",
                    self._coordinator.address,
                    err,
                    delay,
                )
                await asyncio.sleep(delay)
                continue

            if not self._session_ready:
                return
            await self._finish_control_setup()
            _LOGGER.debug(
                "Linak control ready for %s after %.2fs (%d probe attempts)",
                self._coordinator.address,
                monotonic() - self._session_started_monotonic,
                attempt,
            )
            return

    async def _finish_control_setup(self) -> None:
        """Resume deferred setup even if a previous command was cancelled after its probe."""
        discovery_was_deferred = self._capability_discovery_deferred
        if discovery_was_deferred:
            await self.async_discover_capabilities()
        if self._profile is LinakProfile.TEMPUR_RELAX:
            if discovery_was_deferred or self._deferred_protocol_notifications:
                await self._start_carpe_notifications()
            return
        if discovery_was_deferred or self._deferred_position_notifications:
            await self._ensure_position_notifications_started()
        if self._deferred_protocol_notifications or (
            discovery_was_deferred and self._profile is LinakProfile.AA_CONTROL_MY_BED
        ):
            await self._start_protocol_notifications()

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        """Write a command to the bed."""
        if self._uses_raw_references:
            await self._write_carpe(command, self.client, repeat_count, repeat_delay_ms, cancel_event)
            return
        await self._await_control_ready(cancel_event)
        _LOGGER.debug(
            "Writing command to Linak bed: %s (repeat: %d, delay: %dms)",
            command.hex(),
            repeat_count,
            repeat_delay_ms,
        )
        await self._write_gatt_with_retry(
            self.control_characteristic_uuid,
            command,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel_event,
        )
        _LOGGER.debug("Command sequence ended (%d writes attempted)", repeat_count)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        """Start mandatory protocol notifications and optional position feedback."""
        self._notify_callback = callback
        if self._uses_raw_references:
            await self._start_carpe_notifications()
            return

        if self.client is None or not self.client.is_connected:
            _LOGGER.warning(
                "Cannot start position notifications: BLE client not connected (client=%s, is_connected=%s)",
                self.client,
                getattr(self.client, "is_connected", "N/A") if self.client else "N/A",
            )
            return

        await self._start_protocol_notifications()
        if self._deferred_protocol_notifications or self._capability_discovery_deferred:
            # Do not make optional capability/state channels gate integration
            # setup. Some unbonded controllers reject them during the cold-link
            # window even though the same session later accepts control. The
            # first command retries every deferred channel after readiness.
            _LOGGER.debug("Leaving Linak capability/state channels deferred until control is ready")

        if callback is None or not self.supports_position_feedback:
            return

        motor_count = self._coordinator.motor_count
        _LOGGER.info(
            "Setting up position notifications for %d-motor Linak bed at %s",
            motor_count,
            self._coordinator.address,
        )
        # Avoid reading mtu_size unless debug logging is enabled,
        # as the BlueZ backend may emit a warning when accessed.
        if _LOGGER.isEnabledFor(logging.DEBUG):
            _LOGGER.debug(
                "Client state: is_connected=%s, mtu_size=%s",
                self.client.is_connected,
                getattr(self.client, "mtu_size", "N/A"),
            )

        position_chars = self._build_position_characteristics(motor_count)

        _LOGGER.debug(
            "Will attempt to subscribe to %d position characteristics: %s",
            len(position_chars),
            [spec.source_name for spec in position_chars],
        )
        await self._ensure_position_notifications_started()

    async def _read_position_characteristic(
        self,
        spec: LinakPositionSpec,
        timeout_seconds: float = 0.75,
    ) -> float | None:
        """Read a single Linak position characteristic without blocking others."""
        if self.client is None or not self.client.is_connected:
            return None

        try:
            async with asyncio.timeout(timeout_seconds):
                async with self._ble_lock:
                    data = await self.client.read_gatt_char(spec.uuid)
        except TimeoutError:
            _LOGGER.debug(
                "Timed out reading position for %s (UUID: %s)",
                spec.source_name,
                spec.uuid,
            )
            return None
        except BleakError as err:
            _LOGGER.debug(
                "Could not read position for %s (UUID: %s): %s",
                spec.source_name,
                spec.uuid,
                err,
            )
            return None

        if not data:
            return None

        _LOGGER.debug("Read position for %s: %s", spec.source_name, data.hex())
        angle = self._decode_position_data(
            spec.source_name,
            bytearray(data),
            spec.max_position,
            spec.max_angle,
        )
        if angle is None:
            return None

        if self._notify_callback:
            self._notify_callback(spec.axis_name, angle)
        return angle

    def _decode_position_data(
        self,
        source_name: str,
        data: bytearray,
        max_position: int,
        max_angle: float,
    ) -> float | None:
        """Decode a reference sample, publish status/speed, and derive angle."""
        try:
            reference = decode_reference(data)
        except ValueError:
            _LOGGER.warning(
                "Received invalid position data for %s: expected exactly 4 bytes, got %d",
                source_name,
                len(data),
            )
            # Bed Control catches malformed reference payloads and emits an
            # all-zero reference state. Do the same so a stale non-zero speed
            # or position-lost flag never survives a bad notification.
            self._publish_reference_state(
                source_name,
                LinakReferenceState(
                    extension=0,
                    raw_extension=0,
                    status_flags=0,
                    raw_speed=0,
                    speed=0,
                ),
            )
            return None

        self._publish_reference_state(source_name, reference)
        raw_position = reference.raw_extension

        # Resting actuators have reported signed counts -1 through -3 below
        # their learned zero. Publish those observed samples as flat so startup
        # feedback and seeks have a usable position; reject larger negatives.
        if raw_position >= 0x8000:
            signed_position = raw_position - 0x10000
            if signed_position < LINAK_MIN_OBSERVED_EXTENSION_COUNT:
                _LOGGER.debug(
                    "Ignoring invalid position data for %s: raw=%d is %d below zero",
                    source_name,
                    raw_position,
                    -signed_position,
                )
                return None
            _LOGGER.debug(
                "Position update [%s]: raw=%d (%d below zero), angle=0.0°",
                source_name,
                raw_position,
                -signed_position,
            )
            return 0.0

        if raw_position > max_position * 1.1:
            _LOGGER.debug(
                "Ignoring invalid position data for %s: raw=%d exceeds max=%d by >10%%",
                source_name,
                raw_position,
                max_position,
            )
            return None

        if raw_position >= max_position:
            angle = max_angle
        else:
            angle = round(max_angle * (raw_position / max_position), 1)

        _LOGGER.debug(
            "Position update [%s]: raw=%d (max=%d), angle=%.1f° (max=%.1f°)",
            source_name,
            raw_position,
            max_position,
            angle,
            max_angle,
        )
        return angle

    def _publish_reference_state(
        self,
        source_name: str,
        reference: LinakReferenceState,
    ) -> None:
        """Publish the complete reference-output state without guessing units."""
        keys = _AxisKeys.of(source_name)
        current = self._coordinator.controller_state
        fault_axes = [
            axis
            for axis in self._capabilities.position_axes
            if (
                reference.position_lost
                if axis == source_name
                else current.get(_AxisKeys.of(axis).position_lost) is True
            )
        ]
        self.forward_controller_state_updates(
            keys.reported_speed(reference.speed),
            keys.raw_speed(reference.raw_speed),
            keys.speed_direction(reference.speed_direction),
            keys.extension(reference.extension),
            keys.status_flags(reference.status_flags),
            keys.sls(reference.sls),
            keys.end_position_up(reference.end_position_up),
            keys.end_position_down(reference.end_position_down),
            keys.position_lost(reference.position_lost),
            POSITION_FEEDBACK_FAULT(bool(fault_axes)),
            FAULT_AXES(fault_axes),
        )

    def _handle_position_data(
        self,
        name: str,
        data: bytearray,
        max_position: int,
        max_angle: float,
        *,
        source_name: str | None = None,
    ) -> None:
        """Handle position notification data."""
        angle = self._decode_position_data(
            source_name or name,
            data,
            max_position,
            max_angle,
        )
        if angle is None:
            return

        if self._notify_callback:
            self._notify_callback(name, angle)

    async def stop_notify(self) -> None:
        """Stop listening for position notifications."""
        self._notify_callback = None
        self._aa_timer_client = None
        self._carpe_timer_diagnostics.clear()
        self._aa_timer_event = None
        client = self.client
        if client is None or not client.is_connected:
            return

        active_uuids = self._protocol_notification_uuids.copy()
        self._active_position_notifications.clear()
        self._deferred_position_notifications.clear()
        self._protocol_notification_uuids.clear()
        self._protocol_notification_clients.clear()
        self._deferred_protocol_notifications.clear()
        uuids = [
            LINAK_ERROR_CHAR_UUID,
            LINAK_CONFIG_CHAR_UUID,
            LINAK_TIMER_CHAR_UUID,
            LINAK_POSITION_BASE_UUID,
            LINAK_POSITION_BACK_UUID,
            LINAK_POSITION_LEG_UUID,
            LINAK_POSITION_HEAD_UUID,
            LINAK_POSITION_FEET_UUID,
        ]

        for uuid in uuids:
            if self._profile is LinakProfile.CARPE_DIEM and uuid not in active_uuids:
                continue
            if self.client is not client:
                return
            with contextlib.suppress(BleakError):
                await client.stop_notify(uuid)

    async def read_positions(self, motor_count: int = 2) -> None:
        """Actively read position data from all motor position characteristics.

        This provides a way to get current positions without relying solely
        on notifications, which may not always be sent by the bed.
        """
        if self._uses_raw_references:
            await self._start_carpe_notifications()
            return

        if self.client is None or not self.client.is_connected:
            _LOGGER.warning("Cannot read positions: not connected")
            return

        if not self.supports_position_feedback:
            return
        expected_axes = self._expected_position_axes(motor_count)
        received_axes = await self._read_positions_once(motor_count)
        if self._session_ready or received_axes >= expected_axes:
            return

        for attempt in range(2, LINAK_INITIAL_POSITION_RETRY_ATTEMPTS + 1):
            if self.client is None or not self.client.is_connected:
                return

            _LOGGER.debug(
                "Linak cold-session position read returned no data for %s; retrying in %.2fs (attempt %d/%d)",
                self._coordinator.address,
                LINAK_INITIAL_POSITION_RETRY_DELAY_S,
                attempt,
                LINAK_INITIAL_POSITION_RETRY_ATTEMPTS,
            )
            await asyncio.sleep(LINAK_INITIAL_POSITION_RETRY_DELAY_S)

            if self._deferred_position_notifications:
                await self._ensure_position_notifications_started()

            missing_axes = expected_axes - received_axes
            received_axes.update(await self._read_positions_once(motor_count, axes=missing_axes))
            if received_axes >= expected_axes:
                return

    def _expected_position_axes(self, motor_count: int) -> set[str]:
        """Return the logical axes expected from a Linak position read."""
        del motor_count
        return set(self._capabilities.position_axes)

    async def _read_positions_once(
        self,
        motor_count: int,
        *,
        axes: set[str] | None = None,
    ) -> set[str]:
        """Read Linak positions once and return the axes that produced data."""
        received_axes: set[str] = set()
        for spec in self._build_position_characteristics(motor_count):
            if axes is not None and spec.axis_name not in axes:
                continue
            angle = await self._read_position_characteristic(spec)
            if angle is not None:
                received_axes.add(spec.axis_name)
        return received_axes

    async def read_non_notifying_positions(self) -> None:
        """Read positions for manual refresh flows that need a back-motor read."""
        if self.client is None or not self.client.is_connected:
            return

        if "back" in self._capabilities.position_axes:
            await self._read_position_characteristic(
                self._back_position_spec(), timeout_seconds=0.4
            )

    async def prepare_for_position_read(self) -> None:
        """Wait for Linak's post-connect auth window before position reads."""
        await self._await_control_ready()

    async def prepare_for_movement(self) -> None:
        """Keep cold readiness outside an external movement duration."""
        await self._await_control_ready()

    # Motor control methods
    # Linak protocol requires continuous command sending to keep motors moving.
    # Bed Control uses the configured 100 ms default. The explicit Performance
    # profile preserves the configured hold duration at its proven 300 ms cadence.

    async def _send_stop(self) -> None:
        """Send Linak's explicit STOP/release frame."""
        if self._uses_raw_references:
            client = self.client
            if client is not None and client.is_connected:
                await self._write_carpe(self._stop_command, client, cancel_event=asyncio.Event())
            return
        await self.write_command(self._stop_command, cancel_event=asyncio.Event())

    async def move_head_up(self) -> None:
        """Move head up."""
        await self._move_with_stop(LinakCommands.MOVE_HEAD_UP)

    async def move_head_down(self) -> None:
        """Move head down."""
        await self._move_with_stop(LinakCommands.MOVE_HEAD_DOWN)

    async def move_head_stop(self) -> None:
        """Stop head motor."""
        await self._send_stop()

    async def move_back_up(self) -> None:
        """Move back up."""
        await self._move_with_stop(LinakCommands.MOVE_BACK_UP)

    async def move_back_down(self) -> None:
        """Move back down."""
        await self._move_with_stop(LinakCommands.MOVE_BACK_DOWN)

    async def move_back_stop(self) -> None:
        """Stop back motor."""
        await self._send_stop()

    async def move_legs_up(self) -> None:
        """Move legs up."""
        await self._move_with_stop(LinakCommands.MOVE_LEGS_UP)

    async def move_legs_down(self) -> None:
        """Move legs down."""
        await self._move_with_stop(LinakCommands.MOVE_LEGS_DOWN)

    async def move_legs_stop(self) -> None:
        """Stop legs motor."""
        await self._send_stop()

    async def move_feet_up(self) -> None:
        """Move feet up."""
        await self._move_with_stop(LinakCommands.MOVE_FEET_UP)

    async def move_feet_down(self) -> None:
        """Move feet down."""
        await self._move_with_stop(LinakCommands.MOVE_FEET_DOWN)

    async def move_feet_stop(self) -> None:
        """Stop feet motor."""
        await self._send_stop()

    async def move_bed_height_up(self) -> None:
        """Raise the BASE actuator exposed by the modern capability mask."""
        await self._move_with_stop(LinakCommands.MOVE_BASE_UP)

    async def move_bed_height_down(self) -> None:
        """Lower the BASE actuator exposed by the modern capability mask."""
        await self._move_with_stop(LinakCommands.MOVE_BASE_DOWN)

    async def move_bed_height_stop(self) -> None:
        """Stop the BASE actuator."""
        await self._send_stop()

    async def stop_all(self) -> None:
        """Stop all motors."""
        await self._send_stop()

    # Preset methods
    async def preset_flat(self) -> None:
        """Run the app's held flat/initialise-down action."""
        await self._held_preset(lambda: self._all_sections_command(up=False))

    async def preset_both_up(self) -> None:
        """Run the modern app's held all-up action."""
        if not self.supports_preset_both_up:
            raise NotImplementedError("All-up is not exposed by this Linak profile")
        await self._held_preset(lambda: self._all_sections_command(up=True))

    def _all_sections_command(self, *, up: bool) -> bytes:
        if (
            self._profile is LinakProfile.AA_CONTROL_MY_BED
            and self._mask_client is not None
            and self._mask_client is self.client
            and self._capabilities.model_variant is LinakModelVariant.TD3
            # Back and Legs alone would leave a configured Head or Feet behind.
            and self._coordinator.motor_count <= 2
        ):
            return build_simultaneous_command("back", up, "legs", up)
        return LinakCommands.MOVE_ALL_UP if up else LinakCommands.MOVE_ALL_DOWN

    async def _held_preset(self, command: bytes | Callable[[], bytes]) -> None:
        """Hold a favorite-like command for at most 30 seconds after startup."""
        if self._uses_raw_references:
            await self._carpe_move(
                command if isinstance(command, bytes) else command(), duration_ms=30_000
            )
            return
        interval_ms = (
            LINAK_PERFORMANCE_HOLD_INTERVAL_MS
            if self._profile is LinakProfile.PERFORMANCE
            else LINAK_BED_CONTROL_HOLD_INTERVAL_MS
        )
        repeat_count = max(1, LINAK_MEMORY_RECALL_DURATION_S * 1000 // interval_ms)
        await self._await_control_ready()
        if not isinstance(command, bytes):
            command = command()
        # Counting repeats alone adds every proxy acknowledgement to the hold
        # duration. The elapsed ceiling must still release the bed promptly.
        hold_timeout = asyncio.timeout(LINAK_MEMORY_RECALL_DURATION_S)
        try:
            try:
                async with hold_timeout:
                    await self.write_command(
                        command,
                        repeat_count=repeat_count,
                        repeat_delay_ms=interval_ms,
                    )
            except TimeoutError:
                if not hold_timeout.expired():
                    raise
        finally:
            await self._send_stop()

    async def preset_memory(self, memory_num: int) -> None:
        """Go to memory preset."""
        commands = {
            1: LinakCommands.PRESET_MEMORY_1,
            2: LinakCommands.PRESET_MEMORY_2,
            3: LinakCommands.PRESET_MEMORY_3,
            4: LinakCommands.PRESET_MEMORY_4,
        }
        if memory_num > self.memory_slot_count or (command := commands.get(memory_num)) is None:
            raise ValueError(f"Linak memory {memory_num} is not available")
        if self._uses_raw_references:
            await self._carpe_move(control_frame(self._app_timing.memory_opcodes[memory_num - 1]), favorite=True)
            return
        await self._held_preset(command)

    async def program_memory(self, memory_num: int) -> None:
        """Program current position to memory."""
        commands = {
            1: LinakCommands.PROGRAM_MEMORY_1,
            2: LinakCommands.PROGRAM_MEMORY_2,
            3: LinakCommands.PROGRAM_MEMORY_3,
            4: LinakCommands.PROGRAM_MEMORY_4,
        }
        if memory_num > self.memory_slot_count or (command := commands.get(memory_num)) is None:
            raise ValueError(f"Linak memory {memory_num} is not available")
        if self._uses_raw_references:
            command = control_frame(self._app_timing.save_opcodes[memory_num - 1])
        await self.write_command(command)

    # Light methods
    async def lights_on(self) -> None:
        """Set the modern controller's AUX output on, independently of HA state."""
        await self._set_light(LinakCommands.LIGHTS_ON)

    async def lights_off(self) -> None:
        """Set the modern controller's AUX output off, independently of HA state."""
        await self._set_light(LinakCommands.LIGHTS_OFF)

    async def _set_light(self, command: bytes) -> None:
        if not self.supports_explicit_light_on_control:
            raise NotImplementedError("Legacy Linak exposes only an AUX/light toggle")
        await self._write_light(command)

    async def lights_toggle(self) -> None:
        """Toggle under-bed lights."""
        await self._write_light(LinakCommands.LIGHTS_TOGGLE)

    async def _write_light(self, command: bytes) -> None:
        if self._profile is LinakProfile.AA_CONTROL_MY_BED:
            context = current_command_context()
            if context is not None and context.paired_frame is not None:
                async def release_light(_operation: object) -> None:
                    """A one-shot AUX write requires no release frame."""

                context.paired_abort_stop = release_light
            client = self.client
            await self._await_control_ready(expected_client=client)
            await self._write_carpe(command, client)
            return
        await self.write_command(command)

    # Massage methods
    async def massage_off(self) -> None:
        """Turn off massage."""
        if not self.supports_massage_off_control:
            raise NotImplementedError("Massage off is not exposed by this Linak profile")
        if self._profile is LinakProfile.AA_CONTROL_MY_BED:
            client = self.client
            await self._await_control_ready(expected_client=client)
            await self._write_carpe(
                LinakCommands.MASSAGE_ALL_OFF, client,
                on_write=lambda: self._remember_aa_massage(None),
                ordered=False,
            )
            return
        await self.write_command(LinakCommands.MASSAGE_ALL_OFF)

    async def massage_toggle(self) -> None:
        """Toggle massage."""
        if self._profile is LinakProfile.PERFORMANCE:
            if self._performance_wave_active:
                await self.write_command(LinakCommands.MASSAGE_MODE_STEP)
                self._performance_wave_active = False
            await self.write_command(LinakCommands.MASSAGE_PERFORMANCE_START)
            return
        if self._profile is LinakProfile.AA_CONTROL_MY_BED:
            await self._select_aa_massage("both", LinakCommands.MASSAGE_ZONE_1_ON, LinakCommands.MASSAGE_ZONE_2_ON)
            return
        await self._write_massage_zone_sequence(
            LinakCommands.MASSAGE_ZONE_1_ON,
            LinakCommands.MASSAGE_ZONE_2_ON,
        )

    async def massage_head_toggle(self) -> None:
        """Toggle head massage."""
        if not self.supports_head_massage_toggle_control:
            raise NotImplementedError("Zone selection is not exposed by this Linak profile")
        if self._profile is LinakProfile.AA_CONTROL_MY_BED:
            await self._select_aa_massage("back", LinakCommands.MASSAGE_ZONE_1_ON, LinakCommands.MASSAGE_ZONE_2_OFF)
            return
        await self._write_massage_zone_sequence(
            LinakCommands.MASSAGE_ZONE_1_ON,
            LinakCommands.MASSAGE_ZONE_2_OFF,
        )

    async def massage_foot_toggle(self) -> None:
        """Toggle foot massage."""
        if not self.supports_foot_massage_toggle_control:
            raise NotImplementedError("Zone selection is not exposed by this Linak profile")
        if self._profile is LinakProfile.AA_CONTROL_MY_BED:
            await self._select_aa_massage("legs", LinakCommands.MASSAGE_ZONE_1_OFF, LinakCommands.MASSAGE_ZONE_2_ON)
            return
        await self._write_massage_zone_sequence(
            LinakCommands.MASSAGE_ZONE_1_OFF,
            LinakCommands.MASSAGE_ZONE_2_ON,
        )

    async def _write_massage_zone_sequence(self, first: bytes, second: bytes) -> None:
        """Send the modern app's two-zone selection sequence."""
        if self._uses_raw_references:
            client = self.client
            await self._write_carpe(first, client)
            await asyncio.sleep(self._app_timing.massage_zone_gap_s)
            await self._write_carpe(second, client)
            return
        await self.write_command(first)
        await asyncio.sleep(LINAK_MASSAGE_ZONE_GAP_S)
        await self.write_command(second)

    def _remember_aa_massage(self, selection: str | None) -> None:
        if self._aa_massage_selection != selection:
            self._aa_massage_selection = selection
            self._coordinator.save_app_state(self)

    async def _select_aa_massage(self, selection: str, first: bytes, second: bytes) -> None:
        if self._aa_massage_selection == selection:
            await self.massage_off()
            return
        client = self.client
        await self._await_control_ready(expected_client=client)
        await self._write_carpe(
            first, client, on_write=lambda: self._remember_aa_massage(None), ordered=False
        )
        await asyncio.sleep(LINAK_MASSAGE_ZONE_GAP_S)
        await self._write_carpe(
            second, client, on_write=lambda: self._remember_aa_massage(selection), ordered=False
        )

    async def aa_massage_power(self, command: bytes) -> None:
        """Start or stop massage with the single frame of AA Control My Bed 4.0.5."""
        client = self.client
        await self._await_control_ready(expected_client=client)
        # The bed decides whether this starts or stops, so the region is unknown.
        await self._write_carpe(
            command, client, on_write=lambda: self._remember_aa_massage(None), ordered=False
        )

    async def massage_intensity_up(self) -> None:
        """Increase massage intensity."""
        if not self.supports_massage_intensity_step_control:
            raise NotImplementedError("All-zone intensity is not exposed by this profile")
        await self.write_command(LinakCommands.MASSAGE_ALL_UP)

    async def massage_intensity_down(self) -> None:
        """Decrease massage intensity."""
        if not self.supports_massage_intensity_step_control:
            raise NotImplementedError("All-zone intensity is not exposed by this profile")
        await self.write_command(LinakCommands.MASSAGE_ALL_DOWN)

    async def massage_head_up(self) -> None:
        """Increase head massage intensity."""
        await self.write_command(LinakCommands.MASSAGE_HEAD_UP)

    async def massage_head_down(self) -> None:
        """Decrease head massage intensity."""
        await self.write_command(LinakCommands.MASSAGE_HEAD_DOWN)

    async def massage_foot_up(self) -> None:
        """Increase foot massage intensity."""
        await self.write_command(LinakCommands.MASSAGE_FOOT_UP)

    async def massage_foot_down(self) -> None:
        """Decrease foot massage intensity."""
        await self.write_command(LinakCommands.MASSAGE_FOOT_DOWN)

    async def massage_mode_step(self) -> None:
        """Step through massage modes."""
        await self.write_command(LinakCommands.MASSAGE_MODE_STEP)
        if self._profile is LinakProfile.PERFORMANCE:
            self._performance_wave_active = not self._performance_wave_active

    async def massage_wave_frequency_up(self) -> None:
        """Increase legacy Performance wave frequency."""
        if not self.supports_massage_wave_frequency_control:
            raise NotImplementedError("Wave frequency is not exposed by this profile")
        await self.write_command(LinakCommands.MASSAGE_WAVE_FREQUENCY_UP)
        self._performance_wave_active = True

    async def massage_wave_frequency_down(self) -> None:
        """Decrease legacy Performance wave frequency."""
        if not self.supports_massage_wave_frequency_control:
            raise NotImplementedError("Wave frequency is not exposed by this profile")
        await self.write_command(LinakCommands.MASSAGE_WAVE_FREQUENCY_DOWN)
        self._performance_wave_active = True

    async def impulse_toggle(self) -> None:
        """Toggle the legacy Performance impulse mode."""
        if not self.supports_impulse_control:
            raise NotImplementedError("Impulse mode is not exposed by this profile")
        await self.write_command(LinakCommands.IMPULSE_TOGGLE)

    async def reset_defaults(self) -> None:
        """Reset the controller settings exposed by both app profiles."""
        await self.write_command(LinakCommands.RESET_DEFAULTS)

    async def _write_protected_characteristic(
        self,
        uuid: str,
        data: bytes,
        *,
        expected_client: BleakClient | None = None,
        on_write: Callable[[], None] | None = None,
    ) -> None:
        """Wait out the cold-session auth window before a protected GATT write."""
        if expected_client is None:
            await self._await_control_ready()
        await self._write_gatt_with_retry(
            uuid, data, expected_client=expected_client, on_write=on_write
        )

    async def factory_reset(self) -> None:
        """Run Bed Connect's distinct configuration-level factory reset."""
        if not self.supports_factory_reset:
            raise NotImplementedError("Factory reset is unavailable for this profile")
        await self._write_protected_characteristic(
            LINAK_CONFIG_CHAR_UUID,
            LinakCommands.FACTORY_RESET,
        )

    async def aa_factory_reset(self) -> None:
        """Run the confirmed factory reset of AA Control My Bed 4.0.5."""
        await self._await_control_ready()
        if not self.supports_memory_presets:
            # The button can come from saved capabilities; this link decides.
            raise self.not_supported("factory reset")
        await self._write_protected_characteristic(
            LINAK_CONFIG_CHAR_UUID,
            LinakCommands.AA_FACTORY_RESET,
            on_write=lambda: self._remember_aa_massage(None),
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        """AA Control My Bed 4.0.5 actions, offered with its favorites service."""
        if self._profile is not LinakProfile.AA_CONTROL_MY_BED or not self.supports_memory_presets:
            return ()
        massage = (
            ("both", "Massage power", LinakCommands.MASSAGE_PERFORMANCE_START),
            ("back", "Back massage power", LinakCommands.MASSAGE_POWER_BACK),
            ("legs", "Legs massage power", LinakCommands.MASSAGE_POWER_LEGS),
        )
        return (
            *(
                ControllerButtonSpec(
                    f"linak_massage_power_{region}",
                    name,
                    partial(_aa_massage_power, command=command),
                    icon="mdi:power",
                    translation_key=f"linak_massage_power_{region}",
                    entity_registry_enabled_default=False,
                    combine_sides=False,
                    card=CARD_MASSAGE,
                )
                for region, name, command in (massage if self._coordinator.has_massage else ())
            ),
            ControllerButtonSpec(
                "linak_factory_reset",
                "Factory reset",
                _reject_unconfirmed_reset,
                icon="mdi:alert-octagon-outline",
                translation_key="factory_reset",
                confirmed_press_fn=_confirmed_aa_reset,
                requires_confirmation=True,
                enforce_confirmation=True,
                combine_sides=False,
                config=True,
                entity_registry_enabled_default=False,
            ),
        )

    async def wake(self) -> None:
        """Send the modern Bed Control wake action."""
        if not self.supports_wake_control:
            raise NotImplementedError("Wake is not exposed by this Linak profile")
        await self.write_command(LinakCommands.WAKE)

    async def set_automatic_drive(self, enabled: bool) -> None:
        """Write the active profile's automatic-drive configuration."""
        if self._profile is LinakProfile.AA_CONTROL_MY_BED:
            await self._set_automatic_drive(enabled, await self._require_aa_alarm_client())
            return
        if not self.supports_automatic_drive:
            raise NotImplementedError("Automatic drive is unavailable")
        await self._set_automatic_drive(enabled)

    async def _set_automatic_drive(
        self, enabled: bool, client: BleakClient | None = None
    ) -> None:
        # A cancelled write returns without sending, so nothing changed; one
        # sent only in part leaves the setting unknown.
        with self.sent_state(
            LINAK_AUTOMATIC_DRIVE(enabled),
            is_current=None if client is None else lambda: self.client is client,
        ):
            await self._write_protected_characteristic(
                LINAK_CONFIG_CHAR_UUID,
                build_automatic_drive(
                    enabled,
                    include_reserved_byte=self._profile is not LinakProfile.AA_CONTROL_MY_BED,
                ),
                expected_client=client,
            )

    async def _require_aa_alarm_client(self) -> BleakClient:
        """Resolve cold-link discovery and require a subscription on this link."""
        await self._await_control_ready()
        client = self.client
        if client is None or not client.is_connected or self._aa_timer_client is not client:
            raise invalid("alarm_not_supported", device_name=self._coordinator.name)
        return client

    async def rename_device(self, name: str) -> None:
        """Write the modern app's raw Generic Access device name."""
        if not self.supports_device_rename:
            raise NotImplementedError("Rename is not exposed by this Linak profile")
        self.validate_device_rename(name)
        encoded = name.encode()
        if self._profile is not LinakProfile.AA_CONTROL_MY_BED:
            await self._write_protected_characteristic(LINAK_DEVICE_NAME_UUID, encoded)
            return

        await self._await_control_ready()
        client = self.client
        if client is None or not client.is_connected:
            raise BedNotConnectedError
        written = False

        def mark_written() -> None:
            nonlocal written
            written = True

        await self._write_protected_characteristic(
            LINAK_DEVICE_NAME_UUID, encoded, expected_client=client, on_write=mark_written
        )
        if not written or self._coordinator.cancel_command.is_set():
            return
        readback = await self._read_protocol_characteristic(
            LINAK_DEVICE_NAME_UUID, expected_client=client
        )
        if readback is not None and readback != encoded:
            _LOGGER.debug("Linak Device Name readback differs from the requested name")
        async with self._coordinator.async_connection_operation_guard() as disconnect:
            if self.client is client and client.is_connected:
                await disconnect("intentional")

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        aa_control = self._profile is LinakProfile.AA_CONTROL_MY_BED
        can_discover = aa_control and (
            not self._capabilities.discovery_complete
            or (self._capability_discovery_deferred and self._timer_candidate)
            or LINAK_TIMER_CHAR_UUID in self._deferred_protocol_notifications
        )
        if not self.supports_alarm and not can_discover:
            return None
        return AlarmCapability(
            wake_actions=("none", "memory_1", "memory_2", "memory_3", "memory_4"),
            weekdays=aa_control,
            massage=True,
            light=not aa_control,
            live_check=aa_control,
        )

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        if self._profile is LinakProfile.AA_CONTROL_MY_BED:
            await self._require_aa_alarm_client()

    def _alarm_steps(self, alarm: AlarmRequest) -> tuple[LinakAlarmStep, ...]:
        actions = [
            *(() if alarm.wake_action == "none" else (LinakAlarmAction(alarm.wake_action),)),
            *((LinakAlarmAction.MASSAGE_TOGGLE,) if alarm.massage else ()),
            *((LinakAlarmAction.LIGHT_TOGGLE,) if alarm.light else ()),
        ]
        if not actions:
            if alarm.enabled:
                raise AlarmError(
                    "alarm_needs_effect", "Choose a wake position, massage or light for the alarm"
                )
            # Turning the timer off still carries one action record.
            actions = [LinakAlarmAction.MEMORY_1]
        if self._profile is LinakProfile.AA_CONTROL_MY_BED:
            return tuple(LinakAlarmStep(action, lifetime=5) for action in actions)
        return tuple(LinakAlarmStep(action) for action in actions)

    @staticmethod
    def _aa_alarm_recurrence(alarm: AlarmRequest) -> tuple[int, int]:
        if not alarm.weekdays:
            return 0, 0
        if alarm.weekdays == tuple(range(7)):
            return 31, 1440
        raise AlarmError(
            "linak_alarm_once_or_daily",
            "Select no days for a one-time alarm or all seven days for a daily alarm",
        )

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if self._profile is LinakProfile.AA_CONTROL_MY_BED:
            if not alarm.enabled:
                return
            self._aa_alarm_recurrence(alarm)
        seconds = alarm.seconds_until(alarm.reference_time) if alarm.enabled else 0
        build_timer_event(seconds, self._alarm_steps(alarm))

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        recurrence_count, recurrence_minutes = 0, 0
        if self._profile is LinakProfile.AA_CONTROL_MY_BED:
            if not alarm.enabled:
                await self._clear_aa_alarm()
                return
            recurrence_count, recurrence_minutes = self._aa_alarm_recurrence(alarm)
        # Count down from the time the event frame is built.
        await self.program_alarm(
            (lambda: alarm.seconds_until(dt_util.now())) if alarm.enabled else 0,
            self._alarm_steps(alarm),
            recurrence_count,
            recurrence_minutes,
        )

    async def _clear_aa_alarm(self) -> None:
        client = await self._require_aa_alarm_client()
        await self._set_automatic_drive(False, client)
        revision = self._timer_revision

        def forget_old_alarm() -> None:
            if self.client is client and self._timer_revision == revision:
                self.forward_controller_state_updates(
                    ALARM_STATUS(None),
                    ALARM_TIMER_INDEX(None),
                    ALARM_ENABLED(None),
                    ALARM_SECONDS(None),
                    ALARM_FIRST_ACTION(None),
                    ALARM_LIFETIME(None),
                    ALARM_PAUSE(None),
                    ALARM_ERROR_CODE(None),
                )

        await self._write_protected_characteristic(
            LINAK_TIMER_CHAR_UUID,
            LinakCommands.TIMER_CLEAR,
            expected_client=client,
            on_write=forget_old_alarm,
        )

    async def program_alarm(
        self,
        seconds: int | Callable[[], int],
        actions: Sequence[Any],
        recurrence_count: int,
        recurrence_minutes: int,
    ) -> None:
        """Program an alarm using the complete app write sequence."""
        if not all(isinstance(action, LinakAlarmStep) for action in actions):
            raise TypeError("Linak alarms require LinakAlarmStep actions")
        alarm_steps = tuple(action for action in actions if isinstance(action, LinakAlarmStep))
        client = None
        if self._profile is LinakProfile.AA_CONTROL_MY_BED:
            client = await self._require_aa_alarm_client()
            await self._set_automatic_drive(True, client)
        else:
            if not self.supports_alarm:
                raise NotImplementedError("Alarm programming is unavailable for this model")
            await self.set_automatic_drive(True)
        if not isinstance(seconds, int):
            seconds = seconds()
        for packet in (
            build_timer_event(seconds, alarm_steps),
            build_timer_recurrence(recurrence_count, recurrence_minutes),
            LinakCommands.TIMER_COMMIT,
        ):
            await self._write_protected_characteristic(
                LINAK_TIMER_CHAR_UUID, packet, expected_client=client
            )

    async def move_simultaneously(
        self,
        first_axis: str,
        first_up: bool,
        second_axis: str,
        second_up: bool,
        duration_ms: int | None = None,
    ) -> None:
        """Move two different sections with one modern Bed Control opcode."""
        if self._uses_raw_references:
            self.validate_simultaneous_directions(first_up, second_up)
            await self.move_selected_sections(frozenset((first_axis, second_axis)), first_up, duration_ms)
            return
        if self.binds_grouped_abort_to_session:
            self.validate_simultaneous_directions(first_up, second_up)
            await self.move_aa_grouped(first_axis, second_axis, first_up, duration_ms)
            return
        if not self.supports_simultaneous_movement:
            raise NotImplementedError("Simultaneous movement is unavailable")
        available_axes = set(self.simultaneous_movement_axes)
        unavailable_axes = {first_axis, second_axis} - available_axes
        if unavailable_axes:
            unavailable = ", ".join(sorted(unavailable_axes))
            raise ValueError(f"Linak model does not expose simultaneous axis: {unavailable}")
        command = build_simultaneous_command(
            first_axis,
            first_up,
            second_axis,
            second_up,
        )
        if duration_ms is None:
            await self._move_with_stop(command)
            return
        _, pulse_delay_ms = self.motor_pulse_settings()
        repeat_count = max(2, (duration_ms + pulse_delay_ms - 1) // pulse_delay_ms + 1)
        await self._await_control_ready()
        # Counting repeats alone adds every write acknowledgement to the
        # movement: 2 seconds ran for about 6 through a proxy. The writer is
        # used directly so that no further setup runs inside the duration.
        hold_timeout = asyncio.timeout(duration_ms / 1000)
        try:
            try:
                async with hold_timeout:
                    await self._write_gatt_with_retry(
                        self.control_characteristic_uuid,
                        command,
                        repeat_count=repeat_count,
                        repeat_delay_ms=pulse_delay_ms,
                    )
            except TimeoutError:
                if not hold_timeout.expired():
                    raise
        finally:
            await self._send_stop()

    async def move_aa_grouped(
        self,
        first_axis: str,
        second_axis: str,
        up: bool,
        duration_ms: int | None,
        *,
        axes_owner: LinakController | None = None,
    ) -> None:
        """Use the selected panel's axes and release on the link that moved."""
        client = self.client
        context = current_command_context()
        paired_frame = context.paired_frame if context is not None else None
        axes = {first_axis, second_axis}
        feature = f"moving {first_axis} and {second_axis} together"
        attempted = False
        released = False

        def validate_axes() -> None:
            if client is None or self.client is not client:
                raise BedNotConnectedError
            if axes_owner is None and (
                self._mask_client is not client or axes.difference(self.simultaneous_movement_axes)
            ):
                raise self.not_supported(feature)
            # An ordered secondary can start preparing before the primary
            # finishes connecting. The primary validates each ordered write.
            if (
                paired_frame is not None and axes_owner is not None and axes_owner._mask_client is not None
                and axes_owner.client is not axes_owner._mask_client
            ):
                raise self.not_supported(feature)

        def mark_attempted() -> None:
            nonlocal attempted
            validate_axes()
            attempted = True

        def mark_released() -> None:
            nonlocal released
            released = True

        async def release() -> None:
            if not attempted or released or client is None or self.client is not client:
                return
            try:
                await self._write_gatt_with_retry(
                    self.control_characteristic_uuid,
                    self._stop_command,
                    cancel_event=asyncio.Event(),
                    expected_client=client,
                    on_write=mark_released,
                )
            except ConnectionError:
                if self.client is client and client.is_connected:
                    raise

        if context is not None and context.group_id is not None:
            async def release_after_pair_failure(_operation: object) -> None:
                await release()

            context.paired_abort_stop = release_after_pair_failure

        try:
            await self._await_control_ready(expected_client=client)
        except ConnectionError as err:
            if client is not self.client:
                raise BedNotConnectedError from err
            raise
        if client is not self.client:
            raise BedNotConnectedError
        validate_axes()
        if paired_frame is not None:
            async def ready() -> None:
                validate_axes()

            # Finish one round without a BLE write so both receivers are ready
            # before either movement timeout starts.
            with command_frames_not_counted():
                await paired_frame(ready)
        command = build_simultaneous_command(first_axis, up, second_axis, up)
        repeat_count, delay = self.motor_pulse_settings()
        if duration_ms is not None:
            repeat_count = self.timed_move_repeat_count(duration_ms, delay)
        timeout = asyncio.timeout(None if duration_ms is None else duration_ms / 1000)
        async with self.releasing(release):
            try:
                async with timeout:
                    if paired_frame is not None:
                        await self._write_carpe(
                            command, client, repeat_count, delay, before_write=mark_attempted
                        )
                    else:
                        await self._write_gatt_with_retry(
                            self.control_characteristic_uuid,
                            command,
                            repeat_count=repeat_count,
                            repeat_delay_ms=delay,
                            expected_client=client,
                            before_write=mark_attempted,
                        )
            except TimeoutError:
                if not timeout.expired():
                    raise
            except ConnectionError as err:
                if client is not self.client:
                    raise BedNotConnectedError from err
                raise


async def _aa_massage_power(controller: BedController, *, command: bytes) -> None:
    await require_controller(controller, LinakController).aa_massage_power(command)


async def _reject_unconfirmed_reset(_controller: BedController) -> None:
    raise invalid("button_confirmation_required")


async def _confirmed_aa_reset(controller: BedController) -> None:
    await require_controller(controller, LinakController).aa_factory_reset()


async def build_controller(ctx: BuildContext) -> BedController:
    """Build the controller for the selected profile and stored capabilities."""
    if ctx.variant == LINAK_VARIANT_ILOOM:
        await ctx.preload("linak.iloom")
        from .iloom import IloomController

        return IloomController(ctx.coordinator)
    if ctx.variant == LinakProfile.TEMPUR_RELAX.value:
        await ctx.preload("linak.tempur_relax")
        from ...codec.linak import manufacturer_product
        from .tempur_relax import TempurRelaxController

        data = ctx.manufacturer_data or {}
        first = data[min(data)] if data else None
        if not manufacturer_product(first)["accepted"]:
            raise ValueError("This Tempur app excludes the advertised SDK product")
        return TempurRelaxController(ctx.coordinator)
    if ctx.variant == LinakProfile.BED_CONTROL_6_2.value:
        await ctx.preload("linak.bed_control")
        from .bed_control import build_bed_control

        return build_bed_control(ctx)
    profile = {
        LINAK_VARIANT_AA_CONTROL_MY_BED: LinakProfile.AA_CONTROL_MY_BED,
        LINAK_VARIANT_CARPE_DIEM: LinakProfile.CARPE_DIEM,
        LINAK_VARIANT_PERFORMANCE: LinakProfile.PERFORMANCE,
    }.get(ctx.variant or "", LinakProfile.BED_CONTROL)
    return LinakController(
        ctx.coordinator, profile=profile, capability_snapshot=ctx.stored_capabilities("linak")
    )
